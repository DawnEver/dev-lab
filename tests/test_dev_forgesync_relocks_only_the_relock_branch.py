"""``forge sync`` on a child merges and never relocks; the relock is the relock branch's door alone.

Measured on a consumer, 2026-11-30: ``forge pr ready`` named ``forge sync``, and the sync committed a lock-only
relock on top of seven heads that already carried their verdict -- seven locks, each different from the one the
integration relock landed, conflicting pairwise at train time. A child takes integration's lock by merging
integration; :data:`dev_lab.dev.relock.BRANCH` is the one branch a sync relocks.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair, commit
from _forge_fake import git_out, run_git

from dev_lab.dev import forgesync
from dev_lab.dev.relock import BRANCH


def _on(tmp_path: Path, branch: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A clone on *branch*, one integration landing behind, holding a lock; the session is bound to a task."""
    monkeypatch.setattr(forgesync, 'task_refusal', lambda _root: None)
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'checkout', '-q', '-B', branch, 'origin/main')
    commit(work, 'uv.lock', 'dev-lab @ old\n')
    return work


def _sync(work: Path, asked: list[Path]) -> int:
    def door(root: Path) -> tuple[str, ...]:
        asked.append(root)
        (root / 'uv.lock').write_text('dev-lab @ new\n', encoding='utf-8')
        return ('dev-lab',)

    return forgesync.main([], cwd=work, fetch=lambda _root: None, door=door)


def test_a_sync_on_a_child_merges_integration_and_commits_no_relock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _on(tmp_path, 'pr/task/feature', monkeypatch)
    before = git_out(work, 'rev-parse', 'HEAD')
    asked: list[Path] = []
    assert _sync(work, asked) == 0
    assert asked == [], 'the dependency door is never opened on a child'
    assert git_out(work, 'rev-parse', 'HEAD^1') == before, 'ONE commit landed: the merge'
    assert git_out(work, 'rev-parse', 'HEAD^2') == git_out(work, 'rev-parse', 'origin/integrate/main')
    assert forgesync.RELOCK_TITLE not in git_out(work, 'log', '--format=%s', f'{before}..HEAD')
    assert (work / 'uv.lock').read_text(encoding='utf-8') == 'dev-lab @ old\n'
    assert git_out(work, 'status', '--porcelain') == ''
    assert 'relock' not in capsys.readouterr().out
    assert _sync(work, asked) == 0
    assert 'up to date; nothing to merge' in capsys.readouterr().out
    assert asked == []


def test_a_sync_on_the_relock_branch_still_relocks_and_commits_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """THE INTEGRATION RELOCK DOOR: the same sync, on :data:`BRANCH`, merges and then relocks in one commit."""
    work = _on(tmp_path, BRANCH, monkeypatch)
    planted = partial(forgesync.relock, render=lambda _root: (), data=lambda _root: ())
    monkeypatch.setattr(forgesync, 'relock', planted)
    asked: list[Path] = []
    assert _sync(work, asked) == 0
    assert asked == [work]
    assert git_out(work, 'log', '-1', '--format=%s') == forgesync.RELOCK_TITLE
    assert git_out(work, 'show', '--name-only', '--format=', 'HEAD').splitlines() == ['uv.lock']
    assert git_out(work, 'show', 'HEAD:uv.lock') == 'dev-lab @ new'
    assert 'relocked dev-lab' in capsys.readouterr().out
