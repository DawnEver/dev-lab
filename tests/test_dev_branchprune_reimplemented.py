"""SUPERSEDED BY REIMPLEMENTATION (D217): ``branchprune delete <b> --superseded-by <c> --evidence "..."``.

MEASURED 2026-12-14 (dev-lab): ``pr/toolchain/store-prune-enospc-door`` carried a capability integration re-did in
other code; LOSSLESS-DELETE refused it and offered only MERGE or the user's words, contradicting D217. Real git (a
bare origin, a clone whose pre-push runs the REAL ``lossless-delete`` row) and the stateful fake forge. PLANTED
CONTROLS: evidence naming a missing test is refused; an open PR head is refused; proven, it is deleted and recorded.
"""

from __future__ import annotations

import json
from pathlib import Path

from _branch_repos import advance
from _forge_fake import run_git
from _forge_state import StateForge
from test_dev_pushdelete import _hooked, _on_origin

from dev_lab.dev._branch_reimplemented import REIMPLEMENTED_EVENT, delete_reimplemented
from dev_lab.dev.forge import fetch_origin

SESSION = 'session_aaaabbbbcccc'
EVIDENCE = 'tool.py:2 test_tool.py::test_door'


def _planted(work: Path) -> tuple[str, str]:
    """``(branch tip, integration commit)``: the branch writes tool.py; integration rewrites it, with its test."""
    tip = advance(work, 'pr/old', 'tool.py', 'def door():\n    return 1\n')
    advance(work, 'integrate/main', 'tool.py', 'def door():\n    return 2  # reimplemented\n')
    done = advance(work, 'integrate/main', 'test_tool.py', 'def test_door():\n    assert True\n')
    run_git(work, 'fetch', '-q', 'origin')
    return tip, done


def _run(work: Path, commit: str, evidence: str, forge: StateForge | None = None) -> tuple[int, list[str], list]:
    said: list[str] = []
    alarms: list[object] = []
    code = delete_reimplemented(
        work, 'pr/old', commit=commit, evidence=evidence, client=forge or StateForge(), session=SESSION,
        fetch=fetch_origin, say=said.append, alarm=alarms.append,
    )  # fmt: skip
    return code, said, alarms


def test_evidence_naming_a_missing_test_is_refused_and_the_branch_survives(tmp_path: Path) -> None:
    work, _ = _hooked(tmp_path)
    _, done = _planted(work)
    code, said, alarms = _run(work, done, 'tool.py:2 test_tool.py::test_absent')
    assert code == 1
    assert _on_origin(work, 'pr/old')
    assert any('test_tool.py::test_absent does not exist' in line for line in said), said
    assert not alarms


def test_a_touched_source_file_no_evidence_names_is_refused(tmp_path: Path) -> None:
    work, _ = _hooked(tmp_path)
    _, done = _planted(work)
    code, said, _ = _run(work, done, 'test_tool.py:1 test_tool.py::test_door')
    assert code == 1
    assert _on_origin(work, 'pr/old')
    assert any('tool.py: touched by the branch' in line for line in said), said


def test_a_commit_not_in_integration_is_refused(tmp_path: Path) -> None:
    work, _ = _hooked(tmp_path)
    tip, _ = _planted(work)
    code, said, _ = _run(work, tip, EVIDENCE)
    assert code == 1
    assert any('is not contained in integrate/main' in line for line in said), said


def test_an_open_pr_head_is_refused(tmp_path: Path) -> None:
    work, _ = _hooked(tmp_path)
    _, done = _planted(work)
    forge = StateForge()
    forge.add_pull('pr/old', 'integrate/main')
    code, said, _ = _run(work, done, EVIDENCE, forge)
    assert code == 1
    assert _on_origin(work, 'pr/old'), said


def test_a_proven_reimplementation_is_deleted_through_the_hook_and_recorded(tmp_path: Path) -> None:
    work, log = _hooked(tmp_path)
    tip, done = _planted(work)
    code, said, alarms = _run(work, done, EVIDENCE)
    assert code == 0, said
    assert not _on_origin(work, 'pr/old')
    assert 'refs/heads/pr/old' in log.read_text(encoding='utf-8'), 'the door`s push ran the hook'
    (record,) = [json.loads(line) for line in said if line.startswith('{')]
    assert record == {
        'event': REIMPLEMENTED_EVENT, 'ref': 'pr/old', 'sha': tip, 'superseded_by': done, 'evidence': EVIDENCE,
        'session': SESSION,
    }  # fmt: skip
    assert len(alarms) == 1
