"""A commit whose every part is settled is read once: its statuses never change, so no tick asks again.

THE INCIDENT (2026-10-24): every tick of every host read ``GET .../statuses/<sha>`` for every served head --
hundreds per repo in ten minutes -- though almost every head was long settled. The planted controls are a
head with a part still handed (not settled: read every tick) and a pending claim (not settled either).
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from lab_commons.hpc.needsets import BASE

from dev_lab.dev.forgesettled import SettledHistories, settled
from dev_lab.dev.forgestatus import status_history
from tests._forge_state import StateForge

if TYPE_CHECKING:
    from pathlib import Path

SHA = 'a' * 40


def _post(forge: StateForge, part: str, state: str, description: str) -> None:
    forge.call(
        'POST', f'{forge.repo}/statuses/{SHA}', {'context': f'tests/{part}', 'state': state, 'description': description}
    )


def _reads(forge: StateForge) -> int:
    """The listing requests on *SHA*, whatever page query each carries (the listing is paged, #1102)."""
    return sum(one.partition('?')[0] == f'GET {forge.repo}/statuses/{SHA}' for one in forge.asked)


def _cached(tmp_path: Path) -> StateForge:
    forge = StateForge()
    forge.cache_dir = tmp_path
    return forge


def test_a_settled_commit_is_read_once_across_ticks(tmp_path: Path) -> None:
    forge = _cached(tmp_path)
    _post(forge, BASE, 'success', 'scope=full ran=3 hands=linux:2')
    _post(forge, 'linux', 'failure', 'scope=full ran=2 hands=-')
    first = SettledHistories(forge)(SHA)
    again = SettledHistories(forge)(SHA)  # the next tick: a new reader, the same cache
    assert settled(first)
    assert again == first
    assert [one.created for one in again] == [one.created for one in first]
    assert first[0].created is not None  # the forge's post time survives the cache, a datetime as read
    assert _reads(forge) == 1


def test_planted_control_a_part_still_handed_is_read_every_tick(tmp_path: Path) -> None:
    forge = _cached(tmp_path)
    _post(forge, BASE, 'success', 'scope=full ran=3 hands=linux:2')
    SettledHistories(forge)(SHA)
    SettledHistories(forge)(SHA)
    assert not settled(status_history(forge, SHA))
    assert _reads(forge) == 3


def test_planted_control_a_pending_claim_is_not_settled(tmp_path: Path) -> None:
    forge = _cached(tmp_path)
    _post(forge, BASE, 'success', 'scope=full ran=3 hands=-')
    _post(forge, BASE, 'pending', 'claimed by x')
    assert not settled(SettledHistories(forge)(SHA))


def test_one_reader_reads_a_commit_once_settled_or_not() -> None:
    forge = StateForge()  # no cache: the reader still memoizes within its tick
    _post(forge, BASE, 'pending', 'claimed by x')
    read = SettledHistories(forge)
    read(SHA)
    read(SHA)
    assert _reads(forge) == 1


def test_prefetch_reads_each_unheld_history_once_concurrently_and_serves_it_after() -> None:
    """Independent status GETs run at once; each sha is read once and then answered from the memo.

    PLANTED CONTROL: a sha already held is never read again by a prefetch.
    """
    reads: list[str] = []
    inside, peak, lock = [0], [0], threading.Lock()

    def read(_client: object, sha: str) -> tuple[()]:
        with lock:
            inside[0] += 1
            peak[0] = max(peak[0], inside[0])
        time.sleep(0.05)
        with lock:
            inside[0] -= 1
            reads.append(sha)
        return ()

    history = SettledHistories(StateForge(), read=read)
    history('held')
    history.prefetch(['a', 'b', 'c', 'held', 'a'])
    assert sorted(reads) == ['a', 'b', 'c', 'held']
    assert peak[0] > 1, 'independent reads ran one at a time'
    assert history('b') == ()
    assert sorted(reads) == ['a', 'b', 'c', 'held'], 'a prefetched history was read again'


def _ask(forge: StateForge, state: str = 'pending', description: str = 'asked by bob') -> None:
    forge.call(
        'POST', f'{forge.repo}/statuses/{SHA}', {'context': 'request/tests', 'state': state, 'description': description}
    )


def test_a_waiting_request_keeps_its_head_unsettled_and_a_verdict_settles_it(tmp_path: Path) -> None:
    """D525: a request is a status on its head; while it waits the head is read every tick.

    PLANTED CONTROL: its verdict settles the head again.
    """
    forge = _cached(tmp_path)
    _post(forge, BASE, 'success', 'scope=full ran=3 hands=-')
    _ask(forge)
    assert not settled(status_history(forge, SHA))
    _ask(forge, 'failure', 'request failed: exit 1 on host-g')
    assert settled(status_history(forge, SHA))


def test_a_request_asked_on_a_kept_head_is_seen_by_the_fresh_read(tmp_path: Path) -> None:
    """A head kept settled is asked for its newest status; a newer post (a request) reads the history again.

    PLANTED CONTROL: with nothing newer, the fresh read answers the kept history after one short read.
    """
    forge = _cached(tmp_path)
    _post(forge, BASE, 'success', 'scope=full ran=3 hands=-')
    SettledHistories(forge)(SHA)  # kept
    read = SettledHistories(forge)
    assert [one.context for one in read.fresh(SHA)] == ['tests/base']
    _ask(forge)
    again = SettledHistories(forge)
    assert [one.context for one in again.fresh(SHA)] == ['tests/base', 'request/tests']
    assert [one.context for one in again(SHA)] == ['tests/base', 'request/tests'], 'the pass reads it as fresh'


def test_the_previous_head_of_a_pr_is_remembered_across_ticks(tmp_path: Path) -> None:
    forge = _cached(tmp_path)
    assert SettledHistories(forge).previous_head(7, 'a' * 40) == ''
    assert SettledHistories(forge).previous_head(7, 'a' * 40) == 'a' * 40, 'unmoved: its own head'
    assert SettledHistories(forge).previous_head(7, 'b' * 40) == 'a' * 40, 'moved: the head it left'
    assert SettledHistories(forge).previous_head(8, 'c' * 40) == '', 'another PR is its own'
    assert SettledHistories(forge).previous_head(7, 'b' * 40) == 'b' * 40


def test_prefetch_fresh_probes_every_kept_head_once_and_the_fresh_read_asks_no_more(tmp_path: Path) -> None:
    """v1 2026-12-08: ``forge queue`` probed 187 kept heads one by one (5.8 s); the probes now run at once.

    PLANTED CONTROL: a request asked on a kept head is still seen -- the prefetched probe reads its history again.
    """
    forge = _cached(tmp_path)
    _post(forge, BASE, 'success', 'scope=full ran=3 hands=-')
    SettledHistories(forge)(SHA)  # kept
    _ask(forge)
    read = SettledHistories(forge)
    read.prefetch_fresh([SHA, SHA])
    asked = len(forge.asked)
    assert [one.context for one in read.fresh(SHA)] == ['tests/base', 'request/tests']
    assert len(forge.asked) == asked, 'a prefetched probe was asked again'
