"""An unsubmitted cluster run is charged only what it has not yet created, and only while it is fresh.

Measured: admission refused ``lacking files (44767 asked, 0 free), submits (1 asked, 0 free)`` at 59.6% of the
file quota -- every CLAIMED/SUBMITTING run was charged its FULL sized demand each round, though its tree already sat
on disk (counted by the quota reading: a double count) and runs stuck behind a fault were re-charged forever.
"""

from __future__ import annotations

from pathlib import Path

from lab_commons.compute.model import Demand

from dev_lab.dev import forgerunstate
from dev_lab.dev.forgerounds import UNSUBMITTED_STALE_S, unsubmitted_charges

SIZED = Demand({'files': 44_767.0, 'submits': 1.0})
NOW = 1_000_000.0


def _run(n: int) -> forgerunstate.Run:
    return forgerunstate.Run('r', f'{n:040x}', 'main', 'c', f'/o/{n}', 'owner', platform='base')


def test_fourteen_stale_claimed_runs_with_trees_on_disk_leave_room_for_one_more(tmp_path: Path) -> None:
    runs = [_run(n) for n in range(14)]
    for run in runs:
        (tmp_path / run.sha).mkdir()
    old = NOW - 2 * UNSUBMITTED_STALE_S
    charges = unsubmitted_charges(
        runs, lambda _needs: SIZED, tree=lambda run: tmp_path / run.sha, born=lambda _run: old, now=NOW
    )
    supply = {'files': 808_000.0, 'submits': 14.0}
    for name, free in supply.items():
        assert SIZED[name] + sum(charge[name] for charge in charges.running) <= free, (name, charges)
    assert len(charges.stale) == 14, 'every stale run is reported by name'


def test_a_fresh_claimed_run_with_no_tree_is_charged_in_full(tmp_path: Path) -> None:
    charges = unsubmitted_charges(
        [_run(1)], lambda _needs: SIZED, tree=lambda run: tmp_path / run.sha, born=lambda _run: NOW, now=NOW
    )
    assert list(charges.running) == [SIZED], 'PLANTED CONTROL: nothing on disk yet, nothing stale'
    assert charges.held == f'held by 1 unsubmitted runs: {_run(1).sha[:12]}:base'


def test_a_fresh_run_whose_tree_exists_keeps_its_submit_but_not_its_files(tmp_path: Path) -> None:
    (tmp_path / _run(1).sha).mkdir()
    charges = unsubmitted_charges(
        [_run(1)], lambda _needs: SIZED, tree=lambda run: tmp_path / run.sha, born=lambda _run: NOW, now=NOW
    )
    assert [dict(c) for c in charges.running] == [{'submits': 1.0}]
