"""A sync adopts an untracked file byte-identical to the one the merge brings, and refuses one that differs.

#1199 (2026-11-30): ``forge sync`` aborted with ``untracked working tree files would be overwritten by merge`` when
the untracked file (a renderer's output) held exactly the bytes integration now tracks. Nothing would be lost, so the
sync removes the untracked copy, merges, and says so. A file that DIFFERS is refused by name: its bytes are the
owner's.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair, commit
from _forge_fake import run_git

from dev_lab.dev import forgesync
from dev_lab.dev.lanepolicy import Policy

POLICY = Policy(integration='integrate/main')


def _child(tmp_path: Path, untracked: str) -> Path:
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'rendered.json', '{"a": 1}\n')
    run_git(work, 'checkout', '-q', '-B', 'feat/mine', 'origin/main')
    commit(work, 'm.txt', 'm\n')
    (work / 'rendered.json').write_text(untracked, encoding='utf-8')
    return work


def test_an_identical_untracked_file_is_adopted_and_said(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    work = _child(tmp_path, '{"a": 1}\n')
    _, merged = forgesync.sync(work, POLICY)
    assert merged == ('origin/integrate/main',)
    assert (work / 'rendered.json').read_text(encoding='utf-8') == '{"a": 1}\n'
    said = capsys.readouterr()
    assert 'adopted' in said.out + said.err
    assert 'rendered.json' in said.out + said.err


def test_a_differing_untracked_file_is_refused_by_name(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same shape with other bytes -- refused, naming the file, the untracked copy kept."""
    work = _child(tmp_path, '{"mine": 2}\n')
    with pytest.raises((OSError, ValueError), match=r'rendered\.json') as caught:
        forgesync.sync(work, POLICY)
    assert 'Door:' in str(caught.value)
    assert (work / 'rendered.json').read_text(encoding='utf-8') == '{"mine": 2}\n'
