"""WALLS-ARE-RECORDED: every refusal is one ledger line, and a session does not end over a wall that taught nothing."""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import metrics, privatemarkers, standby, walls
from dev_lab.dev.datedlog import date_parts

SESSION = 'session-a'
GIT = shutil.which('git') or 'git'
REMEDIED = (
    'GIT-STASH: refused; a stash hides work from every scan.\nCommit on a lane instead.\n'
    'details: docs-src/dev/refusals.md#git-stash'
)


def _lines(root: Path) -> list[dict[str, object]]:
    return [json.loads(raw) for raw in walls.ledger(root).read_text(encoding='utf-8').splitlines()]


def _stop(root: Path, *, again: bool = False, session: str = SESSION) -> dict[str, object] | None:
    out = io.StringIO()
    payload = {'session_id': session, 'cwd': str(root), 'stop_hook_active': again}
    assert walls.main(['stop'], stdin=io.StringIO(json.dumps(payload)), out=out) == 0
    return json.loads(out.getvalue()) if out.getvalue() else None


def test_the_ledger_is_dated_program_output_under_the_checkout(tmp_path: Path) -> None:
    yy, mm, dd = date_parts()
    assert walls.ledger(tmp_path) == tmp_path / 'output' / 'logs' / yy / mm / dd / 'walls' / 'walls.jsonl'


def test_a_wall_line_carries_a_digest_never_the_command(tmp_path: Path) -> None:
    """The command may hold a secret, so only a sha256 prefix of it is written."""
    command = 'curl -H "Authorization: token s3cr3t" https://forge.example/api'  # the planted secret
    walls.record(tmp_path, rule='FORGE-WRITE-VIA-HTTP', command=command, remedy=True, session=SESSION)
    (line,) = _lines(tmp_path)
    assert line['command_sha256'] == hashlib.sha256(command.encode('utf-8')).hexdigest()[: walls.DIGEST_CHARS]
    assert 's3cr3t' not in walls.ledger(tmp_path).read_text(encoding='utf-8')
    assert (line['session'], line['rule'], line['remedy_present']) == (SESSION, 'FORGE-WRITE-VIA-HTTP', True)
    assert set(line) == {'ts', 'session', 'rule', 'command_sha256', 'cause', 'remedy_present'}


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        (REMEDIED, True),
        ("[targets C:/x, which declares no door; repo files named below are C:/y's]\n" + REMEDIED, True),
        ('BLOCKED', False),
        ('SOME-RULE: refused.\ndetails: docs-src/dev/refusals.md#some-rule', True),
        ('SOME-RULE: refused.\ndetails: see the manual', False),
        ('', False),
    ],
)
def test_a_remedy_is_a_door_line_beyond_the_cause(text: str, *, expected: bool) -> None:
    """PLANTED both ways: a one-line refusal names no door; a ``details: docs-src/...#anchor`` pointer is one."""
    assert walls.names_its_door(text) is expected


@pytest.mark.parametrize(
    'text',
    [
        (
            'merge-resolution: commit REFUSED -- a conflicted file is not declared.\n'
            'merge-resolution:   a.py: undeclared\n'
            'merge-resolution: Remedy: one line per conflicted file, `<path>: <class> -- <why>`, then commit again.'
        ),
        'memory-adds: commit REFUSED -- an entry was rewritten.\nmemory-adds:   Remedy: commit each entry back.',
        '[pushgate] refused.\n[pushgate] Remedy: the trunk WAITS for the forge.',
        'SOME-RULE: refused.\nsome context\nDoor: python -m dev_lab.dev.thing fix',
        'filechecks: refused -- a.py fails.\nrun: uv run python -m lab_commons.fmt a.py',
        'SOME-RULE: refused.\ndetails: docs-src/dev/refusals.md#some-rule (dev-lab)',
        (
            'SCRATCH-IS-NEVER-COMMITTED: this session left 1 entry: x.\nPromote what is useful into src/ with tests '
            '(a finding into memory), then python -m dev_lab.dev.scratch discard x --as one-off'
        ),
    ],
)
def test_a_door_on_a_hook_prefixed_or_later_line_is_a_door(text: str) -> None:
    """MEASURED: merge-resolution and scratch walls that printed their door were recorded door-less."""
    assert walls.names_its_door(text)


@pytest.mark.parametrize(
    'text',
    [
        'merge-resolution: commit REFUSED -- a conflicted file is not declared. Remedy: declare it.',
        'merge-resolution: commit REFUSED -- a conflicted file is not declared.\nmerge-resolution:   a.py: undeclared',
        'SOME-RULE: refused.\nsee the remedy section of the manual',
    ],
)
def test_a_refusal_with_no_door_line_stays_doorless(text: str) -> None:
    """Sound both ways: a door folded onto the cause line, or a later line naming none, is no door."""
    assert not walls.names_its_door(text)


def test_the_live_and_recorded_paths_take_one_door_test(tmp_path: Path) -> None:
    """ONE DOOR TEST: ``names_its_door`` is the only one; a refusal with no door line read live is door-less too."""
    with pytest.raises(AttributeError):
        _ = importlib.import_module(walls.__name__).has_remedy
    text = 'PreToolUse:Bash hook error: SOME-RULE: refused.\nsee the manual'
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_name': 'Bash', 'tool_input': {}, 'error': text}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert [one['remedy_present'] for one in _lines(tmp_path)] == [False]


def test_a_refusal_lands_in_both_the_metrics_and_the_ledger_through_one_call(tmp_path: Path) -> None:
    walls.refused(tmp_path, repo='r', rule='GIT-STASH', reason='agent-guard', command='git stash', remedy=True)
    assert [line['lab.rule.id'] for line in metrics.read(metrics.REFUSAL, root=tmp_path)] == ['GIT-STASH']
    assert [line['rule'] for line in _lines(tmp_path)] == ['GIT-STASH']


def test_the_engine_door_records_a_digest_it_was_handed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine hashes the command itself and hands only the digest over the command line."""
    monkeypatch.chdir(tmp_path)
    argv = ['refused', '--rule', 'GIT-STASH', '--reason', 'agent-guard', '--command-sha256', 'ab12', '--no-remedy']
    assert walls.main([*argv, '--session', SESSION]) == 0
    (line,) = _lines(tmp_path)
    assert (line['command_sha256'], line['remedy_present'], line['session']) == ('ab12', False, SESSION)


def test_a_session_with_no_unremedied_wall_stops_silently(tmp_path: Path) -> None:
    walls.record(tmp_path, rule='GIT-STASH', command='git stash', remedy=True, session=SESSION)
    walls.record(tmp_path, rule='BLOCKED-X', command='x', remedy=False, session='another-session')
    assert _stop(tmp_path) is None


def test_an_unremedied_wall_blocks_the_stop_once_naming_it_and_the_gap_loop(tmp_path: Path) -> None:
    walls.record(tmp_path, rule='SOME-DOOR', command='x', remedy=False, session=SESSION)
    said = _stop(tmp_path)
    assert said is not None
    assert said['decision'] == 'block'
    reason = str(said['reason'])
    assert reason.startswith(f'{walls.RULE}: ')
    assert 'SOME-DOOR' in reason
    assert 'close the gap: add the row/remedy, or record the gap' in reason
    assert '-m dev_lab.dev.walls close --rule SOME-DOOR --by ' in reason
    assert _stop(tmp_path, again=True) is None


def test_a_closed_wall_no_longer_blocks(tmp_path: Path) -> None:
    walls.record(tmp_path, rule='SOME-DOOR', command='x', remedy=False, session=SESSION)
    walls.close(tmp_path, rule='SOME-DOOR', by='issue#12', session=SESSION)
    assert _stop(tmp_path) is None
    assert walls.open_walls(tmp_path, SESSION) == ()


def test_the_close_door_refuses_an_empty_by(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A closure that names nothing is the route-around this rule exists to refuse."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        walls.main(['close', '--rule', 'SOME-DOOR', '--by', ' ', '--session', SESSION])


def test_a_foreign_denial_seen_after_a_tool_call_is_an_unremedied_wall(tmp_path: Path) -> None:
    """A denial no family emit path saw (a classifier, a tool's own refusal) carries no family pointer."""
    payload = {
        'session_id': SESSION,
        'cwd': str(tmp_path),
        'tool_name': 'Bash',
        'tool_input': {'command': 'rm -rf build'},
        'error': 'Permission to use Bash has been denied by the auto-mode classifier.',
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    (line,) = _lines(tmp_path)
    assert (line['rule'], line['remedy_present'], line['session']) == (walls.HARNESS_PERMISSION, False, SESSION)


@pytest.mark.parametrize(
    ('text', 'rule'),
    [
        ('Permission to use Bash has been denied by the auto-mode classifier.', 'HARNESS-PERMISSION'),
        ("The user doesn't want to proceed with this tool use. The tool use was rejected.", 'HARNESS-PERMISSION'),
        ('box: refused -- verify:x: not admitted -- no room within the queue limit', 'UNNAMED-BOX'),
        ('Exit code 1\nsomething was refused upstream', 'UNNAMED-REFUSAL'),
        ('PreToolUse:Bash hook error: OTHER-RULE: blocked', 'OTHER-RULE'),
        ('FIRST-REVIEW: fix -- the earlier mesh was refused\nbox: refused -- no room', 'UNNAMED-BOX'),
        ('<tool_use_error>Blocked: sleep 60 followed by: ls x. Use Monitor</tool_use_error>', 'HARNESS-REFUSAL'),
        ('Blocked: sleep 60 followed by: ls x', 'HARNESS-REFUSAL'),
        ('This action was blocked by auto mode: pushing is not allowed for a subagent', 'HARNESS-REFUSAL'),
    ],
)
def test_every_wall_names_a_rule_never_unknown(text: str, rule: str) -> None:
    """MEASURED 2026-11-14/15: walls recorded rule 'unknown', which no reader can act on.

    A denial naming no ID is named by its SOURCE: the harness's permission layer, or the door that printed it
    (``UNNAMED-<DOOR>`` -- that door is the gap), else ``UNNAMED-REFUSAL``.
    """
    assert walls.rule_of(text) == rule


def test_a_harness_refusal_is_recorded_as_such_with_its_text(tmp_path: Path) -> None:
    """A subagent's tool refusal from the harness names no rule dev-lab could add: HARNESS-REFUSAL, its text kept."""
    said = '<tool_use_error>Blocked: sleep 60 followed by: ls x</tool_use_error>'
    payload = {
        'hook_event_name': 'PostToolUseFailure',
        'tool_name': 'Bash',
        'tool_input': {'command': 'sleep 60; ls x'},
        'error': said,
        'cwd': str(tmp_path),
        'session_id': SESSION,
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    (line,) = _lines(tmp_path)
    assert line['rule'] == walls.HARNESS_REFUSAL
    assert 'Blocked: sleep 60' in str(line['cause'])


@pytest.mark.parametrize(
    'text',
    [
        REMEDIED,  # a family refusal: already recorded at its own choke point
        'Exit code 1\nAssertionError: 2 != 3',  # an ordinary failure, not a refusal
    ],
)
def test_a_family_refusal_or_an_ordinary_failure_is_not_recorded_twice(tmp_path: Path, text: str) -> None:
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_name': 'Bash', 'tool_input': {}, 'error': text}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert not walls.ledger(tmp_path).exists()


@pytest.mark.parametrize(
    'error',
    [
        REMEDIED.replace('\n', '\\n'),  # the harness escaped the newlines
        REMEDIED.replace('\ndetails: ', ' details: '),  # the harness ran the pointer into the door line
        'Error: ' + REMEDIED,  # the harness prefixed the cause
    ],
)
def test_a_family_refusal_through_a_write_tool_denial_is_never_door_less(tmp_path: Path, error: str) -> None:
    """#997: a family refusal surfaced by a non-Bash tool, however the harness wraps it, records no door-less wall."""
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_name': 'Write', 'tool_input': {}, 'error': error}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert not walls.ledger(tmp_path).exists() or all(one['remedy_present'] for one in _lines(tmp_path))
    # Planted control: the same denial WITHOUT the family pointer is a door-less wall.
    bare = {**payload, 'error': 'PreToolUse:Write hook error: OTHER-RULE: blocked'}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(bare))) == 0
    assert [one['remedy_present'] for one in _lines(tmp_path)] == [False]


def test_a_refusal_that_prints_its_own_door_line_is_remedied(tmp_path: Path) -> None:
    """G-WALLS-DOOR-LINE: the PRIVATE-MARKERS refusal names its door on a ``Door:`` line, with no ``details:``."""
    shown = privatemarkers.text_refusal('x', 'PR body', (re.compile('x'),))
    assert shown is not None
    door_only = '\n'.join(line for line in shown.splitlines() if not line.startswith('details:'))
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_name': 'Bash', 'tool_input': {}}
    hooked = f'PreToolUse:Bash hook error: {door_only}'
    for text in (hooked, hooked.replace('Door:', 'door:'), hooked.replace('\nDoor:', '\n  DOOR:')):
        assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps({**payload, 'error': text}))) == 0
    assert not walls.ledger(tmp_path).exists()
    # Planted control: the same refusal with no door line is still a door-less wall.
    bare = hooked.split('\n', 1)[0]
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps({**payload, 'error': bare}))) == 0
    assert [one['remedy_present'] for one in _lines(tmp_path)] == [False]


def test_a_named_rule_in_a_foreign_denial_is_kept(tmp_path: Path) -> None:
    payload = {
        'session_id': SESSION,
        'cwd': str(tmp_path),
        'tool_response': {'stderr': 'PreToolUse:Bash hook error: OTHER-RULE: blocked', 'stdout': ''},
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['OTHER-RULE']


#: MEASURED: grep output quoting a docstring was recorded as a NEEDS-NEWEST-HEAD-ONLY wall.
_QUOTED_SOURCE = (
    'Exit code 1\n'
    'src/dev_lab/dev/forgesupersede.py:147:    NEEDS-NEWEST-HEAD-ONLY: a started task is never refused or blocked\n'
    '    NEEDS-NEWEST-HEAD-ONLY: the tip is blocked behind it'
)


#: MEASURED 2026-11-17: test output quoting a rule's refusal under test was recorded as three unremedied walls.
_QUOTED_REFUSAL = (
    'Exit code 1\n'
    'FAILED tests/test_x.py::test_budget - AssertionError\n'
    'HOOK-UNDER-FIVE-SECONDS: planted_slow ran past the hook budget; the call was refused\n'
)


@pytest.mark.parametrize(
    ('text', 'rules'),
    [
        (_QUOTED_SOURCE, []),  # an id inside ordinary tool output is not a refusal
        (_QUOTED_REFUSAL, []),  # a rule line under other output is quoted, not a refusal
        (
            _QUOTED_REFUSAL.replace('FAILED tests/test_x.py::test_budget - AssertionError\n', ''),
            ['HOOK-UNDER-FIVE-SECONDS'],
        ),
        ('PreToolUse:Bash hook error: OTHER-RULE: blocked -- quoted NEEDS-NEWEST-HEAD-ONLY', ['OTHER-RULE']),
        ("OTHER-RULE: refused -- a printer's own refusal line", ['OTHER-RULE']),
    ],
)
def test_only_a_refusal_line_records_a_wall_never_an_id_in_output(tmp_path: Path, text: str, rules: list[str]) -> None:
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_response': {'stderr': text, 'stdout': ''}}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    recorded = [line['rule'] for line in _lines(tmp_path)] if walls.ledger(tmp_path).exists() else []
    assert recorded == rules


def test_a_wall_line_keeps_its_redacted_cause_line(tmp_path: Path) -> None:
    """#825: the line keeps what the refusal SAID (its first line), an address or token masked, never the command."""
    said = (
        'Exit code 1\nImportError: cannot import name x for someone@example.org '
        'via ghp_abcdefghijklmnopqrstuvwxyz0123\nsecond line'
    )
    walls.record(tmp_path, rule='UNNAMED-IMPORTERROR', remedy=False, command='git commit -m s3cr3t', cause=said)
    (line,) = _lines(tmp_path)
    assert line['cause'].startswith('ImportError: cannot import name x')
    assert 'someone@example.org' not in line['cause']
    assert 'ghp_abcdefghijklmnopqrstuvwxyz0123' not in line['cause']
    assert 's3cr3t' not in walls.ledger(tmp_path).read_text(encoding='utf-8'), 'PLANTED: the command stays a digest'


def test_a_long_rule_id_in_a_cause_line_is_never_masked_as_a_token() -> None:
    """PLANTED CONTROL for the mask: an upper-case RULE-ID of 24+ characters is the cause, not a secret."""
    said = 'REFUSED: BASE-HOLDS-THE-MILESTONE: pr/x lacks v1.0.0'
    assert walls.cause_line(said) == said


def test_a_cause_line_is_capped() -> None:
    assert len(walls.cause_line('X' * 1000 + ' tail')) <= walls.CAUSE_CHARS


def test_a_foreign_denial_keeps_its_cause_line(tmp_path: Path) -> None:
    """The post-tool path records what the denial said, so an UNNAMED wall can be read afterwards."""
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'error': 'Permission to use Bash has been denied.'}
    walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload)))
    (line,) = _lines(tmp_path)
    assert line['cause'] == 'Permission to use Bash has been denied.'


@pytest.mark.parametrize(
    ('output', 'declared', 'rule'),
    [
        (
            '\n  REFUSED: BASE-HOLDS-THE-MILESTONE: pr/x lacks v1.0.0.\n    Door: forge sync\n',
            '',
            'BASE-HOLDS-THE-MILESTONE',
        ),
        ('x.py:1:1: F401 unused import', 'RUFF', 'RUFF'),
        ('no', '', 'milestone-base'),  # PLANTED: an output naming no rule keeps the row id
    ],
)
def test_a_hook_rows_wall_is_the_rule_its_refusal_names(output: str, declared: str, rule: str) -> None:
    """#870: a row id (`milestone-base`) is a table key; the rule its refusal line names is what a reader looks up."""
    assert walls.hook_rule('milestone-base', output, declared) == rule


def _committed(root: Path, when: str) -> None:
    env = {**os.environ, 'GIT_COMMITTER_DATE': when, 'GIT_AUTHOR_DATE': when}
    for argv in (
        ['init', '-q'],
        ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'c'],
    ):
        subprocess.run([GIT, '-C', str(root), *argv], check=True, env=env, capture_output=True, timeout=60)


@pytest.mark.parametrize(
    ('body', 'expected'),
    [
        ('standby: queue empty -- waiting on the integrator', True),
        ('[g · claude · lane]\n\n  standby: blocked on #42', True),
        ('the lane is on standby: no', False),
        ('Standby: capitalized is not the marker', False),
    ],
)
def test_a_standby_is_a_line_that_starts_with_the_one_family_marker(body: str, *, expected: bool) -> None:
    assert standby.MARKER == 'standby:'
    assert standby.posted(body) is expected


def test_a_fresh_standby_is_a_resting_state_the_stop_neither_blocks_nor_nags(tmp_path: Path) -> None:
    """STANDBY-IS-RESTING, planted both ways: the same unmet stop blocks without the standby and rests with it."""
    _committed(tmp_path, '2020-01-01T00:00:00+00:00')
    walls.record(tmp_path, rule='SOME-DOOR', command='x', remedy=False, session=SESSION)
    assert _stop(tmp_path) is not None
    walls.standby(tmp_path, issue='https://f.example/o/r/issues/15', session='another-session')
    assert _stop(tmp_path) is not None
    walls.standby(tmp_path, issue='https://f.example/o/r/issues/15', session=SESSION)
    assert walls.resting(tmp_path, SESSION)
    assert _stop(tmp_path) is None


def test_a_standby_older_than_the_last_commit_is_not_a_resting_state(tmp_path: Path) -> None:
    walls.record(tmp_path, rule='SOME-DOOR', command='x', remedy=False, session=SESSION)
    walls.standby(tmp_path, issue='https://f.example/o/r/issues/15', session=SESSION)
    _committed(tmp_path, '2090-01-01T00:00:00+00:00')
    assert not walls.resting(tmp_path, SESSION)
    assert _stop(tmp_path) is not None


#: MEASURED (v1 #1 comment 60309, WS5): a read-only ``Get-Content`` printed a module docstring about refusals.
_PRINTED_DOCSTRING = '"""The door.\n\nraises: refused -- a doorless refusal is a gap\n"""\nimport os\n'


@pytest.mark.parametrize(
    'response',
    [
        _PRINTED_DOCSTRING,  # a shell tool's successful output, handed back as text
        {'stdout': _PRINTED_DOCSTRING, 'stderr': ''},
    ],
)
def test_source_text_echoed_by_a_successful_tool_is_never_a_wall(tmp_path: Path, response: object) -> None:
    payload = {
        'session_id': SESSION,
        'cwd': str(tmp_path),
        'hook_event_name': 'PostToolUse',
        'tool_name': 'PowerShell',
        'tool_input': {'command': 'Get-Content src/x.py'},
        'tool_response': response,
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert not walls.ledger(tmp_path).exists()
    # Planted control: the same door line as a real denial envelope is still a wall.
    denied = {**payload, 'error': 'raises: refused -- a doorless refusal is a gap'}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(denied))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['UNNAMED-RAISES']


#: MEASURED on a consumer (its forum #1 65801, 66762, 66769): four successful reads, each recorded as a wall.
_SHOWN_SOURCE = (
    'commit 1b81bb3b\n\n    fix(walls): a refusal names its door\n\ndiff --git a/src/x.py b/src/x.py\n'
    '+    """Refuse a doorless write.\n+\n+    box: refused -- no room within the queue limit\n'
    '+    Raises: Refused -- the caller is denied; the door is `x --apply`.\n+    """\n'
    "+    assert said == 'REFUSED: GIT-STASH: refused; a stash hides work'\n"
    'GIT-STASH: refused; a stash hides work from every scan.\n'
)
_MERGE_TREE = (
    '3f2a9c1d0e\n100644 8d3d5a02 0\tsrc/dev_lab/dev/forgegates.py\n\n'
    "+    return Refusal(rule=RULE, door='forge pr ready', cause='blocked: not permitted')\n"
    'door=forge sync\nwalls: refused -- door= is required\n'
)
_NETVERB = (
    '[netverb] attempt 1/3: succeeded\n[netverb] git fetch origin: succeeded on the first attempt\n'
    'git push: REFUSED on attempt 3 with diagnosis auth -- the forge denied the credential\n'
    'netverb: refused -- a bare network verb\n'
)
_SOURCE_COMMENT = (
    '#: A refusal that names no door is a gap: `box: refused -- ...` is recorded as UNNAMED-BOX.\n'
    '# hook error: blocked, denied, not permitted\nPreToolUse:Bash hook error: OTHER-RULE: blocked\n'
    'OTHER-RULE: refused -- quoted\n'
)


@pytest.mark.parametrize(
    ('command', 'printed'),
    [
        ('git show HEAD', _SHOWN_SOURCE),
        ('git merge-tree --write-tree HEAD origin/integrate/main', _MERGE_TREE),
        ('python -m dev_lab.dev.netverb -- git fetch origin', _NETVERB),
        ('cat src/dev_lab/dev/walls.py', _SOURCE_COMMENT),
    ],
)
@pytest.mark.parametrize('where', ['text', 'stdout', 'stderr'])
def test_what_a_successful_command_printed_is_never_a_wall(
    tmp_path: Path, command: str, printed: str, where: str
) -> None:
    """A tool that SUCCEEDED refused nothing, whatever it printed and on whichever stream (git narrates on stderr).

    POSITIVE CONTROL: the same command FAILED on a refusal that names no door is a wall, recorded door-less.
    """
    responses = {
        'text': printed,
        'stdout': {'stdout': printed, 'stderr': ''},
        'stderr': {'stdout': '', 'stderr': printed},
    }
    payload = {
        'session_id': SESSION,
        'cwd': str(tmp_path),
        'hook_event_name': 'PostToolUse',
        'tool_name': 'Bash',
        'tool_input': {'command': command},
    }
    ran = {**payload, 'tool_response': responses[where]}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(ran))) == 0
    assert not walls.ledger(tmp_path).exists()
    failed = {**payload, 'hook_event_name': 'PostToolUseFailure', 'error': 'Exit code 1\nbox: refused -- no room'}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(failed))) == 0
    assert [(line['rule'], line['remedy_present']) for line in _lines(tmp_path)] == [('UNNAMED-BOX', False)]


#: MEASURED on a consumer (its forum #1 67589), the ROOT CAUSE: the door pattern's whitespace crossed a line.
_RAISES_THEN_REFUSED = '    Raises:\n        Refused: the write is outside every writable root.\n'


def test_a_door_line_is_one_line_never_two(tmp_path: Path) -> None:
    """``Raises:`` and an indented ``Refused:`` on the NEXT line are a docstring, not the door ``raises`` refusing.

    Judged where the text IS inspected (a failed call's error), so the pattern itself is what holds.
    POSITIVE CONTROL: the two words on ONE line are a door's refusal, recorded as UNNAMED-RAISES.
    """
    assert walls.rule_of(_RAISES_THEN_REFUSED) == 'UNNAMED-REFUSAL'
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'hook_event_name': 'PostToolUseFailure'}
    listing = {**payload, 'error': f'Exit code 1\ndef write(path):\n    """Write *path*.\n\n{_RAISES_THEN_REFUSED}'}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(listing))) == 0
    assert not walls.ledger(tmp_path).exists()
    one_line = {**payload, 'error': 'Exit code 1\nraises: refused -- the write is outside every writable root'}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(one_line))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['UNNAMED-RAISES']


#: SYNTHETIC, and NOT what Codex sends: a bridge-shaped payload that DOES state an exit status, nested in its
#: response. It pins what an explicit status means wherever a harness puts one; real Codex states none
#: (:func:`_codex_real`).
def _stated(command: str, exit_code: int, output: str, root: Path) -> dict[str, object]:
    return {
        'session_id': SESSION,
        'thread_id': SESSION,
        'cwd': str(root),
        'hook_event_name': 'PostToolUse',
        'tool_name': 'Bash',
        'tool_input': {'command': command},
        'tool_response': {'output': output, 'metadata': {'exit_code': exit_code, 'duration_seconds': 0.4}},
    }


def test_a_call_whose_payload_states_a_non_zero_status_is_a_failure_and_its_door_less_refusal_is_recorded(
    tmp_path: Path,
) -> None:
    """The event name says "PostToolUse"; the nested exit status says FAILED, and that is what is classified."""
    failed = _stated('python -m some.door', 1, 'box: refused -- no room within the queue limit\n', tmp_path)
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(failed))) == 0
    assert [(line['rule'], line['remedy_present']) for line in _lines(tmp_path)] == [('UNNAMED-BOX', False)]


@pytest.mark.parametrize('where', ['nested', 'response', 'top', 'text'])
def test_a_non_zero_exit_status_is_read_wherever_the_harness_puts_it(tmp_path: Path, where: str) -> None:
    said = 'box: refused -- no room within the queue limit'
    payload = _stated('python -m some.door', 0, said, tmp_path)
    payload['tool_response'] = {
        'nested': {'output': said, 'metadata': {'exit_code': 3}},
        'response': {'stdout': '', 'stderr': said, 'exitCode': 3},
        'top': {'stdout': said},
        'text': json.dumps({'output': said, 'metadata': {'exit_code': 3}}),
    }[where]
    if where == 'top':
        payload['exit_code'] = 3
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['UNNAMED-BOX']


@pytest.mark.parametrize('printed', [_SHOWN_SOURCE, _MERGE_TREE, _NETVERB, _SOURCE_COMMENT, _RAISES_THEN_REFUSED])
def test_a_call_whose_payload_states_exit_zero_is_a_success_whatever_it_printed(tmp_path: Path, printed: str) -> None:
    """An explicit exit 0 is a success on any event name: a source listing full of refusal words is output.

    PLANTED CONTROL: a payload that states a NON-ZERO status reads the same door line as a refusal.
    """
    for payload in (
        _stated('git show HEAD', 0, printed, tmp_path),
        {**_stated('git show HEAD', 0, printed, tmp_path), 'hook_event_name': ''},
        {
            **_stated('git show HEAD', 0, '', tmp_path),
            'tool_response': {'stdout': '', 'stderr': printed, 'exit_code': 0},
        },
    ):
        assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
        assert not walls.ledger(tmp_path).exists()
    failed = {
        'session_id': SESSION,
        'cwd': str(tmp_path),
        'tool_response': {'stderr': 'box: refused -- x', 'exit_code': 2},
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(failed))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['UNNAMED-BOX']


#: The shape Codex 0.172.0 really hands a PostToolUse hook for a shell call, built from its SOURCE at tag rust-v0.172.0
#: (codex-rs/hooks/src/events/post_tool_use.rs ``command_input`` for the fields, codex-rs/core/src/tools/context.rs
#: ``post_tool_use_response`` for the response) and passed through the bridge adapter: ``tool_response`` is ONE SCALAR
#: STRING, the command's output, and NO exit status is anywhere. Not a recorded payload: none is persisted.
def _codex_real(command: str, output: str, root: Path) -> dict[str, object]:
    return {
        'session_id': SESSION,
        'turn_id': 'turn-1',
        'transcript_path': None,
        'cwd': str(root),
        'hook_event_name': 'PostToolUse',
        'model': 'a-model',
        'permission_mode': 'default',
        'tool_name': 'Bash',
        'tool_input': {'command': command},
        'tool_response': output,
        'tool_use_id': 'call-1',
    }


#: Every false positive collected so far, as a statusless listing prints it (each constructed from its report).
_UNKNOWN_QUIET = {
    'docstring': _SHOWN_SOURCE,
    'two-line docstring': _RAISES_THEN_REFUSED,
    'declaration': "REFUSED: Final = 'refused'\nDENIED: Final = 'denied'\nBLOCKED: tuple[str, ...] = ('blocked',)\n",
    'signature continuation': 'def admit(\n    door: str,\n    refused: bool = False,\n) -> Refusal:\n',
    'branch delimiter': '<<<<<<< HEAD\nbox: refused -- ours\n=======\nbox: denied -- theirs\n>>>>>>> pr/toolchain/x\n',
    'comment': _SOURCE_COMMENT,
    'import': 'from dev_lab.dev.walls import refused, refused_text\nimport refused\nwalls: refused -- quoted\n',
    'netverb narration': _NETVERB,
    'merge-tree': _MERGE_TREE,
    'review verdict line': 'FIRST-REVIEW: land -- the seat approves\nfindings: none\n',
    'review verdict describing a refusal': 'FIRST-REVIEW: fix -- the earlier mesh was refused\n',
    'review findings quote a refusal': '\r\nFIRST-REVIEW: land\r\nfindings: the previous request was refused\r\n',
    'next verdict word': 'FIRST-REVIEW: changes -- the push was refused twice\nfindings: one\n',
    'fenced refusal in findings': 'findings:\n```\n[githooks] pre-commit: refused -- no venv\n```\n',
    'fenced rule line': '```text\nOTHER-RULE: refused -- quoted by the reviewer\n```\nfindings: none\n',
    'quoted refusal in findings': 'findings:\n> [githooks] pre-push: refused -- quoted\n',
}


def test_a_refusal_quoted_in_a_failed_calls_output_is_data(tmp_path: Path) -> None:
    """A fenced or ``>``-quoted refusal is what the output QUOTES, even when the call failed.

    PLANTED CONTROL: the same line unquoted in a failed call is recorded.
    """
    quoted = 'review: 2 findings\n```\nbox: refused -- no room\n```\n> box: refused -- no room\n'
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(_stated('x', 1, quoted, tmp_path)))) == 0
    assert not walls.ledger(tmp_path).exists()
    plain = _stated('x', 1, 'box: refused -- no room\n', tmp_path)
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(plain))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['UNNAMED-BOX']


@pytest.mark.parametrize('kind', sorted(_UNKNOWN_QUIET))
def test_a_statusless_codex_call_is_unknown_and_nothing_is_inferred_from_what_it_printed(
    tmp_path: Path, kind: str
) -> None:
    """No status is stated, so exit 0 and non-zero look alike: free-form output is never read as a refusal."""
    payload = _codex_real('git show HEAD', _UNKNOWN_QUIET[kind], tmp_path)
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert not walls.ledger(tmp_path).exists()


@pytest.mark.parametrize(
    ('said', 'rule'),
    [
        ('OTHER-RULE: refused -- a family refusal that names no door', 'OTHER-RULE'),
        ('PreToolUse:Bash hook error: OTHER-RULE: blocked', 'OTHER-RULE'),
        ('LANDING-NEEDS-FIRST-REVIEW-ANSWERED: refused -- unresolved review', 'LANDING-NEEDS-FIRST-REVIEW-ANSWERED'),
        ('[githooks] pre-commit: refused -- the checkout has no venv of its own', 'UNNAMED-REFUSAL'),
    ],
)
def test_a_statusless_codex_call_still_records_a_structured_family_refusal_with_no_door(
    tmp_path: Path, said: str, rule: str
) -> None:
    """The family's own refusal lines have a fixed form, and that form alone is read when the outcome is unknown.

    PLANTED CONTROLS: the same rule line BELOW other output is a quotation; a door's bare ``<door>: refused`` line is a
    heuristic, read only from a call that states it failed.
    """
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(_codex_real('git commit -m x', said, tmp_path)))) == 0
    assert [(line['rule'], line['remedy_present']) for line in _lines(tmp_path)] == [(rule, False)]
    walls.ledger(tmp_path).unlink()
    for quiet in (
        f'src/x.py:3: a line of output\n{said.replace("[githooks]", " [githooks]")}',
        'box: refused -- no room',
    ):
        payload = _codex_real('git commit -m x', quiet, tmp_path)
        assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
        assert not walls.ledger(tmp_path).exists(), quiet


@pytest.mark.parametrize(
    'payload',
    [
        {'exit_code': 1, 'tool_response': 'box: refused -- no room within the queue limit'},
        {'error': '', 'tool_response': {'output': 'box: refused -- no room', 'metadata': {'exit_code': 1}}},
    ],
)
def test_a_scalar_response_beside_a_status_and_an_empty_error_lose_nothing(tmp_path: Path, payload: dict) -> None:
    """REVIEW, two red controls: a top-level status beside a SCALAR response; an EMPTY ``error`` over a nested one."""
    stated = {'session_id': SESSION, 'cwd': str(tmp_path), 'hook_event_name': 'PostToolUse', **payload}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(stated))) == 0
    assert [(line['rule'], line['remedy_present']) for line in _lines(tmp_path)] == [('UNNAMED-BOX', False)]


#: LIVE 2026-12-02: the typecheck's PASS line, leading a failed call's text whose later output said "refused".
_RATCHET_AT_RECORD = 'TYPES-RATCHET: 4648 type error(s), every owner at its record'


@pytest.mark.parametrize(
    'payload_of',
    [
        lambda root: _stated('verify', 1, f'{_RATCHET_AT_RECORD}\n1 failed: test_x asserts a door is refused\n', root),
        lambda root: _codex_real('typecheck', f'{_RATCHET_AT_RECORD}\nnothing refused\n', root),
    ],
)
def test_a_rule_line_reporting_a_pass_is_never_a_wall(tmp_path: Path, payload_of) -> None:
    """A rule line is a wall only when IT carries a denial; a ratchet at its record refused nothing."""
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload_of(tmp_path)))) == 0
    assert not walls.ledger(tmp_path).exists()
    denied = _stated('verify', 1, 'TYPES-RATCHET: refused -- 4649 type error(s), above the record\n', tmp_path)
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(denied))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['TYPES-RATCHET']  # PLANTED CONTROL


#: LIVE 2026-12-03 (consumer #2346): cargolints' CLEAN line, above an unrelated gate's refusal in a failed verify.
_RUST_LINTS_CLEAN = 'RUST-LINTS: every workspace holds the family lints and every member inherits them'


def test_a_clean_rule_line_never_names_the_wall_another_gate_refused(tmp_path: Path) -> None:
    """The wall is the line that DENIES: a pass summary above another gate's refusal is not that gate's rule."""
    unrelated = f'{_RUST_LINTS_CLEAN}\nbox: refused -- no room within the queue limit\n'
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(_stated('verify', 1, unrelated, tmp_path)))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['UNNAMED-BOX']
    walls.ledger(tmp_path).unlink()
    denied = f'{_RUST_LINTS_CLEAN}\nRUST-LINTS: refused -- crate x does not inherit\nbox: refused -- full\n'
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(_stated('verify', 1, denied, tmp_path)))) == 0
    assert [line['rule'] for line in _lines(tmp_path)] == ['RUST-LINTS']  # PLANTED CONTROL


#: LIVE 2026-12-02: a rule id quoted from a peer's report inside an Agent prompt the session wrote.
_QUOTED = 'SCRATCH-IS-NEVER-COMMITTED: refused -- the peer reported scratch/probe.py staged'


@pytest.mark.parametrize(
    'extra',
    [
        {'tool_response': f'{_QUOTED}\nfix it'},
        {'tool_response': {'output': f'{_QUOTED}\nfix it', 'exit_code': 1}},
        {'error': f'{_QUOTED}\nfix it'},
    ],
)
def test_text_the_session_wrote_is_never_a_refusal(tmp_path: Path, extra: dict) -> None:
    """Only tool OUTPUT refuses: a line the session's own input carries (an Agent prompt) is its own words."""
    payload = {
        'session_id': SESSION,
        'cwd': str(tmp_path),
        'tool_name': 'Agent',
        'tool_input': {'description': 'fix scratch', 'prompt': f'{_QUOTED}\nfix it'},
        **extra,
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert not walls.ledger(tmp_path).exists()


def test_the_stop_quotes_each_open_walls_refusal_text_tool_and_time(tmp_path: Path) -> None:
    """MEASURED 2026-12-07: an UNNAMED-REFUSAL wall no session could trace: the notice named only the rule."""
    payload = {
        'session_id': SESSION,
        'cwd': str(tmp_path),
        'tool_name': 'Bash',
        'tool_input': {'command': 'x'},
        'error': 'PreToolUse:Bash hook error: some plugin said no -- blocked',
    }
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    (line,) = _lines(tmp_path)
    assert (line['rule'], line['tool']) == ('UNNAMED-REFUSAL', 'Bash')
    reason = str((_stop(tmp_path) or {})['reason'])
    assert 'UNNAMED-REFUSAL' in reason
    assert 'some plugin said no -- blocked' in reason
    assert 'tool Bash' in reason
    assert str(line['ts']) in reason


_HARNESS_SLEEP_BLOCK = (
    'Blocked: sleep 60 followed by: tail -30 out.txt. To wait for a condition, use Monitor with an until-loop '
    '(e.g. `until <check>; do sleep 2; done`). To wait for a command you started, use run_in_background: true. '
    'Do not chain shorter sleeps to work around this block.'
)


@pytest.mark.parametrize('text', [_HARNESS_SLEEP_BLOCK, f'<tool_use_error>{_HARNESS_SLEEP_BLOCK}</tool_use_error>'])
def test_the_harness_foreground_sleep_block_is_excluded_with_a_named_reason(tmp_path: Path, text: str) -> None:
    """The harness's own sleep block is no dev-lab wall: dev-lab cannot change it, and it names its own door."""
    assert walls.harness_exclusion(text)
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_name': 'Bash', 'error': text}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert not walls.ledger(tmp_path).exists()


@pytest.mark.parametrize(
    'command',
    ['git worktree add -b pr/t/x .claude/worktrees/x origin/main', 'git -C repo checkout main', 'git switch x'],
)
def test_a_tree_command_that_ran_out_of_space_is_answered_with_the_tree_doors(
    tmp_path: Path, command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """ENOSPC on a worktree add or checkout names the volume and the doors that free trees."""
    error = 'Exit code 128\nfatal: could not write new index file: No space left on device'
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_name': 'Bash', 'tool_input': {'command': command}}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps({**payload, 'error': error}))) == 0
    said = capsys.readouterr()
    shown = said.out + said.err
    assert 'DISK-FULL: ' in shown
    assert '-m dev_lab.dev.worktrees --prune' in shown
    assert '--reap-orphans' in shown


def test_a_full_volume_outside_a_tree_command_is_not_answered_with_the_tree_doors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    error = 'Exit code 1\nNo space left on device'
    payload = {'session_id': SESSION, 'cwd': str(tmp_path), 'tool_name': 'Bash', 'tool_input': {'command': 'cp a b'}}
    assert walls.main(['post-tool'], stdin=io.StringIO(json.dumps({**payload, 'error': error}))) == 0
    said = capsys.readouterr()
    assert '--reap-orphans' not in said.out + said.err
