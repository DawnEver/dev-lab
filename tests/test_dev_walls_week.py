"""The goal measured per week (D586): time from a wall found to its fix landed, and the silent-hang count."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_lab.dev import metrics_report
from dev_lab.dev._walls_week import Week, weekly


def _wall(ts: str, rule: str, *, remedy: bool = False, cause: str = 'refused') -> dict[str, object]:
    return {'ts': ts, 'session': 's', 'rule': rule, 'remedy_present': remedy, 'cause': cause}


def _closed(ts: str, rule: str) -> dict[str, object]:
    return {'ts': ts, 'session': 's', 'rule': rule, 'closed_by': 'abc1234'}


SINCE, UNTIL = datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 14, tzinfo=UTC)


def test_a_wall_is_measured_from_its_first_sighting_to_its_closure_in_the_week_it_closed() -> None:
    lines = [
        _wall('2026-12-01T00:00:00+00:00', 'UNNAMED-A'),
        _wall('2026-12-01T05:00:00+00:00', 'UNNAMED-A'),  # seen again: the first sighting counts
        _closed('2026-12-01T10:00:00+00:00', 'UNNAMED-A'),
        _wall('2026-12-08T00:00:00+00:00', 'UNNAMED-B'),
        _closed('2026-12-09T00:00:00+00:00', 'UNNAMED-B'),
        _wall('2026-12-08T00:00:00+00:00', 'DOOR-NAMED', remedy=True),  # a wall naming its door is no gap
    ]
    assert weekly(lines, since=SINCE, until=UNTIL) == [
        Week('2026-W49', found=1, fixed=1, median_wall_to_fix_h=10.0, silent_hangs=0),
        Week('2026-W50', found=1, fixed=1, median_wall_to_fix_h=24.0, silent_hangs=0),
    ]


def test_a_doorless_timeout_is_a_silent_hang_and_a_named_deadline_is_not() -> None:
    lines = [
        _wall('2026-12-02T00:00:00+00:00', 'HARNESS-REFUSAL', cause='Command timed out after 2m 0s'),
        _wall('2026-12-02T01:00:00+00:00', 'FORGE-VERB-DEADLINE', remedy=True, cause='past its deadline'),
    ]
    week = weekly(lines, since=SINCE, until=UNTIL)[0]
    assert (week.found, week.fixed, week.median_wall_to_fix_h, week.silent_hangs) == (1, 0, None, 1)


def test_the_metrics_report_prints_the_weekly_walls_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    day = tmp_path / 'output' / 'logs' / '26' / '12' / '01' / 'walls'
    day.mkdir(parents=True)
    rows = [_wall('2026-12-01T00:00:00+00:00', 'UNNAMED-A'), _closed('2026-12-01T02:00:00+00:00', 'UNNAMED-A')]
    (day / 'walls.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
    monkeypatch.setattr(metrics_report, 'family', lambda: [tmp_path])
    monkeypatch.setattr(metrics_report, '_measure', lambda *_a, **_k: {'repo': 'r'})
    monkeypatch.setattr(metrics_report, 'asdict', lambda found: found)
    assert metrics_report.main(['--since', SINCE.isoformat(), '--until', UNTIL.isoformat()]) == 0
    said = capsys.readouterr()
    out = said.out + said.err
    assert 'walls by week' in out
    assert '2026-W49' in out
    assert '2.0' in out
