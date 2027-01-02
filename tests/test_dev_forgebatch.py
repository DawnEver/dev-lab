"""THE CURRENT MERGE BATCH is claimed before the pull requests it folds, one at a time, behind the user's own."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from lab_commons.compute.model import Candidate, Schedule
from lab_commons.hpc.shell import FULL

from dev_lab.dev import forgebatch

NOW = datetime(2027, 1, 2, tzinfo=UTC)
FAMILY = Schedule()


def _cand(ref: str, kind: str, number: int = 0, *, waited_h: float = 0.0, labels: tuple[str, ...] = ()) -> Candidate:
    return Candidate(
        'o/r', ref, ref.ljust(40, '0'), 'linux', kind, NOW - timedelta(hours=waited_h), FULL,
        labels=labels, number=number,
    )  # fmt: skip


def _order(*candidates: Candidate) -> list[str]:
    return [one.candidate.ref for one in forgebatch.rank(candidates, {'o/r': FAMILY}, NOW, cost_h={'o/r': 1.0})]


def test_the_batch_is_served_before_the_older_pull_requests() -> None:
    """PLANTED CONTROLS: integration and the user's head stay ahead, and with no batch the order is as it was."""
    trunk, old = _cand('integrate/main', 'integration'), _cand('pr/old/integration', 'pr', 3, waited_h=9)
    asked = _cand('pr/asked/integration', 'pr', 5, labels=('priority:user',))
    batch = _cand('pr/integrator/integration-97', 'pr', 7, waited_h=1)
    assert _order(old, batch, asked, trunk) == [asked.ref, trunk.ref, batch.ref, old.ref]
    assert _order(old, asked, trunk) == [asked.ref, trunk.ref, old.ref]


def test_one_batch_at_a_time_the_oldest_and_a_bare_branch_is_none() -> None:
    first, second = _cand('pr/integrator/integration-97', 'pr', 7), _cand('pr/integrator/integration-98', 'pr', 8)
    bare = _cand('pr/integrator/integration-99', 'pr', waited_h=5)
    old = _cand('pr/old/integration', 'pr', 3, waited_h=9)
    assert _order(second, bare, old, first) == [first.ref, old.ref, bare.ref, second.ref]
    assert forgebatch.current([(8, second.ref), (7, first.ref), (0, bare.ref), (3, old.ref)]) == first.ref
    assert forgebatch.current([(0, bare.ref), (3, old.ref), (4, 'pr/integrator/after-97')]) == ''


def test_an_overdue_request_goes_before_the_pull_requests_a_young_one_after_every_part() -> None:
    """2027-01-02: on a full seat some part always waits, so a request of five files was never taken."""
    trunk, old = _cand('integrate/main', 'integration'), _cand('pr/old/integration', 'pr', 3, waited_h=9)
    batch, lane = _cand('pr/integrator/integration-97', 'pr', 7), _cand('lane/x', 'branch')
    late, young = _cand('request/late', 'request', waited_h=1.1), _cand('request/young', 'request', waited_h=0.5)
    asked = _cand('pr/asked/integration', 'pr', 5, labels=('priority:user',))
    given = forgebatch.rank([old, late, young, lane, batch, asked, trunk], {'o/r': FAMILY}, NOW, cost_h={'o/r': 1.0})
    order = [one.candidate.ref for one in forgebatch.seat_order(given, NOW)]
    assert order == [asked.ref, trunk.ref, batch.ref, late.ref, old.ref, lane.ref, young.ref]
    alone = forgebatch.rank([old, late], {'o/r': FAMILY}, NOW, cost_h={'o/r': 1.0})
    assert [one.candidate.ref for one in forgebatch.seat_order(alone, NOW)] == [late.ref, old.ref]
