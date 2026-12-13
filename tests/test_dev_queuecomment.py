"""v1 #442 extension item 2 -- a hand comment on the declared queue issue is refused, naming the task-issue door."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _forge_fake import run_git

from dev_lab.dev import forumthreads, queuecomment

if TYPE_CHECKING:
    from pathlib import Path


def _checkout(tmp_path: Path, table: str) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    run_git(root, 'init', '-q')
    run_git(root, 'remote', 'add', 'origin', 'https://example.org/o/r.git')
    (root / 'pyproject.toml').write_text(f'[project]\nname = "r"\n\n[tool.dev_lab.forum]\n{table}\n', encoding='utf-8')
    return root


def test_a_hand_comment_on_the_queue_issue_is_refused_naming_the_task_issue_door(tmp_path: Path) -> None:
    root = _checkout(tmp_path, 'threads = [1, 13]\nqueue = 13')
    said = queuecomment.comment_refusal(root, 13)
    assert said is not None
    assert said.startswith('QUEUE-IS-GENERATED: #13 is the queue index')
    assert 'Door: comment on the task issue' in said
    assert 'forge task state' in said
    assert queuecomment.comment_refusal(root, 14) is None, 'PLANTED CONTROL: any other issue admits'


def test_a_repo_declaring_no_queue_admits(tmp_path: Path) -> None:
    root = _checkout(tmp_path, 'threads = [13]')
    assert forumthreads.queue_of(root) is None
    assert queuecomment.comment_refusal(root, 13) is None


def test_a_malformed_queue_is_named(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='queue must be one issue number'):
        forumthreads.queue_of(_checkout(tmp_path, 'queue = "13"'))
