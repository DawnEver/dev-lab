"""v1 #1 comment 61928 -- every seat was deaf to the all-seats forum and nothing said so.

The hearer routed a thread only to sessions bound to its ``task:<slug>`` label, and no seat held the ledger entry
that binds it. A repo now DECLARES its forum threads (``[tool.dev_lab.forum] threads``); SessionStart subscribes
every session in the checkout to them by its origin, and warns, naming the door, while one is still unheard.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from _forge_fake import run_git

from dev_lab.dev import forgefeed, forumthreads, sessionfeed
from dev_lab.dev.forgefeedstatus import beat_path

_SESSION = '0f0e0d0c-0b0a-4009-8807-060504030201'
_FORGE = 'example.org/o/r'


def _checkout(tmp_path: Path, table: str | None) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    run_git(root, 'init', '-q')
    run_git(root, 'remote', 'add', 'origin', f'https://{_FORGE}.git')
    body = '[project]\nname = "r"\n' + (f'\n[tool.dev_lab.forum]\n{table}\n' if table is not None else '')
    (root / 'pyproject.toml').write_text(body, encoding='utf-8')
    return root


def test_a_repo_declares_its_forum_threads_keyed_by_its_origin(tmp_path: Path) -> None:
    root = _checkout(tmp_path, 'threads = [1, 10, 13]')
    assert forumthreads.declared(root / 'sub') == (f'{_FORGE}#1', f'{_FORGE}#10', f'{_FORGE}#13')


def test_a_repo_declaring_no_forum_has_none(tmp_path: Path) -> None:
    assert forumthreads.declared(_checkout(tmp_path, None)) == ()
    assert forumthreads.declared(tmp_path / 'nowhere') == ()


def test_a_malformed_declaration_is_refused_by_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r'\[tool\.dev_lab\.forum\] threads'):
        forumthreads.declared(_checkout(tmp_path, 'threads = ["one"]'))


def _start(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgefeed, 'ensure', lambda: False)
    payload = json.dumps({'session_id': _SESSION, 'cwd': str(root)})
    forgefeed.main(['session-start'], stdin=io.StringIO(payload))


def test_session_start_subscribes_the_declared_threads_without_a_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _checkout(tmp_path, 'threads = [1, 13]')
    _start(root, monkeypatch)
    assert sessionfeed.subscriptions(_SESSION).threads == {f'{_FORGE}#1', f'{_FORGE}#13'}


def test_session_start_warns_while_the_forum_is_unheard_and_names_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _checkout(tmp_path, 'threads = [1]')
    _start(root, monkeypatch)  # no hearer runs, and none reads this repository
    out = capsys.readouterr().out
    assert f'DEAF to the forum {_FORGE}#1' in out
    assert 'no hearer runs on this machine' in out
    assert f'no hearer reads {_FORGE}' in out
    assert '[repos]' in out


def test_the_forum_is_heard_when_a_fresh_hearer_reads_the_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    key = f'{_FORGE}#1'
    sessionfeed.subscribe(_SESSION, threads=(key,))
    monkeypatch.setattr(forumthreads, 'hearer_faults', lambda _now: [])
    beat_path().parent.mkdir(parents=True, exist_ok=True)
    beat_path().write_text(json.dumps({'hosts': [_FORGE]}), encoding='utf-8')
    assert forumthreads.unheard(_SESSION, (key,), now=0.0) == []
    beat_path().write_text(json.dumps({'hosts': []}), encoding='utf-8')
    assert [cause for cause, _ in forumthreads.unheard(_SESSION, (key,), now=0.0)] == [f'no hearer reads {_FORGE}']
