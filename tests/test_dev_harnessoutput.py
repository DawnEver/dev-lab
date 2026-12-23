"""HARNESS-OUTPUT-IS-NO-RECORD: a read of a harness task output is hinted the in-tree door; an await records itself."""

from __future__ import annotations

import io
import json
import re
import sys
from typing import TYPE_CHECKING, cast

import pytest

from dev_lab.dev import _forgefeed_session, datedlog, harnessoutput, sessionwake
from dev_lab.dev._deny_harnessoutput_row import HARNESS_OUTPUT_IS_NO_RECORD
from dev_lab.dev.agent_wiring import rows

if TYPE_CHECKING:
    from pathlib import Path

TASK_OUTPUT = 'C:\\home-x\\AppData\\Local\\Temp\\claude\\d316\\420666cb\\tasks\\bkfvi4knr.output'


def _read(path: str, tool: str = 'Read') -> str:
    out = io.StringIO()
    payload = json.dumps({'tool_name': tool, 'tool_input': {'file_path': path}})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('sys.stdout', out)
        assert harnessoutput.main([], stdin=io.StringIO(payload)) == 0
    return out.getvalue()


def test_a_read_of_a_harness_task_output_is_hinted_the_in_tree_door() -> None:
    said = json.loads(_read(TASK_OUTPUT))['hookSpecificOutput']
    assert said['hookEventName'] == 'PreToolUse'
    assert 'permissionDecision' not in said  # a hint, never a refusal
    assert 'HARNESS-OUTPUT-IS-NO-RECORD' in said['additionalContext']
    assert 'output/logs/<yy>/<mm>/<dd>/<action>/' in said['additionalContext']


@pytest.mark.parametrize(('path', 'tool'), [
    ('D:/repo/output/logs/26/12/20/verify/run.log', 'Read'),  # planted control: an in-tree record
    ('C:/home-x/AppData/Local/Temp/claude/p/s/tasks/notes.txt', 'Read'),
    (TASK_OUTPUT, 'Write'),
])  # fmt: skip
def test_other_reads_and_tools_are_silent(path: str, tool: str) -> None:
    assert _read(path, tool) == ''


def test_the_shell_row_and_the_read_hook_share_one_pattern() -> None:
    row = HARNESS_OUTPUT_IS_NO_RECORD
    pattern = re.compile(str(row['pattern']))
    assert all(pattern.search(line) for line in cast('tuple[str, ...]', row['refuses']))
    assert not any(pattern.search(line) for line in cast('tuple[str, ...]', row['permits']))
    assert HARNESS_OUTPUT_IS_NO_RECORD['severity'] == 'hint'


def test_the_read_tool_is_wired_on_pre_tool_use() -> None:
    (pre,) = [row for row in rows() if row.event == 'PreToolUse' and row.matcher and 'Edit' in row.matcher]
    assert 'Read' in (pre.matcher or '').split('|')


def test_an_await_keeps_its_own_record_in_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "output/logs"\n', encoding='utf-8')
    monkeypatch.setattr(datedlog, 'dated_base', lambda root, base, **_: root / base)
    monkeypatch.setattr(_forgefeed_session, 'hear_task', lambda *_: None)

    def cli(_words: object, **_hooks: object) -> int:
        sys.stdout.write('forgefeed: news on this session task: forge#7 opened\n')
        return 0

    monkeypatch.setattr(sessionwake, 'cli', cli)
    assert _forgefeed_session.await_events(['--session', 's1'], root=tmp_path) == 0
    assert 'forge#7 opened' in capsys.readouterr().out
    (record,) = (tmp_path / 'output' / 'logs').glob('*/*/*/forgefeed/await-s1.log')
    assert 'forge#7 opened' in record.read_text(encoding='utf-8')


def test_a_checkout_declaring_no_output_root_keeps_no_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_forgefeed_session, 'hear_task', lambda *_: None)
    monkeypatch.setattr(sessionwake, 'cli', lambda *_a, **_k: 0)
    assert _forgefeed_session.await_events(['--session', 's1'], root=tmp_path) == 0
    assert not (tmp_path / 'output').exists()
