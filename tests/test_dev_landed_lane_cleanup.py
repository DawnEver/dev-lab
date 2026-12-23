"""A LANDED LANE goes by mechanism, never on the user's words (user ruling: needing them for it is a defect).

A lane branch ``pr/<task>/<feature>`` whose every commit its task's integration branch holds (an ancestor, or
patch-equivalent: ``git cherry``) is MERGED (MERGE-OR-DELETE), so ``branchset`` deletes it without words. Its worktree
goes without words when its tracked state is clean and every untracked scratch entry settles on the tool's own proof:
a run record (``output/logs/<yy>/<mm>/<dd>/<kind>/`` shaped) is PROMOTED to the owning checkout's ``output/logs``,
a small agent-written input quiet past the window and named by no tracked file is a ``spent-helper``. Planted
controls: an entry a tracked file names keeps the refusal naming it; a live tree is never removed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev._worktree_fold import fold
from dev_lab.dev._worktree_remove import remove
from dev_lab.dev.branchfate import discard, settle
from dev_lab.dev.branchset import BranchSet

_GIT = shutil.which('git') or 'git'
_RECORD = 'scratch/vo/output/logs/26/12/14/call/ledger.jsonl'


def _run(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    )
    return done.stdout.strip()


def _idle() -> tuple[Process, ...]:
    return ()


def _commit(root: Path, rel: str, text: str) -> None:
    (root / rel).write_text(text, encoding='utf-8')
    _run(root, 'add', rel)
    _run(root, 'commit', '-q', '-m', rel)


def _plant(tree: Path, rel: str, text: str) -> None:
    path = tree / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """No remote; ``main``, the task's ``pr/t/integration`` and its lane ``pr/t/fixes``.

    The lane's one commit integration holds only as a cherry-pick (patch-equivalent, not an ancestor); the lane is
    checked out in ``.claude/worktrees/fixes``.
    """
    root = tmp_path / 'repo'
    root.mkdir()
    _run(root, 'init', '-q', '-b', 'main')
    _run(root, 'config', 'user.email', 'a@b.c')
    _run(root, 'config', 'user.name', 'a')
    _run(root, 'config', 'core.autocrlf', 'false')
    _commit(root, '.gitignore', '.claude/\n/output/\n')
    _commit(root, 'README.md', 'see shapes.txt\n')
    _run(root, 'branch', 'pr/t/integration')
    tree = root / '.claude' / 'worktrees' / 'fixes'
    _run(root, 'worktree', 'add', '-q', '-b', 'pr/t/fixes', str(tree), 'main')
    _commit(tree, 'fix.txt', 'the fix\n')
    _run(root, 'checkout', '-q', 'pr/t/integration')
    _commit(root, 'other.txt', 'integration moved on\n')
    _run(root, 'cherry-pick', 'pr/t/fixes')
    _run(root, 'checkout', '-q', 'main')
    return root


def _spent_scratch(tree: Path) -> None:
    _plant(tree, 'scratch/a.dxf', '0\nSECTION\n')
    _plant(tree, 'scratch/b.dxf', '0\nEOF\n')
    _plant(tree, _RECORD, '{"call": 1}\n')


def test_a_lane_its_task_integration_holds_is_deleted_without_words(repo: Path) -> None:
    tree = repo / '.claude' / 'worktrees' / 'fixes'
    _run(repo, 'worktree', 'remove', str(tree))
    lines = settle(repo, ('main',), frozenset({'main'}), occupied=lambda _: False, quiet_s=0)
    assert lines is not None
    assert any(line.startswith('merged') and 'pr/t/fixes' in line for line in lines), lines
    assert not _run(repo, 'branch', '--list', 'pr/t/fixes')


def test_the_landed_lane_and_its_spent_tree_go_and_the_run_record_moves_home(repo: Path) -> None:
    tree = repo / '.claude' / 'worktrees' / 'fixes'
    _spent_scratch(tree)
    lines = settle(repo, ('main',), frozenset({'main'}), occupied=lambda _: False, quiet_s=0)
    assert lines is not None
    assert any(line.startswith('merged') and 'pr/t/fixes' in line for line in lines), lines
    assert not tree.exists()
    assert not _run(repo, 'branch', '--list', 'pr/t/fixes')
    owned = repo / 'output' / 'logs' / '26' / '12' / '14' / 'call' / 'ledger.jsonl'
    assert owned.read_text(encoding='utf-8') == '{"call": 1}\n'


def test_branchset_discard_takes_the_landed_lane_without_words(repo: Path) -> None:
    tree = repo / '.claude' / 'worktrees' / 'fixes'
    _spent_scratch(tree)
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/fixes', '', quiet_s=0, holders=('main',))
    assert code == 0, line
    assert 'its task integration holds every commit' in line
    assert not tree.exists()
    assert (repo / 'output' / 'logs' / '26' / '12' / '14' / 'call' / 'ledger.jsonl').is_file()


def test_worktrees_remove_takes_the_spent_tree_and_appends_the_record_to_the_owner(repo: Path) -> None:
    tree = repo / '.claude' / 'worktrees' / 'fixes'
    _spent_scratch(tree)
    _plant(repo, 'output/logs/26/12/14/call/ledger.jsonl', '{"call": 0}\n')
    ok, line = remove(repo, 'fixes', census=_idle, quiet_s=0)
    assert ok, line
    assert 'scratch/a.dxf (spent-helper)' in line
    assert 'scratch/vo (promoted to' in line
    assert not tree.exists()
    owned = repo / 'output' / 'logs' / '26' / '12' / '14' / 'call' / 'ledger.jsonl'
    assert owned.read_text(encoding='utf-8') == '{"call": 0}\n{"call": 1}\n'


def test_an_entry_a_tracked_file_names_keeps_the_refusal_naming_it(repo: Path) -> None:
    """PLANTED CONTROL: README.md names ``shapes.txt``, so it has an owner; nothing moves, nothing goes."""
    tree = repo / '.claude' / 'worktrees' / 'fixes'
    _spent_scratch(tree)
    _plant(tree, 'scratch/shapes.txt', 'a shape\n')
    ok, line = remove(repo, 'fixes', census=_idle, quiet_s=0)
    assert not ok
    assert 'scratch/shapes.txt' in line
    assert 'named by tracked README.md' in line
    assert tree.is_dir()
    assert (tree / _RECORD).is_file()
    assert not (repo / 'output').exists()


def test_a_young_input_keeps_the_refusal_naming_the_quiet_window(repo: Path) -> None:
    """PLANTED CONTROL: an input written within the quiet window may still be in use."""
    tree = repo / '.claude' / 'worktrees' / 'fixes'
    _spent_scratch(tree)
    ok, line = remove(repo, 'fixes', census=_idle, quiet_s=3600)
    assert not ok
    assert 'scratch/a.dxf' in line
    assert 'quiet' in line
    assert tree.is_dir()


def test_a_live_tree_is_refused_and_nothing_moves(repo: Path) -> None:
    tree = repo / '.claude' / 'worktrees' / 'fixes'
    _spent_scratch(tree)
    session = Process(77, 1, 'C:/node/node.exe', 'node claude', 600.0, str(tree))
    ok, line = remove(repo, 'fixes', census=lambda: (session,), quiet_s=0)
    assert not ok
    assert 'live' in line
    assert tree.is_dir()
    assert (tree / _RECORD).is_file()


def test_a_lane_cut_at_integration_with_nested_scratch_goes_without_words(repo: Path) -> None:
    """The consumer's exact shape: a lane with NO commits of its own, cut at its task integration head.

    Untracked only in nested scratch dirs; a tracked test writing its own ``tmp_path / 'bare.dxf'`` is a name, not an
    owner.
    """
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _commit(repo, 'test_drawing.py', "path = tmp_path / 'bare.dxf'\n")
    _run(repo, 'checkout', '-q', 'main')
    tree = repo / '.claude' / 'worktrees' / 'verify'
    _run(repo, 'worktree', 'add', '-q', '-b', 'pr/t/verify', str(tree), 'pr/t/integration')
    _plant(tree, 'scratch/dxf/bare.dxf', '0\nSECTION\n')
    _plant(tree, 'scratch/dxf/s.dxf', '0\nEOF\n')
    _plant(tree, _RECORD, '{"call": 1}\n')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/verify', '', quiet_s=0, holders=('main',))
    assert code == 0, line
    assert not tree.exists()
    assert (repo / 'output' / 'logs' / '26' / '12' / '14' / 'call' / 'ledger.jsonl').is_file()


def test_a_landed_lane_whose_scratch_path_a_tracked_file_names_is_refused_naming_it(repo: Path) -> None:
    """PLANTED CONTROL: a tracked file naming ``dxf/bare.dxf`` owns it.

    The refusal says the lane is landed and names the entry, never 'origin lacks'.
    """
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _commit(repo, 'test_drawing.py', "path = root / 'scratch' / 'dxf/bare.dxf'\n")
    _run(repo, 'checkout', '-q', 'main')
    tree = repo / '.claude' / 'worktrees' / 'verify'
    _run(repo, 'worktree', 'add', '-q', '-b', 'pr/t/verify', str(tree), 'pr/t/integration')
    _plant(tree, 'scratch/dxf/bare.dxf', '0\nSECTION\n')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/verify', '', quiet_s=0, holders=('main',))
    assert code == 1
    assert 'landed: its task integration holds every commit' in line
    assert 'scratch/dxf/bare.dxf: named by tracked test_drawing.py' in line
    assert tree.is_dir()


def _edited_lane(repo: Path) -> Path:
    """A lane with no commits of its own, cut at integration, its tracked edits then landed by integration.

    The consumer's shape: the edits (one modified, one added, one deleted) land through a LATER integration commit,
    and integration then moves on in the same files, so the tree no longer matches its tip.
    """
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _commit(repo, 'gone.txt', 'to delete\n')
    _run(repo, 'checkout', '-q', 'main')
    tree = repo / '.claude' / 'worktrees' / 'by-call'
    _run(repo, 'worktree', 'add', '-q', '-b', 'pr/t/by-call', str(tree), 'pr/t/integration')
    _plant(tree, 'other.txt', 'the edit\n')
    _plant(tree, 'new.txt', 'added\n')
    _run(tree, 'add', 'new.txt')
    (tree / 'gone.txt').unlink()
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _plant(repo, 'other.txt', 'the edit\n')
    _plant(repo, 'new.txt', 'added\n')
    _run(repo, 'add', 'other.txt', 'new.txt')
    _run(repo, 'rm', '-q', 'gone.txt')
    _run(repo, 'commit', '-q', '-m', 'land the edits')
    _commit(repo, 'other.txt', 'the edit, moved on\n')
    _commit(repo, 'new.txt', 'added, moved on\n')
    _run(repo, 'checkout', '-q', 'main')
    return tree


def test_a_lane_whose_tracked_edits_integration_landed_goes_without_words(repo: Path) -> None:
    tree = _edited_lane(repo)
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/by-call', '', quiet_s=0, holders=('main',))
    assert code == 0, line
    assert not tree.exists()


def test_a_lane_edit_integration_never_held_is_refused_naming_it(repo: Path) -> None:
    """PLANTED CONTROL: one edit no integration commit since the lane's base holds keeps the refusal, naming it."""
    tree = _edited_lane(repo)
    _plant(tree, 'README.md', 'never landed\n')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/by-call', '', quiet_s=0, holders=('main',))
    assert code == 1, line
    assert 'landed: its task integration holds every commit' in line
    assert 'README.md' in line
    assert tree.is_dir()


def test_a_lane_edit_back_to_content_older_than_its_base_is_refused(repo: Path) -> None:
    """PLANTED CONTROL: a blob held only BEFORE the lane's base is a revert integration never took, not landed work."""
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _commit(repo, 'README.md', 'see shapes.txt, rewritten\n')
    _run(repo, 'checkout', '-q', 'main')
    tree = _edited_lane(repo)
    _plant(tree, 'README.md', 'see shapes.txt\n')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/by-call', '', quiet_s=0, holders=('main',))
    assert code == 1, line
    assert 'README.md' in line
    assert tree.is_dir()


def _revised_lane(repo: Path, side: str) -> Path:
    """A lane cut at integration editing ``base.txt``; integration lands the edit, then edits the SAME line further."""
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _commit(repo, 'base.txt', 'one\ntwo\nthree\nfour\nfive\n')
    _run(repo, 'checkout', '-q', 'main')
    tree = repo / '.claude' / 'worktrees' / 'revised'
    _run(repo, 'worktree', 'add', '-q', '-b', 'pr/t/revised', str(tree), 'pr/t/integration')
    _plant(tree, 'base.txt', side)
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _commit(repo, 'base.txt', 'zero\none\ntwo\nTHREE\nfour\nfive\n')
    _commit(repo, 'base.txt', 'zero\none\ntwo\nTHREE, moved again\nfour\nfive\n')
    _run(repo, 'checkout', '-q', 'main')
    return tree


def test_a_lane_edit_landed_then_revised_on_the_same_lines_goes_without_words(repo: Path) -> None:
    """The landing commit contains the edit plus another line; the tip revised that line: merge-contains proves it."""
    tree = _revised_lane(repo, 'one\ntwo\nTHREE\nfour\nfive\n')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/revised', '', quiet_s=0, holders=('main',))
    assert code == 0, line
    assert not tree.exists()


def test_a_lane_edit_the_holder_never_took_is_refused_naming_it(repo: Path) -> None:
    """PLANTED CONTROL: merging the edit into every holder blob would add a line, so nothing contains it."""
    tree = _revised_lane(repo, 'one\ntwo\nthree\nfour\nFIVE\n')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/revised', '', quiet_s=0, holders=('main',))
    assert code == 1, line
    assert 'base.txt' in line
    assert tree.is_dir()


def test_a_lane_edit_conflicting_with_the_holder_is_refused_naming_it(repo: Path) -> None:
    """PLANTED CONTROL: the side edits the line the holder rewrote, differently: a conflict is no proof."""
    tree = _revised_lane(repo, 'one\ntwo\nthree, mine\nfour\nfive\n')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    code, line = discard(repo, branchset, 'pr/t/revised', '', quiet_s=0, holders=('main',))
    assert code == 1, line
    assert 'base.txt' in line
    assert tree.is_dir()


def _side(repo: Path, edit: str) -> Path:
    """Side lane ``pr/t/side`` cut at integration, ``base.txt`` edited uncommitted; *repo* on integration."""
    _run(repo, 'checkout', '-q', 'pr/t/integration')
    _commit(repo, 'base.txt', 'one\ntwo\nthree\n')
    tree = repo / '.claude' / 'worktrees' / 'side'
    _run(repo, 'worktree', 'add', '-q', '-b', 'pr/t/side', str(tree), 'pr/t/integration')
    _plant(tree, 'base.txt', edit)
    return tree


def _discard_side(repo: Path) -> tuple[int, str]:
    _run(repo, 'checkout', '-q', 'main')
    branchset = BranchSet(trunk='main', sessions=frozenset())
    return discard(repo, branchset, 'pr/t/side', '', quiet_s=0, holders=('main',))


def test_a_fold_then_a_revision_of_the_same_line_goes_without_words(repo: Path) -> None:
    tree = _side(repo, 'one\nTWO\nthree\n')
    ok, line = fold(repo, tree)
    assert ok, line
    assert 'Folds: pr/t/side ' in _run(repo, 'log', '-1', '--format=%B')
    _commit(repo, 'base.txt', 'one\nTWO, translated\nthree\n')
    code, line = _discard_side(repo)
    assert code == 0, line
    assert not tree.exists()


def test_a_tree_edited_after_its_fold_is_refused(repo: Path) -> None:
    """PLANTED CONTROL: the diff hash no longer matches the trailer; the later edit is landed nowhere."""
    tree = _side(repo, 'one\nTWO\nthree\n')
    ok, line = fold(repo, tree)
    assert ok, line
    _plant(tree, 'base.txt', 'one\nTWO\nthree\nfour\n')
    code, line = _discard_side(repo)
    assert code == 1, line
    assert tree.is_dir()


def test_record_settles_work_folded_by_hand_then_rewritten(repo: Path) -> None:
    """The consumer's shape: folded by hand, the fold itself rewrote the line -- no content proof, the record does."""
    tree = _side(repo, 'one\n\u201ctwo\u201d\nthree\n')
    _commit(repo, 'base.txt', 'one\n"two"\nthree\n')
    ok, line = fold(repo, tree, record=True)
    assert ok, line
    code, line = _discard_side(repo)
    assert code == 0, line
    assert not tree.exists()


def test_an_edit_nobody_folded_in_a_file_another_commit_touched_stays_in_the_history(repo: Path) -> None:
    """Review of #2236: a touched path is no proof, so the record keeps the edit; the lane's own files do not move."""
    tree = _side(repo, 'one\ntwo\nthree\nnever folded\n')
    _commit(repo, 'base.txt', 'ONE, by somebody else\ntwo\nthree\n')
    index = _run(tree, 'ls-files', '--stage')
    ok, line = fold(repo, tree, record=True)
    assert ok, line
    kept = line.split('its edits kept at ')[1].split()[0]
    assert 'never folded' in _run(repo, 'show', f'{kept}:base.txt')
    assert _run(repo, 'merge-base', '--is-ancestor', kept, 'HEAD') == ''
    assert (repo / 'base.txt').read_text(encoding='utf-8') == 'ONE, by somebody else\ntwo\nthree\n'
    assert _run(tree, 'ls-files', '--stage') == index, 'the side tree is only read'
    code, line = _discard_side(repo)
    assert code == 0, line
    assert 'never folded' in _run(repo, 'show', f'{kept}:base.txt'), 'and it outlives the tree'


def test_record_on_a_path_no_holder_touched_is_refused_naming_it(repo: Path) -> None:
    """PLANTED CONTROL: README.md is edited on the side and nothing on the holder touched it since the base."""
    tree = _side(repo, 'one\nTWO\nthree\n')
    _commit(repo, 'base.txt', 'one\nTWO, by hand\nthree\n')
    _plant(tree, 'README.md', 'never folded\n')
    ok, line = fold(repo, tree, record=True)
    assert not ok, line
    assert 'touched README.md --' in line
    code, line = _discard_side(repo)
    assert code == 1, line
