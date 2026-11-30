"""VENVS AND BUILD TREES LIVE WHERE THE MACHINE DECLARES (v1 #1 64948, 65080): planted roots, real links."""

from __future__ import annotations

from pathlib import Path

from lab_commons import storage as _storage

from dev_lab.dev import venvplace
from dev_lab.dev.venvpointer import HOME, POINTER, is_link, named


def _declared(tmp_path: Path, **roots: str) -> _storage.Storage:
    bound = {kind: str(tmp_path / 'bound' / where) for kind, where in roots.items()}
    return _storage.declared({'storage': {'roots': bound}}, {})


def _tree(tmp_path: Path) -> Path:
    tree = tmp_path / 'wt'
    tree.mkdir()
    return tree


def test_an_unbound_machine_places_nothing(tmp_path: Path) -> None:
    tree, declared = _tree(tmp_path), _declared(tmp_path)
    assert venvplace.home(tree, declared=declared) is None
    assert venvplace.cargo_env(tree, declared=declared) == {}
    assert venvplace.place(tree, declared=declared) is None
    assert not (tree / HOME).exists()


def test_a_bound_venvs_root_takes_the_checkout_environments_home(tmp_path: Path) -> None:
    tree, declared = _tree(tmp_path), _declared(tmp_path, venvs='venvs', build='build')
    line = venvplace.place(tree, declared=declared)
    assert line is not None
    assert line.startswith('placed')
    target = venvplace.home(tree, declared=declared)
    assert target is not None
    assert is_link(tree / HOME)
    assert (tree / HOME).resolve() == target.resolve()
    assert venvplace.place(tree, declared=declared) is None  # placed once
    assert venvplace.cargo_env(tree, declared=declared) == {
        'CARGO_TARGET_DIR': str(tmp_path / 'bound' / 'build' / 'wt')
    }


def test_an_in_tree_venvs_is_named_and_moved_by_the_door(tmp_path: Path) -> None:
    tree, declared = _tree(tmp_path), _declared(tmp_path, venvs='venvs')
    env = tree / HOME / 'one'
    env.mkdir(parents=True)
    venvplace._link(tree / POINTER, env)
    why = venvplace.place(tree, declared=declared)
    assert why is not None
    assert '--move' in why
    assert any('--move' in line for line in venvplace.report(tree, uv_cache=None, declared=declared))
    said = venvplace.move(tree, declared=declared)
    assert said.startswith('moved')
    target = venvplace.home(tree, declared=declared)
    assert target is not None
    assert (target / 'one').is_dir()
    assert named(tree) is not None
    assert (tree / POINTER).resolve() == (target / 'one').resolve()


def test_the_host_cuda_declaration_picks_the_need_a_sync_carries() -> None:
    """v1 #13 65176: the torch build is a machine fact -- declared, never probed; undeclared is a CPU host."""
    from dev_lab.dev.devdeclared import host_needs  # noqa: PLC0415 -- this one test's subject

    assert host_needs({'devhost': {'cuda': True}}) == ('host-cuda',)
    assert host_needs({'devhost': {'cuda': False}}) == ('host-cpu',)
    assert host_needs({}) == ('host-cpu',)
