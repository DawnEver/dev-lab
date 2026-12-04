"""D125 (e): a merge whose ``uv.lock`` alone conflicts is never refused; its candidate carries the lock relocked."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from _branch_repos import advance
from _forge_fake import git_out
from _forge_state import StateForge
from test_dev_forgeautosync import _LATER, POLICY, _lock_apart, _relocked, _synced, _world

from dev_lab.dev import forgecandidate
from dev_lab.dev.forgeautosync import SyncRefused
from dev_lab.dev.forgeintegration import tick
from dev_lab.dev.forgemerge import LOCK_ALONE, decide

_RELOCKED = _relocked()


def test_the_candidate_tree_holds_the_lock_relocked_with_integration_first(tmp_path: Path) -> None:
    work, _, _ = _world(tmp_path)
    head = _lock_apart(work)
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    tree = _RELOCKED(work, tip, head)
    assert git_out(work, 'cat-file', '-p', f'{tree}:uv.lock') == 'relocked'
    assert git_out(work, 'cat-file', '-p', f'{tree}:x.txt') == 'x'  # the head's change is in it
    assert git_out(work, 'worktree', 'list').count('\n') == 0  # its worktree is gone


def test_a_conflict_outside_the_lock_builds_no_candidate_tree(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same head with only the lock apart relocks (the test above)."""
    work, _, _ = _world(tmp_path)
    head = _lock_apart(work)
    advance(work, 'integrate/main', 'x.txt', 'integration\n')
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    with pytest.raises(SyncRefused, match=r'x.txt'):
        _RELOCKED(work, tip, head)


def test_the_decision_waits_on_a_lock_alone_and_never_names_it_a_conflict(tmp_path: Path) -> None:
    work, _, _ = _world(tmp_path)
    head = _lock_apart(work)
    found = decide(work, POLICY, branch='pr/x', number=1, head=head, statuses=(), reviewed=lambda *_: None)
    assert LOCK_ALONE.format(into='integrate/main') in found.missing
    assert not [wall for wall in found.missing if wall.startswith('a clean merge')]


def test_the_tick_publishes_the_relocked_candidate_of_a_lock_conflicted_pr(tmp_path: Path) -> None:
    work, _, _ = _world(tmp_path)
    head = _lock_apart(work)
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    tick(work, forge, dataclasses.replace(POLICY), fetch_pull=lambda _r, _m, _n: head, host='h1',
         clock=lambda _c: _LATER, sync=_synced(), relocked=_RELOCKED)  # fmt: skip
    sha = git_out(tmp_path / 'origin.git', 'rev-parse', forgecandidate.ref(number))
    assert git_out(work, 'show', f'{sha}:uv.lock') == 'relocked'
    assert git_out(work, 'rev-parse', f'{sha}^2') == head
