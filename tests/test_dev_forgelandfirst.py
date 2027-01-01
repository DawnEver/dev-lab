"""A serve turn lands what is ready before anything long (65 minutes stood a ready batch, 2027-01-01)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from dev_lab.dev import forgelandfirst
from dev_lab.dev.forgeintegration import MERGED
from dev_lab.dev.forgelandfirst import land_first
from dev_lab.dev.forgeyield import USER_LABEL

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client


def _pull(number: int, *labels: str, draft: bool = False, base: str = 'integrate/main') -> SimpleNamespace:
    return SimpleNamespace(number=number, labels=labels, draft=draft, base=base, head=f'pr/{number}')


class _Turn:
    """One host's turn over planted pulls: what was fetched, judged and said."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, pulls: list[SimpleNamespace], *, merge: str = 'hpc', polls: bool = True
    ) -> None:
        self.did: list[str] = []
        self.said: list[str] = []
        self.waiting: set[int] = set()
        policy = SimpleNamespace(integration='integrate/main', pr_merges_since='2026-01-01')
        monkeypatch.setattr(forgelandfirst, 'load_policy', lambda _root: policy)
        monkeypatch.setattr(forgelandfirst, 'roles_at', lambda _root: SimpleNamespace(kind=lambda _role: merge))
        monkeypatch.setattr(forgelandfirst, 'phase', lambda _text: None)
        monkeypatch.setattr(forgelandfirst, 'pr_list', lambda _client: pulls)
        monkeypatch.setattr(forgelandfirst, 'polls', lambda *_a: self.did.append('elect') or polls)
        monkeypatch.setattr(forgelandfirst, 'fetch_pull', lambda _root, _remote, number: f'{number:040x}')
        monkeypatch.setattr(forgelandfirst, 'feedback', lambda *_a: SimpleNamespace(summary='clean'))
        monkeypatch.setattr(forgelandfirst, 'settle', self._settle)
        monkeypatch.setattr(forgelandfirst, 'publish', lambda *_a: 'comment updated')

    def _settle(self, _root: Path, child: SimpleNamespace, _policy: object, said: SimpleNamespace) -> SimpleNamespace:
        self.did.append(f'#{child.pr}')
        return said if child.pr in self.waiting else SimpleNamespace(summary=MERGED)

    def run(self) -> list[int]:
        return land_first(
            Path(), cast('Client', None), host='h', ttl=timedelta(minutes=15),
            fetch=lambda _root: self.did.append('fetch'), say=self.said.append,
        )  # fmt: skip


def test_the_users_own_lands_before_the_others_and_a_waiting_one_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    turn = _Turn(monkeypatch, [_pull(3), _pull(4), _pull(9, USER_LABEL)])
    turn.waiting = {3}
    assert turn.run() == [9, 4]
    assert turn.did == ['elect', 'fetch', '#9', '#3', '#4']
    assert [line for line in turn.said if '#3' in line] == [], 'the sweep says what a waiting one lacks'


def test_no_draft_no_other_base_and_no_host_that_does_not_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROLS: nothing ready asks no lease, another poller's repo is left to it, CI merges its own."""
    turn = _Turn(monkeypatch, [_pull(3, draft=True), _pull(4, base='main')])
    assert (turn.run(), turn.did) == ([], [])
    turn = _Turn(monkeypatch, [_pull(3)], polls=False)
    assert (turn.run(), turn.did) == ([], ['elect'])
    turn = _Turn(monkeypatch, [_pull(3)], merge='ci')
    assert (turn.run(), turn.did) == ([], [])


def test_a_forge_that_fails_leaves_the_landing_to_the_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    turn = _Turn(monkeypatch, [_pull(3), _pull(4)])

    def refused(*_a: object) -> object:
        cause = 'unreachable'
        raise OSError(cause)

    monkeypatch.setattr(forgelandfirst, 'settle', refused)
    assert turn.run() == []
    assert 'the sweep asks again: unreachable' in turn.said[-1]
