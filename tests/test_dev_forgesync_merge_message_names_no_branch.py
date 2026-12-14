"""``forge sync``'s merge commit names the ref it merged, never the branch it merged into.

The wall it closes: the sync committed with git's default message (``Merge ... into <current branch>``), and a
repository whose branch names carry a private marker refused that message at commit-msg -- a sync no seat could run.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git

from dev_lab.dev import forgesync


def test_the_sync_merge_message_names_only_the_merged_ref(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgesync, 'task_refusal', lambda _root: None)
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'checkout', '-q', '-B', 'pr/secret-task/feature', 'origin/main')
    assert forgesync.main([], cwd=work, fetch=lambda _root: None, door=lambda _root: ()) == 0
    subject = git_out(work, 'log', '-1', '--format=%s')
    assert subject == 'chore(merge): sync origin/integrate/main into this branch'
    assert 'secret-task' not in git_out(work, 'log', '-1', '--format=%B')
