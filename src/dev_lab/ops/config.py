"""The ``[ops]`` table of a host's supervise configuration: every fact the host roles read, stated once.

ONE FILE PER HOST. The roles live in the same file as the host's supervisor (:mod:`dev_lab.supervise.config`)
so the alert channels are one table, not two copies. What the config does NOT say is derived: the forge,
owner and repository name come from each clone URL, the trunk and integration branch from the repo's own
``[tool.dev_lab.integrator]`` declaration -- never restated here.

A role absent from the file is disabled; a role present is validated whole, so a typo is refused at load
rather than discovered at 04:30.

THE HOST'S SECRETS ARRIVE THROUGH ONE DECLARED FILE. ``[ops] environment_file`` names a root-owned, mode-0600 file
of ``KEY=VALUE`` lines (systemd's ``EnvironmentFile=`` format) carrying the ``SUPERVISE_*`` overrides -- above all the
alert channels' secrets. Every rendered unit carries ``EnvironmentFile=``, which systemd (PID 1, as root) reads into
the service's environment -- so a NON-ROOT verb (promote, backup pull, a supervisor with a ``user``) never re-reads
the root-only file; it requires that some ``SUPERVISE_*`` variable arrived. A ROOT verb -- above all one reached
through ``sudo`` (break-glass serve, backup export), whose environment sudo reset -- folds the file in itself, the file
winning over the process environment so a caller cannot switch a channel off. Either way a declared environment
that did not arrive refuses the verb rather than letting it run with its alerts silently off.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Final, cast

from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.lanepolicy import FAMILY_INTEGRATION
from dev_lab.dev.tablequantity import quantity
from dev_lab.dev.tablequantity import values as quantities
from dev_lab.dev.taskkeys import require_bundle
from dev_lab.ops import clientkeys
from dev_lab.ops.backuprole import Backup, Offsite
from dev_lab.ops.caddy import Caddy, Status
from dev_lab.ops.configretired import refuse as refuse_retired
from dev_lab.ops.consentrole import Access, Consent, ConsentClient, SshCa
from dev_lab.ops.forgerunner import ForgeRunner, runners
from dev_lab.ops.giteaadmin import Forge
from dev_lab.ops.giteaini import Gitea
from dev_lab.ops.httpsdoor import HttpsDoor, behind_allowlist
from dev_lab.ops.judgerole import Judge
from dev_lab.ops.pgroles import Postgres
from dev_lab.ops.placement import Placement
from dev_lab.ops.proberole import Probe
from dev_lab.ops.retireunits import UNIT_NAME
from dev_lab.ops.served import credentials_shaped
from dev_lab.supervise.config import ENV_PREFIX, load_config

__all__ = [
    'OPS_KEYS',
    'Board',
    'Breakglass',
    'ConfigSource',
    'Forge',
    'OpsConfig',
    'Promote',
    'Relock',
    'Supervise',
    'Upgrade',
    'load',
    'repo_name',
]


@dataclass(frozen=True)
class Promote(Placement):
    """The nightly trunk promotion: who runs it, when, and the credential it pushes with."""

    user: str
    schedule: str
    credentials: str
    memory_max: str = '1G'


@dataclass(frozen=True)
class Relock(Placement):
    """The rolling relock of each repo in ``repos`` -- the ones the family binds ``relock`` to this host (D139).

    It runs as the promote user with the promote credential (the host's one forge identity), so ``[ops.relock]``
    without ``[ops.promote]`` is refused at load. ``schedule`` is the timer's ``OnCalendar``.
    """

    repos: tuple[str, ...]
    schedule: str = 'hourly'
    memory_max: str = '2G'


@dataclass(frozen=True)
class ConfigSource:
    """Where ``config apply`` reads this host's reviewed file: ``path`` at the tip of ``ref`` of ``source``.

    ``token_file`` holds a read-only forge token (root 600); it is sent as an HTTP header in the git process's
    environment, never on argv. The whole table is security boundary: a change to it needs consent -- except
    ``schedule`` (when ``config tick`` runs as a root timer; empty: never), which is routine.

    ``family``, ``{file, to}``: the family file (``file`` in the same source, at the same ref) the door also puts at
    the absolute ``to`` on this host, where ``[ops.judge.family] source`` reads it (:mod:`.configdoor`).

    ``clients``: a directory of the same source whose development-machine files declare ``[dev] client_keys``; the
    fetch derives them into the candidate's ``[ops.clients]`` (:mod:`.clientkeys`), reading the declaration from the
    fetched candidate itself, so the first apply that declares it already carries the keys. Empty: none derived.
    """

    source: str
    path: str
    token_file: str
    ref: str = 'main'
    schedule: str = ''
    family: Mapping[str, str] = field(default_factory=dict)
    clients: str = ''

    def __post_init__(self) -> None:
        """Refuse a family declaration that is not exactly ``{file, to}`` with ``to`` absolute."""
        if self.family and (set(self.family) != {'file', 'to'} or not str(self.family['to']).startswith('/')):
            msg = f'[ops.config] family is {{file = "<in the source>", to = "/<absolute>"}}, not {dict(self.family)}'
            raise ValueError(msg)


@dataclass(frozen=True)
class Upgrade:
    """Where ``upgrade`` takes dev-lab from: the tip of ``ref`` of ``source``, never a caller's choice.

    ``extras`` are dev-lab's own extras; ``packages`` further requirements installed beside it (the judge host's
    reviewer, ``ai-lab``, which dev-lab declares only as its ``review`` dependency GROUP, which a git requirement
    cannot carry); ``uv`` the binary (empty: from ``PATH``). The family's revisions (lab-commons, ai-lab) come from
    dev-lab's own lock at the installed commit (:func:`dev_lab.ops.upgrade.locked_family`), never from this table.

    ``follow`` (a branch of ``source``; empty: off) makes the host upgrade ITSELF to that branch's tip on the
    ``schedule`` timer (a systemd ``OnCalendar``), authorized by this declaration instead of a consent grant
    (:mod:`dev_lab.ops.upgradefollow`). ``follow`` is boundary (only a consented ``config apply`` sets it);
    ``schedule`` is routine. ``python_dir`` is where uv installs the interpreter an upgrade REBUILDS ``[ops] python``
    on when the target's ``requires-python`` refuses the current one (:mod:`dev_lab.ops.upgraderebuild`).
    """

    source: str
    ref: str = FAMILY_INTEGRATION
    extras: tuple[str, ...] = ()
    packages: tuple[str, ...] = ()
    uv: str = ''
    follow: str = ''
    schedule: str = '*:0/15'
    python_dir: str = '/opt/dev-lab/python'


#: A break-glass wave's bounds (user ruling D495, 2026-12-04): a week and a thousand merges, BOTH the window and cap
#: ``forge breakglass open`` asks for when none is named AND the role's default ceilings (``wave_ceiling``,
#: ``max_merges_max``). The one source of either bound; a host may declare a lower ceiling.
WAVE_HOURS: Final = 168.0
WAVE_MERGES: Final = 1000


@dataclass(frozen=True)
class Board:
    """``[ops.breakglass.board]`` (D586, D637): the coordination issue the tick reads and posts on.

    ``repo`` is the clone URL of the board's repository and ``issue`` the board issue: the LAND tick reads it as a
    verdict thread of that repo's PRs (:mod:`dev_lab.ops.landtick`), and posts its alarms there
    (:mod:`dev_lab.ops.boardalarm`). ``review_seat`` is the seat whose ``**LAND, pending ...**`` lines owe an ack.
    ``requires`` are the pass lines (regular expressions) a head needs beside its LAND, each on a line naming that
    head's sha -- a consumer's compile-check line (D632); dev-lab declares none. The alarm windows are seconds here,
    declared as ``expiry_lead_hours`` (24), ``ack_owed_minutes`` (60) and ``idle_minutes`` (120).
    """

    repo: str
    issue: int
    review_seat: str
    requires: tuple[str, ...] = ()
    expiry_lead: float = 24 * 3600.0
    ack_owed: float = 3600.0
    idle: float = 120 * 60.0


_BOARD_KEYS: Final = frozenset(
    {'repo', 'issue', 'review_seat', 'requires', 'expiry_lead_hours', 'ack_owed_minutes', 'idle_minutes'}
)


@dataclass(frozen=True)
class Breakglass(Placement, HttpsDoor):
    """The emergency merge: the restricted account and its keys, a credential per forge, the waves.

    The repos it serves are NOT declared here: they derive from the family layer's ``[family_repos]`` (user ruling
    2026-12-06, :func:`dev_lab.ops.served.family_remotes`), never ``[ops] repos`` (what promote fetches); a host
    file that still carries ``repos`` is refused (:mod:`dev_lab.ops.configretired`).
    ``tokens`` maps each forge host to the ONE file holding that forge's break-glass token
    (``apps`` an App instead), so every repo on that forge merges as that
    identity. A forge named by both, or a malformed App, is refused at load; a served forge with no credential, a
    credential no served repo uses and one identity twice are refused when the server derives its set.

    ``state`` is a directory (the waves and their reports). A wave's window and merge cap are the params of the
    ``breakglass.wave`` consent credential that opens it (:mod:`dev_lab.ops.consent`); the role declares only their
    CEILINGS (user ruling 2026-11-06): ``wave_ceiling`` the longest window (a duration, default :data:`WAVE_HOURS`),
    ``max_merges_max`` the largest cap (default :data:`WAVE_MERGES`; ``0`` = no ceiling). A non-positive or NaN window
    ceiling and a negative cap ceiling are refused at load.
    ``tick`` is when the timer ends expired waves and resends a wave summary no alert channel delivered (a systemd
    ``OnCalendar``). ``family`` is the break-glass processes' lab-commons family layer, ``{source, file, max_age}``:
    a wave reads who produces each repo's tests from the family's roles binding (:mod:`dev_lab.dev.roles`, D73), so
    install renders it as the ``[family]`` table of the machine file its serve and tick read
    (:data:`dev_lab.ops.install.BREAKGLASS_MACHINE`, :func:`dev_lab.ops.install.family_env`).
    The ``https_*`` keys declare its HTTPS door (:class:`~dev_lab.ops.httpsdoor.HttpsDoor`).
    """

    account: str
    state: str
    log: str
    tokens: Mapping[str, str] = field(default_factory=dict)
    apps: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    keys: tuple[str, ...] = ()
    min_reason: int = 10
    wave_ceiling: float = quantity('duration', WAVE_HOURS * 3600.0, retired=('wave_hours_max', 'h'))  # seconds
    max_merges_max: int = WAVE_MERGES
    tick: str = 'hourly'
    family: Mapping[str, Any] = field(default_factory=dict)
    #: ``[ops.breakglass.board]`` (:class:`Board`, :meth:`board_of`); empty: no board, no pass lines, no alarms.
    board: Mapping[str, Any] = field(default_factory=dict[str, Any])

    def __post_init__(self) -> None:
        """Refuse a declaration that lies (see the class docstring)."""
        HttpsDoor.__post_init__(self)
        credentials_shaped(self.tokens, self.apps, '[ops.breakglass]')
        self.board_of()
        if self.family and not self.family.get('source'):
            msg = '[ops.breakglass.family] names no source (the family file on this host)'
            raise ValueError(msg)
        if not self.wave_ceiling > 0:  # NaN fails too
            msg = f'[ops.breakglass] wave_ceiling ({self.wave_ceiling} s) must be positive'
            raise ValueError(msg)
        if self.max_merges_max < 0:
            msg = f'[ops.breakglass] max_merges_max ({self.max_merges_max}) must not be negative'
            raise ValueError(msg)

    def board_of(self) -> Board | None:
        """The declared board, ``None`` when none; a missing key, an unknown one or a bad pattern is refused."""
        if not self.board:
            return None
        table = self.board
        if unknown := sorted(set(table) - _BOARD_KEYS):
            msg = f'[ops.breakglass.board] names unknown keys {unknown}; known: {sorted(_BOARD_KEYS)}'
            raise ValueError(msg)
        if missing := [key for key in ('repo', 'issue', 'review_seat') if not table.get(key)]:
            msg = f'[ops.breakglass.board] names no {", ".join(missing)}: declare the board repo, issue and review_seat'
            raise ValueError(msg)
        requires = tuple(str(one) for one in table.get('requires', ()))
        for pattern in requires:
            try:
                re.compile(pattern)
            except re.error as bad:
                msg = f'[ops.breakglass.board] requires `{pattern}` is no regular expression: {bad}'
                raise ValueError(msg) from bad
        return Board(
            str(table['repo']), int(table['issue']), str(table['review_seat']), requires,
            expiry_lead=float(table.get('expiry_lead_hours', 24)) * 3600.0,
            ack_owed=float(table.get('ack_owed_minutes', 60)) * 60.0,
            idle=float(table.get('idle_minutes', 120)) * 60.0,
        )  # fmt: skip

    def token_file(self, url: str) -> str:
        """The file holding the break-glass token of *url*'s forge (a forge with no App: Gitea)."""
        return self.tokens[forge_of_url(url).host]


@dataclass(frozen=True)
class Supervise(Placement):
    """The host's supervisor daemon (:mod:`dev_lab.supervise`), serving ``project`` with this same file as config.

    ``user`` empty runs it as root (its remedies restart services); ``memory_max`` empty sets no ceiling.
    """

    project: str
    user: str = ''
    memory_max: str = ''


@dataclass(frozen=True)
class OpsConfig:
    """The whole ``[ops]`` table, plus the merged configuration it was read from (for ``[alerts]``)."""

    path: Path
    home: Path
    python: str
    repos: tuple[str, ...]
    promote: Promote | None
    breakglass: Breakglass | None
    merged: dict[str, Any]
    consent: Consent | None = None
    consent_client: ConsentClient | None = None
    backup: Backup | None = None
    access: Access | None = None
    supervise: Supervise | None = None
    judge: Judge | None = None
    upgrade: Upgrade | None = None
    probe: Probe | None = None
    config_source: ConfigSource | None = None
    forge: Forge | None = None
    environment_file: str = ''
    caddy: Caddy | None = None
    status: Status | None = None
    postgres: Postgres | None = None
    runners: tuple[ForgeRunner, ...] = ()
    ssh_ca: SshCa | None = None
    gitea: Gitea | None = None
    relock: Relock | None = None
    #: Units a live install disables and removes with their drop-ins (:mod:`dev_lab.ops.retireunits`).
    retired_units: tuple[str, ...] = ()

    def checkout(self, url: str) -> Path:
        """Where the host keeps its clone of *url*."""
        return self.home / repo_name(url)


#: Every key ``[ops]`` declares: its scalars and its role tables (``config`` is :class:`ConfigSource`). A key
#: outside it is refused at load, as each role refuses a key outside its own fields.
OPS_KEYS: Final = frozenset({
    'home', 'python', 'repos', 'environment_file', 'relock', 'retired_units',
    'promote', 'breakglass', 'consent', 'consent_client', 'backup', 'access', 'caddy', 'supervise', 'judge',
    'upgrade', 'probe', 'config', 'forge', 'status', 'postgres', 'runner', 'ssh_ca', 'gitea', clientkeys.TABLE,
})  # fmt: skip


def repo_name(url: str) -> str:
    """The repository name a clone URL ends in (``.../owner/name.git`` -> ``name``)."""
    return url.rstrip('/').rsplit('/', 1)[-1].removesuffix('.git')


def _role[
    T: (
        Promote,
        Relock,
        Breakglass,
        Consent,
        ConsentClient,
        SshCa,
        Backup,
        Offsite,
        Access,
        Supervise,
        Judge,
        Upgrade,
        Probe,
        ConfigSource,
        Forge,
        Gitea,
        Caddy,
        Status,
        Postgres,
    )
](cls: type[T], table: object, where: str) -> T | None:
    if table is None or (isinstance(table, dict) and table.get('enabled') is False):
        return None
    if not isinstance(table, dict):
        msg = f'{where} must be a table'
        raise TypeError(msg)
    declared = quantities(cls, table, where)
    known = {field.name for field in fields(cls)}
    if unknown := sorted(set(declared) - known - {'enabled'}):
        msg = f'{where} has unknown keys {unknown}; known: {sorted(known)}'
        raise ValueError(msg)
    values: dict[str, Any] = {
        key: tuple(value) if isinstance(value, list) else value for key, value in declared.items() if key != 'enabled'
    }
    try:
        return cls(**values)
    except TypeError as missing:
        msg = f'{where}: {missing}'
        raise ValueError(msg) from missing


def _root_secret(path: Path, label: str, why: str) -> str:
    """The text of a declared root-only host secret: the ONE read every such file takes; refuse one unreadable."""
    try:
        return path.read_text(encoding='utf-8')
    except OSError as unreadable:
        msg = f'{label} {path} is declared but unreadable ({unreadable}); refusing, {why}'
        raise ValueError(msg) from unreadable


def _environment(path: Path) -> dict[str, str]:
    """The ``KEY=VALUE`` lines of a declared environment file; refuse one unreadable or not an assignment."""
    text = _root_secret(path, '[ops] environment_file', 'alerts would be off')
    found: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(('#', ';')):
            continue
        key, sep, value = stripped.partition('=')
        if not sep or not key.strip():
            msg = f'[ops] environment_file {path}:{number} is not a KEY=VALUE line'
            raise ValueError(msg)
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        found[key.strip()] = value
    return found


def _is_root() -> bool:
    """Whether this process runs as POSIX root (never on Windows)."""
    if sys.platform == 'win32':
        return False
    return os.geteuid() == 0


def load(
    path: Path, *, environ: dict[str, str] | None = None, as_root: bool | None = None, structure_only: bool = False,
    alerts: bool = True,
) -> OpsConfig:  # fmt: skip
    """Read *path*'s ``[ops]`` table and its environment (see the module docstring).

    *structure_only* checks the file OFF its host (a config-source repository's CI): only the shape is judged.
    ``alerts=False`` is a verb that sends none (:mod:`dev_lab.ops.alertless`): no ``SUPERVISE_*`` is required.
    *as_root* defaults to the process's own euid. Refuses a missing table, a declared environment that did not
    arrive (root: the file unreadable; non-root: no ``SUPERVISE_*`` variable), a duplicate repo name, a bad role.
    """
    merged = load_config(path, environ=environ)
    table = merged.get('ops')
    if not isinstance(table, dict):
        msg = f'{path} has no [ops] table'
        raise TypeError(msg)
    ops = cast('dict[str, Any]', table)
    refuse_retired(ops)
    if unknown := sorted(set(ops) - OPS_KEYS):
        msg = f'[ops] has unknown keys {unknown}; known: {sorted(OPS_KEYS)}'
        raise ValueError(msg)
    root = (_is_root() if as_root is None else as_root) and not structure_only
    judge_table = ops.get('judge')
    # a declared keys_file ABSENT is "not yet placed" (`secret place` writes only a declared path, so `config apply`
    # must declare it first; install refuses until it is placed); a PRESENT one must be a bundle
    keys_file = str(judge_table.get('keys_file', '')) if isinstance(judge_table, dict) else ''
    if root and keys_file and os.path.lexists(keys_file):
        where, keyless = f'[ops.judge] keys_file {keys_file}', 'the reviewer would run keyless'
        require_bundle(_root_secret(Path(keys_file), '[ops.judge] keys_file', keyless), where)
    if (environment_file := str(ops.get('environment_file', ''))) and not structure_only:
        process = dict(os.environ if environ is None else environ)
        if root:
            merged = load_config(path, environ=process | _environment(Path(environment_file)))
        elif alerts and not any(name.startswith(ENV_PREFIX) for name in process):
            msg = (
                f'[ops] environment_file {environment_file} is declared but no {ENV_PREFIX}* variable reached this '
                'non-root process (its unit must carry EnvironmentFile=); refusing, alerts would be off'
            )
            raise ValueError(msg)
    repos = tuple(ops.get('repos', ()))
    retired = tuple(str(unit) for unit in ops.get('retired_units', ()))
    if wrong := [unit for unit in retired if not UNIT_NAME.fullmatch(unit)]:
        msg = f'[ops] retired_units must each be a unit file name (name.service, name.timer, ...): {wrong}'
        raise ValueError(msg)
    if len(set(names := [repo_name(url) for url in repos])) != len(names):
        msg = f'[ops] repos name one repository twice: {names}'
        raise ValueError(msg)
    if not ops.get('home') or not ops.get('python'):
        msg = '[ops] needs home (where the clones live) and python (the interpreter the units run)'
        raise ValueError(msg)
    found = OpsConfig(
        path=path,
        home=Path(ops['home']),
        python=str(ops['python']),
        repos=repos,
        promote=_role(Promote, ops.get('promote'), '[ops.promote]'),
        breakglass=_role(Breakglass, ops.get('breakglass'), '[ops.breakglass]'),
        merged=merged,
        consent=_role(Consent, ops.get('consent'), '[ops.consent]'),
        consent_client=_role(ConsentClient, ops.get('consent_client'), '[ops.consent_client]'),
        backup=_backup(ops.get('backup')),
        access=_role(Access, ops.get('access'), '[ops.access]'),
        caddy=_role(Caddy, ops.get('caddy'), '[ops.caddy]'),
        supervise=_role(Supervise, ops.get('supervise'), '[ops.supervise]'),
        judge=_role(Judge, ops.get('judge'), '[ops.judge]'),
        upgrade=_role(Upgrade, ops.get('upgrade'), '[ops.upgrade]'),
        probe=_role(Probe, ops.get('probe'), '[ops.probe]'),
        config_source=_role(ConfigSource, ops.get('config'), '[ops.config]'),
        forge=_role(Forge, ops.get('forge'), '[ops.forge]'),
        environment_file=environment_file,
        status=_role(Status, ops.get('status'), '[ops.status]'),
        postgres=_role(Postgres, ops.get('postgres'), '[ops.postgres]'),
        runners=runners(ops.get('runner')),
        ssh_ca=_role(SshCa, ops.get('ssh_ca'), '[ops.ssh_ca]'),
        gitea=_role(Gitea, ops.get('gitea'), '[ops.gitea]'),
        relock=_role(Relock, ops.get('relock'), '[ops.relock]'),
        retired_units=retired,
    )
    found = _with_clients(found, ops.get(clientkeys.TABLE))
    doors = {name: role for name, role in (('consent', found.consent), ('breakglass', found.breakglass))
             if role is not None and role.https_port}  # fmt: skip
    behind_allowlist(doors, None if found.caddy is None else found.caddy.sites)
    _refuse_unbacked(found)
    return found


def _refuse_unbacked(found: OpsConfig) -> None:
    """Refuse a role declared without the role it stands on."""
    if found.relock is not None and found.promote is None:
        msg = (
            "[ops.relock] runs as the promote user with its credential (the host's forge identity): declare "
            '[ops.promote] { user, schedule, credentials } on this host too'
        )
        raise ValueError(msg)
    if found.status is not None and (found.caddy is None or found.supervise is None):
        msg = (
            '[ops.status] needs [ops.caddy] (the allowlist the card is served behind) and [ops.supervise] '
            '(the supervisor that writes it)'
        )
        raise ValueError(msg)


def _with_clients(found: OpsConfig, table: object) -> OpsConfig:
    """*found* with the derived ``[ops.clients] keys`` (:mod:`.clientkeys`) added to the break-glass and consent keys.

    The operator login (``[ops.access]``) takes them too on a host that opts in through ``[ops.config] clients``:
    every workstation declared in hosts-config can then do what any other can (user ruling 2026-11-22).

    Raises:
        ValueError: the table is not exactly ``{keys}`` of public key lines.

    """
    if table is None:
        return found
    if not isinstance(table, dict) or set(table) != {'keys'} or not isinstance(table['keys'], list):
        msg = f'[ops.{clientkeys.TABLE}] is the derived {{keys = [...]}} only'
        raise ValueError(msg)
    if table['keys'] and (bad := clientkeys.defects(table['keys'], f'[ops.{clientkeys.TABLE}] keys')):
        raise ValueError('; '.join(bad))
    derived = tuple(table['keys'])

    def joined(own: tuple[str, ...]) -> tuple[str, ...]:
        return own + tuple(key for key in derived if key not in own)

    breakglass = replace(found.breakglass, keys=joined(found.breakglass.keys)) if found.breakglass else None
    consent = replace(found.consent, keys=joined(found.consent.keys)) if found.consent else None
    opted = found.config_source is not None and bool(found.config_source.clients)
    access = replace(found.access, keys=joined(found.access.keys)) if found.access and opted else found.access
    return replace(found, breakglass=breakglass, consent=consent, access=access)


def _backup(table: object) -> Backup | None:
    if not isinstance(table, dict):
        return _role(Backup, table, '[ops.backup]')
    rest = {key: value for key, value in table.items() if key != 'offsite'}
    found = _role(Backup, rest, '[ops.backup]')
    offsite = _role(Offsite, table.get('offsite'), '[ops.backup.offsite]')
    return None if found is None else replace(found, offsite=offsite)
