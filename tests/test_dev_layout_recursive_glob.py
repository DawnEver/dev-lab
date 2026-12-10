"""DECLARED-LAYOUT's recursive glob ``**`` (user ruling D172 (B)): one row set declares projects nested at any depth."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev.layout import layout_violations
from dev_lab.dev.layout_table import Layout, declared_layout, row_for

_TABLE = """[layout]
'.' = ['.toml', '.md']
src = ['.py']
tests = ['.py']
scratch = ['*']
'.claude' = ['.json']
'.claude/memory' = ['.md']
'docs-src' = ['.md']
output = []
data = []
'data/projects' = []
'data/projects/**' = ['project.toml', 'README.md']
'data/projects/**/cases' = []
'data/projects/**/cases/*' = ['case.toml', 'references.lock']
'data/projects/**/cases/*/code' = ['.c', '.h']
"""


def _checkout(root: Path) -> Path:
    (root / '.git').mkdir(parents=True)
    (root / 'layout.toml').write_text(_TABLE, encoding='utf-8')
    for top in ('src', 'data/projects'):
        (root / top).mkdir(parents=True)
    return root


def _row(rel_dir: str, layout: Layout) -> str | None:
    row = row_for(rel_dir, layout)
    return None if row is None else row[0]


def _plant(root: Path, rel: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text('x', encoding='utf-8')


@pytest.mark.parametrize('project', ['data/projects/a', 'data/projects/a/b', 'data/projects/a/b/c/d/e'])
def test_a_project_at_depth_1_2_and_5_is_one_row(tmp_path, project) -> None:
    layout = declared_layout(_checkout(tmp_path))
    assert _row(project, layout) == 'data/projects/**'
    assert _row(f'{project}/cases', layout) == 'data/projects/**/cases'
    assert _row(f'{project}/cases/x', layout) == 'data/projects/**/cases/*'
    assert _row(f'{project}/cases/x/code', layout) == 'data/projects/**/cases/*/code'


def test_a_literal_segment_beats_double_star_absorbing_it(tmp_path) -> None:
    """``cases`` under any depth is the case row, never a project named ``cases``."""
    layout = declared_layout(_checkout(tmp_path))
    assert _row('data/projects/a/b/cases/x', layout) == 'data/projects/**/cases/*'


def test_double_star_never_matches_zero_segments(tmp_path) -> None:
    layout = declared_layout(_checkout(tmp_path))
    assert _row('data/projects', layout) == 'data/projects'
    assert _row('data', layout) == 'data'


def test_a_file_a_project_level_does_not_allow_is_refused_naming_the_row(tmp_path) -> None:
    root = _checkout(tmp_path)
    _plant(root, 'data/projects/a/b/project.toml')
    _plant(root, 'data/projects/a/b/cases/x/case.toml')
    _plant(root, 'data/projects/a/b/cases/x/code/m.c')
    assert layout_violations(root)[1] == []
    _plant(root, 'data/projects/a/b/case.toml')
    assert layout_violations(root)[1] == [
        (
            'data/projects/a/b/case.toml: .toml is not allowed under data/projects/** '
            "(allowed: ['project.toml', 'readme.md'])"
        )
    ]
