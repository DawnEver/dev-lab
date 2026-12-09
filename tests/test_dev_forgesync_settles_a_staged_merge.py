"""A failed ``forge sync`` step aborts a merge that is only its own and names one holding work -- never "rerun" on it.

#1861 (a consumer, 2026-12-03): a sync step timed out, left ``MERGE_HEAD`` and a staged index, and SYNC-STEP-FAILED
said "rerun", which the next sync refuses on that same merge. Real temporary git repositories; the step failure is
a real ``subprocess.TimeoutExpired`` from the merge commit. PLANTED CONTROL: the same merge with a conflict, or a
hand edit after staging, is kept and named, never aborted.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair, commit
from _forge_fake import git_out, run_git

from dev_lab.dev import forgesync, syncsettle

REF = 'origin/integrate/main'


def _child(tmp_path: Path, theirs: str = 'i\n', ours: str | None = None) -> Path:
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'i.txt', theirs)
    run_git(work, 'checkout', '-q', '-B', 'feat/mine', 'origin/main')
    commit(work, 'i.txt' if ours else 'm.txt', ours or 'm\n')
    return work


def _merge_head(work: Path) -> bool:
    return (work / '.git' / 'MERGE_HEAD').exists()


_HOOKED = forgesync._hooked


def _commit_times_out(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """The real merge, then a merge commit that times out -- the step failing around a merge it staged."""
    if args[0] == 'commit':
        cmd = 'git commit'
        raise subprocess.TimeoutExpired(cmd, 30)
    return _HOOKED(root, *args)


def test_a_timed_out_merge_commit_aborts_the_merge_it_staged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _child(tmp_path)
    head = git_out(work, 'rev-parse', 'HEAD')
    monkeypatch.setattr(forgesync, '_hooked', _commit_times_out)
    assert forgesync.main([], cwd=work, fetch=lambda _root: None, door=lambda _root: ()) == 2
    cause, door, _details = capsys.readouterr().err.strip().splitlines()
    assert cause.startswith(f'{syncsettle.STEP_FAILED}: git merge {REF}')
    assert 'timed out' in cause
    assert 'was aborted' in cause
    assert door.endswith('then rerun forge sync')
    assert not _merge_head(work)
    assert git_out(work, 'status', '--porcelain', '--untracked-files=no') == ''
    assert git_out(work, 'rev-parse', 'HEAD') == head


def test_a_hand_edit_after_staging_is_kept_and_named_with_both_doors(tmp_path: Path) -> None:
    work = _child(tmp_path)
    run_git(work, 'merge', '--no-ff', '--no-commit', REF)
    (work / 'i.txt').write_text('edited by hand\n', encoding='utf-8')
    said = syncsettle.settle(forgesync._git, work, REF, 'timed out')
    assert _merge_head(work), 'work in the merge is never aborted'
    assert 'rerun' not in said
    assert REF in said
    assert 'edited after staging: i.txt' in said
    assert 'staged: i.txt' in said
    assert 'git add <paths>' in said
    assert 'merge-resolution line' in said
    assert 'git merge --abort' in said


def test_a_conflicted_merge_is_kept_and_its_files_named(tmp_path: Path) -> None:
    work = _child(tmp_path, theirs='theirs\n', ours='ours\n')
    git = shutil.which('git')
    assert git
    subprocess.run([git, 'merge', '--no-ff', '--no-commit', REF], cwd=work, capture_output=True, check=False)
    said = syncsettle.settle(forgesync._git, work, REF, 'timed out')
    assert _merge_head(work)
    assert 'conflicted: i.txt' in said
    assert 'rerun' not in said
    assert 'git merge --abort' in said


def test_an_unnamed_failure_over_a_pending_merge_never_says_rerun(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _child(tmp_path)

    def stalled(root: Path) -> None:
        run_git(root, 'merge', '--no-ff', '--no-commit', REF)
        (root / 'i.txt').write_text('edited by hand\n', encoding='utf-8')
        msg = 'git fetch origin timed out after 30 seconds'
        raise OSError(msg)

    assert forgesync.main([], cwd=work, fetch=stalled, door=lambda _root: ()) == 2
    err = capsys.readouterr().err
    assert err.startswith(f'{syncsettle.STEP_FAILED}: ')
    assert 'rerun' not in err
    assert 'git merge --abort' in err
    assert _merge_head(work)
