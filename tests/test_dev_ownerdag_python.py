"""OWNER-DAG parses a repo's Python with the repo's interpreter, never dev-lab's own (v1 #442 item 4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import _ownerdag_python as there
from dev_lab.dev import ownerdag

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _repo(root: Path, spec: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'pyproject.toml').write_text(f'[project]\nname = "r"\nrequires-python = "{spec}"\n', encoding='utf-8')
    return root


def test_a_fitting_interpreter_judges_in_process(tmp_path: Path) -> None:
    assert there.runs_here(_repo(tmp_path / 'r', '>=3'))
    assert not there.runs_here(_repo(tmp_path / 'n', '>=99.0'))


def test_a_repo_newer_than_the_running_python_is_judged_on_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path / 'r', '>=99.0')
    python = tmp_path / 'python.exe'
    ran: list[list[str]] = []

    class Done:
        stdout = '["src/x.py: imports y, which no [python.packages] row names"]\n'

    def run(argv: list[str], **_kw: object) -> Done:
        ran.append(argv)
        return Done()

    monkeypatch.setattr(there, 'checkout_interpreter', lambda _root, os_name: python)  # noqa: ARG005
    monkeypatch.setattr(there, 'run_bounded', run)
    assert there.elsewhere(root, ownerdag.RULE_ID) == ['src/x.py: imports y, which no [python.packages] row names']
    assert ran == [[str(python), '-m', 'dev_lab.dev.ownerdag', there.JSON_FLAG]]


def test_a_repo_without_a_fitting_interpreter_is_refused_by_name(tmp_path: Path) -> None:
    said = there.elsewhere(_repo(tmp_path / 'r', '>=99.0'), ownerdag.RULE_ID)
    assert isinstance(said, list)
    assert said[0].startswith(f'{ownerdag.RULE_ID}: the running Python')
    assert "requires-python '>=99.0'" in said[0]
    assert 'dep --bootstrap' in said[0], 'the refusal names its door'
