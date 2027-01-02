"""``hpcaccount pass``: a research seat's pass started from a declared box for requests already filed.

PLANTED CONTROLS: a session neither assigned nor integrator is refused naming the door and runs nothing; ``--all``
passes only PRs carrying an unclaimed ``request/tests``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from lab_commons.hpc.allocation import Allocation, render

from dev_lab.dev.forgeseatrequest import ASSIGN_DOOR
from dev_lab.dev.hpcaccount import main as hpcaccount_main
from dev_lab.dev.hpcaccount import runrequest, seatpass
from dev_lab.dev.hpcaccount.session import INTEGRATOR

NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)


def _pass(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], *, roles: frozenset[str], record: str | None, task: str = 'tc'
) -> tuple[int, list[tuple[str, str, int]]]:
    monkeypatch.setattr(seatpass, '_record', lambda _c: record)
    monkeypatch.setattr(seatpass, 'task_of', lambda _r: task)
    ran: list[tuple[str, str, int]] = []

    def run(user: str, repo: str, number: int) -> int:
        ran.append((user, repo, number))
        return 0 if number != 9 else 2

    code = seatpass.main(
        argv, root=Path('/r'), client=lambda _r, _n: SimpleNamespace(), roles=lambda: roles, run=run, now=NOW
    )
    return code, ran


def test_each_named_pr_gets_one_pass_when_the_record_assigns_the_seat(monkeypatch: pytest.MonkeyPatch) -> None:
    record = render(Allocation(NOW + timedelta(hours=1), {}, accounts={'rsa1': frozenset({'tc'})}))
    argv = ['--account', 'rsa1', '--repo', 'alpha', '--request', '7', '--request', '9']
    monkeypatch.setitem(runrequest.assigned_refusal.__kwdefaults__, 'reads_only', lambda _account: '')
    code, ran = _pass(monkeypatch, argv, roles=frozenset(), record=record)
    assert ran == [('rsa1', 'alpha', 7), ('rsa1', 'alpha', 9)]
    assert code == 2, 'a failed pass is the exit'


def test_an_unassigned_seat_is_refused_unless_the_session_is_integrator(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ['--account', 'rsa2', '--repo', 'alpha', '--request', '7']
    code, ran = _pass(monkeypatch, argv, roles=frozenset(), record=None)
    assert (code, ran) == (2, []), 'PLANTED CONTROL: unassigned, not integrator: nothing runs'
    assert ASSIGN_DOOR in capsys.readouterr().err
    code, ran = _pass(monkeypatch, argv, roles=frozenset({INTEGRATOR}), record=None)
    assert (code, ran) == (0, [('rsa2', 'alpha', 7)])


def test_all_passes_only_prs_with_an_unclaimed_tests_request(monkeypatch: pytest.MonkeyPatch) -> None:
    pulls = [SimpleNamespace(number=n, head_sha=sha) for n, sha in ((3, 'a' * 40), (5, 'b' * 40), (8, ''))]
    waiting = {
        'a' * 40: [SimpleNamespace(producer='tests', unclaimed=True)],
        'b' * 40: [SimpleNamespace(producer='tests', unclaimed=False)],
    }
    monkeypatch.setattr(seatpass, 'pr_list', lambda _c: pulls)
    monkeypatch.setattr(seatpass, 'status_history', lambda _c, sha: sha)
    monkeypatch.setattr(seatpass, 'requests_on', lambda sha: waiting.get(sha, []))
    code, ran = _pass(
        monkeypatch, ['--account', 'rsa1', '--repo', 'alpha', '--all'], roles=frozenset({INTEGRATOR}), record=None
    )
    assert (code, ran) == (0, [('rsa1', 'alpha', 3)])


def test_the_verb_is_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(seatpass, 'main', lambda rest: seen.append(rest) or 0)
    assert hpcaccount_main(['pass', '--all']) == 0
    assert seen == [['--all']]
