"""``taskreprove``: a journaled user ruling is proven again by what the user typed, never by an agent's summary."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger, typed

from dev_lab.dev import taskproof, taskreprove

_DAY = '2026-12-27'


def _row(root: Path, task: str, number: int, words: str, session: str = 's') -> None:
    if not (root / task).is_dir():
        open_task(root, task)
    with (root / task / 'JOURNAL.md').open('a', encoding='utf-8', newline='\n') as out:
        out.write(f'- {_DAY} D{number}: (user, {_DAY}, session {session}) a ruling -- user words: "{words}"\n')


def test_a_ruling_a_summary_alone_holds_is_named_and_the_typed_one_is_not(capsys: pytest.CaptureFixture[str]) -> None:
    root = plant_ledger()
    typed('yes, the box may run it')
    typed('Summary: the user said drop the old route', origin=None, isCompactSummary=True)
    _row(root, 'alpha', 1, 'the box may run it')
    _row(root, 'alpha', 2, 'drop the old route')
    _row(root, 'archive/beta', 3, 'the box may run it')
    _row(root, 'alpha', 4, 'spoken elsewhere', session='away')
    assert taskreprove.main([]) == 1
    said = capsys.readouterr().out
    assert 'alpha D2: session s holds no prompt the user typed' in said
    assert 'D1:' not in said
    assert '2 of 3 rulings proven here, 1 not; 1 have their transcript on another machine' in said


def test_another_harness_directory_of_this_machine_is_read_when_named(tmp_path: Path) -> None:
    root = plant_ledger()
    typed('keep both options', 'other')
    here = taskproof.harness_projects() / 'C--repo' / 'other.jsonl'
    there = tmp_path / 'second' / 'C--repo' / 'other.jsonl'
    there.parent.mkdir(parents=True)
    here.replace(there)
    _row(root, 'alpha', 1, 'keep both options', session='other')
    rows = taskreprove.rows_of(root)
    assert taskreprove.unproven(rows) == ([], 0, 1)
    assert taskreprove.unproven(rows, [tmp_path / 'second']) == ([], 1, 0)


def test_antigravity_session_rulings_are_proven_and_unproven_ones_flagged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('ANTIGRAVITY_APP_DATA_DIR', str(tmp_path / 'agy'))
    root = plant_ledger()
    sid = '914eb89a-d1e3-4304-8854-7f7ba106ad6e'
    history = tmp_path / 'agy' / 'history.jsonl'
    history.parent.mkdir(parents=True)
    history.write_text(
        '{"display": "yes, adopt the cleaner layout", "timestamp": 1798592660000, '
        f'"workspace": "D:/w", "conversationId": "{sid}"}}\n',
        encoding='utf-8',
    )
    transcript = tmp_path / 'agy' / 'brain' / sid / '.system_generated' / 'logs' / 'transcript.jsonl'
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        '{"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-30T01:04:20Z", '
        '"content": "<USER_REQUEST>\\nyes, adopt the cleaner layout\\n</USER_REQUEST>\\n'
        '<ADDITIONAL_METADATA>\\ntime\\n</ADDITIONAL_METADATA>"}\n'
        '{"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-30T01:05:20Z", '
        '"content": "<USER_REQUEST>\\nheadless injected ruling line\\n</USER_REQUEST>\\n'
        '<ADDITIONAL_METADATA>\\ntime\\n</ADDITIONAL_METADATA>"}\n',
        encoding='utf-8',
    )
    _row(root, 'alpha', 1, 'adopt the cleaner layout', session=sid)
    _row(root, 'alpha', 2, 'never typed in antigravity', session=sid)
    _row(root, 'alpha', 3, 'headless injected ruling line', session=sid)
    failed, judged, away = taskreprove.unproven(taskreprove.rows_of(root))
    assert (judged, away) == (3, 0)
    assert [row.number for row in failed] == [2, 3]
