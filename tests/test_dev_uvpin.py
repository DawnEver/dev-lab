"""AN INHERITED UV INTERPRETER PIN THE REPO REFUSES IS HEARD AT SESSION START (dev_lab.dev.uvpin).

A consumer seat's Windows User environment set ``UV_PYTHON=3.13`` while its repo requires ``>=3.14,<3.15``: every uv
warned and picked the wrong interpreter, and no hook said why.
"""

from __future__ import annotations

from pathlib import Path

from dev_lab.dev import harness, uvpin

_SPEC = '[project]\nname = "x"\nrequires-python = ">=3.14,<3.15"\n'


def _repo(tmp_path: Path) -> Path:
    (tmp_path / 'pyproject.toml').write_text(_SPEC, encoding='utf-8')
    return tmp_path


def test_an_inherited_uv_python_the_repo_refuses_is_named_with_both_doors(tmp_path) -> None:
    said = uvpin.notice(_repo(tmp_path), harness.context({'UV_PYTHON': '3.13'}).uv_python, intended='')
    assert said is not None
    assert 'UV_PYTHON=3.13' in said
    assert '>=3.14,<3.15' in said
    assert 'user environment' in said
    assert '[dev] uv_python' in said


def test_a_fitting_unset_unversioned_or_declared_pin_is_silent(tmp_path) -> None:
    """PLANTED CONTROLS: a fitting pin, none, a pin naming no version, and one the host file declares intended."""
    repo = _repo(tmp_path)
    assert uvpin.notice(repo, '3.14', intended='') is None
    assert uvpin.notice(repo, 'cpython@3.14.2', intended='') is None
    assert uvpin.notice(repo, '', intended='') is None
    assert uvpin.notice(repo, 'python3', intended='') is None
    assert uvpin.notice(repo, '3.13', intended='3.13') is None
    assert uvpin.notice(repo, 'cpython-3.13.1', intended='') is not None
    assert uvpin.notice(tmp_path / 'none', '3.13', intended='') is None  # a directory with no requires-python
