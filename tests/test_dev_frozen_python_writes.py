"""USER-FROZEN-FILES through an interpreter: a Python write onto a frozen path is refused at both layers.

2026-11-30 (a consumer integrator): ``python -c "open('<frozen>', 'w').write(..)"`` was invisible to the agent
guard, which saw only Edit/Write calls and shell write verbs. The PreToolUse row now reads an interpreter line's
code for a write call and judges every path literal it names; the commit stage, which no tool route bypasses,
refuses the staged change whatever wrote it.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev import frozen
from dev_lab.dev._deny_frozen_row import USER_FROZEN_FILES
from dev_lab.dev.forge import _GIT

_SETTINGS = '.vscode/settings.json'


def _git(root: Path, *args: str) -> str:
    return subprocess.run([_GIT, *args], cwd=root, check=True, capture_output=True, text=True, encoding='utf-8').stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo declaring a freeze of the settings file at its committed blob."""
    _git(tmp_path, 'init', '-q')
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "r"\n', 'utf-8')
    (tmp_path / '.vscode').mkdir()
    (tmp_path / _SETTINGS).write_bytes(b'{}\n')
    _git(tmp_path, 'add', '.')
    blob = _git(tmp_path, 'rev-parse', f':{_SETTINGS}').strip()
    text = f'[frozen]\n"{_SETTINGS}" = "{blob}"\n"{frozen.FREEZE_FILE}" = "{frozen.SELF}"\n'
    (tmp_path / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    return tmp_path


@pytest.mark.parametrize(
    ('command', 'refused'),
    [
        (f"python -c \"open('{_SETTINGS}', 'w').write('x')\"", True),
        (f".venv/Scripts/python.exe -c \"from pathlib import Path; Path('{_SETTINGS}').write_text('x')\"", True),
        (f'uv run python -c "import os; os.remove(\'{_SETTINGS}\')"', True),
        (f"python - <<'EOF'\nimport shutil\nshutil.copy('other.json', '{_SETTINGS}')\nEOF", True),
        (f'python -c "print(open(\'{_SETTINGS}\').read())"', False),  # a read is no write
        ("python -c \"open('other.json', 'w').write('x')\"", False),  # a write onto an unfrozen path
    ],
)
def test_an_interpreter_line_writing_a_frozen_path_is_refused(repo: Path, command: str, *, refused: bool) -> None:
    assert re.search(str(USER_FROZEN_FILES['pattern']), command) or not refused, 'the deny row must ask the judge'
    payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(repo)}
    out = io.BytesIO()
    code = frozen.main(['--admit'], stdin=io.BytesIO(json.dumps(payload).encode()), stdout=out)
    assert (code == 1) is refused, out.getvalue()


@pytest.mark.parametrize('elsewhere', [True, False])
def test_an_interpreter_line_after_a_cd_is_judged_in_the_cd_target(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, *, elsewhere: bool
) -> None:
    """A ``cd <other repo> && python - <<EOF`` writes THAT repo's file: a same-named frozen path here is not it."""
    other = tmp_path_factory.mktemp('other') if elsewhere else repo
    command = f"cd {other.as_posix()} && python - <<'EOF'\nopen('{_SETTINGS}', 'w').write('x')\nEOF"
    payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(repo)}
    out = io.BytesIO()
    code = frozen.main(['--admit'], stdin=io.BytesIO(json.dumps(payload).encode()), stdout=out)
    assert (code == 1) is not elsewhere, out.getvalue()  # CONTROL: a cd into the frozen repo itself still refuses


def test_the_commit_stage_refuses_a_frozen_change_whatever_wrote_it(repo: Path) -> None:
    """A script's write reaches the index like any other; the pre-commit row judges the index, not the tool."""
    subprocess.run([sys.executable, '-c', f"open('{_SETTINGS}', 'w').write('x')"], cwd=repo, check=True)
    _git(repo, 'add', _SETTINGS)
    freeze = frozen.parse((repo / frozen.FREEZE_FILE).read_text(encoding='utf-8'))
    assert any(_SETTINGS in line for line in frozen.judge(freeze, lambda path: frozen.index_object(repo, path)))
