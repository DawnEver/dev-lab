"""A THROWAWAY worktree is a DISPOSABLE lease: one door makes it, one removes it, and reclaim takes it once quiet.

Incident 2026-11-10 (a consumer, three times): a detached base tree made to diff tests against was kept by reclaim
as ``not landed`` and a submodule checkout made ``git worktree remove`` fail, so each needed the user. Planted on a
real repository: a disposable detached tree holding a submodule checkout and scratch files is removed and its
registration pruned; refused and left whole are an undeclared detached tree, a disposable one with a tracked edit,
one whose HEAD is a commit no ref holds, one a live process holds, and a path that is not a linked worktree.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import pytest

from dev_lab.dev import scratchtree as door
from dev_lab.dev import venvcurrent, venvfollow
from dev_lab.dev.disposable import disposable_base
from dev_lab.dev.famtests.visibility import commit, plant_checkout
from dev_lab.dev.hook_install import unwired
from dev_lab.dev.reclaim import reclaim
from dev_lab.dev.scratchtree import discard, lane, scratch
from dev_lab.dev.servelock import held
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.worktrees import main

_GIT = shutil.which('git') or 'git'
_FILE_PROTOCOL = ('-c', 'protocol.file.allow=always')
_DECLARES_A_STAGE = (
    '[[tool.dev_lab.hooks.pre-push]]\nid = "admission"\nrun = ["python", "-m", "x"]\nalways_run = true\n'
)


def _run(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout


def _free(_: Path) -> bool:
    return False


def _repo(tmp_path: Path) -> Path:
    work = plant_checkout(tmp_path, trunk='main').work
    (work / '.gitignore').write_text('.claude/\n', encoding='utf-8')
    library = tmp_path / 'library'
    library.mkdir()
    _run(library, 'init', '-q')
    commit(library, 'part.txt')
    _run(work, *_FILE_PROTOCOL, 'submodule', 'add', '-q', str(library), 'cases/library')
    _run(work, 'add', '.gitignore')
    _run(work, 'commit', '-q', '-m', 'submodule')
    _run(work, 'push', '-q', 'origin', 'main')
    return work


def _refused(line: str, why: str) -> bool:
    return line.startswith('refused') and why in line


def _registered(work: Path) -> set[str]:
    return {line.split()[1] for line in _run(work, 'worktree', 'list', '--porcelain').splitlines() if ' ' in line}


def test_a_disposable_tree_with_a_submodule_is_removed_and_pruned(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    made = scratch(work, 'base', 'HEAD')
    tree = work / '.claude' / 'worktrees' / 'base'
    assert made.startswith('made'), made
    assert disposable_base(tree) == _run(work, 'rev-parse', 'HEAD').strip()
    _run(tree, *_FILE_PROTOCOL, 'submodule', 'update', '--init', '-q')
    assert (tree / 'cases' / 'library' / 'part.txt').is_file()
    (tree / 'probe.log').write_text('scratch', encoding='utf-8')  # untracked: scratch the declaration disowns

    assert discard(work, 'base', occupied=_free).startswith('removed'), 'a quiet disposable tree goes'
    assert not tree.exists()
    assert tree.as_posix() not in {Path(p).as_posix() for p in _registered(work)}
    assert not (work / '.git' / 'worktrees' / 'base').exists(), 'the admin directory and its modules go too'


def test_an_undeclared_detached_tree_is_refused(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tree = work / '.claude' / 'worktrees' / 'plain'
    _run(work, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    line = discard(work, 'plain', occupied=_free)
    assert _refused(line, 'not declared disposable'), line
    assert (tree / '.git').is_file()


def test_a_tracked_edit_or_an_unheld_commit_refuses_it(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    home = work / '.claude' / 'worktrees'
    scratch(work, 'edited', 'HEAD')
    (home / 'edited' / '.gitignore').write_text('changed\n', encoding='utf-8')
    scratch(work, 'committed', 'HEAD')
    commit(home / 'committed', 'new.txt')
    edited = discard(work, 'edited', occupied=_free)
    committed = discard(work, 'committed', occupied=_free)
    assert _refused(edited, 'tracked changes'), edited
    assert _refused(committed, 'no ref holds'), committed
    _run(home / 'committed', 'branch', 'keep')
    assert discard(work, 'committed', occupied=_free).startswith('removed'), 'a commit a branch holds is not lost'
    assert (home / 'edited' / '.gitignore').read_text(encoding='utf-8') == 'changed\n'


def test_a_live_holder_refuses_it(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    scratch(work, 'held', 'HEAD')
    line = discard(work, 'held', occupied=lambda path: path.name == 'held')
    assert _refused(line, 'live'), line
    assert (work / '.claude' / 'worktrees' / 'held' / '.git').is_file()


def test_a_name_that_is_no_linked_tree_is_refused(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    assert discard(work, '..', occupied=_free).startswith('refused')
    assert discard(work, 'absent', occupied=_free).startswith('refused')
    assert scratch(work, '../escape', 'HEAD').startswith('refused')
    assert (work / '.git').is_dir()


def test_reclaim_takes_a_quiet_disposable_tree_it_would_keep_as_not_landed(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    home = work / '.claude' / 'worktrees'
    scratch(work, 'base', 'HEAD~1')
    _run(work, 'worktree', 'add', '-q', '--detach', str(home / 'plain'), 'HEAD~1')
    for name in ('base', 'plain'):
        (home / name / 'probe.log').write_text('scratch', encoding='utf-8')
    old = time.time() - 2 * 3600
    for head in (work / '.git' / 'worktrees').glob('*/**/HEAD'):
        os.utime(head, (old, old))
    lines = reclaim(work, ('origin/main',), occupied=_free, runtimes={})
    assert lines is not None
    assert any(line.startswith('removed') and 'base' in line for line in lines), lines
    assert any(line.startswith('kept') and 'plain' in line for line in lines), 'an undeclared tree is still judged'


def test_the_door_makes_and_discards(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    assert main(['--root', str(work), '--scratch', 'cmp', 'HEAD']) == 0
    assert main(['--root', str(work), '--discard', 'cmp']) == 0
    assert main(['--root', str(work), '--discard', 'cmp']) == 1


def test_a_scratch_tree_lending_its_environment_is_kept_until_its_borrower_goes(tmp_path: Path) -> None:
    """Live 2026-12-17: a removed lender took every borrowing overlay's packages; a discard asks the same question.

    PLANTED CONTROL: the borrower's overlay gone, the same discard removes the tree.
    """
    work = _repo(tmp_path)
    (work / '.git' / 'info' / 'exclude').write_text('.venvs/\n', encoding='utf-8')
    assert main(['--root', str(work), '--scratch', 'cmp', 'HEAD']) == 0
    lent = work / '.claude' / 'worktrees' / 'cmp' / '.venvs' / 'k-1'
    lent.mkdir(parents=True)
    overlay = work / '.venvs' / 'k-2'
    overlay.mkdir(parents=True)
    (overlay / 'borrowed-env.txt').write_text(str(lent.resolve()), encoding='utf-8')
    line = discard(work, 'cmp', occupied=_free)
    assert _refused(line, f'first {overlay}'), line
    assert lent.is_dir()
    (overlay / 'borrowed-env.txt').unlink()
    line = discard(work, 'cmp', occupied=_free)
    assert not line.startswith('refused'), line
    assert not lent.exists()


def test_each_refusal_names_its_one_cause_and_its_door(tmp_path: Path) -> None:
    """Issue #1029: a path given as NAME, an unreadable root and an undeclared detached tree each say which and how.

    The planted control is the accepted bare name above (``removed``); here each wall must name ONLY its own cause.
    """
    work = _repo(tmp_path)
    tree = work / '.claude' / 'worktrees' / 'plain'
    _run(work, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    pathy = discard(work, '.claude/worktrees/plain', occupied=_free)
    assert _refused(pathy, 'not one plain directory name'), pathy
    assert 'git cannot read' not in pathy, pathy
    assert '--discard plain' in pathy, pathy
    stray = tmp_path / 'not-a-repo'
    stray.mkdir()
    unread = discard(stray, 'plain', occupied=_free)
    assert _refused(unread, 'git cannot read'), unread
    assert 'plain directory name' not in unread, unread
    assert '--root' in unread, unread
    undeclared = discard(work, 'plain', occupied=_free)
    assert _refused(undeclared, 'not declared disposable'), undeclared
    assert '--remove plain' in undeclared, undeclared
    assert '--remove plain --approved' in undeclared, 'a detached tree holding untracked work has its door named'
    assert (tree / '.git').is_file()


def test_a_tree_the_door_makes_is_wired_and_a_raw_git_worktree_add_is_not(tmp_path: Path) -> None:
    """HOOKS-ARE-WIRED (v1 FAM-14). PLANTED CONTROL: the same repo's raw ``git worktree add`` stands unwired."""
    work = _repo(tmp_path)
    (work / 'pyproject.toml').write_text(_DECLARES_A_STAGE, encoding='utf-8')  # a repo with no table is not judged
    _run(work, 'add', 'pyproject.toml')
    _run(work, 'commit', '-q', '-m', 'declare a hook stage')
    raw = work / '.claude' / 'worktrees' / 'raw'
    _run(work, 'worktree', 'add', '-q', '--detach', str(raw), 'HEAD')
    # v1's state (FAM-14): under extensions.worktreeConfig the linked tree's OWN hooks dir is the one git reads, empty.
    _run(raw, 'config', 'extensions.worktreeConfig', 'true')
    _run(raw, 'config', '--worktree', 'core.hooksPath', (raw / '.git-hooks-none').as_posix())
    assert unwired(raw), 'the planted control reads wired: this check cannot say no'

    assert scratch(work, 'base', 'HEAD').startswith('made'), 'the scratch door made its tree'
    assert not unwired(work / '.claude' / 'worktrees' / 'base')

    bootstrapped: list[Path] = []
    made = lane(work, 'fam-lane', 'pr/x/fam-lane', 'HEAD', venv=lambda tree: bootstrapped.append(tree) or 0)
    tree = work / '.claude' / 'worktrees' / 'fam-lane'
    assert made.startswith('made'), made
    assert bootstrapped == [tree]
    assert not unwired(tree)
    assert _run(tree, 'branch', '--show-current').strip() == 'pr/x/fam-lane'


def test_a_lane_whose_bootstrap_fails_is_named_failed_with_both_doors(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    made = lane(work, 'nolane', 'pr/x/nolane', 'HEAD', venv=lambda _: 3)
    assert made.startswith('FAILED'), made
    assert 'exited 3' in made
    assert '-m dev_lab.dev.dep --bootstrap' in made
    assert '-m dev_lab.dev.hook_install --repo' in made
    assert lane(work, 'nolane', 'pr/x/other', 'HEAD', venv=lambda _: 0).startswith('refused'), 'it stands; not remade'


def test_a_lane_git_refuses_quotes_git_and_leaves_no_branch(tmp_path: Path) -> None:
    """Incident 2026-11-30: ``--add`` said only ``git worktree add -b ... failed``; the refusal now quotes git."""
    work = _repo(tmp_path)
    made = lane(work, 'nobase', 'pr/x/nobase', 'no-such-base', venv=lambda _: 0)
    assert _refused(made, 'no-such-base'), made
    assert 'invalid reference' in made, made
    assert not _run(work, 'branch', '--list', 'pr/x/nobase').strip()
    assert not (work / '.claude' / 'worktrees' / 'nobase').exists()


def test_a_lane_add_cut_short_rolls_back_its_branch_lock_and_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Incident 2026-11-30: a 30 s bound killed ``git worktree add`` mid-checkout on a slow box.

    It left the branch and a tree locked ``initializing``. Cut short at any point, the door leaves no half state.
    """
    work = _repo(tmp_path)
    monkeypatch.setattr(door, 'ADD_TIMEOUT_S', 0.001)
    made = lane(work, 'cut', 'pr/x/cut', 'HEAD', venv=lambda _: 0)
    assert _refused(made, 'did not answer within'), made
    tree = work / '.claude' / 'worktrees' / 'cut'
    assert not _run(work, 'branch', '--list', 'pr/x/cut').strip(), 'the branch it created is rolled back'
    assert tree.as_posix() not in {Path(p).as_posix() for p in _registered(work)}
    assert not tree.exists()
    assert not (work / '.git' / 'worktrees' / 'cut').exists(), 'no lock or admin directory is left'


def test_a_scratch_tree_git_refuses_quotes_git_and_names_the_retry_door(tmp_path: Path) -> None:
    """MEASURED on a consumer: ``--scratch`` said only ``git worktree add --detach ... failed``; git's error lost."""
    work = _repo(tmp_path)
    made = scratch(work, 'nosha', 'no-such-sha')
    assert _refused(made, 'no-such-sha'), made
    assert 'invalid reference' in made, made
    assert '--scratch nosha <sha>' in made, made
    assert not (work / '.claude' / 'worktrees' / 'nosha').exists()


def test_a_scratch_add_cut_short_rolls_back_its_lock_and_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """MEASURED on a consumer: ``--scratch`` ran git under the 30 s ref-read bound and left a tree locked mid-add."""
    work = _repo(tmp_path)
    monkeypatch.setattr(door, 'ADD_TIMEOUT_S', 0.001)
    made = scratch(work, 'cut', 'HEAD')
    assert _refused(made, 'did not answer within'), made
    tree = work / '.claude' / 'worktrees' / 'cut'
    assert tree.as_posix() not in {Path(p).as_posix() for p in _registered(work)}
    assert not tree.exists()
    assert not (work / '.git' / 'worktrees' / 'cut').exists(), 'no lock or admin directory is left'


def test_a_lane_never_deletes_a_branch_it_did_not_create(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    _run(work, 'branch', 'pr/x/held')
    made = lane(work, 'held', 'pr/x/held', 'HEAD', venv=lambda _: 0)
    assert _refused(made, 'already exists'), made
    assert _run(work, 'branch', '--list', 'pr/x/held').strip()


def test_a_lane_from_a_main_checkout_off_its_integration_branch_is_refused_before_git_runs(tmp_path: Path) -> None:
    """v1 #1187: ``--add`` made a lane while the main checkout sat on a wrong branch; the existing wall now gates it."""
    work = _repo(tmp_path)
    (work / 'pyproject.toml').write_text('[tool.dev_lab.integrator]\nintegration = "main"\n', encoding='utf-8')
    _run(work, 'checkout', '-q', '-b', 'pr/x/off')
    branches, trees = _run(work, 'branch', '--list'), _registered(work)
    made = lane(work, 'gated', 'pr/x/gated', 'absent-base', venv=lambda _: 0)
    assert _refused(made, 'MAIN-CHECKOUT-ON-INTEGRATION'), made
    assert f'git -C {work.as_posix()} switch main' in made, made
    assert 'absent-base' not in made, 'refused before git is asked for the base'
    assert _run(work, 'branch', '--list') == branches
    assert _registered(work) == trees


def _published(tree: Path) -> Path:
    """Publish a current venv generation in *tree*, as a bootstrap that landed just before its timer does."""
    env = venvcurrent.fresh(tree)
    python = env.joinpath(*VENV_LAYOUTS[os.name][1:])
    python.parent.mkdir(parents=True)
    python.write_bytes(b'')
    venvcurrent.publish(tree, env)
    venvfollow.stamp(tree, venvfollow.env_key(tree))
    return env


def _timed_out(then: Callable[[Path], object]) -> Callable[[Path], int]:
    def venv(tree: Path) -> int:
        then(tree)
        raise subprocess.TimeoutExpired(['dep', '--bootstrap', str(tree)], door.BOOTSTRAP_TIMEOUT_S)

    return venv


def test_a_bootstrap_that_published_just_before_its_timer_names_the_kit_and_wires_the_lane(tmp_path: Path) -> None:
    """v1 #2366: the completed-near-timeout case -- no stack trace; the current kit is named and the hooks wired."""
    work = _repo(tmp_path)
    published: list[Path] = []
    made = lane(work, 'late', 'pr/x/late', 'HEAD', venv=_timed_out(lambda tree: published.append(_published(tree))))
    tree = work / '.claude' / 'worktrees' / 'late'
    assert made.startswith('TIMEOUT'), made
    assert f'{tree} was made' in made, made
    assert f'generation {published[0].name} (current)' in made, made
    assert 'waiting on: nothing' in made, made
    assert 'hooks wired' in made, made
    assert 'never discard' in made, made
    assert not unwired(tree)
    assert _run(tree, 'branch', '--show-current').strip() == 'pr/x/late', 'the branch is kept'


def test_a_bootstrap_cut_off_while_its_build_still_holds_the_lock_names_the_holder_and_the_dep_door(
    tmp_path: Path,
) -> None:
    """v1 #2366: the still-staged case -- no kit published, the build lock held: name it, never a competing build."""
    work = _repo(tmp_path)
    tree = work / '.claude' / 'worktrees' / 'staged'
    lock = tree / venvcurrent.HOME / venvcurrent.BUILD_LOCK
    with ExitStack() as stack:

        def building(here: Path) -> None:
            venvcurrent.fresh(here)
            lock.write_bytes(b'\x00' + f'{os.getpid()} 2026-12-03T23:00:00Z\n'.encode())
            assert stack.enter_context(held(lock)), 'the planted build holds its lock'

        made = lane(work, 'staged', 'pr/x/staged', 'HEAD', venv=_timed_out(building))
    assert made.startswith('TIMEOUT'), made
    assert 'generation (none published) (NOT current)' in made, made
    assert f'pid {os.getpid()}' in made, made
    assert f'wait for it, then run `{door.running_interpreter()} -m dev_lab.dev.dep --bootstrap {tree}`' in made, made
    assert '-m dev_lab.dev.hook_install --repo' in made, made
    assert tree.is_dir(), 'the lane is kept'
    assert _run(tree, 'branch', '--show-current').strip() == 'pr/x/staged', 'its branch is kept'


class _Child:
    """A bootstrap child that runs for *runs_s* of the fake clock, then exits *code*."""

    def __init__(self, clock: list[float], runs_s: float, code: int = 0) -> None:
        self.clock, self.ends, self.code, self.pid = clock, clock[0] + runs_s, code, 4242

    def wait(self, timeout: float) -> int:
        if self.clock[0] >= self.ends:
            return self.code
        self.clock[0] += timeout
        raise subprocess.TimeoutExpired(['dep'], timeout)


def _bootstrapped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, runs_s: float, admitted_at: float
) -> tuple[int | subprocess.TimeoutExpired, list[int]]:
    clock = [0.0]
    killed: list[int] = []
    monkeypatch.setattr(door._door, 'popen', lambda *_a, **_k: _Child(clock, runs_s))
    monkeypatch.setattr(door, 'kill_process_tree', lambda pid: killed.append(pid) or frozenset())
    try:
        got: int | subprocess.TimeoutExpired = door.bootstrap(
            tmp_path, admitted=lambda: clock[0] >= admitted_at, clock=lambda: clock[0]
        )
    except subprocess.TimeoutExpired as expired:
        got = expired
    return got, killed


def test_the_box_queue_does_not_count_against_the_bootstrap_work_deadline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """v1 #2366 122692: a build queued in the box most of its bound, then working, is not cut by the outer timer."""
    queued = door.heavybox.BUILD_WAIT_S - 60
    got, killed = _bootstrapped(
        monkeypatch, tmp_path, runs_s=queued + door.BOOTSTRAP_TIMEOUT_S - 60, admitted_at=queued
    )
    assert got == 0, got
    assert not killed


def test_a_bootstrap_working_past_its_deadline_after_admission_is_stopped_with_its_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The work deadline starts at admission and still fires: the child's tree is killed and the timeout raised."""
    got, killed = _bootstrapped(monkeypatch, tmp_path, runs_s=10 * door.BOOTSTRAP_TIMEOUT_S, admitted_at=30.0)
    assert isinstance(got, subprocess.TimeoutExpired), got
    assert killed == [4242]


def test_a_bootstrap_never_admitted_is_backstopped_past_the_box_own_queue_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Never admitted: the box refuses within its bound, so the outer timer fires only after work plus that bound."""
    bound = door.BOOTSTRAP_TIMEOUT_S + door.heavybox.BUILD_WAIT_S
    got, _ = _bootstrapped(monkeypatch, tmp_path, runs_s=bound - 30, admitted_at=float('inf'))
    assert got == 0, got
    got, killed = _bootstrapped(monkeypatch, tmp_path, runs_s=bound + 60, admitted_at=float('inf'))
    assert isinstance(got, subprocess.TimeoutExpired), got
    assert killed == [4242]


def test_a_session_at_its_worktree_cap_is_refused_a_new_lane_naming_the_cap_and_door(tmp_path: Path) -> None:
    """SESSION-WORKTREE-CAP: ``[dev] session_worktrees`` bounds the live lanes one session holds in a checkout."""
    work = _repo(tmp_path)

    def cut(name: str, session: str) -> str:
        return lane(work, name, f'pr/x/{name}', 'HEAD', venv=lambda _: 0, session=lambda: session, cap=lambda: 1)

    assert cut('first', 'sess-a').startswith('made')
    refused = cut('second', 'sess-a')
    assert _refused(refused, 'session_worktrees = 1'), refused
    assert 'first' in refused
    assert '--remove first' in refused
    assert not (work / '.claude' / 'worktrees' / 'second').exists()
    assert cut('other', 'sess-b').startswith('made'), 'another session holds its own count'
    _run(work, 'worktree', 'remove', '--force', str(work / '.claude' / 'worktrees' / 'first'))
    assert cut('second', 'sess-a').startswith('made'), 'a removed lane frees its seat'


def test_no_declared_cap_or_no_session_cuts_freely(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    for name in ('a', 'b'):
        made = lane(work, name, f'pr/x/{name}', 'HEAD', venv=lambda _: 0, session=lambda: 's', cap=lambda: None)
        assert made.startswith('made'), made
    for name in ('c', 'd'):
        made = lane(work, name, f'pr/x/{name}', 'HEAD', venv=lambda _: 0, session=lambda: '', cap=lambda: 1)
        assert made.startswith('made'), made
