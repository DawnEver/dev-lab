"""VENV-FOLLOWS-THE-LOCK: a checkout's venv is re-bootstrapped when its environment inputs moved.

User ruling 2026-11-04: session venvs never followed the lock -- a main checkout's ``.venv`` ran an older kit than
its own ``uv.lock``, because only a served checkout's host tick compared the two. That comparison now has ONE
home, :func:`stale`: the key of :data:`ENV_INPUTS` against the stamp the last successful bootstrap wrote, so an
unchanged checkout costs one hash. Its callers:

* :func:`dev_lab.dev.hostrefresh.sync_venv` -- a checkout a workstation deploy or main sync keeps;
* ``--session-start``, the ``SessionStart`` hook (:data:`dev_lab.dev.agent_wiring.WIRING`) -- a stale venv detaches
  a background :func:`follow` and the hook returns at once;
* the ``post-checkout`` git hook (``githooks/base.toml``, advisory) -- ``--checkout``: it detaches a follow ONLY
  when the checkout has NO venv (a new worktree fires nothing else). A stale venv is left alone: a branch switch
  between locks that differ (a stack of PRs re-synced) started a bootstrap on every switch, whose live run
  (TREE-HAS-A-LIVE-RUN) refused the next merge mid-stack. The integration move still brings the venv along: the
  follow (session start, host tick) advances the checkout, then follows its lock; a test that needs the new lock
  meets verify's stale-env refusal, which names the sync door.

THE TOOLCHAIN FOLLOWS AS ONE (user ruling 2026-11-12: no human approval keeps a checkout current). The venv is one
of three things a checkout can be left behind on, and the follow takes them in dependency order: the CHECKOUT first
(:func:`dev_lab.dev.checkoutfollow.advance` -- a clean primary checkout fast-forwards onto integration, which may
move the lock), then the VENV, then the HOOKS (:func:`dev_lab.dev.hook_install.rewire` -- a stale or predecessor
shim never reaches the current table, so only something outside a git hook can replace it). ``--background``
detaches when any of the three is due -- or when a legacy ``.venv`` directory the pointer passed over is still
in place: the follow retries its drain (:func:`dev_lab.dev.venvcurrent.migrate`), which waits for no holder.
The bootstrap it runs starts from the checkout's current environment, never the one the follow was launched from.

A BROKEN VENV IS NEVER SILENT: ``--session-start`` names a published environment that holds no interpreter, with its
rebuild door (:func:`dev_lab.dev.venvcurrent.interpreterless`); the follow it detaches rebuilds it.

THE BEHIND NOTICE (``--session-start`` too, :func:`behind_notice`): one line when the trunk checkout's HEAD is
behind its LAST-FETCHED ``origin/<trunk>``, or the venv's git-installed dev-lab is not the commit that ref's
``uv.lock`` pins. A behind HEAD names what the follow does about it, or what stops it
(:func:`dev_lab.dev.checkoutfollow.obstacle`) -- never a ``git pull`` for a person; a venv-only lag names its sync
door. No network, no install, no prune: a few local git reads. The machine
file's notice is devhost's own once-per-session row (``devhost session-start``), never repeated here.

:func:`follow` skips while a run lives in the checkout or executes from its venv (TREE-HAS-A-LIVE-RUN,
:mod:`dev_lab.dev.liverun`): a stamp-less venv is retried by the next session start or checkout.

A FOLLOW NEVER COMPETES FOR THE BOX (:func:`native_deferred`): nobody waits for its native build, so while any other
work holds a build's memory it syncs the Python packages alone and says so. Measured 2027-01-02: a follow nobody had
asked for compiled a whole native and a seat's own, at its last crate, waited behind it. A main checkout left without
its native is due again, so the next session start builds it once the box is free.

``python -m dev_lab.dev.venvfollow [--root R] [--background | --checkout | --session-start]``; always exits 0.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

import lab_commons.launch as _door
from lab_commons.box import GB, holdings
from lab_commons.census import processes
from lab_commons.log import emit

from dev_lab.dev import (
    buildidentity,
    checkoutfollow,
    heavybox,
    hook_install,
    kitretired,
    liverun,
    nativelane,
    processkinds,
    venvcurrent,
    venvshare,
    vscodesettings,
)
from dev_lab.dev._dep_python import NoFittingPythonRefused, bootstrap_python
from dev_lab.dev.backgroundrun import detach_argv, held, holder
from dev_lab.dev.checkout import authority_for, git_out, worktrees
from dev_lab.dev.lockpins import Installed, installed_git, sync_door
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import HOME as VENV_HOME
from dev_lab.dev.venvpointer import current, current_interpreter

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from lab_commons.box import Holding
    from lab_commons.census import Process

__all__ = [
    'BOOTSTRAPPED',
    'BOOTSTRAP_TIMEOUT_S',
    'CURRENT',
    'ENV_INPUTS',
    'ENV_STAMP',
    'FAILED',
    'FAMILY_KIT',
    'LAG_WINDOW_S',
    'SKIPPED',
    'behind_notice',
    'bootstrap_timed_out',
    'busy',
    'detach_argv',
    'due',
    'env_key',
    'follow',
    'kit_lag',
    'main',
    'native_deferred',
    'native_due',
    'scratch',
    'stale',
    'stamp',
    'toplevel',
    'venv_python',
]

#: The files whose content decides a checkout's environment; the venv is re-bootstrapped when they change.
ENV_INPUTS: Final = ('pyproject.toml', 'uv.lock')
#: The key of :data:`ENV_INPUTS` the venv was last bootstrapped at, written only after a bootstrap succeeds.
ENV_STAMP: Final = '.lab-host-env'

#: How long a lag of the last-fetched integration may stand before :func:`kit_lag` says it loudly: a follow lands a
#: fresh pin within minutes, so a lag past an hour is one nothing is following (a dead hearer's kit, 2026-12-07).
LAG_WINDOW_S: Final = 3600.0

#: What :func:`follow` did.
CURRENT: Final = 'current'
BOOTSTRAPPED: Final = 'bootstrapped'
FAILED: Final = 'bootstrap failed'
SKIPPED: Final = 'skipped: a live run'
NO_PYTHON: Final = 'refused before the bootstrap: no fitting interpreter'
#: The distribution whose installed commit the behind notice compares with the integration lock's pin.
FAMILY_KIT: Final = 'dev-lab'
#: One follow per checkout at a time (measured 2026-11-17: four session starts in a row detached four follows of one
#: worktree, whose bootstraps published over and reclaimed each other until its venv pointer named a deleted env).
FOLLOW_LOCK: Final = 'follow.lock'


#: Said when the detached follow could not leave this process's job (#1002): it runs, but a job closed with the hook
#: or the session ends it, and its build lock and half-built environment were all that was left.
DIES_WITH_THE_HOOK: Final = (
    'the follow started inside this hook`s job (Windows refused the breakaway), so it ends when the hook does and may '
    'leave a half-built environment; run it in the foreground: python -m dev_lab.dev.venvfollow --root'
)


def follow_lock(checkout: Path) -> Path:
    """*checkout*'s follow lock, beside its environments: one per checkout, not one per repository."""
    return checkout / VENV_HOME / FOLLOW_LOCK


def venv_python(checkout: Path) -> Path:
    """*checkout*'s own CURRENT venv interpreter (:mod:`dev_lab.dev.venvpointer`)."""
    return current(checkout).joinpath(*VENV_LAYOUTS[os.name][1:])


def env_key(checkout: Path) -> str:
    """The key of *checkout*'s :data:`ENV_INPUTS` as they are on disk; an absent file keys as empty."""
    digest = hashlib.sha256()
    for name in ENV_INPUTS:
        path = checkout / name
        digest.update(hashlib.sha256(path.read_bytes() if path.is_file() else b'').digest() + name.encode())
    return digest.hexdigest()


def stale(checkout: Path) -> str | None:
    """The key to stamp when *checkout*'s venv is missing or stamped at other inputs; ``None`` when current."""
    key, path = env_key(checkout), current(checkout) / ENV_STAMP
    if venv_python(checkout).is_file() and path.is_file() and path.read_text(encoding='utf-8') == key:
        return None
    return key


def stamp(checkout: Path, key: str) -> str:
    """Record that *checkout*'s venv was bootstrapped at *key*; ``''``, else the refusal and nothing written.

    A venv whose installed git pins differ from *checkout*'s ``uv.lock`` is never stamped
    (:func:`dev_lab.dev.venvshare.unpinned`): a stamp is what makes it current and lends it to every sibling.
    """
    env = current(checkout)
    if stale_pins := venvshare.unpinned(env, checkout / 'uv.lock'):
        return (
            f'[venvfollow] REFUSED to stamp {env}: it holds other git pins than {checkout.as_posix()}/uv.lock '
            f'({stale_pins}), so it stays stale and lends nothing. Door: {sys.executable} -m dev_lab.dev.dep --sync '
            f'--root {checkout.as_posix()} --no-native (a fresh sync from the lock, no borrow), then retry.'
        )
    path = env / ENV_STAMP
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key, encoding='utf-8')
    return ''


def busy(checkout: Path, *, census: Callable[[], Iterable[Process]] = processes) -> str:
    """The live runs reading *checkout*, described; ``''`` when there are none.

    A process executing from the venv is no obstacle (dev-lab #632): the bootstrap builds a new environment beside
    it and publishes that, so the one it runs from never moves.
    """
    runs = liverun.live_runs(checkout, census=census)
    return processkinds.describe(runs) if runs else ''


def missing_python(checkout: Path) -> str:
    """The NO-FITTING-PYTHON wall a bootstrap of *checkout* would die on; ``''`` when an interpreter fits.

    MEASURED (a consumer, #1): a 3.13 host met a repo needing 3.14; the follow named the wall yet started the
    bootstrap, which died and left its build lock behind. The wall is read BEFORE anything starts.
    """
    try:
        bootstrap_python(checkout)
    except NoFittingPythonRefused as wall:
        return str(wall)
    return ''


def native_deferred(checkout: Path, *, claims: Callable[[], Sequence[Holding]] = holdings) -> str:
    """The line saying *checkout*'s native build waits for a free box; ``''``: it declares none, or the box is free."""
    if not nativelane.asks_native(checkout, buildidentity.declared(checkout)):
        return ''
    other = next((one for one in claims() if one.mem_bytes >= heavybox.BUILD_MEM_GB * GB), None)
    if other is None:
        return ''
    return (
        f'[venvfollow] {checkout}: the Python packages follow the lock now; the native build waits, the box is at work '
        f'for {other.what} (pid {other.pid}). Needed before that: {nativelane.bootstrap_line(checkout)}'
    )


def native_due(checkout: Path) -> bool:
    """Whether a MAIN checkout's current env lacks a native it builds: a follow that deferred it left it so.

    A lane is left as its seat made it: ``dep --no-native`` is that seat's choice.
    """
    gone = nativelane.missing(checkout, current(checkout))
    return bool(gone) and nativelane.asks_native(checkout, gone) and checkoutfollow.primary(checkout)


def _bootstrap(checkout: Path) -> int:
    """``dep --bootstrap`` IN *checkout* (it moves a primary checkout only from itself), from the current env."""
    argv = [current_interpreter(), '-m', 'dev_lab.dev.dep', '--bootstrap', str(checkout)]
    if why := native_deferred(checkout):
        emit(why)
        argv.append('--no-native')
    try:
        return _door.run(argv, cwd=checkout, check=False, timeout=BOOTSTRAP_TIMEOUT_S).returncode
    except subprocess.TimeoutExpired:
        emit(bootstrap_timed_out(checkout), err=True)
        return 1


#: The wall on the follow's one bootstrap: a cold ``uv sync`` with native wheels, measured well under it.
BOOTSTRAP_TIMEOUT_S: Final = 1800


def bootstrap_timed_out(checkout: Path) -> str:
    """The one line a follow's bootstrap that outran its wall leaves: the step, the wall, the door."""
    return (
        f'[venvfollow] VENV-FOLLOWS-THE-LOCK: `dep --bootstrap {checkout}` outran its {BOOTSTRAP_TIMEOUT_S}s wall '
        f'and was stopped; the venv was NOT re-stamped. Door: run `python -m dev_lab.dev.dep --bootstrap {checkout}` '
        f'in the foreground to see the step that stalls (a held lock names its holder), then retry.'
    )


def follow(
    checkout: Path,
    *,
    bootstrap: Callable[[Path], int] = _bootstrap,
    busy: Callable[[Path], str] = busy,
    missing: Callable[[Path], str] = missing_python,
) -> str:
    """Re-bootstrap *checkout*'s venv when :func:`stale`, unless a run lives there or no interpreter fits it."""
    key = stale(checkout)
    if key is None:
        if not native_due(checkout) or native_deferred(checkout):
            return CURRENT
        key = env_key(checkout)
    if runs := busy(checkout):
        return f'{SKIPPED} ({runs})'
    if wall := missing(checkout):
        return f'{NO_PYTHON}; {wall}'
    if bootstrap(checkout):
        return FAILED
    if refused := stamp(checkout, key):
        return f'{FAILED}: {refused}'
    return BOOTSTRAPPED


def _pin(lock: str) -> str | None:
    """The commit *lock* (``uv.lock`` text) pins :data:`FAMILY_KIT` at, or ``None``."""
    for package in tomllib.loads(lock).get('package', []):
        git = package.get('source', {}).get('git')
        if package.get('name') == FAMILY_KIT and isinstance(git, str) and '#' in git:
            return git.rpartition('#')[2]
    return None


def _lags(root: Path, installed: Iterable[Installed] | None) -> tuple[list[str], str, int, float] | None:
    """*root*'s lags of the last-fetched integration: ``(lags, authority, behind, since)``; ``None`` if none.

    *since* is when the oldest lag began: the commit time of the oldest integration commit HEAD lacks (judged on the
    trunk only), or of the last commit that moved integration's ``uv.lock`` when the venv's kit is not its pin.
    """
    trees = worktrees(root)
    if not trees:
        return None
    trunk = trees[0][1]
    authority = authority_for(root, trunk)
    if authority == trunk:
        return None  # no fetched origin: nothing to compare with offline
    lags: list[str] = []
    began: list[float] = []
    branch = (git_out(root, 'rev-parse', '--abbrev-ref', 'HEAD') or '').strip()
    behind = int((git_out(root, 'rev-list', '--count', f'HEAD..{authority}') or '0').strip() or 0)
    behind = behind if branch == trunk else 0
    if behind:
        lags.append(f'HEAD is {behind} commit(s) behind {authority} (last fetch)')
        began += _first_time(git_out(root, 'log', '--reverse', '--format=%ct', f'HEAD..{authority}'))
    pinned = _pin(git_out(root, 'show', f'{authority}:uv.lock') or '')
    kit = next((one.commit for one in (installed_git() if installed is None else installed) if one.name == FAMILY_KIT),
               None)  # fmt: skip
    if pinned and kit and kit != pinned:
        lags.append(f'venv {FAMILY_KIT} {kit[:10]} is not {pinned[:10]}, the pin in {authority}')
        began += _first_time(git_out(root, 'log', '-1', '--format=%ct', authority, '--', 'uv.lock'))
    if not lags:
        return None
    return lags, authority, behind, min(began, default=0.0)


def _first_time(out: str | None) -> list[float]:
    """The first commit time of a ``--format=%ct`` listing, as a one-item list; ``[]`` when there is none."""
    stamps = (out or '').split()
    return [float(stamps[0])] if stamps and stamps[0].isdigit() else []


def behind_notice(root: Path, *, installed: Iterable[Installed] | None = None) -> str | None:
    """One line when *root* or its venv lags the last-fetched integration, naming the update door; else ``None``.

    Integration is ``origin/<trunk>``, the trunk the main checkout's branch. HEAD is judged only on the trunk (a lane
    behind it is normal); the venv's :data:`FAMILY_KIT` against the pin in that ref's ``uv.lock`` everywhere.
    """
    if (found := _lags(root, installed)) is None:
        return None
    lags, authority, behind, _since = found
    if behind:
        why = checkoutfollow.obstacle(root)
        return f'BEHIND: {"; ".join(lags)}. ' + (
            f'The primary checkout stays behind {authority}; the follow leaves it: {why}.'
            if why
            else 'The follow fast-forwards it and syncs its venv in the background.'
        )
    door = sync_door(root).replace('<venv python>', str(venv_python(root)))
    return f'BEHIND: {"; ".join(lags)}. Sync it: {door} {root}'


def kit_lag(root: Path, *, now: float, installed: Iterable[Installed] | None = None) -> str | None:
    """One LOUD line when *root* has lagged the last-fetched integration past :data:`LAG_WINDOW_S`; else ``None``.

    The lags :func:`behind_notice` reads (one check), aged: a lag no follow took within the window means none runs
    for this checkout -- a hearer on such a kit was dead for 589000 s (2026-12-07) and only a person noticed. Said at
    session start and on the hearer's tick, naming the follow door.
    """
    if (found := _lags(root, installed)) is None:
        return None
    lags, _authority, _behind, since = found
    if not since or now - since <= LAG_WINDOW_S:
        return None
    return (
        f'KIT LAGS for {(now - since) / 3600:.1f} h (past the {LAG_WINDOW_S / 3600:.0f} h window): {"; ".join(lags)}. '
        f'Follow it: {venv_python(root)} -m dev_lab.dev.venvfollow --root {root.as_posix()}'
    )


def scratch(root: Path) -> bool:
    """Whether *root* declares :data:`~dev_lab.dev.nativelane.SCRATCH_KEY` ``= false`` (config or a creating ``-c``)."""
    return (git_out(root, 'config', '--type=bool', '--get', nativelane.SCRATCH_KEY) or '').strip() == 'false'


def toplevel(cwd: Path) -> Path | None:
    """The checkout *cwd* lies in, or ``None`` outside git."""
    out = (git_out(cwd, 'rev-parse', '--show-toplevel') or '').strip()
    return Path(out) if out else None


def due(checkout: Path) -> bool:
    """*checkout*'s venv is stale or holds the retired pointer, it is behind, a hook is off, or a retired kit file."""
    return (
        stale(checkout) is not None
        or native_due(checkout)
        or venvcurrent.pending_migration(checkout)
        or checkoutfollow.behind(checkout)
        or hook_install.unwired(checkout)
        or bool(kitretired.leftovers(checkout))
    )


def _session_root(stdin: TextIO) -> Path | None:
    try:
        payload = json.load(stdin)
    except ValueError:
        payload = {}
    cwd = (payload if isinstance(payload, dict) else {}).get('cwd') or Path.cwd()
    return toplevel(Path(cwd))


def _follow_checkout_files(root: Path) -> None:
    """The files a checkout derives from its kit: the hook shims, the editor settings, the retired kit files gone."""
    for said in (hook_install.rewire(root), vscodesettings.follow(root), kitretired.retire(root)):
        if said:
            emit(said)


def _session_notices(root: Path) -> None:
    """What a session start says of *root*: a published venv without its interpreter, then the behind notice."""
    if broken := venvcurrent.interpreterless(root):
        emit(f'venv {root}: {broken}')
    if notice := kit_lag(root, now=time.time()) or behind_notice(root):
        emit(notice)


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """Follow integration, the lock and the hooks: inline, ``--background``, ``--checkout``, ``--session-start``."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.venvfollow', description=main.__doc__)
    parser.add_argument('--root', type=Path, default=None, help='the checkout (default: the one cwd lies in)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--background', action='store_true', help='detach a follow when stale and return at once')
    mode.add_argument('--checkout', action='store_true', help='post-checkout: detach a follow only when no venv')
    mode.add_argument('--session-start', action='store_true', help='the SessionStart hook: --background on its cwd')
    args = parser.parse_args(argv)
    try:
        root = _session_root(stdin or sys.stdin) if args.session_start else (args.root or toplevel(Path.cwd()))
        if root is None:
            return 0
        if args.background or args.session_start or args.checkout:
            wanted = (not venv_python(root).is_file() and not scratch(root)) if args.checkout else due(root)
            if wanted and args.checkout and (kept := nativelane.adopt(root)):  # before the bootstrap it governs
                emit(kept)
            if wanted and not detach_argv(root, ['-m', 'dev_lab.dev.venvfollow', '--root', str(root)]):
                emit(f'venv {root}: {DIES_WITH_THE_HOOK} {root}')
            if args.session_start:
                _session_notices(root)
            return 0
        follow_lock(root).parent.mkdir(parents=True, exist_ok=True)
        with held(root, at=follow_lock(root)) as mine:
            if not mine:
                emit(
                    f'venv {root}: another follow of this checkout is running ({holder(follow_lock(root))}); it covers'
                    ' this one -- wait for it, or end a hung one with python -m dev_lab.dev.stoprun --pid <pid>'
                )
                return 0
            if moved := checkoutfollow.advance(root):
                emit(moved)
            emit(f'venv {root}: {follow(root)}')
            if retired := venvcurrent.migrate(root, census=processes):
                emit(retired)
            _follow_checkout_files(root)
    except OSError as exc:  # a hook never blocks the session or the git verb it serves
        emit(f'venv follow did not run: {exc}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
