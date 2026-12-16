"""THE DENY ENGINE FAILS CLOSED: a stdin, rules-file or rule it cannot read blocks the call and names cause and door.

Until 2026-12-08 a parse failure of stdin or of ``deny-rules.json`` exited 0 -- the call ran unjudged -- and a rule
whose pattern did not compile was skipped in silence (forum c164115/c164122). Each wall here names its file or rule
and the re-render door; the control proves a valid rules file still lets a harmless command run.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from dev_lab.dev import agent_wiring, agenthooks
from dev_lab.dev.githooks import bash_executable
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


# A CRASHED ENGINE IS A REFUSAL (follow-up to #1778). A throw while judging is caught by the engine's own
# process-level handlers and refused with its cause; a syntax error cannot be caught inside the file, so the wired
# PreToolUse line (agent_wiring.HOOK_COMMAND) turns that exit 1 into a blocking exit 2.


def planted_engine(tmp_path: Path, edit: str) -> Path:
    hooks = tmp_path / '.claude' / 'hooks'
    hooks.mkdir(parents=True, exist_ok=True)
    source = agenthooks.engine_source('deny-commands')
    marker = 'function executedTexts('
    assert marker in source
    plants = {
        'syntax': '}}}{{{ ' + marker,
        'throw': marker + ') { throw new Error("planted judging fault"); }\nfunction unusedTexts(',
    }
    planted = source.replace(marker, plants[edit], 1)
    engine = hooks / 'deny-commands.cjs'
    engine.write_text(planted, encoding='utf-8')
    for sibling in agenthooks.engine_path('deny-commands').parent.glob('*.cjs'):
        if sibling.name != engine.name:
            (hooks / sibling.name).write_text(sibling.read_text(encoding='utf-8'), encoding='utf-8')
    (hooks / 'deny-rules.json').write_text('[]', encoding='utf-8')
    return engine


def wired(repo: Path, command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [bash_executable(), '-c', agent_wiring.HOOK_COMMAND],
        cwd=repo,
        input=payload(command),
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=60,
        env={
            **os.environ,
            'CLAUDE_PROJECT_DIR': repo.as_posix(),
            'PATH': f'{node_path().parent.as_posix()}{os.pathsep}{os.environ["PATH"]}',
        },
    )


def test_a_throw_while_judging_blocks_and_names_the_crash(tmp_path: Path) -> None:
    engine = planted_engine(tmp_path, 'throw')
    done = subprocess.run(
        [str(node_path()), str(engine), str(engine.parent / 'deny-rules.json')],
        input=payload('git status'),
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=60,
    )
    assert done.returncode == 2, done
    assert 'DENY-ENGINE-FAILS-CLOSED: the deny engine crashed' in done.stderr, done.stderr
    assert 'planted judging fault' in done.stderr, done.stderr
    assert DOOR in done.stderr, done.stderr
    assert json.loads(done.stdout)['hookSpecificOutput']['permissionDecision'] == 'deny', done.stdout
    assert wired(tmp_path, 'git status').returncode == 2


def test_a_syntax_error_in_the_engine_is_blocked_by_the_wired_line(tmp_path: Path) -> None:
    planted_engine(tmp_path, 'syntax')
    done = wired(tmp_path, 'git status')
    assert done.returncode == 2, done
    assert 'SyntaxError' in done.stderr, done.stderr


def test_control_the_valid_engine_through_the_wired_line_allows_git_status(tmp_path: Path) -> None:
    hooks = tmp_path / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    for sibling in agenthooks.engine_path('deny-commands').parent.glob('*.cjs'):
        (hooks / sibling.name).write_text(sibling.read_text(encoding='utf-8'), encoding='utf-8')
    (hooks / 'deny-rules.json').write_text('[]', encoding='utf-8')
    done = wired(tmp_path, 'git status')
    assert done.returncode == 0, done


def test_the_served_engine_answers_a_corrupt_rules_file_with_a_deny_and_keeps_serving(tmp_path: Path) -> None:
    """The resident transport (``--serve``) judges with this code: an unreadable rules file is a deny, not a pass."""
    corrupt = rules_file(tmp_path, '[{"name": "X", "pattern": ')
    good = tmp_path / 'good' / 'deny-rules.json'
    good.parent.mkdir()
    good.write_text('[]', encoding='utf-8')
    requests = [
        {'rules': str(corrupt), 'input': json.loads(payload('git status'))},
        {'rules': str(good), 'input': json.loads(payload('git status'))},  # PLANTED CONTROL: a valid file still passes
    ]
    done = subprocess.run(
        [str(node_path()), str(agenthooks.engine_path('deny-commands')), '--serve'],
        input=''.join(json.dumps(one) + '\n' for one in requests),
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=60,
    )
    denied, passed = (json.loads(line) for line in done.stdout.splitlines())
    reason = json.loads(denied['answer'])['hookSpecificOutput']['permissionDecisionReason']
    assert 'DENY-ENGINE-FAILS-CLOSED' in reason, reason
    assert 'deny-rules.json' in reason, reason
    assert DOOR in reason, reason
    assert passed == {'answer': ''}, passed
