"""``[tool.dev_lab.integrator] pr_heads``: declared ``integration``, a PR opens only from its task's head."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import prheads
from dev_lab.dev.lanepolicy import policy_from

if TYPE_CHECKING:
    from pathlib import Path

_ONE_HEAD = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\npr_heads = "integration"\n'


def _repo(tmp_path: Path, text: str) -> Path:
    (tmp_path / 'pyproject.toml').write_text(text, encoding='utf-8')
    return tmp_path


def test_an_undeclared_repo_opens_any_head(tmp_path: Path) -> None:
    root = _repo(tmp_path, '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n')
    assert prheads.head_refusal(root, 'pr/toolchain/some-feature', open_tasks=('toolchain',)) == ''


def test_a_feature_head_is_refused_naming_the_merge_door(tmp_path: Path) -> None:
    said = prheads.head_refusal(_repo(tmp_path, _ONE_HEAD), 'pr/meshing/b54-notch', open_tasks=('meshing',))
    assert 'pr/meshing/b54-notch' in said
    assert 'git merge pr/meshing/b54-notch' in said
    assert 'pr/meshing/integration' in said
    assert 'PRS-TARGET-INTEGRATION' in said


def test_the_task_integration_head_opens(tmp_path: Path) -> None:
    root = _repo(tmp_path, _ONE_HEAD)
    assert prheads.head_refusal(root, 'pr/meshing/integration', open_tasks=('meshing',)) == ''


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
