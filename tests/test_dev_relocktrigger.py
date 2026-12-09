"""THE LOCK-LAG FAILURE TRIGGERS THE RELOCK (user ruling D79): the poller's serve step, over a fake forge."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dev_lab.dev import relocktrigger
from dev_lab.dev.lockcheck import UNRESOLVED
from dev_lab.dev.relock import BRANCH
from dev_lab.dev.relocktrigger import SETTLE, WORKFLOW, Run, step, trigger

NOW = 1_800_000_000.0
TRIGGERED = f'triggered {WORKFLOW} on integrate/main: the rolling {BRANCH} is rewritten in place'
STALE = ('uv.lock pins lab-commons 3 landings (51.9 h) behind its integrate/main (window 8.0 h)',)


@dataclass
class FakeForge:
    """A forge whose relock executor, once dispatched, queues one run and rewrites the rolling branch once."""

    runs: list[Run] = field(default_factory=list)
    dispatched: list[tuple[str, str]] = field(default_factory=list)
    branch_updates: dict[str, int] = field(default_factory=dict)

    def workflow_runs(self, workflow: str) -> Sequence[Run]:
        assert workflow == WORKFLOW
        return self.runs

    def dispatch(self, workflow: str, ref: str) -> None:
        self.dispatched.append((workflow, ref))
        self.runs.insert(0, Run(NOW, active=True))
        self.branch_updates[BRANCH] = self.branch_updates.get(BRANCH, 0) + 1  # the door rolls ONE branch in place


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(relocktrigger, 'load_policy', lambda _root: SimpleNamespace(integration='integrate/main'))
    monkeypatch.setattr(relocktrigger, 'roles_at', lambda _root: SimpleNamespace(kind=lambda _role: 'ci'))
    monkeypatch.setattr(relocktrigger, '_lock_at', lambda _root, ref: f'LOCK@{ref}')
    return tmp_path


def _tick(root: Path, forge: FakeForge, lagged: tuple[str, ...], said: list[str], now: float = NOW) -> bool:
    client: Any = object()

    def lag(lock: str, window: timedelta) -> tuple[str, ...]:
        assert lock == 'LOCK@origin/integrate/main'
        assert window == relocktrigger.LAG_WINDOW
        return lagged

    return step(
        root, client, say=said.append, now=datetime.fromtimestamp(now, UTC), lag=lag, executor=lambda _client: forge
    )


def test_a_lagging_lock_triggers_one_relock_and_one_rolling_branch_update(repo: Path) -> None:
    forge, said = FakeForge(), []
    assert _tick(repo, forge, STALE, said) is True
    assert forge.dispatched == [(WORKFLOW, 'integrate/main')]
    assert forge.branch_updates == {BRANCH: 1}
    [line] = said
    assert line == f'[relock] {STALE[0]}; {TRIGGERED}'


def test_a_second_tick_while_in_flight_triggers_nothing_and_says_so(repo: Path) -> None:
    forge, said = FakeForge(), []
    _tick(repo, forge, STALE, said)
    assert _tick(repo, forge, STALE, said, now=NOW + 300) is False
    assert forge.dispatched == [(WORKFLOW, 'integrate/main')]
    assert forge.branch_updates == {BRANCH: 1}
    assert 'a relock is in flight' in said[-1]
    assert 'not duplicated' in said[-1]


def test_a_current_lock_triggers_nothing_and_says_so(repo: Path) -> None:
    forge, said = FakeForge(), []
    assert _tick(repo, forge, (), said) is False
    assert forge.dispatched == []
    assert said == ['[relock] integrate/main uv.lock is within lock/lag: nothing to relock']


def test_an_unresolved_reading_is_no_lag(repo: Path) -> None:
    forge, said = FakeForge(), []
    assert _tick(repo, forge, (f'{UNRESOLVED}: lab-commons: fetch failed',), said) is False
    assert forge.dispatched == []


def test_a_host_bound_relock_is_said_never_dispatched(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(relocktrigger, 'roles_at', lambda _root: SimpleNamespace(kind=lambda _role: 'host'))
    forge, said = FakeForge(), []
    assert _tick(repo, forge, STALE, said) is False
    assert forge.dispatched == []
    assert '[ops.relock]' in said[-1]


def test_an_unreadable_lock_is_said(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unread(_root: Path, ref: str) -> str:
        msg = f'{ref}:uv.lock cannot be read'
        raise ValueError(msg)

    monkeypatch.setattr(relocktrigger, '_lock_at', unread)
    said: list[str] = []
    assert _tick(repo, FakeForge(), STALE, said) is False
    assert said[-1].startswith('[relock] the lock/lag reading did not run:')


def test_a_run_that_just_finished_settles_then_the_lag_triggers_again() -> None:
    forge = FakeForge(runs=[Run(NOW, active=False)])
    triggered, said = trigger(forge, 'integrate/main', NOW + 60)
    assert not triggered
    assert f'its {BRANCH} pull request carries it' in said
    assert trigger(forge, 'integrate/main', NOW + SETTLE.total_seconds() + 1)[0] is True
