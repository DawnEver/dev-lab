"""A broken agent guard admits exactly its kit's repair doors and refuses the rest naming them (dev-lab #1193, #1195).

PLANTED, AS THE TOOL RUNS IT: the wired PreToolUse line in a POSIX shell over a checkout with no engine, with only a
pre-rename ``.js`` engine, or with a crashing one. A repair argv under a family interpreter passes; anything else --
a loose substring, a repair with a command riding along, a repair module under no interpreter -- is a blocking
refusal that names the repair sequence. And ``agent_guard --install`` renders the rules with the engine.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import agent_guard, agent_wiring
from dev_lab.dev.githooks import bash_executable
from dev_lab.dev.hooks import DENY_RULES
from dev_lab.dev.jsrun import node_path

_SHELL = bash_executable()
_NODE = node_path().parent.as_posix()
_PY = 'node "$CLAUDE_PROJECT_DIR/.claude/hooks/py.cjs"'

REPAIRS = (
    f'{_PY} -m dev_lab.dev.agent_guard --install',
    f'{_PY} -m dev_lab.dev.agent_guard --install --force',
    f'{_PY} -m dev_lab.dev.hook_adoption --repo .',
    f'{_PY} -m dev_lab.dev.famfiles --repo .',
    '.venv/Scripts/python.exe -m dev_lab.dev.dep --sync',
    '"D:/a b/.venv/Scripts/python.exe" -m dev_lab.dev.dep --bootstrap D:/wt',
    f'{_PY} -m dev_lab.dev.netverb -- git fetch origin integrate/main',
    f'{_PY} -m dev_lab.dev.netverb -- git pull --ff-only',
)

REFUSED = (
    'git status',
    'echo agent_guard --install',
    '-m dev_lab.dev.famfiles --repo .',
    f'{_PY} -m dev_lab.dev.famfiles_evil',
    f'{_PY} -m dev_lab.dev.netverb -- git push',
    f'{_PY} -m dev_lab.dev.netverb -- git pull',
    f'{_PY} -m dev_lab.dev.dep --add x',
    f'git status; {_PY} -m dev_lab.dev.agent_guard --install',
    f'{_PY} -m dev_lab.dev.famfiles --repo . && rm -rf x',
    f'{_PY} -m dev_lab.dev.famfiles --repo $(rm -rf x)',
    f'{_PY} -m dev_lab.dev.famfiles --repo .\nrm -rf x',
)


def _run(repo: Path, command: str) -> subprocess.CompletedProcess[str]:
    payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(repo)}
    return subprocess.run(
        [_SHELL, '-c', agent_wiring.HOOK_COMMAND],
        cwd=repo,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=60,
        env={**os.environ, 'CLAUDE_PROJECT_DIR': repo.as_posix(), 'PATH': f'{_NODE}{os.pathsep}{os.environ["PATH"]}'},
    )


def _broken(tmp_path: Path, state: str) -> Path:
    hooks = tmp_path / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    (hooks / 'deny-rules.json').write_text('[]', encoding='utf-8')
    if state == 'js-only':
        (hooks / 'deny-commands.js').write_text('process.exit(0);\n', encoding='utf-8')
    if state == 'crashing':
        (hooks / 'deny-commands.cjs').write_text('process.exit(1);\n', encoding='utf-8')
    return tmp_path


STATES = ('no-engine', 'js-only', 'crashing')


@pytest.mark.parametrize('state', STATES)
@pytest.mark.parametrize('command', REPAIRS)
def test_a_broken_guard_admits_its_repair_doors(tmp_path: Path, state: str, command: str) -> None:
    done = _run(_broken(tmp_path, state), command)
    assert done.returncode == 0, (done.returncode, done.stderr)


@pytest.mark.parametrize('state', STATES)
@pytest.mark.parametrize('command', REFUSED)
def test_a_broken_guard_refuses_the_rest_naming_the_repair_sequence(tmp_path: Path, state: str, command: str) -> None:
    done = _run(_broken(tmp_path, state), command)
    assert done.returncode == 2, (done.returncode, done.stderr)
    for step in ('netverb -- git pull --ff-only', 'dep --sync', 'agent_guard --install'):
        assert step in done.stderr, done.stderr


def test_a_js_only_checkout_names_the_rename(tmp_path: Path) -> None:
    done = _run(_broken(tmp_path, 'js-only'), 'git status')
    assert 'stale .js engine predates the .cjs rename' in done.stderr, done.stderr


def test_absent_rules_name_which_rules_and_the_one_door(tmp_path: Path) -> None:
    detail = agent_guard.guard_installation(tmp_path).by_part['rules'].detail
    assert all(rule.id in detail for rule in DENY_RULES), detail
    assert '-m dev_lab.dev.agent_guard --install' in detail, detail


def test_install_renders_the_rules_with_the_engine(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(
        '[project]\nname = "planted"\n\n[tool.dev_lab.hook_adoption]\n'
        f'declared_absent = {json.dumps([rule.id for rule in DENY_RULES if rule.needs])}\n',
        encoding='utf-8',
    )
    actions = agent_guard.install_guard(tmp_path)
    assert any(action.startswith('rules rendered from') for action in actions), actions
    report = agent_guard.guard_installation(tmp_path)
    assert report.by_part['rules'].status == agent_guard.INSTALLED, report.by_part['rules'].detail
    assert report.by_part['engine'].status == agent_guard.INSTALLED


@pytest.mark.parametrize('command', ['git status', REPAIRS[0]])
def test_the_gate_front_with_no_gate_refuses_loudly_and_admits_only_repairs(tmp_path: Path, command: str) -> None:
    repo = _broken(tmp_path, 'no-engine')
    payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(repo)}
    done = subprocess.run(
        [_SHELL, '-c', agent_wiring.hook_command('gate')],
        cwd=repo,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=60,
        env={**os.environ, 'CLAUDE_PROJECT_DIR': repo.as_posix(), 'PATH': f'{_NODE}{os.pathsep}{os.environ["PATH"]}'},
    )
    if command == 'git status':
        assert done.returncode == 2
        assert 'no gate at' in done.stderr
    else:
        assert done.returncode == 0, done.stderr


def test_an_unknown_deny_front_is_refused_by_name() -> None:
    with pytest.raises(ValueError, match='DENY_FRONT'):
        agent_wiring.hook_command('fast')
