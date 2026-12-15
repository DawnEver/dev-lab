"""The turn-end rows: a LAND holding a push is said, never demanded (#2030), and a lane is its creator's.

PUSH-WAITS-FOR-ITS-LAND refuses a push onto ``pr/<task>/integration`` while its open PR holds a LAND at origin's head;
the Stop reminder and the LEFTOVER census ask the SAME reader (:func:`dev_lab.dev.landwait.land_hold`) and say
:data:`dev_lab.dev.landwait.WAIT_LINE` instead of a push door. The census attributes a lane by its creator mark
(:data:`dev_lab.dev.sessionworktrees.SESSION_MARK`): five lanes of a concurrent session on another task were once
listed as the stopping session's because they moved in its window (2026-12-15).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from _forge_state import StateForge

from dev_lab.dev import landwait, sessionlanes, sessionworktrees, taskremind

_GIT = shutil.which('git') or 'git'
_BASE = 'integrate/main'
_TASK = 'pr/t/integration'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, '-c', 'user.email=t@t', '-c', 'user.name=t', *args],
        cwd=root, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


def _commit(root: Path, text: str) -> str:
    (root / 'a.txt').write_text(text, encoding='utf-8')
    _git(root, 'commit', '-q', '-am', text.strip())
    return _git(root, 'rev-parse', 'HEAD')


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone whose origin holds the trunk and ``pr/t/integration``, checked out on the task branch."""
    bare = tmp_path / 'forge.git'
    _git(tmp_path, 'init', '-q', '--bare', '-b', _BASE, str(bare))
    one = tmp_path / 'one'
    _git(tmp_path, 'init', '-q', '-b', _BASE, str(one))
    (one / 'a.txt').write_text('a\n', encoding='utf-8')
    _git(one, 'add', 'a.txt')
    _git(one, 'commit', '-q', '-m', 'base')
    _git(one, 'remote', 'add', 'origin', str(bare))
    _git(one, 'push', '-q', 'origin', _BASE)
    _git(one, 'switch', '-q', '-c', _TASK)
    _commit(one, 'task\n')
    _git(one, 'push', '-q', '-u', 'origin', _TASK)
    return one


def _forge_says(monkeypatch: pytest.MonkeyPatch, head: str, body: str) -> int:
    """The land-wait reader's forge: one open PR of the task branch whose thread says *body*."""
    forge = StateForge()
    number = forge.add_pull(_TASK, _BASE, sha=head)
    forge._comment(number, {'body': body})
    monkeypatch.setattr(landwait, 'client_for', lambda _root: forge)
    monkeypatch.setattr(landwait, 'load_policy', lambda _root: SimpleNamespace(integration=_BASE))
    return number


def test_a_land_at_origins_head_is_waited_for_not_pushed(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: the same unpushed commit with no LAND keeps the push demand."""
    head = _git(clone, 'rev-parse', 'HEAD')
    _commit(clone, 'more\n')
    number = _forge_says(monkeypatch, head, 'looks fine so far')
    said = taskremind.reminder(clone) or ''
    assert '1 unpushed commit(s)' in said
    assert 'git push' in said

    number = _forge_says(monkeypatch, head, f'LAND #{number} {head[:12]}')
    wait = landwait.WAIT_LINE.format(count=1, number=number, head=head[:12])
    assert taskremind.reminder(clone) == f'[task] {_TASK}: {wait}.'
    assert "1 commit(s) wait for #1's LAND at" in wait
    assert wait.endswith('push once it merges')


def test_the_leftover_census_says_the_same_wait_and_names_no_push(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = _git(clone, 'rev-parse', 'HEAD')
    _commit(clone, 'more\n')
    number = _forge_says(monkeypatch, head, f'LAND {head[:12]}')
    said = sessionlanes.leftovers(clone, since=0.0, own=clone)
    wait = landwait.WAIT_LINE.format(count=1, number=number, head=head[:12])
    assert said == [f'LEFTOVER: lane {clone.as_posix()} ({_TASK}) has {wait}']


def test_a_land_on_an_older_head_holds_nothing(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _forge_says(monkeypatch, _git(clone, 'rev-parse', 'HEAD'), f'LAND {"d" * 12}')
    _commit(clone, 'more\n')
    assert landwait.land_hold(clone, _TASK) is None


def test_an_unread_forge_keeps_the_push_demand(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(_root: Path) -> StateForge:
        msg = 'forge down'
        raise OSError(msg)

    monkeypatch.setattr(landwait, 'client_for', down)
    _commit(clone, 'more\n')
    assert 'git push' in (taskremind.reminder(clone) or '')


def _lane(main: Path, name: str, session: str) -> Path:
    tree = main.parent / name
    _git(main, 'worktree', 'add', '-q', '-b', f'pr/other/{name}', str(tree), _BASE)
    if session:
        sessionworktrees.mark(tree, session)
    (tree / 'a.txt').write_text('edited\n', encoding='utf-8')
    return tree


def test_a_lane_is_attributed_to_the_session_that_marked_it(clone: Path) -> None:
    """A lane another session made, or none did, is listed under its owner as not yours; its door is the owner's."""
    mine = _lane(clone, 'mine', 'session-a')
    theirs = _lane(clone, 'theirs', 'session-b')
    nobody = _lane(clone, 'nobody', '')
    said = {line.split(': lane ', 1)[1].split(' ', 1)[0]: line for line in sessionlanes.leftovers(
        clone, since=0.0, own=clone, session='session-a')}  # fmt: skip
    assert said[mine.as_posix()].startswith('LEFTOVER: lane ')
    assert 'lane owner only' not in said[mine.as_posix()]
    assert said[theirs.as_posix()].startswith('LEFTOVER (not yours: session session-b made it): lane ')
    assert 'Door: lane owner only: ' in said[theirs.as_posix()]
    assert said[nobody.as_posix()].startswith('LEFTOVER (not yours: no session made it): lane ')


def test_a_marked_lane_is_the_sessions_even_when_it_did_not_move_this_turn(clone: Path) -> None:
    """PLANTED CONTROL: with no mark the same unmoved lane is not listed at all."""
    mine = _lane(clone, 'mine', 'session-a')
    other = _lane(clone, 'other', 'session-b')
    said = sessionlanes.leftovers(clone, since=float('inf'), own=clone, session='session-a')
    assert any(mine.as_posix() in line and 'not yours' not in line for line in said)
    assert not any(other.as_posix() in line for line in said)
