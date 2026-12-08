"""THE DENY ENGINE FAILS CLOSED: a stdin, rules-file or rule it cannot read blocks the call and names cause and door.

Until 2026-12-08 a parse failure of stdin or of ``deny-rules.json`` exited 0 -- the call ran unjudged -- and a rule
whose pattern did not compile was skipped in silence (forum c164115/c164122). Each wall here names its file or rule
and the re-render door; the control proves a valid rules file still lets a harmless command run.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from dev_lab.dev import agenthooks
from dev_lab.dev.jsrun import node_path

DOOR = 'dev_lab.dev.hook_adoption --repo'


def run(rules: Path, stdin: str) -> subprocess.CompletedProcess[str]:
    engine = agenthooks.engine_path('deny-commands')
    return subprocess.run(
        [str(node_path()), str(engine), str(rules)],
        input=stdin,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=60,
    )


def payload(command: str) -> str:
    return json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': ''})


def rules_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / '.claude' / 'hooks' / 'deny-rules.json'
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding='utf-8')
    return path


def test_a_corrupt_rules_file_blocks_and_names_the_file(tmp_path: Path) -> None:
    rules = rules_file(tmp_path, '[{"name": "X", "pattern": ')
    done = run(rules, payload('git status'))
    assert done.returncode == 2, done
    assert 'deny-rules.json' in done.stderr, done.stderr
    assert DOOR in done.stderr, done.stderr


def test_an_absent_rules_file_blocks(tmp_path: Path) -> None:
    done = run(tmp_path / 'deny-rules.json', payload('git status'))
    assert done.returncode == 2, done
    assert DOOR in done.stderr, done


def test_a_truncated_stdin_blocks_and_names_stdin(tmp_path: Path) -> None:
    rules = rules_file(tmp_path, '[]')
    done = run(rules, payload('git status')[:20])
    assert done.returncode == 2, done
    assert 'stdin' in done.stderr, done.stderr


def test_a_malformed_rule_is_a_refusal_naming_it(tmp_path: Path) -> None:
    rules = rules_file(tmp_path, json.dumps([{'name': 'BROKEN-ROW', 'pattern': '(unclosed', 'reason': 'r'}]))
    done = run(rules, payload('git status'))
    assert done.returncode == 2, done
    assert 'BROKEN-ROW' in done.stderr, done.stderr
    assert DOOR in done.stderr, done.stderr
    assert agenthooks.decide('git status', rules) is not None


def test_a_rule_without_a_name_is_named_by_its_index(tmp_path: Path) -> None:
    rules = rules_file(tmp_path, json.dumps([{'pattern': 'x'}, 7]))
    done = run(rules, payload('git status'))
    assert done.returncode == 2, done
    assert '#0' in done.stderr, done


def test_control_a_valid_rules_file_allows_a_harmless_command(tmp_path: Path) -> None:
    rules = rules_file(tmp_path, json.dumps([{'name': 'NO-RM', 'pattern': r'\brm\b', 'reason': 'no rm'}]))
    done = run(rules, payload('git status'))
    assert done.returncode == 0, done
    assert done.stdout.strip() == '', done
    assert agenthooks.decide('rm x', rules) is not None
