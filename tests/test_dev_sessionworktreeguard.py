"""SESSION-WORKTREE-CAP at the raw git verbs (user ruling 2026-12-10): count, warn, and own every worktree."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import livesession, reclaim, scratchtree, sessionworktreeguard, sessionworktrees
from dev_lab.dev.sessionworktreeguard import judge, marked

NULL = '0' * 40
_GIT = shutil.which('git') or 'git'


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=True,
        timeout=60,
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    work = tmp_path / 'repo'
    work.mkdir()
    _git(work, 'init', '-q', '-b', 'main')
    _git(work, '-c', 'core.hooksPath=/dev/null', 'commit', '-q', '--allow-empty', '-m', 'seed')
    _git(work, 'config', 'core.hooksPath', str(tmp_path / 'no-hooks'))
    monkeypatch.setattr(sessionworktrees, 'declared_cap', lambda: 4)
    monkeypatch.setattr(sessionworktrees, 'live', lambda session: session != 'gone')
    return work


def _add(repo: Path, name: str, session: str) -> Path:
    tree = repo / '.claude' / 'worktrees' / name
    _git(repo, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    sessionworktrees.mark(tree, session)
    return tree


def _payload(command: str, cwd: Path, session: str = 'sess-a') -> dict[str, object]:
    return {'tool_input': {'command': command}, 'cwd': str(cwd), 'session_id': session}


def test_a_raw_add_past_the_cap_is_refused_naming_cap_trees_and_door(repo: Path) -> None:
    for name in ('one', 'two', 'three', 'four'):
        _add(repo, name, 'sess-a')
    said = judge(_payload('git worktree add --detach .claude/worktrees/five HEAD', repo))
    assert said is not None
    assert 'session_worktrees = 4' in said
    assert 'one, two, three, four' in said or all(name in said for name in ('one', 'two', 'three', 'four'))
    assert '-m dev_lab.dev.worktrees --remove' in said
    # through -C from elsewhere, and from inside a linked tree, the same checkout is counted
    assert judge(_payload(f'git -C {repo.as_posix()} worktree add x HEAD', repo.parent)) is not None
    assert judge(_payload('git worktree add ../y HEAD', repo / '.claude' / 'worktrees' / 'one')) is not None


def test_an_add_below_the_cap_or_by_another_session_is_admitted(repo: Path) -> None:
    for name in ('one', 'two', 'three'):
        _add(repo, name, 'sess-a')
    assert judge(_payload('git worktree add --detach .claude/worktrees/four HEAD', repo)) is None
    _add(repo, 'four', 'sess-a')
    assert judge(_payload('git worktree add --detach .claude/worktrees/five HEAD', repo, 'sess-b')) is None
    assert judge(_payload('git worktree list --porcelain', repo)) is None


def test_removing_a_tree_another_live_session_marked_is_refused_naming_the_owner(repo: Path) -> None:
    _add(repo, 'theirs', 'sess-b')
    _add(repo, 'mine', 'sess-a')
    _add(repo, 'orphaned', 'gone')
    said = judge(_payload('git worktree remove --force .claude/worktrees/theirs', repo))
    assert said is not None
    assert 'sess-b' in said
    assert 'ask that session' in said
    assert judge(_payload('git worktree remove .claude/worktrees/mine', repo)) is None
    assert judge(_payload('git worktree remove .claude/worktrees/orphaned', repo)) is None, 'a gone owner frees it'


def test_the_removal_doors_keep_a_live_foreign_tree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    theirs = _add(repo, 'theirs', 'sess-b')
    monkeypatch.setattr(sessionworktrees, 'me', lambda: 'sess-a')
    said = livesession.live_session(theirs, 0)
    assert said.startswith(livesession.LIVE_SESSION)
    assert 'sess-b' in said
    assert 'sess-b' in reclaim.removed_approved(repo, theirs, quiet_s=0)
    assert theirs.is_dir()
    monkeypatch.setattr(sessionworktrees, 'me', lambda: 'sess-b')
    assert livesession.live_session(theirs, 0) == '', 'its owner removes it'


def test_scratch_discard_refuses_a_live_foreign_tree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessionworktrees, 'me', lambda: 'sess-a')
    tree = _add(repo, 'probe', 'sess-b')
    said = scratchtree.discard(repo, 'probe', occupied=lambda _: False)
    assert said.startswith('refused'), said
    assert tree.is_dir()


def test_post_checkout_marks_a_new_tree_and_warns_from_half_the_cap(repo: Path) -> None:
    first = repo / '.claude' / 'worktrees' / 'first'
    _git(repo, 'worktree', 'add', '-q', '--detach', str(first), 'HEAD')
    assert marked(first, NULL, 'sess-a') is None, 'one of four: below the warning'
    assert sessionworktrees.owner(first) == 'sess-a'
    second = repo / '.claude' / 'worktrees' / 'second'
    _git(repo, 'worktree', 'add', '-q', '--detach', str(second), 'HEAD')
    said = marked(second, NULL, 'sess-a')
    assert said is not None
    assert said.startswith('2 of 4 worktrees held by this session: ')
    assert 'land and remove one: ' in said
    assert marked(second, NULL, 'sess-b') is None, 'a marked tree keeps its owner'
    assert sessionworktrees.owner(second) == 'sess-a'
    assert marked(repo, NULL, 'sess-a') is None, 'the main checkout is no session'
    assert sessionworktrees.owner(repo) == ''


def test_a_branch_switch_marks_nothing(repo: Path) -> None:
    tree = repo / '.claude' / 'worktrees' / 'old'
    _git(repo, 'worktree', 'add', '-q', '--detach', str(tree), 'HEAD')
    head = _git(repo, 'rev-parse', 'HEAD').strip()
    assert marked(tree, head, 'sess-a') is None
    assert sessionworktrees.owner(tree) == ''


def test_the_warning_is_half_the_cap_and_at_least_one() -> None:
    assert sessionworktrees.warn_at(10) == 5
    assert sessionworktrees.warn_at(1) == 1


def test_admit_exits_one_with_the_refusal(repo: Path) -> None:
    _add(repo, 'theirs', 'sess-b')
    payload = json.dumps(_payload('git worktree remove .claude/worktrees/theirs', repo)).encode()
    out = io.BytesIO()
    assert sessionworktreeguard.main(['--admit'], stdin=io.BytesIO(payload), stdout=out) == 1
    assert b'sess-b' in out.getvalue()


def test_the_stop_line_counts_this_sessions_trees(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessionworktrees, 'me', lambda: 'sess-a')
    assert sessionworktrees.stop_line(repo) is None
    _add(repo, 'one', 'sess-a')
    assert sessionworktrees.stop_line(repo) == '1 of 4 worktrees held by this session: one'
