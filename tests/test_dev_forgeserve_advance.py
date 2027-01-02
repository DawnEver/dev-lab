"""A run that cannot advance is not marked reached.

Measured 2026-12-01 on a cluster account, every stuck cargo run's
file read 0 h old each tick with its jobs gone, so retention's min_age was fed by the tick's own writes.
"""

from __future__ import annotations

import json
import os
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from lab_commons.config import CONFIG_ENV
from lab_commons.hpc.plan import Unplaceable
from lab_commons.hpc.run import NoRoom

from dev_lab.dev import _forgeserve_advance, forgerun, forgerunstate, hpcusage

SHA = 'c' * 40


def _advance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, step: object) -> float:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'config.toml'))
    run = forgerunstate.Run('https://f/o/r.git', SHA, 'main', 'c', 'o', 'm l h', phase='submitted', job_ids=('1',))
    path = forgerunstate.save(run)
    os.utime(path, (1.0, 1.0))
    monkeypatch.setattr(forgerun, 'advance', step)
    monkeypatch.setattr(_forgeserve_advance, 'forge_now', lambda _c: __import__('datetime').datetime.now())
    _forgeserve_advance.advance_runs(
        tmp_path, [run], client=lambda _r: cast(Any, SimpleNamespace(whoami=lambda: 'me')), machine='m', seat=None,
        lease=timedelta(hours=1), slurm=cast(Any, object()), why='', say=lambda _l: None, alarm=lambda _a: None,
    )  # fmt: skip
    return path.stat().st_mtime


def test_a_run_that_cannot_advance_keeps_its_mtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def stuck(*_a: object, **_k: object) -> None:
        msg = "an entry part's collected item names no 'node'"
        raise ValueError(msg)

    assert _advance(monkeypatch, tmp_path, stuck) == 1.0


def test_planted_control_an_advanced_run_is_marked_reached(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert _advance(monkeypatch, tmp_path, lambda _root, run, **_k: run) > 1.0


@pytest.mark.parametrize(('age_h', 'given_up'), [(7.0, True), (5.0, False)])
def test_a_run_whose_state_stays_cut_is_released_and_dropped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, age_h: float, given_up: bool
) -> None:
    """2027-01-02: two states cut by a full disk kept their claims and 355 000 files for 31 h, every job ended."""
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'config.toml'))
    run = forgerunstate.Run('https://f/o/r.git', SHA, 'main', 'c', 'o', 'm l h', phase='submitted', job_ids=('1',))
    path = forgerunstate.save(run)
    old = time.time() - age_h * 3600
    os.utime(path, (old, old))
    reasons: list[str] = []
    monkeypatch.setattr(_forgeserve_advance.forgerunpost, 'release', lambda _c, _r, why, _s: reasons.append(why))
    with pytest.raises(json.JSONDecodeError) as cut:
        json.loads('{"a": "b')
    done = _forgeserve_advance._given_up(
        run, cut.value, client=cast(Any, None), say=lambda _l: None, alarm=lambda _a: None
    )
    assert (done, path.exists(), len(reasons)) == (given_up, not given_up, int(given_up))
    other = ValueError('Slurm refused')
    assert not _forgeserve_advance._given_up(
        run, other, client=cast(Any, None), say=lambda _l: None, alarm=lambda _a: None
    ), 'PLANTED CONTROL: a refusal that may pass waits'


_LISTED = """run-aaaaaaaaaaaa-base|PENDING|4
run-aaaaaaaaaaaa-base|PENDING|4
run-bbbbbbbbbbbb-cargo|RUNNING|2
run-aaaaaaaaaaaa-base|RUNNING|1
"""


def test_the_runs_holding_the_cores_are_named_the_most_first() -> None:
    held = 'run-aaaaaaaaaaaa-base 1 running + 8 queued, run-bbbbbbbbbbbb-cargo 2 running + 0 queued'
    assert hpcusage.held_by(_LISTED) == held
    assert not hpcusage.held_by('\nslurm: a line of another shape\n')


@pytest.mark.parametrize('full', [NoRoom('headroom 0 CPU'), Unplaceable('headroom 0 CPU')])
def test_a_wait_for_cores_says_who_holds_them(full: Exception) -> None:
    """2027-01-01: a batch waited an hour on cores the queued tasks of other heads held, and no line said whose.

    PLANTED CONTROLS: another cause asks Slurm nothing, and a Slurm that does not answer leaves the wait as it was.
    """
    slurm = cast(Any, SimpleNamespace(holders=lambda: hpcusage.held_by(_LISTED)))
    said = _forgeserve_advance._why_it_waits(full, slurm)
    assert said.startswith('headroom 0 CPU; the cores are held by: run-aaaaaaaaaaaa-base 1 running + 8 queued')
    assert _forgeserve_advance._why_it_waits(ValueError('no node'), cast(Any, object())) == 'no node'

    def silent() -> str:
        msg = 'squeue timed out'
        raise RuntimeError(msg)

    assert _forgeserve_advance._why_it_waits(full, cast(Any, SimpleNamespace(holders=silent))) == 'headroom 0 CPU'
