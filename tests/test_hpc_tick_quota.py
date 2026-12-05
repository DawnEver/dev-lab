"""THE TICK SWEEPS EVERY TICK AND READS ITS QUOTA (user rulings 2026-12-05).

Finished trees go with no approval, the full pass runs at ``refuse``, and the alarm fires ONLY when that full pass
still leaves the account at the line.

PLANTED CONTROLS: under the refuse line the tick neither alarms nor runs the kit's retention; a full pass that gets
below the line pages nobody.
"""

from __future__ import annotations

import sys
from pathlib import Path

from dev_lab.dev import quotawatch
from dev_lab.dev.diskusage import Usage
from dev_lab.dev.forgealarm import STORAGE, Alarm
from dev_lab.dev.hpcaccount import tickquota
from dev_lab.dev.hpcaccount.steps import Step, Tools

_GB = 1024**3


def _step(tmp_path: Path) -> tuple[Step, Path]:
    calls = tmp_path / 'calls.log'
    log = tmp_path / 'log.py'
    log.write_text('import sys\nopen(sys.argv[1], "a").write(" ".join(sys.argv[2:]) + "\\n")\n', encoding='utf-8')
    return Step(Tools(sh=(sys.executable, str(log), str(calls))), dry=False), calls


def _guard(tmp_path: Path, *used_gb: int) -> tuple[str, list[Alarm], Path, list[bool]]:
    """The guard over reads of *used_gb* in turn (the last repeats); the sweeps it ran, by their ``full``."""
    step, calls = _step(tmp_path)
    alarms: list[Alarm] = []
    sweeps: list[bool] = []
    reads = list(used_gb)

    def read(_home: Path) -> Usage:
        return Usage((reads.pop(0) if len(reads) > 1 else reads[0]) * _GB, 1000 * _GB, None, None)

    name = tickquota.guard(
        step, root='/acct/lab', checkout=tmp_path, home=tmp_path, repo='https://forge.example/app.git', who='acct',
        alarm=alarms.append, read=read, sweep=lambda _root, full: sweeps.append(full),
    )  # fmt: skip
    return name, alarms, calls, sweeps


def test_the_lines_are_the_declared_policy_ones() -> None:
    lines = quotawatch.declared_lines({})
    assert (lines.pressure, lines.refuse) == (0.85, 0.95)


def test_every_tick_sweeps_finished_trees_with_no_approval(tmp_path: Path) -> None:
    name, alarms, calls, sweeps = _guard(tmp_path, 500)
    assert (name, alarms, sweeps) == ('', [], [False])
    assert not calls.exists()


def test_at_the_pressure_line_the_tick_sweeps_and_pages_nobody(tmp_path: Path) -> None:
    name, alarms, calls, sweeps = _guard(tmp_path, 870)
    assert name == quotawatch.NEAR
    assert (alarms, sweeps) == ([], [False])
    assert not calls.exists(), 'the kit retention is the serve pass below the refuse line'


def test_at_the_refuse_line_the_full_pass_runs_and_below_it_after_nobody_is_paged(tmp_path: Path) -> None:
    name, alarms, calls, sweeps = _guard(tmp_path, 1001, 600)
    assert sweeps == [False, True]
    assert 'dev_lab.dev.retention --cluster --apply' in calls.read_text(encoding='utf-8')
    assert (name, alarms) == ('', [])


def test_the_alarm_fires_only_when_the_full_pass_cannot_get_below_the_line(tmp_path: Path) -> None:
    name, alarms, _calls, sweeps = _guard(tmp_path, 1001, 990)
    assert sweeps == [False, True]
    assert name == quotawatch.FULL
    assert [(a.kind, a.repo) for a in alarms] == [(STORAGE, 'https://forge.example/app.git')]
    assert 'still at' in alarms[0].subject
