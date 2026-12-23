"""``dev_lab.dev.forgework`` -- issue/PR verbs against a REAL loopback server and REAL git repos.

THE SAME DISCIPLINE AS ``test_dev_forge.py``: the evidence is what the SERVER recorded (method, path,
headers, decoded body), never the arguments the test passed. The one substitution is the transport,
which ignores the host it is asked for and connects to loopback -- and RECORDS that host, so the
backend's choice of API host is itself asserted rather than assumed.

Both forges are driven through ONE table of cases, because the claim under test is that the verbs
and the normalized results are identical across backends; only the request shape differs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from _forge_fake import Loopback as _Loopback
from _forge_fake import Recorder as _Recorder
from _forge_fake import answer as _answer
from _forge_fake import client as _client
from _forge_fake import credential_env, serve
from _forge_fake import make_repo as _repo
from _forge_fake import run_git as _run

from dev_lab.dev import _forgework_verbs, branchnotices, forge, forgecred, pradmit, walls
from dev_lab.dev.family.forgefacts import ClientFacts
from dev_lab.dev.forge import Forge, NoCredential
from dev_lab.dev.forgeclaim import forge_now
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeissuepr import issue_and_pr
from dev_lab.dev.forgememo import ReadMemo
from dev_lab.dev.forgepages import ISSUE_PAGE
from dev_lab.dev.forgepr import pr_close
from dev_lab.dev.forgestamp import provenance
from dev_lab.dev.forgework import ACTIONS_BOT, GITEA, GITHUB, Client, Comment, Issue, PullRequest, backend_for
from dev_lab.dev.netverb import Diagnosis, Disposition


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


#: (forge, API host, path prefix, Authorization header) -- the only things that differ per backend.
CASES = (
    pytest.param(Forge('forge.example.org', 'o', 'r'), 'forge.example.org', '/api/v1/repos/o/r', 'token T', id='gitea'),
    pytest.param(Forge('github.com', 'o', 'r'), 'api.github.com', '/repos/o/r', 'Bearer T', id='github'),
)

_ISSUE = {
    'number': 7,
    'title': 'a bug',
    'state': 'open',
    'body': 'it broke',
    'html_url': 'https://x/o/r/issues/7',
    'user': {'login': 'alice'},
}
_PR = {
    'number': 9,
    'title': 'a fix',
    'state': 'open',
    'body': 'fixes it',
    'html_url': 'https://x/o/r/pulls/9',
    'user': {'login': 'alice'},
    'head': {'ref': 'feature'},
    'base': {'ref': 'main'},
}
_NORMAL_ISSUE = Issue(7, 'a bug', 'open', 'it broke', 'https://x/o/r/issues/7', 'alice')


# --------------------------------------------------------------------------------------------
# backend selection


def test_github_com_selects_the_github_backend_and_any_other_host_the_gitea_one() -> None:
    assert backend_for(Forge('github.com', 'o', 'r')) is GITHUB
    assert backend_for(Forge('gitea.example.org', 'o', 'r')) is GITEA
    assert backend_for(Forge('GitHub.com', 'o', 'r')) is GITHUB


@pytest.mark.parametrize(('backend', 'file_form'), [(GITEA, 'src/commit'), (GITHUB, 'blob')])
def test_each_backend_links_a_commit_and_a_file_at_a_commit_in_its_own_form(backend: object, file_form: str) -> None:
    repo, sha = 'https://forge.example.org/o/r', 'a' * 40
    assert backend.commit_url(repo, sha) == f'{repo}/commit/{sha}'
    assert backend.file_url(repo, sha, 'd/x.py') == f'{repo}/{file_form}/{sha}/d/x.py'


@pytest.mark.parametrize('remote', ['https://forge.example.org/o/r.git', 'https://github.com/o/r.git'])
def test_the_token_is_the_git_credential_and_a_token_variable_is_never_read(tmp_path: Path, remote: str) -> None:
    """PLANTED CONTROL: the conventional token variables are set, the credential store is empty -- refused."""
    repo = _repo(tmp_path, remote)
    stored = 'from-git'
    assert client_for(repo, env=credential_env(tmp_path, stored)).token == stored
    empty = tmp_path / 'empty-gitconfig'
    empty.write_text('[credential]\n\thelper = "!f() { :; }; f"\n', encoding='utf-8')
    planted = {'GIT_CONFIG_GLOBAL': str(empty), 'GIT_CONFIG_SYSTEM': str(tmp_path / 'absent')}
    planted |= {'GITEA_TOKEN': 'from-env', 'GH_TOKEN': 'from-env', 'GITHUB_TOKEN': 'from-env'}
    with pytest.raises(NoCredential):
        client_for(repo, env=planted)


# --------------------------------------------------------------------------------------------
# each verb's request shape and normalized result, on both forges


@pytest.mark.parametrize(('forge', 'host', 'root', 'auth'), CASES)
def test_issue_list_reads_page_after_page_until_a_short_one(server, forge, host, root, auth) -> None:
    """A forge serves one page of ISSUE_PAGE: a larger limit reads on until a page comes back short.

    PLANTED CONTROL: the third page is never asked for once the second is short.
    """
    del host, auth
    size = ISSUE_PAGE
    base = '?state=open&type=issues&limit=' if forge.host != 'github.com' else '?state=open&per_page='
    full = [{**_ISSUE, 'number': n} for n in range(size)]
    _answer('GET', f'{root}/issues{base}{size}&page=1', (200, full))
    _answer('GET', f'{root}/issues{base}{size}&page=2', (200, [_ISSUE]))
    listed = _client(forge, _Loopback(server)).issue_list(limit=3 * size)
    assert len(listed) == size + 1
    asked = [r['path'] for r in _Recorder.received]
    assert not any(path.endswith('&page=3') for path in asked), 'CONTROL: a short page ends the read'


@pytest.mark.parametrize(('forge', 'host', 'root', 'auth'), CASES)
def test_issue_list_reads_open_issues_and_drops_pull_requests(server, forge, host, root, auth) -> None:
    query = (
        '?state=open&type=issues&limit=30&page=1' if forge.host != 'github.com' else '?state=open&per_page=30&page=1'
    )
    _answer('GET', f'{root}/issues{query}', (200, [_ISSUE, {**_PR, 'pull_request': {}}]))
    transport = _Loopback(server)
    assert _client(forge, transport).issue_list() == (_NORMAL_ISSUE,)
    assert transport.asked == [host]
    assert _Recorder.received[0]['headers']['Authorization'] == auth


@pytest.mark.parametrize(('forge', 'host', 'root', 'auth'), CASES)
def test_issue_view_create_comment_close_send_one_shape_and_answer_one_shape(server, forge, host, root, auth) -> None:
    _answer('GET', f'{root}/issues/7', (200, _ISSUE))
    _answer('POST', f'{root}/issues', (201, _ISSUE))
    _answer('POST', f'{root}/issues/7/comments', (201, {'id': 3, 'body': 'hi', 'html_url': 'https://x/c/3'}))
    _answer('PATCH', f'{root}/issues/7', (200, {**_ISSUE, 'state': 'closed'}))
    transport = _Loopback(server)
    client = _client(forge, transport)
    assert client.issue_view(7) == _NORMAL_ISSUE
    assert client.issue_create('a bug', 'it broke') == _NORMAL_ISSUE
    assert client.issue_comment(7, 'hi') == Comment(3, 'hi', 'https://x/c/3')
    assert client.issue_close(7).state == 'closed'
    sent = [(r['method'], r['path'], r['body']) for r in _Recorder.received]
    assert sent == [
        ('GET', f'{root}/issues/7', None),
        ('POST', f'{root}/issues', {'title': 'a bug', 'body': 'it broke'}),
        ('POST', f'{root}/issues/7/comments', {'body': 'hi'}),
        ('PATCH', f'{root}/issues/7', {'state': 'closed'}),
    ]
    assert set(transport.asked) == {host}
    assert {r['headers']['Authorization'] for r in _Recorder.received} == {auth}


@pytest.mark.parametrize(('forge', 'host', 'root', 'auth'), CASES)
def test_pr_create_and_view(server, forge, host, root, auth) -> None:
    _answer('POST', f'{root}/pulls', (201, _PR))
    _answer('GET', f'{root}/pulls/9', (200, _PR))
    transport = _Loopback(server)
    client = _client(forge, transport)
    expected = PullRequest(9, 'a fix', 'open', 'fixes it', 'https://x/o/r/pulls/9', 'alice', 'feature', 'main')
    assert client.pr_create('a fix', 'fixes it', head='feature', base='main', draft=False) == expected
    assert client.pr_view(9) == expected
    assert _Recorder.received[0]['body'] == {'title': 'a fix', 'body': 'fixes it', 'head': 'feature', 'base': 'main'}
    assert set(transport.asked) == {host}
    assert _Recorder.received[1]['headers']['Authorization'] == auth
    _answer('POST', f'{root}/pulls', (201, _PR))
    client.pr_create('a fix', 'fixes it', head='feature', base='main', draft=True)  # D53: each forge's own draft
    drafted = _Recorder.received[-1]['body']
    if forge.host == 'github.com':
        assert (drafted['title'], drafted['draft']) == ('a fix', True)
    else:
        assert (drafted['title'], 'draft' in drafted) == ('WIP: a fix', False), 'Gitea 1.27 has no draft field'


@pytest.mark.parametrize(
    ('forge', 'root'),
    [(Forge('forge.example.org', 'o', 'r'), '/api/v1/repos/o/r'), (Forge('github.com', 'o', 'r'), '/repos/o/r')],
)
def test_pr_list_prints_open_pulls_filters_by_head_and_an_empty_listing_prints_nothing(
    server, forge, root, tmp_path: Path, capsys
) -> None:
    """``forge pr list`` (#1076): every page read, ``--head`` keeps only that branch's pulls.

    PLANTED CONTROLS: the other head's pull is absent under ``--head``; a full first page forces page 2;
    an empty listing prints nothing and still exits 0.
    """
    remote = 'https://github.com/o/r.git' if forge.host == 'github.com' else 'https://forge.example.org/o/r.git'
    repo, env = _repo(tmp_path, remote), credential_env(tmp_path)
    size = 'per_page' if forge.host == 'github.com' else 'limit'
    full = [{**_PR, 'number': 100 + n, 'head': {'ref': f'lane/{n}'}} for n in range(50)]
    _answer('GET', f'{root}/pulls?state=open&{size}=50&page=1', (200, full))
    _answer('GET', f'{root}/pulls?state=open&{size}=50&page=2', (200, [_PR]))

    def listed(*argv: str) -> list[dict]:
        assert issue_and_pr(['pr', 'list', *argv, '--json'], cwd=repo, env=env, transport=_Loopback(server)) == 0
        return json.loads(capsys.readouterr().out)

    every = listed('--limit', '100')
    assert [one['number'] for one in every] == [9, *range(100, 150)], 'both pages, lowest number first'
    assert [(one['number'], one['head'], one['base']) for one in listed('--head', 'feature')] == [
        (9, 'feature', 'main')
    ]
    assert issue_and_pr(['pr', 'list', '--head', 'feature'], cwd=repo, env=env, transport=_Loopback(server)) == 0
    assert capsys.readouterr().out.strip() == '#9 [open] feature -> main  a fix  https://x/o/r/pulls/9'
    assert issue_and_pr(['pr', 'list', '--head', 'nobody'], cwd=repo, env=env, transport=_Loopback(server)) == 0
    assert capsys.readouterr().out == ''
    _answer('GET', f'{root}/pulls?state=closed&{size}=50&page=1', (200, []))
    assert issue_and_pr(['pr', 'list', '--state', 'closed'], cwd=repo, env=env, transport=_Loopback(server)) == 0
    assert capsys.readouterr().out == ''


@pytest.mark.parametrize(
    ('forge', 'root'),
    [(Forge('forge.example.org', 'o', 'r'), '/api/v1/repos/o/r'), (Forge('github.com', 'o', 'r'), '/repos/o/r')],
)
def test_pr_list_shows_every_open_pull_or_says_what_it_cut_and_never_hands_data_a_short_list(
    server, forge, root, tmp_path: Path, capsys
) -> None:
    """MEASURED 2026-12-01 (57 open on a consumer): ``pr list`` cut at a default of 30 and said nothing.

    A planted forge holds 57 open pulls, more than one page. The default lists all 57, on both forges; ``--limit 30``
    shows 30 and says ``30 of 57``; the same cut read as data (``--json``) is refused and prints no list.
    PLANTED CONTROL: a ``--limit`` that cuts nothing is silent and whole, as data too.
    """
    remote = 'https://github.com/o/r.git' if forge.host == 'github.com' else 'https://forge.example.org/o/r.git'
    repo, env = _repo(tmp_path, remote), credential_env(tmp_path)
    size = 'per_page' if forge.host == 'github.com' else 'limit'
    held = [{**_PR, 'number': 100 + n, 'head': {'ref': f'lane/{n}'}} for n in range(57)]
    _answer('GET', f'{root}/pulls?state=open&{size}=50&page=1', (200, held[:50]))
    _answer('GET', f'{root}/pulls?state=open&{size}=50&page=2', (200, held[50:]))

    def run(*argv: str) -> tuple[int, str, str]:
        code = issue_and_pr(['pr', 'list', *argv], cwd=repo, env=env, transport=_Loopback(server))
        said = capsys.readouterr()
        return code, said.out, said.err

    code, out, err = run('--json')
    assert (code, err) == (0, '')
    assert [one['number'] for one in json.loads(out)] == list(range(100, 157)), 'every open pull, both pages'
    code, out, err = run()
    assert (code, len(out.splitlines()), err) == (0, 57, '')
    code, out, err = run('--limit', '30')
    assert (code, len(out.splitlines())) == (0, 30)
    assert '[forge] pr list: 30 of 57 open pull requests shown' in err
    assert '--limit' in err, 'the line names the flag that shows the rest'
    code, out, err = run('--limit', '30', '--json')
    assert (code, out) == (1, ''), 'a cut list is never handed over as data'
    assert 'pr list: 30 of 57 open pull requests would be listed' in err
    code, out, err = run('--limit', '57', '--json')
    assert (code, err, len(json.loads(out))) == (0, '', 57)
    facts = ClientFacts(Client(forge, 'tok', transport=_Loopback(server)))
    assert (len(facts.open_pulls()), facts.unread) == (57, []), 'the family watch reads every open pull too'


def test_github_requests_carry_the_headers_its_api_demands(server) -> None:
    _answer('GET', '/repos/o/r/issues/7', (200, _ISSUE))
    _client(Forge('github.com', 'o', 'r'), _Loopback(server)).issue_view(7)
    headers = _Recorder.received[0]['headers']
    assert headers['Accept'] == 'application/vnd.github+json'
    assert headers['User-Agent']


@pytest.mark.parametrize(
    ('forge', 'root'),
    [(Forge('f.example', 'o', 'r'), '/api/v1/repos/o/r'), (Forge('github.com', 'o', 'r'), '/repos/o/r')],
)
def test_every_request_names_dev_lab_its_host_and_its_repo(server, forge, root, monkeypatch) -> None:
    """The forge's log attributes load (2026-10-24: 9425 requests in 10 min, none naming who sent them)."""
    monkeypatch.setenv('HARNESS_MACHINE', 'login7')
    _answer('GET', f'{root}/issues/7', (200, _ISSUE))
    _client(forge, _Loopback(server)).issue_view(7)
    agent = _Recorder.received[0]['headers']['User-Agent']
    assert agent.startswith('dev-lab (')
    assert '@login7; o/r)' in agent


# --------------------------------------------------------------------------------------------
# retry, then report -- netverb's diagnosis vocabulary, over HTTP


def test_a_transient_5xx_is_retried_and_recovers(server) -> None:
    _answer('GET', '/api/v1/repos/o/r/issues/7', (502, {'message': 'bad gateway'}), (200, _ISSUE))
    assert _client(Forge('f.example', 'o', 'r'), _Loopback(server)).issue_view(7) == _NORMAL_ISSUE
    assert len(_Recorder.received) == 2


def test_an_answered_refusal_is_not_retried_and_is_reported_with_its_diagnosis(server) -> None:
    _answer('POST', '/api/v1/repos/o/r/issues', (422, {'message': 'title is required'}))
    with pytest.raises(ForgeCallFailed, match='REFUSED') as caught:
        _client(Forge('f.example', 'o', 'r'), _Loopback(server)).issue_create('', '')
    assert len(_Recorder.received) == 1
    assert caught.value.report.disposition is Disposition.REFUSED
    assert caught.value.report.diagnosis is Diagnosis.FORGE_REFUSED
    assert 'title is required' in caught.value.report.attempts[-1].output


def test_a_failure_that_never_clears_stops_at_the_bound(server) -> None:
    _answer('GET', '/api/v1/repos/o/r/issues/7', (503, {'message': 'down'}))
    with pytest.raises(ForgeCallFailed) as caught:
        _client(Forge('f.example', 'o', 'r'), _Loopback(server)).issue_view(7)
    assert caught.value.report.disposition is Disposition.EXHAUSTED
    assert len(_Recorder.received) == 3


_STATUSES = '/api/v1/repos/o/r/statuses/abc'
_INVALID = {'message': 'invalid username, password or token'}


@pytest.mark.parametrize('code', [401, 403])
def test_a_refusal_whose_credential_still_authenticates_is_retried_and_names_no_re_store(server, code) -> None:
    """PLANTED CONTROL, the 2026-10-18 incident: one 401 while GET /user authenticates is not a bad credential."""
    _answer('GET', _STATUSES, (code, _INVALID), (200, []))
    _answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    assert _client(Forge('f.example', 'o', 'r'), _Loopback(server)).call('GET', _STATUSES) == []
    _answer('GET', _STATUSES, (code, _INVALID))
    with pytest.raises(ForgeCallFailed) as caught:
        _client(Forge('f.example', 'o', 'r'), _Loopback(server)).call('GET', _STATUSES)
    assert not caught.value.credential_refused
    assert caught.value.report.disposition is Disposition.EXHAUSTED
    assert 'auth login' not in str(caught.value)
    assert 'credential authenticates' in str(caught.value)
    assert 'retrying cannot change' not in str(caught.value)


_NOT_ADMIN = {'message': 'user should be an owner or a collaborator with admin write of a repository'}


def test_a_403_whose_credential_authenticates_is_a_permission_refusal_said_once(server) -> None:
    """2026-11-10: a push-only account read ``branch_protections``; three retries then "transient" misled."""
    _answer('GET', _STATUSES, (403, _NOT_ADMIN), (200, []))
    _answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    with pytest.raises(ForgeCallFailed) as caught:
        _client(Forge('f.example', 'o', 'r'), _Loopback(server)).call('GET', _STATUSES)
    said = str(caught.value)
    assert caught.value.report.diagnosis is Diagnosis.PERMISSION_REFUSED
    assert len(caught.value.report.attempts) == 1, 'an answered permission refusal is never retried'
    assert not caught.value.credential_refused
    assert caught.value.final is None, 'a missing grant is the account, not the call: a queued post stays queued'
    assert 'admin write of a repository' in said, "the forge's own reason is named"
    assert 'grant' in said
    assert 'admin account' in said
    assert 'transient' not in said
    assert 'auth login' not in said


@pytest.mark.parametrize('answer', [(502, {'message': 'bad gateway'}), (401, _INVALID), (403, _INVALID)])
def test_a_5xx_or_an_auth_glitch_stays_transient_beside_a_permission_refusal(server, answer) -> None:
    """PLANTED CONTROL: only an answered 403 naming no credential fault is a permission refusal."""
    _answer('GET', _STATUSES, answer)
    _answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    with pytest.raises(ForgeCallFailed) as caught:
        _client(Forge('f.example', 'o', 'r'), _Loopback(server)).call('GET', _STATUSES)
    assert caught.value.report.diagnosis is not Diagnosis.PERMISSION_REFUSED
    assert caught.value.report.disposition is Disposition.EXHAUSTED


def _oauth_basic(secret: str) -> str:
    return 'Basic ' + base64.b64encode(f'oauth2:{secret}'.encode()).decode()


def _stored_client(server, tmp_path: Path, monkeypatch, fresh: str = 'fresh') -> Client:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    monkeypatch.setattr(forge, 'credential_for', lambda *_a, **_kw: ('oauth2', 'stale'))
    monkeypatch.setattr(forgecred, '_refresh_support', lambda *_a, **_kw: '')

    def provider_fill(*_args: object, **_kwargs: object) -> tuple[str, str]:
        if not fresh:
            msg = 'planted provider returned no credential'
            raise NoCredential(msg)
        return 'oauth2', fresh

    monkeypatch.setattr(forgecred, 'credential_for', provider_fill)
    client = client_for(repo, transport=_Loopback(server))
    client.sleep = lambda _s: None
    return client


def test_a_token_handed_over_by_file_is_the_clients_credential_not_the_env(tmp_path) -> None:
    """F-d61706393b50: the review door's client takes its job token from the file, with no env token at all."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    env = {'GITHUB_ACTIONS': 'true', 'GITEA_ACTIONS': 'true'}  # a job, but no GITHUB_TOKEN in its env
    handed = 'from-file'
    assert client_for(repo, env=env, token=handed).token == handed
    planted = client_for(repo, env={**env, 'GITHUB_TOKEN': 'from-env'}, token=handed)
    assert planted.token == handed, 'PLANTED CONTROL: an env token never outranks the handed-over one'


def test_a_verified_provider_refreshes_without_reject_and_the_call_answers(server, tmp_path, monkeypatch) -> None:
    """A verified native refresh supplies a new credential; no erase is necessary."""
    _Recorder.accept = lambda header: header == _oauth_basic('fresh')
    _answer('GET', _STATUSES, (200, []))
    assert _stored_client(server, tmp_path, monkeypatch).call('GET', _STATUSES) == []
    assert _Recorder.received[0]['headers']['Authorization'] == _oauth_basic('stale')
    assert _Recorder.received[-1]['headers']['Authorization'] == _oauth_basic('fresh')


@pytest.mark.parametrize('code', [401, 403])
def test_a_refusal_that_survives_the_refresh_is_refused_and_never_names_a_re_login(
    server, tmp_path, monkeypatch, code
) -> None:
    _answer('GET', _STATUSES, (code, _INVALID))
    _answer('GET', '/api/v1/user', (401, _INVALID))
    with pytest.raises(ForgeCallFailed) as caught:
        _stored_client(server, tmp_path, monkeypatch).call('GET', _STATUSES)
    assert caught.value.credential_refused
    assert caught.value.report.disposition is Disposition.REFUSED
    assert 'auth login' not in str(caught.value)
    assert 'refresh' in str(caught.value)


def test_a_provider_with_no_new_credential_keeps_the_original_without_an_erasure_claim(
    server, tmp_path, monkeypatch
) -> None:
    """Ruling 2026-10-18: a credential EXISTED, so the remedy is a retry and ``auth status``, never ``auth login``."""
    _Recorder.accept = lambda _header: False
    with pytest.raises(ForgeCallFailed) as caught:
        _stored_client(server, tmp_path, monkeypatch, fresh='').call('GET', _STATUSES)
    assert caught.value.credential_refused
    assert 'auth login' not in str(caught.value)
    assert 'auth status' in str(caught.value)
    assert 'no erase was requested' in str(caught.value)


# --------------------------------------------------------------------------------------------
# a create whose response was LOST is not created twice


_DROPPED = (None, None)
_ME = (200, {'login': 'alice'})


def _ago(seconds: float) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


def _posts(path: str) -> int:
    return sum(1 for r in _Recorder.received if r['method'] == 'POST' and r['path'] == path)


@pytest.mark.parametrize(('forge', 'host', 'root', 'auth'), CASES)
def test_an_issue_that_landed_before_its_response_was_lost_is_returned_not_recreated(
    server, forge, host, root, auth
) -> None:
    del host, auth  # the shared case table; only the API root differs for this claim
    landed = {**_ISSUE, 'created_at': _ago(20)}
    _answer('POST', f'{root}/issues', _DROPPED, (201, {**_ISSUE, 'number': 8}))
    _answer('GET', f'{root.split("/repos/")[0]}/user', _ME)
    _answer('GET', f'{root}/issues', (200, [{**landed, 'number': 6, 'title': 'other'}, landed]))
    assert _client(forge, _Loopback(server)).issue_create('a bug', 'it broke') == _NORMAL_ISSUE
    assert _posts(f'{root}/issues') == 1, 'the retry re-created an issue the server had already applied'


def test_a_comment_and_a_pr_that_landed_are_returned_not_recreated(server) -> None:
    root = '/api/v1/repos/o/r'
    comment = {'id': 3, 'body': '[m · a]\n\nhi', 'html_url': 'u', 'user': {'login': 'alice'}, 'created_at': _ago(5)}
    _answer('POST', f'{root}/issues/7/comments', _DROPPED, (201, {**comment, 'id': 4}))
    _answer('POST', f'{root}/pulls', _DROPPED, (201, {**_PR, 'number': 10}))
    _answer('GET', '/api/v1/user', _ME)
    _answer('GET', f'{root}/issues/7/comments', (200, [comment]))
    _answer('GET', f'{root}/pulls', (200, [{**_PR, 'body': '[m · a]\n\nfixes it', 'created_at': _ago(5)}]))
    client = _client(Forge('f.example', 'o', 'r'), _Loopback(server), stamp='[m · a]')
    assert client.issue_comment(7, 'hi').id == 3
    assert client.pr_create('a fix', 'fixes it', head='feature', base='main', draft=False).number == 9
    assert _posts(f'{root}/issues/7/comments') == 1
    assert _posts(f'{root}/pulls') == 1


def test_a_lost_create_with_no_matching_object_is_retried(server) -> None:
    """THE CONTROL: an old twin, another author's twin, or a different body is NOT the lost create."""
    root = '/api/v1/repos/o/r'
    stale = {**_ISSUE, 'created_at': _ago(3600)}
    theirs = {**_ISSUE, 'user': {'login': 'bob'}, 'created_at': _ago(5)}
    edited = {**_ISSUE, 'body': 'it broke badly', 'created_at': _ago(5)}
    _answer('POST', f'{root}/issues', _DROPPED, (201, _ISSUE))
    _answer('GET', '/api/v1/user', _ME)
    _answer('GET', f'{root}/issues', (200, [stale, theirs, edited]))
    assert _client(Forge('f.example', 'o', 'r'), _Loopback(server)).issue_create('a bug', 'it broke') == _NORMAL_ISSUE
    assert _posts(f'{root}/issues') == 2


def test_a_lost_create_that_cannot_be_checked_is_reported_not_blindly_retried(server) -> None:
    root = '/api/v1/repos/o/r'
    _answer('POST', f'{root}/issues', _DROPPED, (201, _ISSUE))
    _answer('GET', '/api/v1/user', (403, {'message': 'token lacks read:user'}))
    with pytest.raises(ForgeCallFailed):
        _client(Forge('f.example', 'o', 'r'), _Loopback(server)).issue_create('a bug', 'it broke')
    assert _posts(f'{root}/issues') == 1, 'a create nobody could check for was sent again'


# --------------------------------------------------------------------------------------------
# provenance


def test_provenance_names_machine_agent_and_branch_when_both_vars_are_set(tmp_path: Path) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git', branch='lane-x')
    env = {'HARNESS_MACHINE': 'host-a', 'HARNESS_AGENT': 'claude'}
    assert provenance(repo, env) == '[host-a · claude · lane-x]'


def test_no_provenance_without_both_vars(tmp_path: Path) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    assert provenance(repo, {}) is None
    assert provenance(repo, {'HARNESS_MACHINE': 'host-a'}) is None
    assert provenance(repo, {'HARNESS_MACHINE': 'host-a', 'HARNESS_AGENT': ''}) is None


def test_a_detached_head_omits_the_branch(tmp_path: Path) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    _run(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x')
    _run(repo, 'checkout', '-q', '--detach')
    assert provenance(repo, {'HARNESS_MACHINE': 'host-a', 'HARNESS_AGENT': 'codex'}) == '[host-a · codex]'


def test_the_stamp_prefixes_every_created_body_and_comment_and_nothing_else(server) -> None:
    root = '/api/v1/repos/o/r'
    _answer('POST', f'{root}/issues', (201, _ISSUE))
    _answer('POST', f'{root}/issues/7/comments', (201, {'id': 3, 'body': 'x', 'html_url': 'u'}))
    _answer('POST', f'{root}/pulls', (201, _PR))
    _answer('PATCH', f'{root}/issues/7', (200, _ISSUE))
    client = _client(Forge('f.example', 'o', 'r'), _Loopback(server), stamp='[m · a · b]')
    client.issue_create('t', 'body')
    client.issue_comment(7, 'note')
    client.pr_create('t', 'desc', head='b', base='main', draft=False)
    client.issue_close(7)
    bodies = [r['body'] for r in _Recorder.received]
    assert bodies[0]['body'] == '[m · a · b]\n\nbody'
    assert bodies[1]['body'] == '[m · a · b]\n\nnote'
    assert bodies[2]['body'] == '[m · a · b]\n\ndesc'
    assert bodies[3] == {'state': 'closed'}


# --------------------------------------------------------------------------------------------
# the CLI door


def test_the_cli_prints_the_normalized_result_as_json(server, tmp_path: Path, capsys) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    _answer('GET', '/api/v1/repos/o/r/issues/7', (200, _ISSUE))
    env = credential_env(tmp_path)
    code = issue_and_pr(['issue', 'view', '7', '--json'], cwd=repo, env=env, transport=_Loopback(server))
    assert code == 0
    assert json.loads(capsys.readouterr().out)['number'] == 7


def test_issue_view_prints_the_thread_each_comment_with_author_and_time(server, tmp_path: Path, capsys) -> None:
    """v1 #442: a bare ``issue view N`` showed only the title line; the comments are what a reader came for."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    _answer('GET', '/api/v1/repos/o/r/issues/7', (200, _ISSUE))
    raw = [
        {'id': n, 'body': f'note {n}', 'user': {'login': who}, 'created_at': f'2026-11-30T1{n}:00:00Z'}
        for n, who in ((1, 'alice'), (2, 'bob'))
    ]
    _answer('GET', '/api/v1/repos/o/r/issues/7/comments', (200, raw))
    env = credential_env(tmp_path)
    assert issue_and_pr(['issue', 'view', '7'], cwd=repo, env=env, transport=_Loopback(server)) == 0
    out = capsys.readouterr().out
    assert out.index('#7 [open] a bug') < out.index('#1 alice 2026-11-30T11:00:00Z') < out.index('note 1')
    assert out.index('note 1') < out.index('#2 bob 2026-11-30T12:00:00Z') < out.index('note 2')


def test_the_cli_stamps_from_the_environment(server, tmp_path: Path, capsys) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git', branch='lane')
    _answer('POST', '/api/v1/repos/o/r/issues/7/comments', (201, {'id': 1, 'body': 'b', 'html_url': 'u'}))
    env = credential_env(tmp_path) | {'HARNESS_MACHINE': 'g', 'HARNESS_AGENT': 'claude'}
    assert (
        issue_and_pr(['issue', 'comment', '7', '--body', 'hello'], cwd=repo, env=env, transport=_Loopback(server)) == 0
    )
    assert _Recorder.received[-1]['body'] == {'body': '[g · claude · lane]\n\nhello'}
    assert 'u' in capsys.readouterr().out


def test_a_standby_comment_this_session_posts_is_recorded_for_the_stop_hook(server, tmp_path: Path) -> None:
    """STANDBY-IS-RESTING: the forge door records this session's standby post; an ordinary comment records none."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git', branch='lane')
    env = credential_env(tmp_path) | {'CLAUDE_CODE_SESSION_ID': 'session-standby'}
    for body in ('just progress', 'standby: queue empty -- waiting on the integrator'):
        _answer('POST', '/api/v1/repos/o/r/issues/7/comments', (201, {'id': 1, 'body': body, 'html_url': 'u7'}))
        assert (
            issue_and_pr(['issue', 'comment', '7', '--body', body], cwd=repo, env=env, transport=_Loopback(server)) == 0
        )
        assert walls.resting(repo, 'session-standby') is body.startswith('standby:')


def test_the_cli_reports_a_refusal_and_exits_nonzero(server, tmp_path: Path, capsys) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    _answer('GET', '/api/v1/repos/o/r/pulls/9', (404, {'message': 'nope'}))
    assert issue_and_pr(['pr', 'view', '9'], cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 1
    assert 'REFUSED' in capsys.readouterr().err


def test_the_forge_module_is_the_cli_door() -> None:
    """``python -m dev_lab.dev.forge`` reaches these verbs, in a fresh interpreter."""
    done = subprocess.run(
        [sys.executable, '-m', 'dev_lab.dev.forge', 'issue', '--help'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert all(verb in done.stdout for verb in ('list', 'view', 'create', 'comment', 'close'))


def test_the_forge_clock_is_the_date_the_forge_answered_with_not_the_hosts(server) -> None:
    """PLANTED CONTROL: the forge's Date is a year from this host's clock; a lease is judged on the forge's."""
    _Recorder.date = 'Sat, 10 Oct 2026 12:00:00 GMT'
    _answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    built = _client(Forge('forge.example.org', 'o', 'r'), _Loopback(server))
    built.clock = lambda: datetime(2027, 10, 10, tzinfo=UTC)
    assert forge_now(built) == datetime(2026, 10, 10, 12, tzinfo=UTC), 'read from an answer, never the host'
    _Recorder.date = 'Sat, 10 Oct 2026 12:05:00 GMT'
    built.whoami()
    assert forge_now(built) == datetime(2026, 10, 10, 12, 5, tzinfo=UTC), 'the latest answer is the clock'


def test_the_forge_clock_is_asked_even_when_the_pass_memo_holds_the_user(server) -> None:
    """A later client in a poller pass reads the forge's clock from the forge, not from the pass memo.

    2026-11-06: its ``whoami`` was answered from the memo, so it never saw a Date and every acme-consumer integration
    step raised "answered without a Date header" -- no tests/security was posted.

    PLANTED CONTROL: the client that filled the memo was asked, so its clock was read from that answer.
    """
    _Recorder.date = 'Sat, 10 Oct 2026 12:00:00 GMT'
    _answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    memo, forge = ReadMemo(), Forge('forge.example.org', 'o', 'r')
    first = _client(forge, _Loopback(server))
    first.memo = memo
    assert forge_now(first) == datetime(2026, 10, 10, 12, tzinfo=UTC)
    _Recorder.date = 'Sat, 10 Oct 2026 12:07:00 GMT'
    later = _client(forge, _Loopback(server))
    later.memo = memo
    assert forge_now(later) == datetime(2026, 10, 10, 12, 7, tzinfo=UTC), 'asked of the forge, never the memo'
    assert later.memo is memo, "the memo is the pass's again once the clock was read"


def test_download_returns_the_raw_bytes_with_the_credential_and_a_refusal_raises(server) -> None:
    """PLANTED CONTROL: the same call on a path the server does not hold raises instead of returning a body."""
    forge = Forge('forge.example.org', 'o', 'r')
    transport = _Loopback(server)
    _answer('GET', '/attachments/u1', (200, {'k': 1}))
    got = _client(forge, transport).download('https://forge.example.org/attachments/u1')
    assert got == json.dumps({'k': 1}).encode()
    assert _Recorder.received[-1]['headers']['Authorization'] == 'token T'
    assert transport.asked[-1] == 'forge.example.org'
    with pytest.raises(ForgeCallFailed):
        _client(forge, transport).download('https://forge.example.org/attachments/absent')


def test_download_follows_a_redirect_without_the_credential(server) -> None:
    """GitHub's artifact zip answers 302 to a signed storage URL: followed, and the token never leaves the forge.

    PLANTED CONTROL: the first request carried the credential; the redirected one carries none.
    """
    transport = _Loopback(server)
    _answer('GET', '/repos/o/r/actions/artifacts/5/zip', (302, 'https://blob.example.net/a.zip?sig=s'))
    _answer('GET', '/a.zip?sig=s', (200, {'k': 1}))
    got = _client(Forge('github.com', 'o', 'r'), transport).download('/repos/o/r/actions/artifacts/5/zip')
    assert got == json.dumps({'k': 1}).encode()
    first, second = _Recorder.received[-2:]
    assert (first['headers']['Authorization'], 'Authorization' in second['headers']) == ('Bearer T', False)
    assert transport.asked[-2:] == ['api.github.com', 'blob.example.net']


def test_the_credential_never_leaves_the_forges_own_hosts(server) -> None:
    """Review of #2079: a URL naming another host carried the forge token to it on the first hop.

    PLANTED CONTROL: the forge's own hosts -- Gitea's one host; GitHub's web, API and upload hosts -- still carry it.
    """
    transport = _Loopback(server)
    _answer('GET', '/x.json.gz', (200, {'k': 1}))
    _client(Forge('forge.example.org', 'o', 'r'), transport).download('https://attacker.example/x.json.gz')
    assert 'Authorization' not in _Recorder.received[-1]['headers']
    assert transport.asked[-1] == 'attacker.example'
    for own, url, auth in (
        (Forge('forge.example.org', 'o', 'r'), 'https://forge.example.org/x.json.gz', 'token T'),
        (Forge('github.com', 'o', 'r'), 'https://github.com/x.json.gz', 'Bearer T'),
        (Forge('github.com', 'o', 'r'), 'https://api.github.com/x.json.gz', 'Bearer T'),
        (Forge('github.com', 'o', 'r'), 'https://uploads.github.com/x.json.gz', 'Bearer T'),
    ):
        _client(own, transport).download(url)
        assert _Recorder.received[-1]['headers']['Authorization'] == auth, url


def test_download_refuses_an_endless_redirect(server) -> None:
    _answer('GET', '/loop', (302, '/loop'))
    with pytest.raises(ForgeCallFailed):
        _client(Forge('forge.example.org', 'o', 'r'), _Loopback(server)).download('https://forge.example.org/loop')


def test_pr_create_never_refuses_and_records_its_advice_on_the_pr(server, tmp_path: Path, capsys, monkeypatch) -> None:
    """NO-STACKED-PRS advises, never block. PLANTED CONTROL: no advice adds nothing."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    argv = ['pr', 'create', '--title', 't', '--body', 'b', '--head', 'pr/b', '--base', 'integrate/main']
    line = 'stacked on open PR #7 (pr/a) (NO-STACKED-PRS)'
    for said, expected in (((line,), True), ((), False)):
        monkeypatch.setattr(pradmit, 'create_advice', lambda *_a, said=said, **_k: said)
        _answer('POST', '/api/v1/repos/o/r/pulls', (201, _PR))
        assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 0
        assert (f'Admission: {line}' in str(_Recorder.received[-1])) is expected
        assert (line in capsys.readouterr().err) is expected


def test_pr_create_prints_the_heads_open_notices_for_this_session(server, tmp_path: Path, capsys, monkeypatch) -> None:
    """FORGE NOTICES at ``pr create`` (branchnotices). PLANTED CONTROL: no notice, nothing printed; exit 0 both."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    argv = ['pr', 'create', '--title', 't', '--head', 'pr/b', '--base', 'integrate/main']
    env = credential_env(tmp_path) | {'CLAUDE_CODE_SESSION_ID': 's1'}
    asked: list[tuple[list[str], str]] = []
    monkeypatch.setattr(pradmit, 'create_advice', lambda *_a, **_k: ())
    monkeypatch.setattr(
        branchnotices, 'report', lambda _r, heads, session, **_k: asked.append((heads, session)) or 'NOTICE-LINE'
    )
    _answer('POST', '/api/v1/repos/o/r/pulls', (201, _PR))
    assert issue_and_pr(argv, cwd=repo, env=env, transport=_Loopback(server)) == 0
    assert asked == [(['pr/b'], 'claude:s1')]
    assert 'NOTICE-LINE' in capsys.readouterr().err
    monkeypatch.setattr(branchnotices, 'report', lambda *_a, **_k: '')
    assert issue_and_pr(argv, cwd=repo, env=env, transport=_Loopback(server)) == 0
    assert 'NOTICE-LINE' not in capsys.readouterr().err


def test_pr_create_opens_a_draft_by_default_and_prints_the_ready_door(
    server, tmp_path: Path, capsys, monkeypatch
) -> None:
    """DRAFT-UNTIL-READY (D53): the DOOR sets the default. PLANTED CONTROL: ``--ready`` opens it ready."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    argv = ['pr', 'create', '--title', 't', '--head', 'pr/b', '--base', 'integrate/main']
    monkeypatch.setattr(pradmit, 'create_advice', lambda *_a, **_k: ())
    monkeypatch.setattr(branchnotices, 'report', lambda *_a, **_k: '')
    for extra, title in (([], 'WIP: t'), (['--ready'], 't')):
        _answer('POST', '/api/v1/repos/o/r/pulls', (201, {**_PR, 'title': title}))
        assert issue_and_pr([*argv, *extra], cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 0
        assert _Recorder.received[-1]['body']['title'] == title
        out = capsys.readouterr().out
        drafted = 'as a DRAFT: nothing reviews or merges it until `python -m dev_lab.dev.forge pr ready 9`'
        assert (drafted in out) is (not extra)


def test_whoami_always_asks_the_forge_and_only_github_names_the_actions_bot(server) -> None:
    """D11, F-e4d5c529db40: a client BUILT as the bot (a PAT in GITHUB_TOKEN) is whoever the forge says it is.

    PLANTED CONTROL: GitHub's own integration refusal of ``/user`` -- a real job token -- is the Actions bot.
    """

    def sleep(_s: float) -> None:
        return None

    _answer('GET', '/api/v1/user', (200, {'login': 'maintainer'}))
    pat = Client(
        Forge('forge.example.org', 'o', 'r'), 'T', transport=_Loopback(server), username=ACTIONS_BOT, sleep=sleep
    )
    assert pat.whoami() == 'maintainer'
    refused = (403, {'message': 'Resource not accessible by integration'})
    _answer('GET', '/user', *([refused] * 5))
    job = Client(Forge('github.com', 'o', 'r'), 'T', transport=_Loopback(server), sleep=sleep)
    assert job.whoami() == ACTIONS_BOT
    _answer('GET', '/user', (200, {'login': 'maintainer'}))
    assert job.whoami() == 'maintainer', 'a PAT can read /user, so it is its user'


def test_pull_diff_asks_each_forge_for_its_own_raw_diff(server) -> None:
    """Gitea: ``pulls/{n}.diff``; GitHub: ``pulls/{n}`` asked for the diff media type. PLANTED CONTROL: a 404 raises."""
    gitea, github = Forge('forge.example.org', 'o', 'r'), Forge('github.com', 'o', 'r')
    _answer('GET', '/api/v1/repos/o/r/pulls/7.diff', (200, 'diff --git a/x b/x'))
    assert _client(gitea, _Loopback(server)).pull_diff(7) == '"diff --git a/x b/x"'  # the fake JSON-encodes
    assert _Recorder.received[-1]['headers']['Accept'] == 'text/plain'
    _answer('GET', '/repos/o/r/pulls/7', (200, 'd'))
    assert _client(github, _Loopback(server)).pull_diff(7) == '"d"'
    assert _Recorder.received[-1]['headers']['Accept'] == 'application/vnd.github.diff'
    with pytest.raises(ForgeCallFailed):
        _client(gitea, _Loopback(server)).pull_diff(8)


# --------------------------------------------------------------------------------------------
# the pass-scoped read memo (2026-11-04: the poller re-read each head's statuses once per step)


def _gets(path: str) -> int:
    return sum(1 for r in _Recorder.received if r['method'] == 'GET' and r['path'] == path)


def test_a_memo_answers_a_repeated_read_from_the_first_answer(server) -> None:
    """Five steps reading one head's statuses in one pass cost one request, not five."""
    _answer('GET', _STATUSES, *[(200, [{'id': 1, 'context': 'tests/x'}])] * 5)
    client = _client(Forge('f.example', 'o', 'r'), _Loopback(server))
    client.memo = ReadMemo()
    read = [client.call('GET', _STATUSES) for _ in range(5)]
    assert _gets(_STATUSES) == 1
    assert all(one == [{'id': 1, 'context': 'tests/x'}] for one in read)


def test_a_memo_hands_out_copies_so_a_caller_cannot_edit_the_next_answer(server) -> None:
    _answer('GET', _STATUSES, (200, [{'id': 1}]))
    client = _client(Forge('f.example', 'o', 'r'), _Loopback(server))
    client.memo = ReadMemo()
    client.call('GET', _STATUSES).append({'id': 2})
    assert client.call('GET', _STATUSES) == [{'id': 1}]


def test_a_write_through_the_memo_forgets_every_read_so_the_next_read_sees_it(server) -> None:
    _answer('GET', _STATUSES, (200, []), (200, [{'id': 1}]))
    _answer('POST', _STATUSES, (201, {'id': 1}))
    client = _client(Forge('f.example', 'o', 'r'), _Loopback(server))
    client.memo = ReadMemo()
    assert client.call('GET', _STATUSES) == []
    client.call('POST', _STATUSES, {'state': 'success'})
    assert client.call('GET', _STATUSES) == [{'id': 1}]
    assert _gets(_STATUSES) == 2


def test_planted_control_without_a_memo_every_read_is_a_request(server) -> None:
    _answer('GET', _STATUSES, *[(200, [])] * 3)
    client = _client(Forge('f.example', 'o', 'r'), _Loopback(server))
    for _ in range(3):
        client.call('GET', _STATUSES)
    assert _gets(_STATUSES) == 3


@pytest.mark.parametrize(('forge', 'host', 'root', 'auth'), CASES)
def test_pr_close_comments_its_reason_then_closes_and_deletes_no_branch(server, forge, host, root, auth) -> None:
    """User ruling 2026-11-05: an agent closes a superseded PR itself, and the record says why."""
    _answer('POST', f'{root}/issues/9/comments', (201, {'id': 3, 'body': 'x', 'html_url': 'https://x/c/3'}))
    _answer('PATCH', f'{root}/pulls/9', (200, {**_PR, 'state': 'closed'}))
    transport = _Loopback(server)
    assert pr_close(_client(forge, transport), 9, 'superseded by #12').state == 'closed'
    sent = [(r['method'], r['path'], r['body']) for r in _Recorder.received]
    assert sent == [
        ('POST', f'{root}/issues/9/comments', {'body': 'closed: superseded by #12'}),
        ('PATCH', f'{root}/pulls/9', {'state': 'closed'}),
    ]
    assert set(transport.asked) == {host}
    assert {r['headers']['Authorization'] for r in _Recorder.received} == {auth}


@pytest.mark.parametrize('reason', ['', '   '])
def test_pr_close_without_a_reason_is_refused_before_any_call(server, tmp_path: Path, reason: str) -> None:
    """PLANTED CONTROL: the same close WITH a reason reaches the forge; without one nothing is sent."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    env = credential_env(tmp_path)
    with pytest.raises(SystemExit):
        issue_and_pr(['pr', 'close', '9', '--reason', reason], cwd=repo, env=env, transport=_Loopback(server))
    with pytest.raises(ValueError, match='reason'):
        pr_close(_client(Forge('f.example', 'o', 'r'), _Loopback(server)), 9, reason)
    assert _Recorder.received == []
    _answer('POST', '/api/v1/repos/o/r/issues/9/comments', (201, {'id': 3, 'body': 'x', 'html_url': 'https://x/c/3'}))
    _answer('PATCH', '/api/v1/repos/o/r/pulls/9', (200, {**_PR, 'state': 'closed'}))
    argv = ['pr', 'close', '9', '--reason', 'superseded']
    assert issue_and_pr(argv, cwd=repo, env=env, transport=_Loopback(server)) == 0
    # The writes only: the visibility and public-name reads before them are cached per process, so whether they are
    # sent here depends on which parametrized case ran first (the flake seen 2026-11-19).
    assert [r['method'] for r in _Recorder.received if r['method'] != 'GET'] == ['POST', 'PATCH']


class _Answer:
    """A canned HTTP/1.1 answer: *closing* is the server saying ``Connection: close``."""

    def __init__(self, payload: bytes, *, closing: bool = False) -> None:
        self.status, self.payload, self.will_close = 200, payload, closing

    def getheader(self, _name: str) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


class _Socket:
    """One connection the counting transport opened: it answers until it is *dropped* (a server idle timeout)."""

    def __init__(self, *, closing: bool) -> None:
        self.closing, self.closed, self.dropped, self.sent = closing, False, False, []

    def request(self, method: str, path: str, body=None, headers=None) -> None:
        if self.dropped:
            idle = 'the forge closed an idle connection'
            raise ConnectionResetError(idle)
        self.sent.append((method, path))

    def getresponse(self) -> _Answer:
        return _Answer(b'[]', closing=self.closing)

    def close(self) -> None:
        self.closed = True


def _counting(*, closing: bool = False) -> tuple[list[_Socket], object]:
    opened: list[_Socket] = []

    def transport(_host: str, _timeout: float) -> _Socket:
        opened.append(_Socket(closing=closing))
        return opened[-1]

    return opened, transport


def test_reads_reuse_one_connection_and_writes_open_their_own() -> None:
    """A TLS connection costs a connect and a handshake (~0.3 s each on a loaded box, 2026-11-18): reads keep one.

    PLANTED CONTROLS: a server that says ``Connection: close`` gets a fresh connection per read, and a write
    never rides a kept connection (a lost answer there could not be told from a write never sent).
    """
    opened, transport = _counting()
    one = Client(Forge('forge.example.org', 'o', 'r'), 'tok', transport=transport)
    for _ in range(3):
        one.call('GET', '/api/v1/repos/o/r/pulls')
    assert len(opened) == 1
    assert len(opened[0].sent) == 3
    one.call('POST', '/api/v1/repos/o/r/issues', {'title': 't'})
    assert len(opened) == 2
    assert opened[1].closed, 'a write closes its own connection'

    closing, transport = _counting(closing=True)
    two = Client(Forge('forge.example.org', 'o', 'r'), 'tok', transport=transport)
    two.call('GET', '/api/v1/repos/o/r/pulls')
    two.call('GET', '/api/v1/repos/o/r/pulls')
    assert len(closing) == 2
    assert all(conn.closed for conn in closing)


def test_a_kept_connection_the_forge_dropped_is_replaced_without_a_retry_wait() -> None:
    """An idle kept connection the server closed is not a forge failure: the read goes out once more, fresh."""
    opened, transport = _counting()
    slept: list[float] = []
    one = Client(Forge('forge.example.org', 'o', 'r'), 'tok', transport=transport, sleep=slept.append)
    one.call('GET', '/api/v1/repos/o/r/pulls')
    opened[0].dropped = True
    assert one.call('GET', '/api/v1/repos/o/r/pulls') == []
    assert len(opened) == 2
    assert opened[0].closed
    assert slept == []


@pytest.mark.parametrize('path', ['repos/o/r/issues/1/comments', 'issues/1/comments', 'pulls?state=open'])
def test_a_relative_path_is_refused_naming_the_repository_collection(server, path: str) -> None:
    """The 400 Gitea gave a raw ``client.call('GET', 'repos/...')``: the request line carried no leading slash.

    PLANTED CONTROL: nothing reaches the forge, and the refusal names the absolute form to send instead.
    """
    gitea = _client(Forge('forge.example.org', 'o', 'r'), _Loopback(server))
    with pytest.raises(ValueError, match=r"absolute.*client\.repo.*'/api/v1/repos/o/r'"):
        gitea.call('GET', path)
    assert _Recorder.received == []


def test_an_absolute_path_keeps_its_query_string(server) -> None:
    _answer('GET', '/api/v1/repos/o/r/pulls', (200, []))
    assert (
        _client(Forge('forge.example.org', 'o', 'r'), _Loopback(server)).call(
            'GET', '/api/v1/repos/o/r/pulls?state=open&limit=5'
        )
        == []
    )
    assert _Recorder.received[-1]['path'] == '/api/v1/repos/o/r/pulls?state=open&limit=5'


_HEAD_INVALID = {'message': 'Validation Failed', 'errors': [{'field': 'head', 'code': 'invalid'}]}


@pytest.mark.parametrize('answer', [(422, _HEAD_INVALID), (201, '')], ids=['head-invalid', 'empty-answer'])
def test_a_pr_create_that_opened_nothing_names_its_cause_and_door(
    server, tmp_path: Path, capsys, monkeypatch, answer: tuple[int, object]
) -> None:
    """EVERY-WALL-TEACHES (v1 #1): a create that opened nothing says REFUSED, its cause and door, and exits 1."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    monkeypatch.setattr(pradmit, 'create_advice', lambda *_a, **_k: ())
    _answer('POST', '/api/v1/repos/o/r/pulls', answer)
    argv = ['pr', 'create', '--title', 't', '--body', 'b', '--head', 'pr/unpushed', '--base', 'integrate/main']
    assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 1
    err = capsys.readouterr().err
    assert 'pr create REFUSED -- no PR was opened from pr/unpushed into integrate/main' in err
    assert 'git push origin pr/unpushed' in err


_WORDS = '[WS5 · codex · main] \u540c\u610f\u4e22\u5f03\u8fd917\u4e2a\u5206\u652f'  # CJK, escaped


def test_a_comment_from_a_utf8_body_file_arrives_byte_exact(server, tmp_path: Path) -> None:
    """v1 #1 57502: comment headers arrived with ' · ' as U+FFFD; the file door carries every character."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git', branch='lane')
    words = tmp_path / 'body.md'
    words.write_bytes(_WORDS.encode('utf-8'))
    _answer('POST', '/api/v1/repos/o/r/issues/7/comments', (201, {'id': 1, 'body': 'b', 'html_url': 'u'}))
    argv = ['issue', 'comment', '7', '--body-file', str(words)]
    env = credential_env(tmp_path) | {'HARNESS_MACHINE': 'g', 'HARNESS_AGENT': 'claude'}
    assert issue_and_pr(argv, cwd=repo, env=env, transport=_Loopback(server)) == 0
    assert _Recorder.received[-1]['body'] == {'body': f'[g · claude · lane]\n\n{_WORDS}'}


@pytest.mark.parametrize('damaged', ['[WS5 \ufffd codex \ufffd main] hi', 'lone \udcb7 byte'])
def test_a_body_a_console_damaged_is_refused_naming_the_file_door_and_never_sent(
    server, tmp_path: Path, capsys, damaged: str
) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    sent = len(_Recorder.received)
    argv = ['issue', 'comment', '7', '--body', damaged]
    assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 1
    err = capsys.readouterr().err
    assert 'damaged in transit' in err
    assert '--body-file' in err
    assert not [r for r in _Recorder.received[sent:] if r.get('body')], 'nothing was posted'


def test_a_comment_carries_attachments_each_printed_with_its_link_and_sha256(server, tmp_path: Path, capsys) -> None:
    """A consumer pins reference data as comment attachments (2026-12-01): the CLI had no door to post one."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git', branch='lane')
    data = tmp_path / 'ref.csv'
    data.write_bytes(b'x,y\n1,2\n')
    _answer('POST', '/api/v1/repos/o/r/issues/7/comments', (201, {'id': 55, 'body': 'b', 'html_url': 'u'}))
    asset = {'id': 9, 'name': 'ref.csv', 'size': 8, 'browser_download_url': 'https://f.example/attachments/9'}
    _answer('POST', '/api/v1/repos/o/r/issues/comments/55/assets', (201, asset))
    argv = ['issue', 'comment', '7', '--body', 'pinned', '--attach', str(data)]
    assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 0
    sent = _Recorder.received[-1]
    assert (sent['method'], sent['path']) == ('POST', '/api/v1/repos/o/r/issues/comments/55/assets?name=ref.csv')
    assert b'name="attachment"; filename="ref.csv"' in sent['raw']
    assert b'x,y\n1,2\n' in sent['raw']
    out = capsys.readouterr().out
    assert f'attached ref.csv https://f.example/attachments/9 sha256={hashlib.sha256(b"x,y\n1,2\n").hexdigest()}' in out


def test_repeated_attachment_groups_keep_every_file_in_order(server, tmp_path: Path, capsys) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    first, second = tmp_path / 'first.txt', tmp_path / 'second.txt'
    first.write_bytes(b'first')
    second.write_bytes(b'next')
    _answer('POST', '/api/v1/repos/o/r/issues/7/comments', (201, {'id': 55, 'body': 'b', 'html_url': 'u'}))
    assets = '/api/v1/repos/o/r/issues/comments/55/assets'
    _answer(
        'POST',
        assets,
        (201, {'id': 9, 'name': 'first.txt', 'size': 5, 'browser_download_url': 'https://f.example/attachments/9'}),
        (201, {'id': 10, 'name': 'second.txt', 'size': 4, 'browser_download_url': 'https://f.example/attachments/10'}),
    )
    argv = ['issue', 'comment', '7', '--body', 'pinned', '--attach', str(first), '--attach', str(second)]
    assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 0
    uploads = [r for r in _Recorder.received if r['method'] == 'POST' and r['path'].startswith(assets)]
    assert [r['path'] for r in uploads] == [f'{assets}?name=first.txt', f'{assets}?name=second.txt']
    assert b'\r\nfirst\r\n' in uploads[0]['raw']
    assert b'\r\nnext\r\n' in uploads[1]['raw']
    receipts = [line.split()[1] for line in capsys.readouterr().out.splitlines() if line.startswith('attached ')]
    assert receipts == ['first.txt', 'second.txt']


def test_an_unreadable_earlier_attachment_refuses_the_comment(server, tmp_path: Path, capsys) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    good = tmp_path / 'good.txt'
    good.write_bytes(b'good')
    missing = tmp_path / 'missing.txt'
    argv = ['issue', 'comment', '7', '--body', 'pinned', '--attach', str(missing), '--attach', str(good)]
    assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 1
    assert 'missing.txt' in capsys.readouterr().err
    assert not [r for r in _Recorder.received if r['method'] == 'POST'], 'a refused attachment posted something'


def test_an_attachment_on_github_or_past_the_bound_is_refused_before_anything_is_posted(
    server, tmp_path: Path, capsys, monkeypatch
) -> None:
    """GitHub has no comment-attachment API, and a file past the bound is refused naming its door; nothing posts."""
    data = tmp_path / 'ref.csv'
    data.write_bytes(b'0123456789')
    for box in ('hub', 'tea'):
        (tmp_path / box).mkdir()
    hub = _repo(tmp_path / 'hub', 'https://github.com/o/r.git')
    argv = ['issue', 'comment', '7', '--body', 'pinned', '--attach', str(data)]
    assert issue_and_pr(argv, cwd=hub, env=credential_env(tmp_path), transport=_Loopback(server)) == 1
    assert 'GitHub has no REST API that attaches a file to a comment' in capsys.readouterr().err
    monkeypatch.setattr(_forgework_verbs, 'ATTACH_MAX_BYTES', 4)
    tea = _repo(tmp_path / 'tea', 'https://f.example/o/r.git')
    assert issue_and_pr(argv, cwd=tea, env=credential_env(tmp_path), transport=_Loopback(server)) == 1
    assert 'past the attachment bound of 4 bytes' in capsys.readouterr().err
    assert not [r for r in _Recorder.received if r['method'] == 'POST'], 'a refused attachment posted something'
