"""The plan's preflight always runs BEFORE the code is asked, and the code's age at the issuer is said.

Measured 2026-11-23: ``sshhold open --plan --code C`` re-ran an ~11 s preflight while a code given in advance aged in
its 30 s window. ``--code`` is gone (2026-12-08): the door preflights, says READY, and only then is the code asked,
so the re-run costs the code nothing. PLANTED CONTROL: a blocked re-run refuses with "no code used".
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_lab.dev import sshholdplan
from dev_lab.dev.sshholdwire import HoldRefused
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import record_preflight
from dev_lab.ops.consent.plan import parsed

_PLAN = {'hosts': ['ops@h.example'], 'grants': [{'host': 'ops@h.example', 'action': 'ops.config', 'subject': 'a' * 64}]}


def _plan(tmp_path: Path, *, age: float | None) -> Path:
    path = tmp_path / 'p.plan.json'
    path.write_text(json.dumps(_PLAN), encoding='utf-8')
    if age is not None:
        record_preflight(parsed(_PLAN), home=tmp_path / 'home', now=1_000_000.0 - age)
    return path


def test_the_preflight_runs_before_the_code_even_on_a_green_a_second_old(tmp_path: Path) -> None:
    reran: list[str] = []
    said = sshholdplan.offered(
        _plan(tmp_path, age=1.0), None, rerun=lambda _p, _s: reran.append('preflight') or [], held=lambda _dest: False
    )
    assert reran == ['preflight']
    assert said == 'preflight: re-run here, green'


def test_a_blocked_rerun_refuses_with_no_code_used(tmp_path: Path) -> None:
    def blocked(_plan: Path, _steps: Path | None) -> list[str]:
        msg = 'no code used: the preflight this door ran itself is not green now'
        raise ConsentRefused(msg)

    with pytest.raises(HoldRefused, match='no code used'):
        sshholdplan.offered(_plan(tmp_path, age=None), None, rerun=blocked, held=lambda _dest: False)


def test_the_line_that_sends_the_code_says_how_long_after_it_was_given(tmp_path: Path) -> None:
    _, lines = sshholdplan.open_planned(
        1, '123456', _plan(tmp_path, age=None), 'abc', grant=lambda *_a: [], routes=lambda _dest: (),
        opener=lambda dest, *_a, **_k: f'{dest}: open', clock=lambda: 100.0, held=lambda _d: False,
        received=87.5,
    )  # fmt: skip
    assert lines[1] == 'code sent to the issuer 12.5 s after it was given'
