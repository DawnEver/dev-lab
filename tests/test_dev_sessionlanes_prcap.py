"""The Stop census reminds a seat holding more than OPEN_PR_CAP open PRs; a reminder only (D474), never a refusal."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pytest

from dev_lab.dev import machinehooks, sessionlanes


def test_more_than_the_cap_says_one_warn_line_naming_the_count_and_the_cap() -> None:
    said = sessionlanes.cap_lines(sessionlanes.OPEN_PR_CAP + 2, seat='seat-a')
    assert len(said) == 1
    assert said[0].startswith('WARN:')
    assert f'{sessionlanes.OPEN_PR_CAP + 2} open PRs' in said[0]
    assert f'cap {sessionlanes.OPEN_PR_CAP}' in said[0]
    assert 'seat-a' in said[0]


@pytest.mark.parametrize('count', [None, 0, sessionlanes.OPEN_PR_CAP])
def test_at_or_under_the_cap_or_unknown_says_nothing(count: int | None) -> None:
    assert sessionlanes.cap_lines(count, seat='seat-a') == []


def test_the_count_is_this_seats_own_open_prs_across_every_repo() -> None:
    bodies = {'a': ['[seat-a · claude · pr/x/y]\nbody', '[seat-b · claude · pr/x/z]', ''], 'b': ['[seat-a · codex]']}
    assert sessionlanes.seat_open_prs('seat-a', bodies.values, bound_s=5) == 2


def test_a_slow_forge_is_abandoned_at_the_bound_and_counts_unknown() -> None:
    def slow() -> list[list[str]]:
        time.sleep(3)
        return [['[seat-a]'] * 9]

    started = time.monotonic()
    assert sessionlanes.seat_open_prs('seat-a', slow, bound_s=0.2) is None
    assert time.monotonic() - started < 2


def test_a_forge_failure_counts_unknown() -> None:
    def broken() -> list[list[str]]:
        msg = 'down'
        raise OSError(msg)

    assert sessionlanes.seat_open_prs('seat-a', broken, bound_s=5) is None


def test_over_the_cap_the_stop_hook_only_warns_and_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessionlanes, 'own_open_prs', lambda: ('seat-a', 40))
    monkeypatch.setattr(sessionlanes, 'leftovers', lambda *_a, **_k: [])
    out = io.StringIO()
    payload = json.dumps({'cwd': str(tmp_path)})
    code = machinehooks.main(['run', 'Stop'], stdin=io.StringIO(payload), out=out)
    assert code == 0
    said = out.getvalue().splitlines()
    assert len(said) == 1
    assert said[0].startswith('WARN:')
    assert 'REFUSED' not in out.getvalue()


def _lanes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, count: int) -> list[Path]:
    lanes = [tmp_path / f'lane{i}' for i in range(count)]
    monkeypatch.setattr(sessionlanes, 'main_checkout', lambda _tree: tmp_path / 'main')
    monkeypatch.setattr(sessionlanes, '_trees', lambda _main: [(lane, f'pr/t/{lane.name}') for lane in lanes])
    monkeypatch.setattr(sessionlanes, '_touched', lambda _lane, _since: True)
    monkeypatch.setattr(sessionlanes, '_left', lambda _lane, _branch: ['uncommitted changes'])
    return lanes


def test_the_census_stops_at_its_budget_naming_the_unchecked_lanes_and_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1542: a box of many lanes stops at the budget and says how many lanes went unchecked and where to see all."""
    lanes = _lanes(monkeypatch, tmp_path, 5)
    ticks = iter(range(100))
    said = sessionlanes.leftovers(tmp_path, since=0, own=lanes[3], budget_s=2, clock=lambda: float(next(ticks)))
    assert said[0].startswith(f'LEFTOVER: lane {lanes[3].as_posix()}')  # the own lane comes first
    assert said[-1].startswith('LEFTOVER census stopped at its 2 s budget: 3 of 5 lane(s) not checked')
    assert sessionlanes.ALL_DOOR in said[-1]


def test_without_a_budget_the_census_checks_every_lane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _lanes(monkeypatch, tmp_path, 5)
    assert len(sessionlanes.leftovers(tmp_path, since=0)) == 5


def test_unpushed_work_is_judged_on_local_refs_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The census never reaches the network: every git call it makes reads local refs (no fetch or ls-remote)."""
    calls: list[tuple[str, ...]] = []

    def local(_tree: Path, *args: str) -> str:
        calls.append(args)
        return '2' if args[0] == 'rev-list' else ''

    monkeypatch.setattr(sessionlanes, 'git_out', local)
    monkeypatch.setattr(sessionlanes, 'unpushed_count', lambda *_a, **_k: 2)
    assert sessionlanes._left(Path(), 'pr/t/x') == ['2 unpushed commit(s)']
    assert all(call[0] in {'status', 'rev-parse', 'rev-list'} for call in calls)
