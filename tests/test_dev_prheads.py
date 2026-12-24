"""``[tool.dev_lab.integrator] pr_heads``: declared ``integration``, a PR opens only from its task's head."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import prheads
from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.forgework import PullRequest
from dev_lab.dev.lanepolicy import policy_from

if TYPE_CHECKING:
    from pathlib import Path

_ONE_HEAD = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\npr_heads = "integration"\n'


def _repo(tmp_path: Path, text: str) -> Path:
    (tmp_path / 'pyproject.toml').write_text(text, encoding='utf-8')
    return tmp_path


def test_integration_only_is_the_family_default_and_any_is_the_declared_opt_out(tmp_path: Path) -> None:
    """D103: a repo declaring no ``pr_heads`` opens a PR only from its task's head; ``"any"`` must be declared."""
    undeclared = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
    assert policy_from(undeclared, 'x').pr_heads == 'integration'
    said = prheads.head_refusal(_repo(tmp_path, undeclared), 'pr/toolchain/some-feature', open_tasks=('toolchain',))
    assert 'git merge pr/toolchain/some-feature' in said
    opted_out = _repo(tmp_path, undeclared + 'pr_heads = "any"\n')
    assert prheads.head_refusal(opted_out, 'pr/toolchain/some-feature', open_tasks=('toolchain',)) == '', 'PLANTED'


def test_a_feature_head_is_refused_naming_the_merge_door(tmp_path: Path) -> None:
    said = prheads.head_refusal(_repo(tmp_path, _ONE_HEAD), 'pr/meshing/b54-notch', open_tasks=('meshing',))
    assert 'pr/meshing/b54-notch' in said
    assert 'git merge pr/meshing/b54-notch' in said
    assert 'pr/meshing/integration' in said
    assert 'PRS-TARGET-INTEGRATION' in said


def test_the_task_integration_head_opens(tmp_path: Path) -> None:
    root = _repo(tmp_path, _ONE_HEAD)
    assert prheads.head_refusal(root, 'pr/meshing/integration', open_tasks=('meshing',), pulls=list) == ''


def test_an_integration_head_of_no_open_task_is_refused(tmp_path: Path) -> None:
    said = prheads.head_refusal(_repo(tmp_path, _ONE_HEAD), 'pr/gone/integration', open_tasks=('meshing',))
    assert 'gone' in said
    assert 'task start' in said


@pytest.mark.parametrize('head', ['pr/relock', 'pr/derived-docs'])
def test_the_derived_machine_branches_are_the_exceptions(tmp_path: Path, head: str) -> None:
    text = _ONE_HEAD + 'derived = [{ branch = "pr/derived-docs", producer = "x.y" }]\n'
    assert prheads.head_refusal(_repo(tmp_path, text), head, open_tasks=()) == ''


def test_an_unknown_value_is_refused_naming_the_values() -> None:
    with pytest.raises(ValueError, match='pr_heads'):
        policy_from('[tool.dev_lab.integrator]\nintegration = "i"\npr_heads = "one"\n', 'x')


def test_a_checkout_declaring_no_integrator_table_opens_any_head(tmp_path: Path) -> None:
    assert prheads.head_refusal(_repo(tmp_path, ''), 'pr/meshing/b54-notch', open_tasks=()) == ''


def _open(head: str) -> PullRequest:
    return PullRequest(
        number=1, title='t', state='open', body='', url='u', author='a', head=head, base='integrate/main'
    )


def test_an_integration_n_head_opens_while_no_other_task_head_is_open(tmp_path: Path) -> None:
    root = _repo(tmp_path, _ONE_HEAD)
    closed = PullRequest(number=1, title='t', state='closed', body='', url='u', author='a',
                         head='pr/meshing/integration', base='integrate/main')  # fmt: skip
    said = prheads.head_refusal(root, 'pr/meshing/integration-2', open_tasks=('meshing',), pulls=lambda: [closed])
    assert said == ''


def test_an_integration_n_head_is_refused_while_another_task_head_is_open(tmp_path: Path) -> None:
    """PLANTED control for the pass above: the task's other integration PR is still open."""
    root = _repo(tmp_path, _ONE_HEAD)
    said = prheads.head_refusal(
        root, 'pr/meshing/integration-2', open_tasks=('meshing',), pulls=lambda: [_open('pr/meshing/integration')]
    )
    assert 'pr/meshing/integration ' in said
    assert 'git merge pr/meshing/integration-2' in said
    assert names_its_door(said)
