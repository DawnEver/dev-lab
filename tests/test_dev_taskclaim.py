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

from dev_lab.dev import native_session, netverb, task, taskclaim, taskledger, taskremind
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.hook_install import PROTECTED, hook_installation
from dev_lab.dev.labsession import ORIGIN_HOST, holder
from dev_lab.dev.nativelane import KEY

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


@pytest.fixture(autouse=True)
def _no_landing_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reads of origin after a push keep their count; only their waits are dropped here."""
    monkeypatch.setattr(taskclaim, '_LANDING', tuple(0.0 for _ in taskclaim._LANDING))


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


def test_a_new_claim_wires_the_target_worktree_before_opening_its_draft(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    (one / 'pyproject.toml').write_text(
        '[[tool.dev_lab.hooks.pre-push]]\nid = "admission"\nrun = ["python", "-m", "example"]\n',
        encoding='utf-8',
    )
    _git(one, 'add', 'pyproject.toml')
    _git(one, 'commit', '-q', '-m', 'declare hooks')
    _git(one, 'push', '-q', 'origin', _BASE)
    place = one / '.claude' / 'worktrees' / 'demo-feat'

    class CheckedOpener(_Opener):
        def __call__(self, head: str, base: str, title: str) -> str:
            report = hook_installation(place)
            assert report.verdict == PROTECTED
            assert (report.hooks_dir / 'pre-push').is_file()
            assert not (place / '.venv').exists()
            return super().__call__(head, base, title)

    opener = CheckedOpener()
    _claim(one, 'session-one', opener)
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]


def test_a_source_only_claim_declares_native_opt_out_before_post_checkout(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    hook = one / '.git' / 'hooks' / 'post-checkout'
    hook.write_text(
        f'#!/bin/sh\ngit config --type=bool --get {KEY} > native-setting.txt\n', encoding='utf-8', newline='\n'
    )
    hook.chmod(0o755)
    opener = _Opener()
    taskclaim.start(one, 'demo', 'feat', base=_BASE, opener=opener, source_only=True, env={_NATIVE: 'session-one'})
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    assert (place / 'native-setting.txt').read_text(encoding='utf-8').strip() == 'false'
    assert _git(place, 'config', '--worktree', '--type=bool', '--get', KEY) == 'false'
    names = _git(one, 'config', '--local', '--list')
    assert KEY.lower() not in names
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]
    resumed = taskclaim.start(
        one, 'demo', 'feat', base=_BASE, opener=opener, source_only=True, env={_NATIVE: 'session-one'}
    )
    assert 'resumed pr/demo/feat' in resumed


def test_source_only_resume_refuses_a_build_enabled_worktree(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    opener = _Opener()
    _claim(one, 'session-one', opener)
    with pytest.raises(TaskRefused, match='already has a build-enabled worktree'):
        taskclaim.start(one, 'demo', 'feat', base=_BASE, opener=opener, source_only=True, env={_NATIVE: 'session-one'})
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]
    assert 'resumed pr/demo/feat' in _claim(one, 'session-one', opener)


def test_a_second_claim_is_refused_naming_the_holder(forge: Path, tmp_path: Path) -> None:
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    two = _clone(forge, tmp_path / 'two')
    opener = _Opener()
    with pytest.raises(TaskRefused, match=r'(?s)held by codex:session-one since .*--take demo/feat') as refused:
        _claim(two, 'session-two', opener)
    assert 'Door:' in str(refused.value)
    assert opener.opened == []  # CONTROL: the refused claim opened no PR and moved nothing
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'


def _race(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pre-claim read sees no feature ref (another session's lands just after it); later reads see it."""
    real = taskclaim._tips

    def before_the_race(root: Path, phase: str, *branches: str) -> dict[str, str]:
        tips = real(root, phase, *branches)
        return tips | {'pr/demo/feat': ''} if _BASE in branches else tips

    monkeypatch.setattr(taskclaim, '_tips', before_the_race)


def test_a_race_lost_at_the_push_is_refused_by_the_forge(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The existence check passes, then another session's ref lands: the forge refusing the push IS the claim."""
    two = _clone(forge, tmp_path / 'two')
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    _race(monkeypatch)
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
    assert 'git merge pr/demo/local' in said['systemMessage']
    assert 'netverb -- git push origin pr/demo/integration' in said['systemMessage']
    assert 'origin pr/demo/local' not in said['systemMessage'], 'D103: a feature head is folded, never pushed'


def test_the_reminder_pushes_only_the_tasks_integration_branch(forge: Path, tmp_path: Path) -> None:
    """D103: the integration branch itself is the one head its door pushes (the control of the fold above)."""
    one = _clone(forge, tmp_path / 'one')
    _git(one, 'switch', '-q', '-c', 'pr/demo/integration')
    (one / 'a.txt').write_text('local\n', encoding='utf-8')
    _git(one, 'commit', '-q', '-am', 'local')
    said = taskremind.reminder(one) or ''
    assert 'netverb -- git push -u origin pr/demo/integration' in said
    assert 'git merge' not in said


def test_a_stalled_git_skips_the_reminder_with_one_line_never_stalling_the_stop_row(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A slow object store timed ``git`` out after 30 s in the Stop hook; the branch now comes from HEAD."""
    one = _clone(forge, tmp_path / 'one')
    _git(one, 'switch', '-q', '-c', 'pr/demo/local')
    calls: list[list[str]] = []

    def stalled(cmd: list[str], **kwargs: object) -> object:
        calls.append(cmd)
        raise subprocess.TimeoutExpired(cmd, float(kwargs['timeout']))  # type: ignore[arg-type]

    monkeypatch.setattr(taskremind._door, 'run', stalled)
    assert taskremind.main(['stop'], stdin=io.StringIO(json.dumps({'cwd': str(one / 'sub')}))) == 0
    said = json.loads(capsys.readouterr().out)['systemMessage']
    assert said.startswith('[task] reminder skipped: `status --porcelain` took over')
    assert 'symbolic-ref' not in ' '.join(calls[0])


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
    assert 'claimed pr/demo/integration' in taskclaim.claim(one, 'demo/integration', take=False, opener=opener)
    assert opener.opened == [('pr/demo/integration', _BASE, 'demo: integration')]


_AS_ITSELF = """#!/bin/sh
# PUBLISH-IS-THE-LOCAL-REF in miniature: a ref is pushed from the local branch of its name, from any checkout.
while read local sha remote old; do
  if [ "$local" != "$remote" ]; then
    echo "REFUSED: GATE: $remote is published only from the local branch of its name, not $local" >&2
    exit 1
  fi
done
"""

#: A native repo's pre-push in miniature (dev-lab #1472): a checkout with no venv of its own is refused.
_OWN_ENV = """#!/bin/sh
top=$(git rev-parse --show-toplevel)
if [ ! -d "$top/.venvs" ] && [ "$(git rev-parse --git-dir)" != "$(git rev-parse --git-common-dir)" ]; then
  echo "[githooks] pre-push: refused -- $top has no venv of its own that imports dev_lab. Bootstrap it" >&2
  exit 1
fi
"""

#: The bootstrap post-checkout starts in a fresh worktree: it writes untracked build output into the directory.
_BOOTSTRAPS = """#!/bin/sh
mkdir -p "$(git rev-parse --show-toplevel)/.venvs/half-built" "$(git rev-parse --show-toplevel)/target"
"""


def _gate(clone: Path, script: str = _AS_ITSELF, stage: str = 'pre-push') -> None:
    hook = clone / '.git' / 'hooks' / stage
    hook.write_text(script, encoding='utf-8', newline='\n')
    hook.chmod(0o755)


def _nothing_made(clone: Path, forge: Path) -> None:
    assert not _git(forge, 'for-each-ref', 'refs/heads/pr/')
    assert not _git(clone, 'for-each-ref', 'refs/heads/pr/', 'refs/remotes/origin/pr/')
    assert not (clone / '.claude' / 'worktrees' / 'demo-feat').exists()
    assert 'demo-feat' not in _git(clone, 'worktree', 'list', '--porcelain')


def test_the_claim_is_pushed_as_the_local_branch_of_its_name(forge: Path, tmp_path: Path) -> None:
    """v1 #705/#2387: the family gates refuse a bare-sha push from the integration checkout; the claim passes them."""
    one = _clone(forge, tmp_path / 'one')
    _gate(one)
    opener = _Opener()
    assert 'claimed pr/demo/feat' in _claim(one, 'session-one', opener)
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'
    assert _git(one, 'rev-parse', 'refs/remotes/origin/pr/demo/feat') == _git(forge, 'rev-parse', 'pr/demo/feat')
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]


def test_the_claim_push_hands_its_interpreter_to_the_hooks(forge: Path, tmp_path: Path) -> None:
    """v1 #2376: the pre-push borrowed a 3.13 interpreter though `task start` ran on a fitting 3.14 one."""
    one = _clone(forge, tmp_path / 'one')
    _gate(one, '#!/bin/sh\n[ -n "$LAB_PYTHON" ] || { echo "REFUSED: no LAB_PYTHON" >&2; exit 1; }\ncat >/dev/null\n')
    assert 'claimed pr/demo/feat' in _claim(one, 'session-one')


def test_a_push_a_gate_refuses_says_the_gate_and_leaves_nothing(forge: Path, tmp_path: Path) -> None:
    """The refusal carries the push's own words and the door, never a raw git fatal or a false 'held by'."""
    one = _clone(forge, tmp_path / 'one')
    _gate(one, '#!/bin/sh\necho "REFUSED: SOME-GATE: the reason it gives" >&2\nexit 1\n')
    opener = _Opener()
    with pytest.raises(TaskRefused) as refused:
        _claim(one, 'session-one', opener)
    said = str(refused.value)
    assert 'SOME-GATE: the reason it gives' in said
    assert 'Door:' in said
    assert 'held by' not in said
    assert 'fatal' not in said
    assert opener.opened == []
    _nothing_made(one, forge)


def test_a_native_repo_claims_from_the_running_checkout_and_makes_the_worktree_after(
    forge: Path, tmp_path: Path
) -> None:
    """dev-lab #1472: a fresh linked worktree lacks its own venv, so its pre-push refuses; the claim never asks it."""
    one = _clone(forge, tmp_path / 'one')
    _gate(one, _OWN_ENV)
    _gate(one, _BOOTSTRAPS, 'post-checkout')
    opener = _Opener()
    said = _claim(one, 'session-one', opener)
    assert 'claimed pr/demo/feat' in said
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    assert _git(place, 'symbolic-ref', 'HEAD') == 'refs/heads/pr/demo/feat'
    assert _git(place, 'rev-parse', '--abbrev-ref', '@{u}') == 'origin/pr/demo/feat'
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]


def test_a_refused_claim_leaves_no_directory_though_a_bootstrap_would_write_into_one(
    forge: Path, tmp_path: Path
) -> None:
    """dev-lab #1472: the worktree is made only after the claim landed, so a refusal leaves no orphan directory."""
    one = _clone(forge, tmp_path / 'one')
    _gate(one, '#!/bin/sh\necho "[githooks] pre-push: refused -- the hook says why" >&2\nexit 1\n')
    _gate(one, _BOOTSTRAPS, 'post-checkout')
    with pytest.raises(TaskRefused) as refused:
        _claim(one, 'session-one')
    assert 'the hook says why' in str(refused.value)
    _nothing_made(one, forge)
    assert not (one / '.claude' / 'worktrees').exists()
    _gate(one, '#!/bin/sh\nexit 0\n')  # CONTROL: once the gate passes, the next claim is not refused a stale path
    assert 'claimed pr/demo/feat' in _claim(one, 'session-one')


def test_an_orphan_directory_at_the_place_is_refused_naming_the_reap_door(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    (one / '.claude' / 'worktrees' / 'demo-feat' / 'target').mkdir(parents=True)
    with pytest.raises(TaskRefused, match='worktrees --reap-orphans'):
        _claim(one, 'session-one')
    assert not _git(forge, 'for-each-ref', 'refs/heads/pr/')
    assert not _git(one, 'for-each-ref', 'refs/heads/pr/')


def test_a_push_origin_never_shows_is_refused_after_bounded_reads(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1441: a push that exits zero but whose ref origin does not show (lag, a mirror) is read again, then refused."""
    one = _clone(forge, tmp_path / 'one')
    reads: list[str] = []
    monkeypatch.setattr(taskclaim, '_LANDING', (0.0, 0.0, 0.0))
    monkeypatch.setattr(taskclaim, '_origin_tip', lambda _root, branch: reads.append(branch) or '')
    opener = _Opener()
    with pytest.raises(TaskRefused, match=r'(?s)origin does not show pr/demo/feat.*3 reads.*Door:'):
        _claim(one, 'session-one', opener)
    assert len(reads) == 3
    assert opener.opened == []
    assert not _git(one, 'for-each-ref', 'refs/heads/pr/')
    assert not (one / '.claude' / 'worktrees' / 'demo-feat').exists()


def test_a_lagging_push_is_accepted_once_origin_shows_it(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = _clone(forge, tmp_path / 'one')
    real = taskclaim._origin_tip
    reads: list[str] = []

    def lagging(root: Path, branch: str) -> str:
        reads.append(branch)
        return real(root, branch) if len(reads) > 1 else ''

    monkeypatch.setattr(taskclaim, '_LANDING', (0.0, 0.0, 0.0))
    monkeypatch.setattr(taskclaim, '_origin_tip', lagging)
    assert 'claimed pr/demo/feat' in _claim(one, 'session-one')
    assert len(reads) == 2


def test_a_failed_draft_leaves_a_complete_claim_and_names_the_draft_door(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')

    def broken(_head: str, _base: str, _title: str) -> str:
        msg = 'forge said 502'
        raise OSError(msg)

    with pytest.raises(TaskRefused, match=r'(?s)forge said 502.*Door: .*forge pr create --head pr/demo/feat'):
        taskclaim.start(one, 'demo', 'feat', base=_BASE, opener=broken, env={_NATIVE: 'session-one'})
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    assert _git(place, 'rev-parse', '--abbrev-ref', '@{upstream}') == 'origin/pr/demo/feat'
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'


def test_the_holding_session_takes_its_own_claim_at_once_from_any_checkout(forge: Path, tmp_path: Path) -> None:
    """v1 #2388: a claim whose worktree is not here is still the asking session's own: no window applies to it."""
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    two = _clone(forge, tmp_path / 'two')
    tip = _tip_time(forge)
    own = taskclaim.start(
        two, 'demo', 'feat', base=_BASE, opener=_Opener(), take=True, now=tip, policy=_WINDOWS,
        env={_NATIVE: 'session-one'},
    )  # fmt: skip
    assert 'resumed pr/demo/feat' in own
    three = _clone(forge, tmp_path / 'three')
    with pytest.raises(TaskRefused, match='on another machine'):  # CONTROL: another session still waits
        taskclaim.start(
            three, 'demo', 'feat', base=_BASE, opener=_Opener(), take=True, now=tip, policy=_WINDOWS,
            env={_NATIVE: 'session-two'},
        )  # fmt: skip


def _open_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, task: str = 'status: open') -> None:
    tasks = tmp_path / 'tasks'
    (tasks / 'demo').mkdir(parents=True)
    (tasks / 'demo' / 'TASK.md').write_text(f'---\n{task}\nauthority: a1\n---\n', encoding='utf-8')
    monkeypatch.setattr(taskclaim, 'ledger', lambda: tasks)
    monkeypatch.setattr(taskclaim, 'integration', lambda _cwd: _BASE)


def _no_forge(_cwd: Path) -> object:
    msg = 'a dry run reached the PR API'
    raise AssertionError(msg)


def test_source_only_is_not_silently_ignored_by_other_task_verbs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from dev_lab.dev import task  # noqa: PLC0415

    monkeypatch.setattr(task, '_run', lambda *_: '')
    monkeypatch.setattr(task, '_warn_ahead', lambda: None)
    with pytest.raises(SystemExit) as refused:
        task.main(['list', '--source-only'], cwd=tmp_path)
    assert refused.value.code == 2
    assert '--source-only' in capsys.readouterr().err


def test_a_dry_run_start_validates_and_makes_no_branch_worktree_ref_or_pr(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 #2387: `task start --dry-run` published a claim; PLANTED CONTROL: the same start without it does publish."""
    _open_ledger(tmp_path, monkeypatch)
    monkeypatch.setattr(taskclaim, 'client_for', _no_forge)
    one = _clone(forge, tmp_path / 'one')
    assert task.main(['start', 'demo/integration', '--dry-run'], cwd=one) == 0
    out = capsys.readouterr().out
    assert 'dry-run, nothing written' in out
    assert 'would claim pr/demo/integration' in out
    _nothing_made(one, forge)
    opener = _Opener()
    assert 'claimed pr/demo/integration' in taskclaim.claim(one, 'demo/integration', take=False, opener=opener)
    assert _git(forge, 'for-each-ref', 'refs/heads/pr/')


def test_a_dry_run_start_still_refuses_what_the_claim_would_refuse(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A claimed branch, a local branch of the name and an umbrella feature outside its prefixes are each refused."""
    _open_ledger(tmp_path, monkeypatch, 'status: open\numbrella: true\numbrella_features: ["frozen-", "integration"]')
    one = _clone(forge, tmp_path / 'one')
    with pytest.raises(TaskRefused, match='umbrella task'):
        taskclaim.claim(one, 'demo/feat', take=False, dry_run=True)
    assert 'would claim pr/demo/integration' in taskclaim.claim(one, 'demo/integration', take=False, dry_run=True)
    _git(one, 'checkout', '-q', '-b', 'pr/demo/integration')
    _git(one, 'commit', '-q', '--allow-empty', '-m', 'unlanded')  # work the integration branch lacks
    _git(one, 'checkout', '-q', _BASE)
    with pytest.raises(TaskRefused, match='local branch'):
        taskclaim.claim(one, 'demo/integration', take=False, dry_run=True)
    _git(one, 'push', '-q', 'origin', 'pr/demo/integration')
    _git(one, 'branch', '-q', '-D', 'pr/demo/integration')
    with pytest.raises(TaskRefused, match='already on origin'):
        taskclaim.claim(one, 'demo/integration', take=False, dry_run=True)


def test_a_dry_run_takeover_fetches_and_checks_out_nothing(forge: Path, tmp_path: Path) -> None:
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    two = _clone(forge, tmp_path / 'two')
    before = _git(two, 'for-each-ref')
    said = taskclaim.planned(two, 'demo', 'feat', base=_BASE, take=True, now=_tip_time(forge) + timedelta(hours=5),
                             policy=_WINDOWS)  # fmt: skip
    assert 'would take over pr/demo/feat' in said
    assert _git(two, 'for-each-ref') == before
    assert not (two / '.claude' / 'worktrees' / 'demo-feat').exists()


def _landed_but_timed_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """v1 #2544: the push LANDS on origin, yet its caller sees a timeout (a slow forge, an outer bound)."""
    real = taskclaim._push

    def slow(place: Path, branch: str) -> tuple[int, str]:
        real(place, branch)
        return 124, 'git push timed out after 120 s'

    monkeypatch.setattr(taskclaim, '_push', slow)


def test_a_timed_out_push_that_landed_keeps_the_claim(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = _clone(forge, tmp_path / 'one')
    _landed_but_timed_out(monkeypatch)
    opener = _Opener()
    assert 'claimed pr/demo/feat' in _claim(one, 'session-one', opener)
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    assert _git(place, 'rev-parse', '--abbrev-ref', '@{upstream}') == 'origin/pr/demo/feat'
    assert _git(place, 'rev-parse', 'HEAD') == _git(forge, 'rev-parse', 'pr/demo/feat')
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]


def test_a_timed_out_push_whose_ref_another_holds_is_a_race_and_leaves_nothing(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    two = _clone(forge, tmp_path / 'two')
    _claim(_clone(forge, tmp_path / 'one'), 'session-one')
    _race(monkeypatch)
    monkeypatch.setattr(taskclaim, '_push', lambda *_: (124, 'git push timed out after 120 s'))
    with pytest.raises(TaskRefused, match='held by codex:session-one'):
        _claim(two, 'session-two')
    assert not _git(two, 'for-each-ref', 'refs/heads/pr/')
    assert not (two / '.claude' / 'worktrees' / 'demo-feat').exists()


def test_a_push_that_really_times_out_and_never_lands_leaves_nothing(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = _clone(forge, tmp_path / 'one')
    _gate(one, '#!/bin/sh\nsleep 5\nexit 1\n')
    monkeypatch.setattr(taskclaim, '_PUSH_TIMEOUT_S', 1)
    monkeypatch.setattr(taskclaim, '_LANDING', (0.0, 0.0))
    with pytest.raises(TaskRefused, match=r'(?s)claim push of pr/demo/feat failed.*Door:') as refused:
        _claim(one, 'session-one')
    # The bound or the remote hanging up on the killed gate may fire first (Windows); either is a named cause.
    assert any(cause in str(refused.value) for cause in ('killed at its 1 s bound', 'remote end hung up'))
    _nothing_made(one, forge)


class _Killed(BaseException):
    """The outer process killed mid-claim: nothing of :func:`taskclaim.start` runs after it."""


def _kill(*_: object) -> str:
    raise _Killed


def test_a_rerun_after_a_kill_past_the_push_resumes_the_own_claim(forge: Path, tmp_path: Path) -> None:
    one = _clone(forge, tmp_path / 'one')
    with pytest.raises(_Killed):
        taskclaim.start(one, 'demo', 'feat', base=_BASE, opener=_kill, env={_NATIVE: 'session-one'})
    said = _claim(one, 'session-one')
    assert 'resumed pr/demo/feat' in said
    assert 'forge pr create --head pr/demo/feat' in said  # the draft's door, since it may never have opened
    assert 'resumed pr/demo/feat' in _claim(_clone(forge, tmp_path / 'two'), 'session-one')
    with pytest.raises(TaskRefused, match='held by codex:session-one'):  # CONTROL: another session is refused
        _claim(_clone(forge, tmp_path / 'three'), 'session-two')


def test_a_rerun_after_a_kill_before_the_push_resumes_the_local_claim(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = _clone(forge, tmp_path / 'one')
    with monkeypatch.context() as patched:
        patched.setattr(taskclaim, '_push', _kill)
        with pytest.raises(_Killed):
            _claim(one, 'session-one')
    opener = _Opener()
    assert 'claimed pr/demo/feat' in _claim(one, 'session-one', opener)
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'
    assert opener.opened == [('pr/demo/feat', _BASE, 'demo: feat')]


def test_a_warning_from_ls_remote_is_no_ref() -> None:
    """v1 #2544: a stderr-only ls-remote (no ref) read as held, so the refusal masked the push's own words."""
    branch = 'pr/t/f'
    sha = 'a' * 40
    assert taskclaim._head_sha('warning: redirecting to https://forge/x.git/', branch) == ''
    assert taskclaim._head_sha(f'{sha}\trefs/heads/{branch}-other', branch) == ''
    assert taskclaim._head_sha(f'warning: x\n{sha}\trefs/heads/{branch}\n', branch) == sha


def _spy_network(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Every argv the claim sends through the network door, in order."""
    seen: list[tuple[str, ...]] = []
    real = taskclaim.run_network_verb

    def spy(argv: list[str], **kwargs: object) -> netverb.Report:
        seen.append(tuple(argv[3:]))  # past ``git -C <root>``
        return real(argv, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(taskclaim, 'run_network_verb', spy)
    return seen


def test_the_pre_claim_read_is_one_ls_remote_of_its_two_refs_and_fetches_nothing_already_here(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A large repo's full fetch timed out before anything was claimed: the claim reads ONLY its two refs."""
    one = _clone(forge, tmp_path / 'one')
    seen = _spy_network(monkeypatch)
    assert 'claimed pr/demo/feat' in _claim(one, 'session-one')
    assert seen[0] == ('ls-remote', 'origin', 'refs/heads/pr/demo/feat', f'refs/heads/{_BASE}')
    assert not [argv for argv in seen if argv[0] == 'fetch']  # CONTROL: the integration tip was already here


def test_a_missing_integration_tip_is_fetched_by_its_own_refspec_only(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = _clone(forge, tmp_path / 'one')
    seed = tmp_path / 'seed'
    (seed / 'b.txt').write_text('b\n', encoding='utf-8')
    _git(seed, 'add', 'b.txt')
    _git(seed, 'commit', '-q', '-m', 'ahead')
    _git(seed, 'push', '-q', str(forge), _BASE)
    _git(seed, 'tag', 'v1')
    _git(seed, 'push', '-q', str(forge), 'v1')
    _git(seed, 'push', '-q', str(forge), f'{_BASE}:refs/heads/other')
    seen = _spy_network(monkeypatch)
    _claim(one, 'session-one')
    fetches = [argv for argv in seen if argv[0] == 'fetch']
    assert len(fetches) == 1
    assert '--no-tags' in fetches[0]
    assert fetches[0][-2:] == ('origin', f'+refs/heads/{_BASE}:refs/remotes/origin/{_BASE}')
    tip = _git(forge, 'rev-parse', _BASE)
    assert _git(forge, 'rev-parse', 'pr/demo/feat^') == tip  # the claim is cut from origin's tip
    assert not _git(one, 'tag', '--list')  # CONTROL: no tag and no other branch came along
    assert not _git(one, 'for-each-ref', 'refs/remotes/origin/other')


def test_a_pre_claim_read_that_times_out_names_its_phase_elapsed_time_and_door(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = _clone(forge, tmp_path / 'one')

    def stuck(argv: list[str], **_: object) -> netverb.Report:
        attempt = netverb.Attempt(1, 124, '', netverb.Diagnosis.TIMED_OUT)
        return netverb.Report(argv=tuple(argv), attempts=(attempt, attempt), allowed_attempts=2)

    monkeypatch.setattr(taskclaim, 'run_network_verb', stuck)
    with pytest.raises(TaskRefused, match=r'(?s)pre-claim read.*timed-out after \d+ s.*Door: ') as refused:
        _claim(one, 'session-one')
    assert 'ls-remote origin refs/heads/pr/demo/feat' in str(refused.value)
    _nothing_made(one, forge)


def _opt_in(clone: Path, table: str) -> str:
    """*clone*'s base opts in to the family hooks with *table* appended to its pyproject; the new base sha."""
    (clone / 'pyproject.toml').write_text(f'[tool.dev_lab.hooks]\n{table}', encoding='utf-8', newline='\n')
    _git(clone, 'add', 'pyproject.toml')
    _git(clone, 'commit', '-q', '-m', 'chore: opt in to the family hooks')
    _git(clone, 'push', '-q', 'origin', _BASE)
    return _git(clone, 'rev-parse', 'HEAD')


def test_a_claim_commit_runs_the_family_commit_stage_and_carries_its_stamp(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HOOKS-ARE-WIRED: the claim carries the ``Forge-Host`` stamp the head gate's ``hooks-wired`` reads.

    ``commit-tree`` runs no hook, so the claim runs the commit-msg stage itself, or every lane ``task start`` opens
    reads unwired on its claim. The stage runs with no session: the claim stamps its session itself, so a host-shell
    session neither replaces it nor puts the claim under the task gate of the integration checkout it is cut from (a
    required repo). PLANTED control: the base commit, made with no stage, carries none.
    """
    for key in native_session.harness_keys():
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(_NATIVE, 'session-of-the-host-shell')
    one = _clone(forge, tmp_path / 'one')
    base = _opt_in(one, '\n[tool.dev_lab.task]\nrequired = true\n')
    _claim(one, 'session-one')
    stamp = f'--format=%(trailers:key={ORIGIN_HOST},valueonly)'
    assert _git(forge, 'log', '-1', stamp, 'refs/heads/pr/demo/feat'), 'the claim commit names its origin host'
    assert _git(forge, 'log', '-1', stamp, base) == ''
    assert holder(forge, 'refs/heads/pr/demo/feat') == 'codex:session-one'


def test_a_claim_the_commit_stage_refuses_says_so_and_leaves_nothing(forge: Path, tmp_path: Path) -> None:
    """A commit-msg row refusing the claim's message refuses the claim before anything is pushed or made."""
    one = _clone(forge, tmp_path / 'one')
    _opt_in(one, '[[tool.dev_lab.hooks.commit-msg]]\nid = "refuse"\nrun = ["git", "--no-such-option"]\n')
    opener = _Opener()
    with pytest.raises(TaskRefused, match=r'commit-msg stage exited \d+ on `chore\(claim\): demo/feat`') as refused:
        _claim(one, 'session-one', opener)
    assert 'Door:' in str(refused.value)
    assert opener.opened == []
    _nothing_made(one, forge)


# --- D103: a feature is a LOCAL lane off the task's integration branch, never a pushed head ---------------------


def _no_pr(head: str, base: str, title: str) -> str:
    msg = f'a lane opened a PR: {head} -> {base} ({title})'
    raise AssertionError(msg)


def _integration_on(forge: Path, tmp_path: Path) -> str:
    """Origin holds ``pr/demo/integration`` one commit past the integration branch; its sha."""
    seed = tmp_path / 'seed'
    _git(seed, 'checkout', '-q', '-b', 'pr/demo/integration')
    (seed / 'i.txt').write_text('i\n', encoding='utf-8')
    _git(seed, 'add', 'i.txt')
    _git(seed, 'commit', '-q', '-m', 'integration work')
    _git(seed, 'push', '-q', str(forge), 'pr/demo/integration')
    return _git(seed, 'rev-parse', 'HEAD')


def test_a_feature_start_cuts_a_local_lane_from_the_integration_branch_and_pushes_nothing(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D103: no feature head reaches origin and no PR opens; PLANTED CONTROL: ``<slug>/integration`` still claims."""
    _open_ledger(tmp_path, monkeypatch)
    tip = _integration_on(forge, tmp_path)
    one = _clone(forge, tmp_path / 'one')
    before = _git(forge, 'for-each-ref', 'refs/heads/')
    said = taskclaim.claim(one, 'demo/feat', take=False, opener=_no_pr)
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    assert _git(place, 'symbolic-ref', '--short', 'HEAD') == 'lane/demo/feat'
    assert _git(place, 'rev-parse', 'HEAD') == tip
    assert _git(forge, 'for-each-ref', 'refs/heads/') == before, 'nothing was pushed'
    assert 'D103' in said
    assert (
        'Door: in the worktree of pr/demo/integration (git switch pr/demo/integration), git merge lane/demo/feat; '
        'then python -m dev_lab.dev.netverb -- git push origin pr/demo/integration'
    ) in said
    two = _clone(forge, tmp_path / 'two')
    _git(forge, 'update-ref', '-d', 'refs/heads/pr/demo/integration')
    opener = _Opener()
    assert 'claimed pr/demo/integration' in taskclaim.claim(two, 'demo/integration', take=False, opener=opener)
    assert opener.opened == [('pr/demo/integration', _BASE, 'demo: integration')]


def test_a_lane_needs_its_integration_branch_on_origin_and_names_the_claim_door(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_ledger(tmp_path, monkeypatch)
    one = _clone(forge, tmp_path / 'one')
    with pytest.raises(TaskRefused, match=r'(?s)origin shows no pr/demo/integration.*task start demo/integration'):
        taskclaim.claim(one, 'demo/feat', take=False, opener=_no_pr)
    assert not _git(one, 'for-each-ref', 'refs/heads/lane/')
    assert not (one / '.claude' / 'worktrees' / 'demo-feat').exists()


def test_a_lane_dry_run_makes_nothing_and_take_is_refused(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_ledger(tmp_path, monkeypatch)
    _integration_on(forge, tmp_path)
    one = _clone(forge, tmp_path / 'one')
    said = taskclaim.claim(one, 'demo/feat', take=False, dry_run=True)
    assert 'would cut the local lane lane/demo/feat' in said
    assert not _git(one, 'for-each-ref', 'refs/heads/lane/')
    assert not (one / '.claude' / 'worktrees' / 'demo-feat').exists()
    with pytest.raises(TaskRefused, match=r'(?s)local lane.*nothing to take over'):
        taskclaim.claim(one, 'demo/feat', take=True)
    taskclaim.claim(one, 'demo/feat', take=False, opener=_no_pr)
    with pytest.raises(TaskRefused, match=r'(?s)lane/demo/feat or .*demo-feat already exists'):
        taskclaim.claim(one, 'demo/feat', take=False, opener=_no_pr)


def test_a_lane_names_its_task_and_the_push_reminder_skips_it(
    forge: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lane binds its task (a required repo commits on it); it is never pushed, so no push is reminded."""
    assert taskledger.slug_on('lane/demo/feat') == 'demo'
    assert taskledger.slug_on('lane/feat') is None
    _open_ledger(tmp_path, monkeypatch)
    _integration_on(forge, tmp_path)
    one = _clone(forge, tmp_path / 'one')
    taskclaim.claim(one, 'demo/feat', take=False, opener=_no_pr)
    place = one / '.claude' / 'worktrees' / 'demo-feat'
    _git(place, 'commit', '-q', '--allow-empty', '-m', 'work')
    assert taskremind.reminder(place) is None


# --- O78: a stale local integration branch the base holds is fast-forwarded, never refused ------------------------


@pytest.mark.parametrize('checked_out', [False, True], ids=['bare-branch', 'in-its-worktree'])
def test_a_stale_local_integration_branch_the_base_holds_is_fast_forwarded(
    forge: Path, tmp_path: Path, *, checked_out: bool
) -> None:
    """A landed task whose origin head is gone leaves its local branch inside the base: the claim continues on it.

    PLANTED CONTROL (in the dry-run refusal test): a local branch holding work the base lacks is still refused.
    """
    one = _clone(forge, tmp_path / 'one')
    _git(one, 'branch', 'pr/demo/integration', f'{_BASE}')
    place = one / '.claude' / 'worktrees' / 'demo-integration'
    if checked_out:
        _git(one, 'worktree', 'add', '-q', str(place), 'pr/demo/integration')
    opener = _Opener()
    said = taskclaim.start(one, 'demo', 'integration', base=_BASE, opener=opener, env={_NATIVE: 'session-one'})
    assert 'claimed pr/demo/integration' in said
    tip = _git(forge, 'rev-parse', 'pr/demo/integration')
    assert _git(one, 'rev-parse', 'pr/demo/integration') == tip
    assert _git(forge, 'rev-parse', f'{tip}^') == _git(forge, 'rev-parse', _BASE), 'a fast-forward onto the base'
    assert _git(place, 'rev-parse', 'HEAD') == tip
    assert opener.opened == [('pr/demo/integration', _BASE, 'demo: integration')]
