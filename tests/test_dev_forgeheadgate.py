"""The forge's PR-head statuses: terminal verdicts latch, errors retry, and the tick stays bounded and isolated."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _branch_repos import clone_pair
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev import forgeheadgate, locklag, prcurrent, sessionbranch
from dev_lab.dev.forgeintegration import tick
from dev_lab.dev.forgeorigin import stamp
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.lockcheck import NOT_RENDERED, UNRESOLVED
from dev_lab.dev.locklag import LAG_WINDOW

_DECLARED = Policy(integration='integrate/main')  # every repo declares its integration branch (D83)

if TYPE_CHECKING:
    from collections.abc import Callable

_SHA = 'a' * 40


class _Statuses:
    """A status store keyed by sha, patched over the module's two forge calls."""

    def __init__(self) -> None:
        self.posts: dict[str, list[tuple[str, str, str]]] = {}

    def post(self, _client: object, sha: str, *, context: str, state: str, description: str) -> None:
        self.posts.setdefault(sha, []).append((context, state, description))

    def listed(self, _client: object, sha: str) -> tuple[CommitStatus, ...]:
        latest = {context: (state, text) for context, state, text in self.posts.get(sha, [])}
        return tuple(CommitStatus(context=c, state=s, description=t, url='') for c, (s, t) in latest.items())


@pytest.fixture
def statuses(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Statuses:
    store = _Statuses()
    monkeypatch.setattr(forgeheadgate, 'status_post', store.post)
    monkeypatch.setattr(forgeheadgate, 'status_list', store.listed)
    monkeypatch.setattr(sessionbranch, 'head_refusals', lambda *_a: [])
    monkeypatch.setattr(prcurrent, 'head_refusals', lambda *_a: [])
    monkeypatch.setattr(forgeheadgate, 'lag_verdict', lambda *_a: ('success', 'within the limit'))
    monkeypatch.setattr(forgeheadgate, 'stamped_verdict', lambda *_a: ('success', 'every commit is stamped'))

    class _Tree:
        def __enter__(self) -> Path:
            return tmp_path

        def __exit__(self, *_exc: object) -> None:
            return None

    monkeypatch.setattr(forgeheadgate, 'detached_worktree', lambda _root, _sha: _Tree())
    return store


def _renders(*answers: tuple[str, str] | None) -> Callable[..., tuple[str, str] | None]:
    queue = list(answers)
    return lambda _root, _head: queue.pop(0)


def _gate(
    tmp_path: Path, render: Callable[..., tuple[str, str] | None], branch: str = 'pr/x', door: str = ''
) -> list[str]:
    return forgeheadgate.judge(
        tmp_path, None, _SHA, branch, integration='integrate/main', render=render, door=lambda *_a: door
    )


@pytest.mark.usefixtures('statuses')
def test_an_error_is_re_judged_and_a_verdict_latches(tmp_path: Path) -> None:
    """SR-20261024-001: only success/failure are terminal; an error (or pending) is judged again on the same sha."""
    render = _renders(('error', f'{UNRESOLVED}: timeout'), None)
    assert _gate(tmp_path, render) == [
        'session-branch: success',
        'pr-current: success',
        'lock/lag: error',
        'hooks-wired: success',
    ]
    assert _gate(tmp_path, render) == ['lock/lag: success']
    assert _gate(tmp_path, render) == [], 'CONTROL: a verdict latches, and rendering is not checked again'


@pytest.mark.usefixtures('statuses')
def test_a_checkout_that_fails_is_an_error_and_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_root: Path, _sha: str) -> None:
        msg = 'disk full'
        raise OSError(msg)

    monkeypatch.setattr(forgeheadgate, 'detached_worktree', broken)
    assert forgeheadgate.judge(tmp_path, None, _SHA, 'pr/x', integration='integrate/main') == [
        'session-branch: success',
        'pr-current: success',
        'lock/lag: error',
        'hooks-wired: success',
    ]
    assert forgeheadgate.judge(tmp_path, None, _SHA, 'pr/x', integration='integrate/main') == [], (
        'the same error is not posted again, and it is retried'
    )


def test_lock_lag_is_the_one_lock_status_and_freshness_never_waits_the_merge(
    tmp_path: Path, statuses: _Statuses, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #575: ``lock/lag`` is the ONE freshness fact, and the merge decision waits on nothing of the lock.

    A lock behind its siblings' heads within the band is ``success``.

    PLANTED CONTROLS: the same head past the band reds ``lock/lag``; a lock its manifest no longer renders reds it
    too, and that failure is a fact of the sha -- held, never re-checked, while the lag moves.
    """
    lagged: list[tuple[str, str]] = [('success', 'uv.lock pins every floated sibling within the window')]
    monkeypatch.setattr(forgeheadgate, 'lag_verdict', lambda *_a: lagged[0])
    assert _gate(tmp_path, _renders(None)) == [
        'session-branch: success',
        'pr-current: success',
        'lock/lag: success',
        'hooks-wired: success',
    ]
    contexts = {context for context, _state, _text in statuses.posts[_SHA]}
    assert contexts == {'session-branch', 'pr-current', 'lock/lag', 'hooks-wired'}, 'the head carries one lock status'
    assert forgeheadgate.gates_wait(statuses.listed(None, _SHA)) is None, 'merge-ready waits on no freshness'
    lagged[0] = ('failure', 'dev-lab: 40 commits behind its line')
    assert _gate(tmp_path, _renders()) == ['lock/lag: failure'], 'CONTROL: past the band reds lock/lag'
    statuses.posts.clear()
    unrendered = ('failure', f'{NOT_RENDERED}: run the door')
    lagged[0] = ('success', 'within')
    assert 'lock/lag: failure' in _gate(tmp_path, _renders(unrendered))
    assert _gate(tmp_path, _renders()) == [], 'CONTROL: an unrendered lock stays red without a second check'


def test_render_verdict_reads_the_heads_own_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``failure`` names the unrendered lock; a check that could not run is ``error``; a rendering lock is ``None``."""

    class _Tree:
        def __enter__(self) -> Path:
            return tmp_path

        def __exit__(self, *_exc: object) -> None:
            return None

    monkeypatch.setattr(forgeheadgate, 'detached_worktree', lambda _root, _sha: _Tree())
    why = f'{NOT_RENDERED}: run the door'
    assert forgeheadgate.render_verdict(tmp_path, _SHA, check=lambda tree: why if tree == tmp_path else None) == (
        'failure',
        why,
    )
    assert forgeheadgate.render_verdict(tmp_path, _SHA, check=lambda _t: f'{UNRESOLVED}: offline')[0] == 'error'
    assert forgeheadgate.render_verdict(tmp_path, _SHA, check=lambda _t: None) is None, 'CONTROL'


def _judge(tmp_path: Path, branch: str = 'pr/x') -> list[str]:
    return _gate(tmp_path, _renders(None), branch)


def test_session_branch_is_the_push_rows_own_judge(
    tmp_path: Path, statuses: _Statuses, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ONE JUDGE, TWO CALLERS: the status says what :func:`sessionbranch.head_refusals` refuses, as ``failure``.

    PLANTED CONTROL: the same head with no refusal is ``success``.
    """
    refused = 'ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES: not lane/x'

    def refusals(_root: Path, _sha: str, branch: str) -> list[str]:
        return [refused] if branch == 'lane/x' else []

    monkeypatch.setattr(sessionbranch, 'head_refusals', refusals)
    _judge(tmp_path, 'lane/x')
    assert statuses.posts[_SHA][0] == ('session-branch', 'failure', refused)
    statuses.posts.clear()
    _judge(tmp_path, 'pr/x')
    assert statuses.posts[_SHA][0][:2] == ('session-branch', 'success'), 'CONTROL'


def test_session_branch_reads_the_push_line_of_a_created_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The forge's caller hands :func:`sessionbranch.refusals` the pre-push line creating ``refs/heads/<branch>``."""
    lines: list[str] = []
    monkeypatch.setattr(
        sessionbranch, 'refusals', lambda _root, text, env, *, proposed: lines.extend([text, env, proposed]) or []
    )
    assert sessionbranch.head_refusals(tmp_path, _SHA, 'pr/x') == []
    assert lines == [f'refs/heads/pr/x {_SHA} refs/heads/pr/x {"0" * 40}', {}, True], 'no session (P7), a proposal'


def test_pr_current_is_volatile_and_posts_only_a_change(
    tmp_path: Path, statuses: _Statuses, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``pr-current`` reads integration's moving tip: a ``success`` does not latch; an unchanged one is not reposted.

    PLANTED CONTROL: ``session-branch``, not volatile, latches after its first verdict.
    """
    answers: list[list[str]] = [[], [], ['PR-HEAD-IS-CURRENT: behind; run forge sync']]
    monkeypatch.setattr(prcurrent, 'head_refusals', lambda *_a: answers.pop(0))
    assert 'pr-current: success' in _judge(tmp_path)
    again = _judge(tmp_path)
    assert not any(line.startswith(('pr-current', 'session-branch')) for line in again), 'unchanged, latched'
    assert 'pr-current: failure' in _judge(tmp_path), 'integration moved: the success did not latch'
    said = next(d for context, state, d in statuses.posts[_SHA] if (context, state) == ('pr-current', 'failure'))
    assert said.startswith('an alarm, not a gate'), 'its first words, for a status is cut at the end'
    assert len(statuses.posts[_SHA]) == len({context for context, _s, _d in statuses.posts[_SHA]}) + 1


def test_pr_current_judges_only_what_the_row_judges(tmp_path: Path) -> None:
    """A machine branch and a non-``pr/`` head are not judged, so nothing is fetched for them.

    PLANTED CONTROL: a ``pr/`` head is fetched and judged.
    """
    fetched: list[str] = []

    def fetch(_root: Path, branch: str) -> str:
        fetched.append(branch)
        return 'offline'

    for branch in ('pr/relock', 'integrate/main'):
        assert prcurrent.head_refusals(tmp_path, _SHA, branch, 'integrate/main', fetch=fetch) == []
    assert fetched == []
    (why,) = prcurrent.head_refusals(tmp_path, _SHA, 'pr/x', 'integrate/main', fetch=fetch)
    assert 'could not be fetched' in why
    assert fetched == ['integrate/main'], 'CONTROL'


def test_the_gates_wait_until_each_stands_success() -> None:
    """The merge reads :func:`forgeheadgate.gates_wait`: absent, ``error`` and ``failure`` wait.

    W5 (dev-lab#644): ``pr-current`` and ``lock/lag`` are ALARMS -- mergeability is the trial merge at merge time.
    PLANTED CONTROL: ``session-branch`` absent or red still waits; both alarms red alone never wait, and are said.
    """

    def status(context: str, state: str) -> CommitStatus:
        return CommitStatus(context=context, state=state, description='why', url='')

    assert forgeheadgate.gates_wait(()) == 'session-branch is not yet judged'
    for state in ('failure', 'error', 'pending'):
        assert forgeheadgate.gates_wait((status('session-branch', state),)) == f'session-branch is {state}: why'
    alarmed = (status('session-branch', 'success'), status('pr-current', 'failure'), status('lock/lag', 'failure'))
    assert forgeheadgate.gates_wait(alarmed) is None
    assert forgeheadgate.alarms_said(alarmed) == 'pr-current is failure: why; lock/lag is failure: why'
    assert forgeheadgate.alarms_said(alarmed[:1]) is None, 'CONTROL: an unjudged alarm says nothing'


def test_lock_lag_reads_the_heads_own_lock(tmp_path: Path) -> None:
    """``lock/lag`` is :func:`locklag.floating_lag` on the head's lock at :data:`locklag.LAG_WINDOW`.

    PLANTED CONTROLS: no lock is ``success``; an uncounted sibling is ``error``, never a pass.
    """
    _, work = clone_pair(tmp_path)
    head = git_out(work, 'rev-parse', 'HEAD')
    assert forgeheadgate.lag_verdict(work, head)[0] == 'success', 'CONTROL: no uv.lock, nothing floats'
    (work / 'uv.lock').write_text('version = 1\n', encoding='utf-8')
    run_git(work, 'add', 'uv.lock')
    run_git(work, 'commit', '-q', '--no-verify', '-m', 'build: lock')
    head = git_out(work, 'rev-parse', 'HEAD')
    seen: list[object] = []

    def lag(answer: tuple[str, ...]) -> Callable[..., tuple[str, ...]]:
        return lambda _text, limit: seen.append(limit) or answer

    behind = 'uv.lock pins dev-lab 21 landings (9.0 h) behind its integrate/main (window 8.0 h)'
    assert forgeheadgate.lag_verdict(work, head, lag=lag((behind,))) == ('failure', behind)
    assert forgeheadgate.lag_verdict(work, head, lag=lag(()))[0] == 'success'
    assert forgeheadgate.lag_verdict(work, head, lag=lag((f'{UNRESOLVED}: dev-lab: offline',)))[0] == 'error'
    assert set(seen) == {LAG_WINDOW}


def _head(work: Path, branch: str) -> str:
    run_git(work, 'checkout', '-q', '-B', 'tmp', 'origin/main')
    (work / f'{branch.replace("/", "_")}.txt').write_text(branch, encoding='utf-8')
    run_git(work, 'add', '-A')
    run_git(work, 'commit', '-q', '--no-verify', '-m', f'feat: {branch}')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'HEAD:refs/heads/{branch}')
    run_git(work, 'checkout', '-q', '--detach')
    return git_out(work, 'rev-parse', 'HEAD')


def _two_pulls(tmp_path: Path) -> tuple[Path, StateForge, dict[int, str]]:
    _, work = clone_pair(tmp_path)
    forge = StateForge()
    heads = {}
    for branch in ('pr/a', 'pr/b'):
        sha = _head(work, branch)
        heads[forge.add_pull(branch, 'integrate/main', sha=sha)] = sha
    return work, forge, heads


def test_a_gate_that_raises_for_one_head_leaves_the_tick_and_the_next_head(tmp_path: Path) -> None:
    """SR-20261024-002: a raise is one line for that head; the next head is still judged and the tick finishes."""
    work, forge, heads = _two_pulls(tmp_path)
    first, second = sorted(heads)
    judged: list[str] = []

    def gate(_root: Path, _client: object, head: str, _branch: str, *, integration: str) -> list[str]:
        assert integration == 'integrate/main'
        if head == heads[first]:
            msg = 'boom'
            raise RuntimeError(msg)
        judged.append(head)
        return ['lock/lag: success']

    done = tick(work, forge, _DECLARED, fetch_pull=lambda _r, _m, n: heads[n], host='h1', gate=gate)
    assert judged == [heads[second]]
    assert any('pr/a' in line and 'gate raised RuntimeError: boom' in line for line in done.lines), done.lines
    assert len(done.said) == len(heads), 'every child still got its integration feedback'


def test_a_draft_head_is_never_gated(tmp_path: Path) -> None:
    """A DRAFT RUNS NOTHING (user ruling 2026-11-05): no lock resolution is spent on a draft's head.

    A Gitea draft is its ``WIP:`` title. PLANTED CONTROL: the ready PR's head is still judged.
    """
    work, forge, heads = _two_pulls(tmp_path)
    draft, ready = sorted(heads)
    forge.pulls[draft]['title'] = 'WIP: t'
    judged: list[str] = []

    def gate(_root: Path, _client: object, head: str, _branch: str, *, integration: str) -> list[str]:
        assert integration == 'integrate/main'
        judged.append(head)
        return ['lock/lag: success']

    tick(work, forge, _DECLARED, fetch_pull=lambda _r, _m, n: heads[n], host='h1', gate=gate)
    assert judged == [heads[ready]]


def test_the_gate_runs_after_the_tick_work_within_a_budget_oldest_first(tmp_path: Path) -> None:
    """SR-20261024-003: the gate runs once every child is said, oldest PR first, and stops at the per-tick budget."""
    work, forge, heads = _two_pulls(tmp_path)
    first = min(heads)
    clock = iter([0.0, 0.0, forgeheadgate.TICK_BUDGET_S])
    order: list[str] = []

    def gate(_root: Path, _client: object, head: str, _branch: str, *, integration: str) -> list[str]:
        assert integration == 'integrate/main'
        order.append(head)
        return ['lock/lag: success']

    done = tick(
        work, forge, _DECLARED, fetch_pull=lambda _r, _m, n: heads[n], host='h1', gate=gate,
        monotonic=lambda: next(clock),
    )  # fmt: skip
    assert order == [heads[first]], 'the oldest is judged; the budget is spent before the second'
    assert any('pr/b' in line and 'gate waits for the next tick' in line for line in done.lines), done.lines
    gated = next(i for i, line in enumerate(done.lines) if 'lock/lag' in line)
    published = max(i for i, line in enumerate(done.lines) if ' -- ' in line)
    assert gated > published, 'the gate runs after every child is published'


def test_a_head_commit_without_the_commit_stage_stamp_is_named_by_sha(tmp_path: Path) -> None:
    """HOOKS-ARE-WIRED's forge backstop (v1 FAM-14). PLANTED CONTROL: a stamped commit passes, a bare one is named."""
    work = tmp_path / 'work'
    work.mkdir()
    run_git(work, 'init', '-q', '-b', 'main')
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'base')
    run_git(work, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'feat: stamped', '-m', 'Forge-Host: box/a')
    stamped = git_out(work, 'rev-parse', 'HEAD').strip()
    assert forgeheadgate.stamped_verdict(work, stamped, 'integrate/main')[0] == 'success'
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'feat: made unwired')
    bare = git_out(work, 'rev-parse', 'HEAD').strip()
    state, said = forgeheadgate.stamped_verdict(work, bare, 'integrate/main')
    assert state == 'failure'
    assert bare[:12] in said
    assert stamped[:12] not in said
    assert forgeheadgate.stamped_verdict(work, bare, 'no/such')[0] == 'error'
    assert forgeheadgate.HOOKS_WIRED_CONTEXT in forgeheadgate.ALARMS
    assert forgeheadgate.HOOKS_WIRED_CONTEXT not in forgeheadgate.GATES


def _lock(sha: str) -> str:
    return (
        '[[package]]\nname = "lab-commons"\nversion = "1"\n'
        f'source = {{ git = "https://example.invalid/lab-commons?branch=integrate/main#{sha}" }}\n'
    )


def test_a_lag_the_relock_pr_fixes_names_that_pr_as_its_door(
    tmp_path: Path, statuses: _Statuses, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-11: a relock PR sat unlanded for hours while every PR read only "N landings behind".

    PLANTED CONTROLS: a relock PR pinning the same commit is no door; an unrendered lock never names one.
    """
    old, new = 'b' * 40, 'c' * 40
    assert locklag.relock_door(7, _lock(old), _lock(new)) == f'door: land the relock PR #7 (it pins {new[:12]})'
    assert locklag.relock_door(7, _lock(old), _lock(old)) == '', 'CONTROL: a relock pinning the same is no door'
    behind = 'uv.lock pins lab-commons 3 landings (9.0 h) behind its integrate/main (window 8.0 h)'
    monkeypatch.setattr(forgeheadgate, 'lag_verdict', lambda *_a: ('failure', behind))
    door = 'door: land the relock PR #7 (it pins cccccccccccc)'
    said = _gate(tmp_path, _renders(None), door=door)
    assert 'lock/lag: failure' in said
    [(_, state, text)] = [post for post in statuses.posts[_SHA] if post[0] == 'lock/lag']
    assert (state, text) == ('failure', f'{behind} -- {door}')
    unrendered = ('failure', f'{NOT_RENDERED}: run the door')
    assert forgeheadgate._doored(unrendered, lambda: door) == unrendered, 'CONTROL: only a lag names the relock'


def test_a_bare_commit_is_cleared_only_by_a_stamped_vouch_inside_the_range(tmp_path: Path) -> None:
    """The vouch door: a stamped ``Stamp-Vouch: <sha> -- <cause>`` clears a bare commit already in history."""
    work = tmp_path / 'work'
    work.mkdir()
    run_git(work, 'init', '-q', '-b', 'main')
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'base')
    outside = git_out(work, 'rev-parse', 'HEAD').strip()
    run_git(work, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'revert: made unwired')
    bare = git_out(work, 'rev-parse', 'HEAD').strip()
    state, said = forgeheadgate.stamped_verdict(work, bare, 'integrate/main')
    assert state == 'failure'
    assert 'Stamp-Vouch' in said, 'the failure names the vouch door'
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'chore: vouch', '-m', f'Stamp-Vouch: {bare} -- cause')
    unstamped = git_out(work, 'rev-parse', 'HEAD').strip()
    state, said = forgeheadgate.stamped_verdict(work, unstamped, 'integrate/main')
    assert state == 'failure', 'an unstamped vouch counts for nothing'
    assert bare[:12] in said
    run_git(
        work, 'commit', '-q', '--allow-empty', '-m', 'chore: vouch',
        '-m', f'Stamp-Vouch: {bare} -- made unwired\nStamp-Vouch: {unstamped} -- same\n'
        f'Stamp-Vouch: {outside} -- outside\nForge-Host: box/a',
    )  # fmt: skip
    vouched = git_out(work, 'rev-parse', 'HEAD').strip()
    assert forgeheadgate.stamped_verdict(work, vouched, 'integrate/main')[0] == 'success'


def test_a_vouch_for_a_sha_outside_the_range_clears_nothing(tmp_path: Path) -> None:
    """A stamped vouch naming a sha outside ``origin/<integration>..head`` leaves the bare commit in range named."""
    work = tmp_path / 'work'
    work.mkdir()
    run_git(work, 'init', '-q', '-b', 'main')
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'base')
    outside = git_out(work, 'rev-parse', 'HEAD').strip()
    run_git(work, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    run_git(work, 'commit', '-q', '--allow-empty', '-m', 'feat: made unwired')
    bare = git_out(work, 'rev-parse', 'HEAD').strip()
    run_git(
        work, 'commit', '-q', '--allow-empty', '-m', 'chore: vouch',
        '-m', f'Stamp-Vouch: {outside} -- outside\nForge-Host: box/a',
    )  # fmt: skip
    state, said = forgeheadgate.stamped_verdict(work, git_out(work, 'rev-parse', 'HEAD').strip(), 'integrate/main')
    assert state == 'failure'
    assert bare[:12] in said
    assert outside[:12] not in said


def test_the_commit_stamp_keeps_a_vouch_it_does_not_own(tmp_path: Path) -> None:
    # git interpret-trailers matches a key by prefix, so a vouch key starting "Forge-Host" was replaced by the stamp.

    message = tmp_path / 'MSG'
    message.write_text(f'chore: vouch\n\n{forgeheadgate.VOUCH}: abc1234 -- an unwired revert\n', encoding='utf-8')
    stamp(str(message), 'host-0123456789ab')
    text = message.read_text(encoding='utf-8')
    assert f'{forgeheadgate.VOUCH}: abc1234 -- an unwired revert' in text
    assert 'Forge-Host: host-0123456789ab' in text
