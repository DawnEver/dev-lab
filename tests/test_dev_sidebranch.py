"""``dev_lab.dev.sidebranch``: one side branch a task on origin, named for its topic, gone once it joined."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest
from _forge_fake import git_out, run_git

from dev_lab.dev import sidebranch
from dev_lab.dev.lanepolicy import Policy

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A clone whose origin holds ``integrate/main``, one task's branch ahead of it, and one side branch beside."""
    origin, root = tmp_path / 'origin.git', tmp_path / 'repo'
    origin.mkdir()
    root.mkdir()
    run_git(origin, 'init', '-q', '--bare')
    run_git(root, 'init', '-q', '-b', 'integrate/main')
    run_git(root, 'remote', 'add', 'origin', str(origin))
    for branch in ('integrate/main', 'pr/t/integration', 'pr/t/topic'):
        if branch != 'integrate/main':
            run_git(root, 'switch', '-q', '-c', branch)
        run_git(root, 'commit', '-q', '--allow-empty', '-m', branch)
        run_git(root, 'push', '-q', 'origin', branch)
    (root / 'pyproject.toml').write_text("[tool.dev_lab.branchset]\ntrunk = 'main'\n", encoding='utf-8')
    monkeypatch.setattr(sidebranch, 'load_policy', lambda _root: Policy(integration='integrate/main', trunk='main'))
    return root


def test_a_side_branch_goes_once_its_tasks_branch_holds_every_commit(repo: Path) -> None:
    assert sidebranch.joined(repo, 'pr/t/topic') is None, 'PLANTED CONTROL: one commit of its own keeps it'
    run_git(repo, 'push', '-q', 'origin', 'pr/t/topic:pr/t/integration')
    found = sidebranch.joined(repo, 'pr/t/topic')
    assert found is not None
    assert (found[0], found[2].container) == ('landed (joined)', 'pr/t/integration')
    assert sidebranch.joined(repo, 'pr/t/integration') is None, 'the branch of the task itself is no side branch'


def test_a_second_side_branch_of_a_task_is_refused_with_the_first_named(repo: Path) -> None:
    [said] = sidebranch.refusal(repo, 'pr/t/other')
    assert 'pr/t/topic stands there already' in said
    assert 'git merge pr/t/topic' in said
    assert sidebranch.refusal(repo, 'pr/t/topic') == [], 'PLANTED CONTROL: the one that stands takes its pushes'
    assert sidebranch.refusal(repo, 'pr/u/other') == [], 'another task has its own'
    assert sidebranch.refusal(repo, 'pr/t/integration') == []


@pytest.mark.parametrize(
    ('topic', 'refused'),
    [
        ('after-88', True), ('integration-b64', True), ('staging', True), ('mesh-on-batch', True), ('fix-3', True),
        ('airgap-torque', False), ('m28-crown', False), ('3d-walk', False),
    ],
)  # fmt: skip
def test_a_name_says_its_topic_never_a_number_a_batch_or_a_stage(repo: Path, topic: str, *, refused: bool) -> None:
    assert bool(sidebranch.refusal(repo, f'pr/u/{topic}')) is refused


def test_a_side_branch_past_two_days_takes_no_push_until_it_is_folded(repo: Path) -> None:
    later = time.time() + sidebranch.LIFE_S
    [said] = sidebranch.refusal(repo, 'pr/t/topic', clock=lambda: later + 3600)
    assert 'has stood for 49 h' in said
    assert 'git merge pr/t/topic' in said
    assert sidebranch.refusal(repo, 'pr/t/topic', clock=lambda: later - 3600) == [], 'PLANTED CONTROL: within them'


def test_a_lane_goes_once_its_commits_have_joined(repo: Path) -> None:
    run_git(repo, 'push', '-q', 'origin', 'pr/t/topic:refs/lanes/t/topic', 'pr/t/integration:refs/lanes/t/done')
    said: list[str] = []

    def push(root: Path, ref: str, sha: str) -> str:
        assert git_out(root, 'rev-parse', 'pr/t/integration').strip() == sha
        run_git(root, 'push', '-q', 'origin', '--delete', ref)
        return ''

    assert sidebranch.sweep_lanes(repo, say=said.append, push=push) == ['refs/lanes/t/done']
    left = git_out(repo, 'ls-remote', 'origin', 'refs/lanes/*')
    assert left.split()[1:] == ['refs/lanes/t/topic'], 'PLANTED CONTROL: a commit of its own keeps it'
