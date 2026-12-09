"""THE FORGE RELOCKS INTEGRATION: a stale ``uv.lock`` on ``origin/<integration>`` rides ONE ROLLING pull request.

So does every other :data:`~dev_lab.dev.lockcheck.FRESHENED` input below the newest -- the Rust toolchain and
dev-lab's uv pin, which is written by the uv it raises to (a host without that uv refuses, naming the update).

FRESHNESS IS ONE PARTY'S JOB (2026-10-21). Every commit is judged on its PIN alone, on the forge
(:mod:`dev_lab.dev.famtests.lockpin`), and :func:`main` runs where the family binds the ``relock`` role
(:mod:`dev_lab.dev.roles`): for a GitHub repo in GitHub Actions by default (user rulings D129, D131) -- the rendered
``relock.yml`` (:mod:`dev_lab.dev.ciworkflows`), hourly and on ``workflow_dispatch`` -- and for a Gitea repo, which
carries no workflow for it, on its bound ops host's hourly ``[ops.relock]`` duty (user ruling D139,
:mod:`dev_lab.ops.relock`); no serve tick, HPC account or workstation relocks itself -- a lock past ``lock/lag``
makes the tick TRIGGER this executor (user ruling D79, :mod:`dev_lab.dev.relocktrigger`). Either is small, so it is
LOCK-ONLY: the door resolves ``uv.lock`` (and ``Cargo.lock``, ``rust-toolchain.toml``, the uv pin with it) with
``--lock-only`` from the job's own kit and builds no environment of the repo; a render due in the tree runs under
a dev-lab-only kit of the NEW pin (:func:`render_kit`), never the repo's environment. A relock that did not happen
is the drift census's ``relock`` finding (:func:`dev_lab.dev.drift.relock_finding`), raised by :func:`main` too.

ONE ROLLING RELOCK PER REPO (user ruling 2026-11-05). Consumers follow their in-house siblings' integration line,
so every sibling merge made every consumer's lock stale, and each opened its own ``pr/relock-<dist>-<sha>``
pull request with a full verification: 114 relock merges in two weeks, half of all merges in the small repos.
Now the relock lives on ONE branch, :data:`BRANCH`, with no sha in its name:

* :func:`carry` reads ``origin/<integration>`` through :func:`dev_lab.dev.lockcheck.stale` -- the ONE staleness
  reading -- in a detached worktree under the repository's git directory, and :func:`chosen` keeps the moves due;
* nothing due: an open relock pull request is closed (integration already holds what it carried), else nothing;
* the open relock already carries exactly these moves on exactly this integration tip (:func:`carried`): nothing;
* else the door rewrites the lock ON THE CURRENT TIP -- a tip that moved while the pull request was open is
  rebuilt on, never merged into -- and every renderer due in the tree is run again with the new pin
  (:func:`rerender`, read off :data:`dev_lab.dev._famfiles_registry.RENDERERS`); both are ONE commit on integration,
  force-pushed to :data:`BRANCH` with a lease on the head it replaces (a racing writer loses the push and the
  next tick reads afresh), and the open pull request's body is rewritten, or one is opened. It merges like every
  other once its parts pass.

THIRD-PARTY MOVES ON A CADENCE, IN-HOUSE MOVES AT ONCE (user ruling 2026-11-05). A moved package is IN-HOUSE when
the lock sources it from git FOLLOWING a line -- no ``rev``/``tag`` pin
(:func:`~dev_lab.dev._relock_lockfile.in_house`): exactly a floated family sibling, read off the lock, never listed.
Everything else -- an index package, the Rust toolchain, the uv pin -- is third-party and moves only when
:func:`third_party_due`: the newest relock commit on integration's history that carried the full upgrade (trailer
:data:`SCOPE` ``full``) is at least the repo's declared ``[tool.dev_lab.relock] third_party_every`` old
(:func:`cadence`, default :data:`DEFAULT_CADENCE`). Declared in the REPO'S pyproject, not a host's serve config:
every host serving the repo reads the one cadence at the tip it relocks. An in-house relock before the cadence
upgrades only its sibling names (``--upgrade-package``), so a third-party move never rides early.

A step that cannot finish RAISES :class:`RelockFailed` naming why (no integration branch, the resolution could
not run, the door failed or moved nothing, the push lost its lease); :func:`main` alarms it and the next run
tries afresh.

``python -m dev_lab.dev.relock [--root R] [--github-output FILE]``: carry R's relock (the one verb of the CI job and
the ops duty); exit 1 on a :class:`RelockFailed` or a ``relock`` drift finding, each named with its door.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator, Sequence
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev._dep_project import OtherUvRefused, lock_writer, pin_file, uv_remedy
from dev_lab.dev._relock_lockfile import canon, dist_of, in_house
from dev_lab.dev.famfiles import due_renderers, render_repo
from dev_lab.dev.family import declared_table
from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.forgenotice import duration
from dev_lab.dev.labsession import machine_env
from dev_lab.dev.lockcheck import (
    FRESHENED,
    LOCK,
    UV_PIN,
    mount_submodules,
    newest_stable,
    newest_uv,
    refreshable,
    stale,
    uv_version,
)
from dev_lab.dev.nativelane import SCRATCH_KEY
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.trackedrender import RenderRefused
from dev_lab.dev.venvpointer import current

if TYPE_CHECKING:
    from dev_lab.dev.forgework import PullRequest
    from dev_lab.dev.lanepolicy import Policy
    from dev_lab.dev.netverb import Report

__all__ = [
    'BRANCH',
    'DEFAULT_CADENCE',
    'FULL',
    'IN_HOUSE',
    'SCOPE',
    'TITLE',
    'RelockFailed',
    'cadence',
    'carried',
    'carry',
    'chosen',
    'detached_worktree',
    'door_upgrade',
    'failure_line',
    'kit_spec',
    'lock_only_rerender',
    'lock_only_upgrade',
    'main',
    'render_kit',
    'rerender',
    'siblings',
    'third_party_due',
]  # fmt: skip

#: THE one relock branch of a repository, inside the declared ephemeral ``pr/*`` namespace; no sha in its name.
BRANCH: Final = 'pr/relock'
#: The title of every relock commit and pull request; what it carries is in its body.
TITLE: Final = 'build(deps): relock to the newest resolution'
#: The trailer a relock commit names its scope by: :data:`FULL` (every move) or :data:`IN_HOUSE` (siblings only).
SCOPE: Final = 'Relock-Scope'
FULL: Final = 'full'
IN_HOUSE: Final = 'in-house'
#: How often third-party moves land where the repo declares no ``[tool.dev_lab.relock] third_party_every``.
DEFAULT_CADENCE: Final = timedelta(days=1)
_TABLE: Final = 'relock'
_KEYS: Final = frozenset({'third_party_every'})


#: How much of a sha names a commit in what the relock says -- enough to be unique on one host, short to read.
SHORT: Final = 12

#: How long the dependency door may take: a cold cache resolving every source, then a frozen sync.
DOOR_TIMEOUT_S: Final = 1800.0


class RelockFailed(OSError):
    """A relock that could not be carried, with the reason; the next tick tries afresh."""


def siblings(tree: Path) -> frozenset[str]:
    """The floated siblings of *tree*'s lock (:func:`~dev_lab.dev._relock_lockfile.in_house`); none without a lock."""
    return in_house((tree / LOCK).read_text(encoding='utf-8')) if (tree / LOCK).is_file() else frozenset()


def chosen(found: Sequence[str], siblings: frozenset[str], *, due: bool) -> tuple[str, ...]:
    """The :func:`~dev_lab.dev.lockcheck.stale` sentences of *found* a relock carries now.

    Every one when third-party moves are *due*; else only those moving a sibling of *siblings*.
    """
    return tuple(found) if due else tuple(line for line in found if canon(dist_of(line)) in siblings)


def cadence(manifest: str) -> timedelta:
    """``[tool.dev_lab.relock] third_party_every`` of pyproject text *manifest*, else :data:`DEFAULT_CADENCE`."""
    table = declared_table(tomllib.loads(manifest), _TABLE, {})
    if unknown := sorted(set(table) - _KEYS):
        msg = f'[tool.dev_lab.{_TABLE}] has unknown key(s) {unknown}; the keys are {sorted(_KEYS)}'
        raise ValueError(msg)
    text = table.get('third_party_every')
    return DEFAULT_CADENCE if text is None else duration('third_party_every', str(text))


def third_party_due(root: Path, tip: str, every: timedelta, now: float) -> bool:
    """Whether the newest full relock in *tip*'s history is at least *every* older than *now* (epoch seconds).

    None in the history: due. Read off the commits (the :data:`SCOPE` trailer), so no state is kept anywhere.
    """
    code, stamp = _git(root, 'log', '-1', '--format=%ct', f'--grep=^{SCOPE}: {FULL}$', tip)
    if code != 0 or not stamp.isdigit():
        return True
    return now - int(stamp) >= every.total_seconds()


def _git(root: Path, *argv: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *argv], capture_output=True, text=True, encoding='utf-8', errors='replace',
        check=False, timeout=_GIT_TIMEOUT_S, env=machine_env(root),  # a relock commit is the forge's, no session's
    )  # fmt: skip
    return done.returncode, (done.stdout + done.stderr).strip()


def _must(root: Path, *argv: str) -> str:
    code, out = _git(root, *argv)
    if code != 0:
        msg = f'git {" ".join(argv[:2])} failed in {root}: {out}'
        raise RelockFailed(msg)
    return out


def _commit(tree: Path, message: str) -> None:
    """Commit *tree*'s index with *message* passed through the family commit-msg stage first.

    HOOKS-ARE-WIRED: the relock commits where no family hook is installed (a CI runner, a fresh detached tree), so
    git runs no stage; the relock runs the same stage itself, as the installed shim would (every commit-msg row is
    ``kit_only``, so this kit's interpreter runs it), under the forge's env (no session), and its commit carries the
    ``Forge-Host`` stamp the head gate's ``hooks-wired`` reads
    (:func:`dev_lab.dev.forgeheadgate.stamped_verdict`) -- never an exemption keyed on who commits.
    """
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}relock-msg-') as held:
        file = Path(held) / 'COMMIT_EDITMSG'
        file.write_text(message, encoding='utf-8')
        stage = [sys.executable, '-m', 'dev_lab.dev.githooks', 'run', 'commit-msg', str(file)]
        if code := _exit(stage, tree, env=machine_env(tree)):
            msg = f'the family commit-msg stage exited {code} on the relock commit in {tree} (its rows said why above)'
            raise RelockFailed(msg)
        _must(tree, 'commit', '-q', '--cleanup=verbatim', '-F', str(file))


def _changes(lines: Sequence[str]) -> str:
    return '\n'.join(f'- {line}' for line in lines)


def carried(root: Path, head: str, tip: str, lines: Sequence[str]) -> bool:
    """Whether relock commit *head* sits directly on *tip* and carries exactly the moves *lines* say."""
    code, parent = _git(root, 'rev-parse', '--verify', '--quiet', f'{head}^')
    if code != 0 or parent != tip:
        return False
    body = _git(root, 'log', '-1', '--format=%B', head)[1].split('\n\nThird-party moves held', 1)[0]
    return sorted(line[2:] for line in body.splitlines() if line.startswith('- ')) == sorted(lines)


@contextlib.contextmanager
def detached_worktree(root: Path, sha: str) -> Iterator[Path]:
    """A detached worktree of *root* at *sha* under its git directory, with its submodules; removed after."""
    common = Path(_must(root, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    tree = common / 'relock' / sha[:SHORT]
    _git(root, 'worktree', 'remove', '--force', '--force', str(tree))  # twice: a killed run's lock too
    shutil.rmtree(tree, ignore_errors=True)  # files a pruned registration left behind
    _git(root, 'worktree', 'prune')
    # Its caller bootstraps it: no post-checkout follow may race that bootstrap for the build lock (2026-12-09).
    _must(root, '-c', f'{SCRATCH_KEY}=false', 'worktree', 'add', '--detach', str(tree), sha)
    try:
        mount_submodules(root, tree)
        yield tree
    finally:
        _git(root, 'worktree', 'remove', '--force', '--force', str(tree))  # twice: a killed run's lock too


def door_upgrade(
    tree: Path, packages: Sequence[str] = (), *, lock_only: bool = False, run: Callable[..., int] | None = None
) -> int:
    """The one writer of a lock: ``dev_lab.dev.dep --lock-upgrade <tree>``, moving only *packages* when named.

    *lock_only* (the CI relock, D129) resolves the lock from THIS kit with ``--lock-only``: no bootstrap, no sync,
    no environment of *tree* is built.

    A tree with no environment yet (the relock's fresh detached worktree) is bootstrapped first by the caller --
    the door SYNC-OWNS-ITS-ENV names (2026-12-01: every serve tick on a consumer's verification account was refused
    there). It then runs from *tree*'s own environment: that holds the dev_lab *tree*'s lock pins, while the
    caller's may be older and refuse what the tree's bootstrap made (a ``.venv`` alias, 2026-11-19). That kit may
    also be older than the beside-installed writer (2026-11-21: one predating :mod:`dev_lab.dev.uvrelease` tried
    ``uv self update`` on a pip-installed uv), so THIS kit places the pinned uv (:func:`lock_writer_for`) and puts
    its directory first on the door's ``PATH``: whatever kit runs, the uv it finds is already the pinned one.
    RAISES :class:`RelockFailed` naming why when that uv cannot be had.
    """
    try:
        writer = lock_writer_for(tree)
    except OtherUvRefused as why:
        raise RelockFailed(str(why)) from why
    path = os.pathsep.join((str(Path(writer).parent), os.environ.get('PATH', '')))
    env = {**os.environ, 'PATH': path}
    moves = [f'--upgrade-package={package}' for package in packages]
    if lock_only:
        argv = [sys.executable, '-m', 'dev_lab.dev.dep', '--lock-upgrade', str(tree), '--lock-only', *moves]
        return (run or _exit)(argv, tree, env=env)
    owned = [candidate for candidate in _interpreters(tree) if candidate.is_file()]
    if not owned:  # SYNC-OWNS-ITS-ENV refuses the caller's kit: take the door it names, then run the tree's own
        if code := _exit([sys.executable, '-m', 'dev_lab.dev.dep', '--bootstrap', str(tree)], tree, env=env):
            return code
        owned = [candidate for candidate in _interpreters(tree) if candidate.is_file()]
    argv = [str(owned[0]) if owned else sys.executable, '-m', 'dev_lab.dev.dep', '--lock-upgrade', str(tree), *moves]
    return _exit(argv, tree, env=env)


def lock_writer_for(tree: Path, version: str | None = None) -> str:
    """The pinned uv (*version*, else *tree*'s pin) that writes *tree*'s lock, installed beside the host's when needed.

    Never the host's ``PATH`` uv moved (:func:`~dev_lab.dev._dep_project.lock_writer`). RAISES
    :class:`~dev_lab.dev._dep_project.OtherUvRefused` naming why when it cannot be had.
    """
    uv = shutil.which('uv') or ''
    return lock_writer(uv, version or uv_version(tree), pin_file(tree))


def _exit(argv: list[str], tree: Path, env: dict[str, str] | None = None) -> int:
    return _door.run(argv, check=False, timeout=DOOR_TIMEOUT_S, cwd=tree, env=env).returncode


#: How many of a failing door's last lines its refusal carries.
_DOOR_LINES: Final = 8


def _exit_said(argv: list[str], tree: Path, env: dict[str, str] | None = None) -> int:
    """:func:`_exit`, both streams captured and passed on; RAISES :class:`RelockFailed` with its last lines."""
    done = _door.run(argv, check=False, timeout=DOOR_TIMEOUT_S, cwd=tree, env=env, capture_output=True, text=True,
                     encoding='utf-8', errors='replace')  # fmt: skip
    sys.stdout.write(done.stdout or '')
    sys.stderr.write(done.stderr or '')
    if done.returncode == 0:
        return 0
    said = f'{done.stdout or ""}{os.linesep}{done.stderr or ""}'
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    msg = f'the dependency door exited {done.returncode}: {" | ".join(lines[-_DOOR_LINES:]) or "(said nothing)"}'
    raise RelockFailed(msg)


def _said(argv: list[str], tree: Path) -> tuple[int, str]:
    """*argv* in *tree*, both streams captured: a renderer's exit and what it said, for the refusal to carry."""
    done = _door.run(argv, check=False, timeout=DOOR_TIMEOUT_S, cwd=tree, capture_output=True, text=True,
                     encoding='utf-8', errors='replace')  # fmt: skip
    return done.returncode, '\n'.join(part for part in (done.stdout or '', done.stderr or '') if part)


def _net_exit(argv: list[str], tree: Path) -> int:
    """*argv* -- the render kit's uv steps, whose pip install reaches the index -- through the retry door."""
    return run_network_verb(argv, cwd=tree, timeout=DOOR_TIMEOUT_S).returncode


def _interpreters(tree: Path) -> tuple[Path, Path]:
    return current(tree) / 'Scripts' / 'python.exe', current(tree) / 'bin' / 'python'


def _tree_python(tree: Path) -> str:
    """The interpreter the door synced into *tree*: it holds the NEW pin.

    Raises RelockFailed when *tree* has no ``.venv``: this interpreter holds the OLD pin, and rendering with it
    would carry the stale workflow the relock exists to replace.
    """
    for candidate in _interpreters(tree):
        if candidate.is_file():
            return str(candidate)
    msg = f'{tree} has no .venv: the render needs the interpreter that holds the new pin; run the lock door first'
    raise RelockFailed(msg)


def rerender(
    tree: Path, *, run: Callable[[list[str], Path], tuple[int, str]] = _said, python: str | None = None
) -> tuple[str, ...]:
    """The one door (:func:`dev_lab.dev.famfiles.render_repo`) in *tree*, under its NEW interpreter.

    The rendered files depend on the dev-lab the lock now pins, so each runs under the tree's own ``.venv`` the
    door re-synced, or *python* -- a kit of that pin (:func:`render_kit`, the lock-only relock). Answers one line
    per renderer, rendered or skipped and why
    (:func:`~dev_lab.dev.famfiles.plan`). RAISES
    :class:`RelockFailed` naming the renderer when its declared input is missing or it exits non-zero.
    """
    if python is None:
        python = _tree_python(tree) if due_renderers(tree) else ''
    try:
        return render_repo(tree, python, run)
    except (ValueError, RenderRefused) as exc:
        raise RelockFailed(str(exc)) from exc


def kit_spec(tree: Path) -> list[str]:
    """The ``uv pip install`` arguments of the dev-lab *tree*'s lock pins: its git commit, or *tree* itself.

    RAISES :class:`RelockFailed` naming the source when the lock pins dev-lab from neither.
    """
    lock = tomllib.loads((tree / LOCK).read_text(encoding='utf-8')) if (tree / LOCK).is_file() else {}
    found = [one.get('source', {}) for one in lock.get('package', []) if canon(one.get('name', '')) == 'dev-lab']
    source: dict[str, object] = found[0] if found else {}
    if source.get('editable') == '.' or source.get('virtual') == '.':
        return ['-e', str(tree)]  # dev-lab itself: the kit is the tree's own source
    if isinstance(git := source.get('git'), str) and '#' in git:
        url, _, sha = git.rpartition('#')
        return [f'dev-lab @ git+{url.partition("?")[0]}@{sha}']
    msg = f'{tree / LOCK} pins dev-lab from {source or "nowhere"}, not a git commit: no kit renders its files'
    raise RelockFailed(msg)


def render_kit(tree: Path, home: Path, *, run: Callable[..., int] = _net_exit) -> str:
    """A venv at *home* holding ONLY the dev-lab *tree*'s lock now pins (:func:`kit_spec`); its interpreter.

    The lock-only relock's renderer (D129): the renders follow the NEW pin, and the tracked-render guard
    (:mod:`dev_lab.dev.trackedrender`) accepts only a kit installed from that commit -- yet the repo's own
    environment is never built on the small runner. RAISES :class:`RelockFailed` naming the step that failed.
    """
    try:
        uv = lock_writer_for(tree)
    except OtherUvRefused as why:
        raise RelockFailed(str(why)) from why
    if code := run([uv, 'venv', '--no-config', '--quiet', '--python', sys.executable, str(home)], tree):
        msg = f'uv venv exited {code} making the render kit at {home}'
        raise RelockFailed(msg)
    python = next((str(one) for one in (home / 'Scripts' / 'python.exe', home / 'bin' / 'python') if one.is_file()), '')
    python = python or str(home / 'bin' / 'python')
    if code := run([uv, 'pip', 'install', '--no-config', '--quiet', '--python', python, *kit_spec(tree)], tree):
        msg = f'uv pip install exited {code} installing the render kit {kit_spec(tree)}'
        raise RelockFailed(msg)
    return python


def lock_only_upgrade(tree: Path, packages: Sequence[str] = ()) -> int:
    """:func:`door_upgrade` with ``lock_only``: the CI relock's writer, building no environment (D129).

    RAISES :class:`RelockFailed` carrying the door's last lines when it fails (:func:`_exit_said`): an exit code
    alone left forge-a1's alert without its cause (2026-12-08).
    """
    return door_upgrade(tree, packages, lock_only=True, run=_exit_said)


def lock_only_rerender(tree: Path) -> tuple[str, ...]:
    """:func:`rerender` under a throwaway :func:`render_kit` of *tree*'s new pin; nothing built when none is due."""
    if not due_renderers(tree):
        return rerender(tree, python='')
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}relock-kit-') as home:
        return rerender(tree, python=render_kit(tree, Path(home) / 'kit'))


def _writer_ready(version: str, tree: Path | None = None) -> str:
    """Place uv *version* beside the host's as the lock writer (:func:`lock_writer_for`); ``''`` once, else why."""
    try:
        lock_writer_for(tree or Path.cwd(), version)
    except OtherUvRefused as why:
        return str(why)
    return ''


def _uv_raise(lines: Sequence[str]) -> str | None:
    """The uv version a relock raises the pin to, read from its uv sentence; ``None`` when it raises none."""
    for line in lines:
        if line.startswith(f'{UV_PIN} '):
            return line.rsplit('-> ', 1)[-1].strip()
    return None


def _ref_sha(said: str) -> str:
    """The sha of the ``<sha> refs/heads/BRANCH`` line ls-remote *said*; ``''`` when it said nothing at all.

    RAISES :class:`RelockFailed` quoting *said* when it said something yet no such line: git exits 0 with a
    credential helper's ``fatal:`` on stderr (forge-a1 2026-12-08, where that line became the lease).
    """
    ref = f'refs/heads/{BRANCH}'
    for line in said.splitlines():
        sha, _, name = line.strip().partition('\t')
        if name.strip() == ref and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', sha):
            return sha
    if not said.strip():
        return ''
    quoted = ' | '.join(line.strip() for line in said.splitlines() if line.strip())
    cause = (
        'git could not write the credential store after authenticating: the ops user needs write access to the '
        "credentials file's directory (`[ops.promote] credentials`, the helper's lock file sits beside it)"
        if 'credential storage lock' in said
        else 'origin answered with no ref, so absent and refused cannot be told apart'
    )
    msg = f'ls-remote origin {ref} said no ref line but: {quoted} -- {cause}'
    raise RelockFailed(msg)


def _remote_head(root: Path) -> str:
    """The sha origin's :data:`BRANCH` holds, fetched here when absent; ``''`` when origin holds none."""
    report = run_network_verb([_GIT, '-C', str(root), 'ls-remote', 'origin', f'refs/heads/{BRANCH}'], timeout=300)
    if not report.ok:
        msg = f'origin could not be asked for {BRANCH}: {report.remedy}'
        raise RelockFailed(msg)
    said = report.attempts[-1].output if report.attempts else ''
    sha = _ref_sha(said)
    if sha and _git(root, 'cat-file', '-e', f'{sha}^{{commit}}')[0] != 0:
        run_network_verb([_GIT, '-C', str(root), 'fetch', '--quiet', 'origin', sha], timeout=300)
    return sha


def _push(tree: Path, lease: str) -> None:
    """Force *tree*'s HEAD onto origin's :data:`BRANCH`, only while origin still holds *lease* (``''``: none)."""
    argv = [_GIT, 'push', f'--force-with-lease=refs/heads/{BRANCH}:{lease}', 'origin', f'HEAD:refs/heads/{BRANCH}']
    report = run_network_verb(argv, cwd=tree, timeout=300)
    if not report.ok:
        msg = f'the push of {BRANCH} failed (a lease lost to a racing writer reads afresh next tick): {report.remedy}'
        raise RelockFailed(msg)


def _body(tip: str, scope: str, lines: Sequence[str], held: Sequence[str]) -> str:
    waiting = f'\n\nThird-party moves held for the cadence:\n\n{_changes(held)}' if held else ''
    return (
        f'Integration at `{tip[:SHORT]}` is not at the newest resolution ({scope}):\n\n{_changes(lines)}{waiting}\n\n'
        f'Relocked by the forge through the dependency door (`dev_lab.dev.dep --lock-upgrade`) on `{BRANCH}`, the '
        'one rolling relock (`dev_lab.dev.relock`). A lane takes it with `python -m dev_lab.dev.forge sync`.'
    )


def _due(
    root: Path, tree: Path, tip: str, found: Sequence[str], now: float
) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
    """``(moves carried now, third-party moves held, third-party due)`` of *tree* at *tip*; RAISES on doubt."""
    if not all(refreshable(line) for line in found):
        raise RelockFailed('; '.join(found))
    due = third_party_due(root, tip, cadence((tree / 'pyproject.toml').read_text(encoding='utf-8')), now)
    lines = chosen(found, siblings(tree), due=due)
    return lines, tuple(line for line in found if line not in lines), due


def carry(
    root: Path,
    policy: Policy,
    *,
    pulls: Callable[[], Sequence[PullRequest]],
    create: Callable[..., PullRequest],
    edit: Callable[[int, str], object],
    close: Callable[[int], object],
    now: float,
    resolve: Callable[[Path], Report] | None = None,
    stable: Callable[[], str] = newest_stable,
    uv: Callable[[], str] = newest_uv,
    follow_uv: Callable[[str], str] = _writer_ready,
    upgrade: Callable[[Path, Sequence[str]], int] = lock_only_upgrade,
    rerender: Callable[[Path], Sequence[str]] = lock_only_rerender,
    remote_head: Callable[[Path], str] = _remote_head,
    push: Callable[[Path, str], None] = _push,
) -> str:
    """Keep the one relock pull request of *root* carrying what ``origin/<integration>`` needs now; the line said.

    *pulls* lists the open pull requests, *create* opens one (``Client.pr_create``), *edit* rewrites one's body and
    *close* closes one (``Client.issue_edit``/``issue_close``); *now* is the epoch clock the cadence reads.
    *resolve*, *stable*, *uv*, *follow_uv*, *upgrade*, *rerender*, *remote_head* and *push* are the resolution,
    the newest Rust stable, the newest uv, the pinned uv of a version placed beside this host's, the door, the
    render, origin's relock head and the leased push -- each a seam a test plants. A relock that raises the uv pin
    is written BY the new uv: the pinned release is placed beside the host's uv first, and where it cannot, the
    relock RAISES naming why rather than writing with the old one.
    """
    rolling = next((pull for pull in pulls() if pull.head == BRANCH), None)
    base = f'origin/{policy.integration}'
    code, tip = _git(root, 'rev-parse', '--verify', '--quiet', f'refs/remotes/{base}^{{commit}}')
    if code != 0:
        msg = f'there is no {base} in {root} to relock'
        raise RelockFailed(msg)
    with detached_worktree(root, tip) as tree:
        found = (
            stale(tree, stable=stable, uv=uv) if resolve is None else stale(tree, resolve=resolve, stable=stable, uv=uv)
        )
        lines, held, due = _due(root, tree, tip, found, now)
        if not lines:
            waiting = f'; {len(held)} third-party move(s) held for the cadence' if held else ''
            if rolling is not None:
                close(rolling.number)
                return f'closed #{rolling.number}: {policy.integration} at {tip[:SHORT]} needs no relock{waiting}'
            return f'the lock of {policy.integration} at {tip[:SHORT]} needs no relock{waiting}'
        lease = remote_head(root)
        if rolling is not None and lease and carried(root, lease, tip, lines):
            return f'#{rolling.number} already carries the {len(lines)} move(s) {policy.integration} needs'
        if (raised := _uv_raise(lines)) is not None and (why := follow_uv(raised)):
            msg = (
                f'the relock raises {UV_PIN} to uv {raised}, but {why}, and a lock is '
                f'written by the uv it pins: {uv_remedy(raised)} on this host'
            )
            raise RelockFailed(msg)
        scope = FULL if due else IN_HOUSE
        packages = () if due else tuple(sorted({canon(dist_of(line)) for line in lines}))
        if (exited := upgrade(tree, packages)) != 0:
            msg = f'the dependency door exited {exited} relocking {policy.integration} at {tip[:SHORT]} ({scope})'
            raise RelockFailed(msg)
        pinned = [path for path in FRESHENED if (tree / path).is_file()]
        if not _must(tree, 'status', '--porcelain', '--', *pinned):
            msg = f'the dependency door left {" and ".join(pinned)} unchanged though the resolution moves it ({scope})'
            raise RelockFailed(msg)
        rerender(tree)
        _must(tree, 'add', '--all')  # the relock's own detached tree: all it holds is the lock and the renders
        body = _body(tip, scope, lines, held)
        _commit(tree, f'{TITLE}\n\n{body}\n\n{SCOPE}: {scope}\n')
        push(tree, lease)
    if rolling is not None:
        edit(rolling.number, body)
        return f'rebuilt #{rolling.number} on {tip[:SHORT]} ({scope}, {len(lines)} move(s)): {rolling.url}'
    opened = create(TITLE, body, head=BRANCH, base=policy.integration, draft=False)
    return f'relocked {policy.integration} at {tip[:SHORT]} onto {BRANCH} ({scope}, {len(lines)} move(s)): {opened.url}'


def _said_pr(said: str) -> str:
    """The rolling pull request's number a :func:`carry` line names when it pushed one, else ``''``."""
    if said.startswith('rebuilt #'):
        return said.removeprefix('rebuilt #').split(' ', 1)[0]
    if said.startswith('relocked '):
        return said.rstrip('/').rpartition('/')[2]
    return ''


def failure_line(subject: str, failed: BaseException) -> str:
    """The ``relock failed`` annotation of *failed*: ONE line, its own lines joined by `` | ``.

    A reader of the line (the ops alert, ``dev_lab.ops.relock``) then keeps the tool output a multi-line cause carries.
    """
    said = ' | '.join(line.strip() for line in str(failed).splitlines() if line.strip())
    return f'::error title=relock failed::{subject}: {said}'


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """Carry the relock of ``--root`` (the CI job's and the ops duty's verb); then raise a silent relock as drift.

    ``--github-output FILE`` appends ``pr=<n>`` when a relock commit was pushed, so the job can start the pull
    request's run (a push the job token makes starts no workflow).
    """
    from lab_commons.log import emit  # noqa: PLC0415 -- the CLI's own; the module stays importable without it

    from dev_lab.dev.drift import alarm_of, relock_finding  # noqa: PLC0415 -- drift reads this module's TITLE
    from dev_lab.dev.forgealarm import DRIFT, Alarm, sound  # noqa: PLC0415
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415
    from dev_lab.dev.forgepulls import pr_list  # noqa: PLC0415
    from dev_lab.dev.lanepolicy import load_policy  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.relock', description=main.__doc__)
    parser.add_argument('--root', type=Path, default=cwd or Path.cwd())
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args(argv)
    root: Path = args.root
    repo = _git(root, 'remote', 'get-url', 'origin')[1]
    policy = load_policy(root)
    code = 0
    try:
        built = client_for(root)
        pulls = [pull for pull in pr_list(built) if pull.base == policy.integration]
        said = carry(
            root, policy, pulls=lambda: pulls, create=built.pr_create, edit=built.issue_edit, close=built.issue_close,
            now=time.time(),
        )  # fmt: skip
        emit(f'[relock] {said}')
        if args.github_output is not None and (number := _said_pr(said)):
            with args.github_output.open('a', encoding='utf-8') as out:
                out.write(f'pr={number}\n')
    except (OSError, ValueError) as failed:  # RelockFailed, a forge call, a refused cadence
        subject = f'the {policy.integration} lock could not be relocked'
        sound(Alarm(DRIFT, repo, subject, f'{failed}\nthe next scheduled run tries afresh', about='relock'), root=root)
        emit(failure_line(subject, failed), err=True)
        code = 1
    if (finding := relock_finding(root)) is not None:
        sound(alarm_of(repo, finding), root=root)
        emit(f'::error title=relock silent::{finding.subject} -- {finding.action}', err=True)
        code = 1
    return code


if __name__ == '__main__':
    sys.exit(main())
