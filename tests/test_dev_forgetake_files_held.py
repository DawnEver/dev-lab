"""A ``lacking files`` refusal on a cluster seat names who holds the files (v1 #1 61252): never a bare shortfall.

Ada ezztz and ezxmw9 sat ``not admitted: lacking files (44263 asked, 10800 free)`` with nothing saying which runs
or envs held the account's files, so the wait read as a silent stall.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from lab_commons.compute.model import Candidate, Resources, Supply

from dev_lab.dev.forgeclaim import Serving
from dev_lab.dev.forgetake import ClaimPass

NOW = datetime(2026, 11, 30, tzinfo=UTC)
WANTED = Candidate('r', 'main', 'a' * 40, 'base', 'part', NOW, 'slurm:u')


def _pass(files: float, held: list[int]) -> ClaimPass:
    def counted() -> str:
        held.append(1)
        return 'held by runs/aaaaaaaaaaaa 1436 files'

    none = cast('Any', None)
    return ClaimPass(
        Path(), none, Serving('linux', 'ada/u'), none, NOW, none, None, dry_run=True, repo='r',
        supply=Supply('slurm:u', Resources({'files': files})),
        size=lambda _w, _n: {'files': 44_263.0}, files_held=counted,
    )  # fmt: skip


def test_a_files_refusal_states_needed_against_free_and_names_the_holder() -> None:
    held: list[int] = []
    why = _pass(10_800.0, held)._admission(WANTED, frozenset())
    assert why == 'not admitted: lacking files (44263 asked, 10800 free); held by runs/aaaaaaaaaaaa 1436 files'
    assert _pass(50_000.0, held)._admission(WANTED, frozenset()) == '', 'PLANTED CONTROL: room admits'
    assert held == [1], 'the holders are counted only for a files refusal'


def test_a_files_or_submits_refusal_names_the_unsubmitted_runs_holding_them() -> None:
    claim = _pass(10_800.0, [])
    claim.unsubmitted_held = 'held by 2 unsubmitted runs: aaaaaaaaaaaa:base bbbbbbbbbbbb:base'
    why = claim._admission(WANTED, frozenset())
    assert why.endswith('; held by 2 unsubmitted runs: aaaaaaaaaaaa:base bbbbbbbbbbbb:base'), why
