"""RECORDS-NEVER-LAND-IN-SCRATCH (PROPOSED): a record written under scratch/ is refused, by Write/Edit and by shell.

User-flagged gap 2026-12-04: handoffs, notes, ruling drafts, logs, queues and poll state piled up in a consumer's
scratch/ (about 700 MB from many seats) and are lost when it is cleared. Planted controls on both halves: a one-off
experiment (code, its csv output) stays admitted, and the same record under output/logs or .claude/memory is admitted.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import cast

import pytest

from dev_lab.dev import scratchrecords
from dev_lab.dev._deny_scratchrecord_row import RECORDS_NEVER_LAND_IN_SCRATCH
from dev_lab.dev.codeplace import main as write_hook
from dev_lab.dev.scratchrecords import DOOR, RULE_ID, judge, record_kind, refuse_record_in_scratch


@pytest.fixture(autouse=True)
def _outside_every_write_prone_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pytest's tmp_path lives in the OS temp dir, a WRITES-STAY-IN-THE-TREE root; that rule has its own tests."""
    monkeypatch.setattr('dev_lab.dev.codeplace.refuse_outside_tree', lambda _path: None)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    (tmp_path / '.git').mkdir()
    (tmp_path / 'scratch').mkdir()
    return tmp_path


@pytest.mark.parametrize(
    ('name', 'record'),
    [
        ('f2-verify.log', True),
        ('events.jsonl', True),
        ('w-walls.md', True),
        ('WS5-handoff.txt', True),
        ('session-notes.txt', True),
        ('d500-ruling-draft.txt', True),
        ('merge_queue.json', True),
        ('poll_state.json', True),
        ('Handoff.JSON', True),
        # planted controls: code is an experiment whatever its name; an experiment's own data is no record
        ('state_probe.py', False),
        ('queue_bench.rs', False),
        ('run.sh', False),
        ('out.csv', False),
        ('field.png', False),
        ('issue-1467.txt', False),
    ],
)
def test_a_record_is_told_by_its_extension_and_name(name: str, *, record: bool) -> None:
    assert (record_kind(name) is not None) is record, name


@pytest.mark.parametrize(
    ('rel', 'refused'),
    [
        ('scratch/handoff.md', True),
        ('scratch/probe/run.log', True),
        ('scratch/ws5/poll_state.json', True),
        ('.claude/worktrees/lane/scratch/notes.txt', True),
        ('scratch/probe/run.py', False),
        ('scratch/probe/out.csv', False),
        ('scratch/README.md', False),
        ('output/logs/26/12/04/merge/run.log', False),
        ('.claude/memory/2026/12/04/handoff.md', False),
        ('docs-src/dev/notes.md', False),
    ],
)
def test_the_write_half_refuses_a_record_only_under_scratch(checkout: Path, rel: str, *, refused: bool) -> None:
    lane = checkout / '.claude' / 'worktrees' / 'lane'
    (lane / '.git').mkdir(parents=True)
    reason = refuse_record_in_scratch(checkout / rel)
    assert (reason is not None) is refused, rel
    if reason is not None:
        assert reason.startswith(f'{RULE_ID}: ')
        assert 'output/logs/' in reason
        assert '.claude/memory/' in reason
        assert 'Door: ' in reason


def test_a_repo_declaring_another_scratch_is_judged_on_its_own(checkout: Path) -> None:
    (checkout / 'layout.toml').write_text("scratch = 'tmpwork/'\n", encoding='utf-8')
    assert refuse_record_in_scratch(checkout / 'tmpwork' / 'notes.md') is not None
    assert refuse_record_in_scratch(checkout / 'scratch' / 'notes.md') is None


def test_the_write_hook_denies_a_record_under_scratch(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = json.dumps({'tool_name': 'Write', 'tool_input': {'file_path': str(checkout / 'scratch' / 'handoff.md')}})
    assert write_hook(stdin=io.StringIO(bad)) == 0
    decision = json.loads(capsys.readouterr().out)['hookSpecificOutput']
    assert decision['permissionDecision'] == 'deny'
    assert RULE_ID in decision['permissionDecisionReason']
    good = json.dumps({'tool_name': 'Write', 'tool_input': {'file_path': str(checkout / 'scratch' / 'p' / 'a.py')}})
    assert write_hook(stdin=io.StringIO(good)) == 0
    out = capsys.readouterr().out
    assert RULE_ID not in out


def _payload(command: str, cwd: Path) -> dict[str, object]:
    return {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd)}


@pytest.mark.parametrize(
    'command',
    [
        'echo x >> scratch/probe/out.txt',
        'echo x > scratch/ws5-handoff.txt',
        'pytest 2>&1 | tee scratch/f2-verify.log',
        'cat notes | tee -a scratch/queue.txt',
        'cd scratch && echo hi >> seen.txt',
        "cat <<'EOF' > scratch/c2033.md\n[WS5] fix pushed\nEOF",
        'Add-Content -Path scratch\\seen.txt -Value x',
        "timeout 5m bash -c 'run >> scratch/probe/poll.txt'",
    ],
)
def test_the_shell_half_refuses_a_record_or_an_append_under_scratch(checkout: Path, command: str) -> None:
    reason = judge(_payload(command, checkout))
    assert reason is not None, command
    assert reason.startswith(f'{RULE_ID}: ')
    assert 'output/logs/' in reason


@pytest.mark.parametrize(
    'command',
    [
        'python scratch/probe/run.py > scratch/probe/out.csv',
        "cat <<'EOF' > scratch/probe/state_probe.py\nprint(1)\nEOF",
        'echo x > output/logs/26/12/04/run/run.log',
        'echo x >> output/logs/26/12/04/run/events.jsonl',
        'cat scratch/notes.md',
        'echo x > .claude/memory/2026/12/04/notes.md',
        'cp scratch/a.py src/pkg/a.py',
    ],
)
def test_the_shell_half_admits_an_experiment_and_a_record_in_its_home(checkout: Path, command: str) -> None:
    assert judge(_payload(command, checkout)) is None, command


def test_the_judge_cli_exits_1_with_the_refusal_and_0_otherwise(checkout: Path) -> None:
    out = io.BytesIO()
    payload = json.dumps(_payload('echo x >> scratch/q.txt', checkout)).encode()
    assert scratchrecords.main(['--admit'], stdin=io.BytesIO(payload), stdout=out) == 1
    assert out.getvalue().decode().startswith(RULE_ID)
    payload = json.dumps(_payload('echo x > scratch/p/out.csv', checkout)).encode()
    assert scratchrecords.main(['--admit'], stdin=io.BytesIO(payload), stdout=io.BytesIO()) == 0


def test_the_prefilter_fires_on_every_refused_shape_and_is_a_cheap_gate() -> None:
    row = RECORDS_NEVER_LAND_IN_SCRATCH
    pattern = re.compile(str(row['pattern']))
    assert row['asks'] == scratchrecords.__name__
    for command in cast('tuple[str, ...]', row['refuses']):
        assert pattern.search(command), command
    assert not pattern.search('git status'), 'a line naming no scratch starts no interpreter'
    assert not pattern.search('echo x > output/logs/26/12/04/run/run.log')


def test_every_write_refusal_a_forge_body_file_meets_names_the_stdin_door() -> None:
    """A forge body file has no admitted home, so every write refusal it meets names stdin.

    MEASURED on a consumer: a board-comment body was refused in scratch/, output/logs and the job temp dir, and no
    refusal named the door that needs no file -- ``--body-file -`` (stdin).
    """
    from dev_lab.dev._deny_report_row import REPORTS_LIVE_IN_MEMORY  # noqa: PLC0415
    from dev_lab.dev._deny_writeroots_row import WRITES_STAY_IN_THE_TREE  # noqa: PLC0415

    for row in (RECORDS_NEVER_LAND_IN_SCRATCH, REPORTS_LIVE_IN_MEMORY, WRITES_STAY_IN_THE_TREE):
        assert '--body-file -' in str(row['remedy']), row['remedy']


def test_the_scratch_door_sends_a_pr_body_to_stdin_never_to_a_log_kind() -> None:
    """#1995: the scratch wall's door sent a PR body to output/logs/<kind>/, where DECLARED-LAYOUT then refused it.

    A forge body is text sent, not a record: the door names stdin for every forge verb that takes a body, first.
    """
    for verb in ('pr create', 'pr edit <N>', 'issue create', 'issue comment <N>'):
        assert verb in DOOR, DOOR
    assert DOOR.index('--body-file -') < DOOR.index('output/logs/'), 'the body door comes before the record homes'
    assert 'never a file kept' in DOOR
