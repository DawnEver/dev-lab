"""A cluster seat the roles binding names as the repo's ``tests`` executor runs its test requests (D73).

Before, ``_not_here`` refused EVERY request on a cluster seat; with no workstation serving, 113 v1 test requests
sat queued up to 112 h with no eligible host, though ``[roles.gitea] tests`` binds the Ada verification accounts.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from lab_commons.compute.model import REQUEST, Candidate

from dev_lab.dev import forgetake
from dev_lab.dev.forgeclaim import Serving, Work
from dev_lab.dev.forgerequest import CASE, TESTS, Declared
from dev_lab.dev.forgeseatrequest import seat_runs
from dev_lab.dev.forgetake import ClaimPass
from dev_lab.dev.roles import CI, HPC, ROLES, Executor, Roles, performs_on

NOW = datetime(2026, 12, 4, tzinfo=UTC)
SHA = 'a' * 40
WANTED = Candidate('r', 'main', SHA, 'linux', REQUEST, NOW, 'u')
ONE = Work('main', SHA, 'linux', 'open', request='request/7')
REFUSED = 'no host on a cluster seat runs a request'


def _declared(name: str, needs: tuple[str, ...] = ('linux',)) -> Declared:
    return Declared(name, ('-m', 'x'), frozenset(needs), 1.0, 1.0, 60.0)


def _pass(*, runs_tests: bool, hpc: str = 'ada/u') -> ClaimPass:
    none = cast('Any', None)
    return ClaimPass(
        Path(), none, Serving('linux', hpc), none, NOW, none, None, dry_run=True, repo='r',
        supply=none, size=lambda _w, _n: {}, runs_tests=runs_tests,
    )  # fmt: skip


@pytest.fixture(autouse=True)
def seen(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(forgetake, 'untrusted', lambda *_a, **_k: seen.append('trust') or '')
    monkeypatch.setattr(forgetake, 'unreachable_source', lambda *_a: seen.append('reach') or '')
    return seen


def test_the_tests_executor_seat_runs_a_linux_test_request(seen: list[str]) -> None:
    assert _pass(runs_tests=True)._not_here(ONE, WANTED, _declared(TESTS)) == ''
    assert seen == ['trust', 'reach'], 'trust and reachability still apply on the seat'


def test_the_seat_still_refuses_trust(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgetake, 'untrusted', lambda *_a, **_k: 'untrusted author')
    assert _pass(runs_tests=True)._not_here(ONE, WANTED, _declared(TESTS)) == 'untrusted author'


def test_planted_control_a_named_producer_is_refused_on_the_executor_seat() -> None:
    assert _pass(runs_tests=True)._not_here(ONE, WANTED, _declared('femm_goldens')) == REFUSED


def test_planted_control_a_seat_not_the_executor_refuses_a_test_request() -> None:
    assert _pass(runs_tests=False)._not_here(ONE, WANTED, _declared(TESTS)) == REFUSED


def test_a_windows_test_selection_is_refused_on_the_seat() -> None:
    assert _pass(runs_tests=True)._not_here(ONE, WANTED, _declared(TESTS, ('jmag', 'windows'))) == REFUSED


def test_off_the_cluster_every_producer_runs() -> None:
    assert _pass(runs_tests=False, hpc='')._not_here(ONE, WANTED, _declared('femm_goldens')) == ''


def test_performs_on_reads_the_tests_binding_against_the_seat_grant_role() -> None:
    ci, ada = Executor(CI), Executor(HPC, cluster='ada', grant_role='verification')
    roles = Roles({role: ada if role == TESTS else ci for role in ROLES})
    assert performs_on(roles, TESTS, 'verification')
    assert not performs_on(roles, TESTS, 'research'), 'PLANTED CONTROL: a research seat is not the executor'
    assert not performs_on(roles, TESTS, ''), 'a seat declaring no role is no executor'
    assert not performs_on(roles, 'merge', 'verification'), 'a role bound to CI names no seat'


def test_a_research_seat_pinned_to_runs_a_linux_case_request() -> None:
    """PROPOSED D9: ``forge request case --seat <account>`` is claimed by that research seat alone."""
    assert seat_runs(_declared(CASE), runs_tests=True, pinned_here=True)


def test_planted_control_an_unpinned_case_request_runs_on_no_seat_not_even_the_executor() -> None:
    assert not seat_runs(_declared(CASE), runs_tests=True)
    assert _pass(runs_tests=True)._not_here(ONE, WANTED, _declared(CASE)) == REFUSED


def test_planted_control_a_windows_case_request_runs_on_no_seat() -> None:
    assert not seat_runs(_declared(CASE, ('femm', 'windows')), runs_tests=False, pinned_here=True)
