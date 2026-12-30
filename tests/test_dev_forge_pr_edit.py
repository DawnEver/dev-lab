"""``forge pr edit N``: the door rewrites or extends a PR body, the same request on GitHub and Gitea.

THE NEED, 2026-11-25 (dev-lab #956): a wall asked for record lines in a PR body (today ``Stacked-On: #N``), and the
family door could view, open and close a PR but never change its body -- the wall named a fix no door could make.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from io import BytesIO, TextIOWrapper
from pathlib import Path

import pytest
from _forge_fake import Loopback as _Loopback
from _forge_fake import Recorder as _Recorder
from _forge_fake import answer as _answer
from _forge_fake import client as _client
from _forge_fake import credential_env, serve
from _forge_fake import make_repo as _repo

from dev_lab.dev import _forgecli_args
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgeissuepr import issue_and_pr
from dev_lab.dev.forgepr import pr_edit

CASES = (
    pytest.param(Forge('forge.example.org', 'o', 'r'), 'forge.example.org', '/api/v1/repos/o/r', id='gitea'),
    pytest.param(Forge('github.com', 'o', 'r'), 'api.github.com', '/repos/o/r', id='github'),
)
_PR = {
    'number': 9,
    'title': 'a fix',
    'state': 'open',
    'body': 'fixes it\n',
    'html_url': 'https://x/o/r/pulls/9',
    'user': {'login': 'alice'},
    'head': {'ref': 'feature'},
    'base': {'ref': 'main'},
}


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def _writes() -> list[tuple[str, str, object]]:
    return [(r['method'], r['path'], r['body']) for r in _Recorder.received if r['method'] != 'GET']


@pytest.mark.parametrize(('forge', 'host', 'root'), CASES)
def test_a_body_replaces_the_body_in_one_patch(server, forge, host, root) -> None:
    _answer('GET', f'{root}/pulls/9', (200, _PR))
    _answer('PATCH', f'{root}/pulls/9', (200, {**_PR, 'body': 'new'}))
    transport = _Loopback(server)
    assert pr_edit(_client(forge, transport), 9, body='new').body == 'new'
    assert _writes() == [('PATCH', f'{root}/pulls/9', {'body': 'new'})]
    assert set(transport.asked) == {host}


@pytest.mark.parametrize(('forge', 'host', 'root'), CASES)
def test_appended_lines_follow_the_body_the_forge_holds(server, forge, host, root) -> None:
    """The current body is READ, so an append never drops what another writer put there."""
    del host
    _answer('GET', f'{root}/pulls/9', (200, _PR))
    _answer('PATCH', f'{root}/pulls/9', (200, _PR))
    pr_edit(_client(forge, _Loopback(server)), 9, append=('Stacked-On: #7', 'Stacked-On: #8'))
    assert _writes() == [('PATCH', f'{root}/pulls/9', {'body': 'fixes it\nStacked-On: #7\nStacked-On: #8\n'})]


def test_an_edit_naming_neither_a_body_nor_a_line_is_refused_before_any_call(server, tmp_path: Path) -> None:
    """PLANTED CONTROL: the same verb WITH a body file reaches the forge; with nothing to write nothing is sent."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    env = credential_env(tmp_path)
    with pytest.raises(SystemExit):
        issue_and_pr(['pr', 'edit', '9'], cwd=repo, env=env, transport=_Loopback(server))
    with pytest.raises(ValueError, match='nothing to write'):
        pr_edit(_client(Forge('f.example', 'o', 'r'), _Loopback(server)), 9)
    assert _Recorder.received == []
    body = tmp_path / 'body.md'
    body.write_bytes(b'from a file\r\n')
    _answer('GET', '/api/v1/repos/o/r/pulls/9', (200, _PR))
    _answer('PATCH', '/api/v1/repos/o/r/pulls/9', (200, _PR))
    argv = ['pr', 'edit', '9', '--body-file', str(body)]
    assert issue_and_pr(argv, cwd=repo, env=env, transport=_Loopback(server)) == 0
    assert _writes() == [('PATCH', '/api/v1/repos/o/r/pulls/9', {'body': 'from a file\r\n'})]


@pytest.mark.parametrize(('forge', 'host', 'root'), CASES)
def test_a_title_alone_retitles_in_one_patch_leaving_the_body(server, forge, host, root) -> None:
    """Consumer v1 #1735: a first review asking for a retitle had no door."""
    del host
    _answer('GET', f'{root}/pulls/9', (200, {**_PR, 'draft': False}))
    _answer('PATCH', f'{root}/pulls/9', (200, {**_PR, 'title': 'fix(x): what it does now'}))
    pr_edit(_client(forge, _Loopback(server)), 9, title='fix(x): what it does now')
    assert _writes() == [('PATCH', f'{root}/pulls/9', {'title': 'fix(x): what it does now'})]


@pytest.mark.parametrize(
    ('forge', 'root', 'held', 'expected'),
    [
        (Forge('forge.example.org', 'o', 'r'), '/api/v1/repos/o/r', {'title': 'WIP: a fix'}, 'WIP: a better fix'),
        (Forge('github.com', 'o', 'r'), '/repos/o/r', {'draft': True}, 'a better fix'),
        (
            Forge('github.com', 'o', 'r'),
            '/repos/o/r',
            {'title': '[WIP] a fix', 'draft': False},
            'WIP: a better fix',
        ),
    ],
    ids=['gitea-title-draft', 'github-native-draft', 'github-effective-wip'],
)
@pytest.mark.parametrize('append', [(), ('extra',)], ids=['title-only', 'title-and-body'])
def test_retitle_preserves_the_effective_draft_state(server, forge, root, held, expected, *, append) -> None:
    path = f'{root}/pulls/9'
    before = {**_PR, **held}
    _answer('GET', path, (200, before))
    payload = {'title': expected}
    if append:
        payload['body'] = 'fixes it\nextra\n'
    _answer('PATCH', path, (200, {**before, **payload}))

    result = pr_edit(_client(forge, _Loopback(server)), 9, title='a better fix', append=append)

    assert result.draft
    assert [r['method'] for r in _Recorder.received] == ['GET', 'PATCH']
    assert _writes() == [('PATCH', path, payload)]


@pytest.mark.parametrize(('forge', 'host', 'root'), CASES)
def test_a_ready_pr_cannot_acquire_a_draft_marker_through_edit(server, forge, host, root) -> None:
    del host
    path = f'{root}/pulls/9'
    _answer('GET', path, (200, {**_PR, 'draft': False}))
    _answer('PATCH', path, (200, _PR))

    with pytest.raises(ValueError, match='forge pr draft 9'):
        pr_edit(_client(forge, _Loopback(server)), 9, title='[wip] a better fix')

    assert _writes() == []


def test_pr_edit_reads_stdin_once_and_sends_the_exact_utf8_body(server, tmp_path: Path, monkeypatch) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    body = 'Review \u00b7 \u540c\u610f\r\nsecond line\n'
    with TextIOWrapper(BytesIO(body.encode('utf-8')), encoding='ascii') as stdin:
        monkeypatch.setattr('sys.stdin', stdin)
        _answer('GET', '/api/v1/repos/o/r/pulls/9', (200, _PR))
        _answer('PATCH', '/api/v1/repos/o/r/pulls/9', (200, _PR))
        argv = ['pr', 'edit', '9', '--body-file', '-']
        assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 0
    assert _writes() == [('PATCH', '/api/v1/repos/o/r/pulls/9', {'body': body})]


def test_pr_edit_refuses_invalid_utf8_stdin_before_writing(server, tmp_path: Path, monkeypatch, capsys) -> None:
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    with TextIOWrapper(BytesIO(b'\xff')) as stdin:
        monkeypatch.setattr('sys.stdin', stdin)
        argv = ['pr', 'edit', '9', '--body-file', '-']
        assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 1
    assert '--body-file - cannot be read as UTF-8' in capsys.readouterr().err
    assert _writes() == []


def test_the_cli_retitles_and_scans_the_title_for_private_markers(server, tmp_path: Path) -> None:
    """`pr edit N --title T` reaches the forge; the title is published text, so the private-marker scan reads it."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    env = credential_env(tmp_path)
    _answer('GET', '/api/v1/repos/o/r/pulls/9', (200, _PR))
    _answer('PATCH', '/api/v1/repos/o/r/pulls/9', (200, _PR))
    assert (
        issue_and_pr(['pr', 'edit', '9', '--title', 'fix: plain'], cwd=repo, env=env, transport=_Loopback(server)) == 0
    )
    assert _writes() == [('PATCH', '/api/v1/repos/o/r/pulls/9', {'title': 'fix: plain'})]
    what, texts = _forgecli_args._PUBLISHED_TEXT['pr', 'edit']
    assert 'title' in what
    assert 'fix: plain' in texts(argparse.Namespace(title='fix: plain', body=None, body_file=None, append_line=[]))


@pytest.mark.parametrize(('forge', 'host', 'root'), CASES)
def test_a_retitle_of_a_draft_keeps_its_wip_prefix(server, forge, host, root) -> None:
    """A retitle never readies a Gitea draft: marking ready is its own decision (``forge pr ready``)."""
    del host
    _answer('GET', f'{root}/pulls/9', (200, {**_PR, 'title': 'WIP: a fix'}))
    _answer('PATCH', f'{root}/pulls/9', (200, _PR))
    pr_edit(_client(forge, _Loopback(server)), 9, title='fix(x): what it does now')
    assert _writes() == [('PATCH', f'{root}/pulls/9', {'title': 'WIP: fix(x): what it does now'})]


def test_the_cli_body_sets_the_body_text(server, tmp_path: Path) -> None:
    """`pr edit N --body B` writes B, as `pr create --body` does; argparse once read B as a --body-file path."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    _answer('GET', '/api/v1/repos/o/r/pulls/9', (200, _PR))
    _answer('PATCH', '/api/v1/repos/o/r/pulls/9', (200, _PR))
    argv = ['pr', 'edit', '9', '--body', 'typed text']
    assert issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server)) == 0
    assert _writes() == [('PATCH', '/api/v1/repos/o/r/pulls/9', {'body': 'typed text'})]


@pytest.mark.parametrize(
    'argv',
    [
        ['pr', 'edit', '9', '--body-f', 'x'],
        ['pr', 'create', '--title', 't', '--base', 'b', '--head', 'h', '--bod', 'x'],
    ],
)
def test_an_abbreviated_option_is_refused(server, tmp_path: Path, argv: list[str], capsys) -> None:
    """No prefix silently selects another option: allow_abbrev is off on every forge parser."""
    repo = _repo(tmp_path, 'https://f.example/o/r.git')
    with pytest.raises(SystemExit):
        issue_and_pr(argv, cwd=repo, env=credential_env(tmp_path), transport=_Loopback(server))
    assert 'unrecognized arguments' in capsys.readouterr().err
    assert _Recorder.received == []


def test_a_missing_body_file_names_the_stdin_door_on_a_door_line(tmp_path: Path) -> None:
    """MEASURED on a consumer: the write hooks refused every home the body file tried, then the read said only Errno 2.

    A body needs no file at all: the refusal names ``--body-file -`` (stdin) on a door line the wall ledger reads.
    """
    from dev_lab.dev._walls_text import names_its_door  # noqa: PLC0415

    args = argparse.Namespace(noun='issue', verb='comment', body='', body_file=str(tmp_path / 'absent.md'))
    refused = _forgecli_args._body_read(args)
    assert refused is not None
    assert 'cannot be read' in refused
    assert '--body-file -' in refused.splitlines()[-1], refused
    assert names_its_door(refused), refused


@pytest.mark.parametrize(('forge', 'host', 'root'), CASES)
def test_a_continuation_keeps_the_mark_the_merge_admits_it_by(server, forge, host, root) -> None:
    """2026-12-30: a rewritten title and body dropped it, and the PR waited for hours as an external one.

    PLANTED CONTROL: a text that carries the mark itself is written as given.
    """
    del host
    first = 'Continues #7: `feature` landed at `abc` there.'
    held = {**_PR, 'title': 'a fix (continues #7)', 'body': f'{first}\n\nold', 'draft': False}
    _answer('GET', f'{root}/pulls/9', (200, held))
    _answer('PATCH', f'{root}/pulls/9', (200, held))
    pr_edit(_client(forge, _Loopback(server)), 9, title='a better fix', body='new')
    given = {'title': 'b (continues #7)', 'body': 'Continues #7: itself\n'}
    pr_edit(_client(forge, _Loopback(server)), 9, **given)
    kept = {'title': 'a better fix (continues #7)', 'body': f'{first}\n\nnew'}
    assert _writes() == [('PATCH', f'{root}/pulls/9', kept), ('PATCH', f'{root}/pulls/9', given)]
