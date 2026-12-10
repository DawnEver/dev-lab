"""SYNC-OWNS-ITS-ENV: a sync or relock runs only under the target checkout's own interpreter.

2026-11-17: ``forge sync`` in a checkout with no venv ran ``uv sync --project <it> --python <the invoker>``, and the
invoker was another checkout's venv. Every uv run here is a fake runner; no real environment is synced.
"""

import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_lab.dev import _dep_project, _dep_python, dep, walls
from dev_lab.dev._dep_project import own_interpreter as real_own_interpreter


@pytest.fixture(autouse=True)
def _the_real_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo conftest's stand-in: these tests measure the refusal itself."""
    monkeypatch.setattr(_dep_project, 'own_interpreter', real_own_interpreter)


def _project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'pyproject.toml').write_text('[project]\nname="empty"\nversion="0"\n', encoding='utf-8')
    return root


def _foreign(tmp_path: Path) -> Path:
    python = tmp_path / 'other' / '.venv' / 'Scripts' / 'python.exe'
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text('foreign', encoding='utf-8')
    return python


def _tree(top: Path) -> list[Path]:
    return sorted(path.relative_to(top) for path in top.rglob('*'))


@pytest.mark.parametrize('argv', [['--sync'], ['--lock-upgrade']])
def test_a_foreign_interpreter_is_refused_by_name_and_the_foreign_env_is_untouched(
    tmp_path, monkeypatch, capsys, argv
) -> None:
    root = _project(tmp_path / 'config')
    foreign = _foreign(tmp_path)
    before = _tree(foreign.parents[1])
    monkeypatch.setattr(sys, 'executable', str(foreign))
    calls: list[tuple[str, ...]] = []

    def run(command, **_kwargs: object) -> SimpleNamespace:
        calls.append(tuple(command))
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    assert dep.main(argv, cwd=root, run=run) == 1
    said = capsys.readouterr().out
    assert 'SYNC-OWNS-ITS-ENV:' in said
    assert str(foreign) in said
    assert str(root) in said
    assert f'\n{foreign} -m dev_lab.dev.dep --bootstrap {root}' in said, 'the door stands on its own line'
    assert not [call for call in calls if call[1:2] in {('sync',), ('lock',)}], 'nothing synced or relocked'
    assert _tree(foreign.parents[1]) == before
    assert foreign.read_text(encoding='utf-8') == 'foreign'


def test_the_lock_upgrade_command_refuses_a_foreign_interpreter(tmp_path) -> None:
    root = _project(tmp_path / 'config')
    with pytest.raises(_dep_project.ForeignEnvRefused, match='SYNC-OWNS-ITS-ENV'):
        _dep_project.lock_upgrade_command(root, str(_foreign(tmp_path)), '0.0.0')


def test_a_source_only_relock_resolves_without_bootstrapping_an_environment(tmp_path, monkeypatch) -> None:
    root = _project(tmp_path / 'config')
    foreign = _foreign(tmp_path)
    before = _tree(foreign.parents[1])
    monkeypatch.setattr(sys, 'executable', str(foreign))
    monkeypatch.setattr(_dep_project, 'installed_uv_version', lambda _uv: _dep_project.uv_version())
    calls: list[tuple[str, ...]] = []

    def run(command, **_kwargs: object) -> SimpleNamespace:
        calls.append(tuple(command))
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    assert dep.main(['--lock-upgrade', '--upgrade-package', 'dev-lab', '--lock-only'], cwd=root, run=run) == 0
    (lock,) = [call for call in calls if call[1:2] == ('lock',)]
    assert lock[lock.index('--python') + 1] == str(foreign)
    assert not [call for call in calls if call[1:2] == ('sync',)]
    assert not (root / '.venv').exists()
    assert _tree(foreign.parents[1]) == before


def test_the_checkouts_own_interpreter_proceeds(tmp_path, monkeypatch) -> None:
    root = _project(tmp_path / 'config')
    own = root / '.venvs' / 'abc' / 'Scripts' / 'python.exe'
    own.parent.mkdir(parents=True)
    own.write_text('', encoding='utf-8')
    monkeypatch.setattr(sys, 'executable', str(_foreign(tmp_path)))
    assert _dep_project.own_interpreter(root, str(own)) == str(own)
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    command = _dep_project.uv_command(root, str(own), (), frozen=True)
    assert command[command.index('--python') + 1] == str(own)


def test_only_a_frozen_bootstrap_builds_under_the_invoking_interpreter(tmp_path, monkeypatch) -> None:
    root = _project(tmp_path / 'config')
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    missing = str(root / '.venv' / 'Scripts' / 'python.exe')
    command = _dep_project.uv_command(root, missing, (), frozen=True)
    assert command[command.index('--python') + 1] == sys.executable
    with pytest.raises(_dep_project.ForeignEnvRefused):
        _dep_project.uv_command(root, missing, (), frozen=False)


def test_a_bootstrap_the_caller_cannot_serve_builds_under_the_installed_fitting_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MEASURED 2026-11-30 (v1 #442): a 3.13.15 caller bootstrapped a ``==3.14.*`` target under itself."""
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text(
        '[project]\nname="empty"\nversion="0"\nrequires-python = ">=99.0"\n', encoding='utf-8'
    )
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    monkeypatch.setattr(_dep_python, 'installed_python', lambda _uv, _spec: '/py/99/python')
    missing = str(root / '.venv' / 'Scripts' / 'python.exe')
    command = _dep_project.uv_command(root, missing, (), frozen=True)
    assert command[command.index('--python') + 1] == '/py/99/python'


def test_a_bootstrap_with_no_fitting_interpreter_installed_refuses_naming_both_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = "==3.14.*"\n', encoding='utf-8')
    monkeypatch.setattr(_dep_python, 'installed_python', lambda _uv, _spec: '')
    with pytest.raises(_dep_python.NoFittingPythonRefused) as refused:
        _dep_python.bootstrap_python(root, running=(3, 13, 15), uv='uv')
    said = str(refused.value)
    assert '3.13.15' in said
    assert '==3.14.*' in said
    assert 'python install' in said


@pytest.mark.parametrize(
    ('running', 'spec', 'caller'),
    [
        ((3, 12, 9), '>=3.13', False),
        ((3, 13, 1), '>=3.13', True),
        ((3, 13, 1), '>=3.12,<3.13', False),
        ((3, 12, 9), '==3.12.*', True),
        ((3, 12, 9), '~=3.11', True),
        ((3, 12, 9), '~=3.13.0', False),
        ((3, 12, 9), '>=3.12; nonsense', False),
    ],
)
def test_a_fitting_caller_builds_and_any_other_names_the_installed_fit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, running: tuple[int, ...], spec: str, *, caller: bool
) -> None:
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text(f'[project]\nname="e"\nrequires-python = "{spec}"\n', encoding='utf-8')
    monkeypatch.setattr(_dep_python, 'installed_python', lambda _uv, _spec: '/py/fit/python')
    chosen = _dep_python.bootstrap_python(root, running=running, uv='uv')
    assert chosen == (sys.executable if caller else '/py/fit/python')


def _own_env(root: Path, cfg: str) -> Path:
    """An own environment of *root* whose ``pyvenv.cfg`` says *cfg* (empty: no cfg at all)."""
    python = root / '.venvs' / 'abc' / 'Scripts' / 'python.exe'
    python.parent.mkdir(parents=True)
    python.write_text('', encoding='utf-8')
    if cfg:
        (python.parents[1] / 'pyvenv.cfg').write_text(f'home = /x\n{cfg}\n', encoding='utf-8')
    return python


@pytest.mark.parametrize(
    ('cfg', 'version'),
    [
        ('version_info = 3.15', (3, 15)),
        ('version = 3.14.10', (3, 14, 10)),
        ('implementation = CPython', None),
        ('', None),
    ],
)
def test_an_environments_python_is_read_from_its_pyvenv_cfg(tmp_path, cfg, version) -> None:
    assert _dep_python.env_version(str(_own_env(tmp_path, cfg))) == version


def test_a_bootstrap_rebuilds_an_environment_its_requires_python_refuses(tmp_path, monkeypatch) -> None:
    """2026-11-27: every family venv ran 3.15 when the family moved to 3.14, and a bootstrap reused it, failing."""
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = ">=99.0"\n', encoding='utf-8')
    unfit = str(_own_env(root, 'version_info = 3.15'))
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    monkeypatch.setattr(_dep_python, 'installed_python', lambda _uv, _spec: '/py/99/python')
    command = _dep_project.uv_command(root, unfit, (), frozen=True)
    assert command[command.index('--python') + 1] == '/py/99/python'


def test_a_sync_or_relock_under_an_unfit_environment_is_refused_naming_the_bootstrap(tmp_path) -> None:
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = ">=99.0"\n', encoding='utf-8')
    unfit = str(_own_env(root, 'version_info = 3.15'))
    with pytest.raises(_dep_project.UnfitEnvRefused, match=r'runs Python 3\.15') as refused:
        _dep_project.own_interpreter(root, unfit)
    assert f'\n{sys.executable} -m dev_lab.dev.dep --bootstrap {root}' in str(refused.value), 'the door, own line'
    with pytest.raises(_dep_project.UnfitEnvRefused):
        _dep_project.lock_upgrade_command(root, unfit, '0.0.0')


def test_a_fitting_environment_is_its_own_interpreter(tmp_path) -> None:
    """Planted control: the same environment under a requirement it meets proceeds."""
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = ">=3.15,<3.16"\n', encoding='utf-8')
    fit = str(_own_env(root, 'version_info = 3.15'))
    assert _dep_project.own_interpreter(root, fit) == fit


def _uv_answers(code: int, said: str, calls: list[tuple[str, ...]]) -> Callable[..., SimpleNamespace]:
    def run(command, **_kwargs: object) -> SimpleNamespace:
        calls.append(tuple(command))
        return SimpleNamespace(returncode=code, stdout=said, stderr='')

    return run


def test_a_missing_interpreter_is_fetched_through_the_network_door(tmp_path, monkeypatch) -> None:
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = ">=99.0"\n', encoding='utf-8')
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    monkeypatch.setattr(_dep_python, 'installed_python', lambda _uv, _spec: '')
    calls: list[tuple[str, ...]] = []
    assert _dep_python.fetch_python(root, run=_uv_answers(0, '', calls), environment=None) == ''
    assert calls == [('uv', 'python', 'install', '>=99.0')]


def test_a_failed_fetch_refuses_naming_the_spec_and_the_network_door(tmp_path, monkeypatch) -> None:
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = ">=99.0"\n', encoding='utf-8')
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    monkeypatch.setattr(_dep_python, 'installed_python', lambda _uv, _spec: '')
    run = _uv_answers(2, 'error: No interpreter found for Python >=99.0', [])
    said = _dep_python.fetch_python(root, run=run, environment=None)
    assert '>=99.0' in said
    assert f'{sys.executable} -m dev_lab.dev.netverb -- uv python install ">=99.0"' in said


def test_a_host_holding_a_fitting_interpreter_fetches_nothing(tmp_path, monkeypatch) -> None:
    """Planted control: the fetch is not a step every bootstrap pays."""
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = ">=3.0"\n', encoding='utf-8')
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    monkeypatch.setattr(_dep_python, 'installed_python', lambda _uv, _spec: '/py/fit/python')
    calls: list[tuple[str, ...]] = []
    assert _dep_python.fetch_python(root, run=_uv_answers(0, '', calls), environment=None) == ''
    assert calls == []


@pytest.mark.parametrize(('cfg', 'reused'), [('version_info = 3.12.12', False), ('version_info = 3.14.10', True)])
def test_a_bootstrap_builds_on_requires_python_and_reuses_only_a_matching_env(
    tmp_path, monkeypatch, cfg, *, reused
) -> None:
    """dev-lab #1093: a 3.12 env under ``==3.14.*`` is rebuilt on a fitting Python; a 3.14 env is reused."""
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = "==3.14.*"\n', encoding='utf-8')
    env = str(_own_env(root, cfg))
    monkeypatch.setattr(_dep_project.shutil, 'which', lambda _name: 'uv')
    command = _dep_project.uv_command(root, env, (), frozen=True)
    built_on = command[command.index('--python') + 1]
    assert built_on == (env if reused else _dep_python.bootstrap_python(root))
    assert built_on != env or reused, 'the 3.12 interpreter is never handed to uv'


def test_a_failed_sync_on_an_unfit_python_names_the_fresh_bootstrap_door(tmp_path, capsys) -> None:
    """#1253: `uv sync` failed as incompatible with requires-python, and the report named no door."""
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = "==99.*"\n', encoding='utf-8')
    unfit = str(_own_env(root, 'version_info = 3.13.9'))
    command = ['uv', 'sync', '--project', str(root), '--python', unfit, '--frozen']
    _dep_python.name_an_unfit_python(command, root, failed=True)
    said = capsys.readouterr().out
    assert 'ENV-FITS-ITS-PROJECT' in said, said
    assert '3.13.9' in said, said
    assert '==99.*' in said, said
    assert '-m dev_lab.dev.dep --bootstrap' in said, 'the door: a new environment on a fitting interpreter'
    assert 'uv python install' in said, 'and how to get a fitting interpreter where none is installed'


def test_a_failed_sync_on_a_fitting_python_names_no_python_door(tmp_path, capsys) -> None:
    """Planted control: a sync that failed for another reason is not blamed on its interpreter."""
    root = _project(tmp_path / 'config')
    (root / 'pyproject.toml').write_text('[project]\nname="e"\nrequires-python = ">=3.13"\n', encoding='utf-8')
    fit = str(_own_env(root, 'version_info = 3.13.9'))
    _dep_python.name_an_unfit_python(['uv', 'sync', '--python', fit], root, failed=True)
    _dep_python.name_an_unfit_python(['uv', 'sync', '--python', fit], root, failed=False)
    assert capsys.readouterr().out == ''


def _pinned(root: Path, spec: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'pyproject.toml').write_text(f'[project]\nname="p"\nrequires-python="{spec}"\n', encoding='utf-8')
    return root


def test_a_child_uv_runs_the_declared_interpreter_whatever_the_ambient_pin(tmp_path, capsys) -> None:
    """Consumer #1934: a user-wide UV_PYTHON=3.13 never selects the interpreter a repo pinned to 3.14 builds on."""
    root = _pinned(tmp_path / 'r', '==3.14.*')
    env = _dep_python.declared_env(root, {'UV_PYTHON': '3.13', 'PATH': 'p'})
    assert env == {'UV_PYTHON': '==3.14.*', 'PATH': 'p'}
    said = capsys.readouterr().err
    assert f'{_dep_python.DECLARED_RULE}: the inherited UV_PYTHON=3.13' in said
    assert walls.names_its_door(said), 'B39: the notice names its remedy on a Door: line where it fires'
    assert 'UV_PYTHON' in said.splitlines()[-1]


def test_the_declared_interpreter_notice_is_no_wall_and_never_hides_the_refusal_beside_it(tmp_path, capsys) -> None:
    """Ledger O64: the notice said "refused", so walls recorded it (no door) in place of the real refusal after it."""
    _dep_python.declared_env(_pinned(tmp_path / 'r', '==3.14.*'), {'UV_PYTHON': '3.13'})
    notice = capsys.readouterr().err
    real = 'TREE-HAS-A-LIVE-RUN: refused -- a run executes from the tree\nDoor: re-run when it ends'
    assert walls.rule_of(f'{notice}{real}') == 'TREE-HAS-A-LIVE-RUN'
    assert walls.rule_of(f'XX-YY: refused\n{real}') == 'XX-YY', 'PLANTED CONTROL: a refusing line first still names it'


def test_a_fitting_or_absent_pin_is_set_from_the_declaration_silently(tmp_path, capsys) -> None:
    root = _pinned(tmp_path / 'r', '==3.14.*')
    assert _dep_python.declared_env(root, {'UV_PYTHON': '3.14'})['UV_PYTHON'] == '==3.14.*'
    assert _dep_python.declared_env(root, {})['UV_PYTHON'] == '==3.14.*'
    assert capsys.readouterr().err == ''


def test_a_repo_declaring_no_python_leaves_the_child_env_alone(tmp_path) -> None:
    root = _project(tmp_path / 'r')
    assert _dep_python.declared_env(root, {'UV_PYTHON': '3.13'}) == {'UV_PYTHON': '3.13'}
