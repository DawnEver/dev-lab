"""THE NIGHTLY SELECTION: tests a repository keeps out of its rounds are asked for once a night, on the tip."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from dev_lab.dev import nightlytests
from dev_lab.dev.forgerequestline import parse_line, request_line
from dev_lab.dev.forgeseatrequest import mark_of, seat_collect, selected_of
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import Client

_TABLE = {'at': '22:00 UTC', 'tests': ['tests/test_a.py'], 'mark': 'runs_nightly'}
_NOW = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)


def test_the_mark_rides_the_line_and_joins_the_parts_expression() -> None:
    """Never a second ``-m``: pytest keeps only the last. PLANTED CONTROL: an expression in the line is no request."""
    asked = parse_line(request_line('forge', ('tests/test_a.py',), mark='runs_nightly'))
    assert asked is not None
    assert mark_of(asked.labels) == 'runs_nightly'
    assert selected_of(seat_collect(asked.paths, asked.labels)) == ('tests/test_a.py', 'runs_nightly')
    assert selected_of(seat_collect(asked.paths)) == ('tests/test_a.py', '')
    assert parse_line('asked by forge; paths tests/test_a.py; mark a or b') is None


@pytest.mark.parametrize('bad', [{'at': '22:00'}, {'tests': []}, {'mark': 'a or b'}, {'when': 1}])
def test_a_malformed_night_is_refused_naming_its_shape(bad: dict[str, object]) -> None:
    assert nightlytests.night_of({}) is None
    with pytest.raises(ValueError, match='HH:MM UTC'):
        nightlytests.night_of({**_TABLE, **bad})


def test_a_night_begins_at_its_clock_time_and_lasts_to_the_next() -> None:
    night = nightlytests.night_of(_TABLE)
    assert night is not None
    assert night.begun(_NOW) == datetime(2026, 12, 31, 22, tzinfo=UTC)
    assert night.begun(_NOW.replace(hour=9)) == datetime(2026, 12, 30, 22, tzinfo=UTC)


class _Forge:
    """The statuses of each commit, oldest first, and what the step posts."""

    def __init__(self) -> None:
        self.of: dict[str, list[CommitStatus]] = {}
        self.alarms: list[str] = []
        self.posts = 0

    def post(self, sha: str, text: str, state: str = 'pending', *, ago_h: float = 0.0) -> None:
        made = _NOW - timedelta(hours=ago_h)
        self.posts += 1
        one = SimpleNamespace(
            id=self.posts,
            context=nightlytests.CONTEXT,
            state=state,
            description=text,
            created=made,
            creator='forge',
            target_url='',
        )
        self.of.setdefault(sha, []).append(cast('CommitStatus', one))


def test_a_night_is_asked_once_and_again_only_where_nobody_took_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked on the tip; not again while it stands there or a host took it below; a red one is an alarm."""
    line = ['b' * 40, 'a' * 40]
    forge = _Forge()
    night = nightlytests.night_of(_TABLE)
    assert night is not None
    monkeypatch.setattr(nightlytests, 'git_out', lambda *_a: '\n'.join(line))
    times = {'a' * 40: _NOW - timedelta(hours=9)}
    monkeypatch.setattr(nightlytests, 'commit_times', lambda _root, _line: {'b' * 40: _NOW, 'c' * 40: _NOW, **times})

    def posted(_client: Client, sha: str, *, context: str, state: str, description: str) -> None:
        assert context == nightlytests.CONTEXT
        forge.post(sha, description, state)

    monkeypatch.setattr(nightlytests, 'status_post', posted)

    def step() -> list[str]:
        said: list[str] = []
        client = cast('Client', SimpleNamespace(whoami=lambda: 'forge'))
        nightlytests.step(
            tmp_path,
            client,
            night,
            'main',
            'repo',
            now=_NOW,
            say=said.append,
            alarm=lambda one: forge.alarms.append(one.body),
            history=lambda _c, sha: forge.of.get(sha, []),
        )
        return said

    forge.post('a' * 40, request_line('forge', ('tests/test_a.py',), mark='runs_nightly'), ago_h=26)
    assert len(step()) == 1, 'last night is not tonight'
    assert step() == [], 'it stands on the tip'
    line.insert(0, 'c' * 40)
    assert len(step()) == 1, 'nobody took it before the tip moved'
    forge.post('c' * 40, 'ran=3 failing=1: tests/test_a.py::test_x', 'failure')
    line.insert(0, 'd' * 40)
    assert step() == []
    assert forge.alarms == ['ran=3 failing=1: tests/test_a.py::test_x']


def test_a_repository_that_declares_no_night_is_asked_nothing_and_says_nothing(tmp_path: Path) -> None:
    said: list[str] = []
    for text in ('', '[project]\nname = "x"\n'):
        (tmp_path / 'pyproject.toml').write_text(text, encoding='utf-8')
        nightlytests.serve_step(
            tmp_path, cast('Client', None), 'repo', now=_NOW, say=said.append, alarm=lambda _one: None
        )
    assert said == []
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.nightly]\nat = "22:00"\n', encoding='utf-8')
    nightlytests.serve_step(tmp_path, cast('Client', None), 'repo', now=_NOW, say=said.append, alarm=lambda _one: None)
    assert 'HH:MM UTC' in said[0], 'a malformed one is said and the sweep goes on'
