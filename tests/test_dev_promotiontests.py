"""THE TESTS ONLY A PROMOTION ASKS FOR: asked on the commit the trunk moves to, green for it, answered for the door."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from dev_lab.dev import promotiontests
from dev_lab.dev.forgerequestline import parse_line, request_line
from dev_lab.dev.forgeseatrequest import mark_of, seat_collect, selected_of
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import Client

_TABLE = {'tests': ['tests/test_a.py'], 'mark': 'before_promotion'}
_SHA = 'a' * 40


def test_the_mark_rides_the_line_and_joins_the_parts_expression() -> None:
    """Never a second ``-m``: pytest keeps only the last. PLANTED CONTROL: an expression in the line is no request."""
    asked = parse_line(request_line('forge', ('tests/test_a.py',), mark='before_promotion'))
    assert asked is not None
    assert mark_of(asked.labels) == 'before_promotion'
    assert selected_of(seat_collect(asked.paths, asked.labels)) == ('tests/test_a.py', 'before_promotion')
    assert selected_of(seat_collect(asked.paths)) == ('tests/test_a.py', '')
    assert parse_line('asked by forge; paths tests/test_a.py; mark a or b') is None


@pytest.mark.parametrize('bad', [{'tests': []}, {'mark': 'a or b'}, {'when': 1}])
def test_a_malformed_selection_is_refused_naming_its_shape(bad: dict[str, object]) -> None:
    assert promotiontests.selection_of({}) is None
    with pytest.raises(ValueError, match='nothing else'):
        promotiontests.selection_of({**_TABLE, **bad})


class _Forge:
    """One commit's statuses, oldest first, and the calls a promotion makes on them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, table: dict[str, object]) -> None:
        self.posts: list[CommitStatus] = []
        self.served: int | None = 7
        monkeypatch.setattr(promotiontests, 'declared_tables', lambda *_a: table)
        monkeypatch.setattr(promotiontests, 'status_post', self.posted)

    def posted(self, _client: Client, _sha: str, *, context: str, state: str, description: str) -> None:
        one = SimpleNamespace(
            id=len(self.posts),
            context=context,
            state=state,
            description=description,
            created=None,
            creator='forge',
            target_url='',
        )
        self.posts.append(cast('CommitStatus', one))

    def settle(self, state: str, said: str) -> None:
        self.posted(cast('Client', None), _SHA, context=promotiontests.CONTEXT, state=state, description=said)

    def held(self, *, answered: bool = False, ask: bool = False) -> str:
        return promotiontests.held(
            Path(),
            cast('Client', SimpleNamespace(whoami=lambda: 'forge')),
            _SHA,
            answered=answered,
            ask=ask,
            history=lambda _c, _s: self.posts,
            served=lambda _r, _c, _s: self.served,
        )


def test_a_promotion_asks_once_and_waits_for_green(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deciding alone posts nothing; the emergency door takes a red answer, never a missing one."""
    forge = _Forge(monkeypatch, _TABLE)
    assert 'no answer' in forge.held()
    assert forge.posts == []
    assert 'asked for now' in forge.held(ask=True)
    assert 'has no answer yet' in forge.held(ask=True)
    assert 'has no answer yet' in forge.held(ask=True, answered=True), 'the door waits for an answer too'
    assert len(forge.posts) == 1, 'asked once'
    forge.settle('failure', 'failing=1: tests/test_a.py::test_x')
    assert 'is red: failing=1' in forge.held()
    assert forge.held(answered=True) == ''
    forge.settle('success', 'ran=3')
    assert forge.held() == ''


def test_a_commit_no_host_reads_is_not_asked_and_an_undeclared_selection_holds_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    forge = _Forge(monkeypatch, _TABLE)
    forge.served = None
    assert 'promote the tip' in forge.held(ask=True)
    assert forge.posts == []
    assert _Forge(monkeypatch, {}).held(ask=True) == ''
