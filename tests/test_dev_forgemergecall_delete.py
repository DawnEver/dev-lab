"""Every forge merge deletes its head branch LOSSLESSLY: merged, the head merged, the tip unmoved, never a fork's."""

from __future__ import annotations

import pytest
from _forge_state import StateForge

from dev_lab.dev.forge import Forge
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgemergecall import delete_merged_head, merge
from dev_lab.dev.netverb import Attempt, Diagnosis, Report

HEAD = 'a' * 40


def _merged(forge: StateForge, branch: str = 'pr/t/x', *, fork: bool = False) -> int:
    number = forge.add_pull(branch, 'integrate/main', sha=HEAD, fork=fork)
    merge(forge, number, head=HEAD, message='subject\n\nbody', delete_branch=False)
    return number


@pytest.mark.parametrize('forge', [StateForge(), StateForge(Forge('github.com', 'o', 'r'))], ids=['gitea', 'github'])
def test_a_merged_head_whose_tip_is_the_merged_sha_is_deleted(forge: StateForge) -> None:
    number = forge.add_pull('pr/t/x', 'integrate/main', sha=HEAD)
    said = merge(forge, number, head=HEAD, message='subject\n\nbody', delete_branch=True)
    assert forge.deleted_refs == ['pr/t/x']
    assert said.startswith('head branch pr/t/x deleted')
    ((_, body),) = forge.merges
    assert body.get('delete_branch_after_merge') in {None, False}, "the forge's own delete-on-merge is never asked"


def test_a_tip_that_moved_past_the_merged_head_is_kept() -> None:
    forge = StateForge()
    number = _merged(forge)
    forge.tips['pr/t/x'] = 'c' * 40
    said = delete_merged_head(forge, number, head=HEAD)
    assert forge.deleted_refs == []
    assert 'KEPT' in said
    assert 'unlanded' in said


def test_an_unmerged_pr_s_head_is_kept() -> None:
    forge = StateForge()
    number = forge.add_pull('pr/t/x', 'integrate/main', sha=HEAD)
    assert 'KEPT' in delete_merged_head(forge, number, head=HEAD)
    assert forge.deleted_refs == []


def test_a_fork_s_branch_is_never_deleted() -> None:
    forge = StateForge()
    number = _merged(forge, fork=True)
    assert 'a fork' in delete_merged_head(forge, number, head=HEAD)
    assert forge.deleted_refs == []


def test_a_refused_delete_is_said_once_never_retried_and_the_merge_stands(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = _merged(forge)
    asked = len(forge.asked)

    def refused(_name: str) -> None:
        raise ForgeCallFailed(Report(('DELETE', 'branch'), (Attempt(1, 403, 'forbidden', Diagnosis.UNCLASSIFIED),), 1))

    monkeypatch.setattr(forge, '_delete_branch', refused)
    said = delete_merged_head(forge, number, head=HEAD)
    assert 'NOT deleted' in said
    assert sum(one.startswith('DELETE') for one in forge.asked[asked:]) == 1
    assert forge.pr_view(number).merged


def test_a_branch_already_gone_is_the_delete_done() -> None:
    forge = StateForge()
    number = _merged(forge)
    del forge.branches['pr/t/x']
    assert delete_merged_head(forge, number, head=HEAD) == 'head branch pr/t/x already gone'


def test_a_task_integration_head_is_kept_after_its_merge() -> None:
    """O78: a task's integration branch outlives its landing (D103, D558); CONTROL: a feature head is deleted above."""
    forge, branch = StateForge(), 'pr/t/integration'
    number = forge.add_pull(branch, 'integrate/main', sha=HEAD)
    said = merge(forge, number, head=HEAD, message='subject\n\nbody', delete_branch=True)
    assert said == f"head branch {branch} KEPT: a task's integration branch is long-lived (D103)"
    assert delete_merged_head(forge, number, head=HEAD) == said
    assert forge.deleted_refs == []


def test_a_numbered_integration_head_goes_with_its_merge() -> None:
    """A task has ONE long-lived branch: eight landed ``integration-<n>`` heads stood on an origin for good."""
    forge, branch = StateForge(), 'pr/t/integration-2'
    number = forge.add_pull(branch, 'integrate/main', sha=HEAD)
    said = merge(forge, number, head=HEAD, message='subject\n\nbody', delete_branch=True)
    assert said.startswith(f'head branch {branch} deleted'), said
