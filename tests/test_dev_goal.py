"""ONE PUBLISHED GOAL FILE PER REPO (dev_lab.dev.goal; U-GOAL-FILE, PROPOSED): a session's goal is "follow <path>"."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import goal

if TYPE_CHECKING:
    from pathlib import Path


def _repo(root: Path, declared: str | None = 'docs-src/goal.md') -> Path:
    table = f'[tool.dev_lab.goal]\npath = "{declared}"\n' if declared else ''
    (root / 'pyproject.toml').write_text(f'[project]\nname = "x"\n{table}', encoding='utf-8')
    return root


def test_show_prints_the_declared_goal_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (_repo(tmp_path) / 'docs-src').mkdir()
    (tmp_path / 'docs-src' / 'goal.md').write_text('# Goal\nship it\n', encoding='utf-8')
    assert goal.main(['show'], cwd=tmp_path) == 0
    assert 'ship it' in capsys.readouterr().out
    assert goal.main(['path'], cwd=tmp_path) == 0
    assert capsys.readouterr().out.strip() == 'follow docs-src/goal.md'


def test_an_undeclared_or_missing_goal_names_its_door(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert goal.main(['show'], cwd=_repo(tmp_path, None)) == 1
    assert 'declare [tool.dev_lab.goal] path' in capsys.readouterr().err
    assert goal.main(['show'], cwd=_repo(tmp_path)) == 1
    assert 'docs-src/goal.md' in capsys.readouterr().err
