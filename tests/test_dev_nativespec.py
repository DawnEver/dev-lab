"""The cluster's native spec is DERIVED from the repo's declared editable native (user ruling D196 A).

Planted on a real git repo: the spec read at a commit names the cargo workspace as its inputs and the buildidentity
doors as its stamp and check; a repo with no native prints ``{}``; two natives refuse naming the door.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import nativespec

_GIT = shutil.which('git') or 'git'
MATURIN = '[build-system]\nbuild-backend = "maturin"\n'
PYPROJECT = '[project]\nname = "app"\n[tool.uv.sources]\nnative = { path = "rust/pybind/native", editable = true }\n'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / 'repo'
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding='utf-8')
    _git(root, 'init', '-q')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'one')
    return root


NATIVE = {
    'pyproject.toml': PYPROJECT,
    'rust/Cargo.toml': '[workspace]\nmembers = ["pybind/native"]\n',
    'rust/Cargo.lock': 'version = 4\n',
    'rust/pybind/native/Cargo.toml': '[package]\nname = "native"\n',
    'rust/pybind/native/pyproject.toml': MATURIN,
}


def test_the_spec_at_a_commit_is_the_workspace_and_the_buildidentity_doors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, NATIVE)
    sha = _git(root, 'rev-parse', 'HEAD')
    (root / 'pyproject.toml').write_text('[project]\nname = "app"\n', encoding='utf-8')  # the commit is read, not this
    monkeypatch.chdir(root)
    assert nativespec.main(['--at', sha]) == 0
    spec = json.loads(capsys.readouterr().out)
    assert spec['package'] == 'native'
    assert spec['inputs'] == ['rust'], 'the whole cargo workspace, Cargo.lock included'
    assert '--target "$LAB_CI_NATIVE" ./rust/pybind/native' in spec['build']
    assert '--stamp-target' in spec['stamp']
    assert '--check-target' in spec['check']
    assert nativespec.main([]) == 0, 'PLANTED CONTROL: the edited working tree declares no native'
    assert json.loads(capsys.readouterr().out) == {}


def test_a_crate_outside_a_workspace_is_its_own_input() -> None:
    files = {
        'pyproject.toml': PYPROJECT,
        'rust/pybind/native/Cargo.toml': '[package]\nname = "native"\n',
        'rust/pybind/native/pyproject.toml': MATURIN,
    }
    spec = nativespec.native_spec(files.get)
    assert spec['inputs'] == ['rust/pybind/native']


def test_a_pure_python_repo_has_no_spec() -> None:
    files = {'pyproject.toml': PYPROJECT}
    assert nativespec.native_spec(files.get) == {}
    assert nativespec.native_spec(lambda _p: None) == {}


def test_a_python_root_over_a_cargo_workspace_has_no_spec() -> None:
    """A hatchling root whose workspace builds a standalone binary declares no native; maturin's own crate does."""
    files = {
        'pyproject.toml': '[project]\nname = "app"\n[build-system]\nbuild-backend = "hatchling.build"\n',
        'Cargo.toml': '[workspace]\nmembers = ["rust/gate"]\n',
        'rust/gate/Cargo.toml': '[package]\nname = "gate"\n',
    }
    assert nativespec.native_spec(files.get) == {}
    files['pyproject.toml'] += '[tool.uv.sources]\nnative = { path = "rust/pybind/native", editable = true }\n'
    files['rust/pybind/native/Cargo.toml'] = '[package]\nname = "native"\n'
    files['rust/pybind/native/pyproject.toml'] = MATURIN
    spec = nativespec.native_spec(files.get)
    assert (spec['package'], spec['inputs']) == ('native', ['.']), 'PLANTED CONTROL: the maturin source is the native'


def test_two_natives_refuse_naming_the_door() -> None:
    files = {
        **NATIVE,
        'pyproject.toml': PYPROJECT + 'other = { path = "rust/pybind/other", editable = true }\n',
        'rust/pybind/other/Cargo.toml': '[package]\nname = "other"\n',
        'rust/pybind/other/pyproject.toml': MATURIN,
    }
    with pytest.raises(nativespec.NotDerivable, match=r'Door: declare \[tool.lab_commons.hpc\] native'):
        nativespec.native_spec(files.get)
