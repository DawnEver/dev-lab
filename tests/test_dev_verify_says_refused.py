"""A verify the box refuses ENDS SAYING SO, and a queued verify is never silent.

MEASURED 2026-12-06 (gpu-learn-hosts verify-20261206T190830Z): the box printed ``STUCK AT THE HEAD`` and then
``refused -- ... not admitted``, verify exited INCONCLUSIVE beside every other cannot-say, and subagents sat
waiting on a run that would never execute. The refusal is terminal: one line, its own exit code, a door.
"""

from __future__ import annotations

import os
import time

import pytest
from lab_commons.box import Holding, Refused

from dev_lab.dev import verify, verifybox
from dev_lab.dev.producer import ProducerExit

MINE = 'verify:D:/mine'


def _holder(what: str, deadline: float, pid: int = 7) -> Holding:
    return Holding(what=what, pid=pid, cpu=1, mem_bytes=8 * 2**30, seats={}, deadline=deadline)


def test_the_refused_exit_code_is_its_own() -> None:
    assert ProducerExit.REFUSED not in {ProducerExit.PASS, ProducerExit.FAIL, ProducerExit.INCONCLUSIVE}
    assert ProducerExit.REFUSED == 6


def test_the_refusal_is_one_terminal_line_naming_the_first_holder_and_the_shrink_flags() -> None:
    held = [_holder('dep build:x', 2_000_000_000.0, 51468), _holder('cargo test:y', 1_900_000_000.0, 44572)]
    line = verify.refused_line(Refused('verify:a: not admitted -- lacking mem_gb (4 asked, 2.6 free)'), held, 60.0)
    assert line.startswith('VERIFY REFUSED, will not run: verify:a: not admitted -- lacking mem_gb')
    assert '\n' not in line
    assert 'wait for cargo test:y (pid 44572) until 2030-03-17T17:46:40+00:00 and re-run' in line
    assert '-n <k>' in line
    assert 'fewer targets' in line
    assert '--lock-wait' in line


def test_a_refused_run_exits_refused_with_that_line(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        msg = 'verify:a: not admitted -- no room within the queue limit'
        raise Refused(msg)

    monkeypatch.setattr(verify, 'run_verify', refuse)
    monkeypatch.setattr(verify, 'head_sha', lambda _root: 'abc')
    monkeypatch.setattr(verify, 'status_paths', lambda _root: ())
    monkeypatch.setattr(verify, 'offer_line', lambda *_a: '')
    monkeypatch.setattr(verify, 'holdings', lambda: [_holder('dep build:x', time.time() + 600)])
    code, lines = verify._judge(tmp_path, ('t.py',), None, tmp_path / 'c', wait_s=60.0, post=None)  # type: ignore[arg-type]
    assert code == ProducerExit.REFUSED
    assert lines[-1].startswith('VERIFY REFUSED, will not run:')


def test_a_queued_verify_says_whom_it_waits_for_until_it_is_admitted(capsys: pytest.CaptureFixture[str]) -> None:
    sibling = Holding(what=MINE, pid=9, cpu=1, mem_bytes=0, seats={}, deadline=time.time() + 600, id=1)
    reads = iter([[sibling], *[[sibling, _holder('dep build:x', time.time() + 600)]] * 2])

    def read() -> list[Holding]:
        return next(reads, [sibling, Holding(what=MINE, pid=8, cpu=1, mem_bytes=0, seats={}, deadline=0.0, id=2)])

    with verifybox.announced_queue(MINE, 300.0, every_s=0.01, read=read):
        time.sleep(0.3)
    err = capsys.readouterr().err
    assert err.count('verify: QUEUED for the box') == 2, err
    assert 'dep build:x (pid 7) until' in err
    assert 'gives up at' in err


def test_the_door_names_the_holder_the_box_blames_over_an_earlier_one() -> None:
    held = [_holder('dep build:x', 1_900_000_000.0), _holder('verify:sib', 2_000_000_000.0, 9)]
    line = verify.refused_line(Refused('a: not admitted -- verify:sib (pid 9) holds 1'), held, 60.0)
    assert 'wait for verify:sib (pid 9)' in line


def test_a_refusal_that_is_no_full_queue_names_its_own_cause_as_the_door() -> None:
    line = verify.refused_line(Refused('a: refused at once, a volume is below the free-space floor'), [], 60.0)
    assert 'Door: clear the cause it names and re-run' in line


def test_a_queued_verify_never_names_its_own_in_flight_seat_as_whom_it_waits_for() -> None:
    """A queued verify never names its own in-flight seat.

    MEASURED 2026-12-10 (dev-lab #1882 tests/base): a verify queued 30 min "waiting for inflight:<key> (pid 2323)"
    -- its OWN in-flight seat (:func:`dev_lab.dev.inflight.run_once`, held by this very process while its pytest
    child queues), so the reader hunted a parent holding the child's seat while the box lacked cpu held outside
    the ledger. PLANTED CONTROL: another pid's claim is still named.
    """
    own = Holding(what='inflight:b4daff504a1e003b9d4d60c7', pid=os.getpid(), cpu=0, mem_bytes=0, seats={}, deadline=9e9)
    assert verifybox.holders_line([own], mine=MINE) == 'no claim on the ledger (the room is held outside it)'
    other = _holder('dep build:x', 2_000_000_000.0)
    assert verifybox.holders_line([own, other], mine=MINE).startswith('dep build:x (pid 7)')
