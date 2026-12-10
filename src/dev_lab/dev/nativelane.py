"""PYTHON FIRST, NATIVE QUEUED: a bootstrap publishes the env without its native extension, then builds the native.

Consumer v1 #1319 (97790): a worktree that only needed ``dev_lab`` importable -- a commit hook during a review fix --
waited hours for the 8 GB native build admission. So :mod:`dev_lab.dev.dep` ``--bootstrap`` over a tree whose
declared natives (:func:`dev_lab.dev.buildidentity.declared`) must build first syncs everything else
(:func:`python_only`) and PUBLISHES it, through the one pointer, then runs the boxed native build into a fresh env
and republishes when it lands. A refused build leaves the Python env current; a verify whose tests import a missing
native meets :func:`refusal`, which names the pending build's door.

A SOURCE-ONLY LANE (v1 #1813) opts out by a declared per-worktree git config key, :data:`KEY` ``= false``, set by
this module's door: ``python -m dev_lab.dev.nativelane off|on [ROOT]``. Its bootstrap stops after the Python env, and
the refusal names the door that turns the build back on. The key is worktree-scoped (``git config --worktree``, the
door enabling ``extensions.worktreeConfig``), so one lane's opt-out never reaches a sibling.

DECIDED UP FRONT (consumer #1816): ``off`` exists only after ``worktree add``, whose post-checkout hook has already
detached the first bootstrap. So a lane is created source-only by ``git -c lab.nativeBuild=false worktree add ...``:
git hands the ``-c`` key to the hook, and the post-checkout follow (:mod:`dev_lab.dev.venvfollow` ``--checkout``)
keeps it in the new worktree's own config (:func:`adopt`) BEFORE it detaches that bootstrap. No second door: the key
is the one declaration, and the command line only sets it at creation.

A WAITING BUILD NAMES ITS DOOR (:func:`while_queued`): while the native build waits for box admission, the bootstrap
says -- at the start of the wait and every :data:`WAIT_EVERY_S` -- whether the Python env is already published (where,
at which dev-lab), the source-only door and the stop door of the queued build: a seat sat 40 min on ``lacking mem_gb``
not knowing its hooks already worked.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import tomllib
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import buildidentity, hoststrength, venvpointer

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    'KEY',
    'SCRATCH_KEY',
    'adopt',
    'asks_native',
    'bootstrap_line',
    'door_line',
    'held_back',
    'main',
    'missing',
    'opted_out',
    'pending',
    'python_only',
    'queued',
    'refusal',
    'set_source_only',
    'while_queued',
]

#: The per-worktree git config key; ``false`` declares a source-only lane.
KEY: Final = 'lab.nativeBuild'
#: ``false`` (``git -c lab.venvFollow=false worktree add``) declares a scratch tree its creator bootstraps itself:
#: the post-checkout follow detaches no bootstrap there. 2026-12-09: a relock's tree raced its own detached bootstrap
#: for the build lock, and the relock's door was refused every time.
SCRATCH_KEY: Final = 'lab.venvFollow'

_GIT: Final = shutil.which('git') or 'git'
#: How often a native build still waiting for box admission repeats :func:`queued` (seconds).
WAIT_EVERY_S: Final = 300.0
#: ``git config --unset`` exits 5 when the key is not set: the build is already on.
_UNSET: Final = 5


def _git(root: Path, *args: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60,
        check=False,
    )  # fmt: skip
    return done.returncode, (done.stdout or done.stderr).strip()


def opted_out(root: Path) -> bool:
    """Whether *root* declares :data:`KEY` ``= false`` (a source-only lane); no git or no key is ``False``."""
    try:
        code, value = _git(root, 'config', '--type=bool', '--get', KEY)
    except OSError:
        return False
    return code == 0 and value == 'false'


def asks_native(root: Path, natives: object) -> bool:
    """Whether bootstrapping *root* asks the box for its native build.

    It does when *root* has natives, its lane builds them, and the host's native build is not held
    (:func:`hoststrength.native_build_held`: a weak host builds once it declares its low-memory build profile).
    """
    return bool(natives) and not (opted_out(root) or hoststrength.native_build_held())


def _declared_here(root: Path) -> bool:
    """Whether *root*'s own worktree config holds :data:`KEY` ``= false`` (a ``-c`` key is not in it)."""
    code, value = _git(root, 'config', '--worktree', '--type=bool', '--get', KEY)
    return code == 0 and value == 'false'


def set_source_only(root: Path, *, enabled: bool) -> str:
    """Set or clear the source-only declaration in *root*'s own config; a refusal, else ``''``."""
    if enabled:
        steps = [('config', 'extensions.worktreeConfig', 'true'), ('config', '--worktree', KEY, 'false')]
    else:
        steps = [('config', '--worktree', '--unset-all', KEY)]
    for step in steps:
        code, said = _git(root, *step)
        if code and not (not enabled and code == _UNSET):  # 5: the key was not set -- already on
            return f'REFUSED: git {" ".join(step)} in {root} failed ({said}); {root} must be a git worktree.'
    return ''


def adopt(root: Path) -> str:
    """Keep a creation-time ``git -c lab.nativeBuild=false worktree add`` in *root*'s own config; the line it says."""
    if not opted_out(root) or _declared_here(root):
        return ''
    kept = f'[dep] {root} is a source-only lane: its creation-time {KEY}=false is kept.'
    return set_source_only(root, enabled=True) or kept


#: The door on a box that cannot build the native (v1 #705 c162294): the evidence is produced elsewhere.
NO_NATIVE_HERE: Final = (
    'push, and read the native verdict from the forge part tests/rust (VERDICTS-FROM-THE-FORGE); for a native step '
    'you must run, ask a native-capable seat CC (D632).'
)


def door_line(root: Path, state: str) -> str:
    """The command turning *root*'s native build ``on`` or ``off``."""
    return f'{sys.executable} -m dev_lab.dev.nativelane {state} {root}'


def bootstrap_line(root: Path) -> str:
    """The command bootstrapping *root*."""
    return f'{sys.executable} -m dev_lab.dev.dep --bootstrap {root}'


def _project(root: Path) -> str:
    try:
        name = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8')).get('project', {}).get('name')
    except OSError, tomllib.TOMLDecodeError:
        return ''
    return name.lower().replace('_', '-').replace('.', '-') if isinstance(name, str) else ''


def python_only(root: Path, natives: dict[str, str]) -> list[str]:
    """The ``uv sync`` flags leaving *natives* out: the root project by ``--no-install-project``, others by name."""
    own = _project(root)
    flags = ['--no-install-project'] if any(name.replace('_', '-') == own for name in natives) else []
    return flags + [f'--no-install-package={name}' for name in natives if name.replace('_', '-') != own]


def held_back(root: Path) -> str:
    """The line saying *root*'s bootstrap stops after the Python env, else ``''``.

    It stops on a WEAK HOST declaring no build profile (:func:`dev_lab.dev.hoststrength.native_build_held`, user
    ruling 2026-12-06 amended by D2 2026-12-08), before the native build's box claim, and in a declared source-only
    lane.
    """
    if weak := hoststrength.native_build_held():
        return f'[dep] REFUSED native build of {root}: {weak}'
    if not opted_out(root):
        return ''
    return (
        f'[dep] {root} is a source-only lane ({KEY}=false): the Python env is published and no native build is '
        f'queued. Turn it back on: {door_line(root, "on")}, then {bootstrap_line(root)}'
    )


def _site_packages(prefix: Path) -> list[str]:
    return [str(p) for p in (*prefix.glob('Lib/site-packages'), *prefix.glob('lib/python*/site-packages'))]


def dev_lab_at(prefix: Path) -> str:
    """The dev-lab revision the environment at *prefix* carries: its git commit, else its version; ``'?'`` unknown."""
    found = list(metadata.distributions(name='dev-lab', path=_site_packages(prefix)))
    if not found:
        return '?'
    dist = found[0]
    try:
        url: object = json.loads(dist.read_text('direct_url.json') or '{}')
    except ValueError:
        url = {}
    said = cast('dict[str, object]', url) if isinstance(url, dict) else {}
    vcs = said.get('vcs_info')
    if isinstance(vcs, dict) and (commit := cast('dict[str, object]', vcs).get('commit_id')):
        return str(commit)[:12]
    if isinstance(where := said.get('url'), str) and where.startswith('file:'):
        code, head = _git(Path.from_uri(where), 'rev-parse', '--short=12', 'HEAD')
        if code == 0 and head:
            return head
    return dist.version or '?'


def queued(root: Path, pid: int | None = None) -> str:
    """The line while the native build waits for the box: is the Python env already published, and the doors."""
    env = venvpointer.current(root)
    if env != Path(root) / venvpointer.POINTER and env.is_dir():
        now = (
            f'the Python env is ALREADY published at {env} with dev-lab {dev_lab_at(env)} '
            f'(dev_lab, hooks and lint run now)'
        )
    else:
        now = f'the Python env is NOT yet published ({Path(root) / venvpointer.POINTER} names none): hooks wait too'
    stop = f'{sys.executable} -m dev_lab.dev.stoprun --pid {os.getpid() if pid is None else pid} --lane {root}'
    return (
        f'[dep] the native build of {root} is queued for the box; {now}. Not needed here: '
        f'{door_line(root, "off")} and stop the queued build: {stop}; or up front: '
        f'git -c {KEY}=false worktree add ...'
    )


def while_queued(
    root: Path, build: Callable[[], int], admitted: Callable[[Path], bool], every: float = WAIT_EVERY_S
) -> int:
    """Run *build*, saying :func:`queued` now and every *every* seconds until *admitted* (``root``) or it ends."""
    emit(queued(root))
    done = threading.Event()

    def repeat() -> None:
        while not done.wait(every):
            if admitted(root):
                return
            emit(queued(root))

    beat = threading.Thread(target=repeat, name='native-queued', daemon=True)
    beat.start()
    try:
        return build()
    finally:
        done.set()
        beat.join()


def pending(root: Path) -> str:
    """The line after a native build that did not land: the Python env stays current, and the door to queue it again."""
    return (
        f'[dep] the native build of {root} did not land and left nothing behind; its Python env stays current, and a '
        f'verify importing the native is refused (NATIVE-BUILD-PENDING). Queue it again: {bootstrap_line(root)}'
    )


def missing(root: Path, prefix: Path) -> list[str]:
    """Each native *root* declares that the environment at *prefix* does not carry."""
    carried = buildidentity.installed(prefix)
    return sorted(name for name in buildidentity.declared(root) if name not in carried)


def refusal(root: Path, prefix: Path) -> str | None:
    """Why a run in *prefix* cannot import *root*'s natives -- the pending build, or the opt-out -- and its door."""
    if not (gone := missing(root, prefix)):
        return None
    names = ', '.join(gone)
    if opted_out(root):
        return (
            f'verify: refused (SOURCE-ONLY-LANE) -- {root} is a source-only lane ({KEY}=false), so its '
            f'environment carries no native build ({names}) for these tests to import. '
            f'Door: {door_line(root, "on")}, then {bootstrap_line(root)}; {NO_NATIVE_HERE}'
        )
    return (
        f'verify: refused (NATIVE-BUILD-PENDING) -- the native build ({names}) of {root} is pending: its '
        f'environment is the Python-first one, published while the native build waits for the box or after the '
        f'box refused it. Door: '
        f'{bootstrap_line(root)} (it queues the build again), or wait for the queued one to republish. A host that '
        f'holds native builds back, or a box too small to build it, needs neither: {NO_NATIVE_HERE}'
    )


def main(argv: list[str] | None = None) -> int:
    """``off`` declares *ROOT* a source-only lane; ``on`` removes the declaration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state', choices=('on', 'off'))
    parser.add_argument('root', nargs='?', type=Path, default=Path())
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if refused := set_source_only(root, enabled=args.state == 'off'):
        emit(refused)
        return 1
    emit(f'{root}: native build {"skipped (source-only lane)" if args.state == "off" else "on"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
