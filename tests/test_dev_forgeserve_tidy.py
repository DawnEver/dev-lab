"""THE TIDY IS DUE ONCE PER PERIOD, NOT EVERY TICK, AND RUNS WITHIN ITS SLICE -- cleanup and the full retention pass.

Ada 2026-12-02: both accounts' ticks hit their 40 min wall, one read at the wall in "tidying runs and storage"; a
15 min cron then skipped two of every three slots behind the held lock, and verdicts lagged about an hour. Once per
hour bounded how often it ran, not how long: one tidy took 1256 s and the tick ended at its wall in it. The quota
guard before a claim still runs every tick.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_lab.dev._forgeserve_tidy import (
    GUARD_REST,
    TIDY_EVERY,
    TIDY_SLICE,
    mark_tidied,
    rested,
    tidy_due,
    tidy_when_due,
)
from dev_lab.dev.forgework import Client
from dev_lab.dev.retention import Freed

_GIT = 'git'
_START = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def _repo(tmp_path: Path) -> Path:
    subprocess.run([_GIT, 'init', '-q', str(tmp_path)], check=True, capture_output=True, timeout=60)
    return tmp_path


def test_the_tidy_runs_once_then_waits_its_period_then_runs_again(tmp_path: Path) -> None:
    """First tick: due. PLANTED CONTROL: a tick inside the period after a tidy is not due; one past it is."""
    root = _repo(tmp_path)
    assert tidy_due(root, now=_START)
    mark_tidied(root, now=_START)
    assert not tidy_due(root, now=_START + TIDY_EVERY - timedelta(minutes=1))
    assert tidy_due(root, now=_START + TIDY_EVERY + timedelta(minutes=1))


def test_a_root_with_no_git_directory_is_always_due(tmp_path: Path) -> None:
    """No place to keep the stamp: the tidy runs every tick, as before, never skipped forever."""
    mark_tidied(tmp_path / 'absent', now=_START)
    assert tidy_due(tmp_path / 'absent', now=_START)


class _Storage:
    """A retention pass over *items*, each taking *each* on the injected clock, stopping between items when spent."""

    def __init__(self, items: int, each: timedelta) -> None:
        self.left, self.each, self.now = list(range(items)), each, _START

    def clock(self) -> datetime:
        return self.now

    def retain(self, _root: Path, **kw: object) -> None:
        spent = kw['spent']
        assert callable(spent)
        while self.left and not spent():
            self.now += self.each
            self.left.pop(0)


def _no_client(_root: Path) -> Client:
    raise NotImplementedError  # a workstation seat cleans no artifact store


def _tidy(root: Path, storage: _Storage, said: list[str]) -> None:
    tidy_when_due(
        root, _no_client, 'repo', storage.retain, seat=None, who='h', clock=storage.clock, say=said.append,
        alarm=lambda _a: None,
    )  # fmt: skip


def test_a_tidy_longer_than_its_slice_stops_there_says_so_and_waits_its_period(tmp_path: Path) -> None:
    """Ada 2026-12-22: a scan longer than its slice was never marked: every tick ran it again and gathered nothing."""
    root, said = _repo(tmp_path), []
    storage = _Storage(items=8, each=TIDY_SLICE / 3)
    _tidy(root, storage, said)
    assert len(storage.left) == 5, 'it stopped between items once its slice was spent'
    assert any('tidy stopped at its slice after' in line for line in said)
    _tidy(root, storage, said)
    assert len(storage.left) == 5, 'the next tick does not start it again'
    storage.now += TIDY_EVERY
    _tidy(root, storage, said)
    assert len(storage.left) == 2, 'the next period takes what is left'


def test_a_tidy_that_fits_its_slice_completes_and_is_marked_tidied(tmp_path: Path) -> None:
    """PLANTED CONTROL: a tidy inside its slice runs every item and waits its period, as before."""
    root, said = _repo(tmp_path), []
    storage = _Storage(items=2, each=TIDY_SLICE / 3)
    _tidy(root, storage, said)
    assert not storage.left
    assert not any('stopped' in line for line in said)
    assert not tidy_due(root, now=storage.now + timedelta(minutes=1))


@pytest.mark.parametrize(
    ('found', 'scans'),
    [
        (Freed(0, 0, over=True, watch='QUOTA-NEAR on files'), 1),
        (Freed(9, 1, over=True), 2),
        (None, 2),
        (Freed(0, 0, over=True, watch='QUOTA-FULL on files'), 2),
    ],
    ids=['freed-nothing', 'freed-something', 'under-the-line', 'at-the-refuse-line'],
)
def test_the_quota_guard_rests_only_after_a_pass_that_freed_nothing(
    tmp_path: Path, found: Freed | None, scans: int
) -> None:
    """Ada 2026-12-22: a 240 s scan in every tick, freeing nothing, at 86 % of the files. The rest are controls."""
    now, calls = [_START], []
    guard = rested(_repo(tmp_path), lambda *_a, **_k: calls.append(1) or found, clock=lambda: now[0])
    assert guard() == found
    now[0] += timedelta(minutes=15)
    again = guard()
    assert (again.over, again.watch) == (found.over, found.watch) if again and found else again is found
    assert len(calls) == scans
    now[0] += GUARD_REST
    guard()
    assert len(calls) == scans + 1, 'the rest ends'
