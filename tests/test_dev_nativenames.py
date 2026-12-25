"""What a pyo3 crate registers, and the landing's refusal of a Python that asks it for more."""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import commit as _commit
from _forge_fake import run_git

from dev_lab.dev.mergecompiles import unimportable
from dev_lab.dev.mergedimports import unbound
from dev_lab.dev.nativenames import natives

BASE = 'integrate/main'
LIB = 'rust/pybind/src/lib.rs'
SOLVE = 'rust/pybind/src/solve_py.rs'
USER = 'src/pkg/user.py'

_LIB = """
mod solve_py;
// module.add_function(wrap_pyfunction!(commented, module)?)?;
#[pyo3::pyfunction]
#[pyo3(name = "spoken")]
fn spoken_py(value: f64) -> f64 { value }
#[pyclass(name = "Mesh")]
struct MeshPy {}
fn submodule<'py>(parent: &Bound<'py, PyModule>, name: &str) -> PyResult<Bound<'py, PyModule>> {
    let child = PyModule::new(parent.py(), name)?;
    parent.add_submodule(&child)?;
    Ok(child)
}
#[pymodule]
fn pkg_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let geometry = submodule(module, "geometry")?;
    geometry.add_function(wrap_pyfunction!(spoken_py, &geometry)?)?;
    geometry.add_class::<MeshPy>()?;
    geometry.add("VERSION", 3)?;
    solve_py::register(&submodule(module, "solve")?)?;
    module.add_function(wrap_pyfunction!(
        spoken_py,
        module
    )?)
}
"""
_SOLVE = """
#[pyfunction]
fn step(x: f64) -> f64 { x }
pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(step, module)?)
}
"""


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
    commit(root, SOLVE, _SOLVE)
    commit(root, LIB, _LIB)
    return root


def test_each_form_of_registering_is_read_under_the_name_python_sees(repo: Path) -> None:
    found = natives(repo, 'main')
    assert found.names == {
        'pkg_native': {'spoken'},
        'pkg_native.geometry': {'spoken', 'Mesh', 'VERSION'},
        'pkg_native.solve': {'step'},
    }
    assert not found.open_
    assert not found.unread


_MACRO = """
    macro_rules! bind_fns {
        ($m:expr, $($f:path),+ $(,)?) => { $( $m.add_function(wrap_pyfunction!($f, $m)?)?; )+ };
    }
    bind_fns!(
        &geometry,
        solve_py::folded,
        spoken_py,
    );
"""


def test_what_a_macro_of_the_crate_binds_is_read_and_an_unknown_macro_accuses_nobody(repo: Path) -> None:
    """2026-12-25: a crate bound 30 functions through one macro, and each was called missing."""
    place = '    geometry.add("VERSION", 3)?;\n'
    commit(repo, LIB, _LIB.replace(place, place + _MACRO))
    found = natives(repo, 'HEAD')
    assert found.names['pkg_native.geometry'] >= {'folded', 'spoken', 'VERSION'}
    assert (found.open_, found.unread) == (frozenset(), {})
    commit(repo, LIB, _LIB.replace(place, place + '    other::fill!(&geometry, a, b);\n'))
    found = natives(repo, 'HEAD')
    assert found.open_ == {'pkg_native.geometry'}
    assert ['fill!' in one for one in found.unread] == [True]


def test_a_tree_without_a_crate_has_no_native_module(tmp_path: Path) -> None:
    run_git(tmp_path, 'init', '-q', '-b', 'main')
    run_git(tmp_path, 'config', 'user.email', 't@t')
    run_git(tmp_path, 'config', 'user.name', 't')
    commit(tmp_path, 'src/pkg/__init__.py', '')
    assert natives(tmp_path, 'main').names == {}


@pytest.mark.parametrize(
    ('text', 'missing'),
    [
        ('from pkg_native.solve import stop\n', 'pkg_native.solve binds no stop'),
        ('import pkg_native.solve as s\ns.stop(1)\n', 'pkg_native.solve binds no stop'),
        ('from pkg_native import solve\nkept = cast("Any", solve)\nkept.stop(1)\n', 'pkg_native.solve binds no stop'),
        ('from pkg_native.weld import bead\n', 'no module pkg_native.weld'),
    ],
)
def test_a_name_the_rust_does_not_register_is_named_with_its_place(repo: Path, text: str, missing: str) -> None:
    commit(repo, USER, text)
    [(said, at)] = unbound(repo, 'main').items()
    assert said == missing
    assert at.startswith(f'{USER}:')


def test_what_is_registered_or_only_shares_the_word_is_no_finding(repo: Path) -> None:
    commit(repo, USER, 'from pkg_native import solve\nfrom pkg_native.geometry import Mesh, VERSION, spoken\n'
                       'solve.step(1)\nsolve.__doc__\ndef f(solve):\n    return solve.anything\n')  # fmt: skip
    assert unbound(repo, 'main') == {}


@pytest.mark.parametrize(
    'changed',
    [
        _SOLVE.replace('module.add_function(wrap_pyfunction!(step, module)?)', 'module.add_function(made(module)?)'),
        _SOLVE.replace('module.add_function(wrap_pyfunction!(step, module)?)', 'all_of!(module)'),
    ],
    ids=['an-add-in-another-form', 'nothing-read'],
)
def test_an_unknown_form_is_said_and_accuses_no_name(repo: Path, changed: str) -> None:
    commit(repo, SOLVE, changed)
    commit(repo, USER, 'from pkg_native.solve import step\n')
    [(said, at)] = unbound(repo, 'main').items()
    assert said.startswith('NOT judged: pkg_native.solve: ')
    assert at.startswith('rust/pybind/src/')


def test_a_lane_that_renames_in_rust_alone_is_refused(repo: Path) -> None:
    """PLANTED CONTROL: the trunk's own old fault is not the lane's; only what the merge adds is refused."""
    commit(repo, USER, 'from pkg_native.solve import step\nfrom pkg_native.geometry import gone\n')
    run_git(repo, 'update-ref', f'refs/remotes/origin/{BASE}', 'main')
    run_git(repo, 'checkout', '-q', '-b', 'lane')
    commit(repo, 'README.md', 'x\n')
    assert unimportable(repo, BASE, 'lane', fetch=lambda _root: None) == ''
    commit(repo, SOLVE, _SOLVE.replace('step', 'advance'))
    said = unimportable(repo, BASE, 'lane', fetch=lambda _root: None)
    assert 'pkg_native.solve binds no step' in said
    assert f'{USER}:1' in said
    assert 'more' not in said
