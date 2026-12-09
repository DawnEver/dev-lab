"""A grant verifies on every seat (D163): its record is written to the SHARED ledger, not only the machine's history.

Two seats are two clones of one ledger at two paths, so each has its own machine-local history (the store is keyed
by the ledger's path). Seat A grants and spends; seat B, holding none of A's history, verifies the authority from
the ledger it pulled. An id in neither stays an ERROR, named (a forged id never reads as "granted elsewhere").
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from _task_ledger import typed

from dev_lab.dev import taskauthority, taskgrantstore

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> None:
    subprocess.run([_GIT, '-C', str(root), *args], check=True, capture_output=True)


def _seat(path: Path) -> Path:
    """A ledger clone with no ``origin``: nothing is published in the background, the test moves the commits."""
    path.mkdir(parents=True)
    _git(path, 'init', '-q')
    _git(path, 'commit', '-q', '--allow-empty', '-m', 'chore(tasks): the ledger')
    return path


def _pull(into: Path, source: Path) -> None:
    _git(into, 'fetch', '-q', str(source), 'HEAD')
    _git(into, 'merge', '-q', '--allow-unrelated-histories', '-m', 'merge', 'FETCH_HEAD')


def _spent_on(seat: Path, slug: str, session: str) -> str:
    taskauthority.grant_from_prompt(seat, f'/task open {slug}', **typed(f'/task open {slug}', session))
    return taskauthority.consume(seat, 'open', slug, session=session)


def test_a_grant_spent_on_seat_a_verifies_on_seat_b_through_the_shared_ledger(tmp_path: Path) -> None:
    a, b = _seat(tmp_path / 'a'), _seat(tmp_path / 'b')
    authority = _spent_on(a, 'x', 'sess-a')
    assert taskgrantstore.events(b) == [], "seat B holds none of seat A's machine history"
    said = taskauthority.problem(b, 'x', authority)
    assert said is not None, 'PLANTED CONTROL: before the pull seat B cannot verify it'
    assert said[0] == 'error'
    _pull(b, a)
    assert taskauthority.problem(b, 'x', authority) is None
    assert taskauthority.problem(a, 'x', authority) is None, 'the granting seat still verifies it'


def test_an_id_in_neither_history_nor_shared_ledger_stays_refused_by_name(tmp_path: Path) -> None:
    a, b = _seat(tmp_path / 'a'), _seat(tmp_path / 'b')
    _spent_on(a, 'x', 'sess-a')
    _pull(b, a)
    level, why = taskauthority.problem(b, 'x', 'f0f0f0f0f0f0') or ('', '')
    assert level == 'error'
    assert 'f0f0f0f0f0f0' in why
    assert 'shared ledger' in why


def test_a_shared_grant_spent_on_another_task_does_not_verify_this_one(tmp_path: Path) -> None:
    a, b = _seat(tmp_path / 'a'), _seat(tmp_path / 'b')
    authority = _spent_on(a, 'x', 'sess-a')
    _pull(b, a)
    level, why = taskauthority.problem(b, 'y', authority) or ('', '')
    assert level == 'error'
    assert 'not consumed by opening y' in why


def test_a_revoke_on_seat_a_is_seen_on_seat_b(tmp_path: Path) -> None:
    a, b = _seat(tmp_path / 'a'), _seat(tmp_path / 'b')
    authority = _spent_on(a, 'x', 'sess-a')
    taskauthority.revoke(a, authority, 'granted in error')
    _pull(b, a)
    level, why = taskauthority.problem(b, 'x', authority) or ('', '')
    assert level == 'error'
    assert 'granted in error' in why


def test_the_shared_record_carries_no_prompt_text_or_local_transcript_path(tmp_path: Path) -> None:
    a = _seat(tmp_path / 'a')
    authority = _spent_on(a, 'x', 'sess-a')
    shared = taskgrantstore.shared(a, authority)
    assert [e['event'] for e in shared] == ['granted', 'consumed']
    assert not [e for e in shared if 'prompt' in e or 'transcript' in e]
