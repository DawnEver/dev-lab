"""ISSUE-IS-INTENT: derived issue state from REAL remote-tracking refs and a REAL loopback forge.

The refs are planted with ``git update-ref refs/remotes/origin/...`` over real commits, which is
exactly what a fetch leaves behind -- so the derivation reads the same objects it reads in a lane,
and no network is involved (the module is fetch-free by contract).
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest
from _forge_fake import Loopback, Recorder, answer, client, credential_env, git_out, make_repo, run_git, serve

from dev_lab.dev.forge import Forge
from dev_lab.dev.forgeissue import (
    DONE,
    IN_PROGRESS,
    READY,
    TODO,
    Lane,
    derive,
    issue_status,
    lanes_for,
    main,
)
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgetaskplan import TaskPlan, plan_task, scope_refusals, verify
from dev_lab.dev.forgework import Client, Comment, Issue, PullRequest
from dev_lab.dev.issueclaim import Claim, ClaimRefused, claim, claims_of, holder, render_queue
from dev_lab.dev.issuecomments import IssueComment, comments_since, issue_comments
from dev_lab.dev.issuetracked import TRACKED, TrackedRefused, close


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


_FORGE = Forge('forge.example.org', 'o', 'r')
_ROOT = '/api/v1/repos/o/r'


def _commit(repo: Path, message: str) -> None:
    run_git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', message)


def _head(repo: Path) -> str:
    return git_out(repo, 'rev-parse', 'HEAD')


def _lanes_repo(tmp_path: Path) -> Path:
    """origin/main with ``Closes #3``; feat/x referencing #7; fix/8-typo by name; feat/y unrelated."""
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git', branch='main')
    _commit(repo, 'feat: base\n\nCloses #3')
    run_git(repo, 'update-ref', 'refs/remotes/origin/main', _head(repo))
    run_git(repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
    for branch, message in (
        ('feat/x', 'feat: part one\n\nRefs #7'),
        ('fix/8-typo', 'fix: typo'),
        ('feat/y', 'feat: y'),
    ):
        run_git(repo, 'checkout', '-q', '-b', branch, 'origin/main')
        _commit(repo, message)
        run_git(repo, 'update-ref', f'refs/remotes/origin/{branch}', _head(repo))
    run_git(repo, 'checkout', '-q', 'main')
    return repo


def test_the_derived_state_table() -> None:
    lane = Lane('feat/x', 'a' * 40, ready=False)
    green = Lane('feat/x', 'a' * 40, ready=True)
    assert derive(is_open=True, closed_on_default=False, lanes=()) == TODO
    assert derive(is_open=True, closed_on_default=False, lanes=(lane,)) == IN_PROGRESS
    assert derive(is_open=True, closed_on_default=False, lanes=(lane, green)) == READY
    assert derive(is_open=True, closed_on_default=True, lanes=(lane,)) == DONE
    assert derive(is_open=False, closed_on_default=False, lanes=()) == DONE


def test_lanes_are_found_by_commit_reference_and_by_fix_branch_name(tmp_path: Path) -> None:
    repo = _lanes_repo(tmp_path)
    assert [name for name, _tip in lanes_for(repo, 7)[0]] == ['feat/x']
    assert [name for name, _tip in lanes_for(repo, 8)[0]] == ['fix/8-typo']
    assert lanes_for(repo, 9) == ((), False)
    assert lanes_for(repo, 3) == ((), True), 'Closes #3 on the default branch'
    assert lanes_for(repo, 70)[0] == (), '#7 is not #70'


def test_claims_keep_the_latest_per_claimant_and_read_the_provenance_line() -> None:
    comments = (
        Comment(1, '[host-a · codex · feat/x]\n\nclaim feat/x', 'u1'),
        Comment(2, 'looks good', 'u2'),
        Comment(3, '[host-a · codex · feat/x2]\n\nclaim feat/x2', 'u3'),
        Comment(4, '[G · claude · fix/7-a]\n\nclaim fix/7-a', 'u4'),
    )
    assert claims_of(comments) == (
        Claim('feat/x2', '[host-a · codex · feat/x2]', 'u3'),
        Claim('fix/7-a', '[G · claude · fix/7-a]', 'u4'),
    ), 'host-a/codex re-claimed, so only its latest counts; the provenance line is per branch, the claimant per agent'


def test_issue_status_derives_ready_from_a_green_gate_and_reports_conflicting_claims(server, tmp_path: Path) -> None:
    repo = _lanes_repo(tmp_path)
    issue = {'number': 7, 'title': 't', 'state': 'open', 'body': '', 'html_url': 'h', 'user': {'login': 'a'}}
    answer('GET', f'{_ROOT}/issues/7', (200, issue))
    answer(
        'GET',
        f'{_ROOT}/issues/7/comments',
        (
            200,
            [{'id': 1, 'body': 'claim feat/x', 'html_url': 'c1'}, {'id': 2, 'body': 'claim feat/z', 'html_url': 'c2'}],
        ),
    )
    asked: list[str] = []

    def gate(_client: object, sha: str) -> tuple[CommitStatus, ...]:
        asked.append(sha)
        return (CommitStatus('tests/base', 'success', 'scope=full ran=3 hands=-', ''),)

    state = issue_status(client(_FORGE, Loopback(server)), repo, 7, statuses=gate)
    assert state.state == READY
    assert [lane.branch for lane in state.lanes] == ['feat/x']
    assert asked == [state.lanes[0].tip], 'the parts are read on the LANE TIP, nowhere else'
    assert state.conflict, 'two unstamped claims naming two branches are a conflict for the human'


def test_claim_comments_claim_branch_with_the_provenance_stamp(server) -> None:
    answer('POST', f'{_ROOT}/issues/7/comments', (201, {'id': 5, 'body': 'b', 'html_url': 'c5'}))
    stamped = client(_FORGE, Loopback(server), stamp='[host-a · codex · feat/x]')
    claim(stamped, 7, branch='feat/x', now=_NOW, read=lambda _c, _n: ())
    said = '[host-a · codex · feat/x]\n\nclaim feat/x until=2026-12-01T18:00:00Z'
    assert Recorder.received[-1]['body'] == {'body': said}


def test_a_detached_claim_with_no_branch_is_refused(server, tmp_path: Path, capsys) -> None:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git', branch='main')
    _commit(repo, 'a')
    run_git(repo, 'checkout', '-q', '--detach')
    with pytest.raises(ValueError, match='names a branch'):
        claim(client(_FORGE, Loopback.__new__(Loopback)), 7, branch=None)
    assert main(['claim', '7'], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 2
    assert 'names a branch' in capsys.readouterr().err


def test_the_cli_prints_status_as_json(server, tmp_path: Path, capsys) -> None:
    repo = _lanes_repo(tmp_path)
    issue = {'number': 9, 'title': 't', 'state': 'open', 'body': '', 'html_url': 'h', 'user': {'login': 'a'}}
    answer('GET', f'{_ROOT}/issues/9', (200, issue))
    answer('GET', f'{_ROOT}/issues/9/comments', (200, []))
    assert main(['status', '9', '--json'], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 0
    assert json.loads(capsys.readouterr().out)['state'] == TODO


def _raw(cid: int, issue: str, body: str) -> dict[str, object]:
    return {'id': cid, 'body': body, 'user': {'login': 'bot'}, 'created_at': '2026-10-01T10:00:00Z', 'issue_url': issue}


def test_comments_since_reads_the_repo_wide_listing_and_names_each_issue(server) -> None:
    answer(
        'GET',
        f'{_ROOT}/issues/comments',
        (200, [_raw(4, 'https://forge.example.org/o/r/issues/12', 'hi'), _raw(5, 'https://x/repos/o/r/issues/3', '')]),
    )
    found = comments_since(client(_FORGE, Loopback(server)), '2026-10-01T09:00:00Z')
    assert found == (
        IssueComment(12, 4, 'bot', 'hi', '2026-10-01T10:00:00Z'),
        IssueComment(3, 5, 'bot', '', '2026-10-01T10:00:00Z'),
    )
    assert 'since=2026-10-01T09%3A00%3A00Z' in Recorder.received[-1]['path']


def test_comments_since_names_the_pull_request_of_a_gitea_pr_comment(server) -> None:
    """Gitea's repo-wide listing leaves ``issue_url`` empty on a PR's comment and names it in ``pull_request_url``."""
    on_pr = _raw(6, '', 'b') | {'pull_request_url': 'https://forge.example.org/o/r/pulls/298'}
    answer('GET', f'{_ROOT}/issues/comments', (200, [on_pr]))
    [found] = comments_since(client(_FORGE, Loopback(server)), '2026-10-01T09:00:00Z')
    assert found.issue == 298


def test_issue_comments_passes_since_only_when_given(server) -> None:
    answer('GET', f'{_ROOT}/issues/7/comments', (200, [_raw(1, 'https://forge.example.org/o/r/issues/7', 'b')]))
    assert issue_comments(client(_FORGE, Loopback(server)), 7) == (
        IssueComment(7, 1, 'bot', 'b', '2026-10-01T10:00:00Z'),
    )
    assert 'since=' not in Recorder.received[-1]['path']


def test_the_cli_prints_comments_since_as_json(server, tmp_path: Path, capsys) -> None:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    answer('GET', f'{_ROOT}/issues/comments', (200, [_raw(4, 'https://forge.example.org/o/r/issues/12', 'hi')]))
    argv = ['comments-since', '2026-10-01T09:00:00Z', '--json']
    assert main(argv, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 0
    assert json.loads(capsys.readouterr().out) == [
        {'issue': 12, 'id': 4, 'author': 'bot', 'body': 'hi', 'created': '2026-10-01T10:00:00Z'}
    ]
    argv = ['comments', '12', '--since', '2026-10-01T09:00:00Z', '--json']
    answer('GET', f'{_ROOT}/issues/12/comments', (200, []))
    assert main(argv, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 0
    assert json.loads(capsys.readouterr().out) == []


_THREE = [
    {**_raw(31, 'https://forge.example.org/o/r/issues/5', 'first'), 'user': {'login': 'a'}},
    {**_raw(32, 'https://forge.example.org/o/r/issues/5', 'second'), 'created_at': '2026-10-01T11:00:00Z'},
    {**_raw(33, 'https://forge.example.org/o/r/issues/5', 'third'), 'created_at': '2026-10-01T12:00:00Z'},
]
_ISSUE5 = {
    'number': 5,
    'title': 't',
    'state': 'open',
    'html_url': 'https://forge.example.org/o/r/issues/5',
    'body': '',
    'user': {'login': 'a'},
}


@pytest.mark.parametrize(('forge', 'root', 'page'), [
    (_FORGE, _ROOT, 'limit='),
    (Forge('github.com', 'o', 'r'), '/repos/o/r', 'per_page='),
])  # fmt: skip
def test_view_with_comments_returns_all_three_in_order_on_both_forges(
    server, tmp_path: Path, capsys, *, forge: Forge, root: str, page: str
) -> None:
    """PLANTED CONTROL: three comments on the fake forge come back as three, oldest first, on Gitea and GitHub."""
    repo = make_repo(tmp_path, f'https://{forge.host}/o/r.git')
    answer('GET', f'{root}/issues/5', (200, _ISSUE5))
    answer('GET', f'{root}/issues/5/comments', (200, _THREE))
    argv = ['view', '5', '--comments', '--json']
    assert main(argv, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 0
    shown = json.loads(capsys.readouterr().out)
    assert [(c['id'], c['author'], c['created'], c['body']) for c in shown['comments']] == [
        (31, 'a', '2026-10-01T10:00:00Z', 'first'),
        (32, 'bot', '2026-10-01T11:00:00Z', 'second'),
        (33, 'bot', '2026-10-01T12:00:00Z', 'third'),
    ]
    assert shown['issue']['number'] == 5
    assert page in Recorder.received[-1]['path']


def test_view_last_keeps_the_newest_k_and_text_names_id_author_time(server, tmp_path: Path, capsys) -> None:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    answer('GET', f'{_ROOT}/issues/5', (200, _ISSUE5))
    answer('GET', f'{_ROOT}/issues/5/comments', (200, _THREE))
    argv = ['view', '5', '--comments', '--last', '2']
    assert main(argv, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 0
    out = capsys.readouterr().out
    assert 'first' not in out
    assert out.index('#32 bot 2026-10-01T11:00:00Z') < out.index('second') < out.index('#33 bot') < out.index('third')


def test_a_missing_issue_is_refused_by_name(server, tmp_path: Path, capsys) -> None:
    """PLANTED CONTROL: the fake answers 404 for issue 404, and the verb names the issue, not a stack."""
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    argv = ['view', '404', '--comments']
    assert main(argv, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 2
    assert 'issue #404 does not exist on forge.example.org/o/r' in capsys.readouterr().err


def test_comment_view_reads_one_comment_by_id_and_refuses_a_missing_one(server, tmp_path: Path, capsys) -> None:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    answer('GET', f'{_ROOT}/issues/comments/32', (200, _THREE[1]))
    argv = ['comment-view', '32', '--json']
    assert main(argv, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 0
    assert json.loads(capsys.readouterr().out) == {
        'issue': 5,
        'id': 32,
        'author': 'bot',
        'body': 'second',
        'created': '2026-10-01T11:00:00Z',
    }
    assert main(['comment-view', '99'], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)) == 2
    assert 'comment 99 does not exist on forge.example.org/o/r' in capsys.readouterr().err


def _many(count: int) -> list[dict[str, object]]:
    return [_raw(100 + n, 'https://forge.example.org/o/r/issues/5', f'c{n}') for n in range(count)]


def test_a_forge_that_ignores_page_lists_each_comment_once(server, tmp_path: Path, capsys) -> None:
    """Gitea's issue-comments listing has no paging: every page answers the WHOLE thread, so it repeated per page."""
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    answer('GET', f'{_ROOT}/issues/5', (200, _ISSUE5))
    answer('GET', f'{_ROOT}/issues/5/comments', (200, _many(120)))
    assert (
        main(['view', '5', '--comments', '--json'], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server))
        == 0
    )
    shown = [c['id'] for c in json.loads(capsys.readouterr().out)['comments']]
    assert shown == [100 + n for n in range(120)]


def test_a_forge_that_pages_lists_every_page_once(server) -> None:
    """PLANTED CONTROL: a real multi-page answer (50, 50, 20) still reads all three pages."""
    rows = _many(120)
    answer('GET', f'{_ROOT}/issues/5/comments', (200, rows[:50]), (200, rows[50:100]), (200, rows[100:]))
    found = issue_comments(client(_FORGE, Loopback(server)), 5)
    assert [c.id for c in found] == [100 + n for n in range(120)]


def test_the_module_door_runs_main_and_never_exits_silently() -> None:
    """``python -m dev_lab.dev.forgeissue comment-view <id>`` printed nothing and exited 0: the module had no entry.

    PLANTED: a call missing its id must reach the parser and be refused (exit 2, the usage on stderr).
    """
    argv = [sys.executable, '-m', 'dev_lab.dev.forgeissue', 'comment-view']
    done = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', check=False, timeout=120)
    assert done.returncode == 2, done.stderr
    assert 'comment-view' in done.stderr


# --- tracked tasks: plan, leased claims, the queue body, scope, verification (#442) ---------------------------------

_STAMP_G = '[box-g · agent-1 · pr/t/a]'
_STAMP_W = '[box-w · agent-2 · pr/t/b]'
_NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
_ISO_Z = '%Y-%m-%dT%H:%M:%SZ'


class _Tracker:
    """A fake forge client holding issues and their comments in memory, stamped as one seat."""

    def __init__(self, stamp: str, issues: dict[int, Issue] | None = None) -> None:
        self.stamp = stamp
        self.issues = dict(issues or {})
        self.comments: dict[int, list[IssueComment]] = {}
        self.edited: dict[int, str] = {}
        self.closed: list[int] = []

    def read(self, client: object, number: int) -> list[IssueComment]:
        del client
        return list(self.comments.get(number, []))

    def say(self, number: int, stamp: str, body: str, at: datetime) -> None:
        listed = self.comments.setdefault(number, [])
        listed.append(IssueComment(number, 100 + len(listed), 'login', f'{stamp}\n\n{body}', at.strftime(_ISO_Z)))

    def issue_comment(self, number: int, body: str) -> Comment:
        self.say(number, self.stamp, body, _NOW)
        return Comment(self.comments[number][-1].id, body, f'u/{number}')

    def issue_view(self, number: int) -> Issue:
        return self.issues[number]

    def issue_edit(self, number: int, body: str) -> Issue:
        self.edited[number] = body
        return dataclasses.replace(self.issues[number], body=body)

    def issue_close(self, number: int) -> Issue:
        self.closed.append(number)
        return dataclasses.replace(self.issues[number], state='closed')

    def issue_list(self, *, state: str = 'open', limit: int = 30, labels: Sequence[str] = ()) -> tuple[Issue, ...]:
        del limit
        return tuple(i for i in self.issues.values() if i.state == state and set(labels) <= set(i.labels))


def _plan(**over: Any) -> TaskPlan:  # noqa: ANN401 -- a field override of any field's type
    fields: dict[str, Any] = {
        'title': 'symmetry breaking',
        'goal': 'break it',
        'rulings': ('D332',),
        'decisions': 'one door',
        'acceptance': ('tests/test_x.py::test_x',),
        'owner': 'G1',
        'scope': ('src/a/**',),
        'reviewers': ('rev-a',),
    }
    return TaskPlan(**(fields | over))


def _tracked(number: int, plan: TaskPlan) -> Issue:
    return Issue(number, plan.title, 'open', plan.body(), f'u/{number}', 'me', (TRACKED,))


def test_plan_without_acceptance_refused() -> None:
    tracker = _Tracker(_STAMP_G)
    with pytest.raises(TrackedRefused, match='Acceptance'):
        plan_task(cast('Client', tracker), _plan(acceptance=()))
    with pytest.raises(TrackedRefused, match='declares no scope'):
        plan_task(cast('Client', tracker), _plan(scope=()))


def test_plan_file_round_trips_through_the_issue_body_and_amends_in_place(tmp_path: Path) -> None:
    file = tmp_path / 'task.toml'
    file.write_text(
        'title = "symmetry breaking"\ngoal = "break it"\nrulings = ["D332"]\ndecisions = "one door"\n'
        'acceptance = ["tests/test_x.py::test_x"]\nowner = "G1"\nscope = ["src/a/**"]\nreviewers = ["rev-a"]\n',
        encoding='utf-8',
    )
    plan = TaskPlan.load(file)
    assert plan == _plan()
    assert TaskPlan.parse(plan.title, plan.body()) == plan
    tracker = _Tracker(_STAMP_G, {9: _tracked(9, _plan(scope=('src/b/**',)))})
    plan_task(cast('Client', tracker), plan, number=9)
    assert 'Scope: src/a/**' in tracker.edited[9]


def test_second_claim_within_lease_refused_naming_holder_and_expiry() -> None:
    tracker = _Tracker(_STAMP_W)
    tracker.say(432, _STAMP_G, 'claim pr/t/a until=2026-12-01T12:00:00Z', _NOW - timedelta(hours=1))
    with pytest.raises(ClaimRefused, match=r'claimed by \[box-g · agent-1 .* until 2026-12-01T12:00:00Z.*Door'):
        claim(cast('Client', tracker), 432, branch='pr/t/b', now=_NOW, read=tracker.read)
    assert len(tracker.comments[432]) == 1  # refused before posting


def test_an_expired_lease_is_reclaimable_and_the_holder_renews() -> None:
    tracker = _Tracker(_STAMP_W)
    tracker.say(432, _STAMP_G, 'claim pr/t/a until=2026-12-01T05:00:00Z', _NOW - timedelta(hours=7))
    client = cast('Client', tracker)
    claim(client, 432, branch='pr/t/b', lease=timedelta(hours=2), now=_NOW, read=tracker.read)
    held = holder(tracker.read(None, 432))
    assert held is not None
    assert held.branch == 'pr/t/b'
    assert held.until == '2026-12-01T08:00:00Z'
    claim(client, 432, branch='pr/t/b', now=_NOW, read=tracker.read)  # the holder renews
    renewed = holder(tracker.read(None, 432))
    assert renewed is not None
    assert renewed.until == '2026-12-01T18:00:00Z'


def test_a_claim_posted_second_in_a_race_counts_for_nothing() -> None:
    tracker = _Tracker(_STAMP_W)
    tracker.say(5, _STAMP_G, 'claim pr/t/a until=2026-12-01T12:00:00Z', _NOW)
    tracker.say(5, _STAMP_W, 'claim pr/t/b until=2026-12-01T12:00:00Z', _NOW)
    held = holder(tracker.read(None, 5))
    assert held is not None
    assert held.branch == 'pr/t/a'


def test_the_queue_body_is_rendered_from_claim_comments() -> None:
    queue = Issue(13, 'queue', 'open', 'hand text', 'u/13', 'me', (TRACKED,))
    tracker = _Tracker(_STAMP_G, {13: queue, 1: _tracked(1, _plan(title='one')), 2: _tracked(2, _plan(title='two'))})
    tracker.say(1, _STAMP_G, 'claim pr/t/a until=2026-12-01T12:00:00Z', _NOW)
    tracker.say(2, _STAMP_W, 'claim pr/t/b until=2026-12-01T01:00:00Z', _NOW - timedelta(hours=9))
    render_queue(cast('Client', tracker), 13, now=_NOW, read=tracker.read)
    body = tracker.edited[13]
    assert 'forge queue --render 13' in body
    assert 'hand text' not in body
    assert '| #1 | one | held until 2026-12-01T12:00:00Z | pr/t/a |' in body
    assert '| #2 | two | LAPSED at 2026-12-01T01:00:00Z (reclaimable) | pr/t/b |' in body
    assert '| #13 |' not in body


def _task_repo(tmp_path: Path, paths: Sequence[str], message: str) -> tuple[Path, str]:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git', branch='integrate/main')
    _commit(repo, 'base')
    run_git(repo, 'update-ref', 'refs/remotes/origin/integrate/main', _head(repo))
    run_git(repo, 'checkout', '-q', '-b', 'pr/t/a')
    for path in paths:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text('def test_x():\n    pass\n', encoding='utf-8')
    run_git(repo, 'add', '-A')
    _commit(repo, message)
    return repo, _head(repo)


def test_out_of_scope_path_refused_naming_plan_and_door(tmp_path: Path) -> None:
    repo, head = _task_repo(tmp_path, ['src/a/x.py', 'hosts/oracle.py'], 'feat: x\n\nRefs #426')
    tracker = _Tracker(_STAMP_G, {426: _tracked(426, _plan())})
    pull = PullRequest(452, 't', 'open', 'Refs #426', 'u', 'me', 'pr/t/a', 'integrate/main', head)
    said = scope_refusals(repo, cast('Client', tracker), pull)
    assert len(said) == 1
    assert 'hosts/oracle.py outside #426' in said[0]
    assert 'src/a/x.py' not in said[0]
    assert 'forge task plan <file> --issue 426' in said[0]
    tracker.issues[426] = _tracked(426, _plan(scope=('src/a/**', 'hosts/**')))
    assert scope_refusals(repo, cast('Client', tracker), pull) == []


def test_verify_refuses_missing_acceptance_test(tmp_path: Path) -> None:
    repo, head = _task_repo(tmp_path, ['src/a/x.py'], 'feat: x\n\nRefs #432')
    run_git(repo, 'update-ref', 'refs/remotes/origin/integrate/main', head)
    tracker = _Tracker(_STAMP_G, {432: _tracked(432, _plan())})
    measured = verify(cast('Client', tracker), repo, 432, 'integrate/main', green=lambda _c, _s: True)
    assert measured.refusals == (
        (
            'verify refused: tests/test_x.py::test_x is not on origin/integrate/main. '
            'Door: the owner lands it; the task stays integrated'
        ),
    )


def test_verify_close_closes_through_the_tracked_close_door_only_when_verified(tmp_path: Path) -> None:
    repo, head = _task_repo(tmp_path, ['tests/test_x.py'], 'feat: x\n\nRefs #432')
    tracker = _Tracker(_STAMP_G, {432: _tracked(432, _plan())})
    client = cast('Client', tracker)
    unlanded = verify(client, repo, 432, 'integrate/main', green=lambda _c, _s: True)
    assert any('no commit on origin/integrate/main references #432' in why for why in unlanded.refusals)
    run_git(repo, 'update-ref', 'refs/remotes/origin/integrate/main', head)
    red = verify(client, repo, 432, 'integrate/main', green=lambda _c, _s: False)
    assert any('do not all stand PASS' in why for why in red.refusals)
    measured = verify(client, repo, 432, 'integrate/main', green=lambda _c, _s: True)
    assert measured.refusals == ()
    close(client, repo, 432, measured.line, 'integrate/main')
    assert tracker.closed == [432]
    assert tracker.comments[432][-1].body.endswith(measured.line)
