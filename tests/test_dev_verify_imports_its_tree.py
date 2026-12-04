"""#1429: verify run in a worktree imported the MAIN checkout's ``src/`` falsely passed; it tests its own tree."""

from __future__ import annotations

from importlib.machinery import ModuleSpec
from pathlib import Path

import dev_lab
from dev_lab.dev._verify_tree import foreign_import_refusal


def _tree(tmp_path: Path, name: str = 'pkg') -> Path:
    root = tmp_path / 'tree'
    (root / 'src' / name).mkdir(parents=True)
    (root / 'src' / name / '__init__.py').write_text('', encoding='utf-8')
    return root


def _spec_at(path: Path) -> ModuleSpec:
    spec = ModuleSpec('pkg', None, origin=str(path / '__init__.py'))
    spec.submodule_search_locations = [str(path)]
    return spec


def test_a_package_resolved_to_another_checkout_is_refused_with_the_bootstrap_door(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    other = tmp_path / 'main' / 'src' / 'pkg'
    line = foreign_import_refusal(root, find=lambda _name: _spec_at(other))
    assert line is not None
    assert 'pkg' in line
    assert str(other) in line
    assert f'dev_lab.dev.dep --bootstrap {root}' in line


def test_a_package_resolved_inside_the_tree_is_admitted(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    assert foreign_import_refusal(root, find=lambda _name: _spec_at(root / 'src' / 'pkg')) is None


def test_a_package_not_importable_at_all_is_refused(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    line = foreign_import_refusal(root, find=lambda _name: None)
    assert line is not None
    assert '--bootstrap' in line


def test_a_tree_without_src_packages_is_admitted(tmp_path: Path) -> None:
    assert foreign_import_refusal(tmp_path, find=lambda _name: None) is None


def test_this_checkout_imports_its_own_tree() -> None:
    """The live probe: the interpreter running this test resolves dev_lab inside the tree under test."""
    root = Path(dev_lab.__file__).resolve().parents[2]
    assert foreign_import_refusal(root) is None
