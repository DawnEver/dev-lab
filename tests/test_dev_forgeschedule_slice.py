"""``candidates`` within the tick's time slice: the per-ref sweep stops when the slice is spent, and says how far.

MEASURED 2026-12-03 (Ada, a served repo): a serve ran its whole 40-min wall, claimed nothing and wrote no
per-request line -- the discovery sweep (one forge read per served sha) is outside the slice ``consider`` honors.
PLANTED CONTROL: the integration ref is swept even with the slice spent; an unspent slice sweeps every ref, silently.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from lab_commons.compute.model import INTEGRATION, PR, Schedule

from dev_lab.dev import forgeschedule
from dev_lab.dev.forgeschedule import SLICE_SPENT
from dev_lab.dev.forgework import GITEA, Client
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.roles import HPC

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
_REFS = [
    ('pr/a', 'a' * 40, PR, (), 1, 'bob'),
    ('integrate/main', 'i' * 40, INTEGRATION, (), 0, ''),
    ('pr/b', 'b' * 40, PR, (), 2, 'bob'),
]


def _found(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, spent: bool) -> tuple[set[str], list[str]]:
    monkeypatch.setattr(forgeschedule, 'roles_at', lambda _root: SimpleNamespace(kind=lambda _role: HPC))
    monkeypatch.setattr(forgeschedule, 'served_refs', lambda *_a, **_k: list(_REFS))
    monkeypatch.setattr(forgeschedule, 'request_candidates', lambda *_a, **_k: [])
    monkeypatch.setattr(forgeschedule, 'commit_times', lambda *_a: {})
    monkeypatch.setattr(forgeschedule, 'landed_refs', lambda *_a: frozenset({'pr/landed'}))
    monkeypatch.setattr(forgeschedule, 'origin_hosts', lambda *_a: {})
    monkeypatch.setattr(forgeschedule.cargostep, 'prefetch', lambda *_a: None)
    monkeypatch.setattr(forgeschedule, 'optional_needs_each', lambda *_a: {})
    monkeypatch.setattr(forgeschedule, 'walks', lambda *_a: {})
    monkeypatch.setattr(forgeschedule, 'waiting_since', lambda *_a, **_k: {})
    monkeypatch.setattr(forgeschedule, '_with_cargo', lambda _r, _c, _sha, needed: list(needed))
    monkeypatch.setattr(forgeschedule, '_scarce', lambda *_a: frozenset())
    monkeypatch.setattr(forgeschedule, 'train_refs', lambda _root: ())
    monkeypatch.setattr(forgeschedule, 'head_login', lambda *_a: 'bob')
    monkeypatch.setattr(forgeschedule, '_ref_served', lambda *_a: True)
    said: list[str] = []
    found = forgeschedule.candidates(
        tmp_path, cast('Client', SimpleNamespace(backend=GITEA)), repo='o/r', parts=lambda _sha: ('base',),
        schedule=Schedule(), policy=Policy(integration='integrate/main'), now=NOW, say=said.append, spent=lambda: spent,
    )  # fmt: skip
    return {one.ref for one in found}, said


def test_a_spent_slice_stops_the_sweep_sweeps_integration_and_says_how_far(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    refs, said = _found(monkeypatch, tmp_path, spent=True)
    assert refs == {'integrate/main'}
    (line,) = [one for one in said if SLICE_SPENT in one]
    assert 'swept 1 of 3 served refs' in line


def test_an_unspent_slice_sweeps_every_ref_and_says_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    refs, said = _found(monkeypatch, tmp_path, spent=False)
    assert refs == {'pr/a', 'integrate/main', 'pr/b'}
    assert not [one for one in said if SLICE_SPENT in one]


@pytest.mark.parametrize('first', [True, False])
def test_a_head_already_on_the_integration_branch_is_offered_under_that_branch_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, first: bool
) -> None:
    """2026-12-22: a queued trunk run claimed under a task branch at the same sha was superseded when it moved."""
    landed = ('pr/landed', 'i' * 40, PR, (), 3, 'bob')
    monkeypatch.setitem(globals(), '_REFS', [landed, *_REFS] if first else [*_REFS, landed])
    refs, _said = _found(monkeypatch, tmp_path, spent=False)
    assert refs == {'pr/a', 'integrate/main', 'pr/b'}, 'PLANTED CONTROL: the heads that change something stay'
