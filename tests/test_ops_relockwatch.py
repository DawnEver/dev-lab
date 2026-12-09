"""RELOCK-IS-CURRENT (PROPOSED): the break-glass tick relocks and alarms a served repo whose lock lags (D79).

The incident (2026-12-06): GitHub skipped dev-lab's hourly ``relock.yml`` after 12:12, the lock fell 51.9 h behind
lab-commons and every PR went red on ``lock/lag`` -- and nothing alerted, and nothing relocked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from dev_lab.dev.lockcheck import UNRESOLVED
from dev_lab.dev.relocktrigger import Run
from dev_lab.ops.relockwatch import STATE_FILE, WORKFLOW, Repo, watch

HOUR = 3600.0
NOW = 1_800_000_000.0
STALE = ('uv.lock pins lab-commons 3 landings (51.9 h) behind its integrate/main (window 8.0 h)',)


@dataclass
class Fake:
    lock: str = 'LOCK'
    runs: list[Run] = field(default_factory=list)
    dispatched: list[tuple[str, str]] = field(default_factory=list)
    refuse: str = ''

    def declaration(self, ref: str) -> str:
        raise AssertionError(ref)

    def file_at(self, path: str, ref: str) -> str:
        assert (path, ref) == ('uv.lock', 'integrate/main')
        return self.lock

    def workflow_runs(self, workflow: str) -> Sequence[Run]:
        assert workflow == WORKFLOW
        return self.runs

    def dispatch(self, workflow: str, ref: str) -> None:
        if self.refuse:
            raise OSError(self.refuse)
        self.dispatched.append((workflow, ref))
        self.runs.insert(0, Run(NOW, active=True))  # the dispatched run is queued: the next reader sees it


def _run(tmp_path: Path, repos: list[Repo], lagged: tuple[str, ...], *, now: float = NOW) -> list[tuple[str, str]]:
    alerts: list[tuple[str, str]] = []
    watch(repos, state=tmp_path, now=now, alert=lambda t, b: alerts.append((t, b)),
          integration_of=lambda _forge: 'integrate/main', lag=lambda _lock, _w: lagged)  # fmt: skip
    return alerts


def test_a_lagging_github_lock_triggers_its_relock_once_and_alerts_once(tmp_path: Path) -> None:
    forge = Fake(runs=[Run(NOW - 52 * HOUR, active=False)])
    repo = Repo('dev-lab', 'ci', forge)
    [(title, body)] = _run(tmp_path, [repo], STALE)
    assert 'RELOCK STALLED: dev-lab' in title
    assert STALE[0] in body, 'the lock/lag reading is the cause, not restated'
    assert 'triggered relock.yml on integrate/main' in body
    assert 'Door:' in body
    assert forge.dispatched == [(WORKFLOW, 'integrate/main')]
    assert _run(tmp_path, [repo], STALE, now=NOW + HOUR) == [], 'an hourly tick never repeats the alert'
    assert forge.dispatched == [(WORKFLOW, 'integrate/main')], 'the run in flight is not duplicated'


def test_a_lag_that_outlives_its_finished_run_is_triggered_again(tmp_path: Path) -> None:
    forge = Fake()
    repo = Repo('r', 'ci', forge)
    _run(tmp_path, [repo], STALE)
    forge.runs = [Run(NOW, active=False)]  # the run ended; the lock still lags an hour later
    _run(tmp_path, [repo], STALE, now=NOW + HOUR)
    assert len(forge.dispatched) == 2  # once per lag, again once its run is over


def test_recovery_clears_once(tmp_path: Path) -> None:
    repo = Repo('dev-lab', 'ci', Fake())
    _run(tmp_path, [repo], STALE)
    [(title, _)] = _run(tmp_path, [repo], ())
    assert title == 'relock current again: dev-lab'
    assert _run(tmp_path, [repo], ()) == []
    assert (tmp_path / STATE_FILE).read_text(encoding='utf-8').strip() == '{}'


def test_a_refused_dispatch_is_said(tmp_path: Path) -> None:
    forge = Fake(refuse='403 Resource not accessible by integration')
    [(_, body)] = _run(tmp_path, [Repo('r', 'ci', forge)], STALE)
    assert 'could not trigger relock.yml on integrate/main: 403' in body


def test_a_gitea_host_relock_names_its_duty_and_is_never_dispatched(tmp_path: Path) -> None:
    forge = Fake()
    [(_, body)] = _run(tmp_path, [Repo('g', 'host', forge)], STALE)
    assert '[ops.relock]' in body
    assert forge.dispatched == []


def test_other_relock_kinds_and_unresolved_readings_raise_nothing(tmp_path: Path) -> None:
    forge = Fake()
    assert _run(tmp_path, [Repo('h', 'hpc', forge)], STALE) == []
    assert _run(tmp_path, [Repo('r', 'ci', forge)], (f'{UNRESOLVED}: lab-commons: fetch failed',)) == []
    assert forge.dispatched == []
