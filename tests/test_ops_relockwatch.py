"""RELOCK-IS-CURRENT (PROPOSED): the break-glass tick alarms a served repo whose relock stopped carrying its lock.

The incident (2026-12-06): GitHub skipped dev-lab's hourly ``relock.yml`` after 12:12, the lock fell 51.9 h behind
lab-commons and every PR went red on ``lock/lag`` -- and nothing alerted.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import pytest

from dev_lab.dev.lockcheck import UNRESOLVED
from dev_lab.ops.relockwatch import STATE_FILE, WORKFLOW, Repo, cron_interval, relock_interval, watch

HOUR = 3600.0
NOW = 1_800_000_000.0
STALE = ('uv.lock pins lab-commons 3 landings (51.9 h) behind its integrate/main (window 8.0 h)',)


@dataclass
class Fake:
    lock: str = 'LOCK'
    runs: list[float] = field(default_factory=list)
    dispatched: list[tuple[str, str]] = field(default_factory=list)
    refuse: str = ''

    def declaration(self, ref: str) -> str:
        raise AssertionError(ref)

    def file_at(self, path: str, ref: str) -> str:
        assert (path, ref) == ('uv.lock', 'integrate/main')
        return self.lock

    def workflow_runs(self, workflow: str) -> Sequence[float]:
        assert workflow == WORKFLOW
        return self.runs

    def dispatch(self, workflow: str, ref: str) -> None:
        if self.refuse:
            raise OSError(self.refuse)
        self.dispatched.append((workflow, ref))


def _run(tmp_path: Path, repos: list[Repo], lagged: tuple[str, ...], *, now: float = NOW) -> list[tuple[str, str]]:
    alerts: list[tuple[str, str]] = []
    watch(repos, state=tmp_path, now=now, alert=lambda t, b: alerts.append((t, b)),
          integration_of=lambda _forge: 'integrate/main', lag=lambda _lock, _w: lagged,
          interval=timedelta(hours=1))  # fmt: skip
    return alerts


def test_the_cron_interval_is_read_off_the_one_workflow_declaration() -> None:
    assert relock_interval() == timedelta(hours=1), 'relock.yml declares "23 * * * *"'
    assert cron_interval('0 */6 * * *') == timedelta(hours=6)
    assert cron_interval('0 3 * * *') == timedelta(days=1)
    with pytest.raises(ValueError, match='five-field'):
        cron_interval('hourly')


def test_a_stalled_github_relock_alerts_once_naming_its_last_run_and_is_dispatched_once(tmp_path: Path) -> None:
    forge = Fake(runs=[NOW - 52 * HOUR])
    repo = Repo('dev-lab', 'ci', forge)
    [(title, body)] = _run(tmp_path, [repo], STALE)
    assert 'RELOCK STALLED: dev-lab' in title
    assert STALE[0] in body, 'the lock/lag reading is the cause, not restated'
    assert 'no relock.yml run since' in body, 'names the last run time'
    assert 'the host dispatched relock.yml on integrate/main now' in body
    assert 'Door:' in body
    assert forge.dispatched == [(WORKFLOW, 'integrate/main')]
    assert _run(tmp_path, [repo], STALE, now=NOW + HOUR) == [], 'an hourly tick never repeats it'
    assert forge.dispatched == [(WORKFLOW, 'integrate/main')], 'dispatched once per condition'


def test_recovery_clears_once(tmp_path: Path) -> None:
    repo = Repo('dev-lab', 'ci', Fake(runs=[NOW - 52 * HOUR]))
    _run(tmp_path, [repo], STALE)
    [(title, _)] = _run(tmp_path, [repo], ())
    assert title == 'relock current again: dev-lab'
    assert _run(tmp_path, [repo], ()) == []
    assert (tmp_path / STATE_FILE).read_text(encoding='utf-8').strip() == '{}'


def test_a_recent_run_is_named_and_not_dispatched(tmp_path: Path) -> None:
    forge = Fake(runs=[NOW - 1.5 * HOUR])
    [(_, body)] = _run(tmp_path, [Repo('r', 'ci', forge)], STALE)
    assert 'last relock.yml run:' in body
    assert forge.dispatched == []


def test_no_run_listed_and_a_refused_dispatch_are_said(tmp_path: Path) -> None:
    forge = Fake(refuse='403 Resource not accessible by integration')
    [(_, body)] = _run(tmp_path, [Repo('r', 'ci', forge)], STALE)
    assert 'no relock.yml run listed' in body
    assert 'could not dispatch relock.yml on integrate/main: 403' in body


def test_a_run_that_stalls_after_the_alarm_is_dispatched_then(tmp_path: Path) -> None:
    forge = Fake(runs=[NOW - 1.5 * HOUR])
    repo = Repo('r', 'ci', forge)
    _run(tmp_path, [repo], STALE)
    [(title, _)] = _run(tmp_path, [repo], STALE, now=NOW + 2 * HOUR)
    assert 'dispatched by the host' in title
    assert forge.dispatched == [(WORKFLOW, 'integrate/main')]


def test_a_gitea_host_relock_names_its_duty_and_is_never_dispatched(tmp_path: Path) -> None:
    forge = Fake()
    [(_, body)] = _run(tmp_path, [Repo('g', 'host', forge)], STALE)
    assert '[ops.relock]' in body
    assert forge.dispatched == []


def test_other_relock_kinds_and_unresolved_readings_raise_nothing(tmp_path: Path) -> None:
    assert _run(tmp_path, [Repo('h', 'hpc', Fake())], STALE) == []
    assert _run(tmp_path, [Repo('r', 'ci', Fake())], (f'{UNRESOLVED}: lab-commons: fetch failed',)) == []
