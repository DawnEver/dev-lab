"""A targeted verify judges the lines and files of its change, a full one the tree (ruling D653)."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import _verify_scope, typechanged, typecheck
from dev_lab.dev._typecheck_room import MEMORY_GB, memory_of
from dev_lab.dev._verify_scope import scoped_steps
from dev_lab.dev.verifysteps import LINT_STEPS

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run([_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8')
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    """One committed module with two lines, and the commit it stands at."""
    _git(tmp_path, 'init', '-q')
    for key, value in (('user.email', 'x@example.invalid'), ('user.name', 'x'), ('core.autocrlf', 'false')):
        _git(tmp_path, 'config', key, value)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    (tmp_path / 'old.py').write_text('OLD: int = "debt"\nKEPT = 1\n', encoding='utf-8')
    (tmp_path / 'notes.md').write_text('a\n', encoding='utf-8')
    _git(tmp_path, 'add', 'old.py', 'notes.md', 'tests/test_a.py')
    _git(tmp_path, 'commit', '-q', '-m', 'base')
    return tmp_path, _git(tmp_path, 'rev-parse', 'HEAD')


def _steps(
    monkeypatch: pytest.MonkeyPatch, root: Path, change: tuple[str, tuple[str, ...]] | None, *args: str
) -> dict[str, tuple[str, ...]]:
    monkeypatch.setattr(_verify_scope, 'change_of', lambda _root: change)
    return dict(scoped_steps(root, LINT_STEPS, args))


def test_a_targeted_run_gives_each_step_the_files_of_the_change(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLANTED CONTROLS: a run naming no test, and a change with no base, take the tree's own steps."""
    root, base = repo
    change = (base, ('gone.py', 'notes.md', 'old.py'))
    steps = _steps(monkeypatch, root, change, 'tests/test_a.py')
    assert steps['ruff check .'] == ('ruff', 'check', 'old.py')
    assert steps['ruff format --check .'] == ('ruff', 'format', '--check', 'old.py')
    assert steps['typos'] == ('dev_lab.dev.spelling', 'notes.md', 'old.py')
    assert steps['pyright'] == (typechanged.__name__, base)
    assert _steps(monkeypatch, root, change) == dict(LINT_STEPS)
    assert _steps(monkeypatch, root, None, 'tests/test_a.py') == dict(LINT_STEPS)


def test_a_change_without_python_runs_no_python_step(repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """``ruff check`` with no path judges the tree, so the step is left out, never run bare."""
    root, base = repo
    assert set(_steps(monkeypatch, root, (base, ('notes.md',)), 'tests/test_a.py')) == {'typos', 'cargo lints'}


def _report(root: Path, *errors: tuple[str, int]) -> dict[str, object]:
    return {
        'generalDiagnostics': [
            {
                'file': str(root / name),
                'severity': 'error',
                'message': 'wrong type\nand why',
                'range': {'start': {'line': line - 1}},
            }
            for name, line in errors
        ]
    }


def test_an_error_on_a_written_line_is_refused_and_old_debt_beside_it_is_not(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, base = repo
    (root / 'old.py').write_text('OLD: int = "debt"\nKEPT = 1\nNEW: int = "mine"\n', encoding='utf-8')
    (root / 'new.py').write_text('X: int = "mine"\n', encoding='utf-8')
    (root / 'scratch').mkdir()
    (root / 'scratch' / 'try.py').write_text('Y: int = "no work"\n', encoding='utf-8')
    asked: list[list[str]] = []

    def measure(_root: Path, _pyright: object, _key: str, *, paths: list[str]) -> dict[str, object]:
        asked.append(list(paths))
        return _report(root, ('old.py', 1), ('old.py', 3), ('new.py', 1))

    monkeypatch.setattr(typecheck, 'command', lambda: ('pyright',))
    monkeypatch.setattr(typecheck, 'measure', measure)
    out = io.StringIO()
    assert typechanged.check(root, base, handle=out) == typecheck.FOUND
    assert asked == [['new.py', 'old.py']]
    said = out.getvalue()
    assert 'old.py:3: wrong type\n' in said
    assert 'new.py:1: wrong type\n' in said
    assert 'old.py:1:' not in said
    assert '2 error(s) on the lines it wrote in 2 file(s), 1 elsewhere' in said
    (root / 'new.py').unlink()
    (root / 'old.py').write_text('OLD: int = "debt"\nKEPT = 2\n', encoding='utf-8')
    monkeypatch.setattr(typecheck, 'measure', lambda *_a, **_k: _report(root, ('old.py', 1)))
    assert typechanged.check(root, base, handle=io.StringIO()) == typecheck.CLEAN, 'PLANTED CONTROL: old debt alone'


def test_a_change_of_no_python_file_asks_pyright_nothing(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, base = repo
    (root / 'notes.md').write_text('b\n', encoding='utf-8')
    monkeypatch.setattr(typecheck, 'command', lambda: pytest.fail('pyright was asked'))
    assert typechanged.check(root, base, handle=io.StringIO()) == typecheck.CLEAN


def test_a_run_over_few_files_claims_what_it_takes() -> None:
    """A small host never fits the 4 GB of a whole tree, and eleven files took 0.38 GB (2027-01-01)."""
    assert [memory_of(files) for files in (1, 11, 60, 1000, 0)] == [1, 1, 2, MEMORY_GB, MEMORY_GB]
