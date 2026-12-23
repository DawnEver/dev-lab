"""``branchset --apply``: the LOCAL door (ruling 2026-10-04), planted on both sides; origin rows name their door."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from dev_lab.dev.branchset import BranchSet, apply_local, main
from dev_lab.dev.checkout import ancestry
from dev_lab.dev.famtests.visibility import commit, plant_checkout

_GIT = shutil.which('git') or 'git'
_DECLARED = BranchSet(trunk='main', sessions=frozenset({'feat/session'}))


def _run(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout


def test_apply_deletes_merged_local_branches_only_and_never_touches_origin(tmp_path: Path) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'branch', 'landed')
    _run(work, 'push', '-q', 'origin', 'landed')
    _run(work, 'switch', '-q', '-c', 'open')
    commit(work, 'open.txt')
    _run(work, 'push', '-q', 'origin', 'open')
    _run(work, 'switch', '-q', 'main')
    _run(work, 'branch', 'feat/session')
    _run(work, 'branch', 'busy')
    _run(work, 'worktree', 'add', str(tmp_path / 'busy-tree'), 'busy')
    (tmp_path / 'busy-tree' / 'base.txt').write_text('a tracked change', encoding='utf-8')

    lines = apply_local(work, _DECLARED) or ()

    assert any(line.startswith('deleted  local   landed') for line in lines)
    assert any(line.startswith('kept     local   open') for line in lines)
    assert any(line.startswith('kept     local   busy') for line in lines)
    door = 'python -m dev_lab.dev.branchprune delete'
    origin = {line.split()[2]: line for line in lines if line.startswith('listed   origin')}
    assert origin['landed'].endswith(f'(agent: {door} landed)'), 'a landed origin branch names the LOSSLESS-DELETE door'
    assert origin['open'].endswith('(merge first)'), 'planted: an unlanded origin branch is never offered for delete'
    assert not any('human' in line for line in lines), 'no exit is left only a human can take'
    heads = set(_run(work, 'branch', '--format=%(refname:short)').split())
    assert heads == {'main', 'open', 'feat/session', 'busy'}
    remote = _run(work, 'ls-remote', '--heads', 'origin')
    assert 'refs/heads/landed' in remote, 'the local door never deletes on origin'
    assert 'refs/heads/open' in remote, 'planted: an unlanded origin branch is never deleted'


def test_an_archive_tag_is_a_branch_left_behind_merged_ones_go_open_ones_are_merged(tmp_path: Path) -> None:
    """MERGE-OR-DELETE (user ruling 2026-10-11): a parked archive tag is a branch left behind.

    Parking a branch as an `archive/*` tag hides it from
    everyone; a merged one is deleted, an unmerged one is listed to MERGE, never kept as a tag.
    """
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'tag', 'archive/landed')
    _run(work, 'switch', '-q', '-c', 'open')
    commit(work, 'open.txt')
    _run(work, 'tag', 'archive/open')
    _run(work, 'switch', '-q', 'main')
    _run(work, 'branch', '-q', '-D', 'open')
    _run(work, 'tag', 'v1.0')

    lines = apply_local(work, _DECLARED) or ()

    assert any(line.startswith('deleted  tag     archive/landed') for line in lines)
    assert any(line.startswith('kept     tag     archive/open') and 'merge' in line for line in lines)
    tags = set(_run(work, 'tag', '--list').split())
    assert tags == {'archive/open', 'v1.0'}, 'a release tag is not a parked branch and is never touched'


def test_apply_says_what_it_judges_first_streams_each_line_and_ends_with_a_count(tmp_path: Path, capsys) -> None:
    """Every wall teaches: a long --apply is never silent -- a header, each verdict as decided, then the count."""
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'branch', 'landed')
    _run(work, 'switch', '-q', '-c', 'open')
    commit(work, 'open.txt')
    _run(work, 'switch', '-q', 'main')
    _run(work, 'worktree', 'add', '-q', str(tmp_path / 'lane'), 'open')
    pyproject = "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = []\n"
    (work / 'pyproject.toml').write_text(pyproject, encoding='utf-8')
    _run(work, 'add', 'pyproject.toml')
    _run(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'declare')
    _run(work, 'push', '-q', 'origin', 'main')

    streamed: list[str] = []
    lines = apply_local(work, BranchSet(trunk='main', sessions=frozenset()), say=streamed.append) or ()
    assert streamed == list(lines), 'every line is said the moment it is decided, not only returned at the end'

    assert main(['--root', str(work), '--apply']) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith('branchset --apply'), out[:2]
    assert '1 linked worktree' in out[0]
    assert any('lane' in line and line.startswith('kept') for line in out), 'a kept worktree is named with why'
    assert out[-1].startswith('summary  branches'), out[-3:]
    assert 'kept' in out[-1]


def test_the_listing_streams_each_candidate_then_counts(tmp_path: Path, capsys) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'branch', 'landed')
    pyproject = "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = []\n"
    (work / 'pyproject.toml').write_text(pyproject, encoding='utf-8')
    _run(work, 'add', 'pyproject.toml')
    _run(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'declare')
    _run(work, 'push', '-q', 'origin', 'main')
    assert main(['--root', str(work)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith('branchset ')
    assert any(line.split()[-1] == 'landed' and line.startswith('delete') for line in out)
    assert out[-1].startswith('summary  delete')


def test_a_spent_budget_defers_every_branch_deletes_nothing_and_names_the_door(tmp_path: Path) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'branch', 'landed')
    _run(work, 'branch', 'feat/session')
    _run(work, 'worktree', 'add', '-q', str(tmp_path / 'lane'), '-b', 'lane')

    lines = apply_local(work, _DECLARED, occupied=lambda _p: False, budget_s=0)
    assert lines is not None

    assert any(line.startswith('deferred local   landed') for line in lines), lines
    assert any(line.startswith('deferred') and 'lane' in line for line in lines), 'a tree past the budget is deferred'
    assert 'landed' in _run(work, 'branch', '--format=%(refname:short)').split(), 'a deferred branch is never deleted'
    assert lines[-1].startswith('budget   0 s reached'), lines[-1]
    assert 'python -m dev_lab.dev.branchset --apply' in lines[-1], 'the last line names the door that continues'


def test_ancestry_is_one_batched_read_where_any_holder_holds(tmp_path: Path) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'switch', '-q', '-c', 'side')
    commit(work, 'side.txt')
    _run(work, 'switch', '-q', '-c', 'on-side')
    _run(work, 'switch', '-q', '-c', 'open')
    commit(work, 'open.txt')
    _run(work, 'switch', '-q', 'main')
    _run(work, 'tag', '-a', '-m', 'parked', 'archive/side', 'side')

    tips = ancestry(work, ('main', 'refs/heads/side'))

    assert tips is not None
    assert tips.held_ref('refs/heads/on-side'), 'held by the SECOND holder: repeated --merged is an OR'
    assert tips.held_ref('refs/tags/archive/side'), 'an annotated tag is judged by the commit it names'
    assert not tips.held_ref('refs/heads/open'), 'planted: a commit on no holder is not held'
    open_sha = _run(work, 'rev-parse', 'open').strip()
    assert not tips.held(open_sha)
    assert tips.held(_run(work, 'rev-parse', 'side~1').strip()), 'a sha no ref names falls back to merge-base'


def test_apply_in_a_repo_without_a_remote_deletes_local_branches_merged_into_integration(tmp_path: Path) -> None:
    """WALL: with no origin and no local trunk, ``--apply`` said "could not read the branches"; it judges locally."""
    work = tmp_path / 'solo'
    work.mkdir()
    _run(work, 'init', '-q', '-b', 'main')
    _run(work, 'config', 'user.email', 'a@b.c')
    _run(work, 'config', 'user.name', 'a')
    commit(work, 'base.txt')
    _run(work, 'branch', 'feat/session')
    _run(work, 'branch', 'landed')
    _run(work, 'switch', '-q', '-c', 'open')
    commit(work, 'open.txt')
    _run(work, 'switch', '-q', 'main')

    lines = apply_local(work, BranchSet(trunk='integrate/main', sessions=frozenset({'feat/session'})))

    assert lines is not None, 'an absent trunk is no holder, never an unread repository'
    assert any(line.startswith('deleted  local   landed') for line in lines), lines
    assert any(line.startswith('kept     local   open') for line in lines), lines
    assert set(_run(work, 'branch', '--format=%(refname:short)').split()) == {'main', 'open', 'feat/session'}
