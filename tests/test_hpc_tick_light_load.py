"""A TICK THAT PUTS LESS LOAD ON THE SHARED FILESYSTEM (PROPOSED 2026-12-08: Ada's GPFS slowed for every user).

Three declared options: the tick skips itself when a cheap reading says the cluster is slow (``[schedule] slow_stat``,
``slow_load``); it ticks every 30 min unless ``[schedule] tick`` says otherwise, and may tick in whole hours; and the
uv cache may live outside the root (``[deploy] uv_cache``), its link mode derived or declared (``uv_link_mode``).

PLANTED CONTROLS: a fast stat and a light load run the tick; an undeclared cache stays ``<root>/cache/uv``, hardlinked.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest

from dev_lab.dev.hpcaccount import spec, tick, tickload
from dev_lab.dev.hpcaccount.cronline import cron_lines

_DEPLOY = {
    'host': 'h', 'root': '/r', 'role': 'verification',
    'repos': [{'name': 'dev-lab', 'url': 'https://x/dev-lab', 'ref': 'main'}],
}  # fmt: skip


def _clock(*readings: float):  # noqa: ANN202 -- a fake perf_counter
    values = list(readings)
    return lambda: values.pop(0)


def test_a_slow_stat_skips_the_tick_naming_the_reading_and_its_key(tmp_path: Path) -> None:
    why = tickload.slow(tmp_path, tmp_path, tickload.Lines(2.0, 0), probe=lambda *_: None, clock=_clock(0.0, 5.5))
    assert '5.50 s' in why
    assert 'slow_stat' in why


def test_a_heavy_login_load_skips_the_tick(tmp_path: Path) -> None:
    why = tickload.slow(
        tmp_path, tmp_path, tickload.Lines(2.0, 2.0), probe=lambda *_: None, load=lambda: 3.5, clock=_clock(0, 0.01)
    )
    assert 'slow_load' in why
    assert '3.50' in why


def test_planted_control_a_fast_stat_and_a_light_load_run_the_tick(tmp_path: Path) -> None:
    assert tickload.slow(tmp_path, tmp_path, tickload.Lines(2.0, 2.0), load=lambda: 0.4) == ''


def test_a_load_line_of_zero_reads_no_load(tmp_path: Path) -> None:
    assert tickload.slow(tmp_path, tmp_path, tickload.Lines(2.0, 0), load=lambda: 99.0) == ''


def test_a_failing_stat_is_a_reason(tmp_path: Path) -> None:
    assert 'not answering' in tickload.slow(tmp_path / 'gone', tmp_path / 'gone', tickload.Lines(2.0, 0))


def test_the_lines_are_declared_in_schedule_and_refused_by_name(tmp_path: Path) -> None:
    parsed = spec.parse({'deploy': _DEPLOY, 'schedule': {'slow_stat': '500 ms', 'slow_load': 0}}, tmp_path)
    assert parsed is not None
    assert parsed.slow == tickload.Lines(0.5, 0.0)
    with pytest.raises(ValueError, match='slow_load'):
        spec.parse({'deploy': _DEPLOY, 'schedule': {'slow_load': 'high'}}, tmp_path)


def test_the_tick_records_why_it_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    machine = tmp_path / 'machine.toml'
    machine.write_text(spec.render(spec.parse({'deploy': _DEPLOY}, tmp_path)), encoding='utf-8')  # type: ignore[arg-type]
    why = tick.skipped(['dev-lab'], home=tmp_path, config=machine, slow=lambda *_: 'stat took 9 s')
    assert why == 'stat took 9 s'
    said = capsys.readouterr()
    assert '[tick] skipped' in said.out + said.err
    assert tick.skipped(['dev-lab'], home=tmp_path, config=machine, slow=lambda *_: '') == ''


def test_the_default_tick_is_thirty_minutes_and_hours_are_a_cron_step(tmp_path: Path) -> None:
    assert spec.DEFAULT_TICK == 30 * 60
    two_hours = spec.parse({'deploy': _DEPLOY, 'schedule': {'tick': '2 h'}}, tmp_path)
    assert two_hours is not None
    assert two_hours.tick == 7200
    with pytest.raises(ValueError, match='whole hours dividing a day'):
        spec.parse({'deploy': _DEPLOY, 'schedule': {'tick': '5 h'}}, tmp_path)


def test_an_hourly_step_renders_an_hour_field(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    two_hours = spec.parse({'deploy': _DEPLOY, 'schedule': {'tick': '2 h'}}, tmp_path)
    assert two_hours is not None
    monkeypatch.setattr('dev_lab.dev.hpcaccount.cronline.ticked', lambda s, **_: s.repos)
    (line,) = cron_lines(two_hours, tmp_path)
    minute, hour = line.split()[:2]
    assert minute.isdigit()
    assert hour.endswith('-23/2')


def test_planted_control_an_undeclared_cache_is_the_roots_hardlinked() -> None:
    parsed = spec.parse({'deploy': _DEPLOY}, Path('m.toml'))
    assert parsed is not None
    assert spec.uv_placement(parsed) == (spec.uv_cache('/r'), 'hardlink')


def test_a_cache_outside_the_root_copies_and_a_declared_mode_wins(tmp_path: Path) -> None:
    local = spec.parse({'deploy': {**_DEPLOY, 'uv_cache': '/tmp/acct-uv'}}, tmp_path)  # noqa: S108 -- node-local
    shared = spec.parse({'deploy': {**_DEPLOY, 'uv_cache': '/share/uv', 'uv_link_mode': 'clone'}}, tmp_path)
    assert local is not None
    assert shared is not None
    assert spec.uv_placement(local) == (Path('/tmp/acct-uv'), 'copy')  # noqa: S108
    assert spec.uv_placement(shared) == (Path('/share/uv'), 'clone')
    env = spec.tick_environment(tmp_path, '/r', uv=spec.uv_placement(local))
    assert f'UV_CACHE_DIR={shlex.quote(str(Path("/tmp/acct-uv")))}' in env  # noqa: S108
    assert 'UV_LINK_MODE=copy' in env
    assert 'uv_cache = "/share/uv"' in spec.render(shared)
    with pytest.raises(ValueError, match='uv_link_mode'):
        spec.parse({'deploy': {**_DEPLOY, 'uv_link_mode': 'reflink'}}, tmp_path)
