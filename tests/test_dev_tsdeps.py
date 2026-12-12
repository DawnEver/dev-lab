"""OWNER-DAG over a TypeScript workspace: a planted two-package workspace judged by ``[typescript.*]``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import deptable, tsdeps

if TYPE_CHECKING:
    from pathlib import Path

DECLARED = """
[typescript.packages]
"packages/scene" = []
"packages/app" = ["packages/scene"]

[typescript.npm]
three = { packages = ["packages/scene"], reason = "the 3-D scene" }
vitest = { packages = ["*"], reason = "tests" }
"""


def _package(root: Path, directory: str, name: str, deps: dict[str, str], dev: dict[str, str]) -> str:
    (root / directory).mkdir(parents=True, exist_ok=True)
    body = {'name': name, 'dependencies': deps, 'devDependencies': dev}
    (root / directory / 'package.json').write_text(json.dumps(body), encoding='utf-8')
    return f'{directory}/package.json'


def _plant(tmp_path: Path, scene_deps: dict[str, str], declared: str = DECLARED) -> list[str]:
    (tmp_path / 'dependencies.toml').write_text(declared, encoding='utf-8')
    (tmp_path / 'package.json').write_text('{"name": "root", "devDependencies": {"left-pad": "1"}}', encoding='utf-8')
    return [
        'package.json',
        _package(tmp_path, 'packages/app', '@x/app', {'@x/scene': 'workspace:*'}, {'vitest': '^2'}),
        _package(tmp_path, 'packages/scene', '@x/scene', {'three': '^0.170', **scene_deps}, {}),
    ]


def _problems(tmp_path: Path, files: list[str]) -> list[str]:
    decl = deptable.load(tmp_path)
    assert decl is not None
    return tsdeps.problems(tmp_path, decl, files)


def test_a_declared_workspace_passes_and_the_root_manifest_is_not_a_package(tmp_path: Path) -> None:
    assert _problems(tmp_path, _plant(tmp_path, {})) == []


def test_an_undeclared_workspace_edge_is_refused_naming_the_row(tmp_path: Path) -> None:
    (said,) = _problems(tmp_path, _plant(tmp_path, {'@x/app': 'workspace:*'}))
    assert 'packages/scene/package.json' in said
    assert 'depends on packages/app (@x/app)' in said
    assert '[typescript.packages]' in said


def test_an_npm_package_no_row_grants_this_package_is_refused(tmp_path: Path) -> None:
    files = _plant(tmp_path, {'lodash': '^4'})
    (tmp_path / 'packages/app/package.json').write_text(
        json.dumps({'name': '@x/app', 'dependencies': {'@x/scene': 'workspace:*', 'three': '^0.170'}}),
        encoding='utf-8',
    )
    said = _problems(tmp_path, files)
    assert any('lodash, which no [typescript.npm] row names' in s for s in said)
    assert any('[typescript.npm] three does not grant packages/app' in s for s in said)


def test_a_package_without_a_row_and_a_row_without_a_package_are_refused(tmp_path: Path) -> None:
    declared = DECLARED.replace('"packages/app" = ["packages/scene"]', '"packages/gone" = []')
    said = _problems(tmp_path, _plant(tmp_path, {}, declared))
    assert any('"packages/gone" names no workspace package' in s for s in said)
    assert any('packages/app is a workspace package no [typescript.packages] row names' in s for s in said)


def test_the_typescript_table_is_part_of_the_shape_and_a_cycle_is_refused(tmp_path: Path) -> None:
    cyclic = '[typescript.packages]\n"a" = ["b"]\n"b" = ["a"]\n'
    (tmp_path / 'dependencies.toml').write_text(cyclic, encoding='utf-8')
    with pytest.raises(deptable.DependenciesError, match='cycle'):
        deptable.load(tmp_path)
    (tmp_path / 'dependencies.toml').write_text('[typescript.other]\n', encoding='utf-8')
    with pytest.raises(deptable.DependenciesError, match=r"\[typescript\] holds \['npm', 'packages'\]"):
        deptable.load(tmp_path)
