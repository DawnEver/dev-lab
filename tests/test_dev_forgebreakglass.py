"""``forge breakglass`` / ``forge pr breakglass``: open sends the user's credential; a merge sends a pinned head."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

import pytest
from _ops_fixtures import git

from dev_lab.dev import forgebreakglass, remote
from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.consentguard import state_dir
from dev_lab.dev.forgebreakglass import merge_main, promote_trunk, wave_main
from dev_lab.dev.forgecli import NOUNS, PR_VERBS, Door
from dev_lab.dev.forgework import Client
from dev_lab.dev.prcatchup import CatchUp
from dev_lab.ops.config import WAVE_HOURS, WAVE_MERGES
from dev_lab.ops.consent import door as consent_door
from dev_lab.ops.consent.client import await_code
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import Send, ssh_send
from dev_lab.ops.consent.relay import relay_dir
from dev_lab.ops.request import FOLLOW_DOOR, version_line

_TABLE = {'endpoint': 'bg@host'}


@pytest.fixture(autouse=True)
def _nothing_to_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """These fakes hold no judge verdict: filing the judge's findings (D173) reads none."""
    monkeypatch.setattr(forgebreakglass, 'file_landed', lambda *_a, **_k: [])
    monkeypatch.setattr(forgebreakglass, 'file_recent', lambda *_a, **_k: [])


class _Recorder:
    def __init__(self, status: int = 0, said: str = 'said') -> None:
        self.sent: list[dict[str, Any]] = []
        self.status, self.said = status, said

    def __call__(self, table: Mapping[str, Any], request: dict[str, Any]) -> tuple[int, str]:
        del table
        self.sent.append(request)
        return self.status, self.said


def test_open_sends_the_granted_credential(tmp_path: Path) -> None:
    held = state_dir(tmp_path) / 'c0ffee.json'
    held.parent.mkdir(parents=True)
    held.write_text(json.dumps({'id': 'c0ffee', 'sig': 's'}), encoding='utf-8')
    send = _Recorder()
    assert wave_main(['open', '--credential', 'c0ffee'], table=_TABLE, send=send, home=tmp_path) == 0
    assert send.sent == [{'action': 'open', 'credential': {'id': 'c0ffee', 'sig': 's'}}]


def test_open_without_a_granted_credential_is_refused_and_sends_nothing(tmp_path: Path) -> None:
    send = _Recorder()
    assert wave_main(['open', '--credential', 'missing'], table=_TABLE, send=send, home=tmp_path) == 2
    assert send.sent == []


def test_the_open_refusal_names_both_doors_and_the_window(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert wave_main(['open', '--credential', 'missing'], table=_TABLE, send=_Recorder(), home=tmp_path) == 2
    said = capsys.readouterr().err
    assert 'ask for the code when it says READY' in said
    assert '--code' not in said
    assert '"action": "breakglass.wave"' in said
    assert '30 s' in said


class _Grant:
    def __init__(self, refusal: str = '') -> None:
        self.calls: list[tuple[dict[str, Any], str]] = []
        self.refusal = refusal

    def __call__(self, request: Path, *, code: str, home: Path | None) -> Path:
        self.calls.append((json.loads(request.read_text(encoding='utf-8')), code))
        if self.refusal:
            raise ConsentRefused(self.refusal)
        written = state_dir(home) / 'g1.json'
        written.write_text(json.dumps({'id': 'g1'}), encoding='utf-8')
        return written


def test_open_with_a_code_grants_then_opens_once_each(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(forgebreakglass, 'await_code', lambda _path, **_k: '123456')  # written at READY
    send, grant_ = _Recorder(), _Grant()
    argv = ['open', '--hours', '2', '--max-merges', '3']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, grant_=grant_) == 0
    [(request, code)] = grant_.calls
    assert code == '123456'
    assert request['action'] == 'breakglass.wave'
    assert request['subject']
    assert request['params'] == {'max_merges': 3, 'hours': 2.0}
    assert send.sent == [{'action': 'open', 'credential': {'id': 'g1'}}]


def test_open_via_telegram_grants_on_the_press_then_opens(tmp_path: Path) -> None:
    send, grant_, tapped = _Recorder(), _Grant(), []

    def tap_(request: dict[str, Any], *, home: Path | None) -> tuple[Path, str]:
        tapped.append(request)
        written = state_dir(home) / 'g1.json'
        written.parent.mkdir(parents=True, exist_ok=True)
        written.write_text(json.dumps({'id': 'g1'}), encoding='utf-8')
        return written, 'telegram:1'

    argv = ['open', '--via', 'telegram', '--hours', '2', '--max-merges', '3']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, grant_=grant_, tap_=tap_) == 0
    assert grant_.calls == []
    assert [request['params'] for request in tapped] == [{'max_merges': 3, 'hours': 2.0}]
    assert send.sent == [{'action': 'open', 'credential': {'id': 'g1'}}]


def test_an_expired_code_is_refused_before_anything_opens(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(forgebreakglass, 'await_code', lambda _path, **_k: '000000')  # written at READY
    send, grant_ = _Recorder(), _Grant('the code is wrong or outside its 30-second window')
    argv = ['open', '--hours', '1', '--max-merges', '1']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, grant_=grant_) == 2
    assert len(grant_.calls) == 1
    assert send.sent == []


def test_open_with_a_code_and_no_bounds_asks_for_the_d495_week(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(forgebreakglass, 'await_code', lambda _path, **_k: '123456')  # written at READY
    send, grant_ = _Recorder(), _Grant()
    assert wave_main(['open'], table=_TABLE, send=send, home=tmp_path, grant_=grant_) == 0
    [(request, _)] = grant_.calls
    assert request['params'] == {'max_merges': WAVE_MERGES, 'hours': WAVE_HOURS}
    assert (WAVE_HOURS, WAVE_MERGES) == (168.0, 1000)  # D495: a week, a thousand merges


def test_close_and_status_send_no_credential() -> None:
    send = _Recorder()
    for action in ('close', 'status'):
        wave_main([action], table=_TABLE, send=send)
    assert send.sent == [{'action': 'close'}, {'action': 'status'}]


def test_a_merge_sends_the_shown_head_and_no_code(tmp_path: Path) -> None:
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    send = _Recorder()
    code = merge_main(
        ['7', '--reason', 'review-bot is down'],
        cwd=tmp_path,
        client=cast('Client', _AfterMerge(merged=True)),
        table=_TABLE,
        send=send,
        gates=lambda *_: (),
    )
    assert code == 0
    assert send.sent == [
        {
            'action': 'merge',
            'repo': 'forge.example/owner/alpha',
            'pr': 7,
            'head': 'c' * 40,
            'reason': 'review-bot is down',
        }
    ]


class _Shut:
    """A fake forge holding PR 7 merged by someone else, and PR 8 closed unmerged."""

    def issue_list(self, **_query: object) -> tuple[()]:
        """No landing pause stands (D132)."""
        return ()

    def pr_view(self, number: int) -> PullRequest:
        merged = number == 7
        return PullRequest(
            number, 'fix', 'closed', '', 'u', 'a', 'pr/fix', 'integrate/main',
            head_sha='c' * 40, merged=merged, merge_sha='d' * 40 if merged else '',
        )  # fmt: skip


def test_a_pr_already_merged_is_done_with_its_merge_sha_and_sends_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    send = _Recorder()
    code = merge_main(['7', '--reason', 'r'], cwd=tmp_path, client=cast('Client', _Shut()), table=_TABLE, send=send)
    assert code == 0
    assert send.sent == []
    said = capsys.readouterr()
    assert 'already merged' in said.out
    assert 'd' * 40 in said.out
    assert 'refused' not in said.out + said.err


def test_a_pr_closed_unmerged_is_refused_naming_the_door(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    send = _Recorder()
    code = merge_main(['8', '--reason', 'r'], cwd=tmp_path, client=cast('Client', _Shut()), table=_TABLE, send=send)
    assert code == 2
    assert send.sent == []
    err = capsys.readouterr().err
    assert 'closed unmerged' in err
    assert 'python -m dev_lab.dev.forge pr create --head pr/fix --base integrate/main' in err


def test_no_endpoint_refuses_and_a_server_refusal_is_exit_2() -> None:
    assert wave_main(['status'], table={}, send=_Recorder()) == 2
    assert wave_main(['status'], table=_TABLE, send=_Recorder(status=2)) == 2
    assert wave_main(['status'], table=_TABLE, send=_Recorder(status=255), sleep=_no_sleep) == 1


def test_they_are_forge_verbs() -> None:
    door = PR_VERBS['breakglass']
    assert isinstance(door, Door)
    assert door.target() is merge_main
    door = NOUNS['breakglass']
    assert isinstance(door, Door)
    assert door.target() is wave_main


def test_ssh_send_goes_through_the_one_remote_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """One transport: the consent/breakglass JSON line rides :func:`dev_lab.dev.remote.piped`, never its own ssh."""
    seen: list[tuple[str, str, str | None, str | None, str | None]] = []

    def piped(
        target: str,
        line: str,
        *,
        identity: str | None,
        known_hosts: str | None,
        timeout_s: float,
        certificate: str | None = None,
    ) -> tuple[int, str]:
        seen.append((target, line, identity, known_hosts, certificate))
        assert timeout_s > 0
        return 0, 'ok'

    monkeypatch.setattr(remote, 'piped', piped)
    monkeypatch.setattr(consent_door, 'section', lambda _name: {'host_keys': {'h': 'ssh-ed25519 AAAAkey'}})
    monkeypatch.setattr(consent_door, 'live_certificate', lambda _account: None)
    assert ssh_send({'endpoint': 'c@h', 'identity': 'k'}, {'a': 1}) == (0, 'ok')
    assert ssh_send({'endpoint': 'c@h', 'known_hosts': 'kh'}, {'a': 1}) == (0, 'ok')
    monkeypatch.setattr(consent_door, 'live_certificate', lambda account: Path(f'{account}-cert.pub'))
    assert ssh_send({'endpoint': 'c@h', 'known_hosts': 'kh'}, {'a': 1}) == (0, 'ok')
    line = '{"a": 1}\n'
    assert [row[:3] for row in seen] == [('c@h', line, 'k'), ('c@h', line, None), ('c@h', line, None)]
    assert seen[0][3]  # SSH-HOST-KEY-DECLARED: the declared key's known_hosts, never ssh's own default
    assert seen[1][3] == 'kh'
    assert [row[4] for row in seen] == [None, None, 'c-cert.pub']  # a live certificate rides the same transport


def test_promote_trunk_sends_the_repo_sha_and_reason_and_no_credential(tmp_path: Path) -> None:
    """The client asks; the wave's server decides and pushes (user ruling D105)."""
    sent: list[dict[str, object]] = []

    def send(_table: object, request: dict[str, object]) -> tuple[int, str]:
        sent.append(request)
        return 0, 'promoted'

    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://github.com/owner/alpha.git')
    code = promote_trunk(tmp_path, 'a' * 40, 'CI is down', table={'endpoint': 'u@h'}, send=send)
    assert code == 0
    assert sent == [{'action': 'promote', 'repo': 'github.com/owner/alpha', 'sha': 'a' * 40, 'reason': 'CI is down'}]


class _Queue:
    """A fake forge holding open PRs 1, 2 and 3 on heads pr/t/one, pr/t/two, pr/t/three."""

    def issue_list(self, **_query: object) -> tuple[()]:
        """No landing pause stands (D132)."""
        return ()

    def __init__(self) -> None:
        self.views: dict[int, int] = {}

    def pr_view(self, number: int) -> PullRequest:
        name = {1: 'one', 2: 'two', 3: 'three'}[number]
        self.views[number] = self.views.get(number, 0) + 1
        merged = number == 1 and self.views[number] > 1  # the forge holds #1 merged once the server answered
        return PullRequest(
            number, name, 'open', '', 'u', 'a', f'pr/t/{name}', 'integrate/main', head_sha=str(number) * 40,
            merged=merged, merge_sha='d' * 40 if merged else '',
        )  # fmt: skip


def test_a_queue_catches_each_head_up_before_its_merge_and_stops_naming_a_code_conflict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 D394: each landing made the next queued PR conflict; the queue merges integration into it first."""
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    send = _Recorder()
    caught: list[tuple[str, str, tuple[str, ...]]] = []
    carried: list[tuple[str, str]] = []

    def catch_up(root: Path, branch: str, head: str, base: str, *, one_source: tuple[str, ...]) -> CatchUp:
        del root, base
        caught.append((branch, head, one_source))
        if branch == 'pr/t/two':
            return CatchUp(head, conflicts=('src/a.py',))
        return CatchUp('e' * 40)

    code = merge_main(
        ['1', '2', '3', '--reason', 'r', '--queue', '--one-source', 'types/*.json'],
        cwd=tmp_path,
        client=cast('Client', _Queue()),
        table=_TABLE,
        send=send,
        gates=lambda *_: (),
        catch_up=catch_up,
        carry=lambda _root, _client, old, new: carried.append((old, new)) or ('tests/unit',),
    )
    assert code == 2
    assert [branch for branch, _, _ in caught] == ['pr/t/one', 'pr/t/two'], 'the queue stops at the conflict'
    assert carried == [('1' * 40, 'e' * 40)], 'the new head carries its old head verdict through forgecarry'
    assert caught[0][2] == ('*.lock', 'types/*.json')
    assert [(request['pr'], request['head']) for request in send.sent] == [(1, 'e' * 40)], 'merged at the new head'
    said = capsys.readouterr().err
    assert 'QUEUE-STOPS-ON-A-CODE-CONFLICT' in said
    assert '#2' in said
    assert 'src/a.py' in said


def test_several_prs_without_a_queue_are_refused() -> None:
    with pytest.raises(SystemExit):
        merge_main(['1', '2', '--reason', 'r'], table=_TABLE, send=_Recorder())


def _run_checks(tmp_path: Path, calls: list[dict[str, Any]]) -> Callable[..., Path]:
    def preflight_(request: dict[str, Any], *, checks: list[Any], home: Path | None) -> Path:
        del home
        calls.append(request)
        for check in checks:
            check()
        return tmp_path / 'receipt'

    return preflight_


def test_preflight_asks_the_server_to_judge_the_bounds(tmp_path: Path) -> None:
    send, calls = _Recorder(said=version_line('d' * 40, {'hours': 24.0, 'max_merges': 150})), []
    argv = ['open', '--preflight', '--hours', '24', '--max-merges', '150']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, preflight_=_run_checks(tmp_path, calls)) == 0
    assert send.sent == [{'action': 'status', 'params': {'max_merges': 150, 'hours': 24.0}}]
    assert calls[0]['params'] == send.sent[0]['params']  # the receipt's bounds are the bounds judged


@pytest.fixture
def _base_holds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The base branch holds no sha the server named: no fetch, and the forge alone says merged."""
    monkeypatch.setattr('dev_lab.dev.forgebreakglass.close_landed', lambda *_: '')


class _AfterMerge:
    """PR 7 open when shown; *merged* says whether the forge holds it merged once the server answered."""

    def issue_list(self, **_query: object) -> tuple[()]:
        """No landing pause stands (D132)."""
        return ()

    def __init__(self, *, merged: bool) -> None:
        self.merged, self.views = merged, 0

    def pr_view(self, number: int) -> PullRequest:
        self.views += 1
        done = self.merged and self.views > 1
        return PullRequest(number, 'fix', 'closed' if done else 'open', '', 'u', 'a', 'pr/fix', 'integrate/main',
                           head_sha='c' * 40, merged=done, merge_sha='d' * 40 if done else '')  # fmt: skip


def _send_merge(tmp_path: Path, client: object, send: Send) -> int:
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    return merge_main(['7', '--reason', 'review-bot is down'], cwd=tmp_path, client=cast('Client', client),
                      table=_TABLE, send=send, gates=lambda *_: (), sleep=_no_sleep)  # fmt: skip


def test_a_merge_says_merged_with_the_sha_the_forge_holds(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _send_merge(tmp_path, _AfterMerge(merged=True), _Recorder()) == 0
    assert 'MERGED forge.example/owner/alpha#7 as dddddddddddd' in capsys.readouterr().out


@pytest.mark.parametrize(('status', 'said', 'cause'), [
    (2, 'PR not open', 'PR not open'),
    (0, '', 'the forge still holds it open'),
    (2, '', 'the server gave no cause'),
    (255, '', 'unreachable'),
])  # fmt: skip
@pytest.mark.usefixtures('_base_holds_nothing')
def test_a_merge_that_did_not_land_says_refused_with_its_cause(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], status: int, said: str, cause: str
) -> None:
    """G-BG-BRANCH-GONE: a send printed its BREAK-GLASS header and no outcome; every send now ends in one."""
    code = _send_merge(tmp_path, _AfterMerge(merged=False), lambda _t, _r: (status, said))
    err = capsys.readouterr().err
    assert code != 0
    assert 'NOT MERGED forge.example/owner/alpha#7' in err
    assert cause in err


class _OpenAfterMerge(_AfterMerge):
    """The forge never records the merge; it records the close and its comment."""

    def __init__(self) -> None:
        super().__init__(merged=False)
        self.repo, self.comments, self.patched = 'owner/alpha', [], []

    def issue_comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))

    def call(self, method: str, path: str, body: dict[str, str]) -> dict[str, object]:
        self.patched.append((method, path, body))
        return {'number': 7, 'title': 'fix', 'state': 'closed', 'head': {'ref': 'pr/fix', 'sha': 'c' * 40},
                'base': {'ref': 'integrate/main'}, 'user': {'login': 'u'}, 'html_url': ''}  # fmt: skip


@pytest.mark.parametrize('base', ['holds it', 'lacks it'])  # planted control: a base not holding the sha
def test_a_server_ok_the_base_branch_holds_is_merged_and_closes_the_pr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, base: str
) -> None:
    """The server said merged at a sha the branch holds; the forge still showed the PR open: MERGED, PR closed."""
    asked: list[tuple[str, str]] = []

    def fetched(_argv: list[str], **_kw: object) -> object:
        return type('Report', (), {'ok': True})()

    def ancestor(_root: Path, *argv: str) -> object:
        asked.append((argv[-1], argv[-2]))
        return type('Done', (), {'returncode': 0 if base == 'holds it' and argv[-2] == 'abcdef1234567' else 1})()

    monkeypatch.setattr('dev_lab.dev.forgepr.run_network_verb', fetched)
    monkeypatch.setattr('dev_lab.dev.forgepr._git_in', ancestor)
    client = _OpenAfterMerge()
    said = 'merged untested (wave W) at abcdef1234567 into integrate/main; folds cleaned'
    code = _send_merge(tmp_path, client, lambda _t, _r: (0, said))
    out = capsys.readouterr()
    assert asked[0] == ('origin/integrate/main', 'abcdef1234567')
    assert len(asked) == (1 if base == 'holds it' else 2)  # the answered sha first, then the head
    if base == 'holds it':
        assert code == 0
        assert 'MERGED forge.example/owner/alpha#7 as abcdef123456' in out.out
        assert 'NOT MERGED' not in out.err
        assert client.patched[0][2] == {'state': 'closed'}
        assert 'abcdef1234567' in client.comments[0][1]
    else:
        assert code != 0
        assert 'still holds it open' in out.err
        assert client.patched == []


@pytest.mark.parametrize('argv', [['open', '--credential', 'c0ffee'], ['open', '--preflight']])
def test_a_session_without_the_integrator_role_never_opens_a_wave(
    argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr('dev_lab.dev.forgebreakglass.roles', frozenset)
    send = _Recorder()
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path) == 2
    assert send.sent == []
    said = capsys.readouterr().err
    assert 'integrator' in said
    assert 'mark the PR ready (`python -m dev_lab.dev.forge pr ready <n>`); the integrator lands it' in said


def test_a_session_without_the_integrator_role_never_merges_by_breakglass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr('dev_lab.dev.forgebreakglass.roles', frozenset)
    send = _Recorder()
    client = cast('Client', object())
    assert merge_main(['7', '--reason', 'r'], cwd=tmp_path, client=client, table=_TABLE, send=send) == 2
    assert send.sent == []
    assert 'the integrator lands it' in capsys.readouterr().err


def test_status_needs_no_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('dev_lab.dev.forgebreakglass.roles', frozenset)
    send = _Recorder()
    assert wave_main(['status'], table=_TABLE, send=send) == 0
    assert send.sent == [{'action': 'status'}]


#: What the serve verb said when it crashed (hosts-config #149/#150: the client called it "unreachable").
_CRASH = (
    'Traceback (most recent call last):\n  File "/opt/dev-lab/ops/statelock.py", line 41, in exclusive\n'
    'dev_lab.ops.statelock.StateBusy: another break-glass session held /var/lib/role.lock for 60 s'
)


class _Answers:
    """A send answering each request with the next of *answers*, recording what it was sent."""

    def __init__(self, *answers: tuple[int, str]) -> None:
        self.answers, self.sent = list(answers), []

    def __call__(self, table: Mapping[str, Any], request: dict[str, Any]) -> tuple[int, str]:
        del table
        self.sent.append(request)
        return self.answers.pop(0)


def _no_sleep(_s: float) -> None:
    return None


def test_a_server_crash_is_named_failed_by_its_exception_never_unreachable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    send = _Answers((1, _CRASH), (1, _CRASH))
    code = merge_main(['7', '--reason', 'review-bot is down'], cwd=_origin(tmp_path),
                      client=cast('Client', _AfterMerge(merged=False)), table=_TABLE, send=send,
                      gates=lambda *_: (), sleep=_no_sleep)  # fmt: skip
    err = capsys.readouterr().err
    assert code == 1
    assert 'unreachable' not in err
    assert 'the break-glass server failed (status 1): dev_lab.ops.statelock.StateBusy: another' in err
    assert len(send.sent) == 2, 'retried once, then reported'
    assert 'retrying once' in err
    assert 'NOT MERGED forge.example/owner/alpha#7' in err


def test_a_merge_the_server_failed_before_is_retried_once_and_lands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    slept: list[float] = []
    send = _Answers((1, _CRASH), (0, 'merged'))
    code = merge_main(['7', '--reason', 'review-bot is down'], cwd=_origin(tmp_path),
                      client=cast('Client', _Landing(after=2)), table=_TABLE, send=send,
                      gates=lambda *_: (), sleep=slept.append)  # fmt: skip
    said = capsys.readouterr()
    assert code == 0
    assert [request['action'] for request in send.sent] == ['merge', 'merge']
    assert len(slept) == 1
    assert 0 < slept[0] <= 10, 'a short backoff'
    assert 'MERGED forge.example/owner/alpha#7' in said.out


def test_a_merge_the_forge_holds_merged_after_a_server_failure_is_never_sent_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The forge's PR state is the dedup: a server that failed AFTER merging is never asked to merge again."""
    send = _Answers((1, _CRASH))
    code = merge_main(['7', '--reason', 'review-bot is down'], cwd=_origin(tmp_path),
                      client=cast('Client', _Landing(after=1)), table=_TABLE, send=send,
                      gates=lambda *_: (), sleep=_no_sleep)  # fmt: skip
    said = capsys.readouterr()
    assert code == 0
    assert len(send.sent) == 1
    assert 'MERGED forge.example/owner/alpha#7' in said.out
    assert 'forge breakglass status' in said.err  # the wave may not record it: the door to read it


@pytest.mark.parametrize('status', [0, 2])
def test_an_answer_or_a_refusal_is_never_retried(tmp_path: Path, status: int) -> None:
    send = _Answers((status, 'said'))
    _send_merge(tmp_path, _AfterMerge(merged=status == 0), send)
    assert len(send.sent) == 1
    send = _Answers((status, 'said'))
    wave_main(['status'], table=_TABLE, send=send, sleep=_no_sleep)
    assert len(send.sent) == 1


def test_status_is_retried_once_and_open_never_is(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    send = _Answers((1, _CRASH), (0, 'no wave'))
    assert wave_main(['status'], table=_TABLE, send=send, sleep=_no_sleep) == 0
    assert len(send.sent) == 2
    held = state_dir(tmp_path) / 'c0ffee.json'
    held.parent.mkdir(parents=True)
    held.write_text(json.dumps({'id': 'c0ffee'}), encoding='utf-8')
    send = _Answers((1, _CRASH))
    argv = ['open', '--credential', 'c0ffee']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, sleep=_no_sleep) == 1
    assert len(send.sent) == 1, 'an open spends its credential: never re-sent'
    assert 'the break-glass server failed (status 1): dev_lab.ops.statelock.StateBusy' in capsys.readouterr().err


def test_a_preflight_is_retried_once(tmp_path: Path) -> None:
    send = _Answers((1, _CRASH), (0, version_line('d' * 40, {'hours': 24.0, 'max_merges': 150})))

    def preflight_(request: dict[str, Any], *, checks: list[Any], home: Path | None) -> Path:
        del request, home
        for check in checks:
            check()
        return tmp_path / 'receipt'

    argv = ['open', '--preflight', '--hours', '24', '--max-merges', '150']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, preflight_=preflight_, sleep=_no_sleep) == 0
    assert len(send.sent) == 2


def _origin(tmp_path: Path) -> Path:
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    return tmp_path


class _Landing:
    """PR 7 open until its *after*-th read past the first, then merged (the forge's state, read fresh each time)."""

    def issue_list(self, **_query: object) -> tuple[()]:
        """No landing pause stands (D132)."""
        return ()

    def __init__(self, *, after: int) -> None:
        self.after, self.views = after, 0

    def pr_view(self, number: int) -> PullRequest:
        self.views += 1
        done = self.views > self.after
        return PullRequest(number, 'fix', 'closed' if done else 'open', '', 'u', 'a', 'pr/fix', 'integrate/main',
                           head_sha='c' * 40, merged=done, merge_sha='d' * 40 if done else '')  # fmt: skip


def _recording(calls: list[dict[str, Any]]) -> Callable[..., Path]:
    def preflight_(request: dict[str, Any], *, checks: list[Any], home: Path | None) -> Path:
        calls.append(request)
        for check in checks:
            check()
        return consent_door.record_receipt(request, home=home)

    return preflight_


def test_preflight_refuses_an_old_server_asked_above_the_old_limits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """2026-12-04: a pre-bounds-check server answered a 168 h / 1000 preflight green, and two codes died."""
    old, calls = _Recorder(said='no wave'), []  # an old server: ignores params, names no version
    argv = ['open', '--preflight', '--hours', '168', '--max-merges', '1000']
    assert wave_main(argv, table=_TABLE, send=old, home=tmp_path, preflight_=_recording(calls)) == 2
    err = capsys.readouterr().err
    assert 'ask the user for no code' in err
    assert 'predates the bounds check' in err
    assert '--hours 168 > 24' in err
    assert '--max-merges 1000 > 100' in err
    assert 'ask within them, or upgrade the server' in err
    assert 'sudo' not in err, 'D231: the door is a seat step, never a host command'
    assert FOLLOW_DOOR in err
    assert calls == [], 'no receipt is written'


def test_preflight_clamps_a_wave_to_an_old_servers_limits_and_open_says_it_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(forgebreakglass, 'await_code', lambda _path, **_k: '123456')  # written at READY
    old, calls = _Recorder(said='no wave'), []
    assert wave_main(['open', '--preflight'], table=_TABLE, send=old, home=tmp_path,
                     preflight_=_recording(calls)) == 0  # fmt: skip
    assert calls[0]['params'] == {'hours': 24.0, 'max_merges': 100}
    out = capsys.readouterr().out
    assert 'the wave is clamped to them' in out
    assert '--hours 24 --max-merges 100' in out
    stamp = json.loads(consent_door.receipt_path(calls[0]['action'], calls[0]['subject'], home=tmp_path)
                       .read_text(encoding='utf-8'))  # fmt: skip
    assert 'clamped to them' in stamp['clamped']
    grant_ = _Grant()
    assert wave_main(['open'], table=_TABLE, send=_Recorder(), home=tmp_path, grant_=grant_) == 0
    assert 'the wave is clamped to them: sending 24 h, 100 merges' in capsys.readouterr().out
    assert grant_.calls[0][0]['params'] == {'hours': 24.0, 'max_merges': 100}


def test_preflight_within_the_old_limits_keeps_the_asked_bounds(tmp_path: Path) -> None:
    old, calls = _Recorder(said='no wave'), []
    argv = ['open', '--preflight', '--hours', '12', '--max-merges', '40']
    assert wave_main(argv, table=_TABLE, send=old, home=tmp_path, preflight_=_recording(calls)) == 0
    assert calls[0]['params'] == {'hours': 12.0, 'max_merges': 40}


def test_preflight_on_a_new_server_is_not_clamped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    new = _Recorder(said=version_line('d' * 40, {'hours': 168.0, 'max_merges': 1000}))
    calls: list[dict[str, Any]] = []
    argv = ['open', '--preflight', '--hours', '168', '--max-merges', '1000']
    assert wave_main(argv, table=_TABLE, send=new, home=tmp_path, preflight_=_recording(calls)) == 0
    assert calls[0]['params'] == {'hours': 168.0, 'max_merges': 1000}
    assert 'clamped' not in capsys.readouterr().out
    stamp = json.loads(consent_door.receipt_path(calls[0]['action'], calls[0]['subject'], home=tmp_path)
                       .read_text(encoding='utf-8'))  # fmt: skip
    assert 'clamped' not in stamp


def test_an_open_refusal_is_the_last_line_named_as_the_outcome(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The ssh answer joins the server's stderr notices and its refusal; the outcome lifts the refusal out, last."""
    monkeypatch.setattr(forgebreakglass, 'await_code', lambda _path, **_k: '123456')  # written at READY
    refusal = f'refused: hours above wave_ceiling = 24 h [{version_line("a" * 40)}]'
    send = _Recorder(status=2, said=f'[ops] repos warning: a config notice\n{refusal}\n[ops] a trailing note')
    argv = ['open', '--hours', '168', '--max-merges', '1000']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, grant_=_Grant()) == 2
    last = capsys.readouterr().err.strip().splitlines()[-1]
    assert last == f'[breakglass] open REFUSED: {refusal}'


def test_code_from_says_ready_first_then_sends_the_code_the_moment_it_lands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The client is warm BEFORE the user reads a code, so a code is never dead on arrival."""
    send, grant_, polls = _Recorder(), _Grant(), []
    drop = tmp_path / 'code.txt'
    drop.write_text('999999\n', encoding='utf-8')  # a stale code from an earlier run: never sent

    def sleep(seconds: float) -> None:
        polls.append(seconds)
        if len(polls) == 3:  # the user answers while the client waits
            assert 'READY' in capsys.readouterr().err, 'READY is said before the code is asked'
            drop.write_text('123456\n', encoding='utf-8')

    argv = ['open', '--code-from', str(drop), '--hours', '2', '--max-merges', '3']
    assert wave_main(argv, table=_TABLE, send=send, home=tmp_path, grant_=grant_, sleep=sleep) == 0
    assert [code for _request, code in grant_.calls] == ['123456']
    assert not drop.exists(), 'a spent code is removed'
    assert send.sent == [{'action': 'open', 'credential': {'id': 'g1'}}]


def test_code_from_with_no_code_in_time_spends_nothing_and_names_the_door() -> None:
    clock = iter(range(0, 10_000, 100))
    with pytest.raises(ConsentRefused, match='none was spent; door: run the same breakglass command again'):
        await_code(
            Path('never-written.txt'),
            who='breakglass',
            wait_s=300,
            sleep=lambda _s: None,
            clock=lambda: float(next(clock)),
        )


class _Moving:
    """A fake forge holding open PR 7 whose head moved past the reviewed commit; it never holds it merged."""

    def issue_list(self, **_query: object) -> tuple[()]:
        """No landing pause stands (D132)."""
        return ()

    def __init__(self, head: str) -> None:
        self.head = head

    def pr_view(self, number: int) -> PullRequest:
        return PullRequest(number, 'fix', 'open', '', 'u', 'a', 'pr/fix', 'integrate/main', head_sha=self.head)


def _moved_branch(tmp_path: Path) -> tuple[str, str, str]:
    """``(reviewed, head, stray)``: a branch two commits past *reviewed*, and a commit off it."""
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    commit = ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '--allow-empty', '-m']
    git(tmp_path, *commit, 'root')
    git(tmp_path, *commit, 'reviewed')
    reviewed = git(tmp_path, 'rev-parse', 'HEAD')
    git(tmp_path, *commit, 'later')
    head = git(tmp_path, 'rev-parse', 'HEAD')
    git(tmp_path, 'checkout', '-q', '-b', 'side', 'HEAD~2')
    git(tmp_path, *commit, 'stray')
    return reviewed, head, git(tmp_path, 'rev-parse', 'HEAD')


def _at(tmp_path: Path, at: str, head: str, send: Send, judged: list[str] | None = None) -> int:
    def gates(_root: Path, _client: Client, pull: PullRequest) -> tuple[()]:
        if judged is not None:
            judged.append(pull.head_sha)
        return ()

    return merge_main(['7', '--reason', 'review-bot is down', '--at', at], cwd=tmp_path,
                      client=cast('Client', _Moving(head)), table=_TABLE, send=send, gates=gates,
                      sleep=_no_sleep)  # fmt: skip


def test_at_an_ancestor_of_the_head_sends_it_and_the_gates_judge_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 #3315: the reviewed sha lands though the head moved on; the gates (admission, verdict) judge THAT sha."""
    reviewed, head, _stray = _moved_branch(tmp_path)
    send, judged = _Recorder(said=f'merged at {reviewed[:12]}'), []
    assert _at(tmp_path, reviewed[:10], head, send, judged) == 0
    assert judged == [reviewed]
    assert send.sent == [{'action': 'merge', 'repo': 'forge.example/owner/alpha', 'pr': 7, 'head': head,
                          'at': reviewed, 'reason': 'review-bot is down'}]  # fmt: skip
    out = capsys.readouterr().out
    assert f'LANDED forge.example/owner/alpha#7 at {reviewed[:12]}' in out
    assert 'stays open' in out


def test_at_a_commit_off_the_head_is_refused_naming_the_cause_and_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _reviewed, head, stray = _moved_branch(tmp_path)
    send = _Recorder()
    assert _at(tmp_path, stray, head, send) == 2
    assert send.sent == []
    err = capsys.readouterr().err
    assert f'{stray[:12]} is not an ancestor of #7 head {head[:12]}' in err
    assert 'Door:' in err


def test_at_the_head_itself_still_sends_the_exact_sha(tmp_path: Path) -> None:
    """v1 #3364: --at equal to the head at view time was collapsed to a PR merge, which landed a later push."""
    _reviewed, head, _stray = _moved_branch(tmp_path)
    send = _Recorder(said='merged')
    assert _at(tmp_path, head, head, send) == 0
    assert [request.get('at') for request in send.sent] == [head]
    assert send.sent[0]['head'] == head


def test_at_is_one_pr_never_a_queue() -> None:
    with pytest.raises(SystemExit):
        merge_main(['1', '2', '--queue', '--reason', 'r', '--at', 'a' * 40], table=_TABLE, send=_Recorder())


def test_a_merge_is_refused_before_sending_while_landing_is_paused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """User ruling D132: the client refuses a paused repository's merge and sends nothing; resumed, it sends."""
    from _forge_state import StateForge  # noqa: PLC0415 -- the stateful forge, read by this test alone

    from dev_lab.dev.forgepause import RESUME_DOOR, pause, paused, resume  # noqa: PLC0415

    forge = StateForge()
    pause(forge, 'the merge job double-merged', by='alice@box')
    send = _Recorder()
    code = merge_main(['7', '--reason', 'r'], cwd=tmp_path, client=cast('Client', forge), table=_TABLE, send=send)
    assert code == 2
    assert send.sent == []
    err = capsys.readouterr().err
    for part in ('LANDING-PAUSED', 'alice@box', 'double-merged', RESUME_DOOR):
        assert part in err
    resume(forge)  # PLANTED CONTROL: resumed, the same forge pauses nothing
    assert paused(forge) is None


def test_open_waits_on_the_bridge_relay_naming_the_wave(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The wave's READY is announced on the session bridge relay of the same machine home (user ruling 2026-12-09)."""
    seen: list[dict] = []
    monkeypatch.setattr(forgebreakglass, 'await_code', lambda _path, **kw: seen.append(kw) or '123456')
    assert wave_main(['open', '--hours', '2', '--max-merges', '3'], table=_TABLE, send=_Recorder(), home=tmp_path,
                     grant_=_Grant()) == 0  # fmt: skip
    assert seen[0]['relay'] == relay_dir(tmp_path)
    assert seen[0]['about'].startswith('breakglass.wave ')


def test_the_integrator_refusal_names_where_the_role_was_looked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refusal that said only "not integrator" hid a role checkout on another task's branch: it names the lookup."""
    monkeypatch.setattr('dev_lab.dev.forgebreakglass.roles', frozenset)
    monkeypatch.setattr('dev_lab.dev.forgebreakglass.looked_for', lambda: 'LOOKED IN the role checkout X')
    assert wave_main(['open', '--preflight'], table=_TABLE, send=_Recorder(), home=tmp_path) == 2
    assert 'LOOKED IN the role checkout X' in capsys.readouterr().err
