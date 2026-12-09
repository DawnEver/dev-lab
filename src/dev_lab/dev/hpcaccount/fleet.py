"""``python -m dev_lab.dev.hpcaccount deploy-fleet [--account <user>]... [--dry-run]`` -- deploy every declared account.

THE FLEET IS THE MACHINE FILE'S ``[[hpc.grant]]`` TABLES (:func:`lab_commons.hpc.grants.load_grants`), the one
source the forge's submits read too; nothing here lists an account. Each ``--account`` named must be in the
fleet -- anything else is refused before any ssh.

WHERE AN ACCOUNT SERVES IS ITS LAYER'S DECLARATION, never this machine's guess and never the account's rendered
machine file: the ``[deploy]`` ``host``, ``root`` and ``repos`` of ``hosts/<cluster>-<user>.toml`` in this
workstation's config-source clone (:func:`layer_target`). The account's own file may be stale; the render below
overwrites it, so a stale remote ``[deploy]`` is never read and never refuses. Its ``role`` is printed per account.
A layer with no ``[deploy]`` host, or whose host is not one of its grant's login hosts, is refused by name and the
others still deploy (exit 2).

AN ACCOUNT WITH NO KIT VENV IS FIRST INSTALLED (:func:`~dev_lab.dev.hpcaccount._fleet_kit.first_install`): a
key-only account has no other door, so when ``~/<root>/dev-lab/.venv`` has no interpreter, the kit is cloned where
missing (only the kit: a forge-hosted repo needs the reader credential placed later), then ONE Slurm job, waited for
(submitted, then polled with its state said, :func:`~dev_lab.dev.hpcaccount._fleet_kit.in_job`),
installs uv into ``~/.local/bin`` if absent and ``uv sync --frozen``-s the kit: nothing is built on the login node
(ONE-LOGIN-POLLER, user ruling 2026-11-27). A kit with its venv skips the step.

THE ROLE IS THE WORKSTATION'S (user rulings 2026-11-09): each grant's ``role`` and the ``[hpc.roles]`` table
(:mod:`dev_lab.dev.hpcaccount.division`) are passed to the account's deploy, which refuses when its own ``[deploy]
role`` differs, naming both. A grant role the table does not name is refused here, before any ssh.

Then it runs, through the one transport (:mod:`~dev_lab.dev.hpcaccount.transport`: the dest's held session when
one is live, else ONE detached ``ssh -o BatchMode=yes <user>@<declared host>``), that account's own
``python -m dev_lab.dev.hpcaccount deploy`` in ``~/<root>/dev-lab`` -- after the kit's own tick has
refreshed that checkout (:func:`refresh_kit`; with the layer's kit ref, a direct fast-forward under the tick's lock,
since the tick reads the stale machine file), so a fix to the deploy reaches an account that never ticks --
and writes everything it prints to one log
per account (``~/.cache/dev-lab/<yy>/<mm>/<dd>/deploy-fleet/<user>.log``). The deploy is safe to repeat. Then it
WAITS for each account and says its outcome as it ends -- ``<user>: exit N`` and its log's tail, also appended to
the log (:func:`~dev_lab.dev.hpcaccount.transport.outcomes`); a remote that does not exit 0 makes the run exit 1.

THE ACCOUNT RENDERS ITS OWN LAYER FIRST (user ruling 2026-11-15: FAMILY -> ACCOUNT -> LOCAL, one road). Its machine
file is the render of the config source's ``family.toml`` and ``hosts/<cluster>-<user>.toml``
(:mod:`dev_lab.dev.accounthost`), and that render runs ON the account, so it runs here, between the kit's tick and
the deploy (:func:`render_command`): the account clones or fast-forwards the config source (THIS workstation's
``[devhost]`` clone's origin, :class:`ConfigSource`) with its stored reader credential -- none stored for that forge
is refused naming ``hpcaccount credential``; a role's named ``config_reader`` is read from its own file, get-only,
so the fetch never rewrites the shared store -- prints ``devhost drift --from`` that clone (what the render
changes), then ``devhost render --write`` (the old file backed up under ``~/.cache/dev-lab/<yy>/<mm>/<dd>/devhost``).
A failed render stops that account's deploy. Before any ssh, an account whose grant names no cluster, whose
``<cluster>-<user>`` the family file declares no grant for, or whose ``hosts/<cluster>-<user>.toml`` this
workstation's clone lacks, is refused by name (:func:`layer_refusal`).
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import IO, Any, Final
from urllib.parse import urlsplit

from lab_commons import config as machineconfig
from lab_commons import hostenv
from lab_commons.config import CONFIG_ENV
from lab_commons.hpc.cluster import Runner
from lab_commons.hpc.grants import Grant

from dev_lab.dev import accounthost
from dev_lab.dev.credstore import READER_STORE, STORE, move_reader_command, reader_git, valid_host
from dev_lab.dev.datedlog import dated_log
from dev_lab.dev.devdeclared import OWN_TABLE
from dev_lab.dev.devhost import host_file
from dev_lab.dev.devsource import config_source
from dev_lab.dev.forgealarm import RUN, Alarm, sound
from dev_lab.dev.hpcaccount import fleetcurrent
from dev_lab.dev.hpcaccount._fleet_kit import first_install, move_kit, reaped, uv_cache_of
from dev_lab.dev.hpcaccount.cimark import paused_guard
from dev_lab.dev.hpcaccount.division import Division, division_of, reached_machine
from dev_lab.dev.hpcaccount.fleetguard import deploy_root, serving_twice_refusal, stale_render
from dev_lab.dev.hpcaccount.grantslice import grant_slice
from dev_lab.dev.hpcaccount.spec import DEFAULT_TICK_WALL, KIT, paths_of_root, tick_wall_of
from dev_lab.dev.hpcaccount.stayedbehind import Row, settled
from dev_lab.dev.hpcaccount.transport import PROBE_S, Started, describe, live_host, outcomes, start
from dev_lab.dev.machinehome import default_layout
from dev_lab.dev.pythontoolchain import VERSION, minor_check
from dev_lab.dev.venvpointer import shell_interpreter

__all__ = [
    'KIND',
    'ConfigSource',
    'Target',
    'account_clone',
    'account_host',
    'checkouts_of',
    'config_source_of',
    'declared_target',
    'deploy_command',
    'deploy_fleet',
    'in_checkout',
    'layer_refusal',
    'layer_target',
    'main',
    'refresh_kit',
    'render_command',
]  # fmt: skip

#: The dated-log kind every account's log is written under.
KIND: Final = 'deploy-fleet'
_BASE: Final = '.cache/dev-lab'


_MACHINE_HOME, _CONFIG_UNDER_HOME = default_layout()

#: The account's machine file as ITS python resolves it (:func:`lab_commons.config.config_path`): the override, else
#: the machine home's file. Prints ``# <path>`` first, so a refusal names the file it looked in.
_MACHINE_FILE: Final = f'"${{{CONFIG_ENV}:-${{{hostenv.HOME_ENV}:-$HOME/{_MACHINE_HOME}}}/{_CONFIG_UNDER_HOME}}}"'
_READ_DEPLOY: Final = f'f={_MACHINE_FILE}; echo "# $f"; ' + 'sed -n \'/^\\[deploy\\]/,/^\\[/p\' "$f" 2>/dev/null; true'

#: Runs one deploy on a dest: ``(dest, command, log) ->`` its exit status or the process still running
#: (:func:`dev_lab.dev.hpcaccount.transport.start`), whose outcome :func:`~.transport.outcomes` waits for.
Launch = Callable[[str, str, IO[Any]], int | Started]


@dataclass(frozen=True)
class Target:
    """Where one account deploys: the login node it is reached on, checkout root and role (``''``: undeclared).

    *host* is the node the probe picked (:func:`~dev_lab.dev.hpcaccount.transport.live_host`): one declaration covers
    every login node of the grant (user 2026-12-05). A layer still naming a ``[deploy] host`` pins it during the move.

    *undeployed* is the layer's ``[deploy] undeployed``: the reason (a ruling, ``"user 2026-12-04"``) an account
    stays declared and reachable -- its host still read by ``look`` and the access doors -- while ``deploy-fleet``
    skips it by name. ``''``: it deploys.
    """

    host: str
    root: str
    role: str = ''
    repos: tuple[tuple[str, str, str], ...] = ()  # (name, https url, ref): what a first install clones
    tick_wall: int = DEFAULT_TICK_WALL  # seconds, the layer's [schedule] tick_wall: how long a live tick holds its lock
    undeployed: str = ''


def declared_target(
    grant: Grant, shell: Runner, *, as_deployed: bool = False, live: Callable[[Grant], str] = live_host
) -> Target | str:
    """*grant*'s ``[deploy]`` host and root as its REMOTE machine file declares them, read through *shell*.

    The read for the doors that act on an account as it stands (credential, forget, storage). deploy-fleet never
    reads it: a fleet account's ``[deploy]`` is its layer's (:func:`layer_target`), which the deploy renders over a
    stale remote file.

    *as_deployed* takes the root the account was deployed at even when the cluster now declares another: the
    credential door acts on the checkout as it stands, and its store (``~/.git-credentials``) is home-level, so a
    stale root never blocks the credential the redeploy to the new root needs (measured 2026-11-20: a deadlock).
    """
    out = shell(_READ_DEPLOY, None).splitlines()
    looked = next((line[2:] for line in out if line.startswith('# ')), 'its machine file')
    lines = [line for line in out if not line.startswith('#')]
    table = '\n'.join(lines[:1] + [line for line in lines[1:] if not line.startswith('[')])
    deploy = tomllib.loads(table).get('deploy', {}) if table.strip() else {}
    return _live(grant, _checked(grant, deploy, looked, 'deploy it once by hand', as_deployed=as_deployed), live)


def _live(grant: Grant, target: Target | str, live: Callable[[Grant], str]) -> Target | str:
    """*target* on the node the probe picks when it names none; a node no probe reaches is the refusal."""
    if isinstance(target, str) or target.host:
        return target
    try:
        return replace(target, host=live(grant))
    except (OSError, RuntimeError) as dead:  # Unreachable is a RuntimeError
        return f'{grant.user}: refused -- {dead}; open a held session or wait for a login node'


def layer_target(grant: Grant, source: ConfigSource, *, live: Callable[[Grant], str] = live_host) -> Target | str:
    """*grant*'s ``[deploy]`` from its account layer ``hosts/<cluster>-<user>.toml`` in *source* -- the one source.

    Read on THIS workstation, never from the account: its rendered machine file may be stale, and the deploy renders
    this layer over it (:func:`render_command`). The layer's declared repos ride along for a first install.
    """
    path, family_file = source.clone / host_file(account_host(grant)), source.clone / 'family.toml'
    layer = tomllib.loads(path.read_text(encoding='utf-8'))
    deploy = layer.get('deploy', {})
    family = tomllib.loads(family_file.read_text(encoding='utf-8')) if family_file.is_file() else {}
    deploy = {**deploy, 'repos': accounthost.resolved_repos(deploy, family)}  # a row naming a family repo, whole
    target = _checked(grant, deploy, str(path), 'declare it there')
    if isinstance(target, str):
        return target
    try:
        return _live(grant, replace(target, tick_wall=tick_wall_of(path, layer.get('schedule', {}))), live)
    except ValueError as why:
        return f'{grant.user}: refused -- {why}'


def _checked(
    grant: Grant, deploy: Mapping[str, Any], looked: str, door: str, *, as_deployed: bool = False
) -> Target | str:
    """The target *deploy* (read from *looked*) declares for *grant*; else why it cannot be deployed.

    No host is the declaration (user 2026-12-05): its ``host`` stays ``''`` and the caller's probe picks the node.
    A host still declared (during the move) may name a grant login host in full or by its first DNS label
    (``login01``); a label resolves to the ONE full host it names, and a label two login hosts share is refused.
    """
    if not deploy.get('root') and not set(deploy) - {'repos'}:
        return f'{grant.user}: refused -- no [deploy] in {looked}; {door}'
    host = deploy.get('host', '')
    named = [login for login in grant.hosts if host in {login, login.split('.', 1)[0]}] if host else ['']
    if not named:
        return f'{grant.user}: refused -- its [deploy] host {host} is not a login host of its grant {list(grant.hosts)}'
    if len(named) > 1:
        return f'{grant.user}: refused -- its [deploy] host {host} is ambiguous: it names {named}; declare one in full'
    undeployed = deploy.get('undeployed', '')
    if not isinstance(undeployed, str):
        return (
            f'{grant.user}: refused -- [deploy] undeployed in {looked} is {undeployed!r}: state the reason it stays '
            'undeployed (a ruling, "user 2026-12-04"), or delete the key to deploy it'
        )
    root, refused = deploy_root(grant, deploy, as_deployed=as_deployed)
    if refused:
        return f'{grant.user}: refused -- {refused}'
    repos = tuple((r['name'], r['url'], r['ref']) for r in deploy.get('repos', ()) if {'name', 'url', 'ref'} <= set(r))
    role = deploy.get('role') or grant.role  # unstated: the family grant's role
    return Target(named[0], root, role, repos, undeployed=undeployed)


@dataclass(frozen=True)
class ConfigSource:
    """The config source an account renders from: this workstation's clone (its files) and that clone's origin."""

    clone: Path
    url: str


def config_source_of(live: Mapping[str, Any]) -> ConfigSource:
    """The workstation's config source, from its machine file's ``[devhost]`` (:func:`devsource.config_source`).

    Raises:
        ValueError: the machine file is not a render, or its clone's ``origin`` is absent or not an https url.

    """
    url = config_source(live)
    if urlsplit(url).scheme != 'https' or not valid_host(urlsplit(url).hostname or ''):
        msg = f'the config source {url} is not an https forge url: an account reads it with its stored reader token'
        raise ValueError(msg)
    return ConfigSource(Path(live[OWN_TABLE]['source']), url)


def account_host(grant: Grant) -> str:
    """The host-file name of *grant*'s account: ``<cluster>-<user>`` (:mod:`dev_lab.dev.accounthost`)."""
    return f'{grant.cluster_name}-{grant.user}'


def layer_refusal(grant: Grant, source: ConfigSource) -> str:
    """Why *grant*'s account cannot render its layer from *source*; ``''`` when it can. Read here, before any ssh."""
    name, family_file = account_host(grant), source.clone / 'family.toml'
    if not grant.cluster_name:
        return f'{grant.user}: refused -- its [[hpc.grant]] names no cluster, so it has no account file to render'
    family = tomllib.loads(family_file.read_text(encoding='utf-8')) if family_file.is_file() else {}
    if accounthost.grant_of(name, family) is None:
        return (
            f'{grant.user}: refused -- {family_file} declares no [[hpc.grant]] with cluster {grant.cluster_name!r} '
            f'and user {grant.user!r}: declare the grant in the family file'
        )
    if not (source.clone / host_file(name)).is_file():
        return (
            f'{grant.user}: refused -- {source.clone} has no {host_file(name)}: declare the account file there '
            '(dev_lab.dev.accounthost)'
        )
    return ''


def render_command(grant: Grant, target: Target, source: ConfigSource, *, reader: str = '', named: bool = False) -> str:
    """The shell line that renders *grant*'s machine file ON its account from the config source's clone there.

    The clone is ``<root>/repos/<config repo>``, fetched with the account's stored credential (refused, naming the door
    that places one, when none is stored for the forge); ``devhost drift`` prints what the render changes, then
    ``devhost render --write`` replaces the file, its old copy backed up. In the grant's ``setup`` environment.
    With *reader* (the login the role reads the config source as) the url names that login. *named* (a
    ``config_reader`` that is not the login the store's unnamed request is for,
    :meth:`~dev_lab.dev.hpcaccount.division.Division.named_reader`): its token is read from its OWN file through a
    get-only helper on these git calls alone (:func:`~dev_lab.dev.credstore.reader_git`), so nothing the fetch
    authenticates can write or reorder the shared store (measured 2026-11-22: git approved the reader after each
    pull and the ``store`` helper moved its line first, so the deploy's own check was answered by the read-only
    login). An account still holding the reader's line in the shared store has it MOVED first
    (:func:`~dev_lab.dev.credstore.move_reader_command`, once).
    """
    split = urlsplit(source.url)
    forge = split.hostname or ''
    url = split._replace(netloc=f'{reader}@{split.netloc}').geturl() if reader else source.url
    clone = shlex.quote(account_clone(target, source).as_posix())
    backups = f'"$HOME/{_BASE}/$(date -u +%y/%m/%d)/devhost"'
    held, store, git = f'@{forge}', STORE, 'git'
    if reader:
        held = f'://{reader}:[^@/]*@{forge}'
    if reader and named:
        store, git = READER_STORE, f'git {reader_git(forge)}'
    credential = (
        f"grep -qs '{held}' ~/{store} || {{ echo '[render] refused -- no stored reader credential for {forge} in "
        f'~/{store}: place one with python -m dev_lab.dev.hpcaccount credential {grant.user}@{target.host} --login '
        f"{reader or '<reader>'} --host-config <config source clone>'; exit 2; }}"
    )
    quoted = shlex.quote(url)
    fetch = (
        f'if [ -d {clone}/.git ]; then git -C {clone} remote set-url origin {quoted} '
        f'&& {git} -C {clone} pull -q --ff-only; '
        f'else {git} clone -q {quoted} {clone}; fi'
    )
    moved = [move_reader_command(forge, reader)] if reader and named else []
    name = account_host(grant)
    drift = in_checkout(target, ['-m', 'dev_lab.dev.devhost', 'drift'])
    render = in_checkout(target, ['-m', 'dev_lab.dev.devhost', 'render', '--host', name, '--write'])
    steps = [
        'export GIT_TERMINAL_PROMPT=0', *moved, credential, fetch, f'echo "[render] {name}: what the render changes"',
        f'{{ {drift} --from {clone} ; true; }}', f'{render} --from {clone} --backups {backups}',
    ]  # fmt: skip
    return f'( {" && ".join([*grant.setup, *steps])} )'


def repo_dir(target: Target, name: str) -> PurePosixPath:
    """*target*'s checkout of *name*: ``<root>/repos/<name>`` (:mod:`lab_commons.hpc.layout`).

    A ``~/`` root is an account deployed before the declared root (only :func:`declared_target`'s *as_deployed*
    read yields one): its checkouts sit at ``~/<root>/<name>``, the layout it was deployed with.
    """
    if target.root.startswith('~/'):
        return PurePosixPath(target.root, name)
    return PurePosixPath(paths_of_root(target.root).repo(name))


def checkouts_of(target: Target) -> list[Row]:
    """*target*'s declared repos as its account holds them: ``(name, checkout, url, ref)``."""
    return [(name, str(repo_dir(target, name)), url, ref) for name, url, ref in target.repos]


def account_clone(target: Target, source: ConfigSource) -> PurePosixPath:
    """Where *target*'s account holds its config-source clone: ``<root>/repos/<config repo>``."""
    return repo_dir(target, PurePosixPath(urlsplit(source.url).path).stem)


def in_checkout(target: Target, argv: Sequence[str]) -> str:
    """The shell line that runs ``python <argv>`` in *target*'s declared dev-lab checkout, with its venv.

    The venv's minor is checked first (:func:`~dev_lab.dev.pythontoolchain.minor_check` against the family
    :data:`VERSION`): measured 2026-11-27, a 3.13 venv under a checkout of 3.14 code crashed drift with a
    SyntaxError that named nothing.
    """
    kit, python = repo_dir(target, KIT), shell_interpreter('.')  # every cluster login host is POSIX
    return f'cd {kit} && {python} -c {shlex.quote(minor_check(VERSION))} && {python} {shlex.join(argv)}'


def deploy_command(grant: Grant, target: Target, source: ConfigSource, division: Division | None = None) -> str:
    """The shell line that runs *grant*'s own deploy on its DECLARED host (:mod:`dev_lab.dev.hpcaccount.transport`).

    After the kit's tick the account renders its own layer from *source* (:func:`render_command`); only a render that
    succeeds deploys. The deploy is passed its declared ``[hpc]`` slice
    (:func:`~dev_lab.dev.hpcaccount.grantslice.grant_slice`); with *division*, also the role and its table. It
    ends with :func:`~dev_lab.dev.hpcaccount.stayedbehind.settled`: a repo left behind its tip fails the account.
    It starts with :func:`~dev_lab.dev.hpcaccount._fleet_kit.reaped`: an earlier deploy's orphans are reaped first,
    and this one dies with its ssh session.
    """
    deploy = ['-u', '-m', 'dev_lab.dev.hpcaccount', 'deploy']  # -u: stdout and stderr reach the log in order
    deploy += ['--grant-table', json.dumps(grant_slice(grant), sort_keys=True)]
    if division is not None and (role := division.role_of(grant.user)):
        deploy += ['--fleet-role', role, '--role-table', json.dumps(dict(division.roles[role]), sort_keys=True)]
    refreshed = f'{first_install(grant, target)} && {refresh_kit(grant, target)}'
    reader = division.config_reader(grant.user) if division is not None else ''
    deployed = in_checkout(target, deploy)
    if grant.setup:  # the deploy runs in the cluster's declared environment, as its ticks run
        deployed = f'( {" && ".join([*grant.setup, deployed])} )'
    named = division is not None and division.named_reader(grant.user) == reader != ''
    rendered = render_command(grant, target, source, reader=reader, named=named)
    held = settled(f'{rendered} && {deployed}', grant, target.root, checkouts_of(target))
    return f'{reaped(grant)} ; {paused_guard(target.root)} && {refreshed} ; {held}'


def refresh_kit(grant: Grant, target: Target) -> str:
    """The shell line that brings *target*'s kit to its declared tip BEFORE the deploy runs, and records the sha.

    A dead account cannot heal itself: its kit moves only on its own cron tick, which never runs, so a fix to
    ``deploy`` would never reach it. The step is the kit's OWN tick (:mod:`dev_lab.dev.hpcaccount.tick`, the one
    writer of the host checkout), never a second refresh; in the grant's ``setup`` environment, as the cron line
    runs it (:func:`dev_lab.dev.hpcaccount.spec.tick_command`). The deploy follows whatever the tick exits: a
    research kit refreshes, then refuses to serve.
    """
    kit = repo_dir(target, KIT)
    cache = f'export UV_CACHE_DIR={uv_cache_of(target)}'  # the tick's uv: the ONE cache
    recorded = f'echo "[deploy-fleet] kit at $(git -C {kit} rev-parse HEAD)"'
    ref = next((ref for name, _url, ref in target.repos if name == KIT), '')
    tick = f'{cache} ; {in_checkout(target, ["-m", "dev_lab.dev.hpcaccount", "tick", KIT])} ; {recorded}'
    if ref:
        tick = f'{cache} ; {move_kit(grant, target, kit, ref)} ; {recorded}'
    return f'bash -lc {shlex.quote("; ".join([*grant.setup, tick]))}' if grant.setup else tick


def _target(grant: Grant, source: ConfigSource, division: Division | None) -> Target | str:
    """Where *grant*'s account deploys; else why it is refused (its role, its layer, then its declared host)."""
    if division is not None and (why := division.refusal(grant.user)):
        return f'{why}; refused'
    if why := layer_refusal(grant, source):
        return why
    try:
        return layer_target(grant, source)
    except (OSError, tomllib.TOMLDecodeError) as failed:
        return f'{grant.user}: refused -- its layer [deploy] could not be read: {failed}'


def deploy_fleet(
    grants: Sequence[Grant],
    accounts: Sequence[str],
    *,
    home: Path,
    source: ConfigSource,
    dry_run: bool,
    say: Callable[[str], None],
    launch: Launch = start,
    division: Division | None = None,
    nap: Callable[[float], None] = time.sleep,
    alarm: Callable[[Alarm], object] = sound,
) -> int:
    """Start each account's deploy on its declared host, then say each outcome as it ends (:func:`outcomes`).

    An account whose layer states ``[deploy] undeployed`` is skipped by name (user ruling 2026-12-04: Cirrus stays
    accessible, not deployed); naming it with ``--account`` is a refusal.

    2 when any account was refused, else 1 when any remote did not exit 0, else 0. *nap* is the wait between polls.
    A run that starts no account is a refusal naming why (2026-12-04: a run read as exit 0 had touched none), and
    the last line counts what started and how each ended. A run that refused or broke any account (not a dry run)
    raises one ``run`` alarm keyed ``deploy-fleet`` carrying that last line (*alarm*): a failed upgrade reaches a human.
    """
    if why := serving_twice_refusal(grants, accounts, division):
        say(f'deploy-fleet: refused -- {why}')
        return 2
    fleet: dict[str, Grant] = {}
    for grant in grants:  # a non-serving account's further grants are allocations, not hosts: its first one deploys
        fleet.setdefault(grant.user, grant)
    if unknown := sorted(set(accounts) - set(fleet)):
        say(f'deploy-fleet: refused -- {unknown} not in the declared fleet {sorted(fleet)}')
        return 2
    if not fleet:
        say('deploy-fleet: refused -- the machine file declares no [[hpc.grant]]')
        return 2
    refused: list[str] = []
    skipped: list[str] = []
    chosen: list[str] = []
    started: list[tuple[str, Path, int | Started]] = []
    for user in accounts or sorted(fleet):
        grant = fleet[user]
        path = dated_log(home, f'{user}.log', base=_BASE, kind=KIND)
        say(f'[deploy] {user}: target -- reading its layer; a login node is probed when it names none ...')
        target = _target(grant, source, division)
        if isinstance(target, str):
            say(target)
            _log_line(path, target, dry_run=dry_run)
            refused.append(user)
            continue
        if target.undeployed:  # declared, reachable, never deployed; named by --account it is a refusal
            layer = host_file(account_host(grant))
            say(f'{user}: declared accessible, not deployed ({target.undeployed}) -- delete [deploy] undeployed '
                f'in {layer} to deploy it')  # fmt: skip
            (refused if user in accounts else skipped).append(user)
            continue
        dest, command = f'{grant.user}@{target.host}', deploy_command(grant, target, source, division)
        role = (division.role_of(user) if division else '') or target.role or 'role undeclared'
        said = f'{user} ({role}): {"would start" if dry_run else "started"} {describe(dest, command)}  log {path}'
        say(said)
        _log_line(path, said, dry_run=dry_run)
        handle = None if dry_run else _launched(user, path, dest, command, launch=launch, say=say)
        if handle is not None:
            started.append((user, path, handle))
        (refused if not dry_run and handle is None else chosen).append(user)
    if not chosen:
        return _none_chosen(refused, skipped, url=source.url, dry_run=dry_run, say=say, alarm=alarm)
    broke = outcomes(started, say, kind=KIND, nap=nap)
    _say_closing(chosen, broke, refused, url=source.url, dry_run=dry_run, say=say, alarm=alarm)
    return 2 if refused else 1 if broke else 0


def _none_chosen(
    refused: list[str],
    skipped: list[str],
    *,
    url: str,
    dry_run: bool,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> int:
    """Say why no account started and, when any was refused (not a dry run), raise the ``deploy-fleet`` alarm; 2."""
    none = _none_deployed(refused, skipped, dry_run=dry_run)
    say(none)
    if refused and not dry_run:
        alarm(Alarm(RUN, url, 'deploy-fleet deployed no account', none, about='deploy-fleet'))
    return 2


def _say_closing(
    chosen: list[str],
    broke: int,
    refused: list[str],
    *,
    url: str,
    dry_run: bool,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """Say the closing count and, when any account was refused or broke (not a dry run), raise the alarm."""
    closing = _closing(chosen, broke, refused, dry_run=dry_run)
    say(closing)
    if (refused or broke) and not dry_run:
        alarm(Alarm(RUN, url, 'deploy-fleet did not deploy every account', closing, about='deploy-fleet'))


def _launched(
    user: str, path: Path, dest: str, command: str, *, launch: Launch, say: Callable[[str], None]
) -> int | Started | None:
    """*launch* the account's deploy into its log; ``None`` when it was refused before it ran (said and logged)."""
    say(f'[deploy] {user}: remote -- proving the SSH path to {dest} (BatchMode, {PROBE_S:.0f} s), then starting ...')
    with path.open('a', encoding='utf-8') as log:
        try:
            return launch(dest, command, log)
        except (RuntimeError, OSError) as failed:  # HoldRefused is a RuntimeError
            log.write(f'[deploy-fleet] {user}: refused before the deploy ran -- {failed}\n')
            say(f'{user}: refused -- {failed}')
            return None


def _none_deployed(refused: Sequence[str], skipped: Sequence[str], *, dry_run: bool) -> str:
    """The refusal of a run that started no account, naming each account's reason in brief."""
    why = [f'{", ".join(refused)} refused'] if refused else []
    why += [f'{", ".join(skipped)} declared accessible, not deployed'] if skipped else []
    return (
        f'deploy-fleet: refused -- no account {"would be" if dry_run else "was"} deployed: '
        f'{"; ".join(why) or "none was selected"} (each line above names its cause)'
    )


def _closing(chosen: Sequence[str], broke: int, refused: Sequence[str], *, dry_run: bool) -> str:
    """The run's last line: how many accounts started (or would), how each ended, and how many were refused."""
    names = f'{len(chosen)} {"would start" if dry_run else "started"} ({", ".join(chosen)})'
    ended = '' if dry_run else f': {len(chosen) - broke} exit 0' + (f', {broke} not 0' if broke else '')
    return f'deploy-fleet: {names}{ended}' + (f'; {len(refused)} refused ({", ".join(refused)})' if refused else '')


def _log_line(path: Path, line: str, *, dry_run: bool) -> None:
    """Write *line* to the account's dated deploy log FIRST, so an early exit still leaves its log.

    Measured 2026-11-20: two accounts' runs left no log at all. A dry run writes nothing.
    """
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as log:
            log.write(f'[deploy-fleet] {line}\n')


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``deploy-fleet`` and start it."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.hpcaccount deploy-fleet', description=__doc__.splitlines()[0])
    parser.add_argument('--account', action='append', default=[], help='one account of the fleet (repeatable)')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument(
        fleetcurrent.AT_INTEGRATION, action='store_true', help='deploy origin/<integration> from a temporary worktree'
    )
    parser.add_argument('--ref', default='', help=f'with {fleetcurrent.AT_INTEGRATION}: a sha integration holds')
    parser.add_argument(fleetcurrent.PINNED, default='', help=argparse.SUPPRESS)  # the inner run's resolved sha
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.ref and not args.at_integration:
        fleetcurrent.say(
            f'deploy-fleet: refused -- --ref names the sha {fleetcurrent.AT_INTEGRATION} deploys; add that flag'
        )
        return 2
    if (gate := fleetcurrent.deploy_gate(args)) is not None:
        return gate
    try:
        machine = reached_machine(args.account)
        live = machineconfig.machine()
        source = config_source_of(live)
    except (PermissionError, LookupError, ValueError) as refused:
        fleetcurrent.say(f'deploy-fleet: refused -- {refused}')
        return 2
    if why := stale_render(live):
        fleetcurrent.say(f'deploy-fleet: refused -- {why}')
        return 2
    return deploy_fleet(
        machine.grants,
        args.account,
        home=Path.home(),
        source=source,
        dry_run=args.dry_run,
        say=fleetcurrent.say,
        division=division_of(machine),
    )
