"""The board rolls over past its comment limit: one successor, the label moved, the old one told and locked."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from dev_lab.dev import boardroll
from dev_lab.dev.forgework import Issue


class _Forge:
    """A fake forge: issues by number, comments per issue, the lock and label writes recorded."""

    repo = 'repos/o/r'

    def __init__(self, count: int) -> None:
        self.issues = {705: Issue(705, 'Board', 'open', 'standing header', 'u/705', 'a', ('board',))}
        self.count, self.comments, self.locked = count, {}, []
        self.racer: Issue | None = None

    def issue_list(self, *, state: str = 'open', limit: int = 30, labels: tuple[str, ...] = ()) -> tuple[Issue, ...]:
        del limit
        return tuple(i for i in self.issues.values() if i.state == state and set(labels) <= set(i.labels))

    def issue_create(self, title: str, body: str) -> Issue:
        if self.racer is not None:  # another host created one between our read and our write
            self.issues[self.racer.number] = self.racer
        made = Issue(max(self.issues) + 1, title, 'open', body, 'u', 'a')
        self.issues[made.number] = made
        return made

    def issue_comment(self, number: int, body: str) -> None:
        self.comments.setdefault(number, []).append(body)

    def issue_close(self, number: int) -> None:
        self.issues[number] = replace(self.issues[number], state='closed')

    def call(self, method: str, path: str, payload: Any = None) -> Any:  # noqa: ANN401
        del payload
        if method == 'GET':
            return {'comments': self.count}
        if path.endswith('/lock'):
            self.locked.append(int(path.split('/')[-2]))
        return None


@pytest.fixture(autouse=True)
def _labels(monkeypatch: pytest.MonkeyPatch) -> None:
    def add(forge: _Forge, number: int, name: str) -> None:
        forge.issues[number] = replace(forge.issues[number], labels=(*forge.issues[number].labels, name))

    def remove(forge: _Forge, number: int, name: str) -> None:
        forge.issues[number] = replace(
            forge.issues[number], labels=tuple(x for x in forge.issues[number].labels if x != name)
        )

    monkeypatch.setattr(boardroll, 'add_label', add)
    monkeypatch.setattr(boardroll, 'remove_label', remove)


def test_within_the_limit_nothing_happens() -> None:
    forge = _Forge(1000)
    assert boardroll.roll(forge, apply=True) == ()  # type: ignore[arg-type]
    assert list(forge.issues) == [705]


def test_past_the_limit_the_board_rolls_over() -> None:
    forge = _Forge(1001)
    boardroll.roll(forge, apply=True)  # type: ignore[arg-type]
    new = forge.issues[706]
    assert new.title == 'Board (continued)'
    assert '#705' in new.body
    assert 'standing header' in new.body
    assert boardroll.marker(705) in new.body
    assert new.labels == ('board',)
    assert 'board' not in forge.issues[705].labels
    assert forge.comments[705] == ['This board is full; it is continued at #706.']
    assert forge.locked == [705]


def test_a_dry_run_writes_nothing() -> None:
    forge = _Forge(1001)
    assert 'rolls over with --apply' in boardroll.roll(forge)[0]  # type: ignore[arg-type]
    assert list(forge.issues) == [705]


def test_two_hosts_racing_leave_one_successor() -> None:
    forge = _Forge(1001)
    forge.racer = Issue(706, 'Board (continued)', 'open', boardroll.marker(705), 'u', 'a')
    boardroll.roll(forge, apply=True)  # type: ignore[arg-type]
    assert forge.issues[707].state == 'closed'
    assert forge.issues[706].labels == ('board',)


def test_a_rerun_after_rollover_is_a_no_op() -> None:
    forge = _Forge(1001)
    boardroll.roll(forge, apply=True)  # type: ignore[arg-type]
    forge.count = 0  # the new board's own count
    assert boardroll.roll(forge, apply=True) == ()  # type: ignore[arg-type]
    assert len(forge.issues) == 2
