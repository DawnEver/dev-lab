"""D125 (d): a merge whose ``uv.lock`` alone conflicts is relocked, never refused as a conflict.

``forgeautosync.relocked_tree`` builds ``merge(tip, head)`` with integration first and its lock relocked through
the dependency door; the merge decision WAITS on an ephemeral head (auto-sync relocks it the same way) and keeps
the conflict wall, with its ``forge sync`` door, on a head auto-sync never touches.
"""

from __future__ import annotations

import functools
from pathlib import Path

import pytest
from _branch_repos import advance
from _forge_fake import git_out
from test_dev_forgeautosync import POLICY, _door, _fresh, _lock_apart, _world

from dev_lab.dev import forgeautosync
from dev_lab.dev.forgeautosync import SyncRefused
from dev_lab.dev.forgemerge import LOCK_ALONE, decide

_SEAMS: dict[str, object] = {'resolve': _fresh, 'upgrade': _door}
_RELOCKED = functools.partial(forgeautosync.relocked_tree, **_SEAMS)


def test_the_relocked_tree_holds_the_lock_relocked_with_the_heads_change(tmp_path: Path) -> None:
    work, _, _ = _world(tmp_path)
    head = _lock_apart(work)
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    tree = _RELOCKED(work, tip, head)
    assert git_out(work, 'cat-file', '-p', f'{tree}:uv.lock') == 'relocked'
    assert git_out(work, 'cat-file', '-p', f'{tree}:x.txt') == 'x'  # the head's change is in it
    assert git_out(work, 'worktree', 'list').count('\n') == 0  # its worktree is gone


def test_a_conflict_outside_the_lock_builds_no_relocked_tree(tmp_path: Path) -> None:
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


def test_a_lock_alone_on_a_head_auto_sync_never_touches_keeps_its_sync_door(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same conflict on a ``pr/*`` head waits (the test above)."""
    work, _, _ = _world(tmp_path, 'feat/x')
    head = _lock_apart(work, 'feat/x')
    found = decide(work, POLICY, branch='feat/x', number=1, head=head, statuses=(), reviewed=lambda *_: None)
    assert LOCK_ALONE.format(into='integrate/main') not in found.missing
    assert [wall for wall in found.missing if wall.startswith('a clean merge') and 'forge sync' in wall]
