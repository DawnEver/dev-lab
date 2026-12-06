"""A lane's own runs: a planted process tree whose test binaries live under the lane's target dirs."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import stoprun
from dev_lab.dev.lanerun import executable_of, lane_roots, lane_run, stop_lane
from dev_lab.dev.stoprun import stop


def _lane(tmp_path: Path) -> tuple[Path, Path, dict[int, tuple[int, str]], dict[int, str | None]]:
    lane = tmp_path / 'lane'
    outer = tmp_path / 'outer-target'
    (lane / '.cargo').mkdir(parents=True)
    (lane / '.cargo' / 'config.toml').write_text(f'[build]\ntarget-dir = {str(outer)!r}\n', encoding='utf-8')
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    table = {
        100: (1, 'cargo test'),
        101: (100, f'"{lane / "target" / "debug" / "deps" / "unit-0a1b.exe"}" --test-threads 8'),
        102: (101, f'{lane / "target" / "debug" / "deps" / "helper.exe"}'),
        200: (1, f'{outer / "debug" / "deps" / "other-9f.exe"}'),
        300: (1, 'python -m pytest tests'),
        301: (300, 'python worker'),
        400: (1, 'claude --resume'),
        500: (1, 'node bystander.js'),
    }
    cwds: dict[int, str | None] = {
        100: str(elsewhere), 101: str(elsewhere), 102: str(elsewhere), 200: str(elsewhere),
        300: str(lane), 301: str(elsewhere), 400: str(lane), 500: str(elsewhere),
    }  # fmt: skip
    return lane, outer, table, cwds


def test_the_executable_is_the_first_word_quoted_or_bare() -> None:
    assert executable_of('"C:/a b/t.exe" --x') == 'C:/a b/t.exe'
    assert executable_of('/lane/target/debug/t --x') == '/lane/target/debug/t'


def test_the_roots_are_the_lane_and_its_configured_target(tmp_path: Path) -> None:
    lane, outer, _, _ = _lane(tmp_path)
    assert lane_roots(lane) == (lane.resolve(), outer.resolve())


def test_a_test_binary_under_target_or_a_declared_target_dir_is_a_lane_run(tmp_path: Path) -> None:
    lane, _, table, cwds = _lane(tmp_path)
    roots = lane_roots(lane)
    assert 'executable' in (lane_run(101, table, cwds, roots) or '')
    assert lane_run(200, table, cwds, roots)
    assert 'cwd' in (lane_run(300, table, cwds, roots) or '')
    assert lane_run(400, table, cwds, roots) is None  # a session is never a run
    assert lane_run(500, table, cwds, roots) is None


def test_stop_pid_stops_an_unsigned_test_binary_of_the_lane_children_first(tmp_path: Path) -> None:
    lane, _, table, cwds = _lane(tmp_path)
    killed: list[int] = []
    assert stop(101, table, dry_run=False, kill=killed.append, cwds=cwds)[0] == 3  # no checkout: refused as before
    code, lines = stop(101, table, dry_run=False, kill=killed.append, cwds=cwds, checkout=lane)
    assert code == 0, lines
    assert killed == [102, 101]


def test_pid_with_a_named_lane_adopts_a_run_of_a_worktree_outside_the_callers_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--pid N --lane <path>``: the run lives in a named worktree, not the caller's checkout.

    PLANTED CONTROL: the same ``--pid`` without ``--lane`` is refused.
    """
    lane, _, table, cwds = _lane(tmp_path)
    caller = tmp_path / 'caller'
    caller.mkdir()
    monkeypatch.setattr(stoprun, 'process_table', lambda: table)
    monkeypatch.setattr(stoprun, 'process_cwds', lambda: cwds)
    assert stoprun.main(['--pid', '101', '--repo', str(caller), '--dry-run']) == 3
    assert 'would stop' not in ''.join(capsys.readouterr())
    assert stoprun.main(['--pid', '101', '--repo', str(caller), '--lane', str(lane), '--dry-run']) == 0
    said = ''.join(capsys.readouterr())
    assert 'a run of this lane' in said
    assert said.index('would stop 102') < said.index('would stop 101')


def test_a_run_of_another_checkout_names_the_named_lane_door(tmp_path: Path) -> None:
    _, _, table, cwds = _lane(tmp_path)
    lines = stoprun.owner_refusal(300, table, cwds, tmp_path / 'caller')
    assert any('--pid 300 --lane <that worktree>' in line for line in lines)


def test_stop_lane_stops_every_lane_run_children_first_and_spares_the_rest(tmp_path: Path) -> None:
    lane, _, table, cwds = _lane(tmp_path)
    killed: list[int] = []
    code, lines = stop_lane(
        table, cwds, lane_roots(lane), dry_run=False, kill=killed.append, gone=lambda _pid, _s: True
    )
    assert code == 0, lines
    assert killed.index(102) < killed.index(101)
    assert killed.index(301) < killed.index(300)
    assert sorted(killed) == [101, 102, 200, 300, 301]


def test_a_lane_run_that_survives_the_kill_is_named_with_its_cause(tmp_path: Path) -> None:
    lane, _, table, cwds = _lane(tmp_path)
    code, lines = stop_lane(
        table, cwds, lane_roots(lane), dry_run=False, kill=lambda _pid: None, gone=lambda pid, _s: pid != 200
    )
    assert code == 3
    assert any(line.startswith('not stopped 200: still alive') and 'ask the user' in line for line in lines)


def test_a_session_inside_a_lane_run_is_named_never_stopped(tmp_path: Path) -> None:
    lane, _, table, cwds = _lane(tmp_path)
    table[600] = (300, 'claude -p task')
    killed: list[int] = []
    code, lines = stop_lane(table, cwds, lane_roots(lane), dry_run=False, kill=killed.append, gone=lambda *_: True)
    assert code == 3
    assert 600 not in killed
    assert any(line.startswith('not stopped 600: an agent session') for line in lines)
