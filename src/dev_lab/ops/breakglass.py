"""BREAK-GLASS, SERVER SIDE: merge PRs past the forge's protection inside a wave the user consented to.

User rulings 2026-11-03: a local agent session may run it, only under the user's authorization. Since 2026-11-07 that
authorization is a ``breakglass.wave`` CONSENT CREDENTIAL (:mod:`dev_lab.ops.consent`) the user granted with their
cluster code at the issuer: it opens a WAVE (:mod:`dev_lab.ops.wave`) bounded by its signed params; merges
inside it need none, and this server -- never the client -- sends the wave's summary through the configuration's
``[alerts]`` when it ends.
The client is ``forge pr breakglass`` / ``forge breakglass open|close|ack|status|audit``
(:mod:`dev_lab.dev.forgebreakglass`); the transport is the restricted account's ssh ForceCommand,
whose key authorizes nothing by itself.

EVERY FORGE OF THE FAMILY (user ruling 2026-11-04). Each served repo is reached on ITS forge -- Gitea or GitHub, the
backend its URL's host selects (:mod:`dev_lab.ops.breakglassforge`, over :mod:`dev_lab.dev.forgework`) -- as that
forge's ONE break-glass identity (``[ops.breakglass.tokens]``). The repo's integration branch is read from its
declaration on the forge (:func:`dev_lab.dev.reviewgate.manifest_at` at the PR's BASE branch, the one the merge
lands on -- never the default branch, which may be a data commit that declares nothing), so a repo this host never
clones is served as well as one it promotes. The identity must be able to bypass the branch's protection:
on GitHub a user the ruleset lists as a bypass actor
(or a repository admin where classic protection does not enforce on administrators);
on Gitea an account the protection's merge whitelist admits, or an admin.

One request is one JSON line with an ``action``:

* ``open {credential}`` -- audited, never alerted (the user granted the credential); refused while a wave is open
  (never because an earlier audit is unacknowledged). The credential's params ``hours`` and ``max_merges`` may be
  anything up to ``wave_ceiling`` / ``max_merges_max`` (``0`` = no ceiling) -- above a ceiling it is REFUSED naming
  it, never clamped, and before its use is registered, so it is not spent. Then it verifies offline and its ONE use
  is registered with the issuer (:func:`dev_lab.ops.consent.client.redeem`): an issuer that cannot be reached refuses;
* ``merge {repo, pr, head, reason}`` (``repo`` is ``<host>/<owner>/<name>``) -- refused outside an open wave, past
  the cap, for a repo not in
  ``[ops.breakglass] repos``, a short reason, a declaration the forge cannot serve, a PR not open, not into the repo's
  declared integration branch, whose head is not the one shown, or that carries the ``hold`` label (user ruling
  D48, 2026-11-17: refused naming ``forge pr release <N>``, :mod:`dev_lab.dev.forgehold`), or while landing is paused
  (D132, :mod:`dev_lab.dev.forgepause`; a ``promote`` too) -- NEVER for its tests
  (user ruling 2026-11-11: the wave waives them too): unrun, pending or red, it merges, and its test state at
  merge time (:func:`dev_lab.ops.wave.tests_at`) is
  named in the comment, the audit line and the wave's summary. A red naming a failure subject the base's same red
  does not (:mod:`dev_lab.dev.failprint`, finding D13) is admitted ON RECORD too (user ruling D18, 2026-11-17): the
  new subjects join that test state by name; then merge at that head with a
  ``Break-Glass: <reason>`` trailer (so :func:`dev_lab.dev.breakglass.notices` opens the follow-up issue every use
  owes), RE-READ the integration branch and comment ``merged`` only when it holds the head -- else ``NOT MERGED``
  with its cause, and refused (:mod:`dev_lab.ops.breakglassrecord`) -- and audit ``(repo, pr, head, reason)`` under
  the id of the consent credential that opened the wave -- the
  wave's one grant has no subject, so each use is tied to it here; the merge that reaches the cap ends the wave.
  ``at`` (optional, ``pr breakglass N --at <sha>``, v1 #3315) names the head's ancestor that lands instead of the
  head: an integration branch moves every few minutes, so the commit a review judged is rarely the head at wave
  time. Its tests are read at *at*, a merge commit of *at* recording ``Landed: <at>`` is pushed to the integration
  branch by the break-glass identity (:func:`dev_lab.ops.breakglassforge.merge_at`; one *at* the head does not
  descend from is refused naming its door), and the PR stays OPEN, its comment naming the commits still on it;
* ``promote {repo, sha, reason}`` -- the user's EMERGENCY trunk move (``integrate promote <sha> --breakglass``):
  refused outside an open wave, for a repository not served, a short reason, a sha off the integration branch or a
  trunk it does not fast-forward; else a NON-FORCED push of the trunk by the break-glass identity (the trunk
  ruleset's ``always`` bypass actor), counted as one of the wave's merges and audited with the parts state read
  then. Nothing is posted: no passing status is ever fabricated;
* ``close`` -- end the open wave; ``ack {id?, by}`` -- record who acknowledged an audit (the oldest unacknowledged
  when no id), no code;
* ``status {params?}`` -- every wave's state; with ``params`` (``hours``, ``max_merges``) it first judges them by
  ``open``'s own ceilings, so ``forge breakglass open --preflight`` refuses a bound before any code is asked; the
  answer (and every refusal) names the dev-lab sha the server runs, and with params says it judged them
  (:func:`dev_lab.ops.request.version_line`), so a client refuses an old server that ignores them;
  :meth:`Server.tick` (a timer) ends an expired wave and resends a summary no channel delivered.

ALERTS (user rulings 2026-11-04, "one final acceptance is enough"): a wave sends ONE alert -- its summary (id, the
opening key, the window, every merge with its full head and reason) when it ENDS, and only if it merged; opening, each
merge and an empty wave are audited only, and nothing reminds. Delivery is recorded on the wave (``summarized``), so
the summary goes once however often the tick runs. Refusals, failures and a lockout still alert: they are no merge.

ONE COMMENT PER (PR, HEAD, CAUSE) (:mod:`dev_lab.ops.notices`): a ``NOT MERGED`` the sweep would repeat every tick
(#1724) is posted once; the audit still records each try.

AUTO-LAND ON REVIEW (PROPOSED, OFF until the user's receipt; :mod:`dev_lab.ops.autoland`): with
``[ops.breakglass.autoland] enabled``, the tick also lands -- outside any wave -- each PR whose reviewed head clears
every gate (:mod:`dev_lab.ops.autolandsweep`), through the same admission as a merge (served, open, into
integration, at the head shown, not paused, not held), and says once per (PR, head, missing gates) what holds the rest.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from lab_commons.log import emit

from dev_lab.dev.breakglass import BREAK_GLASS
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehold import HOLD_LABEL, RELEASE_DOOR, is_held
from dev_lab.dev.forgemerge import hidden_reds
from dev_lab.dev.forgemergecall import MergeRefused
from dev_lab.dev.forgepause import refusal
from dev_lab.dev.hostedparts import pull_request_parts
from dev_lab.dev.lanepolicy import FAMILY_INTEGRATION, Policy, policy_from
from dev_lab.dev.roles import RELOCK, TESTS, roles_of_url
from dev_lab.ops import relockwatch
from dev_lab.ops import request as requests
from dev_lab.ops import wave as waves
from dev_lab.ops.autoland import Missing, Roster
from dev_lab.ops.autolandsweep import sweep as autoland_sweep

if TYPE_CHECKING:
    from dev_lab.ops.autolandsweep import Reviewed
from dev_lab.ops.breakglassforge import Forge, NotAncestor, NotFastForward
from dev_lab.ops.breakglassrecord import judged, merged_text, not_merged_text
from dev_lab.ops.config import Breakglass, OpsConfig, repo_name
from dev_lab.ops.configcheck import LABEL
from dev_lab.ops.consent.client import Register, redeem
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.notices import Notices, cause_key
from dev_lab.ops.statelock import StateBusy, exclusive
from dev_lab.ops.wave import merged_label, tests_at
from dev_lab.ops.wavesweep import policy_at_base, sweep

__all__ = ['BreakglassRefused', 'ConsentWanted', 'Held', 'HeldBack', 'Paused', 'Server', 'merge_message']

_HOUR = 3600.0


class BreakglassRefused(RuntimeError):
    """The request was refused; the message is what the client prints."""


class HeldBack(BreakglassRefused):
    """A label holds the PR back (or its labels cannot be read); the sweep skips it, logged once per wave."""


class ConsentWanted(HeldBack):
    """The PR touches a boundary key (or its labels cannot be read): it lands only by its own consent."""


class Held(HeldBack):
    """The PR carries the hold label (:mod:`dev_lab.dev.forgehold`): it lands only once released."""


def _labels_admit(forge: Forge, pr: int) -> None:
    """Refuse PR *pr* while it carries :data:`LABEL` or the hold label, or when its labels cannot be read."""
    try:
        carried = forge.labels(pr)
    except (ForgeCallFailed, KeyError, TypeError, ValueError) as unread:
        msg = f'#{pr} labels cannot be read, so it may touch a boundary key: {str(unread).splitlines()[0]}'
        raise ConsentWanted(msg) from unread
    if LABEL in carried:
        msg = f'#{pr} is labeled {LABEL}: it touches a boundary key and lands only by its own consent'
        raise ConsentWanted(msg)
    if is_held(carried):  # D48: break-glass honors the hold, as the merge tick does
        msg = f'#{pr} is held (label `{HOLD_LABEL}`): release it with `{RELEASE_DOOR.format(n=pr)}` first'
        raise Held(msg)


class Paused(HeldBack):
    """Landing is paused (:mod:`dev_lab.dev.forgepause`, D132): nothing lands, by hand or swept, until resumed."""


def _pause_admit(forge: Forge) -> None:
    """Refuse every landing while *forge*'s repository stands paused, naming who, why, since when and the door."""
    if (stop := forge.paused()) is not None:
        raise Paused(refusal(stop))


#: The merge-commit trailer naming the commit a ``merge`` with ``at`` landed.
LANDED: Final = 'Landed'


def merge_message(pr: int, integration: str, reason: str, wave: str, at: str = '') -> str:
    """The merge commit's message: what it is, then the ``Break-Glass`` trailer -- and ``Landed: <at>`` when named."""
    landed = f'\n{LANDED}: {at}' if at else ''
    return f'chore(merge): break-glass #{pr} into {integration} (wave {wave})\n\n{BREAK_GLASS}: {reason}{landed}\n'


#: The trailer of an auto-landed merge commit (no ``Break-Glass``: no wave was used, so no follow-up is owed).
AUTO_LAND: Final = 'Auto-Land'


def autoland_message(pr: int, integration: str, reason: str) -> str:
    """An auto-landed merge commit's message: what it is, then the ``Auto-Land`` trailer."""
    return f'chore(merge): auto-land #{pr} into {integration} (reviewed)\n\n{AUTO_LAND}: {reason}\n'


def _bounds(params: object, role: Breakglass) -> tuple[float, int]:
    """The window and merge cap *params* carry, refused outside the role's ceilings.

    The ONE bounds judge: ``open`` runs it on the credential's params before the use is registered, and ``status``
    on a preflight's params before the user is asked for a code -- so a green preflight never meets a ceiling later.
    """
    if not isinstance(params, dict) or set(params) != {'hours', 'max_merges'}:
        msg = 'the credential carries no breakglass.wave params (hours, max_merges)'
        raise BreakglassRefused(msg)
    hours, cap = params['hours'], params['max_merges']
    if isinstance(hours, bool) or not isinstance(hours, int | float) or not 0 < hours * 3600 <= role.wave_ceiling:
        msg = (
            f'{hours!r} h is outside the ceiling (0, wave_ceiling = {role.wave_ceiling / 3600:g} h]: '
            'ask for fewer --hours'
        )
        raise BreakglassRefused(msg)
    ceiling = role.max_merges_max or None
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0 or (ceiling and not 0 < cap <= ceiling):
        msg = (
            f'{cap!r} merge(s) is outside the ceiling max_merges_max = {role.max_merges_max}: '
            'ask for fewer --max-merges'
        )
        raise BreakglassRefused(msg)
    return float(hours), cap


@dataclass
class Server:
    """The role over one configuration; *forge_for* builds the forge of a repo URL, *alert* sends ``(title, body)``.

    Every request, and each step of a tick that reads or writes the waves, runs under the role's one exclusive lock
    (:mod:`dev_lab.ops.statelock`), so the waves are read and written by one session at a time. The tick's forge
    reads run OUTSIDE it (hosts-config #149/#150, 2026-12-04: a tick sweeping every served repo held it past a
    request's wait, and the request crashed). *consent_key* verifies a ``breakglass.wave`` credential and
    *register* records its one use with the issuer (:mod:`dev_lab.ops.consent`).
    """

    config: OpsConfig
    forge_for: Callable[[str], Forge]
    #: Sends ``(title, body)``; returns whether ANY channel delivered it.
    alert: Callable[[str, str], bool]
    now: Callable[[], float]
    consent_key: Ed25519PublicKey
    register: Register
    #: The fingerprint of the ssh key this session authenticated with (:mod:`dev_lab.ops.sshkey`), ``''`` unknown.
    key: str = ''
    #: The dev-lab sha this server runs (:func:`dev_lab.ops.upgrade.running_commit`), ``''`` unknown.
    version: str = ''

    @property
    def role(self) -> Breakglass:
        """The ``[ops.breakglass]`` table; refused when the config does not enable it."""
        if self.config.breakglass is None:
            msg = f'{self.config.path} enables no [ops.breakglass]'
            raise BreakglassRefused(msg)
        return self.config.breakglass

    @property
    def state(self) -> Path:
        """The role's state directory."""
        return Path(self.role.state)

    def _audit(self, line: dict[str, Any]) -> None:
        log = Path(self.role.log)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('a', encoding='utf-8') as out:
            stamp = datetime.now(UTC).isoformat(timespec='seconds')
            out.write(json.dumps({'at': stamp, 'key': self.key, **line}) + '\n')

    def _announce(self, line: dict[str, Any], title: str, body: str) -> None:
        """Audit *line* FIRST, then alert; a failed alert is audited and never aborts the request."""
        self._audit(line)
        self._send(title, body)

    def _send(self, title: str, body: str) -> bool:
        """Alert; whether any channel delivered. A failure is audited, never fatal."""
        try:
            delivered = self.alert(title, body)
        except (OSError, ValueError, RuntimeError) as failed:  # a channel failure is recorded, never fatal
            self._audit({'outcome': f'alert failed: {type(failed).__name__}: {failed}', 'title': title})
            return False
        if not delivered:
            self._audit({'outcome': 'alert failed: no channel delivered', 'title': title})
        return delivered

    def _current(self) -> waves.Wave | None:
        """The open wave, else ``None``; an expired one is closed first (so it is never merged into)."""
        for wave in waves.held(self.state):
            if wave.state(self.now()) == 'expired':
                self._close(wave)
            elif wave.state(self.now()) == 'open':
                return wave
        return None

    def _close(self, held: waves.Wave) -> str:
        held.closed = min(self.now(), held.expires)
        waves.save(self.state, held)
        text = waves.report(self.state, held)
        self._audit({'wave': held.id, 'outcome': 'closed', 'merges': len(held.merges)})
        self._summarize(held)
        return text

    def _summarize(self, held: waves.Wave) -> None:
        """Send an ended wave's ONE summary, unless one was delivered or it merged nothing (then it is logged only)."""
        if not held.merges or held.summarized is not None:
            return
        if self._send(f'break-glass wave {held.id} ended: AUDIT AND ACKNOWLEDGE', waves.report(self.state, held)):
            held.summarized = self.now()
            waves.save(self.state, held)
            self._audit({'wave': held.id, 'outcome': 'summarized'})

    def handle(self, line: str) -> str:
        """Parse, then judge and perform one request under the role lock.

        Refusals (a malformed request included) are audited, alerted and raised as :class:`BreakglassRefused`; an
        internal failure is audited and alerted too, and re-raised as itself -- never relabeled. A lock another
        session held past its wait (:class:`~dev_lab.ops.statelock.StateBusy`) is audited and re-raised, never
        alerted: nothing was done, and the client sends it again.
        """
        try:
            parsed = requests.parse(line)
        except requests.Malformed as bad:
            refused = BreakglassRefused(f'malformed request: {bad}')
            self._announce({'action': '?', 'outcome': f'refused: {refused}'}, 'break-glass REFUSED', str(refused))
            raise refused from bad
        verbs: dict[str, Callable[[Any], str]] = {
            'open': self._open, 'merge': self._merge, 'promote': self._promote, 'close': self._close_verb,
            'ack': self._ack, 'status': self._status,
        }  # fmt: skip
        try:
            with exclusive(self.state):
                return verbs[parsed.action](parsed.fields)
        except StateBusy as busy:
            self._audit({'action': parsed.action, 'outcome': f'busy: {busy}'})
            raise
        except BreakglassRefused as refused:
            line_ = {'action': parsed.action, 'outcome': f'refused: {refused}'}
            self._announce(line_, f'break-glass {parsed.action} REFUSED', str(refused))
            raise
        except Exception as failed:
            line_ = {'action': parsed.action, 'outcome': f'failed: {type(failed).__name__}: {failed}'}
            self._announce(line_, f'break-glass {parsed.action} FAILED', f'{type(failed).__name__}: {failed}')
            raise

    def _open(self, asked: requests.Open) -> str:
        if (held := self._current()) is not None:
            msg = f'wave {held.id} is open: use it, or close it first'
            raise BreakglassRefused(msg)
        hours, cap = _bounds(
            asked.credential.get('params'), self.role
        )  # before the use is registered: a refusal spends nothing
        try:
            granted = redeem(asked.credential, action='breakglass.wave', subject=None, key=self.consent_key,
                             register=self.register, now=self.now())  # fmt: skip
        except ConsentRefused as refused:
            raise BreakglassRefused(str(refused)) from refused
        now = self.now()
        stamp = datetime.fromtimestamp(now, UTC).strftime('%Y%m%dT%H%M%SZ')
        opened = waves.Wave(stamp, now, now + hours * _HOUR, cap, key=self.key, consent=granted.id)
        waves.save(self.state, opened)
        said = f'wave {opened.id} open for {hours:g} h' + (f', at most {cap} merge(s)' if cap else '')
        self._audit({'wave': opened.id, 'outcome': 'opened', 'hours': hours, 'max_merges': cap,
                     'consent': granted.id})  # fmt: skip
        return said

    def _merge(self, asked: requests.Merge) -> str:
        if (held := self._current()) is None:
            msg = 'no break-glass wave is open: the user opens one (forge breakglass open, with their code)'
            raise BreakglassRefused(msg)
        repo, pr, reason, at = asked.repo, asked.pr, asked.reason, asked.at
        head = asked.landed  # what lands, and what its tests, the re-read branch and the record judge
        forge, policy = self._admit(asked)
        integration = policy.integration
        hidden = hidden_reds(forge.fingerprints, head, integration, posted := forge.statuses(head))
        by = roles_of_url(self.role.repo(repo) or repo).kind(TESTS)
        hosted = pull_request_parts(forge.declaration(integration))
        tests = tests_at(posted, head, tests=by, systems=policy.merge_systems, hosted=hosted)
        tests += f'; {hidden}' if hidden else ''  # D18: on record
        deleted, failed = '', None
        message = merge_message(pr, integration, reason, held.id, at)
        try:
            if at:
                forge.merge_at(pr, sha=at, integration=integration, message=message)
            else:
                deleted = forge.merge(pr, head=head, message=message)
        except NotAncestor as off:
            raise BreakglassRefused(str(off)) from off
        except (OSError, ValueError) as error:  # judged by the re-read branch below, never by the call's answer
            failed = error
        tip, cause = judged(forge.contains, integration, head, failed)
        if cause:  # the branch does not hold it: said so ONCE on the PR, then refused (MergeRefused: cause and door)
            self._notice(
                forge, pr, key=cause_key(repo, pr, head, cause), body=not_merged_text(held.id, head, integration, cause)
            )
            if failed is None or isinstance(failed, MergeRefused):
                raise BreakglassRefused(cause if failed is None else str(failed)) from failed
            raise failed
        held.merges.append(waves.Merge(repo, pr, head, reason, self.now(), self.key, tests))
        waves.save(self.state, held)
        said = f'{merged_label(tests)} {repo}#{pr} at {head[:12]} into {integration} (wave {held.id})'
        said += f'; {deleted}' if deleted else ''
        self._audit({'wave': held.id, 'outcome': 'merged', 'consent': held.consent, 'repo': repo, 'pr': pr,
                     'head': asked.head, 'landed': head, 'reason': reason, 'tests': tests,
                     'tip': tip})  # fmt: skip
        body = merged_text(held.id, head, integration, tip, label=merged_label(tests), reason=reason, tests=tests)
        if at and at != asked.head:
            body += (f'\n\n#{pr} stays OPEN: the commits after {at[:12]} up to {asked.head[:12]} remain on its '
                     'branch; land them by their own review (or close the PR when nothing is left)')  # fmt: skip
        said += '' if self._comment(forge, pr, body) else '; its PR comment failed (audited)'
        folds = forge.clean_folds(pr, landed_as=tip, policy=policy)  # never undoes the merge: a failure is its line
        self._audit({'wave': held.id, 'pr': pr, 'outcome': 'folds', 'folds': folds, 'tip': tip})
        said += f'; {folds}'
        if held.full():
            self._close(held)
            said += f'; the cap of {held.max_merges} ended the wave'
        return said

    def _notice(self, forge: Forge, pr: int, *, key: str, body: str) -> bool:
        """Post *body* only the first time *key* (:func:`~dev_lab.ops.notices.cause_key`) is said."""
        if not Notices(self.state / 'notices.json').fresh(key):
            self._audit({'pr': pr, 'outcome': f'notice already said: {key}'})
            return False
        return self._comment(forge, pr, body)

    def _comment(self, forge: Forge, pr: int, body: str) -> bool:
        """Post *body* on PR *pr*; a failure is audited and never undoes what the branch holds."""
        try:
            forge.comment(pr, body)
        except OSError as failed:
            self._audit({'pr': pr, 'outcome': f'comment failed: {type(failed).__name__}: {failed}', 'body': body})
            return False
        return True

    def _promote(self, asked: requests.Promote) -> str:
        """Fast-forward a served repository's trunk to an integration commit past its parts, inside the open wave.

        The trunk and integration branch are the ones the promoted commit declares. The push is non-forced, by the
        break-glass identity (the trunk ruleset's bypass actor); nothing is posted to the forge, so no passing status
        is fabricated -- the parts state read now is the audit's record.
        """
        if (held := self._current()) is None:
            msg = 'no break-glass wave is open: the user opens one (forge breakglass open, with their code)'
            raise BreakglassRefused(msg)
        url = self.role.repo(asked.repo)
        if url is None:
            msg = f'{asked.repo} is not a repository this host serves'
            raise BreakglassRefused(msg)
        if len(asked.reason) < self.role.min_reason:
            msg = f'a reason of at least {self.role.min_reason} characters is required'
            raise BreakglassRefused(msg)
        forge = self.forge_for(url)
        _pause_admit(forge)
        try:
            policy = policy_from(forge.declaration(asked.sha), f'{asked.repo}@{asked.sha[:12]}:pyproject.toml')
        except ValueError as unread:
            raise BreakglassRefused(str(unread)) from unread
        by, hosted = roles_of_url(url).kind(TESTS), pull_request_parts(forge.declaration(asked.sha))
        parts = tests_at(forge.statuses(asked.sha), asked.sha, tests=by, systems=policy.merge_systems, hosted=hosted)
        try:
            old = forge.fast_forward(policy.trunk, policy.integration, asked.sha)
        except NotFastForward as refused:
            raise BreakglassRefused(str(refused)) from refused
        held.merges.append(waves.Merge(asked.repo, 0, asked.sha, asked.reason, self.now(), self.key, parts,
                                       policy.trunk))  # fmt: skip
        waves.save(self.state, held)
        said = f'promoted {asked.repo} {policy.trunk} {old[:12]} -> {asked.sha[:12]} (wave {held.id}); parts: {parts}'
        self._audit({'wave': held.id, 'outcome': 'promoted', 'consent': held.consent, 'repo': asked.repo,
                     'trunk': policy.trunk, 'from': old, 'sha': asked.sha, 'reason': asked.reason,
                     'parts': parts})  # fmt: skip
        if held.full():
            self._close(held)
            said += f'; the cap of {held.max_merges} ended the wave'
        return said

    def _admit(self, asked: requests.Merge) -> tuple[Forge, Policy]:
        url = self.role.repo(asked.repo)
        if url is None:
            msg = f'{asked.repo} is not a repository this host serves'
            raise BreakglassRefused(msg)
        if len(asked.reason) < self.role.min_reason:
            msg = f'a reason of at least {self.role.min_reason} characters is required'
            raise BreakglassRefused(msg)
        forge = self.forge_for(url)
        state, base, found = forge.pull(asked.pr)
        if state != 'open':
            msg = f'#{asked.pr} is {state}, not open'
            raise BreakglassRefused(msg)
        try:
            policy = policy_at_base(forge, base, asked.repo)
        except ValueError as unread:
            raise BreakglassRefused(str(unread)) from unread
        if base != policy.integration:
            msg = f'#{asked.pr} targets {base}, not the integration branch {policy.integration}'
            raise BreakglassRefused(msg)
        if found != asked.head:
            msg = f'#{asked.pr} head is {found[:12]}, not the {asked.head[:12]} you were shown: re-run the verb'
            raise BreakglassRefused(msg)
        _pause_admit(forge)
        _labels_admit(forge, asked.pr)
        return forge, policy

    def _close_verb(self, _asked: None) -> str:
        held = self._current()
        return self._status(None) if held is None else self._close(held)

    def _ack(self, asked: requests.Ack) -> str:
        self._current()
        waiting = [wave for wave in waves.held(self.state) if wave.state(self.now()) == 'audit']
        found = next((wave for wave in waiting if wave.id == asked.id or not asked.id), None)
        if found is None:
            msg = f'no wave {asked.id} awaits acknowledgement' if asked.id else 'no wave awaits acknowledgement'
            raise BreakglassRefused(msg)
        found.acked, found.acked_by = self.now(), asked.by
        waves.save(self.state, found)
        self._audit({'wave': found.id, 'outcome': 'acknowledged', 'by': found.acked_by})
        return f'wave {found.id} acknowledged by {found.acked_by}'

    def _status(self, asked: requests.Status | None) -> str:
        params = None if asked is None else asked.params
        if params is not None:
            _bounds(params, self.role)  # a preflight: the ceilings open will judge, judged before any code
        self._current()
        listed = [f'wave {w.id}: {w.state(self.now())}, {len(w.merges)} merge(s)' for w in waves.held(self.state)]
        return '\n'.join([requests.version_line(self.version, params), *(listed or ['no wave'])])

    def tick(self) -> str:
        """The timer's step: land what is green, end an expired wave, resend unsent summaries.

        An open wave lands each green, non-draft PR it serves (:mod:`dev_lab.ops.wavesweep`) through :meth:`_merge`.
        Only each wave read and each landing hold the role lock; the sweep's forge reads between them do not, so a
        request waits for one landing at most, never for the whole sweep.
        """
        landed = sweep(self.role.repos, self.forge_for, wave=self._locked_open_id, land=self._locked_land,
                       refused=BreakglassRefused)  # fmt: skip
        landed += self._autoland()
        watched = self._watch_relocks()
        with exclusive(self.state):
            for wave in waves.held(self.state):
                if wave.closed is not None:
                    self._summarize(wave)
            return '\n'.join([*landed, *watched, self._status(None)])

    def _autoland(self) -> list[str]:
        """The auto-land sweep (PROPOSED) when the host file enables it; nothing read while it is OFF."""
        roster = Roster.from_table(self.role.autoland)
        if not roster.enabled:
            return []
        # pyright reads Forge's ``fingerprints`` Callable attribute as a bound method; ClientForge serves Reviewed
        reviewed = cast('Callable[[str], Reviewed]', self.forge_for)
        return autoland_sweep(self.role.repos, reviewed, roster, land=self._locked_autoland,
                              wait=self._autoland_wait, refused=BreakglassRefused)  # fmt: skip

    def _autoland_wait(self, repo: str, pr: int, head: str, integration: str, missing: list[Missing]) -> None:
        """Say ONCE per (PR, head, missing gates) what holds *head*; the next tick re-judges it silently."""
        url = self.role.repo(repo)
        if url is None:
            return
        gates = ', '.join(one.gate for one in missing)
        if not Notices(self.state / 'notices.json').fresh(cause_key(repo, pr, head, f'autoland waits: {gates}')):
            return
        body = '\n'.join([f'AUTO-LAND (PROPOSED) of {head[:12]} into {integration} waits:',
                          *(f'- {one.gate}: {one.why}' for one in missing),
                          'Gates: docs-src/dev/integration.md "Auto-land on review" (dev-lab).'])  # fmt: skip
        self._comment(self.forge_for(url), pr, body)
        self._audit({'repo': repo, 'pr': pr, 'head': head, 'outcome': f'autoland waits: {gates}'})

    def _locked_autoland(self, asked: requests.Merge) -> str | None:
        with exclusive(self.state):
            try:
                return self._autoland_merge(asked)
            except HeldBack as wanted:
                self._audit({'repo': asked.repo, 'pr': asked.pr, 'outcome': f'autoland skipped: {wanted}'})
                return None

    def _autoland_merge(self, asked: requests.Merge) -> str:
        """Land a head every auto-land gate cleared: :meth:`_admit`, the forge merge, the re-read branch the judge."""
        forge, policy = self._admit(asked)
        integration, head, pr = policy.integration, asked.head, asked.pr
        failed: Exception | None = None
        deleted = ''
        try:
            deleted = forge.merge(pr, head=head, message=autoland_message(pr, integration, asked.reason))
        except (OSError, ValueError) as error:  # judged by the re-read branch below, never by the call's answer
            failed = error
        tip, cause = judged(forge.contains, integration, head, failed)
        if cause:
            text = f'AUTO-LAND of {head[:12]} into {integration} NOT MERGED: {cause}'
            self._notice(forge, pr, key=cause_key(asked.repo, pr, head, cause), body=text)
            raise BreakglassRefused(cause)
        self._audit({'outcome': 'auto-landed', 'repo': asked.repo, 'pr': pr, 'head': head, 'tip': tip,
                     'reason': asked.reason})  # fmt: skip
        said = f'auto-landed {asked.repo}#{pr} at {head[:12]} into {integration} ({integration} at {tip[:12]})'
        self._comment(forge, pr, f'AUTO-LAND of {head[:12]} into {integration}, merged ({integration} at {tip[:12]}). '
                                 f'Reason: {asked.reason}')  # fmt: skip
        folds = forge.clean_folds(pr, landed_as=tip, policy=policy)
        return '; '.join(one for one in (said, deleted, folds) if one)

    def _watch_relocks(self) -> list[str]:
        """RELOCK-IS-CURRENT (PROPOSED, :mod:`dev_lab.ops.relockwatch`) over every served repo; never fatal.

        Outside the role lock: its forge reads are the sweep's kind, and its own record is the tick's alone.
        """
        try:
            repos = [relockwatch.Repo(repo_name(url), roles_of_url(url).kind(RELOCK), self.forge_for(url))
                     for url in self.role.repos]  # fmt: skip
            return relockwatch.watch(
                repos, state=self.state, now=self.now(), alert=self._send,
                integration_of=lambda one: policy_from(one.declaration(FAMILY_INTEGRATION), 'pyproject').integration,
            )  # fmt: skip
        except (OSError, ValueError) as failed:
            return [f'[relockwatch] did not run: {type(failed).__name__}: {failed}']

    def _sweep_land(self, asked: requests.Merge) -> str | None:
        """:meth:`_merge` for the sweep; a PR a label holds back (consent, hold) is ``None``, logged once per wave."""
        try:
            return self._merge(asked)
        except HeldBack as wanted:
            held = self._current()
            if held is not None and (seen := f'{asked.repo}#{asked.pr}') not in held.held_back:
                held.held_back.append(seen)
                waves.save(self.state, held)
                emit(f'[breakglass] wave {held.id}: {seen} skipped: {wanted}', err=True)
                self._audit({'wave': held.id, 'outcome': f'skipped: {wanted}', 'repo': asked.repo, 'pr': asked.pr})
            return None

    def _locked_land(self, asked: requests.Merge) -> str | None:
        with exclusive(self.state):
            return self._sweep_land(asked)

    def _locked_open_id(self) -> str | None:
        with exclusive(self.state):
            return self._open_id()

    def _open_id(self) -> str | None:
        held = self._current()
        return None if held is None else held.id
