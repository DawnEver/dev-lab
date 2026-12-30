"""BROADCAST-FROM-JOURNAL and RELAY-IS-NOT-DONE (PROPOSED): the forge door refuses an unjournaled ruling.

Planted controls on both sides: a hand comment on the issue labeled ``broadcast`` is refused, the same comment on an
unlabeled issue is not; a ruling citing a journaled D<n> passes, one citing an unjournaled D<n> or none is refused.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import cast

import pytest

from dev_lab.dev import _forgecli_args, rulingcomment, taskledger
from dev_lab.dev.forge import Transport
from dev_lab.dev.taskjournal import Record, scan

#: No forge is reached: the labels reader is replaced in the one test that passes it.
_NO_FORGE = cast('Transport', None)
_JOURNAL = '- 2026-11-30 D343: keep the oracle bucket\n- 2026-11-30 D344: main checkout stays on integration\n'


def _task(slug: str = 'v1-migration') -> Record:
    return Record(slug, Path(slug), {'status': 'open', 'broadcast': 'standing-orders'}, scan(_JOURNAL))


def test_hand_comment_on_the_broadcast_issue_refused() -> None:
    said = rulingcomment.comment_refusal(10, 'FYI: see D344', ('broadcast',), (_task(),))
    assert said is not None
    assert said.startswith(f'{rulingcomment.BROADCAST_FROM_JOURNAL}: #10 carries `broadcast`')
    assert 'task decide "<text>" --broadcast' in said
    assert 'refusals.md#broadcast-from-journal' in said
    assert rulingcomment.comment_refusal(11, 'FYI: see D344', ('board',), (_task(),)) is None, 'PLANTED CONTROL'
    assert rulingcomment.comment_refusal(10, 'FYI', ('broadcast',), ()) is not None, 'no ledger needed for the label'


@pytest.mark.parametrize(
    'body', ['ruling: the oracle stays', 'RULED: split the train', 'per D999 the lane closes', 'Ruling: D12 applies']
)
def test_ruling_comment_without_journal_row_refused(body: str) -> None:
    said = rulingcomment.comment_refusal(432, body, (), (_task(),))
    assert said is not None, body
    assert said.startswith(f'{rulingcomment.RELAY_IS_NOT_DONE}: this comment states a ruling the journal does not hold')
    assert 'refusals.md#relay-is-not-done' in said


@pytest.mark.parametrize(
    'body', ['ruling: D344 applies here', 'per D343 the bucket stays', 'pushed 4ad12b6, tests green', 'ruled out x']
)
def test_a_journaled_ruling_or_plain_report_passes(body: str) -> None:
    assert rulingcomment.comment_refusal(432, body, (), (_task(),)) is None, body


def test_a_fenced_block_is_data_and_cites_nothing() -> None:
    fenced = 'the bytes:\n```\nRULED +D0/ D999\n```\n'
    assert rulingcomment.comment_refusal(432, fenced, (), (_task(),)) is None
    assert rulingcomment.comment_refusal(432, fenced.removesuffix('```\n'), (), (_task(),)) is None, 'left open'
    assert rulingcomment.comment_refusal(432, fenced + 'per D999\n', (), (_task(),)) is not None, (
        'PLANTED CONTROL: what follows the block is read'
    )


def test_no_readable_task_admits() -> None:
    assert rulingcomment.comment_refusal(432, 'ruling: D999', (), ()) is None


def test_a_ruling_of_any_task_may_be_cited_open_or_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-22: a review citing another task's D<n> was refused though ``task rulings`` prints it."""
    for slug, status in (('v1-migration', 'open'), ('toolchain', 'open'), ('old', 'closed')):
        (tmp_path / slug).mkdir()
        (tmp_path / slug / 'TASK.md').write_text(f'---\nstatus: {status}\n---\n', encoding='utf-8')
    (tmp_path / 'old' / 'JOURNAL.md').write_text('- 2026-11-30 D77: keep it\n', encoding='utf-8')
    monkeypatch.setattr(taskledger, 'ledger', lambda: tmp_path)
    monkeypatch.setattr(taskledger, 'task_of', lambda _root: 'toolchain@abc')
    tasks = rulingcomment.tasks_for()
    assert [t.slug for t in tasks] == ['old', 'toolchain', 'v1-migration']
    assert rulingcomment.comment_refusal(432, 'ruling: D77 applies', (), tasks) is None
    assert rulingcomment.comment_refusal(432, 'ruling: D78 applies', (), tasks) is not None, 'PLANTED CONTROL'

    def unresolved() -> Path:
        msg = 'no ledger'
        raise taskledger.LedgerUnresolvedError(msg)

    monkeypatch.setattr(taskledger, 'ledger', unresolved)
    assert rulingcomment.tasks_for() == ()


def test_the_forge_comment_door_asks_the_walls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rulingcomment, 'tasks_for', lambda: (_task(),))
    labels = {10: ('broadcast',), 11: ()}
    monkeypatch.setattr(rulingcomment, 'labels_of', lambda _root, number, **_kw: labels[number])
    monkeypatch.setattr(_forgecli_args.queuecomment, 'comment_refusal', lambda _root, _n: None)
    args = argparse.Namespace(noun='issue', verb='comment', number=10, body='hello', body_file=None, repo='')
    said = _forgecli_args.refused(argparse.ArgumentParser(), args, tmp_path, None, _NO_FORGE)
    assert said is not None
    assert said.startswith(rulingcomment.BROADCAST_FROM_JOURNAL)
    args.number, args.body = 11, 'ruling: D999 holds'
    said = _forgecli_args.refused(argparse.ArgumentParser(), args, tmp_path, None, _NO_FORGE)
    assert said is not None
    assert said.startswith(rulingcomment.RELAY_IS_NOT_DONE)
