"""The quota guard's half of retention: a pass gated on the pressure line plans nothing below it."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from dev_lab.dev.diskusage import Usage
from dev_lab.dev.retention import serve_pass
from dev_lab.dev.retentionplan import Plan

NOW = datetime(2026, 10, 13, 12, tzinfo=UTC)


def _pass(tmp_path: Path, usage: Usage | None) -> tuple[object, list[str]]:
    planned: list[str] = []

    def planner(*_a: object, **_k: object) -> Plan:
        planned.append('planned')
        return Plan(())

    done = serve_pass(
        tmp_path, cluster=True, home=tmp_path, account=tmp_path / 'lab', lock=tmp_path / 'r.lock', table={},
        usage=lambda: usage, live=lambda *_: (set(), []), say=lambda _: None, run=lambda *_a, **_k: None, now=NOW,
        planner=planner,
        only_over=True,
    )  # fmt: skip
    return done, planned


def test_below_the_pressure_line_the_gated_pass_plans_nothing(tmp_path: Path) -> None:
    done, planned = _pass(tmp_path, Usage(used=1, limit=100, files=1_000_000, files_limit=2_000_000))
    assert done is None
    assert planned == []


def test_at_the_pressure_line_the_gated_pass_runs_retention(tmp_path: Path) -> None:
    done, planned = _pass(tmp_path, Usage(used=1, limit=100, files=1_800_000, files_limit=2_000_000))
    assert done is not None
    assert planned == ['planned']


def test_an_unread_quota_leaves_the_gated_pass_to_the_routine_one(tmp_path: Path) -> None:
    done, planned = _pass(tmp_path, None)
    assert done is None
    assert planned == []
