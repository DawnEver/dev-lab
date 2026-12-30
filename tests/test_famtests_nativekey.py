"""THE KEY COUNTS WHAT THE STAMP COUNTS, both ways, on a planted workspace that includes a file outside itself."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from test_dev_buildidentity import _git, _repo

from dev_lab.dev import buildidentity
from dev_lab.dev.famtests.nativekey import NativeKeyIncomplete, assert_the_native_key_counts_every_input, uncounted

if TYPE_CHECKING:
    from pathlib import Path

_SOURCES = '[tool.uv.sources]\nnative = { path = "rust/pybind/native", editable = true }\n'


def _native(row: str) -> str:
    return f'[project]\nname = "app"\n{_SOURCES}[tool.lab_commons.hpc]\nnative = {{ {row} }}\n'


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A checkout whose crate includes ``tables/case.toml`` and declares one IR module, ``schema/case.toml``."""
    root = _repo(tmp_path)
    (root / 'rust/pybind/native/lib.rs').write_text(
        'const T: &str = include_str!("../../../tables/case.toml");\n', encoding='utf-8'
    )
    for folder in ('tables', 'schema'):
        (root / folder).mkdir()
        (root / folder / 'case.toml').write_text('a = 1\n', encoding='utf-8')
    _git(root, 'add', '.')
    return root


def _declare(root: Path, row: str) -> None:
    ir = '[tool.dev_lab.ir_schema.modules]\ncase = "schema/case.toml"\n'
    (root / 'pyproject.toml').write_text(_native(row) + ir, encoding='utf-8')


def test_a_file_only_the_stamp_counts_is_named_with_its_door(root: Path) -> None:
    _declare(root, 'inputs = ["tables"], stamp = "s", check = "c"')
    assert uncounted(root) == ['schema/case.toml']
    with pytest.raises(NativeKeyIncomplete, match=r'schema/case\.toml.*Door: .*inputs'):
        assert_the_native_key_counts_every_input(root)


def test_a_file_or_its_directory_named_as_an_input_is_counted(root: Path) -> None:
    _declare(root, 'inputs = ["tables", "schema/case.toml"], stamp = "s", check = "c"')
    assert_the_native_key_counts_every_input(root)


@pytest.mark.parametrize('row', ['inputs = ["rust"], build = "b", stamp = "s", check = "c"', ''])
def test_a_native_that_is_not_derived_or_not_stamped_owes_nothing(root: Path, row: str) -> None:
    _declare(root, row)
    assert uncounted(root) == []


def test_what_is_outside_is_what_moves_the_identity(root: Path) -> None:
    _declare(root, 'stamp = "s", check = "c"')
    rust = root / 'rust'
    assert buildidentity.outside(rust) == ['../schema/case.toml', '../tables/case.toml']
    before = buildidentity.identity(rust)
    (root / 'schema/case.toml').write_text('a = 2\n', encoding='utf-8')
    assert buildidentity.identity(rust) != before
