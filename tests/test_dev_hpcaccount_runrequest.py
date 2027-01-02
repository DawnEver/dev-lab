"""``forge request ... --seat <account> --run``: ONE on-demand pass of a research seat (user ruling D124(1)).

PLANTED CONTROLS: the pass is refused unless the allocation record assigns the account to the requester's task; a
research tick without ``--request`` still serves nothing; the pass runs the existing tick narrowed to one request.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from lab_commons.compute.model import REQUEST, Candidate
from lab_commons.hpc.allocation import Allocation, render

from dev_lab.dev.forgeseatrequest import ASSIGN_DOOR
from dev_lab.dev.forgetick import only_request
from dev_lab.dev.hpcaccount import runrequest, tick
from dev_lab.dev.hpcaccount.fleet import Target

NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def every_account_may_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(runrequest.assigned_refusal.__kwdefaults__, 'reads_only', lambda _account: '')


def _record(accounts: dict[str, str], hours: float = 1.0) -> str:
    return render(
        Allocation(NOW + timedelta(hours=hours), {}, accounts={a: frozenset({t}) for a, t in accounts.items()})
    )


def test_run_is_refused_unless_the_record_assigns_the_seat_to_the_task() -> None:
    record = _record({'rsa1': 'toolchain'})
    assert runrequest.assigned_refusal(record, 'rsa1', 'toolchain', now=NOW) == ''
    for why, got in (
        (
            'assigned to task(s) toolchain, not migration',
            runrequest.assigned_refusal(record, 'rsa1', 'migration', now=NOW),
        ),
        ('is unassigned', runrequest.assigned_refusal(record, 'rsa2', 'toolchain', now=NOW)),
        ('is unassigned', runrequest.assigned_refusal(None, 'rsa1', 'toolchain', now=NOW)),
        ('is expired', runrequest.assigned_refusal(_record({'rsa1': 'toolchain'}, -1), 'rsa1', 'toolchain', now=NOW)),
        ('needs a task', runrequest.assigned_refusal(record, 'rsa1', None, now=NOW)),
    ):
        assert why in got
        assert ASSIGN_DOOR in got
    assert runrequest.assigned_refusal(record, 'rsa1', 'toolchain@abc123', now=NOW) == '', 'bare slug matches'


def test_an_account_that_may_only_read_is_refused_before_anything_is_filed() -> None:
    """2027-01-02: a seat filed a request and ran two passes on an account whose credential can post no claim."""
    record = _record({'rsa1': 'toolchain'})
    why = runrequest.assigned_refusal(record, 'rsa1', 'toolchain', now=NOW, reads_only=lambda _account: 'research')
    assert 'rsa1 is a research account' in why
    assert 'without --seat and --run' in why


def test_the_pass_runs_the_accounts_own_tick_for_one_request(monkeypatch: pytest.MonkeyPatch) -> None:
    grant = SimpleNamespace(user='rsa1')
    monkeypatch.setattr(runrequest, 'reached_machine', lambda _u: SimpleNamespace(grants=[grant]))
    monkeypatch.setattr(runrequest, 'declared_target', lambda _g, _s: Target('login1', '/r'))
    ran: list[tuple[str, str]] = []

    def pin(_grant: object, host: str) -> Callable[[str, str | None], str]:
        return lambda command, _stdin: ran.append((host, command)) or 'claimed request/7\nrc=0\n'

    said: list[str] = []
    assert runrequest.run_pass('rsa1', 'alpha', 7, connect=lambda _g: lambda _c, _s: '', pin=pin, say=said.append) == 0
    [(host, command)] = ran
    assert host == 'login1'
    assert 'dev_lab.dev.hpcaccount tick alpha --request 7' in command
    assert said == ['claimed request/7']
    assert '2>&1' in command, 'why a tick releases a repo is on its stderr (2027-01-02: an exit 2 with no reason)'
    assert runrequest.run_pass('rsa1', 'a;rm', 7, connect=lambda _g: lambda _c, _s: '', pin=pin, say=said.append) == 2
    assert len(ran) == 1


def _research_tick(monkeypatch: pytest.MonkeyPatch, role: str, request: int) -> tuple[int, list[list[str]]]:
    spec, repo = SimpleNamespace(role=role, repos=(), root='/r'), SimpleNamespace(name='alpha', url='u')
    monkeypatch.setattr(tick, '_declared', lambda _n, _p: (spec, repo))
    monkeypatch.setattr(tick, '_refresh', lambda *_a: '')
    monkeypatch.setattr(tick, 'checkout_of', lambda _s, _r: Path('/r'))
    monkeypatch.setattr(tick.tickquota, 'guard', lambda *_a, **_k: 'ok')  # the quota guard (#1594) has its own tests
    argvs: list[list[str]] = []

    def run(argv: list[str], **_kw: object) -> SimpleNamespace:
        argvs.append(argv)
        return SimpleNamespace(returncode=0)

    code = tick.tick('alpha', home=Path('/h'), config=Path('/c'), run=run, request=request)
    return code, argvs


def test_a_research_tick_serves_only_the_named_request(monkeypatch: pytest.MonkeyPatch) -> None:
    code, argvs = _research_tick(monkeypatch, 'research', 7)
    assert code == 0
    assert argvs[0][-2:] == ['--only-request', '7']
    code, argvs = _research_tick(monkeypatch, 'research', 0)
    assert (code, argvs) == (2, []), 'PLANTED CONTROL: no --request, a research account serves nothing'


def test_only_request_narrows_the_pass_to_the_requests_on_one_pr_head() -> None:
    one = Candidate('r', 'request/tests', 'a' * 40, 'linux', REQUEST, NOW, 'full', number=7)
    other = Candidate('r', 'request/tests', 'c' * 40, 'linux', REQUEST, NOW, 'full', number=8)
    part = Candidate('r', 'main', 'b' * 40, 'base', 'part', NOW, 'full')
    assert only_request(7, [one, other, part]) == [one]
    assert only_request(0, [one, other, part]) == [one, other, part]
