"""The landing refuses a merged tree whose own imports name nothing (:mod:`dev_lab.dev.mergedimports`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import commit as _commit
from _forge_fake import run_git

from dev_lab.dev.mergecompiles import unimportable
from dev_lab.dev.mergedimports import unbound

BASE = 'integrate/main'
LADDER = 'src/pkg/ladder.py'
READER = 'src/pkg/reader.py'


def commit(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    _commit(root, name, text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    run_git(root, 'init', '-q', '-b', 'main')
    run_git(root, 'config', 'user.email', 't@t')
    run_git(root, 'config', 'user.name', 't')
    commit(root, 'src/pkg/__init__.py', '')
    commit(root, LADDER, 'def old(): ...\n')
    return root


@pytest.fixture
def crossed(repo: Path) -> Path:
    """The trunk drops ``old``; the lane, cut before, newly imports it: each imports, the clean merge does not."""
    run_git(repo, 'checkout', '-q', '-b', 'lane')
    commit(repo, READER, 'from pkg.ladder import old\n')
    run_git(repo, 'checkout', '-q', 'main')
    commit(repo, LADDER, 'def new(): ...\n')
    run_git(repo, 'update-ref', f'refs/remotes/origin/{BASE}', 'main')
    return repo


def _problem(root: Path, head: str) -> str:
    return unimportable(root, BASE, head, fetch=lambda _root: None)


def test_a_clean_merge_whose_import_names_nothing_is_refused_by_place(crossed: Path) -> None:
    """PLANTED CONTROL: the same head lands once it imports the new name."""
    assert unbound(crossed, 'lane') == {} == unbound(crossed, 'main')
    said = _problem(crossed, 'lane')
    assert 'pkg.ladder binds no old' in said
    assert f'{READER}:1' in said
    run_git(crossed, 'checkout', '-q', 'lane')
    commit(crossed, READER, 'from pkg.ladder import new\n')
    assert _problem(crossed, 'lane') == ''


def test_what_the_base_lacks_already_holds_no_other_landing_and_its_repair_lands(crossed: Path) -> None:
    run_git(crossed, 'merge', '-q', '--no-edit', 'lane')
    run_git(crossed, 'update-ref', f'refs/remotes/origin/{BASE}', 'main')
    assert list(unbound(crossed, 'main')) == ['pkg.ladder binds no old']
    run_git(crossed, 'checkout', '-q', '-b', 'other')
    commit(crossed, 'src/pkg/other.py', 'import pkg.ladder\n')
    assert _problem(crossed, 'other') == ''
    commit(crossed, 'src/pkg/worse.py', 'import pkg.gone\n')
    assert 'no module pkg.gone' in _problem(crossed, 'other')


def test_a_merge_of_tests_alone_is_read_though_no_rust_build_reads_it(crossed: Path) -> None:
    run_git(crossed, 'checkout', '-q', '-b', 'tests-only', 'main')
    commit(crossed, 'tests/unit/test_a.py', 'from pkg.ladder import old\n')
    assert 'pkg.ladder binds no old' in _problem(crossed, 'tests-only')


@pytest.mark.parametrize(
    'source',
    [
        'from pkg.ladder import gone\n',
        'from .ladder import gone\n',
        'from . import gone\n',
        'import pkg.gone\n',
        'from pkg.gone import x\n',
        'def f():\n    from pkg.ladder import gone\n',
        'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg.ladder import gone\n',
        'try:\n    from pkg.ladder import gone\nfinally:\n    pass\n',
        'def broken(:\n',
        '__all__ = ["gone"]\n',
        '__all__: list[str] = []\n__all__ += ("gone",)\n',
    ],
)
def test_each_form_of_a_missing_import_is_named(repo: Path, source: str) -> None:
    commit(repo, READER, source)
    (at,) = unbound(repo, 'HEAD').values()
    assert at.startswith(f'{READER}:')


TYPED = 'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from os import path as gone\n'


@pytest.mark.parametrize('reader', ['from pkg.ladder import gone\n', 'def f():\n    from pkg.ladder import gone\n'])
def test_a_name_bound_for_the_type_checker_is_not_there_when_an_import_runs(repo: Path, reader: str) -> None:
    """2026-12-24: 103 modules of a merged tree did not load; each side imported, and every name was "bound"."""
    commit(repo, LADDER, TYPED)
    commit(repo, READER, reader)
    assert list(unbound(repo, 'HEAD')) == ['pkg.ladder binds gone for the type checker only']


@pytest.mark.parametrize(
    ('ladder', 'reader'),
    [
        ('type gone = int\n', 'from pkg.ladder import gone\n'),
        ('if True:\n    gone = 1\n', 'from pkg.ladder import gone\n'),
        ('(a, *gone), b = (1, 2), 3\n', 'from pkg.ladder import gone\n'),
        ('with open("x") as gone: ...\n', 'from pkg.ladder import gone\n'),
        ('def f():\n    global gone\n    gone = 1\n', 'from pkg.ladder import gone\n'),
        ('from os import path as gone\n', 'from pkg.ladder import gone\n'),
        ('from os import *\n', 'from pkg.ladder import gone\n'),
        ('def __getattr__(name): ...\n', 'from pkg.ladder import gone\n'),
        (TYPED, 'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg.ladder import gone\n'),
        (f'{TYPED}else:\n    gone = None\n', 'from pkg.ladder import gone\n'),
        (f'{TYPED}def __getattr__(name): ...\n', 'from pkg.ladder import gone\n'),
        ('globals()["gone"] = 1\n', 'from pkg.ladder import gone\n'),
        ('', 'try:\n    from pkg.ladder import gone\nexcept ImportError:\n    gone = None\n'),
        ('', 'from . import ladder\nfrom pkg import ladder\nimport pkg.ladder as other\n'),
        ('', 'from other_package import gone\nimport numpy.gone\n'),
        ('type gone = int\n__all__ = ["gone"]\n', '__all__ = ["kept"] + ["also"]\nkept, also = 1, 2\n'),
        ('from os import *\n__all__ = ["path"]\n', ''),
    ],
)
def test_what_is_bound_or_cannot_be_known_is_not_named(repo: Path, ladder: str, reader: str) -> None:
    commit(repo, LADDER, f'{ladder}\n')
    commit(repo, READER, reader)
    assert unbound(repo, 'HEAD') == {}


def test_a_module_the_ignore_rules_leave_to_the_build_is_not_named(repo: Path) -> None:
    commit(repo, READER, 'from pkg.generated.types import Row\nfrom pkg.generated import types\n')
    assert unbound(repo, 'HEAD')
    commit(repo, '.gitignore', 'src/pkg/generated/\n')
    assert unbound(repo, 'HEAD') == {}
