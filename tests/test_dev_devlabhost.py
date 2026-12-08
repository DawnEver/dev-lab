"""The host's declaration: its child, token, dated log base and PreToolUse policy.

One child (the warmed resident hook service); the policy names the rules, the engine child's port, the repair
pattern and the doors.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_lab.dev import devlabhost
from dev_lab.dev._guard_repair import REPAIR_PATTERN, REPAIR_SEQUENCE
from dev_lab.dev.agent_wiring import HOST_START, RULES_REL, SERVICE_PORT


def _checkout(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "output/logs"\n', encoding='utf-8')
    return root


def test_declares_the_hook_service_as_the_one_child(tmp_path: Path) -> None:
    root, home = _checkout(tmp_path), tmp_path / 'home'
    said = devlabhost.declaration(root, 'py', home)
    assert said['port'] == devlabhost.HOST_PORT
    assert said['children'] == [
        {
            'name': 'hookserve',
            'argv': ['py', '-m', 'dev_lab.dev.hookserve', 'serve', '--port', str(SERVICE_PORT), '--warm', str(root)],
            'cwd': str(root),
        },
    ]
    token_file = Path(str(said['token_file']))
    assert len(json.loads(token_file.read_text(encoding='utf-8'))['token']) >= 32  # made on first use
    assert Path(str(said['log_base'])).as_posix().endswith('repo/output/logs')


def test_render_writes_the_per_user_config(tmp_path: Path) -> None:
    root, home = _checkout(tmp_path), tmp_path / 'home'
    path = devlabhost.render(root, home)
    assert path == home / '.config' / 'dev-lab' / 'host.json'
    assert json.loads(path.read_text(encoding='utf-8'))['children'][0]['name'] == 'hookserve'


def test_an_absent_binary_names_the_build_door(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _checkout(tmp_path)
    assert devlabhost._run(root, 'status') == 2
    assert devlabhost.BUILD in capsys.readouterr().err


def test_declares_the_policy_from_the_one_source_of_each_fact(tmp_path: Path) -> None:
    policy = devlabhost.declaration(_checkout(tmp_path), 'py', tmp_path / 'home')['policy']
    assert isinstance(policy, dict)
    assert policy['rules_rel'] == RULES_REL
    assert policy['engine_port'] == SERVICE_PORT
    assert policy['repair_pattern'] == REPAIR_PATTERN
    assert policy['repair_door'] == REPAIR_SEQUENCE
    assert policy['host_door'] == HOST_START
    assert policy['engine_wait_ms'] + policy['engine_timeout_ms'] < 5_000  # inside the row's five seconds
