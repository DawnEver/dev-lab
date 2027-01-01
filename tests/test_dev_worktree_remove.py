"""The NAMED-TREE REMOVAL door, ``worktrees --remove NAME``, on planted worktrees and the REAL deny engine.

The wall it closes (2026-11-17): RECURSIVE-DELETE's remedy named only ``branchset --discard <branch>`` -- no door
for a DETACHED tree. D31 (user, 2026-11-17): the door removes a tree holding nothing unlanded and refuses one
holding work, naming its doors (merge it, or the user discards it) -- the work is never saved aside.

Planted removals: a clean detached tree and a clean branch tree go. Planted controls, one per way the door could
remove what it must not: a tracked edit, an untracked not-ignored file (nothing written under ``output/``), a
detached commit no ref holds, a live tree, the main checkout, and the raw git removal, which stays refused.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev import agenthooks, sessionworktrees
from dev_lab.dev._worktree_remove import remove, unheld_head, worktrees_door
from dev_lab.dev.detachedtree import discard_detached
from dev_lab.dev.famtests.visibility import plant_checkout
from dev_lab.dev.hook_adoption import HookAdoption, render
from dev_lab.dev.worktrees import main

_GIT = shutil.which('git') or 'git'


def _run(cwd: Path, *args: str) -> None:
    subprocess.run([_GIT, *args], cwd=cwd, check=True, capture_output=True, timeout=60)


def _idle() -> tuple[Process, ...]:
    return ()


@pytest.fixture(scope='module')
def rules(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The registry rendered exactly as a repo ships it."""
    path = tmp_path_factory.mktemp('rules') / 'deny-rules.json'
    path.write_text(render(HookAdoption(app_name='suite', remedies={})), encoding='utf-8')
    return path


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A main checkout ignoring ``output/`` and ``.claude/``: a DETACHED tree ``loose``, a branch tree ``lane``."""
    root = plant_checkout(tmp_path, trunk='main').work
    (root / '.gitignore').write_text('output/\n.claude/\n.venv/\n.venvs/\n', encoding='utf-8')
    _run(root, 'add', '.gitignore')
    _run(root, 'commit', '-q', '-m', 'ignore')
    home = root / '.claude' / 'worktrees'
    _run(root, 'worktree', 'add', '-q', '--detach', str(home / 'loose'), 'HEAD')
    _run(root, 'worktree', 'add', '-q', '-b', 'lane', str(home / 'lane'))
    return root


def _tree(work: Path, name: str) -> Path:
    return work / '.claude' / 'worktrees' / name


def _registered(work: Path) -> str:
    return subprocess.run(
        [_GIT, 'worktree', 'list', '--porcelain'],
        cwd=work,
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=60,
    ).stdout


def test_the_remove_door_passes_the_deny_engine(work: Path, rules: Path) -> None:
    """EVERY-WALL-TEACHES: the door the RECURSIVE-DELETE remedy names passes the REAL engine."""
    command = worktrees_door(work, '--remove loose')
    assert agenthooks.decide(command, rules) is None, command


def test_the_help_promises_no_outputs_moved_home(capsys: pytest.CaptureFixture[str]) -> None:
    """A reader who trusted "outputs moved home first" lost four trees' records (a consumer, 2027-01-01)."""
    with pytest.raises(SystemExit):
        main(['--help'])
    told = ' '.join(capsys.readouterr().out.split())
    assert 'moved home' not in told
    assert 'WITH its output/: nothing moves home' in told


def test_the_raw_git_removal_stays_refused_and_its_refusal_names_the_door(work: Path, rules: Path) -> None:
    """PLANTED CONTROL: the door is not an opening in the row -- the raw removal is still RECURSIVE-DELETE."""
    reason = agenthooks.decide(f'git worktree remove --force {_tree(work, "loose").as_posix()}', rules)
    assert reason is not None
    assert 'RECURSIVE-DELETE' in reason
    assert 'dev_lab.dev.worktrees --remove <name>' in reason


def test_a_clean_detached_tree_is_removed_with_its_outputs(work: Path) -> None:
    """NO-BACKUP-COPIES (user 2026-11-23): a removed tree's output/ goes with it; nothing moves to the main tree."""
    tree = _tree(work, 'loose')
    log = tree / 'output' / 'logs' / 'run.txt'
    log.parent.mkdir(parents=True)
    log.write_text('ignored run output', encoding='utf-8')
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert ok, line
    assert line.startswith('removed'), line
    assert 'its output/ went with it' in line, line
    assert not tree.exists()
    assert not (work / 'output' / 'logs' / 'run.txt').exists(), 'outputs never move home'
    assert tree.as_posix() not in _registered(work).replace('\\', '/')


def test_a_clean_branch_tree_is_removed_and_its_branch_stays(work: Path) -> None:
    ok, line = remove(work, 'lane', census=_idle, quiet_s=0)
    assert ok, line
    assert not _tree(work, 'lane').exists()
    branches = subprocess.run(
        [_GIT, 'branch', '--list', 'lane'],
        cwd=work,
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=60,
    )
    assert 'lane' in branches.stdout, 'the branch goes through branchset, never this door'


@pytest.mark.parametrize('change', ['tracked', 'untracked'])
def test_a_tree_holding_unlanded_work_is_kept_with_its_doors_and_nothing_is_parked(work: Path, change: str) -> None:
    """D31 PLANTED: an uncommitted edit or untracked file keeps the tree; nothing is written under ``output/``."""
    tree = _tree(work, 'loose')
    target = tree / ('base.txt' if change == 'tracked' else 'later.txt')
    target.write_text('only here', encoding='utf-8')
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert not ok
    assert line.startswith('refused'), line
    assert 'land it through a PR' in line
    assert '--discard <branch> --approved' in line
    assert target.read_text(encoding='utf-8') == 'only here'
    assert not (work / 'output').exists(), 'D31: nothing is parked'


def test_a_detached_commit_no_ref_holds_is_refused(work: Path) -> None:
    """PLANTED CONTROL: a commit only the detached HEAD holds dies with the tree."""
    tree = _tree(work, 'loose')
    (tree / 'new.txt').write_text('committed detached', encoding='utf-8')
    _run(tree, 'add', 'new.txt')
    _run(tree, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'detached work')
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert not ok
    assert 'no ref contains' in line
    assert tree.is_dir()


def test_a_live_tree_is_refused(work: Path) -> None:
    """PLANTED CONTROL: another session working in the tree holds it."""
    tree = _tree(work, 'loose')
    session = Process(77, 1, 'C:/node/node.exe', 'node claude', 600.0, str(tree))
    ok, line = remove(work, 'loose', census=lambda: (session,), quiet_s=0)
    assert not ok
    assert 'pid 77' in line
    assert tree.is_dir()


def test_a_tree_lending_its_environment_goes_and_its_borrower_keeps_the_packages(work: Path) -> None:
    """Live 2026-12-17: ``--remove`` took a lender tree; every overlay borrowing its env lost ``lab_commons``.

    2026-12-31: refusing the lender left two trees that lent to each other unremovable, so the environment moves to the
    main checkout and the borrower reads it there. A borrower that runs: test_dev_venvhandover.
    """
    lent = _tree(work, 'loose') / '.venvs' / 'k-20261217T000000Z'
    lent.mkdir(parents=True)
    overlay = _tree(work, 'lane') / '.venvs' / 'k-20261217T010000Z'
    overlay.mkdir(parents=True)
    (overlay / 'borrowed-env.txt').write_text(str(lent.resolve()), encoding='utf-8')
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert ok, line
    assert not _tree(work, 'loose').exists()
    moved = work / '.venvs' / lent.name
    assert moved.is_dir()
    assert (overlay / 'borrowed-env.txt').read_text(encoding='utf-8') == str(moved.resolve())


def test_the_main_checkout_and_an_unknown_name_are_refused(work: Path) -> None:
    for name in (work.name, 'nope'):
        ok, line = remove(work, name, census=_idle, quiet_s=0)
        assert not ok, name
        assert 'refused' in line
    assert work.is_dir()


def _settle(work: Path) -> None:
    """Age every linked tree's HEAD and reflog past the live-session window."""
    old = time.time() - 2 * 3600
    for head in (work / '.git' / 'worktrees').glob('*/**/HEAD'):
        os.utime(head, (old, old))


def test_the_door_removes_through_the_cli(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _settle(work)
    assert main(['--root', str(work), '--remove', 'loose']) == 0
    assert 'removed' in capsys.readouterr().out
    assert not _tree(work, 'loose').exists()


def test_a_tree_whose_directory_is_already_gone_is_pruned_not_crashed_on(work: Path) -> None:
    """A tree whose directory is already gone is pruned (dev-lab#791 wall 1).

    A timed-out removal left the record but not the directory; the next ``--remove`` crashed
    with ``git could not say which refs contain  in <tree>``. A gone directory holds nothing: its record is pruned.
    PLANTED CONTROL: the sibling tree, whose directory stands, is untouched.
    """
    shutil.rmtree(_tree(work, 'loose'))
    removed, line = remove(work, 'loose')
    assert removed, line
    assert 'already gone' in line
    assert not any(row.endswith('loose') for row in _registered(work).splitlines())
    assert _tree(work, 'lane').is_dir()


def test_a_submodule_at_another_commit_names_its_checkout_door_not_discard(work: Path, tmp_path: Path) -> None:
    """A drifted submodule names its real door (dev-lab#791 wall 2).

    A submodule checked out at another commit read as ``tracked changes`` and named ``branchset --discard``; the
    remedy is checking out the recorded sha. PLANTED CONTROL: a tracked edit beside it still names the unlanded
    doors.
    """
    (tmp_path / 'sub').mkdir()
    sub = plant_checkout(tmp_path / 'sub', trunk='main').work
    _run(work, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(sub), 'vendored')
    _run(work, 'commit', '-q', '-m', 'vendor')
    tree = _tree(work, 'lane')
    _run(tree, 'merge', '-q', '--ff-only', 'main')
    _run(tree, '-c', 'protocol.file.allow=always', 'submodule', 'update', '-q', '--init')
    (tree / 'vendored' / 'drift.txt').write_text('x\n', encoding='utf-8')
    _run(tree / 'vendored', 'add', 'drift.txt')
    _run(tree / 'vendored', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'drift')
    removed, line = remove(work, 'lane')
    assert not removed
    assert 'submodule update --checkout' in line
    assert 'vendored' in line
    assert 'branchset --discard' not in line
    (tree / '.gitignore').write_text('edited\n', encoding='utf-8')
    removed, line = remove(work, 'lane')
    assert not removed
    assert 'branchset --discard' in line


def test_a_submodule_never_checked_out_is_nothing_of_the_tree_own(work: Path, tmp_path: Path) -> None:
    """D280 (6), 2026-11-29: a submodule never initialized, its directory absent, read as ``another commit``.

    ``git status`` showed `` D <path>`` and the door named ``submodule update --checkout`` -- which cannot run on a
    submodule never cloned -- refusing a tree holding nothing of its own. Not checked out is no work: the tree
    goes. PLANTED CONTROL: a tracked edit beside it still refuses, naming the edit and never the submodule.
    """
    (tmp_path / 'sub').mkdir()
    sub = plant_checkout(tmp_path / 'sub', trunk='main').work
    _run(work, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(sub), 'vendored')
    _run(work, 'commit', '-q', '-m', 'vendor')
    tree = _tree(work, 'lane')
    _run(tree, 'merge', '-q', '--ff-only', 'main')
    (tree / 'vendored').rmdir()  # never initialized: git left it empty; the observed tree had it absent
    (tree / '.gitignore').write_text('edited\n', encoding='utf-8')
    removed, line = remove(work, 'lane', census=_idle, quiet_s=0)
    assert not removed
    assert 'branchset --discard' in line, line
    assert 'vendored' not in line, line
    _run(tree, 'checkout', '--', '.gitignore')
    removed, line = remove(work, 'lane', census=_idle, quiet_s=0)
    assert removed, line
    assert not tree.exists()


def test_a_checked_out_submodule_with_work_still_keeps_the_tree(work: Path, tmp_path: Path) -> None:
    """CONTROL for D280 (6): a checked-out submodule holding an edit or an untracked file keeps the tree, naming it.

    The untracked file was invisible (``ls-files --others`` stops at a gitlink) and the tree went with it.
    """
    (tmp_path / 'sub').mkdir()
    sub = plant_checkout(tmp_path / 'sub', trunk='main').work
    _run(work, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(sub), 'vendored')
    _run(work, 'commit', '-q', '-m', 'vendor')
    tree = _tree(work, 'lane')
    _run(tree, 'merge', '-q', '--ff-only', 'main')
    _run(tree, '-c', 'protocol.file.allow=always', 'submodule', 'update', '-q', '--init')
    (tree / 'vendored' / 'base.txt').write_text('edited\n', encoding='utf-8')
    removed, line = remove(work, 'lane', census=_idle, quiet_s=0)
    assert not removed, line
    assert 'vendored' in line, line
    _run(tree / 'vendored', 'checkout', '--', 'base.txt')
    (tree / 'vendored' / 'notes.txt').write_text('mine\n', encoding='utf-8')
    removed, line = remove(work, 'lane', census=_idle, quiet_s=0)
    assert not removed, line
    assert 'vendored/notes.txt' in line, line
    assert tree.is_dir()


def test_a_just_used_tree_is_refused_naming_the_quiet_wait(work: Path) -> None:
    """O46 (2026-11-19): the door refused a tree used minutes before; the refusal says how long to wait.

    PLANTED CONTROL: the same tree with no quiet window is removed.
    """
    ok, line = remove(work, 'loose')
    assert not ok
    assert 'live session: its HEAD moved' in line, line
    assert 're-run once it has been quiet 60 min (about' in line, line
    assert _tree(work, 'loose').exists()
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert ok, line


def test_a_read_that_refreshes_the_index_is_no_live_session(work: Path) -> None:
    """dev-lab#1125: ``git status`` rewrote the index stat cache and the guard called the reader a live session.

    PLANTED CONTROL: the same tree after a checkout (its HEAD moved) is a live session again.
    """
    _settle(work)
    tree = _tree(work, 'lane')
    _run(tree, 'status')
    (tree / 'base.txt').touch()
    _run(tree, 'status')  # a stat change: git status rewrites the index
    ok, line = remove(work, 'lane')
    assert ok, line
    _run(_tree(work, 'loose'), 'switch', '-q', '-c', 'moved')
    ok, line = remove(work, 'loose')
    assert not ok
    assert 'live session' in line, line


def test_an_approved_detached_tree_holding_untracked_work_is_discarded(work: Path) -> None:
    """dev-lab#1123: a detached tree has no branch for ``branchset --discard``; ``--approved`` is its door.

    PLANTED CONTROLS: unapproved it is refused naming this door; approved, a live process or a commit no ref holds
    still refuses.
    """
    tree = _tree(work, 'loose')
    (tree / 'later.txt').write_text('only here', encoding='utf-8')
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert not ok
    assert 'worktrees --remove loose --approved' in line, line
    session = Process(77, 1, 'C:/node/node.exe', 'node claude', 600.0, str(tree))
    ok, line = remove(work, 'loose', approved='drop it', census=lambda: (session,), quiet_s=0)
    assert (ok, 'pid 77' in line) == (False, True), line
    ok, line = remove(work, 'loose', approved='the user: drop loose', census=_idle, quiet_s=0)
    assert ok, line
    assert line.startswith('discarded'), line
    assert 'approved: "the user: drop loose"' in line, line
    assert not tree.exists()


def test_an_approved_detached_commit_no_ref_holds_is_refused_naming_salvage(work: Path) -> None:
    """PLANTED CONTROL: approval never discards a commit only the detached HEAD holds; salvage is named."""
    tree = _tree(work, 'loose')
    (tree / 'new.txt').write_text('committed detached', encoding='utf-8')
    _run(tree, 'add', 'new.txt')
    _run(tree, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'detached work')
    ok, line = remove(work, 'loose', approved='drop it', census=_idle, quiet_s=0)
    assert not ok
    assert '--salvage loose' in line, line
    assert tree.is_dir()


def test_the_approved_door_runs_through_the_cli(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _settle(work)
    (_tree(work, 'loose') / 'later.txt').write_text('only here', encoding='utf-8')
    assert main(['--root', str(work), '--remove', 'loose', '--approved', 'the user: drop it']) == 0
    assert 'discarded' in capsys.readouterr().out
    assert not _tree(work, 'loose').exists()


def _discard(work: Path, words: str) -> tuple[bool, str]:
    """The approved-discard door on ``loose``, as ``--discard loose --approved WORDS`` reaches it."""
    tree = _tree(work, 'loose')
    return discard_detached(work.resolve(), tree, 'loose', unheld_head(tree), words, census=_idle)


def _commit_detached(work: Path) -> tuple[Path, str]:
    """A commit only ``loose``'s detached HEAD holds: an old relock superseded by later ones."""
    tree = _tree(work, 'loose')
    (tree / 'uv.lock').write_text('relocked', encoding='utf-8')
    _run(tree, 'add', 'uv.lock')
    _run(tree, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'chore: relock')
    head = subprocess.run(
        [_GIT, 'rev-parse', 'HEAD'], cwd=tree, check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout
    return tree, head.strip()


def test_remove_names_the_approved_discard_door_beside_keeping(work: Path) -> None:
    """every-wall-teaches: the unreachable-commit refusal names how to keep it AND the user-words drop."""
    _commit_detached(work)
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert not ok
    assert '--salvage loose' in line, line
    assert '--discard loose --approved "<the user words>"' in line, line


def test_a_pr_heads_integration_repo_names_the_fold_not_salvage(work: Path) -> None:
    """``--salvage`` would publish a side head pr_heads forbids: the fold onto pr/<task>/integration is named."""
    (work / 'pyproject.toml').write_text(
        '[tool.dev_lab.integrator]\nintegration = "integrate/main"\npr_heads = "integration"\n', encoding='utf-8'
    )
    _commit_detached(work)
    ok, line = remove(work, 'loose', census=_idle, quiet_s=0)
    assert not ok
    assert '--salvage' not in line, line
    assert 'cherry-pick it onto pr/<task>/integration' in line, line
    assert '--discard loose --approved' in line, line


def test_an_approved_detached_unreachable_tree_is_discarded_and_recorded(work: Path) -> None:
    tree, head = _commit_detached(work)
    ok, line = _discard(work, 'the user: drop the old relock')
    assert ok, line
    assert not tree.exists()
    assert head[:12] in line, line
    assert 'approved: "the user: drop the old relock"' in line, line
    (log,) = (work / 'output' / 'logs').rglob('prune/*.log')
    record = json.loads(log.read_text(encoding='utf-8'))
    assert (record['sha'], record['subject'], record['files']) == (head, 'chore: relock', ['uv.lock'])
    assert record['approved'] == 'the user: drop the old relock'
    assert 'git gc' in record['recover']
    assert subprocess.run([_GIT, 'cat-file', '-e', head], cwd=work, check=False).returncode == 0


def test_a_detached_unreachable_tree_without_words_is_refused(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree, _ = _commit_detached(work)
    ok, line = _discard(work, '  ')
    assert not ok, line
    assert 'no user words' in line, line
    assert main(['--root', str(work), '--discard', 'loose']) == 1
    assert 'only a tree made by --scratch' in capsys.readouterr().out
    assert tree.is_dir()


def test_a_dirty_detached_unreachable_tree_is_refused_naming_commit(work: Path) -> None:
    tree, _ = _commit_detached(work)
    (tree / 'unsaved.txt').write_text('only here', encoding='utf-8')
    ok, line = _discard(work, 'drop it')
    assert not ok
    assert 'not unsaved work; commit it in the tree' in line, line
    assert tree.is_dir()


def test_the_approved_discard_runs_through_the_cli(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree, _ = _commit_detached(work)
    assert main(['--root', str(work), '--discard', 'loose', '--approved', 'the user: drop it']) == 0
    assert capsys.readouterr().out.startswith('discarded')
    assert not tree.exists()


def test_the_session_that_made_a_tree_removes_it_at_once_and_no_other_session_does(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2001: a session's own detached baseline tree waited out the hour's quiet, blocking verify meanwhile.

    PLANTED CONTROLS: the same fresh tree marked by another session, or by none, still waits for its quiet.
    """
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'this-session')
    sessionworktrees.mark(_tree(work, 'lane'), 'other-session')
    ok, line = remove(work, 'lane', census=_idle)
    assert not ok
    assert 're-run once it has been quiet 60 min' in line, line
    assert 'marked by session other-session' in line, line
    ok, line = remove(work, 'loose', census=_idle)
    assert not ok
    assert 'marked by no session' in line, line
    sessionworktrees.mark(_tree(work, 'loose'), 'this-session')
    ok, line = remove(work, 'loose', census=_idle)
    assert ok, line
    assert not _tree(work, 'loose').exists()
    assert _tree(work, 'lane').exists()
