"""MERGED-RESULT-COMPILES: break-glass lands no PR whose merge into its base does not compile.

User ruling mesh-discretization D60 (2026-12-23): the emergency lane stays, but the machine compiles the MERGED result
(``cargo check --workspace --tests --locked``) and refuses the landing when it fails. Two heads that each compile can
merge cleanly into a tree that does not (one renames a function the other newly calls), and break-glass asks no test.

:func:`problem` merges the head into the FRESHLY FETCHED base in the object store
(:func:`dev_lab.dev.trialmerge.trial`), checks that tree out detached and runs the command on every cargo workspace it
tracks. Asked per PR right before it lands, so in a queue each merge is judged on the base the one before it made. It
FAILS CLOSED: no cargo here, a refusal of the box or a spent bound refuses too, saying the result was NOT judged.

PYTHON FIRST, for it costs seconds: a name the merged tree imports from its own Python that nothing there binds
(:func:`dev_lab.dev.mergedimports.unbound`) refuses the landing under the same rule. Only what the merge ADDS: a
name the base lacks already holds no other landing, its repair above all.

WHAT IS NOT COMPILED: a merge that changes only what no Rust build reads (:func:`dev_lab.dev.compileinputs.unread`).

THE SAME INPUTS COMPILE ONCE: a pass is recorded (:mod:`dev_lab.dev.compilereceipt`) by what the build could read of its
tree (:func:`dev_lab.dev.compileinputs.digest`), and a merge whose inputs already passed lands without compiling. The
lane that prepares a landing compiles it with ``python -m dev_lab.dev.mergecompiles [<commit>]`` (:func:`main`), which
judges the SAME MERGE the landing will (:func:`problem`), never the head alone: a head cut before the trunk's last
version bump gave a record of another tree, and the landing compiled 25 min again (2026-12-25). A run that compiles
says which inputs it found no record of. ANY HOST OF THE SAME SYSTEM AND TOOLCHAIN may be that lane: a pass goes to the
forge, and a host without a record of its own asks there before it compiles.

THE BUILD CACHE is the MAIN checkout's (:data:`CACHE`, among its tool caches), whichever worktree lands: the
dependencies compile once per repository, and a landing recompiles the workspace alone.

ONE TREE AT A TIME IS CHECKED OUT AND COMPILED ON IT (:func:`_alone`). Cargo takes an artifact for fresh when it is
newer than the sources. A tree checked out before it waited its turn is OLDER than what the run before it wrote, so
cargo judged it by another tree's crates: a false red, or a false green in the record (measured 2026-12-24). The lock
is taken first and the tree checked out under it, so every source is newer than every artifact another tree left.

THE PRICE is that of a check, which links nothing (:func:`dev_lab.dev.cargobox.priced_as`), at the ``-j`` this box
can reach, lowered once more when the box refuses it (:func:`dev_lab.dev.cargobox.again`).
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import buildidentity, cargobox, cargostep, compileinputs, compilereceipt, heavybox
from dev_lab.dev.backgroundrun import held, holder, repo_main
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.harness import child_env
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.mergedimports import unbound
from dev_lab.dev.platformparts import origin_url
from dev_lab.dev.throwawaytree import detached_worktree
from dev_lab.dev.trialmerge import trial

__all__ = ['CACHE', 'DOOR', 'RULE_ID', 'WALL_S', 'compiled', 'errors', 'main', 'problem', 'unimportable']

RULE_ID: Final = 'MERGED-RESULT-COMPILES'
DOOR: Final = (
    'sync the PR branch with its base (`python -m dev_lab.dev.forge sync` in its checkout), fix what it names, push, '
    'then rerun break-glass; a result that was NOT judged needs its cause removed, then a rerun'
)
#: One workspace's bound, seconds: a cold build of the largest consumer's dependencies fits several times over.
WALL_S: Final = 3600.0
#: How long one run waits for the runs before it on the cache, seconds; how often it looks, and the age past which a
#: lock is a crashed run's whatever its pid says (a dead holder's lock is taken at once).
TURN_S: Final = 3 * WALL_S
_LOOK_S: Final = 10.0
_LOCK_LIVES_S: Final = 24 * 3600.0
_sleep: Final = time.sleep  # its own name, so a test replaces this wait and no other
#: The build cache under the main checkout, beside its other tool caches.
CACHE: Final = 'output/cache/cargo/landing'
#: The command of the ruling, after ``cargo``; it goes on past a broken crate, so one run names every error.
_CHECK: Final = ('check', '--workspace', '--tests', '--locked', '--keep-going')
#: The most compiler errors one refusal lists; it says how many more there are.
SHOWN: Final = 20
_ERROR: Final = re.compile(r'^error(?:\[\w+\])?: .+')
_AT: Final = re.compile(r'^\s*--> (?P<at>\S+)')


def errors(output: str) -> str:
    """Every compiler error of cargo's *output* with its place, each once; its last line when it names none.

    An error without a place (``could not compile``) only repeats the placed ones, so it is told when it stands alone.
    """
    lines = output.splitlines()
    placed: dict[str, None] = {}
    bare: dict[str, None] = {}
    for n, line in enumerate(lines):
        if _ERROR.match(line):
            place = next((found['at'] for one in lines[n + 1 : n + 6] if (found := _AT.match(one))), '')
            (placed if place else bare)[f'{line.strip()} at {place}' if place else line.strip()] = None
    if not (found := list(placed) or list(bare)[:1]):
        return next((line.strip() for line in reversed(lines) if line.strip()), 'cargo said nothing')
    if len(found) == 1:
        return found[0]
    more = f' | and {len(found) - SHOWN} more' if len(found) > SHOWN else ''
    return f'{len(found)} errors: {" | ".join(found[:SHOWN])}{more}'


def _origin(root: Path) -> str:
    try:
        return origin_url(root)
    except OSError, ValueError:
        return ''


def compiled(root: Path, tree: Path, manifest: str) -> str:
    """Why workspace *manifest* of *tree* does not compile, or was not judged; ``''`` when it does. Through the box."""
    if (cargo := shutil.which('cargo')) is None:
        return 'NOT judged: no cargo on this host -- install the toolchain rust-toolchain.toml pins (rustup)'
    repo, source = _origin(root), buildidentity.identity((tree / manifest).parent)
    key = cargobox.priced_as(_CHECK, manifest)
    reach = float('inf') if heavybox.unboxed(_CHECK[0]) else heavybox.reach_mem_gb()
    cost, said = cargobox.fitted(cargobox.priced(key, manifest, repo=repo, source=source), None, reach)
    argv = [cargo, _CHECK[0], '--manifest-path', manifest, *_CHECK[1:]]
    cut: tuple[str, ...] = ()
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
        for attempt in range(2):  # the box's one re-run: at fewer jobs, or at the memory the first taught it
            if cost is None:
                break
            outcome = Path(scratch) / f'outcome-{attempt}.json'
            try:
                code, output, record = _ran(argv, root=root, tree=tree, cost=cost, outcome=outcome)
            except subprocess.TimeoutExpired:
                return f'NOT judged: cargo check {manifest} did not end in {(heavybox.WAIT_S + WALL_S) / 60:.0f} min'
            if record is not None:
                heavybox.learn_cargo(repo, record, key, source, jobs=cost['cpu'])
            if not (cut := heavybox.refused(record)):
                return f'cargo check {manifest}: {errors(output)}' if code else ''
            if attempt or record is None:
                said = ''
                break
            price = cargobox.priced(key, manifest, repo=repo, source=source)
            cost, said = cargobox.again(record, cost, None, price)
    return f'NOT judged: {"; ".join([*cut, *([said] if said else [])])}'


def _ran(
    argv: list[str], *, root: Path, tree: Path, cost: dict[str, float], outcome: Path
) -> tuple[int, str, Path | None]:
    """*argv* run in *tree* through the box at *cost*: its exit code, its output and the box's record (or ``None``).

    The output is a file beside the cache, written as it comes and named before the run: a wait for the box or for the
    cache's lock stands in it, so it is told from compiling.
    """
    target = (repo_main(root) or root) / CACHE
    target.parent.mkdir(parents=True, exist_ok=True)
    log = target.with_name(f'{target.name}-{os.getpid()}.log')
    emit(f'[breakglass] {RULE_ID}: live output: {log}', flush=True)
    run, record = heavybox.boxed(argv, _CHECK[0], root=tree, queue_s=heavybox.WAIT_S, outcome=outcome, cost=cost)
    with log.open('wb') as live:
        done = _door.run(
            run, cwd=tree, stdin=subprocess.DEVNULL, stdout=live, stderr=subprocess.STDOUT,
            timeout=heavybox.WAIT_S + WALL_S, check=False,
            env=child_env({'PYO3_PYTHON': sys.executable, 'CARGO_TARGET_DIR': str(target)}),
        )  # fmt: skip
    output = log.read_text(encoding='utf-8', errors='replace')
    log.unlink(missing_ok=True)
    return done.returncode, output, record


def _changed(root: Path, base: str, tree: str) -> list[str]:
    done = _door.run(['git', '-c', 'core.quotepath=off', 'diff', '--name-only', '-z', base, tree], cwd=root,
                     capture_output=True, text=True, encoding='utf-8', timeout=120, check=True)  # fmt: skip
    return [path for path in done.stdout.split('\0') if path]


def _commit(root: Path, tree: str, parents: Iterable[str]) -> str:
    """*tree* as a loose, unreferenced commit: a worktree is added at a commit, never at a tree."""
    argv = ['git', '-c', 'user.name=landing', '-c', 'user.email=landing@localhost', 'commit-tree', tree, '-m', RULE_ID]
    argv += [word for one in parents for word in ('-p', one)]
    done = _door.run(argv, cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=120, check=True)
    return done.stdout.strip()


def _unimportable(root: Path, base: str, tree: str) -> str:
    """The first import *tree* breaks that *base* does not, with its place and how many more; else ``''``."""
    if not (missing := unbound(root, tree)):
        return ''
    held = unbound(root, base)
    if not (added := [(said, at) for said, at in missing.items() if said not in held]):
        return ''
    said, at = added[0]
    more = f' (and {len(added) - 1} more)' if len(added) > 1 else ''
    return f'python import: {said}, asked at {at}{more}'


def _cause(failed: Exception) -> str:
    """What stopped the judging, in one line: a command cut off is named with its bound, never by git's progress."""
    if isinstance(failed, subprocess.TimeoutExpired):
        asked = failed.cmd if isinstance(failed.cmd, str) else ' '.join(map(str, failed.cmd))
        return f'TimeoutExpired, cut off after {failed.timeout:.0f} s: {asked[:200]}'
    said = failed.stderr if isinstance(failed, subprocess.CalledProcessError) else ''
    return ' '.join(str(said or failed).split())[:300]


def unimportable(root: Path, base: str, head: str, *, fetch: Callable[[Path], None] = fetch_origin) -> str:
    """Why *head* merged into ``origin/<base>`` conflicts or breaks a Python import; ``''`` when neither. No build."""
    ref = f'refs/remotes/origin/{base}'
    try:
        fetch(root)
        merged = trial(root, ref, head)
        if not merged.clean:
            return f'NOT judged: the merge conflicts in {", ".join(merged.conflicts)}'
        python = any(path.endswith(('.py', '.pyi', '.rs')) for path in _changed(root, ref, merged.tree))
        return _unimportable(root, ref, merged.tree) if python else ''
    except (OSError, ValueError, subprocess.SubprocessError) as failed:
        return f'NOT judged: {_cause(failed)}'


def problem(
    root: Path,
    base: str,
    head: str,
    *,
    fetch: Callable[[Path], None] = fetch_origin,
    compile_: Callable[[Path, Path, str], str] = compiled,
) -> str:
    """Why *head* merged into ``origin/<base>`` does not compile, or that it was not judged; ``''`` when it does.

    The imports are :func:`unimportable`'s question, seconds long, which the landing asks first.
    """
    ref = f'refs/remotes/origin/{base}'
    try:
        fetch(root)
        merged = trial(root, ref, head)
        if not merged.clean:
            return f'NOT judged: the merge conflicts in {", ".join(merged.conflicts)}'
        names = compileinputs.named(root, merged.tree)
        if all(compileinputs.unread(path, names) for path in _changed(root, ref, merged.tree)):
            return ''
        commit = _commit(root, merged.tree, (ref, head))
        return _judged(root, commit, merged.tree, f'{head[:12]} merged into {base}', compile_)
    except (OSError, ValueError, subprocess.SubprocessError) as failed:
        return f'NOT judged: {_cause(failed)}'


def _judged(root: Path, commit: str, tree_id: str, what: str, compile_: Callable[[Path, Path, str], str]) -> str:
    """The first error of *commit*'s workspaces; one is not compiled whose inputs in *tree_id* passed. Else ``''``."""
    inputs = compileinputs.digest(root, tree_id)
    keys = {one: compilereceipt.key(root, inputs, one, _CHECK) for one in cargostep.workspaces_at(root, commit)}

    def unjudged() -> dict[str, dict[str, object]]:
        asked: dict[str, dict[str, object]] = {}
        for one, key in keys.items():
            if at := compilereceipt.held(root, key):
                compilereceipt.publish(root, key)
                emit(f'[breakglass] {RULE_ID}: {what} ({one}) gives a build what compiled {at}', flush=True)
            else:
                emit(f'[breakglass] {RULE_ID}: {what} ({one}): no record of inputs {inputs[:12]}, tree {tree_id[:12]}')
                asked[one] = key
        return asked

    for one, key in unjudged().items():
        if at := compilereceipt.fetched(root, key):
            emit(f'[breakglass] {RULE_ID}: {what} ({one}) compiled on another host {at}', flush=True)
    if all(compilereceipt.held(root, key) for key in keys.values()):
        return ''
    with _alone(root):
        # the run waited for may have been this very tree's
        return _compile_all(root, commit, what, asked, compile_) if (asked := unjudged()) else ''


@contextlib.contextmanager
def _alone(root: Path) -> Generator[None]:
    """The build cache held for one run: its checkout and its compiles, no other tree's between them.

    Raises:
        OSError: another run held it past :data:`TURN_S`.

    """
    lock = (repo_main(root) or root) / f'{CACHE}.lock'
    lock.parent.mkdir(parents=True, exist_ok=True)
    asked, told = time.monotonic(), ''
    while True:
        with held(root, at=lock, stale_s=_LOCK_LIVES_S) as mine:
            if mine:
                yield
                return
        who = holder(lock) or 'a run that just ended'
        if time.monotonic() - asked > TURN_S:
            msg = f'the build cache {lock} was held for {TURN_S / 60:.0f} min by {who}'
            raise OSError(msg)
        if who != told:
            emit(f'[breakglass] {RULE_ID}: WAITING for the build cache ({who}); nothing compiles yet', flush=True)
            told = who
        _sleep(_LOOK_S)


def _compile_all(
    root: Path,
    commit: str,
    what: str,
    asked: Mapping[str, dict[str, object]],
    compile_: Callable[[Path, Path, str], str],
) -> str:
    """The first workspace of *asked* that does not compile at *commit*, checked out now; a pass is recorded."""
    with detached_worktree(root, commit) as tree:
        for manifest, key in asked.items():
            emit(f'[breakglass] {RULE_ID}: compiling {what} ({manifest})', flush=True)
            if why := compile_(root, tree, manifest):
                return why
            compilereceipt.write(root, key)
            compilereceipt.publish(root, key)
    return ''


def main(
    argv: Sequence[str] | None = None,
    *,
    fetch: Callable[[Path], None] = fetch_origin,
    compile_: Callable[[Path, Path, str], str] = compiled,
) -> int:
    """``python -m dev_lab.dev.mergecompiles [<commit>] [--base B]``: compile its merge as a landing would.

    What is compiled is the COMMIT merged into ``origin/<base>`` (the declared integration branch), in a tree of its
    own: an uncommitted change is neither compiled nor recorded. Exit 0 when it compiles or no Rust build reads what
    it changes, 1 when it does not compile or was not judged.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.mergecompiles', description=main.__doc__)
    parser.add_argument('commit', nargs='?', default='HEAD', help='the committed head to merge and compile (HEAD)')
    parser.add_argument('--base', default='', help='the branch it lands on (the declared integration branch)')
    asked = parser.parse_args(argv)
    commit, root = str(asked.commit), Path.cwd()
    try:
        base = str(asked.base) or load_policy(root).integration
        why = problem(root, base, _resolved(root, f'{commit}^{{commit}}'), fetch=fetch, compile_=compile_)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as failed:
        why = f'NOT judged: {_cause(failed)}'
        base = str(asked.base)
    said = why or 'compiles, and a landing on this trunk compiles nothing again'
    emit(f'{RULE_ID}: {commit} merged into {base or "its trunk"}: {said}', err=bool(why))
    return 1 if why else 0


def _resolved(root: Path, name: str) -> str:
    done = _door.run(['git', 'rev-parse', '--verify', name], cwd=root, capture_output=True, text=True,
                     encoding='utf-8', timeout=60, check=True)  # fmt: skip
    return done.stdout.strip()


# ORIGINAL: 2026-12-23, user ruling mesh-discretization D60
__provenance__ = ('original',)

if __name__ == '__main__':
    sys.exit(main())
