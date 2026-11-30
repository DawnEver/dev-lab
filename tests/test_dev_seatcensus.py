"""SEAT-LANE-CENSUS: a seat's live sessions, their worktrees across every declared checkout and their subagents.

v1 #1 (comment 57524): a lane that had not pushed was invisible and no session's subagent count was published. Each
test plants the case its reader must say no to: a lane another session holds, a silent session, a public repo.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from _forge_fake import run_git

from dev_lab.dev import forgefeed, seatcensus, sessionpulse
from dev_lab.dev.forge import Forge

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

NOW = 2_000_000_000.0
MINE, OTHER = 'claude:s-mine', 'claude:s-gone'


def _pulse(native: str, verb: str, **payload: object) -> None:
    env = {'CLAUDE_CODE_SESSION_ID': native}
    body = json.dumps({'session_id': native, **payload})
    sessionpulse.main([verb], stdin=io.StringIO(body), env=env)


def _checkout(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    run_git(root, 'init', '-q', '-b', 'main')
    run_git(root, 'commit', '-q', '--allow-empty', '-m', 'root')
    for name, holder in (('lane-a', MINE), ('lane-b', OTHER)):
        run_git(root, 'worktree', 'add', '-q', '-b', f'pr/t/{name}', str(tmp_path / name))
        run_git(tmp_path / name, 'commit', '-q', '--allow-empty', '-m', f'work\n\nLab-Session: {holder}')
    return root


def test_each_live_session_owns_the_lanes_its_tip_names_and_the_rest_are_unowned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _checkout(tmp_path)
    monkeypatch.setattr(sessionpulse.time, 'time', lambda: NOW)
    _pulse('s-mine', 'prompt')
    _pulse('s-mine', 'agent-start', agent_id='a1')
    found = seatcensus.census(now=NOW + 60, repos={'family': root, 'absent': tmp_path / 'nowhere'}, seat='seat-x')
    assert [row['state'] for row in found.sessions] == ['busy']
    assert found.sessions[0]['subagents'] == 1
    assert found.sessions[0]['worktrees'] == ['family:lane-a (pr/t/lane-a)']
    assert [lane.name for lane in found.unowned] == ['lane-b'], 'a lane whose holder is not live here is unowned'
    assert found.unreadable == ('absent',), 'a declared checkout git cannot list is named, not skipped'
    text = '\n'.join(seatcensus.lines(found))
    assert 'seat seat-x' in text
    assert str(tmp_path) not in seatcensus.card(found), 'the card names lanes, never a path'


def test_a_session_past_the_horizon_is_silent_not_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessionpulse.time, 'time', lambda: NOW)
    _pulse('s-old', 'stop')
    found = seatcensus.census(now=NOW + seatcensus.LIVE_S + 1, repos={}, seat='seat-x')
    assert found.sessions == ()
    assert found.silent == 1


def test_no_declared_thread_is_refused_with_its_door() -> None:
    with pytest.raises(LookupError, match=r'\[forgefeed\] census'):
        seatcensus.census_target({})
    assert seatcensus.census_target({'census': 'forge.example/o/r#76'}) == (Forge('forge.example', 'o', 'r'), 76)


class _Client:
    repo = '/repos/o/r'

    def __init__(self, *, private: bool) -> None:
        self.private = private

    def call(self, method: str, path: str, *_: object, **__: object) -> object:
        assert (method, path) == ('GET', self.repo)
        return {'private': self.private}


def test_the_tick_edits_the_seat_card_on_a_private_repo_and_refuses_a_public_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posted: list[tuple[int, str, str]] = []
    monkeypatch.setattr(seatcensus, 'section', lambda _name: {'census': 'forge.example/o/r#76'})
    monkeypatch.setattr(seatcensus.native_session, 'machine_name', lambda: 'seat-x')
    monkeypatch.setattr(
        seatcensus, 'comment_upsert',
        lambda _client, number, *, kind, key, text: (posted.append((number, f'{kind}:{key}', text)) or 'updated', None),
    )  # fmt: skip
    said = seatcensus.tick(lambda _forge: cast('Client', _Client(private=True)), now=NOW)
    assert said == 'updated on forge.example/o/r#76'
    assert posted[0][:2] == (76, 'seat:seat-x')
    assert '"seat": "seat-x"' in posted[0][2]
    assert seatcensus.last_publish().startswith('card: updated on forge.example/o/r#76')
    refused = seatcensus.tick(lambda _forge: cast('Client', _Client(private=False)), now=NOW)
    assert refused.startswith('refused: forge.example/o/r is public')
    assert len(posted) == 1


def test_forgefeed_census_prints_the_census_and_the_last_publish(capsys: pytest.CaptureFixture[str]) -> None:
    assert forgefeed.main(['census']) == 0
    out = capsys.readouterr().out
    assert 'live session(s)' in out
    assert 'card: no hearer tick has published a census yet' in out
