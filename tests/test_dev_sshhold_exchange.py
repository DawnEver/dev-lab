"""The holder's exchange: linear in the reply, and one late command never ends everybody's login (2027-01-01)."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator

import pytest

from dev_lab.dev import _sshholder, sshholdrun, sshholdstate, sshholdwire
from dev_lab.dev._sshholder import Holder
from dev_lab.dev.sshholdwire import HoldRefused

#: A far shell of four words: ``big <bytes>``, ``slow <seconds>``, ``mute`` (no marker ever) and ``say <word>``.
_FAR = r"""
import re, sys, time
sys.stdout.reconfigure(newline="\n")
for line in sys.stdin:
    if (asked := re.match(r"\( (\w+) ?(\S*)", line)):
        word, value = asked.groups()
    if not (nonce := re.search(r"__SSHHOLD_([0-9a-f]+)_", line)):
        continue
    if word == "mute":
        continue
    if word == "slow":
        print("half", flush=True)
        time.sleep(float(value))
    sys.stdout.write("x" * int(value) if word == "big" else value)
    sys.stdout.write(f"\n__SSHHOLD_{nonce[1]}_0\n")
    sys.stdout.flush()
"""


@pytest.fixture
def holder() -> Iterator[Holder]:
    made = Holder([sys.executable, '-c', _FAR], dict(os.environ), '')
    yield made
    made.child.kill()
    made.child.wait(timeout=10)


def test_a_large_reply_is_read_in_time_that_grows_with_its_size(holder: Holder) -> None:
    """64 MB took minutes when each piece searched all that had come: one results file ended a login so, twice."""
    assert holder.exchange('say ready', 60)['output'] == 'ready'
    started = time.process_time()
    reply = holder.exchange(f'big {64 * 2**20}', 120)
    assert (len(reply['output']), reply['status']) == (64 * 2**20, 0)
    assert time.process_time() - started < 10, 'the quadratic reader needs over 80 s of this processor'


def test_a_command_past_its_bound_is_refused_alone_and_the_next_reads_its_own_reply(holder: Holder) -> None:
    assert holder.exchange('say ready', 60)['output'] == 'ready'
    late = holder.exchange('slow 2', 0.5)
    assert late['timed_out']
    assert 'fatal' not in late
    assert 'nothing was run' in holder.exchange('say early', 0.1)['error']
    assert holder.exchange('say mine', 60) == {'output': 'mine', 'status': 0}


def test_a_marker_that_never_comes_ends_the_session(holder: Holder, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: a stream whose next reply has no known start is not read on."""
    monkeypatch.setattr(_sshholder, '_LATE_S', 0.5)
    assert holder.exchange('say ready', 60)['output'] == 'ready'
    assert holder.exchange('mute', 0.2)['timed_out']
    assert holder.exchange('say next', 60)['fatal']


@pytest.mark.parametrize('answers', [True, False])
def test_a_client_that_waited_behind_another_command_leaves_the_session_recorded(
    monkeypatch: pytest.MonkeyPatch, *, answers: bool
) -> None:
    """PLANTED CONTROL: a holder that answers no ping either is gone, and its record goes."""
    dest = 'ops@busy'
    sshholdstate.write_session(sshholdstate.Session(dest, 1, 1, 'x', 0.0, 9e12))

    def silent(*_: object) -> dict[str, object]:
        raise TimeoutError

    monkeypatch.setattr(sshholdrun, 'request', silent)
    monkeypatch.setattr(sshholdrun, 'ping', lambda _session: answers)
    with pytest.raises(HoldRefused, match='busy' if answers else 'gone'):
        sshholdrun.run_command(dest, 'echo x', timeout_s=1)
    assert (sshholdstate.read_session(dest) is not None) is answers
    assert len(b'\n__SSHHOLD_0123456789abcdef_255\r\n') < sshholdwire.MARKER_MAX
