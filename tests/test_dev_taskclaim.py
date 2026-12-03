"""ONE-BRANCH-ONE-OWNER: the claim IS the branch, driven on REAL clones of a bare "forge" remote.

PLANTED CASES with their controls: a first claim pushes and is held by its session, a second claim of the same
branch is refused naming that holder; a takeover inside the declared window is refused naming the wait and allowed
after it; a branch held on THIS machine is taken in its own worktree after the local window, one held elsewhere
only after the longer remote window; the end-of-turn reminder fires on dirty or unpushed work and is silent when
clean and pushed.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_lab.dev import taskclaim, taskremind
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.labsession import holder

_GIT = shutil.which('git') or 'git'
_BASE = 'integrate/main'
_NATIVE = 'CODEX_THREAD_ID'  # the harness whose native id names the claiming session
_WINDOWS = taskclaim.Windows(local=timedelta(hours=2), remote=timedelta(hours=4))


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, '-c', 'user.email=t@t', '-c', 'user.name=t', *args],
        cwd=root, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


def _clone(forge: Path, path: Path) -> Path:
    _git(forge.parent, 'clone', '-q', str(forge), str(path))
    _git(path, 'config', 'user.email', 't@t')
    _git(path, 'config', 'user.name', 't')
    return path


@pytest.fixture
def forge(tmp_path: Path) -> Path:
    """A bare remote holding the integration branch with one commit."""
    bare = tmp_path / 'forge.git'
    _git(tmp_path, 'init', '-q', '--bare', '-b', _BASE, str(bare))
    seed = tmp_path / 'seed'
    _git(tmp_path, 'init', '-q', '-b', _BASE, str(seed))
    (seed / 'a.txt').write_text('a\n', encoding='utf-8')
    _git(seed, 'add', 'a.txt')
    _git(seed, 'commit', '-q', '-m', 'base')
    _git(seed, 'push', '-q', str(bare), _BASE)
    return bare


class _Opener:
    def __init__(self) -> None:
        self.opened: list[tuple[str, str, str]] = []

    def __call__(self, head: str, base: str, title: str) -> str:
        self.opened.append((head, base, title))
        return f'pr/{len(self.opened)}'


def _claim(root: Path, session: str, opener: _Opener | None = None) -> str:
    return taskclaim.start(root, 'demo', 'feat', base=_BASE, opener=opener or _Opener(), env={_NATIVE: session})


def _tip_time(forge: Path) -> datetime:
    stamp = _git(forge, 'log', '-1', '--format=%ct', 'refs/heads/pr/demo/feat')
    return datetime.fromtimestamp(int(stamp), UTC)


def _take(root: Path, now: datetime) -> str:
    return taskclaim.start(root, 'demo', 'feat', base=_BASE, opener=_Opener(), take=True, now=now, policy=_WINDOWS)


def test_a_claim_pushes_a_new_ref_held_by_its_session_and_opens_a_draft(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    opener = _Opener()
    said = _claim(one, 'session-one', opener)
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    assert _git(place, 'symbolic-ref', '--short', 'HEAD') == 'pr/demo/feat'
    assert place.as_posix() in said


def test_a_second_claim_is_refused_naming_the_holder(forge: Path, tmp_path: Path) -> None:
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    two = _clone(forge, tmp_path / 'two')
    opener = _Opener()
    with pytest.raises(TaskRefused, match=r'(?s)held by codex:session-one since .*--take demo/feat') as refused:
        _claim(two, 'session-two', opener)
    assert 'Door:' in str(refused.value)
    assert opener.opened == []  # CONTROL: the refused claim opened no PR and moved nothing
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'


def test_a_race_lost_at_the_push_is_refused_by_the_forge(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The existence check passes, then another session's ref lands: the forge refusing the push IS the claim."""
    two = _clone(forge, tmp_path / 'two')
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    monkeypatch.setattr(taskclaim, '_exists', lambda *_: False)
    with pytest.raises(TaskRefused, match='held by codex:session-one'):
        _claim(two, 'session-two')
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'


def test_a_remote_takeover_waits_the_remote_window(forge: Path, tmp_path: Path) -> None:
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    two = _clone(forge, tmp_path / 'two')
    tip = _tip_time(forge)
    with pytest.raises(TaskRefused, match=r'(?s)on another machine.*after 4:00:00.*1 h 0 min from now'):
        _take(two, tip + timedelta(hours=3))  # past the LOCAL window: still refused for a remote holder
    said = _take(two, tip + timedelta(hours=4, minutes=1))
    place = two / '.claude' / 'worktrees' / 'demo-feat'
    assert 'from codex:session-one' in said
    assert _git(place, 'rev-parse', 'HEAD') == _git(forge, 'rev-parse', 'refs/heads/pr/demo/feat')


def test_a_local_takeover_uses_the_holders_worktree_after_the_local_window(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    _claim(one, 'session-one')
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    (place / 'wip.txt').write_text('unpushed\n', encoding='utf-8')
    tip = _tip_time(forge)
    with pytest.raises(TaskRefused, match=r'(?s)on this machine.*1 h 0 min from now'):
        _take(one, tip + timedelta(hours=1))
    said = _take(one, tip + timedelta(hours=2, minutes=1))  # CONTROL: the remote window would still refuse
    assert place.as_posix() in said
    assert (place / 'wip.txt').is_file()  # its unpushed work is there for the taker


def test_take_of_an_unclaimed_branch_is_refused_with_the_claim_door(forge: Path, tmp_path: Path) -> None:
    with pytest.raises(TaskRefused, match=r'(?s)nothing to take over.*task start demo/feat'):
        _take(_clone(forge, tmp_path / 'one'), datetime.now(UTC))


def test_the_windows_are_declared_with_units_and_default_to_two_and_four_hours() -> None:
    assert taskclaim.windows({}) == taskclaim.Windows(timedelta(hours=2), timedelta(hours=4))
    declared = taskclaim.windows({'takeover_after': '30 min'})
    assert declared == taskclaim.Windows(timedelta(minutes=30), timedelta(hours=1))
    assert taskclaim.windows({'takeover_after': '1 h', 'remote_takeover_after': '1 d'}).remote == timedelta(days=1)
    with pytest.raises(ValueError, match='takeover_after'):
        taskclaim.windows({'takeover_after': '7200'})  # a bare number has no unit


def test_the_reminder_fires_on_dirty_and_unpushed_and_is_silent_when_pushed(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    _claim(one, 'session-one')
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    assert taskremind.reminder(place) is None  # CONTROL: clean and pushed
    assert taskremind.reminder(one) is None  # CONTROL: not a task branch
    (place / 'a.txt').write_text('changed\n', encoding='utf-8')
    said = taskremind.reminder(place)
    assert said is not None
    assert 'uncommitted changes' in said
    assert taskremind.REMINDER in said
    _git(place, 'commit', '-q', '-am', 'work')
    assert '1 unpushed commit(s)' in (taskremind.reminder(place) or '')
    _git(place, 'push', '-q', 'origin', 'pr/demo/feat')
    _git(place, 'fetch', '-q', 'origin')
    assert taskremind.reminder(place) is None


def test_the_stop_row_says_the_reminder_as_a_system_message_never_a_block(
    forge: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    one = _clone(forge, tmp_path / 'one')
    _git(one, 'switch', '-q', '-c', 'pr/demo/local')
    assert taskremind.reminder(one) is None  # zero commits beyond integration: nothing to publish
    (one / 'a.txt').write_text('local\n', encoding='utf-8')
    _git(one, 'commit', '-q', '-am', 'local')
    assert taskremind.main(['stop'], stdin=io.StringIO(json.dumps({'cwd': str(one)}))) == 0
    said = json.loads(capsys.readouterr().out)
    assert 'decision' not in said
    assert 'never been pushed' in said['systemMessage']
    assert 'netverb -- git push -u origin pr/demo/local' in said['systemMessage']


def test_a_claim_needs_an_open_task_and_a_slug_feature_target(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The task door refuses a task the ledger does not hold open; PLANTED CONTROL: an open one reaches the claim."""
    tasks = tmp_path / 'tasks'
    monkeypatch.setattr(taskclaim, 'ledger', lambda: tasks)
    one = _clone(forge, tmp_path / 'one')
    with pytest.raises(TaskRefused, match=r'(?s)no task demo .*Door: `/task open'):
        taskclaim.claim(one, 'demo/feat', take=False, opener=_Opener())
    with pytest.raises(TaskRefused, match='no <slug>/<feature>'):
        taskclaim.claim(one, 'demo', take=False, opener=_Opener())
    (tasks / 'demo').mkdir(parents=True)
    (tasks / 'demo' / 'TASK.md').write_text('---\nstatus: open\nauthority: a1\n---\n', encoding='utf-8')
    monkeypatch.setattr(taskclaim, 'integration', lambda _cwd: _BASE)
    opener = _Opener()
    assert 'claimed pr/demo/feat' in taskclaim.claim(one, 'demo/feat', take=False, opener=opener)
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]
