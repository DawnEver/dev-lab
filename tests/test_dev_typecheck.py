"""TYPES-RATCHET: pyright's error counts per owner never rise; integration alone lowers the record."""

from __future__ import annotations

import io
import json
import shlex
from pathlib import Path

import pytest

from dev_lab.dev import typecheck
from dev_lab.dev._ownerdag_tree import PythonTree

TREE = PythonTree('pkg', 'src/pkg', 'pkg_native')


@pytest.mark.parametrize(
    ('rel', 'expected'),
    [
        ('src/pkg/alpha/x.py', 'alpha'),
        ('src/pkg/alpha/deep/y.py', 'alpha'),
        ('src/pkg/__init__.py', 'pkg'),
        ('tests/unit/test_a.py', 'tests'),
        ('scripts/tool.py', 'scripts'),
    ],
)
def test_each_file_counts_against_its_owner(rel: str, expected: str) -> None:
    assert typecheck.owner(TREE, rel) == expected


def test_counts_read_errors_only_per_owner(tmp_path: Path) -> None:
    report = {
        'generalDiagnostics': [
            {'file': str(tmp_path / 'src/pkg/alpha/x.py'), 'severity': 'error'},
            {'file': str(tmp_path / 'src/pkg/alpha/y.py'), 'severity': 'error'},
            {'file': str(tmp_path / 'tests/test_a.py'), 'severity': 'error'},
            {'file': str(tmp_path / 'tests/test_a.py'), 'severity': 'warning'},
        ]
    }
    assert typecheck.counts(report, tmp_path, TREE) == {'alpha': 2, 'tests': 1}


def test_above_refuses_and_below_passes_with_info() -> None:
    """PLANTED CONTROL: a rise and a new owner refuse; equal, below and a stale owner pass, the slack named."""
    assert typecheck.problems({'alpha': 3}, {'alpha': 3}) == []
    assert 'a regression of 1' in typecheck.problems({'alpha': 4}, {'alpha': 3})[0]
    assert 'record has no beta' in typecheck.problems({'alpha': 3, 'beta': 1}, {'alpha': 3})[0]
    assert typecheck.problems({'alpha': 2}, {'alpha': 3}) == []
    assert typecheck.problems({}, {'alpha': 3}) == []
    assert typecheck.slack({'alpha': 3}, {'alpha': 3}) == []
    assert typecheck.slack({'alpha': 2}, {'alpha': 3}) == ['alpha: 1 below its recorded 3']
    assert typecheck.slack({}, {'alpha': 3}) == ['alpha: 3 below its recorded 3']


def test_the_running_platform_names_its_record() -> None:
    assert typecheck.platform_key('win32') == 'windows'
    assert typecheck.platform_key('linux') == 'linux'
    assert typecheck.platform_key('darwin') == 'darwin'
    with pytest.raises(ValueError, match='no types record'):
        typecheck.platform_key('cygwin')


def _repo(root: Path, records: str) -> None:
    (root / 'src/pkg/alpha').mkdir(parents=True, exist_ok=True)
    (root / 'src/pkg/__init__.py').write_text('', encoding='utf-8')
    (root / 'src/pkg/alpha/__init__.py').write_text('', encoding='utf-8')
    (root / 'src/pkg/alpha/bad.py').write_text('def f() -> int:\n    return "no"\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text(
        '[project]\nname = "pkg"\n\n[tool.pyright]\ninclude = ["src"]\nstrict = ["src"]\ntypeCheckingMode = "basic"\n'
        f'\n[tool.dev_lab.typecheck.errors]\n{records}\n',
        encoding='utf-8',
    )


def _text(root: Path) -> str:
    return (root / 'pyproject.toml').read_text(encoding='utf-8')


def test_the_real_checker_judges_each_platform_against_its_own_record(tmp_path: Path) -> None:
    """THE PLANTED CONTROL through pyright itself: each platform's record judges only that platform."""
    assert typecheck.command() is not None, 'pyright is in the `test` extra: python -m dev_lab.dev.dep --sync <tree>'
    _repo(tmp_path, 'linux = { alpha = 1 }\nwindows = { alpha = 7 }')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.CLEAN, out.getvalue()
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='windows') == typecheck.CLEAN, out.getvalue()
    assert 'alpha: 6 below its recorded 7' in out.getvalue()
    assert 'integration lowers it at landing' in out.getvalue()
    assert 'windows = { alpha = 7 }' in _text(tmp_path), 'a judged run never edits the record'
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.CLEAN
    assert 'below' not in out.getvalue()
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='windows', write=True) == typecheck.CLEAN
    assert 'windows = {alpha = 1}' in _text(tmp_path).replace('{ ', '{').replace(' }', '}')
    assert 'linux = {alpha = 1}' in _text(tmp_path).replace('{ ', '{').replace(' }', '}')


def test_write_never_raises_and_touches_only_its_platform(tmp_path: Path) -> None:
    _repo(tmp_path, 'linux = { alpha = 0 }\nwindows = { alpha = 5 }')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux', write=True) == typecheck.FOUND
    assert 'never raises' in out.getvalue()
    assert 'windows = { alpha = 5 }' in _text(tmp_path)
    assert 'linux = { alpha = 0 }' in _text(tmp_path)


def test_a_platform_without_a_record_is_refused_with_its_door(tmp_path: Path) -> None:
    """A first record is written only through --record-platform, never by --write and never over a record."""
    _repo(tmp_path, 'windows = { alpha = 1 }')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.FOUND
    assert 'no linux record' in out.getvalue()
    assert '--record-platform' in out.getvalue()
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux', write=True) == typecheck.FOUND
    assert 'linux' not in _text(tmp_path)
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='windows', record_platform=True) == typecheck.FOUND
    assert 'already records' in out.getvalue()
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux', record_platform=True) == typecheck.CLEAN
    assert 'linux = {alpha = 1}' in _text(tmp_path).replace('{ ', '{').replace(' }', '}')
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux') == typecheck.CLEAN


def test_a_flat_record_is_refused_as_unkeyed_with_its_door(tmp_path: Path) -> None:
    """EVERY-WALL-TEACHES: the pre-D137 flat record names the nesting to write and the rule's details."""
    _repo(tmp_path, 'alpha = 1')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.ERRORED
    text = out.getvalue()
    assert 'platform -> { owner -> count' in text
    assert 'nest it under the platform it was measured on: linux = { alpha = 1 }' in text
    assert typecheck._DETAILS in text


def test_a_repo_without_the_base_is_not_judged_and_says_so(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "pkg"\n', encoding='utf-8')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out) == typecheck.CLEAN
    assert 'not judged' in out.getvalue()


@pytest.mark.parametrize(
    ('stderr', 'cause'),
    [
        ('Config file "pyproject.toml" could not be parsed', 'its configuration'),
        ("'node' is not recognized as an internal or external command", 'its Node.js runtime'),
        ("ModuleNotFoundError: No module named 'nodeenv'", 'an import'),
        ('something else entirely', 'an unclassified crash'),
    ],
)
def test_a_crashed_pyright_shows_its_stderr_cause_and_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, cause: str
) -> None:
    """EVERY-WALL-TEACHES: exit 2+ is pyright crashing, never a count -- its own words, a named cause, a door."""
    import subprocess  # noqa: PLC0415

    _repo(tmp_path, 'linux = { alpha = 1 }')
    monkeypatch.setattr(
        typecheck._door,
        'run',
        lambda argv, **_: subprocess.CompletedProcess(argv, 3, stdout='', stderr=f'{stderr}\nsecond line\n'),
    )
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.ERRORED
    text = out.getvalue()
    assert 'pyright exited 3' in text
    assert stderr in text
    assert cause in text
    assert 'Door:' in text


def _pr_types_step() -> list[str]:
    """The module arguments of the rendered ``head-gates`` step that judges types: the PR-level door."""
    rendered = (Path(__file__).resolve().parents[1] / '.github/workflows/ci.yml').read_text(encoding='utf-8')
    workflow = json.loads(rendered.split('\n', 1)[1])
    runs = [step.get('run', '') for step in workflow['jobs']['head-gates']['steps']]
    [run] = [r for r in runs if 'dev_lab.dev.typecheck' in r]
    return shlex.split(run.split('-m dev_lab.dev.typecheck', 1)[1])


def test_a_darwin_only_type_error_is_refused_by_every_pr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A PR's parts run on linux alone, so ``head-gates`` judges every platform's record from that one runner.

    PLANTED CONTROL: an error only ``sys.platform == 'darwin'`` reaches passes the linux judgment a PR part runs, and
    the rendered PR step refuses it, naming darwin.
    """
    _repo(tmp_path, 'linux = { alpha = 1 }\nwindows = { alpha = 1 }\ndarwin = { alpha = 1 }')
    (tmp_path / 'src/pkg/alpha/mac.py').write_text(
        'import sys\n\nif sys.platform == "darwin":\n    WIDTH: int = "wide"\n', encoding='utf-8'
    )
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux') == typecheck.CLEAN
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    monkeypatch.setattr('sys.stdout', out)
    assert typecheck.main(_pr_types_step()) == typecheck.FOUND
    assert 'TYPES-RATCHET: 1 darwin refusal(s)' in out.getvalue()
    assert 'alpha: 2 type error(s), above its recorded 1' in out.getvalue()
    assert 'linux type error(s), no owner above its record' in out.getvalue()
