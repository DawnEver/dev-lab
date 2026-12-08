"""dev_lab.dev.forum: watch, census and read against a fake forge."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dev_lab.dev import forum

NOW = datetime(2026, 12, 8, 23, 0, tzinfo=UTC)


def _at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


def _c(cid: int, body: str, minutes_ago: int = 5, issue: int = 705) -> dict[str, Any]:
    return {
        'id': cid,
        'body': body,
        'user': {'login': 'bot'},
        'created_at': _at(minutes_ago),
        'updated_at': _at(minutes_ago),
        'issue_url': f'https://forge/api/v1/repos/o/r/issues/{issue}',
    }


@dataclass(frozen=True)
class Where:
    """The fake forge's place."""

    host: str = 'forge'
    owner: str = 'o'
    repo: str = 'r'


class FakeForge:
    """A forge answering ``/issues/comments`` (paged by 50) and ``/issues/comments/<id>``."""

    def __init__(self, comments: list[dict[str, Any]]) -> None:
        """Answer from *comments*."""
        self.comments = comments
        self.repo = 'repos/o/r'
        self.forge = Where()
        self.paths: list[str] = []

    def call(self, method: str, path: str, body: object = None) -> Any:  # noqa: ANN401 -- JSON
        assert method == 'GET'
        self.paths.append(path)
        if '/issues/comments/' in path:
            cid = int(path.rsplit('/', 1)[-1])
            return next(c for c in self.comments if c['id'] == cid)
        page = int(path.split('page=')[1].split('&', maxsplit=1)[0])
        return self.comments[(page - 1) * 50 : page * 50]


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forum, 'feed_dir', lambda: tmp_path)


def test_watch_prints_new_marks_and_drops_noise(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge(
        [
            _c(1, '**S2-1:** PROPOSED a new verb'),
            _c(2, '**forge tidy** at now (a closed issue reopens to undo):'),
            _c(3, 'Closed: folded into #700'),
            _c(4, '**G-1:** my own post'),
            _c(5, '**S3-1:** fast-review please, D656 pass'),
            _c(6, 'Retargeted from `main` to `integration`: every pull request'),
            _c(7, 'part settled: superseded by abc123'),
        ]
    )
    assert forum.main(['watch', '--self', 'G-1'], client=fake, now=NOW, seats=list) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line.split()[1] for line in out] == ['c1', 'c5']
    assert '[PROPOSED]' in out[0]
    assert '[FAST-REVIEW]' in out[1]
    assert '[D656]' in out[1]
    assert 'since=' in fake.paths[0]


def test_watch_cursor_persists_and_never_replays(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    fake = FakeForge([_c(1, 'hello')])
    forum.main(['watch'], client=fake, now=NOW, seats=list)
    fake.comments.append(_c(2, 'again', minutes_ago=1))
    forum.main(['watch'], client=fake, now=NOW, seats=list)
    out = capsys.readouterr().out.splitlines()
    assert [line.split()[1] for line in out] == ['c1', 'c2']
    state = json.loads((tmp_path / 'forum' / 'forge' / 'o' / 'r.json').read_text())
    assert state['since'] == _at(1)
    assert _at(5) in fake.paths[-1].replace('%3A', ':')


def test_watch_pages_past_fifty(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge([_c(i, f'post {i}') for i in range(1, 61)])
    forum.main(['watch'], client=fake, now=NOW, seats=list)
    assert len(capsys.readouterr().out.splitlines()) == 60


def test_census_flags_silent_and_wait(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge(
        [
            _c(1, '**S2-1:** working on it', minutes_ago=90),
            _c(2, '**ENG-2:** blocked: waiting on a receipt', minutes_ago=3),
            _c(3, '**G-1:** landed #12', minutes_ago=2),
        ]
    )
    pushes = {'origin/pr/v1-migration/integration': _at(10)}
    assert (
        forum.main(
            ['census', '--silent-min', '30', '--json'],
            client=fake,
            now=NOW,
            pushes=lambda: pushes,
            seats=lambda: ['S2-1', 'eng-2', 'G-1'],
        )
        == 0
    )
    got = json.loads(capsys.readouterr().out)
    seats = {s['seat']: s for s in got['seats']}
    assert seats['S2-1']['flags'] == ['SILENT']
    assert seats['eng-2']['flags'] == ['WAIT']
    assert seats['G-1']['flags'] == []
    assert seats['S2-1']['minutes'] == 90
    assert got['branches'] == [{'branch': 'origin/pr/v1-migration/integration', 'pushed': _at(10), 'minutes': 10}]


def test_census_prints_one_line_per_seat(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge([_c(1, '**S2-1:** hi', minutes_ago=40)])
    forum.main(['census', '--seat', 'S2-1'], client=fake, now=NOW, pushes=dict, seats=list)
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    for word in ('S2-1', 'SILENT', 'c1'):
        assert word in lines[0]


def test_read_prints_full_bodies(capsys: pytest.CaptureFixture[str]) -> None:
    long = 'x' * 9000
    fake = FakeForge([_c(11, long), _c(12, 'short')])
    assert forum.main(['read', '11', 'c12'], client=fake, now=NOW) == 0
    out = capsys.readouterr().out
    for part in (long, '#### c12', 'short'):
        assert part in out


def test_unknown_verb_names_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert forum.main(['nope'], client=FakeForge([]), now=NOW) == 2
    assert 'usage:' in capsys.readouterr().err


def test_seat_of_prefers_known_seats_then_the_opener() -> None:
    assert forum.seat_of('re: **ENG-2:** done', ['eng-2']) == 'eng-2'
    assert forum.seat_of('**lead-7:** landed #3') == 'lead-7'
    assert forum.seat_of('x' * 200 + '**late-1:**') == ''
