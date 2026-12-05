"""THE TICK READS ITS QUOTA FIRST (user order 2026-12-05): alarm at ``pressure``, its own retention at ``refuse``.

PLANTED CONTROL: under both lines the tick neither alarms nor deletes.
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


def _guard(tmp_path: Path, used_gb: int) -> tuple[str, list[Alarm], Path]:
    step, calls = _step(tmp_path)
    alarms: list[Alarm] = []
    name = tickquota.guard(
        step, root='/acct/lab', checkout=tmp_path, home=tmp_path, repo='https://forge.example/app.git', who='acct',
        alarm=alarms.append, read=lambda _home: Usage(used_gb * _GB, 1000 * _GB, None, None),
    )  # fmt: skip
    return name, alarms, calls


def test_the_lines_are_the_declared_policy_ones() -> None:
    lines = quotawatch.declared_lines({})
    assert (lines.pressure, lines.refuse) == (0.85, 0.95)


def test_at_the_pressure_line_the_tick_alarms_and_deletes_nothing(tmp_path: Path) -> None:
    name, alarms, calls = _guard(tmp_path, 870)
    assert name == quotawatch.NEAR
    assert [(a.kind, a.repo) for a in alarms] == [(STORAGE, 'https://forge.example/app.git')]
    assert not calls.exists(), 'retention is the serve pass below the refuse line'


def test_at_the_refuse_line_the_tick_runs_retention_apply_itself(tmp_path: Path) -> None:
    name, alarms, calls = _guard(tmp_path, 1001)
    assert name == quotawatch.FULL
    assert len(alarms) == 1
    assert quotawatch.FULL in alarms[0].subject
    assert 'dev_lab.dev.retention --cluster --apply' in calls.read_text(encoding='utf-8')


def test_planted_control_under_both_lines_nothing_happens(tmp_path: Path) -> None:
    name, alarms, calls = _guard(tmp_path, 500)
    assert (name, alarms) == ('', [])
    assert not calls.exists()
