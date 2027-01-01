"""A task's integration head: the head of its ONE open PR into the integration branch (PROPOSED)."""

from __future__ import annotations

import pytest

from dev_lab.dev import taskhead
from dev_lab.dev.forgework import PullRequest

_BASE = 'integrate/main'


def _pull(head: str, state: str = 'open', number: int = 1, base: str = _BASE) -> PullRequest:
    return PullRequest(number=number, title='t', state=state, body='', url='u', author='a', head=head, base=base)


def _never(_head: str) -> bool:
    return False


@pytest.mark.parametrize(
    ('branch', 'task'),
    [('pr/t/integration', 't'), ('pr/t/integration-2', 't'), ('pr/t/feature', None), ('pr/t/integration-0', None)],
)
def test_task_of_reads_every_task_integration_branch(branch: str, task: str | None) -> None:
    assert taskhead.task_of(branch) == task


@pytest.mark.parametrize(
    ('branch', 'task'),
    [('pr/t/feature', 't'), ('pr/a-b/c-1', 'a-b'), ('pr/t/integration', None), ('pr/t/integration-2', None),
     ('pr/t', None), ('pr/t/a/b', None), ('pr/38/x', None), ('lane/t/x', None), ('pr/relock', None)],
)  # fmt: skip
def test_a_side_branch_is_a_tasks_work_beside_its_integration_branch(branch: str, task: str | None) -> None:
    assert taskhead.side_task(branch) == task


def test_the_one_open_integration_n_pr_is_the_head() -> None:
    pulls = [_pull('pr/t/integration', 'closed', 1), _pull('pr/t/integration-2', number=2), _pull('pr/u/integration')]
    assert taskhead.integration_head('t', pulls, _BASE, lambda _h: True) == 'pr/t/integration-2'


def test_no_pr_at_all_keeps_the_default_head() -> None:
    assert taskhead.integration_head('t', [], _BASE, _never) == 'pr/t/integration'


def test_two_open_task_integration_prs_are_refused_naming_both() -> None:
    pulls = [_pull('pr/t/integration', number=1), _pull('pr/t/integration-2', number=2)]
    with pytest.raises(taskhead.HeadUnsettled) as said:
        taskhead.integration_head('t', pulls, _BASE, _never)
    assert 'pr/t/integration,' in str(said.value)
    assert 'pr/t/integration-2' in str(said.value)
    assert 'Door:' in str(said.value)


def test_closed_only_names_a_new_pr_on_the_same_head() -> None:
    """D103: the task keeps pr/<task>/integration; its closed PR is followed by a new PR on it, or a reopen."""
    with pytest.raises(taskhead.HeadUnsettled) as said:
        taskhead.integration_head('t', [_pull('pr/t/integration', 'closed')], _BASE, lambda h: h == 'pr/t/integration')
    assert f'forge pr create --head pr/t/integration --base {_BASE}' in str(said.value)
    assert 'integration-2' not in str(said.value)


def test_only_the_unnumbered_integration_branch_outlives_a_landing() -> None:
    outliving = [one for one in ('pr/t/integration', 'pr/t/integration-2', 'pr/t/x') if taskhead.outlives_landing(one)]
    assert outliving == ['pr/t/integration']
