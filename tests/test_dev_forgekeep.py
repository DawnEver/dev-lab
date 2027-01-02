"""``dev_lab.dev.forgekeep``: a cluster serve's housekeeping runs beside its turn, one at a time, in its old order."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest
from _forge_fake import run_git

from dev_lab.dev import forgekeep, tickholder
from dev_lab.dev.backgroundrun import common_dir
from dev_lab.dev.servelock import held

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.hpcaccount.tickwall import Wall


class _Child:
    pid = 7


@pytest.fixture
def root(tmp_path: Path) -> Path:
    run_git(tmp_path, 'init', '-q')
    return tmp_path


def test_a_turn_starts_the_housekeeping_and_leaves_one_that_still_runs_alone(root: Path) -> None:
    """2027-01-02: a turn of 40 minutes advanced its runs for 4, and each step of a run waited for the next turn."""
    spawned: list[list[str]] = []

    def spawn(argv: list[str], *, close_fds: bool, **_how: object) -> _Child:
        assert close_fds, 'it never holds the lock of the turn'
        spawned.append(argv)
        return _Child()

    assert 'pid 7' in forgekeep.start(root, spawn=spawn)
    assert spawned.pop()[-2:] == ['-m', 'dev_lab.dev.forgekeep']
    lock = common_dir(root) / forgekeep._LOCK
    with held(lock) as mine:
        assert mine
        tickholder.write(tickholder.record_of(lock), tickholder.Holder(9, None, '2027-01-02T00:00:00+00:00', 60.0, 'r',
                                                                      'tidying'))  # fmt: skip
        said = forgekeep.start(root, spawn=spawn)
    assert 'still runs' in said
    assert 'tidying' in said
    assert spawned == [], 'PLANTED CONTROL: one still runs, so none is started'


def test_the_pass_runs_under_the_lock_and_its_wall(root: Path) -> None:
    seen: list[tuple[list[str], float, bool]] = []

    class _Ran:
        returncode = 0

    def run(argv: list[str], *, cwd: Path, wall: Wall) -> _Ran:
        with held(common_dir(cwd) / forgekeep._LOCK) as free:
            seen.append((argv[-1:], wall.wall_s, free))
        return _Ran()

    assert forgekeep.bounded(root, run=run, wall_s=60.0) == 0
    assert seen == [(['--pass'], 60.0, False)]


def test_the_pass_lands_tidies_and_sweeps_in_that_order(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    for name in ('land_first', 'tidy_when_due', 'repo_wide', 'every_host'):
        monkeypatch.setattr(forgekeep, name, lambda *_a, _name=name, **_k: ran.append(_name))
    monkeypatch.setattr(forgekeep, 'origin_url', lambda _root: 'https://f/o/r.git')
    monkeypatch.setattr(forgekeep, 'read_cards', lambda _client: ())
    monkeypatch.setattr(forgekeep, 'serving_cards', lambda _root, cards: (cards, ()))
    polled = iter([True, False])
    monkeypatch.setattr(forgekeep, 'polls', lambda *_a: next(polled))
    for _ in range(2):
        forgekeep.housekeeping(root, lambda _r: cast('Any', object()), seat=None, host='h', ttl=timedelta(hours=1))
    first = ['land_first', 'tidy_when_due', 'repo_wide', 'every_host']
    assert ran == [*first, *(name for name in first if name != 'repo_wide')], 'only the elected poller sweeps'
