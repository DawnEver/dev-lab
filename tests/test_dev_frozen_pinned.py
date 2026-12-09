"""``frozen.pinned_files``: the files a ``[frozen]`` row pins, the public door v1's T70 gate reads (v1 #1 65129)."""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import frozen

if TYPE_CHECKING:
    from pathlib import Path

_GIT = shutil.which('git') or 'git'


def _out(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=root, capture_output=True, text=True, encoding='utf-8', check=True, timeout=60
    ).stdout


def _repo(root: Path) -> Path:
    root.mkdir()
    _out(root, 'init', '-q')
    (root / 'schema' / 'ir').mkdir(parents=True)
    (root / 'schema' / 'a.toml').write_bytes(b'a = 1\n')
    (root / 'schema' / 'ir' / 'b.toml').write_bytes(b'b = 2\n')
    (root / 'README.md').write_bytes(b'free\n')
    _out(root, 'add', '-A')
    tree = _out(root, 'write-tree', '--prefix=schema/').strip()
    text = f'[frozen]\n"freeze.toml" = "self"\n"schema" = "{tree}"\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    return root


def test_the_pinned_tree_is_read_not_the_working_copy(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'r')
    (root / 'schema' / 'a.toml').write_bytes(b'a = 99\n')  # drift after the freeze: the pin still holds the old bytes
    assert frozen.pinned_files(root, 'schema') == {'schema/a.toml': b'a = 1\n', 'schema/ir/b.toml': b'b = 2\n'}
    assert frozen.pinned_files(root, 'schema/ir') == {'schema/ir/b.toml': b'b = 2\n'}


def test_the_freeze_file_itself_is_named_as_self_pinned(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'r')
    with pytest.raises(ValueError, match=r'freeze\.toml is freeze\.toml itself \(`= "self"`\)'):
        frozen.pinned_files(root, 'freeze.toml')


def test_a_path_under_no_frozen_row_is_refused_by_name(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'r')
    with pytest.raises(ValueError, match=r'README\.md is under no \[frozen\] object-id row of freeze\.toml'):
        frozen.pinned_files(root, 'README.md')
