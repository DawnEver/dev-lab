"""THE ISSUER: the one holder of the TOTP seed and the Ed25519 private key, on the forge host.

User ruling 2026-11-07. :meth:`Issuer.issue` turns a request the registry admits (:mod:`.actions`) plus the user's
TOTP code into a signed credential; :meth:`Issuer.register` records an IRREVERSIBLE use of one -- a single credential
once, a campaign's spend debited against its cap. Both run under the role lock (:mod:`dev_lab.ops.statelock`), so the
TOTP step, the lockout and the ledger are read and written by one session at a time.

THE TOTP CHECK IS :func:`dev_lab.ops.totp.accept` (a code is accepted once: its step is recorded) under
:func:`dev_lab.ops.lockout.guarded` (consecutive wrong codes lock every code out). A request is validated BEFORE the
code is checked, so a refused request spends no step.

THE LEDGER (``<state>/ledger.jsonl``) is append-only and records ``event``, ``id``, ``action``, ``subject``, for a
grant its ``issued`` and ``expires`` (epoch seconds, read by :func:`expiring` for the expiry alarm), and for a use its
``amount`` -- never a code, a param, a signature or a key.

A PLAN's credentials are also kept as issued, one private file each under ``<state>/issued/``, so
:meth:`Issuer.unspent` can deliver one AGAIN when the client lost it before its use (see there for the boundary).

:meth:`Issuer.certify` turns a LIVE credential into a short-lived ssh user certificate (:mod:`dev_lab.ops.sshca`).
"""

from __future__ import annotations

import json
import math
import secrets
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, load_pem_private_key

from dev_lab.dev.retired import family
from dev_lab.ops.consent.actions import ACTIONS, CAMPAIGN, Action
from dev_lab.ops.consent.credential import ConsentRefused, Credential, full_digest, params_hash, sign, verify
from dev_lab.ops.consent.plan import parsed, request
from dev_lab.ops.consentrole import Consent, SshCa
from dev_lab.ops.lockout import guarded
from dev_lab.ops.sshca import CertRefused, sign_certificate
from dev_lab.ops.statelock import exclusive
from dev_lab.ops.totp import TotpRefused, accept, write_private

__all__ = ['EXPIRY_LEAD', 'LEDGER', 'Grant', 'Issuer', 'expiring', 'keygen', 'requested']

#: The ledger's file name under the issuer's state directory.
LEDGER: Final = 'ledger.jsonl'
#: How long before a grant expires its alarm is raised (:func:`expiring`).
EXPIRY_LEAD: Final = 24 * 3600.0
#: The retired-name scope a request's action is looked up in (:mod:`dev_lab.dev.retired`): a retired one is refused
#: by name with its door.
RETIRED_SCOPE: Final = 'consent action'


@dataclass(frozen=True)
class Grant:
    """One recorded grant: its credential id, action, subject, and when it was issued and expires (epoch seconds)."""

    id: str
    action: str
    subject: str
    issued: float
    expires: float


def expiring(state: Path, *, now: float, lead: float = EXPIRY_LEAD) -> list[Grant]:
    """Every live, unused grant the ledger under *state* records that enters its alarm window at *now*.

    A grant's window is the last quarter of its life, at most *lead*: a grant held for days is
    said 24 h ahead, a 24 h one 6 h ahead. A grant the ledger records as ``used`` has done its work and is not said.
    A ledger not yet written records none; an unreadable one raises ``OSError``.
    """
    ledger = state / LEDGER
    if not ledger.exists():
        return []
    events = [json.loads(line) for line in filter(None, ledger.read_text(encoding='utf-8').splitlines())]
    used = {event.get('id') for event in events if event.get('event') == 'used'}
    found: list[Grant] = []
    for event in events:
        if event.get('event') != 'granted' or event.get('id') in used or not {'issued', 'expires'} <= set(event):
            continue
        grant = Grant(str(event['id']), str(event['action']), str(event['subject']), float(event['issued']),
                      float(event['expires']))  # fmt: skip
        window = min(lead, (grant.expires - grant.issued) / 4)
        if now < grant.expires <= now + window:
            found.append(grant)
    return found


#: One checked request: ``(row, subject, params, cap, ttl)``.
type _Row = tuple[Action, str, dict[str, Any], int | None, float]


def keygen(key_file: Path, *, force: bool = False) -> Ed25519PrivateKey:
    """A new Ed25519 private key at *key_file* (PEM, mode 600); refuse to replace one unless *force*."""
    if key_file.is_file() and not force:
        msg = f'{key_file} already holds a key; --force replaces it (every issued credential stops verifying)'
        raise ConsentRefused(msg)
    key = Ed25519PrivateKey.generate()
    write_private(key_file, key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode())
    return key


def _private_at(path: Path, what: str, door: str) -> Ed25519PrivateKey:
    """The Ed25519 private key at *path*; refused by name (and the verb that makes it) when absent or another type."""
    if not path.is_file():
        msg = f'no {what} key at {path}: run the {door} verb first'
        raise ConsentRefused(msg)
    key = load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        msg = f'{path} is not an Ed25519 private key'
        raise ConsentRefused(msg)
    return key


def _typed(value: object, kind: type) -> bool:
    if isinstance(value, bool):
        return False
    if kind is float:
        return isinstance(value, int | float) and math.isfinite(value) and value >= 0
    return isinstance(value, kind) and (kind is not int or value >= 0)


def _params(row: Action, params: object) -> dict[str, Any]:
    if not isinstance(params, dict) or set(params) != set(row.params):
        msg = f'{row.name} params are exactly {sorted(row.params)}'
        raise ConsentRefused(msg)
    if bad := sorted(name for name, kind in row.params.items() if not _typed(params[name], kind)):
        msg = f'{row.name} params {bad} must be non-negative {", ".join(row.params[n].__name__ for n in bad)}'
        raise ConsentRefused(msg)
    return dict(params)


def requested(data: object) -> tuple[Action, str, dict[str, Any], int | None, float]:
    """``(row, subject, params, cap, ttl)`` of a grant request; :class:`ConsentRefused` names the first bad field."""
    if not isinstance(data, dict):
        msg = 'a request is a JSON object'
        raise ConsentRefused(msg)
    if unknown := sorted(set(data) - {'action', 'subject', 'params', 'scope', 'cap', 'ttl'}):
        msg = f'the request has unknown fields {unknown}'
        raise ConsentRefused(msg)
    row = ACTIONS.get(str(data.get('action')))
    if row is None:
        retired = family().refusal('enum', str(data.get('action')), RETIRED_SCOPE)
        msg = retired or f'action must be one of {sorted(ACTIONS)}'
        raise ConsentRefused(msg)
    subject = data.get('subject')
    if not isinstance(subject, str) or not subject.strip():
        msg = 'subject must be a non-empty string'
        raise ConsentRefused(msg)
    if data.get('scope', row.scope) != row.scope:
        msg = f'{row.name} is {row.scope} only'
        raise ConsentRefused(msg)
    params = _params(row, data.get('params', {}))
    cap = data.get('cap')
    if row.scope == CAMPAIGN and not (isinstance(cap, int) and not isinstance(cap, bool) and cap > 0):
        msg = f'{row.name} is a campaign: cap must be a positive integer'
        raise ConsentRefused(msg)
    if row.scope != CAMPAIGN and cap is not None:
        msg = f'{row.name} is single-use: it carries no cap'
        raise ConsentRefused(msg)
    ttl = data.get('ttl', row.default_ttl)
    if isinstance(ttl, bool) or not isinstance(ttl, int | float) or not 0 < ttl <= row.max_ttl:
        msg = f'ttl must be in (0, {row.max_ttl:g}] s for {row.name}; asked {ttl!r}'
        raise ConsentRefused(msg)
    return row, subject.strip(), params, cap, float(ttl)


@dataclass
class Issuer:
    """The issuer over its files; *now* is the clock, *on_lock* is told when the code lockout begins."""

    totp: Path
    key: Path
    state: Path
    name: str
    now: Callable[[], float]
    lockout_after: int = 5
    lockout_minutes: float = 15.0
    on_lock: Callable[[float], None] = lambda _until: None
    max_grants: int = Consent.max_grants
    #: The declared ssh user CA (``[ops.ssh_ca]``, its ``key`` here); ``None``: this issuer signs no certificate.
    ca: SshCa | None = None

    @property
    def ledger(self) -> Path:
        """The append-only ledger."""
        return self.state / LEDGER

    def _private(self) -> Ed25519PrivateKey:
        return _private_at(self.key, 'consent', 'consent keygen')

    def public(self) -> Ed25519PublicKey:
        """The public half of the signing key: what a verifier on this host checks with."""
        return self._private().public_key()

    def _record(
        self, event: str, credential: Credential, amount: int | None = None, plan: str | None = None,
        extra: Mapping[str, str] | None = None, *, life: tuple[float, float] | None = None,
    ) -> None:  # fmt: skip
        line: dict[str, Any] = {'event': event, 'id': credential.id, 'action': credential.action,
                                'subject': credential.subject}  # fmt: skip
        line |= {} if life is None else {'issued': life[0], 'expires': life[1]}
        line |= ({} if amount is None else {'amount': amount}) | ({} if plan is None else {'plan': plan})
        self._append(line | dict(extra or {}))

    def _append(self, line: dict[str, Any]) -> None:
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger.open('a', encoding='utf-8') as out:
            out.write(json.dumps(line, sort_keys=True) + '\n')

    def note(self, event: str, request: object, **fields: object) -> None:
        """Record a tap decision that grants nothing (:mod:`.tap`): *event*, the request's action and subject."""
        found = cast('dict[str, Any]', request) if isinstance(request, dict) else {}
        line = {'event': event, 'action': found.get('action'), 'subject': found.get('subject')}
        with exclusive(self.state, what=f'consent note {event}'):
            self._append(line | fields)

    def _events(self, ident: str) -> list[dict[str, Any]]:
        if not self.ledger.is_file():
            return []
        lines = self.ledger.read_text(encoding='utf-8').splitlines()
        return [event for event in map(json.loads, filter(None, lines)) if event.get('id') == ident]

    def _code(self, code: str) -> None:
        def check() -> None:
            try:
                accept(self.totp, self.state / 'totp.step', code, self.now())
            except TotpRefused as refused:
                raise ConsentRefused(str(refused)) from refused

        guarded(self.state, check, now=self.now(), after=self.lockout_after, minutes=self.lockout_minutes,
                on_lock=self.on_lock, refused=ConsentRefused)  # fmt: skip

    def issue(self, request: object, code: str) -> dict[str, Any]:
        """The signed credential *request* asks for, paid for with the user's TOTP *code*."""
        return self._issue([requested(request)], code, plan=None)[0]  # before the code: a refused request spends none

    def issue_tapped(self, request: object, *, approver: str) -> dict[str, Any]:
        """The signed credential *request* asks for, granted by *approver*'s Approve press instead of a code.

        Only :class:`.tap.TapDoor` calls it, after the press passed its checks; the ledger line carries ``via`` and
        ``approver`` on top of what a TOTP grant records.
        """
        return self._issue([requested(request)], None, plan=None, via='telegram', approver=approver)[0]

    def issue_plan(self, plan: object, code: str) -> list[dict[str, Any]]:
        """One single-use credential per grant of *plan* (:mod:`.plan`), all paid for with ONE TOTP *code*.

        Every grant is checked as a lone request is, before the code; each credential SIGNS the plan's digest (its
        ``plan`` field), and the ledger records it on each.
        """
        found = parsed(plan)
        if len(found.grants) > self.max_grants:
            msg = (
                f'the plan grants {len(found.grants)}; [ops.consent] max_grants = {self.max_grants} on this issuer '
                '(the user approves the whole plan by its digest; raise the declared cap, or split the plan)'
            )
            raise ConsentRefused(msg)
        return self._issue([requested(request(grant)) for grant in found.grants], code, plan=found.digest)

    def _issue(self, rows: list[_Row], code: str | None, *, plan: str | None, **audit: str) -> list[dict[str, Any]]:
        """Sign *rows*; *code* is checked first unless ``None`` (a tap grant, whose *audit* fields the ledger adds)."""
        with exclusive(self.state, what='consent issue'):
            key = self._private()
            if code is not None:
                self._code(code)
            now = self.now()
            issued = []
            for row, subject, params, cap, ttl in rows:
                fields = {'id': str(uuid.uuid4()), 'action': row.name, 'subject': subject, 'params': params,
                          'params_hash': params_hash(params), 'scope': row.scope, 'cap': cap, 'plan': plan,
                          'issued': now, 'expires': now + ttl, 'issuer': self.name}  # fmt: skip
                credential = sign(fields, key)
                self._record('granted', verify(credential, key.public_key(), now=now), plan=plan, extra=audit,
                             life=(now, now + ttl))  # fmt: skip
                if plan is not None:
                    write_private(self._kept(credential['id']), json.dumps(credential, sort_keys=True) + '\n')
                issued.append(credential)
            return issued

    def _kept(self, ident: str) -> Path:
        return self.state / 'issued' / f'{ident}.json'

    def unspent(self, plan: object) -> list[dict[str, Any]]:
        """The credentials granted for the plan whose digest is *plan* and never used: delivered AGAIN, as issued.

        THE BOUNDARY. The user's code already authorized exactly these credentials for exactly this plan; fetching
        re-delivers the same signed bytes and never mints, extends or widens a grant -- so no code is asked, and the
        caller is authenticated by the consent account's ForceCommand key, the same door ``register`` rides. It
        returns at most one credential per grant of the plan (the newest live one); none for a grant any of whose
        credentials was USED (the step happened); none that no longer verifies (expired); none of another plan.
        """
        if not full_digest(plan):
            msg = 'fetch-unspent names a plan by its full SHA-256 digest'
            raise ConsentRefused(msg)
        with exclusive(self.state, what='consent fetch-unspent'):
            lines = self.ledger.read_text(encoding='utf-8').splitlines() if self.ledger.is_file() else []
            events = [json.loads(line) for line in lines if line]
            used = {event.get('id') for event in events if event.get('event') == 'used'}
            granted = [event for event in events if event.get('event') == 'granted' and event.get('plan') == plan]
            spent = Counter((event['action'], event['subject']) for event in granted if event['id'] in used)
            public, live, batches = self.public(), defaultdict(list), Counter()
            for event in granted:
                pair, kept = (event['action'], event['subject']), self._kept(event['id'])
                if not kept.is_file():
                    continue
                credential = json.loads(kept.read_text(encoding='utf-8'))
                batches[pair, credential['issued']] += 1  # one code issues each grant of the pair together
                if event['id'] in used:
                    continue
                try:
                    verify(credential, public, now=self.now())
                except ConsentRefused:
                    continue  # expired: never revived
                live[pair].append(credential)
            # One pair is granted once per plan grant naming it (one sha on two hosts: twice). The grants still owed
            # are the most one code issued less the uses registered, so a second code never returns more.
            owed = {pair: max(n for (p, _), n in batches.items() if p == pair) - spent[pair] for pair in live}
            return [
                credential
                for pair, found in live.items()
                for credential in sorted(found, key=lambda c: c['issued'], reverse=True)[: max(owed[pair], 0)]
            ]

    def certify(self, credential: object, public: object, principals: object) -> str:
        """An ssh user certificate over *public* (an OpenSSH key line) for *principals*, riding on *credential*.

        THE BOUNDARY, as :meth:`unspent`'s: the user's code already authorized *credential*; certifying it asks no code
        and spends no use. The certificate lives ``min([ops.ssh_ca] ttl, the credential's remaining life)``, names
        only declared principals, and carries the credential's id as its key id (what the KRL row revokes). The ledger
        records ``certified`` with the id and serial -- never the key.

        Raises:
            ConsentRefused: no CA declared or keyed here, the credential does not verify (or expired), a principal is
                undeclared, or *public* is not one key line.

        """
        ca = self.ca
        if ca is None or not ca.key:
            msg = 'this issuer declares no [ops.ssh_ca] with its key: it signs no ssh certificate'
            raise ConsentRefused(msg)
        given = cast('list[object]', principals) if isinstance(principals, list) else []
        names = [name for name in given if isinstance(name, str)]
        if not names or len(names) != len(given):
            msg = 'ssh-cert names its principals as a non-empty list of account names'
            raise ConsentRefused(msg)
        if undeclared := sorted(set(names) - set(ca.principals)):
            msg = f'principals {undeclared} are not in [ops.ssh_ca] principals {list(ca.principals)}'
            raise ConsentRefused(msg)
        if not isinstance(public, str):
            msg = 'ssh-cert carries the public key as one OpenSSH line'
            raise ConsentRefused(msg)
        with exclusive(self.state, what='consent certify'):
            now = self.now()
            found = verify(credential, self.public(), now=now)
            if (left := found.expires - now) <= 0:
                msg = f'the credential expired {-left:.0f} s ago; a new code issues another'
                raise ConsentRefused(msg)
            key = _private_at(Path(ca.key), 'ssh CA', 'consent ca-keygen')
            serial = secrets.randbits(63)
            try:
                cert = sign_certificate(key, public, key_id=found.id, principals=names, now=now,
                                        ttl=min(ca.ttl, left), serial=serial)  # fmt: skip
            except (CertRefused, ValueError) as bad:
                msg = f'the public key is not one OpenSSH key line: {type(bad).__name__}'
                raise ConsentRefused(msg) from bad
            line = {'event': 'certified', 'id': found.id, 'action': found.action, 'subject': found.subject,
                    'serial': serial, 'principals': sorted(names)}  # fmt: skip
            self.ledger.parent.mkdir(parents=True, exist_ok=True)
            with self.ledger.open('a', encoding='utf-8') as out:
                out.write(json.dumps(line, sort_keys=True) + '\n')
            return cert

    def spent(self, ids: object) -> list[str]:
        """Which of *ids* the ledger records a use of: what a runner asks before it deletes a local credential."""
        if not isinstance(ids, list) or not all(isinstance(ident, str) for ident in ids):
            msg = 'spent asks about a list of credential ids'
            raise ConsentRefused(msg)
        with exclusive(self.state, what='consent spent'):
            lines = self.ledger.read_text(encoding='utf-8').splitlines() if self.ledger.is_file() else []
            used = {event.get('id') for event in map(json.loads, filter(None, lines)) if event.get('event') == 'used'}
        return [ident for ident in ids if ident in used]

    def register(self, credential: object, amount: int = 1) -> int | None:
        """Record one irreversible use of *credential*; the campaign's remaining cap, ``None`` for a single one.

        Raises:
            ConsentRefused: the credential does not verify, a single one was already used, or the spend is over cap.

        """
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
            msg = 'a use spends a positive integer amount'
            raise ConsentRefused(msg)
        with exclusive(self.state, what='consent register'):
            found = verify(credential, self.public(), now=self.now())
            uses = [event for event in self._events(found.id) if event.get('event') == 'used']
            if found.cap is None:
                if uses or amount != 1:
                    msg = f'single-use credential {found.id} was already used' if uses else 'a single use spends 1'
                    raise ConsentRefused(msg)
                self._record('used', found, 1)
                return None
            spent = sum(int(event.get('amount', 0)) for event in uses)
            if spent + amount > found.cap:
                msg = f'campaign {found.id} has {found.cap - spent} of {found.cap} left; {amount} asked'
                raise ConsentRefused(msg)
            self._record('used', found, amount)
            return found.cap - spent - amount
