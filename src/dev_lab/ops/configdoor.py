"""``config apply``: the ONE door through which a host's supervise configuration changes (user ruling 2026-11-08).

After the lockdown no account edits ``/etc/dev-lab/supervise.toml`` by hand: the ``ops`` account may run this door
through its fixed sudo line, and the door decides what a change may touch. Routine knobs (repo lists, schedules,
thresholds, retention) change on the operator's word alone; every other key is the SECURITY BOUNDARY -- what runs as
root, as whom, who may log in and how -- and changes only with a ``ops.config`` consent credential the user granted
with their code, whose ``subject`` is the SHA-256 of exactly the candidate file (so it consents to that text, not to
"some change").

The list of routine keys is an ALLOWLIST (:data:`ROUTINE`): a key no pattern names is boundary, so a new table is
guarded until somebody argues it routine. Why so narrow: the configuration renders the sudoers line, the units' users
and interpreters and the probe commands, so a free hand on it is a free hand on root.

An accepted candidate is loaded by the CURRENT code before anything is written, the live file is backed up beside
itself, the candidate replaces it atomically, and the install self-check (:func:`dev_lab.ops.upgrade.checks`) runs;
a failed check restores the backup. The printed diff names keys, never values.

The FAMILY FILE (``[ops.config] family = {file, to}``) rides the same door: every fetch of the host file also takes
``file`` from the same reviewed source and ref (:func:`fetch`), and the door writes it at ``to`` (backup beside it,
mode 0644: it holds no secrets by rule -- the config source's check refuses a secret value in it -- and the judge
reads it as its own account) only when its text changed. A family change is BOUNDARY, never routine: it carries the
family's spend caps and HPC grants, so it needs an ``ops.config`` credential exactly as a boundary host key does, and
the credential's subject binds both texts (:func:`digest`) WHENEVER a family is declared -- changed or not -- so the
subject is a function of the reviewed source alone and an operator derives it with no session on the host
(:func:`local_subject`); ``config tick`` parks a boundary change as ``needs-consent``.

CLIENT KEYS (``[ops.config] clients``, :mod:`dev_lab.ops.clientkeys`): the same clone's development-machine files
yield the derived ``[ops.clients]`` the candidate carries (:func:`with_clients`), so the subject covers them and
authorizing a new workstation is one reviewed line in its own host file plus one ``ops.config`` consent here.

FIRST CONTACT (:func:`anchor`): a host whose live file has neither ``[ops.consent]`` nor ``[ops.consent_client]``
can verify no credential, so the table that would let it verify one could never pass the boundary. Exactly that one
table -- nothing else -- is then taken from the REVIEWED source (``[ops.config]``'s merged file, the trust root the
routine tick already uses), never from a local ``--from`` file. Once it exists, changing it is a boundary change.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import tempfile
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev.harness import child_env
from dev_lab.dev.netverb import run_network_verb
from dev_lab.ops import clientkeys

if TYPE_CHECKING:
    from dev_lab.ops.config import ConfigSource

__all__ = [
    'ACTION', 'ANCHOR', 'FAMILY_KEY', 'ROUTINE', 'UNCHANGED', 'Applied', 'ConfigRefused', 'Family', 'Fetched', 'anchor',
    'apply', 'boundary', 'changes', 'digest', 'fetch', 'git_with_env', 'loadable', 'local_subject', 'pending',
    'same_source', 'tick', 'unsettled_subject', 'with_clients',
]  # fmt: skip

#: The consent action a boundary change needs (:mod:`dev_lab.ops.consent.actions`).
ACTION: Final = 'ops.config'

#: The ``[ops.*]`` table a host that verifies nothing yet takes from the reviewed source with no credential.
ANCHOR: Final = 'consent_client'

#: Dotted key patterns (fnmatch) a change may touch WITHOUT consent. Everything else is the security boundary.
ROUTINE: Final[tuple[str, ...]] = (
    'cycle.*',
    'components.disk_usage.*',
    'components.host_pressure.*',
    'components.http_health.*',
    'components.process_monitor.*',
    'components.log_scanner.*',
    'components.heartbeat.*',
    'components.progress_tracker.*',
    'ops.repos',
    'ops.*.repos',
    'ops.*.schedule',
    'ops.*.tick',
    'ops.*.memory_max',
    'ops.*.memory_high',
    'ops.breakglass.min_reason',
    'ops.breakglass.wave_ceiling',
    'ops.breakglass.max_merges_max',
    'ops.backup.keep*',
    'ops.backup.retention*',
)

#: The standing refusal ``config apply --subject`` names when the live file already IS the candidate: a code spent on
#: it would apply nothing (and ``devhost admit`` reads it as "every declared key is already admitted").
UNCHANGED: Final = 'nothing to apply: the live file already is this candidate'

#: The name a family-file change is reported under among the changed (and boundary) keys.
FAMILY_KEY: Final = 'ops.config.family:file'

#: Check name -> argv; each must exit 0 for the applied file to stand.
type Checks = Mapping[str, list[str]]
#: Runs one argv; its exit code and output.
type Runner = Callable[[list[str]], tuple[int, str]]
#: Redeems a credential for ACTION on one subject (:func:`dev_lab.ops.consent.client.redeem`); raises when it does not.
type Redeem = Callable[[Mapping[str, Any], str], object]
#: Runs one argv with extra environment; its exit code and output (the git clone of :func:`fetch`).
type EnvRunner = Callable[[list[str], Mapping[str, str]], tuple[int, str]]


class ConfigRefused(ValueError):
    """The candidate is refused; nothing was written."""


@dataclass(frozen=True)
class Applied:
    """What one apply did: the changed keys, which of them were boundary, and the backup it left."""

    changed: tuple[str, ...]
    boundary: tuple[str, ...]
    backup: Path | None


@dataclass(frozen=True)
class Family:
    """The family file as fetched: its *text*, and the path *to* on this host it is placed at."""

    to: Path
    text: str

    def changed(self) -> bool:
        """Whether the placed file is absent or differs from *text*."""
        return not self.to.is_file() or self.to.read_text(encoding='utf-8') != self.text


@dataclass(frozen=True)
class Fetched:
    """One fetch of the reviewed source: the host file's text, and the family file when ``[ops.config]`` declares it."""

    host: str
    family: Family | None = None


def digest(text: str, family: Family | None = None) -> str:
    """The SHA-256 a consent credential's subject must equal: exactly *text*, and the *family* text when declared.

    Never the host's state (whether the placed family file already matches): the subject depends on the reviewed
    source alone, so :func:`local_subject` derives it off the host.
    """
    if family is None:
        return hashlib.sha256(text.encode('utf-8')).hexdigest()
    bound = f'{text}\0family {family.to.as_posix()}\0{family.text}'
    return hashlib.sha256(bound.encode('utf-8')).hexdigest()


def _flat(table: Mapping[str, Any], prefix: str = '') -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in table.items():
        dotted = f'{prefix}{key}'
        if isinstance(value, Mapping):
            out |= _flat(value, f'{dotted}.')
        else:
            out[dotted] = value
    return out


def changes(old: Mapping[str, Any], new: Mapping[str, Any]) -> tuple[str, ...]:
    """Every dotted key added, removed or changed between two parsed configurations, sorted."""
    before, after = _flat(old), _flat(new)
    return tuple(sorted(key for key in before.keys() | after.keys() if before.get(key, ...) != after.get(key, ...)))


def boundary(changed: tuple[str, ...]) -> tuple[str, ...]:
    """The keys of *changed* no :data:`ROUTINE` pattern admits."""
    return tuple(key for key in changed if not any(fnmatch.fnmatchcase(key, pattern) for pattern in ROUTINE))


def git_with_env(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
    """Run one network git through the retry door with *env* added; ``(exit, its last attempt's output)``.

    The output is returned raw: the caller, which holds the token, redacts it before any refusal repeats it.
    """
    report = run_network_verb(argv, env=child_env(env), timeout=300)
    return report.returncode, report.attempts[-1].output if report.attempts else ''


def _fetch_refusal(source: ConfigSource, status: int, said: str, token: str) -> str:
    """Why the clone of *source* failed: git's last lines (the token redacted) and the door."""
    lines = [line for line in (said.replace(token, '<token>') if token else said).splitlines() if line.strip()]
    told = '; '.join(lines[-3:]) or 'git said nothing'
    return (
        f'fetching {source.source}@{source.ref} failed (git exit {status}: {told}). Door: the account running this '
        f'verb must read a live forge token for {source.source} in {source.token_file} and reach that forge over '
        f'HTTPS; an authentication refusal is a stale token there (renew it), a connection one is the host route'
    )


def fetch(source: ConfigSource, *, run: EnvRunner) -> Fetched:
    """``source.path`` (and ``source.family``'s file) at the tip of ``source.ref``, cloned over HTTPS, read token.

    One clone serves both files. The token goes into the git process's environment as an ``http.extraHeader``
    (``GIT_CONFIG_*``), never on argv; a refusal repeats git's last lines with the token redacted, and names its door.

    Raises:
        ConfigRefused: the clone failed or the declared file is not in it.

    """
    token = Path(source.token_file).read_text(encoding='utf-8').strip()
    env = {
        'GIT_CONFIG_COUNT': '1',
        'GIT_CONFIG_KEY_0': 'http.extraHeader',
        'GIT_CONFIG_VALUE_0': f'Authorization: token {token}',
        'GIT_TERMINAL_PROMPT': '0',
    }
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
        target = Path(scratch) / 'config-source'
        argv = ['git', 'clone', '--quiet', '--depth', '1', '--branch', source.ref, source.source, str(target)]
        status, said = run(argv, env)
        if status != 0:
            raise ConfigRefused(_fetch_refusal(source, status, said, token))
        texts = [_read(target, source, name) for name in (source.path, source.family.get('file'))]
        if where := _clients_declared(texts[0]):  # the REVIEWED file's own declaration, never the live one's
            files = {found.name: found.read_text(encoding='utf-8') for found in (target / where).glob('*.toml')}
            texts[0] = with_clients(texts[0], files, where)
    family = Family(Path(source.family['to']), texts[1]) if source.family else None
    return Fetched(texts[0], family)


#: ``(source url, path, ref)`` -> that file's text at the ref of the source, read off the host (a forge read).
type SourceReader = Callable[[str, str, str], str]
#: ``(source url, directory, ref)`` -> the file names directly in that directory at the ref, read off the host.
type SourceLister = Callable[[str, str, str], list[str]]


def with_clients(text: str, files: Mapping[str, str], where: str) -> str:
    """Host file *text* with ``[ops.clients]`` derived from *files* (the ``*.toml`` of *where*, name -> text).

    Raises:
        ConfigRefused: a file declares a malformed key, or *text* writes the derived table by hand.

    """
    try:
        return clientkeys.fold(text, clientkeys.derive(files), where)
    except ValueError as bad:
        raise ConfigRefused(str(bad)) from bad


def _clients_declared(text: str) -> str:
    """The ``[ops.config] clients`` directory *text* declares; ``''`` when none (or *text* is not TOML yet).

    Read from the CANDIDATE, so the apply that first declares ``clients`` already carries the derived keys: keyed on
    the live table instead, that first apply would drop every workstation key the file stops listing by hand.
    """
    try:
        table = tomllib.loads(text).get('ops', {}).get('config', {})
    except tomllib.TOMLDecodeError:
        return ''
    return str(table.get('clients', '')) if isinstance(table, Mapping) else ''


def _clients_of(source: str, where: str, ref: str, read: SourceReader, listed: SourceLister | None) -> dict[str, str]:
    if listed is None:
        msg = f'[ops.config] clients = {where!r}: the subject needs the listing of {where}/ at {ref}; none was given'
        raise ConfigRefused(msg)
    return {name: read(source, f'{where}/{name}', ref) for name in listed(source, where, ref) if name.endswith('.toml')}


def local_subject(
    source: str, path: str, read: SourceReader, ref: str = 'main', *, listed: SourceLister | None = None
) -> str:
    """``config apply --subject`` of the host whose reviewed file is *path* in *source*, derived HERE.

    The host fetches what its LIVE ``[ops.config]`` declares; the candidate is assumed to declare the same table (the
    reviewed file names its own source, path, ref and family), so the table read at *ref* is followed once to the
    declared ``ref``/``path``; a declaration that still moves, or names another source, is refused: a plan that
    changes ``[ops.config]`` itself is derived by the host. Then :func:`digest` of exactly what :func:`fetch` reads --
    with the derived ``[ops.clients]`` when the table declares ``clients``, read through *listed*.

    Raises:
        ConfigRefused: the file declares no ``[ops.config]``, names another source, or does not settle.

    """
    for _ in range(2):
        text = read(source, path, ref)
        try:
            table = tomllib.loads(text).get('ops', {}).get('config')
        except tomllib.TOMLDecodeError as bad:
            msg = f'{path}@{ref} is not TOML: {bad}'
            raise ConfigRefused(msg) from bad
        if not isinstance(table, Mapping) or not table.get('source') or not table.get('path'):
            msg = f"{path}@{ref} declares no [ops.config] source and path: its subject is the host's to derive"
            raise ConfigRefused(msg)
        if not same_source(str(table['source']), source):
            msg = f'{path}@{ref} names config source {table["source"]}, not {source}: derive it there'
            raise ConfigRefused(msg)
        declared = (str(table['path']), str(table.get('ref', 'main')))
        if declared == (path, ref):
            family = table.get('family') or {}
            placed = Family(Path(family['to']), read(source, family['file'], ref)) if family else None
            if where := _clients_declared(text):
                text = with_clients(text, _clients_of(source, where, ref, read, listed), where)
            return digest(text, placed)
        path, ref = declared
    msg = f'{source}: [ops.config] does not settle on one path and ref (last {path}@{ref})'
    raise ConfigRefused(msg)


def same_source(one: str, other: str) -> bool:
    """Whether two clone URLs name one repository: a trailing ``/`` or ``.git`` is spelling, not another source.

    Measured 2026-11-23: a clone's ``origin`` without the ``.git`` its host file declares refused ``planrun subject``.
    """
    return _bare_url(one) == _bare_url(other)


def _bare_url(url: str) -> str:
    return url.strip().rstrip('/').removesuffix('.git').rstrip('/')


def unsettled_subject(source: str, path: str, read: SourceReader, ref: str = 'main') -> str | None:
    """The subject a host derives for *path* while its LIVE ``[ops.config]`` declares no family yet, else None.

    :func:`local_subject` assumes the live table equals the candidate's. When the candidate declares a ``family`` the
    live table may still lack it (the apply that installs it is the first), and such a host fetches the host file
    alone: :func:`digest` with no family. Exactly then the two derivations differ, so a plan granting only
    :func:`local_subject` stops at run after its code is spent. None when the candidate declares no family.
    """
    table = tomllib.loads(read(source, path, ref)).get('ops', {}).get('config') or {}
    if not isinstance(table, Mapping) or not table.get('family'):
        return None
    return digest(read(source, str(table.get('path', path)), str(table.get('ref', ref))))


def _read(target: Path, source: ConfigSource, name: str | None) -> str:
    if name is None:
        return ''
    if not (found := target / name).is_file():
        msg = f'{source.source}@{source.ref} has no {name}'
        raise ConfigRefused(msg)
    return found.read_text(encoding='utf-8')


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(text)
        Path(temp).chmod(mode)
        Path(temp).replace(path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def loadable(candidate: str, name: str, loads: Callable[[Path], object]) -> None:
    """Load *candidate* with the CURRENT code, as the live file *name* would be; nothing is written.

    ``config apply`` runs it before it redeems a credential, and ``config apply --subject`` before it prints the
    subject a preflight compares -- so a host whose code predates a key the candidate declares answers BLOCKED at
    preflight instead of spending the user's code at run (#555).

    Raises:
        ConfigRefused: the current code refuses the candidate; the remedy is to upgrade the host first.

    """
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
        probe = Path(scratch) / name
        probe.write_text(candidate, encoding='utf-8')
        try:
            loads(probe)
        except (ValueError, TypeError) as bad:
            msg = (f'the current code refuses the candidate: {bad} -- upgrade first (an ops.upgrade step before this '
                   f'one, or the bare `ops upgrade` door), then apply')  # fmt: skip
            raise ConfigRefused(msg) from bad


def apply(
    live: Path, candidate: str, *, loads: Callable[[Path], object], checks: Checks, run: Runner,
    redeem: Redeem | None = None, credential: Mapping[str, Any] | None = None, family: Family | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Applied:  # fmt: skip
    """Replace *live* with *candidate*, and place a changed *family*, if the door admits it (module docstring).

    Raises:
        ConfigRefused: the candidate does not parse or load, touches the boundary without a credential that
            consents to exactly it, or failed the self-check (the backup was restored).

    """
    try:
        new = tomllib.loads(candidate)
    except tomllib.TOMLDecodeError as bad:
        msg = f'the candidate is not TOML: {bad}'
        raise ConfigRefused(msg) from bad
    changed, guarded = _changed(live, new, family)
    if not changed:
        return Applied((), (), None)
    if guarded and (credential is None or redeem is None):
        msg = f'boundary keys change and no {ACTION} consent credential was given: {list(guarded)}'
        raise ConfigRefused(msg)
    loadable(candidate, live.name, loads)  # BEFORE the credential is spent: a refusal never costs a code (#555)
    if guarded and credential is not None and redeem is not None:  # both present: refused above otherwise
        redeem(credential, digest(candidate, family))
    if changed == (FAMILY_KEY,) and family is not None:  # only the family file moved: the host file stays
        return Applied(changed, guarded, _place(family, now))
    backup = _land(live, candidate, checks=checks, run=run, now=now)
    if family is not None and FAMILY_KEY in changed:
        _place(family, now)
    return Applied(changed, guarded, backup)


def _land(live: Path, candidate: str, *, checks: Checks, run: Runner, now: Callable[[], datetime]) -> Path:
    """Back *live* up, write *candidate* and run the self-checks, restoring *live* on a failed one; the backup."""
    backup = live.with_name(f'{live.name}.bak-{_stamp(now)}')
    previous = live.read_text(encoding='utf-8')
    backup.write_text(previous, encoding='utf-8')
    _write(live, candidate)
    for name, argv in checks.items():
        status, said = run(argv)
        if status != 0:
            _write(live, previous)
            msg = f'self-check {name} failed ({status}) on the applied file; restored the previous one: {said[-400:]}'
            raise ConfigRefused(msg)
    return backup


def anchor(
    live: Path, reviewed: str, *, loads: Callable[[Path], object], checks: Checks, run: Runner,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[dict[str, str], Path] | None:  # fmt: skip
    """FIRST CONTACT: add *reviewed*'s ``[ops.consent_client]`` to *live*; the table and backup, else ``None``.

    ``None`` -- nothing written -- when *live* already declares ``[ops.consent]`` (an issuer) or the client table,
    or *reviewed* declares none. *reviewed* must be the fetched ``[ops.config]`` file, never a local candidate.

    Raises:
        ConfigRefused: the reviewed table holds a non-string value, does not load, or failed the self-check.

    """
    text = live.read_text(encoding='utf-8')
    held = tomllib.loads(text).get('ops', {})
    found = tomllib.loads(reviewed).get('ops', {}).get(ANCHOR)
    if 'consent' in held or ANCHOR in held or not isinstance(found, Mapping):
        return None
    if not all(isinstance(value, str) for value in found.values()):
        msg = f'[ops.{ANCHOR}] in the reviewed source holds a non-string value'
        raise ConfigRefused(msg)
    rows = ''.join(f'{key} = {json.dumps(value)}\n' for key, value in found.items())  # a JSON string is TOML
    candidate = f'{text.rstrip()}\n\n[ops.{ANCHOR}]\n{rows}'
    taken = dict(found)
    if tomllib.loads(candidate)['ops'][ANCHOR] != taken:
        msg = f'[ops.{ANCHOR}] did not round-trip'
        raise ConfigRefused(msg)
    loadable(candidate, live.name, loads)
    return taken, _land(live, candidate, checks=checks, run=run, now=now)


def pending(live: Path, candidate: str, family: Family | None = None) -> tuple[str, ...]:
    """The keys (and :data:`FAMILY_KEY`) applying *candidate* over *live* would change; empty: nothing to apply."""
    return _changed(live, tomllib.loads(candidate), family)[0]


def _changed(live: Path, new: Mapping[str, Any], family: Family | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(changed, boundary)`` keys of the host file, plus :data:`FAMILY_KEY` (boundary) when the family file moved."""
    changed = changes(tomllib.loads(live.read_text(encoding='utf-8')), new)
    moved = (FAMILY_KEY,) if family is not None and family.changed() else ()
    return changed + moved, boundary(changed) + moved


def _stamp(now: Callable[[], datetime]) -> str:
    return now().strftime('%Y%m%dT%H%M%SZ')


def _place(family: Family, now: Callable[[], datetime]) -> Path | None:
    """Write the changed family file at its ``to``, mode 0644, backing up the one it replaces; that backup, if any."""
    backup = None
    if family.to.is_file():
        backup = family.to.with_name(f'{family.to.name}.bak-{_stamp(now)}')
        backup.write_text(family.to.read_text(encoding='utf-8'), encoding='utf-8')
    _write(family.to, family.text)
    family.to.chmod(0o644)
    return backup


def tick(
    live: Path, candidate: str, *, pending: Path, notify: Callable[[str], object], loads: Callable[[Path], object],
    checks: Checks, run: Runner, family: Family | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:  # fmt: skip
    """One scheduled pass of the door over the merged source: ``applied``, ``unchanged`` or ``needs-consent``.

    A merge is not consent. A ROUTINE change applies here with nobody present; a change touching the boundary is
    PARKED -- the live file stays, *pending* records the candidate's SHA-256 and *notify* tells the user once per
    candidate what to grant -- until ``config apply --credential`` lands it. A pass that finds nothing to do clears
    *pending*.

    Raises:
        ConfigRefused: the routine candidate does not load or failed the self-check (the backup was restored).

    """
    changed, guarded = _changed(live, tomllib.loads(candidate), family)
    if not changed:
        pending.unlink(missing_ok=True)
        return 'unchanged'
    if guarded:
        subject = digest(candidate, family)
        if not pending.is_file() or pending.read_text(encoding='utf-8').strip() != subject:
            notify(
                f'merged config touches boundary keys {list(guarded)}; it applies only with consent: grant '
                f'{ACTION} for subject {subject}, then config apply --credential <file>'
            )
            pending.write_text(f'{subject}\n', encoding='utf-8')
        return 'needs-consent'
    apply(live, candidate, loads=loads, checks=checks, run=run, family=family, now=now)
    pending.unlink(missing_ok=True)
    return 'applied'
