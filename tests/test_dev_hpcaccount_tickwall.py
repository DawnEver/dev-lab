"""A cron tick is BOUNDED: its own lock, a holder record naming its phase, and a wall it ends itself at.

Measured 2026-11-23: one tick in a gather's tenth retry round held the lock for hours and silenced the host.
"""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_lab.dev import hpcaccount, tickholder
from dev_lab.dev.hpcaccount import spec as deploy_spec
from dev_lab.dev.hpcaccount import tick, tickwall

#: A serve that names its own phase in the record its tick handed it, then outlives any wall a test sets.
_SLOW = (
    'import time\n'
    'from dev_lab.dev.tickholder import phase\n'
    "phase('advancing the cluster run of abc123 (submitted)')\n"
    'time.sleep(60)\n'
)


def _wall(tmp_path: Path, wall_s: float) -> tickwall.Wall:
    record = tmp_path / 'alpha.lock.holder'
    tickholder.write(record, tickholder.Holder(1, None, '2026-11-23T09:57:00+00:00', wall_s, 'alpha'))
    return tickwall.Wall(record, wall_s)


def test_a_serve_past_the_wall_is_ended_and_the_line_names_the_phase_it_was_in(tmp_path: Path) -> None:
    lines: list[str] = []
    ran = tickwall.within([sys.executable, '-c', _SLOW], cwd=tmp_path, wall=_wall(tmp_path, 3.0), say=lines.append,
                          grace_s=5.0)  # fmt: skip
    assert ran.returncode == tickwall.WALL
    [line] = lines
    assert line.startswith('tick: ended at its wall after ')
    assert line.endswith(' s doing advancing the cluster run of abc123 (submitted)'), line


def test_planted_control_a_serve_inside_its_wall_keeps_its_own_exit_and_prints_nothing(tmp_path: Path) -> None:
    lines: list[str] = []
    ran = tickwall.within([sys.executable, '-c', 'raise SystemExit(3)'], cwd=tmp_path, wall=_wall(tmp_path, 120.0),
                          say=lines.append)  # fmt: skip
    assert ran.returncode == 3
    assert lines == []


def test_the_holder_record_lives_exactly_while_the_lock_is_held(tmp_path: Path) -> None:
    lock = tmp_path / 'serve' / 'alpha.lock'
    seen: list[tickholder.Holder | None] = []

    def body(wall: tickwall.Wall) -> int:
        wall.phase('refreshing alpha')
        seen.append(tickholder.read(tickholder.record_of(lock)))
        return 0

    assert tickwall.locked(lock, 'alpha', 2400.0, body) == 0
    [holder] = seen
    assert holder is not None
    assert (holder.repo, holder.wall_s, holder.phase) == ('alpha', 2400.0, 'refreshing alpha')
    assert not tickholder.record_of(lock).exists(), 'a released lock leaves no record behind'


def test_a_stopped_tick_ends_naming_its_phase_and_releases_the_lock(tmp_path: Path) -> None:
    lock = tmp_path / 'alpha.lock'
    lines: list[str] = []

    def body(wall: tickwall.Wall) -> int:
        wall.phase('serving alpha')
        raise tickwall.TickStopped

    assert tickwall.locked(lock, 'alpha', 60.0, body, say=lines.append) == tickwall.STOPPED
    assert lines[-1].startswith('tick: stopped after ')
    assert lines[-1].endswith('doing serving alpha')
    assert tickwall.locked(lock, 'alpha', 60.0, lambda _wall: 0) == 0, 'the lock was let go'


def test_the_cli_tick_runs_under_the_lock_and_wall_its_cron_line_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walls: list[tickwall.Wall | None] = []
    kits: list[list[str]] = []
    monkeypatch.setattr(tick, 'tick', lambda _name, **kw: walls.append(kw['wall']) or 0)
    monkeypatch.setattr(tick, 'refresh_kit', lambda names, **_kw: kits.append(names) or 0)  # D213: every tick
    lock = tmp_path / 'alpha.lock'
    assert hpcaccount.main(['tick', 'alpha', '--lock', str(lock), '--wall-minutes', '7']) == 0
    [wall] = walls
    assert wall is not None
    assert wall.wall_s == 420.0
    assert wall.record == tickholder.record_of(lock)
    assert kits == [['alpha']], 'the kit is refreshed inside the same locked body'
    walls.clear()
    assert hpcaccount.main(['tick', 'alpha']) == 0
    assert walls == [None], 'PLANTED CONTROL: no --lock, no wall'


#: A tick of another process holding the lock, in a named phase, until killed.
_HOLDER = (
    'import sys, time\n'
    'from pathlib import Path\n'
    'from dev_lab.dev.hpcaccount.tickwall import locked\n'
    'def body(wall):\n'
    "    wall.phase('advancing the cluster run of abc123 (submitted)')\n"
    "    print('held', flush=True)\n"
    '    time.sleep(60)\n'
    "locked(Path(sys.argv[1]), 'alpha', 2400.0, body)\n"
)


def test_a_held_lock_names_its_holder_pid_age_and_phase(tmp_path: Path) -> None:
    lock = tmp_path / 'alpha.lock'
    first = subprocess.Popen(
        [sys.executable, '-c', _HOLDER, str(lock)], stdout=subprocess.PIPE, text=True, encoding='utf-8'
    )
    try:
        assert first.stdout is not None
        assert first.stdout.readline().strip() == 'held'
        lines: list[str] = []
        seen: list[tickholder.Holder] = []
        assert tickwall.locked(lock, 'alpha', 60.0, lambda _w: 0, say=lines.append, on_held=seen.append) == (
            tickwall.HELD
        )
    finally:
        first.kill()
        first.wait(timeout=30)
    [line] = lines
    found = re.search(r'held by tick pid (\d+) since ', line)  # the venv launcher's child on Windows, not first.pid
    assert found, line
    assert line.endswith('in advancing the cluster run of abc123 (submitted) -- this tick does nothing (exit 75)')
    assert [holder.pid for holder in seen] == [int(found[1])], 'the live holder is handed on for the host card'


def test_planted_control_a_holder_that_wrote_no_record_is_said_so_and_never_published(tmp_path: Path) -> None:
    lock = tmp_path / 'alpha.lock'
    hold = 'import sys, time\nfrom pathlib import Path\nfrom dev_lab.dev.servelock import held\n'
    hold += "with held(Path(sys.argv[1])):\n    print('held', flush=True)\n    time.sleep(60)\n"
    first = subprocess.Popen(
        [sys.executable, '-c', hold, str(lock)], stdout=subprocess.PIPE, text=True, encoding='utf-8'
    )
    try:
        assert first.stdout is not None
        assert first.stdout.readline().strip() == 'held'
        lines: list[str] = []
        seen: list[tickholder.Holder] = []
        assert tickwall.locked(lock, 'alpha', 60.0, lambda _w: 0, say=lines.append, on_held=seen.append) == (
            tickwall.HELD
        )
    finally:
        first.kill()
        first.wait(timeout=30)
    assert 'held by a process that wrote no holder record' in lines[0]
    assert seen == []


def test_a_dead_holders_lock_is_taken_over_by_name(tmp_path: Path) -> None:
    lock = tmp_path / 'alpha.lock'
    dead = tickholder.Holder(999_999, 1, '2026-11-23T09:57:00+00:00', 2400.0, 'alpha', 'serving alpha')
    tickholder.write(tickholder.record_of(lock), dead)
    lines: list[str] = []
    assert tickwall.locked(lock, 'alpha', 60.0, lambda _w: 0, say=lines.append) == 0
    assert lines == [
        '[tick] alpha: took over the lock of dead tick pid 999999 (since 2026-11-23T09:57:00+00:00, in serving alpha)'
    ]


def test_describe_reads_the_holders_age() -> None:
    holder = tickholder.Holder(42, None, '2026-11-23T09:57:00+00:00', 2400.0, 'alpha', 'serving alpha')
    now = datetime(2026, 11, 23, 11, 0, tzinfo=UTC)
    assert tickholder.describe(holder, now) == (
        'held by tick pid 42 since 2026-11-23T09:57:00+00:00 (1 h 03 min) in serving alpha'
    )


def test_a_held_tick_marks_its_repos_host_card(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lab = deploy_spec.Repo(deploy_spec.KIT, 'https://f/o/dev-lab.git', 'trunk')
    alpha = deploy_spec.Repo('alpha', 'https://f/o/alpha.git', 'trunk')
    spec = deploy_spec.Deployment('h', str(tmp_path), '3.13', (lab, alpha))
    monkeypatch.setattr(tick, '_declared', lambda name, _path: (spec, alpha) if name == 'alpha' else f'{name}?')
    marked: list[tuple[Path, dict[str, object]]] = []
    holder = tickholder.Holder(42, None, '2026-11-23T09:57:00+00:00', 2400.0, 'alpha', 'serving alpha')
    line = tick.announce_held(
        'alpha', holder, config=tmp_path, mark=lambda c, _h, held: marked.append((c, held)) or 'updated'
    )
    assert line == '[tick] alpha: host card marked held (updated)'
    assert marked == [
        (deploy_spec.checkout_of(spec, alpha), {'pid': 42, 'since': holder.since, 'phase': 'serving alpha'})
    ]

    def refused(*_a: object) -> str:
        refusal = 'the forge refused the credential'
        raise OSError(refusal)

    assert 'not published: the forge refused' in tick.announce_held('alpha', holder, config=tmp_path, mark=refused)


def test_each_phase_ended_says_how_long_it_held_the_tick(tmp_path: Path) -> None:
    """Ada 2026-12-02: ticks hit their 40 min wall and nothing said which phase spent it -- only the last one's name.

    A phase change prints the phase just ended and its seconds, so the cron log alone ranks where a tick went.
    The record's first phase, ``starting``, is timed from the tick's own start.
    """
    record = tmp_path / 'alpha.lock.holder'
    tickholder.write(record, tickholder.Holder(1, None, '2026-12-02T12:00:00+00:00', 2400.0, 'alpha'))
    env = {tickholder.ENV: str(record)}
    lines: list[str] = []
    at = iter([datetime(2026, 12, 2, 12, 0, 5, tzinfo=UTC), datetime(2026, 12, 2, 12, 29, 5, tzinfo=UTC)])
    tickholder.phase('claiming and producing', env=env, now=lambda: next(at), say=lines.append)
    assert lines == ["[tick] phase 'starting' took 5 s"]
    tickholder.phase('tidying runs and storage', env=env, now=lambda: next(at), say=lines.append)
    assert lines[-1] == "[tick] phase 'claiming and producing' took 1740 s"
    holder = tickholder.read(record)
    assert holder is not None
    assert holder.phase == 'tidying runs and storage'


def _two_repo_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, hog: str
) -> tuple[list[str], list[tuple[str, str]]]:
    """``tick alpha beta`` through the CLI, each repo fresh and ours; *hog*'s serve spends the whole wall.

    Returns the repos whose serve ran, in order, and every ``(checkout, phase)`` published on a host card.
    """
    lab = deploy_spec.Repo(deploy_spec.KIT, 'https://f/o/dev-lab.git', 'trunk')
    repos = {name: deploy_spec.Repo(name, f'https://f/o/{name}.git', 'trunk') for name in ('alpha', 'beta')}
    spec = deploy_spec.Deployment('h', str(tmp_path), '3.13', (lab, *repos.values()), role=deploy_spec.VERIFICATION)
    monkeypatch.setattr(tick, '_declared', lambda name, _path: (spec, repos[name]))
    monkeypatch.setattr(tick.tickquota, 'guard', lambda *_a, **_kw: None)
    monkeypatch.setattr(tick, '_refresh', lambda *_a: '')
    monkeypatch.setattr(tick, '_ours', lambda *_a: True)
    monkeypatch.setattr(tick, 'serve_off', lambda *_a, **_kw: None)
    monkeypatch.setattr(tick, 'served', lambda _spec: set(repos))
    monkeypatch.setattr(tick, 'skipped', lambda *_a, **_kw: '')
    monkeypatch.setattr(tick, 'refresh_kit', lambda *_a, **_kw: 0)
    ran: list[str] = []
    marked: list[tuple[str, str]] = []

    def run(_argv: list[str], *, cwd: Path, wall: tickwall.Wall, **_kw: object) -> tickwall.Ran:
        ran.append(cwd.name)
        if cwd.name == hog:
            wall.start -= wall.wall_s  # its serve pass spent the whole wall
        return tickwall.Ran(0)

    def mark(checkout: Path, _host: str, held: dict[str, object]) -> str:
        marked.append((checkout.name, str(held['phase'])))
        return 'updated'

    real = tick.tick
    monkeypatch.setattr(tick, 'tick', lambda name, **kw: real(name, config=tmp_path, run=run, mark=mark, **kw))
    return ran, marked


def test_a_repo_the_wall_skipped_is_served_first_next_tick_and_its_card_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-11-28..12-16: the first repo's serve spent every tick's wall; the second was never served again.

    The tick serves its repos LEAST-RECENTLY-SERVED FIRST (never served first, ties as declared), and a repo the
    spent wall skips is published on its host card naming what the wall went to, not only in the cron log.
    """
    ran, marked = _two_repo_tick(tmp_path, monkeypatch, hog='alpha')
    lock = tmp_path / 'serve' / 'tick.lock'
    argv = ['tick', 'alpha', 'beta', '--lock', str(lock), '--wall-minutes', '40']
    assert hpcaccount.main(argv) == tickwall.WALL
    assert ran == ['alpha'], 'first tick: neither served before, so declared order; alpha spends the wall'
    assert marked == [('beta', 'not served: the wall went to alpha')]
    marked.clear()
    assert hpcaccount.main(argv) == 0, 'alpha, served last, spends the wall after beta was served'
    assert ran == ['alpha', 'beta', 'alpha'], 'second tick: beta, never served, goes first'
    assert marked == []


def test_planted_control_with_ample_wall_both_repos_are_served_in_declared_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran, marked = _two_repo_tick(tmp_path, monkeypatch, hog='')
    lock = tmp_path / 'serve' / 'tick.lock'
    assert hpcaccount.main(['tick', 'alpha', 'beta', '--lock', str(lock), '--wall-minutes', '40']) == 0
    assert ran == ['alpha', 'beta']
    assert marked == []
