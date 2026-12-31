"""``worktrees --remove`` takes a tree whose only leftovers the TOOL proves spent; the rest stays the user's call.

The wall it closes (user ruling 2026-12-13: a seat discards its own spent leftovers itself): a tree whose only
untracked content was scratch the scratch door could discard, and a detached tree whose tracked edits were an older
state of landed work, were both sent to the user. Planted controls: unlanded scratch, an edit no commit holds, and
the same superseded edit on a BRANCH tree stay refused, each naming why.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev import reclaim, sessionworktrees
from dev_lab.dev._worktree_remove import remove

_GIT = shutil.which('git') or 'git'


def _run(cwd: Path, *args: str) -> None:
    subprocess.run([_GIT, *args], cwd=cwd, check=True, capture_output=True, timeout=60)


def _idle() -> tuple[Process, ...]:
    return ()


def _commit(root: Path, rel: str, text: str) -> None:
    (root / rel).write_text(text, encoding='utf-8')
    _run(root, 'add', rel)
    _run(root, 'commit', '-q', '-m', rel)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """No remote; ``base.txt`` committed as ``v1`` then ``v2`` on ``main``; ``.claude/`` ignored."""
    root = tmp_path / 'repo'
    root.mkdir()
    _run(root, 'init', '-q', '-b', 'main')
    _run(root, 'config', 'user.email', 'a@b.c')
    _run(root, 'config', 'user.name', 'a')
    _run(root, 'config', 'core.autocrlf', 'false')
    _commit(root, '.gitignore', '.claude/\n')
    _commit(root, 'base.txt', 'v1\n')
    _commit(root, 'base.txt', 'v2\n')
    return root


def _tree(repo: Path, name: str, *, branch: str = '') -> Path:
    tree = repo / '.claude' / 'worktrees' / name
    where = ['-b', branch] if branch else ['--detach']
    _run(repo, 'worktree', 'add', '-q', *where, str(tree), 'HEAD')
    return tree


def _plant(tree: Path, rel: str, text: str) -> None:
    path = tree / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def test_a_tree_holding_only_proven_spent_scratch_is_removed(repo: Path) -> None:
    tree = _tree(repo, 'union')
    _plant(tree, 'scratch/union/base.ours.txt', 'v1\n')
    _plant(tree, 'scratch/union/fix.sed', 's/a/b/\n')
    _plant(tree, 'scratch/blank.txt', '')
    ok, line = remove(repo, 'union', census=_idle, quiet_s=0)
    assert ok, line
    assert 'scratch/union (landed)' in line
    assert 'scratch/blank.txt (empty)' in line
    assert not tree.exists()


def test_unlanded_scratch_is_refused_naming_the_entry_and_its_door(repo: Path) -> None:
    """PLANTED CONTROL: a note written within the quiet window may be in use; the refusal names it, why and its door."""
    tree = _tree(repo, 'notes')
    _plant(tree, 'scratch/notes/plan.md', 'a thought nobody committed\n')
    ok, line = remove(repo, 'notes', census=_idle, quiet_s=3600)
    assert not ok
    assert 'scratch/notes' in line
    assert 'plan.md: written 0 min ago, within the 60 min quiet window' in line
    assert 'dev_lab.dev.scratch discard scratch/notes --as <reason>' in line
    assert tree.is_dir()


def test_a_note_is_never_spent_however_quiet(repo: Path) -> None:
    """What a seat wrote down is read by the next one (review of #2236): its author promotes or discards it."""
    tree = _tree(repo, 'merge')
    _plant(tree, 'scratch/merge-record.md', 'why each conflict ended as it did\n')
    ok, line = remove(repo, 'merge', census=_idle, quiet_s=0)
    assert not ok
    assert 'scratch/merge-record.md: a note: promote it to .claude/memory/' in line
    assert tree.is_dir()


def test_a_detached_tree_whose_edits_are_an_older_landed_state_is_removed(repo: Path) -> None:
    tree = _tree(repo, 'older')
    _plant(tree, 'base.txt', 'v1\n')
    ok, line = remove(repo, 'older', census=_idle, quiet_s=0)
    assert ok, line
    assert 'older state of landed work: base.txt' in line
    assert not tree.exists()


def test_an_edit_no_commit_holds_is_refused_naming_the_path(repo: Path) -> None:
    """PLANTED CONTROL: content found in no commit of a holder stays the user's call."""
    tree = _tree(repo, 'newer')
    _plant(tree, 'base.txt', 'v3, never committed\n')
    ok, line = remove(repo, 'newer', census=_idle, quiet_s=0)
    assert not ok
    assert 'base.txt: its working-tree content is in no commit' in line
    assert tree.is_dir()


def test_a_superseded_edit_on_a_branch_tree_stays_refused(repo: Path) -> None:
    """PLANTED CONTROL: the superseded proof is for a DETACHED tree; a branch tree's edits are committed or landed."""
    tree = _tree(repo, 'lane', branch='lane')
    _plant(tree, 'base.txt', 'v1\n')
    ok, line = remove(repo, 'lane', census=_idle, quiet_s=0)
    assert not ok, line
    assert tree.is_dir()


def test_a_test_file_in_scratch_is_owned_work_and_keeps_the_refusal(repo: Path) -> None:
    """PLANTED CONTROL: a quiet, small, unnamed test file is still work with an owner, never a spent input."""
    tree = _tree(repo, 'owned')
    _plant(tree, 'scratch/probe/test_core.py', 'def test_core(): ...\n')
    ok, line = remove(repo, 'owned', census=_idle, quiet_s=0)
    assert not ok
    assert 'scratch/probe/test_core.py: a test, package or project manifest: owned-shaped work: promote it' in line
    assert tree.is_dir()


def test_the_session_that_made_a_spent_tree_removes_it_without_the_quiet_wait(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The quiet wait is the maker's to skip (#2001) also when the tree holds proven leftovers; no one else's."""
    monkeypatch.setattr(sessionworktrees, 'me', lambda: 'sess-a')
    for name, owner in (('mine', 'sess-a'), ('gone', 'sess-ended')):
        tree = _tree(repo, name)
        _plant(tree, 'scratch/blank.txt', '')
        sessionworktrees.mark(tree, owner)
    ok, line = remove(repo, 'gone', census=_idle, quiet_s=3600)
    assert not ok
    assert 'marked by session sess-ended' in line
    ok, line = remove(repo, 'mine', census=_idle, quiet_s=3600)
    assert ok, line


def test_no_run_record_moves_out_of_a_tree_whose_environment_a_running_borrower_reads(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lender may not go, so its records stay in it: nothing moves before the tree is judged removable."""
    monkeypatch.setattr(reclaim.venvhandover, 'stuck', lambda _tree: 'lends an environment')
    tree = _tree(repo, 'lender')
    record = 'output/logs/26/12/14/call/run.log'
    _plant(tree, f'scratch/vo/{record}', 'a run\n')
    ok, line = remove(repo, 'lender', census=_idle, quiet_s=0)
    assert not ok
    assert 'lends an environment' in line
    assert (tree / 'scratch/vo' / record).is_file()
    assert not (repo / record).exists()
