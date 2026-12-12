"""THE KERNEL REGISTRY OF AN ADOPTING REPO (dev_lab.dev.kernels; B66 P2, PROPOSED): declaration, refusal, scan."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dev_lab.dev import kernels

_FIXTURE = Path(__file__).resolve().parents[1] / 'rust' / 'crates' / 'kernel_scan' / 'tests' / 'fixtures' / 'ok'


def _repo(root: Path, table: str | None) -> Path:
    (root / 'pyproject.toml').write_text(f'[project]\nname = "x"\n{table or ""}', encoding='utf-8')
    return root


def test_a_declared_lean_root_is_read_with_the_default_out(tmp_path: Path) -> None:
    found = kernels.declared(_repo(tmp_path, '[tool.dev_lab.kernels]\nlean_root = "Lab"\n'))
    assert (found.lean_root, found.out) == ('Lab', (tmp_path / kernels.DEFAULT_OUT).resolve())
    found = kernels.declared(_repo(tmp_path, '[tool.dev_lab.kernels]\nlean_root = "Lab"\nout = "k.toml"\n'))
    assert found.out == (tmp_path / 'k.toml').resolve()


def test_a_missing_declaration_names_the_lines_to_add(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert kernels.main(['scan'], cwd=_repo(tmp_path, None)) == 1
    err = capsys.readouterr().err
    assert 'declares no Lean root' in err
    assert '[tool.dev_lab.kernels]\nlean_root = "<Root>"' in err


@pytest.mark.parametrize(
    'table',
    [
        '[tool.dev_lab.kernels]\nout = "k.toml"\n',
        '[tool.dev_lab.kernels]\nlean_root = ""\n',
        '[tool.dev_lab]\nkernels = 3\n',
        '[tool.dev_lab.kernels]\nlean_root = "Lab"\nout = 4\n',
    ],
)
def test_a_malformed_declaration_is_refused_by_name(tmp_path: Path, table: str) -> None:
    with pytest.raises(kernels.KernelsUndeclared, match='is malformed'):
        kernels.declared(_repo(tmp_path, table))


@pytest.mark.parametrize('out', ['../elsewhere.toml', 'output/../../x.toml'])
def test_an_out_outside_the_repo_is_refused(tmp_path: Path, out: str) -> None:
    repo = tmp_path / 'repo'
    repo.mkdir()
    with pytest.raises(kernels.KernelsUndeclared, match='outside the repo'):
        kernels.declared(_repo(repo, f'[tool.dev_lab.kernels]\nlean_root = "Lab"\nout = "{out}"\n'))


def test_an_absolute_out_is_refused(tmp_path: Path) -> None:
    repo = tmp_path / 'repo'
    repo.mkdir()
    target = (tmp_path / 'abs.toml').as_posix()
    with pytest.raises(kernels.KernelsUndeclared, match='outside the repo'):
        kernels.declared(_repo(repo, f'[tool.dev_lab.kernels]\nlean_root = "Lab"\nout = "{target}"\n'))


def test_a_usage_error_exits_2(tmp_path: Path) -> None:
    assert kernels.main([], cwd=tmp_path) == 2
    assert kernels.main(['scan', '--bogus', 'x'], cwd=tmp_path) == 2


def test_the_scan_runs_kernel_scan_through_the_cargo_box(tmp_path: Path) -> None:
    argv = kernels.scan_argv(kernels.Declaration(repo=tmp_path, lean_root='Lab', out=tmp_path / 'r.toml'))
    assert argv[1:5] == ['-m', 'dev_lab.dev.cargobox', '--', 'cargo']
    assert argv[-6:] == ['--repo', str(tmp_path), '--lean-root', 'Lab', '--out', str(tmp_path / 'r.toml')]


@pytest.mark.skipif(
    shutil.which('cargo') is None or not (kernels.DEV_LAB / 'rust' / 'Cargo.toml').is_file(),
    reason='kernel-scan cannot be built here: cargobox runs the PATH cargo, and this install needs the rust/ workspace',
)
def test_a_scan_of_the_fixture_repo_writes_its_registry(tmp_path: Path) -> None:
    repo = tmp_path / 'repo'
    shutil.copytree(_FIXTURE, repo)
    _repo(repo, '[tool.dev_lab.kernels]\nlean_root = "Lab"\n')
    assert kernels.main(['scan', '--repo', str(repo)]) == 0
    registry = (repo / kernels.DEFAULT_OUT).read_text(encoding='utf-8')
    assert '[kernel.' in registry
    assert 'Lab.' in registry
