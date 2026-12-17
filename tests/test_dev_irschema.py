"""The IR schema door (docs-src/dev/ir-schema.md): generate, check, migrate, consumers and the --changed reach."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import _ir_fixture_repo
import lab_commons.launch as _door
import pytest

from dev_lab import pytest_family
from dev_lab.dev.ircheck import load
from dev_lab.dev.irmigrate import migrate
from dev_lab.dev.irschema import changed_reach, main, stale_refusal

GIT = shutil.which('git') or 'git'
CONSUMER = 'from sample_pkg._ir_samples import Sample\n'
MIGRATIONS = """
def _to_1(name, value):
    if name == 'widgets.Widget':
        value = dict(value)
        value['mass'] = value.pop('weight')
    return value


MIGRATIONS = {0: _to_1}
"""


def _git(root: Path, *args: str) -> None:
    _door.run([GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8', timeout=60)


def _purge() -> None:
    for name in [n for n in sys.modules if n == 'sample_pkg' or n.startswith('sample_pkg.')]:
        del sys.modules[name]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = _ir_fixture_repo.build(tmp_path / 'repo')
    package = root / 'src' / 'sample_pkg'
    package.mkdir(parents=True)
    (package / '__init__.py').write_text('', encoding='utf-8')
    (package / 'ir_migrations.py').write_text(MIGRATIONS, encoding='utf-8')
    (package / 'uses_sample.py').write_text(CONSUMER, encoding='utf-8')
    (package / 'uses_nothing.py').write_text('VALUE = 1\n', encoding='utf-8')
    (root / '.gitignore').write_text('/src/sample_pkg/_ir_*.py\n', encoding='utf-8')
    _git(root, 'init', '-q')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'base')
    monkeypatch.syspath_prepend(str(root / 'src'))
    _purge()
    yield root
    _purge()


def _edit(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text(encoding='utf-8')
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding='utf-8')


def test_check_refuses_a_missing_generated_file_by_name_until_generate_runs(repo: Path) -> None:
    refused = stale_refusal(repo)
    assert refused is not None
    assert '_ir_widgets.py is missing -- python -m dev_lab.dev.irschema generate' in refused
    assert main(['--root', str(repo), 'check']) == 1
    assert main(['--root', str(repo), 'generate']) == 0
    assert stale_refusal(repo) is None
    _edit(repo, 'ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "x"')
    assert 'predates its schema' in stale_refusal(repo)


def test_check_refuses_a_generated_dir_the_root_gitignore_does_not_ignore(repo: Path) -> None:
    assert main(['--root', str(repo), 'generate']) == 0
    assert stale_refusal(repo) is None, 'silent with the root ignore row'
    (repo / '.gitignore').write_text('', encoding='utf-8')
    refused = stale_refusal(repo)
    assert refused is not None
    assert "IR-GENERATED-NOT-IGNORED: src/sample_pkg/_ir_*.py is not git-ignored -- add '/src/sample_pkg/'" in refused


def test_check_refuses_a_failing_check_ignore_inside_a_repository(repo: Path) -> None:
    assert main(['--root', str(repo), 'generate']) == 0
    (repo / '.git' / 'HEAD').write_text('garbage\n', encoding='utf-8')
    refused = stale_refusal(repo)
    assert refused is not None
    assert 'IR-GENERATED-NOT-IGNORED: git check-ignore failed in' in refused


def test_generate_and_check_never_ask_for_a_version_edit(repo: Path) -> None:
    """D220: the landing derives the version, so an unbumped MAJOR change generates and checks clean."""
    _edit(repo, 'ir/widgets.toml', '[record.Widget.field.mass]\ntype = "float"\nquantity = "mass"\n', '')
    assert main(['--root', str(repo), 'generate']) == 0
    assert stale_refusal(repo) is None


def test_a_repo_without_an_ir_is_silent(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    assert stale_refusal(tmp_path) is None
    assert changed_reach(tmp_path, ['pyproject.toml']) == ['pyproject.toml']


def test_migrate_chains_the_registered_steps_and_rewrites_at_the_current_version(repo: Path) -> None:
    assert main(['--root', str(repo), 'generate']) == 0
    stored = repo / 'w.json'
    value = {'ambient_pressure': 1.0, 'finish': 'raw', 'id': 'w-1', 'seal_pressure': 2.0, 'weight': 0.5}
    stored.write_text(json.dumps({'record': 'widgets.Widget', 'schema_version': '0.3.0', 'value': value}), 'utf-8')
    assert main(['--root', str(repo), 'migrate', str(stored)]) == 0
    rewritten = json.loads(stored.read_bytes())
    assert rewritten['schema_version'] == '1.0.0'
    assert rewritten['value']['mass'] == 0.5
    widgets = importlib.import_module('sample_pkg._ir_widgets')
    assert widgets.Widget.load(stored).mass == 0.5


def test_migrate_refuses_a_missing_step_by_name(repo: Path) -> None:
    assert main(['--root', str(repo), 'generate']) == 0
    (repo / 'ir' / 'VERSION').write_text('2.0.0', encoding='utf-8')
    assert main(['--root', str(repo), 'generate']) == 0
    stored = repo / 'w.json'
    stored.write_text(json.dumps({'record': 'widgets.Widget', 'schema_version': '1.0.0', 'value': {}}), 'utf-8')
    refused = migrate(load(repo), stored)
    assert refused.startswith('IR-NO-MIGRATION')
    assert 'add MIGRATIONS[1] to sample_pkg.ir_migrations' in refused


def test_a_minor_change_reaches_only_the_consumers_of_its_records(repo: Path) -> None:
    _edit(
        repo,
        'ir/samples.toml',
        '[record.Batch]',
        '[record.Sample.field.note]\ntype = "str"\noptional = true\n\n[record.Batch]',
    )
    reach = changed_reach(repo, ['ir/samples.toml', 'ir/VERSION'])
    assert reach == ['ir/samples.toml', 'src/sample_pkg/uses_sample.py']


def test_a_major_change_reaches_everything(repo: Path) -> None:
    _edit(repo, 'ir/samples.toml', 'shape = ["n", 3]', 'shape = ["n", 2]')
    assert 'pyproject.toml' in changed_reach(repo, ['ir/samples.toml'])


def test_a_patch_change_reaches_nothing_of_its_own(repo: Path) -> None:
    _edit(repo, 'ir/samples.toml', 'doc = "A measured trace taken from one widget."', 'doc = "A trace."')
    assert changed_reach(repo, ['ir/samples.toml', 'ir/VERSION']) == ['ir/samples.toml']


def _collection_starts(root: Path) -> None:
    """Pytest's first step in *root* (a fresh run tree): the family plugin, before any conftest imports a package."""
    pytest_family.pytest_load_initial_conftests(early_config=cast('pytest.Config', SimpleNamespace(rootpath=root)))


def test_a_fresh_tree_writes_its_ir_before_collection_imports_it(repo: Path) -> None:
    """The serve host's run tree is a fresh checkout: its git-ignored IR was absent, so collection died.

    Measured 2026-12-17: pytest exit 4, ``No module named '<pkg>.generated'``, though its environment built fine.
    """
    assert stale_refusal(repo) is not None, 'PLANTED CONTROL: the fresh tree has no generated IR'
    _collection_starts(repo)
    assert stale_refusal(repo) is None


def test_planted_a_tree_declaring_no_ir_writes_nothing_at_collection(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "plain"\n', encoding='utf-8')
    _collection_starts(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ['pyproject.toml']


def test_a_malformed_ir_stops_collection_naming_its_door(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.ir_schema]\nmodules = {}\n', encoding='utf-8')
    with pytest.raises(pytest.UsageError, match=r'IR-NO-BOUNDARY.*-m dev_lab\.dev\.irschema --root'):
        _collection_starts(tmp_path)


def _files(root: Path) -> dict[str, tuple[int, bytes]]:
    """Every file of *root* outside ``.git``, tracked and generated alike: ``{relative: (mtime ns, bytes)}``."""
    return {
        path.relative_to(root).as_posix(): (path.stat().st_mtime_ns, path.read_bytes())
        for path in root.rglob('*')
        if path.is_file() and '.git' not in path.relative_to(root).parts
    }


def _session(root: Path) -> None:
    """A real pytest session in *root*: the installed family plugin loads, collection runs, nothing is cached."""
    _door.run(
        [sys.executable, '-m', 'pytest', '--collect-only', '-q', '-p', 'no:cacheprovider', '--rootdir', str(root)],
        cwd=root, check=False, capture_output=True, text=True, encoding='utf-8', timeout=120,
        env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
    )  # fmt: skip


def test_a_pytest_session_over_a_current_ir_modifies_nothing(repo: Path) -> None:
    assert main(['--root', str(repo), 'generate']) == 0
    before = _files(repo)
    _session(repo)
    assert _files(repo) == before


def test_a_pytest_session_over_a_stale_ir_touches_only_the_generated_package(repo: Path) -> None:
    assert main(['--root', str(repo), 'generate']) == 0
    _edit(repo, 'ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "x"')
    before = _files(repo)
    _session(repo)
    after = _files(repo)
    moved = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    assert moved, 'PLANTED CONTROL: the stale IR was rewritten'
    assert all(path.startswith('src/sample_pkg/_ir_') for path in moved), moved
    assert stale_refusal(repo) is None
