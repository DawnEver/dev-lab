"""RELOCK-RED-ALARMS (PROPOSED): a relock PR red past the relock window alarms once per repo, naming the check.

The incident (cc-config #115, 2026-12-14): the newer kit added ``::family::SCRIPT-MATCHES-LANGUAGE``, which the
repo failed; the ops relock force-pushed the red PR for three days, the pins drifted ~280 h, and nothing alerted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.ops.relockred import RED_FILE, stood_red

HOUR = 3600.0
NOW = 1_800_000_000.0
CHECK = 'family: 1 refusal -- ::family::SCRIPT-MATCHES-LANGUAGE scripts/x.sh'
PINS = ('uv.lock pins dev-lab 40 landings (280.0 h) behind its integrate/main (window 8.0 h)',)


@dataclass
class Fake:
    statuses_of: dict[str, list[CommitStatus]] = field(default_factory=dict)
    relock: tuple[int, str] | None = (115, 'abc123')

    def relock_pull(self) -> tuple[int, str] | None:
        return self.relock

    def statuses(self, head: str) -> list[CommitStatus]:
        return self.statuses_of.get(head, [])


def _red() -> Fake:
    return Fake({'abc123': [
        CommitStatus('tests/family', 'failure', CHECK, ''),
        CommitStatus('tests/unit', 'success', 'passed', ''),
        CommitStatus('tests/review', 'failure', 'advisory, never a part', ''),
    ]})  # fmt: skip


def _run(tmp_path: Path, forge: Fake, *, now: float) -> list[tuple[str, str]]:
    alerts: list[tuple[str, str]] = []
    stood_red('cc-config', forge, integration='integrate/main', pins=PINS, state=tmp_path, now=now,
              alert=lambda t, b: alerts.append((t, b)))  # fmt: skip
    return alerts


def test_a_relock_pr_red_past_the_window_alarms_once_naming_the_check_pins_and_door(tmp_path: Path) -> None:
    forge = _red()
    assert _run(tmp_path, forge, now=NOW) == [], 'red-but-young: the first red tick only records'
    assert _run(tmp_path, forge, now=NOW + 7 * HOUR) == []
    [(title, body)] = _run(tmp_path, forge, now=NOW + 9 * HOUR)
    assert 'cc-config' in title
    assert '#115' in title
    assert f'tests/family: {CHECK}' in body
    assert 'tests/review' not in body, 'the advisory review is no required part'
    assert PINS[0] in body
    assert 'Door:' in body
    assert 'integrate/main' in body
    assert _run(tmp_path, forge, now=NOW + 10 * HOUR) == [], 'deduplicated: one alarm per repo'


def test_a_green_relock_pr_raises_nothing_and_clears_the_record(tmp_path: Path) -> None:
    red = _red()
    _run(tmp_path, red, now=NOW)
    green = Fake({'abc123': [CommitStatus('tests/family', 'success', 'passed', '')]})
    assert _run(tmp_path, green, now=NOW + 9 * HOUR) == []
    assert (tmp_path / RED_FILE).read_text(encoding='utf-8').strip() == '{}'
    assert _run(tmp_path, red, now=NOW + 10 * HOUR) == [], 'red again starts a new window'


def test_no_relock_pr_raises_nothing(tmp_path: Path) -> None:
    assert _run(tmp_path, Fake(relock=None), now=NOW + 99 * HOUR) == []
