"""PYTHON-STDIN: a python reading its program from stdin is REFUSED through the REAL engine; its near-misses are not.

MEASURED 2026-12-20: five subagents in one day ran ``python - <<'EOF'`` or ``python -I -``; the harness handed the
interpreter an empty or unterminated stdin and each hung until stopped. The door is a file argument, or ``-c`` for
one line. Detail: ``docs-src/dev/refusals.md#python-stdin``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import agenthooks, disclosure
from dev_lab.dev.hook_adoption import HookAdoption, render
from dev_lab.dev.hooks import DENY_RULES, rules_by_id

_VENV = '.venv/Scripts/python.exe'


@pytest.fixture(scope='module')
def rules(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The registry rendered exactly as a repo ships it."""
    path = tmp_path_factory.mktemp('rules') / 'deny-rules.json'
    path.write_text(render(HookAdoption(app_name='suite', remedies={})), encoding='utf-8')
    return path


@pytest.mark.parametrize(
    'command',
    [
        "python - <<'EOF'\nprint(1)\nEOF",
        "python - <<'EOF'\nEOF",  # the empty heredoc of the incident
        f'{_VENV} -I -',
        f'D:/work/repo/{_VENV} -X utf8 - <<PY\nprint(1)\nPY',
        '"C:/Program Files/Python313/python.exe" -u -',
        f'{_VENV} <<EOF\nprint(1)\nEOF',  # no script operand: stdin again
        f'timeout 60 {_VENV} -',
        f'cd sub && {_VENV} -I -',
        f'bash -c "{_VENV} -"',
    ],
)
def test_a_stdin_program_is_refused_naming_the_file_door(rules: Path, command: str) -> None:
    """EVERY-WALL-TEACHES: the refusal names the hang and both doors -- a file under scratch/, or ``-c``."""
    reason = agenthooks.decide(command, rules)
    assert reason is not None, f'allowed: {command!r}'
    assert reason.startswith('PYTHON-STDIN:'), reason
    assert 'stdin' in reason
    assert 'scratch/<name>.py' in reason
    assert '-c "<code>"' in reason
    assert '-m dev_lab.dev.scratch discard' in reason


def test_the_powershell_tool_is_refused_too(rules: Path) -> None:
    reason = agenthooks.decide('& "C:/work/repo/.venv/Scripts/python.exe" -I -', rules, tool='PowerShell')
    assert reason is not None
    assert reason.startswith('PYTHON-STDIN:'), reason


@pytest.mark.parametrize(
    'command',
    [
        f'{_VENV} -m dev_lab.dev.verify',
        f'{_VENV} -c "print(1)"',
        f'{_VENV} -I -c "import sys; print(sys.argv)" -',
        f'{_VENV} -Im json.tool probe.json',
        f'{_VENV} scratch/probe.py -',
        f'{_VENV} -X utf8 scratch/probe.py arg',
        f'{_VENV} -V',
        f'{_VENV} --version',
        'git commit -m "python - <<EOF hung"',
        "echo 'python -I -'",
        f'{_VENV} -c \'note = "python -"\nprint(note)\'',
    ],
)
def test_a_named_program_or_a_quoted_dash_is_permitted(rules: Path, command: str) -> None:
    """``-m``, ``-c`` and a file operand name the program; a ``-`` inside a quoted argument runs nothing."""
    assert agenthooks.decide(command, rules) is None, command


def test_a_harm_in_the_body_is_named_before_the_hang(rules: Path) -> None:
    """The row sits after every row reading a heredoc's code, so the body's own harm is the reason an agent reads.

    PLANTED CONTROL: the same heredoc with a harmless body is refused by this row.
    """
    harmful = "python - <<'EOF'\nimport shutil\nshutil.rmtree('C:/work/repo')\nEOF"
    assert (agenthooks.decide(harmful, rules) or '').startswith('RECURSIVE-DELETE:')
    harmless = "python - <<'EOF'\nprint(1)\nEOF"
    assert (agenthooks.decide(harmless, rules) or '').startswith('PYTHON-STDIN:')


def test_the_refusal_is_progressive() -> None:
    """INJECTED-TEXT-IS-PROGRESSIVE: the row's detail lives in the refusals page, under its id."""
    rule = rules_by_id(DENY_RULES)['PYTHON-STDIN']
    root = Path(__file__).resolve().parents[1]
    assert 'python-stdin' in disclosure.anchors((root / disclosure.REFUSALS_DOC).read_text(encoding='utf-8'))
    assert rule.needs is None
    assert rule.severity != 'hint', 'a hint lets the hanging call run'
