"""A serve turn lands what is ready before anything long (65 minutes stood a ready batch, 2027-01-01)."""

from __future__ import annotations

import typing
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from dev_lab.dev import forgeintegration, forgelandfirst
from dev_lab.dev.forgeintegration import MERGED
from dev_lab.dev.forgelandfirst import land_first
from dev_lab.dev.forgeyield import USER_LABEL

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client


def _pull(
    number: int, *labels: str, draft: bool = False, base: str = 'integrate/main', head: str = ''
) -> SimpleNamespace:
    return SimpleNamespace(number=number, labels=labels, draft=draft, base=base, head=head or f'pr/{number}')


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
        self.light = False
        self.secured: list[int] = []
        monkeypatch.setattr(forgelandfirst.ciworkflows, 'light_gates', lambda _root: self.light)
        monkeypatch.setattr(forgelandfirst, 'security_step', self._secure)

    def _secure(self, _root: Path, _client: object, *, say: object, only: int) -> None:
        assert callable(say)
        assert f'#{only}' not in self.did, 'judged before its landing is asked'
        self.secured.append(only)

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


def test_the_batch_lands_before_the_others_and_each_is_judged_for_security_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2027-01-02: a ready batch waited two turns of 40 minutes: its security check was made at a turn's end."""
    turn = _Turn(monkeypatch, [_pull(3), _pull(7, head='pr/integrator/integration-97'), _pull(9, USER_LABEL)])
    assert turn.run() == [9, 7, 3]
    assert turn.secured == [9, 7, 3]
    turn.secured.clear()
    turn.light, turn.did = True, []
    turn.run()
    assert turn.secured == [], 'PLANTED CONTROL: a light runner makes the check, not this turn'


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
    assert [line for line in turn.said if 'the sweep asks again: unreachable' in line] == turn.said[-2:]


def test_one_request_that_fails_stops_no_other(monkeypatch: pytest.MonkeyPatch) -> None:
    turn = _Turn(monkeypatch, [_pull(3), _pull(4)])
    settle = forgelandfirst.settle

    def refused(root: Path, child: SimpleNamespace, *rest: object) -> object:
        if child.pr == 3:
            cause = 'no commit sha'
            raise ValueError(cause)
        return settle(root, child, *rest)

    monkeypatch.setattr(forgelandfirst, 'settle', refused)
    assert turn.run() == [4]
    assert '#3 was not landed first' in turn.said[0]


def test_the_head_it_judges_is_the_sweeps_own_reading() -> None:
    """2027-01-02: it read each head by a namesake that returns nothing, so no turn ever landed first; fakes hid it."""
    assert forgelandfirst.fetch_pull is forgeintegration.fetch_pull
    assert typing.get_type_hints(forgelandfirst.fetch_pull)['return'] is str
