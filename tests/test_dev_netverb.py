"""``dev_lab.dev.netverb`` -- the retry loop driven against REAL subprocesses, both directions.

NOTHING UNDER TEST IS MOCKED. Every case below runs a real interpreter as a real child process,
which is the only shape that can fail for the right reason: the thing being claimed is what the loop
does with a process's exit code and output, and a fake process can be made to agree with any
implementation. The ONE substitution is ``sleep`` -- the clock is not the subject, and a suite that
really waited three seconds per retry would be nine seconds of nothing per case.

THE ATTEMPT COUNT IS ASSERTED FROM THE CHILD'S OWN SIDE, through a counter file each invocation
increments. That is the whole point of the non-retryable case: an implementation that retried a
rejected ref and happened to fail identically would produce an identical REPORT, so only a count the
CHILD kept can tell "it was not retried" from "it was retried and lost again".

BOTH DIRECTIONS, EVERYWHERE. A failure that clears is retried and reported RECOVERED; a failure that
does not clear stops at the bound; a refusal stops at ONE; a success is not retried at all. And the
classification table is driven from both ends -- every retryable row, every permanent row -- with a
floor under the scan so a table that went empty cannot read as green.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dev_lab.dev import _netverb_diverged, forge, hook_install, netverb, taskpublish
from dev_lab.dev._dep_network import run_change
from dev_lab.dev._netverb_argv import NotANetworkVerb, is_network_verb, spelled
from dev_lab.dev._netverb_rows import ROWS
from dev_lab.dev.netverb import (
    DEFAULT_ATTEMPTS,
    Attempt,
    Diagnosis,
    Disposition,
    classify,
    is_retryable,
    main,
    run_network_verb,
)

#: FLOORS. The table is the thing this module's judgment lives in, so a scan of it that reached
#: nothing must not read as agreement. MEASURED 2026-09-17: 5 rows, 38 patterns.
ROW_FLOOR = 4
PATTERN_FLOOR = 20

#: A message that is in no row, so it exercises the UNCLASSIFIED default rather than a pattern.
UNMEASURED = 'fatal: the weather over the datacenter was unfavorable'


class _Clock:
    """A backoff recorder. Substituted for ``time.sleep`` only -- the command is always real."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def _child(
    tmp_path: Path, *, fails: int, message: str, stream: str = 'stderr', code: int = 1
) -> tuple[list[str], Path]:
    """A real command that fails *fails* times and then succeeds, counting its own invocations.

    Returns the argv and the counter path, so a test asserts how many times the CHILD ran rather
    than how many attempts the loop says it made.
    """
    counter = tmp_path / f'count-{fails}-{stream}-{code}.txt'
    script = tmp_path / f'child-{fails}-{stream}-{code}.py'
    script.write_text(
        'import pathlib, sys\n'
        'counter = pathlib.Path(sys.argv[1])\n'
        'seen = int(counter.read_text()) if counter.exists() else 0\n'
        'counter.write_text(str(seen + 1))\n'
        f'if seen < {fails}:\n'
        f'    sys.{stream}.write({message!r})\n'
        f'    sys.exit({code})\n'
        'sys.exit(0)\n',
        encoding='utf-8',
    )
    return [sys.executable, str(script), str(counter)], counter


def _ran(counter: Path) -> int:
    return int(counter.read_text(encoding='utf-8')) if counter.exists() else 0


def test_a_transient_that_clears_is_retried_and_reported_as_RECOVERED(tmp_path: Path) -> None:
    """FAILS TWICE, THEN SUCCEEDS -- the 2026-08-21 incident, reproduced as a process."""
    clock = _Clock()
    argv, counter = _child(tmp_path, fails=2, message='fatal: Authentication failed for the forge\n')
    report = run_network_verb(argv, backoff_s=0.0, sleep=clock)
    assert _ran(counter) == 3, 'the child itself must record three real invocations'
    assert report.ok
    assert report.attempt_count == 3
    assert report.disposition is Disposition.RECOVERED
    assert [a.diagnosis for a in report.attempts] == [
        Diagnosis.TRANSIENT,
        Diagnosis.TRANSIENT,
        Diagnosis.SUCCEEDED,
    ]
    assert len(clock.waits) == 2, 'one backoff per retry, and none after the success'
    assert 'RECOVERED' in report.remedy
    assert 'no action is needed' in report.remedy


def test_a_transient_that_never_clears_STOPS_at_the_bound(tmp_path: Path) -> None:
    """The other half: bounded means bounded, and the report says it gave up rather than "blocked"."""
    clock = _Clock()
    argv = _varying_child(tmp_path, 'fatal: unable to access the forge: Connection reset')
    report = run_network_verb(argv, attempts=DEFAULT_ATTEMPTS, backoff_s=0.0, sleep=clock)
    assert report.attempt_count == DEFAULT_ATTEMPTS, 'it must stop at the bound, not loop'
    assert report.disposition is Disposition.EXHAUSTED
    assert report.diagnosis is Diagnosis.TRANSIENT
    assert not report.ok
    assert report.returncode == 1
    assert 'gave up after 3 of 3' in report.remedy
    assert 'report it' in report.remedy
    assert len(clock.waits) == DEFAULT_ATTEMPTS - 1, 'no backoff after the last attempt'


def _varying_child(tmp_path: Path, message: str) -> list[str]:
    """A real command failing with *message* and a word that changes per attempt, so no two outputs match."""
    script = tmp_path / 'varying.py'
    script.write_text(
        'import pathlib, sys\n'
        'counter = pathlib.Path(sys.argv[1])\n'
        'seen = int(counter.read_text()) if counter.exists() else 0\n'
        'counter.write_text(str(seen + 1))\n'
        f'sys.stderr.write({message!r} + " via mirror " + "abcdef"[seen] + "\\n")\n'
        'sys.exit(1)\n',
        encoding='utf-8',
    )
    return [sys.executable, str(script), str(tmp_path / 'varying-count.txt')]


def test_an_identical_failure_every_attempt_is_PERSISTENT_and_shows_its_output(tmp_path: Path) -> None:
    """forge-a1 2026-12-07: `uv lock` failed the same way three times and was reported "transient", output unseen.

    Identical answers on every allowed attempt are the evidence that a retry does not change it: the diagnosis is
    persistent, the run is refused rather than exhausted, and the remedy carries what the command said.
    """
    message = (
        'error: Failed to fetch: `https://forge.example/team/lib.git`\n'
        "fatal: could not read Username for 'https://forge.example': terminal prompts disabled\n"
    )
    argv, counter = _child(tmp_path, fails=99, message=message)
    report = run_network_verb(argv, attempts=DEFAULT_ATTEMPTS, backoff_s=0.0, sleep=_Clock())
    assert _ran(counter) == DEFAULT_ATTEMPTS, 'every attempt still runs: one could have cleared'
    assert [a.diagnosis for a in report.attempts] == [Diagnosis.TRANSIENT] * DEFAULT_ATTEMPTS
    assert report.diagnosis is Diagnosis.PERSISTENT
    assert report.disposition is Disposition.REFUSED
    assert 'diagnosis persistent' in report.remedy
    assert 'looks transient' not in report.remedy
    assert 'terminal prompts disabled' in report.remedy, 'the output is shown'
    assert 'Failed to fetch' in report.remedy


def test_a_single_allowed_attempt_is_never_called_persistent(tmp_path: Path) -> None:
    argv, _ = _child(tmp_path, fails=99, message='fatal: Connection reset\n')
    assert run_network_verb(argv, attempts=1, backoff_s=0.0, sleep=_Clock()).diagnosis is Diagnosis.TRANSIENT


def test_fetch_origin_giving_up_keeps_gits_exit_and_masked_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLANTED CONTROL (a consumer's fetch report): a fake git fails three times; the OSError names the cause.

    The final message carries the last exit code and git's distinctive stderr line, and masks the
    token riding in the remote URL and the ``Authorization`` header -- still exactly three attempts.
    """
    planted = 'sekrit-tok-123'  # interpolated, so the planted secret is never a literal credential URL
    said = (
        f'fatal: unable to access https://oauth2:{planted}@forge.example/o/r.git/: '
        'PLANTED-CAUSE-1942 Connection reset\nAuthorization: token sekrit-hdr-456\n'
    )
    argv, counter = _child(tmp_path, fails=99, message=said, code=128)
    real = netverb.run_network_verb

    def fake_git(_argv: list[str], *, cwd: Path, timeout: float, deadline: float | None) -> netverb.Report:
        return real(argv, backoff_s=0.0, sleep=_Clock(), cwd=cwd, timeout=timeout, deadline=deadline)

    monkeypatch.setattr(netverb, 'run_network_verb', fake_git)
    with pytest.raises(OSError, match='REFUSED on attempt 3 with diagnosis persistent') as raised:
        forge.fetch_origin(tmp_path)
    message = str(raised.value)
    assert _ran(counter) == DEFAULT_ATTEMPTS
    assert 'final exit 128' in message
    assert 'PLANTED-CAUSE-1942' in message
    assert 'sekrit' not in message
    assert 'https://***@forge.example' in message


@pytest.mark.parametrize(
    ('message', 'stream', 'expected'),
    [
        (' ! [rejected]        main -> main (non-fast-forward)\n', 'stderr', Diagnosis.REF_REJECTED),
        ('remote: error: 403 Forbidden: protected branch\n', 'stderr', Diagnosis.FORGE_REFUSED),
        ('[gate] the pre-push hook refused this push\n', 'stdout', Diagnosis.HOOK_REFUSED),
        ('fatal: Repository not found\n', 'stderr', Diagnosis.REMOTE_ABSENT),
        # git 2.42 on Linux (Ada, 2026-10-19), cloning a local path that holds no repository
        ("fatal: repository 'nf/not-a-forge' does not exist\n", 'stderr', Diagnosis.REMOTE_ABSENT),
        (
            'ERROR: Repository not found.\nfatal: Could not read from remote repository.\n',
            'stderr',
            Diagnosis.REMOTE_ABSENT,
        ),
    ],
)
def test_a_non_retryable_failure_is_reported_on_the_FIRST_attempt(
    tmp_path: Path, message: str, stream: str, expected: Diagnosis
) -> None:
    """ZERO RETRIES, asserted as a COUNT.

    A refusal repeats identically -- measured 2026-09-17, a pre-push hook printed the same refusal
    three times -- so an implementation that retried it would produce the same final report. Only
    the child's own counter separates the two, which is why it is the assertion that matters here.
    The hook row is driven on STDOUT on purpose: a hook writes its verdict there while git writes
    its failure to stderr, and a classifier reading one stream is blind to the other.
    """
    clock = _Clock()
    argv, counter = _child(tmp_path, fails=99, message=message, stream=stream)
    report = run_network_verb(argv, backoff_s=0.0, sleep=clock)
    assert _ran(counter) == 1, f'{expected.value} was retried; the whole point is that it is not'
    assert report.attempt_count == 1
    assert report.diagnosis is expected
    assert report.disposition is Disposition.REFUSED
    assert clock.waits == [], 'a refusal must not even pay the backoff'
    assert 'retrying cannot change this answer' in report.remedy


_GITHOOKS_REFUSAL = (
    '\n  REFUSED: PUBLISH-IS-THE-LOCAL-REF: main is published only from the local branch main, not 40621a5\n'
    '  Remedy: merge into main and push `main`.\n'
    '[githooks] pre-push: 1 hook(s) failed: session-branch\n'
    "error: failed to push some refs to 'origin'\n"
)


def test_the_githooks_runners_pre_push_refusal_is_not_retried_and_reports_the_hooks_remedy(tmp_path: Path) -> None:
    """THE INCIDENT (2026-10-13): this exact shape read UNCLASSIFIED and was retried three times."""
    clock = _Clock()
    argv, counter = _child(tmp_path, fails=99, message=_GITHOOKS_REFUSAL, stream='stderr')
    report = run_network_verb(argv, backoff_s=0.0, sleep=clock)
    assert _ran(counter) == 1
    assert report.diagnosis is Diagnosis.HOOK_REFUSED
    assert report.disposition is Disposition.REFUSED
    assert 'REFUSED: PUBLISH-IS-THE-LOCAL-REF' in report.remedy
    assert 'Remedy: merge into main' in report.remedy


_RULE_DOOR_REFUSAL = (
    'SESSION-COMMITS-UNDER-ITS-TASK: integrate/main names a task the task ledger does not hold open: closed.\n'
    'Door: python -m dev_lab.dev.task open <slug>.\n'
    '[githooks] pre-push: 1 hook(s) failed: task-bound\n'
    "error: failed to push some refs to 'origin'\n"
)


def test_a_hook_refusal_in_the_rule_and_door_shape_reaches_the_remedy(tmp_path: Path) -> None:
    """A hook writing `<RULE>: cause` and `Door: ...` is quoted in the remedy, with the refusing hook's id.

    MEASURED in a consumer (2026-12-01): a lease delete was refused that way and the remedy read only "read the
    output and fix what was refused" -- with no output, no cause and no door.
    """
    argv, _counter = _child(tmp_path, fails=99, message=_RULE_DOOR_REFUSAL, stream='stderr')
    report = run_network_verb(argv, backoff_s=0.0, sleep=_Clock())
    assert report.diagnosis is Diagnosis.HOOK_REFUSED
    assert 'SESSION-COMMITS-UNDER-ITS-TASK: integrate/main names a task' in report.remedy
    assert 'Door: python -m dev_lab.dev.task open' in report.remedy
    assert 'failed: task-bound' in report.remedy


def test_a_command_that_succeeds_is_not_retried_at_all(tmp_path: Path) -> None:
    """The cheapest direction, and the one a broken loop breaks first."""
    clock = _Clock()
    argv, counter = _child(tmp_path, fails=0, message='')
    report = run_network_verb(argv, backoff_s=0.0, sleep=clock)
    assert _ran(counter) == 1
    assert report.ok
    assert report.disposition is Disposition.SUCCEEDED
    assert report.diagnosis is Diagnosis.SUCCEEDED
    assert clock.waits == []


def test_an_unmeasured_failure_is_retried_and_named_UNCLASSIFIED(tmp_path: Path) -> None:
    """The default is RETRYABLE and SAYS SO -- a shape nobody measured is not a shape we refuse."""
    clock = _Clock()
    argv, counter = _child(tmp_path, fails=99, message=UNMEASURED + '\n')
    report = run_network_verb(argv, attempts=2, backoff_s=0.0, sleep=clock)
    assert _ran(counter) == 2
    assert report.diagnosis is Diagnosis.UNCLASSIFIED
    assert report.disposition is Disposition.EXHAUSTED


def test_the_wall_terminates_an_attempt_and_the_next_one_still_runs(tmp_path: Path) -> None:
    """COMPOSITION WITH ``bounded``: a hung attempt is a TIMED_OUT attempt, and it is retryable."""
    clock = _Clock()
    script = tmp_path / 'hang.py'
    script.write_text(
        'import pathlib, sys, time\n'
        'counter = pathlib.Path(sys.argv[1])\n'
        'seen = int(counter.read_text()) if counter.exists() else 0\n'
        'counter.write_text(str(seen + 1))\n'
        'time.sleep(60)\n',
        encoding='utf-8',
    )
    counter = tmp_path / 'hang-count.txt'
    report = run_network_verb(
        [sys.executable, str(script), str(counter)], attempts=2, backoff_s=0.0, timeout=2.0, sleep=clock
    )
    assert _ran(counter) == 2, 'the wall must end the attempt, not the loop'
    assert [a.diagnosis for a in report.attempts] == [Diagnosis.TIMED_OUT, Diagnosis.TIMED_OUT]
    assert report.disposition is Disposition.EXHAUSTED


def test_a_deadline_bounds_every_attempt_together_not_each(tmp_path: Path) -> None:
    """A planted slow verb: three 60 s attempts under a 2 s DEADLINE end inside it, the later ones never started.

    PLANTED CONTROL: the same verb with ``timeout`` alone runs every attempt
    (test_the_wall_terminates_an_attempt_and_the_next_one_still_runs).
    """
    script = tmp_path / 'slow.py'
    script.write_text(
        'import pathlib, sys, time\n'
        'counter = pathlib.Path(sys.argv[1])\n'
        'seen = int(counter.read_text()) if counter.exists() else 0\n'
        'counter.write_text(str(seen + 1))\n'
        'time.sleep(60)\n',
        encoding='utf-8',
    )
    counter = tmp_path / 'slow-count.txt'
    began = time.monotonic()
    report = run_network_verb(
        [sys.executable, str(script), str(counter)], attempts=3, backoff_s=0.0, timeout=60.0,
        deadline=began + 2.0, sleep=_Clock(),
    )  # fmt: skip
    took = time.monotonic() - began
    assert took < 10, f'three attempts took {took:.1f} s under one 2 s deadline'
    assert _ran(counter) == 1, 'no attempt starts once the deadline has passed'
    assert {a.diagnosis for a in report.attempts} == {Diagnosis.TIMED_OUT}
    assert not report.ok


def test_a_callers_veto_stops_the_loop_and_is_named_in_the_report(tmp_path: Path) -> None:
    """THE LOCAL HALF'S SEAM. consumer-a' "my own gate holds the box" fits here without a fork."""
    seen: list[Attempt] = []

    def veto(attempt: Attempt) -> bool:
        seen.append(attempt)
        return False

    argv, counter = _child(tmp_path, fails=99, message='fatal: Connection reset\n')
    report = run_network_verb(argv, backoff_s=0.0, sleep=_Clock(), before_retry=veto)
    assert _ran(counter) == 1
    assert len(seen) == 1
    assert report.diagnosis is Diagnosis.STOPPED_BY_CALLER
    assert report.disposition is Disposition.REFUSED


def test_the_child_runs_with_the_interactive_prompt_closed(tmp_path: Path) -> None:
    """A credential PROMPT is a hang, and a hang would be diagnosed as a wall three times over."""
    script = tmp_path / 'env.py'
    script.write_text("import os, sys\nsys.stdout.write(os.environ.get('GIT_TERMINAL_PROMPT', 'unset'))\n", 'utf-8')
    report = run_network_verb([sys.executable, str(script)], attempts=1, backoff_s=0.0, sleep=_Clock())
    assert report.attempts[0].output.strip() == '0'
    opted_out = run_network_verb([sys.executable, str(script)], attempts=1, no_prompt=False, sleep=_Clock())
    assert opted_out.attempts[0].output.strip() in {'unset', '0'}


def test_the_classification_table_is_read_in_both_directions() -> None:
    """EVERY ROW, with a floor: a table that emptied cannot pass by agreeing with nothing."""
    assert len(ROWS) >= ROW_FLOOR, f'{len(ROWS)} classification rows, below the {ROW_FLOOR} floor'
    patterns = [p for _, _, ps in ROWS for p in ps]
    assert len(patterns) >= PATTERN_FLOOR, f'{len(patterns)} patterns, below the {PATTERN_FLOOR} floor'
    retryable_rows = {name for name, retryable, _ in ROWS if retryable}
    permanent_rows = {name for name, retryable, _ in ROWS if not retryable}
    assert retryable_rows, 'a table with only one side classifies nothing'
    assert permanent_rows, 'a table with only one side classifies nothing'
    for name, retryable, row_patterns in ROWS:
        for pattern in row_patterns:
            found = classify(f'remote: {pattern.upper()} while talking to the forge')
            assert found is Diagnosis(name), f'{pattern!r} classified as {found.value}, not {name}'
            assert is_retryable(found) is retryable, f'{pattern!r} disagrees with its own row'


def test_a_planted_unmeasured_output_falls_through_to_the_retryable_default() -> None:
    """THE PLANTED CONTROL for the table: the matcher can still miss, and a miss is not a refusal."""
    assert classify(UNMEASURED) is Diagnosis.UNCLASSIFIED
    assert is_retryable(Diagnosis.UNCLASSIFIED)
    assert not is_retryable(Diagnosis.HOOK_REFUSED)
    assert classify('') is Diagnosis.UNCLASSIFIED


def test_a_permanent_row_wins_over_a_transient_one_in_the_same_output() -> None:
    """ORDER IS EVIDENCE. A rejected push also prints a transient-looking line; the refusal wins."""
    combined = 'error: failed to push some refs\n ! [rejected] main -> main\nfatal: Authentication failed\n'
    assert classify(combined) is Diagnosis.REF_REJECTED


def test_attempts_below_one_is_refused() -> None:
    """A bound of zero is not a bound, it is a command that never runs wearing a report's clothes."""
    with pytest.raises(ValueError, match='at least 1'):
        run_network_verb([sys.executable, '-c', 'pass'], attempts=0)


def test_the_module_entry_point_reports_JSON_a_shell_caller_can_branch_on(tmp_path: Path) -> None:
    """THE SHELL CONSUMER'S DOOR, driven as the real process a shell would start.

    ``consumer-b-update.sh`` is a shell caller, so the reachability being claimed is exactly this: an
    interpreter, a module name, and a JSON report on stdout while the command's own output stays on
    stderr. Nothing is imported here -- the test runs the module the way the consumer will.
    """
    argv, counter = _child(tmp_path, fails=99, message=' ! [rejected] main -> main\n')
    # The door runs only git, so the child is reached through a git shell alias.
    alias = 'alias.netverbprobe=!' + ' '.join(f'"{Path(word).as_posix()}"' for word in argv)
    door = [sys.executable, '-m', 'dev_lab.dev.netverb', '--attempts', '3', '--backoff', '0', '--json', '--']
    done = subprocess.run(
        [*door, 'git', '-c', alias, 'netverbprobe'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=120,
        check=False,
    )
    assert done.returncode == 1, done.stderr
    assert _ran(counter) == 1, 'the entry point must carry the same refusal decision as the API'
    report = json.loads(done.stdout)
    assert report['disposition'] == 'refused'
    assert report['diagnosis'] == 'ref-rejected'
    assert report['attempt_count'] == 1
    assert 'rejected' in report['attempts'][0]['output']
    assert '[netverb]' in done.stderr
    assert 'rejected' in done.stderr


@pytest.mark.parametrize(
    ('typed', 'expected'),
    [
        (['--', 'git', 'push', 'origin', 'HEAD:main'], ['git', 'push', '--no-follow-tags', 'origin', 'HEAD:main']),
        (['--', 'push', 'origin', 'HEAD:main'], ['git', 'push', '--no-follow-tags', 'origin', 'HEAD:main']),
        (['fetch', '--prune', 'origin'], ['git', 'fetch', '--prune', 'origin']),
        (['--', 'git', 'log', '--', 'x'], ['git', 'log', '--', 'x']),
    ],
)
def test_both_spellings_reach_git(typed: list[str], expected: list[str]) -> None:
    """`-- git push ...` and `-- push ...` are one command; git's own `--` survives."""
    assert spelled(typed) == expected


@pytest.mark.parametrize('typed', [['--', 'curl', 'https://x'], ['--', 'sh', 'push.sh'], ['--', 'commit']])
def test_any_other_first_token_is_refused_naming_the_spelling(typed: list[str]) -> None:
    """The planted refusal: one line, naming `-- git <verb>`, and no process is started."""
    with pytest.raises(NotANetworkVerb) as caught:
        spelled(typed)
    message = str(caught.value)
    assert '\n' not in message
    assert '-- git push' in message


@pytest.mark.parametrize(
    'typed',
    [
        # Consumer #1849, the refused line verbatim: the forge PR evidence-body edit wrapped in netverb.
        ['--', 'C:/v/.venv/Scripts/python.exe', '-m', 'dev_lab.dev.forge', 'pr', 'edit', '1685', '--append-line', 'x'],
        ['--', '.venv/bin/python', '-m', 'dev_lab.dev.forge', 'pr', 'edit', '9', '--body-file', 'b.md'],
    ],
)
def test_a_wrapped_forge_verb_is_refused_naming_the_forge_door_itself(typed: list[str]) -> None:
    """#1849: the forge client retries within its own budget, so its door is the direct call, and the line says so."""
    with pytest.raises(NotANetworkVerb) as caught:
        spelled(typed)
    message = str(caught.value)
    assert '\n' not in message
    assert f'{typed[1]} -m dev_lab.dev.forge {" ".join(typed[4:])}' in message
    assert 'retries' in message


def test_the_entry_point_refuses_a_bad_spelling_without_a_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    """The measured crash: `-- push` used to raise FileNotFoundError; a non-verb is now exit 2."""
    assert main(['--', 'curl', 'https://x']) == 2
    err = capsys.readouterr().out
    assert 'Traceback' not in err
    assert err.count('\n') == 1


def _pushing_repo(tmp_path: Path) -> tuple[Path, Path]:
    """A repo with one commit, a local bare origin, and a pre-push hook copying git's stdin to a file."""
    git = shutil.which('git') or 'git'
    bare, repo, got = tmp_path / 'origin.git', tmp_path / 'repo', tmp_path / 'hook.stdin'
    subprocess.run([git, '-c', 'init.defaultBranch=main', 'init', '-q', '--bare', str(bare)], check=True)
    subprocess.run([git, '-c', 'init.defaultBranch=main', 'init', '-q', str(repo)], check=True)
    hooks = repo / 'hooks'
    hooks.mkdir()
    (hooks / 'pre-push').write_text(f'#!/bin/sh\ncat > "{got.as_posix()}"\n', encoding='utf-8', newline='\n')
    (hooks / 'pre-push').chmod(0o755)
    for args in (
        ['config', 'core.hooksPath', str(hooks)],
        ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '--no-verify', '-m', 'c'],
        ['remote', 'add', 'origin', str(bare)],
    ):
        subprocess.run([git, '-C', str(repo), *args], check=True)
    return repo, got


def test_netverb_hands_git_s_ref_lines_to_the_pre_push_hook_and_an_up_to_date_push_hands_none(tmp_path: Path) -> None:
    """Netverb drops no stdin: the hook reads the ref line git wrote.

    What admission saw as "no ref to judge" is git's own protocol: a push whose refs are already up to
    date -- a retry after an attempt that landed -- still runs pre-push, with NO ref line.
    """
    repo, got = _pushing_repo(tmp_path)
    push = [shutil.which('git') or 'git', '-C', str(repo), 'push', '-q', 'origin', 'HEAD:refs/heads/a']
    assert run_network_verb(push, attempts=1).attempts[-1].ok
    assert 'refs/heads/a' in got.read_text(encoding='utf-8'), 'the hook read the ref line git wrote'
    got.unlink()
    assert run_network_verb(push, attempts=1).attempts[-1].ok
    assert got.read_text(encoding='utf-8') == '', 'an up-to-date push runs pre-push with an empty stdin'


def _tagged_pushing_repo(tmp_path: Path) -> Path:
    """:func:`_pushing_repo` with ``push.followTags`` on and an annotated milestone tag on its commit."""
    repo, _ = _pushing_repo(tmp_path)
    git = shutil.which('git') or 'git'
    for args in (
        ['config', 'push.followTags', 'true'],
        ['-c', 'user.name=t', '-c', 'user.email=t@t', 'tag', '-a', 'v0.2.13.dev1', '-m', 'milestone'],
    ):
        subprocess.run([git, '-C', str(repo), *args], check=True)
    return repo


def _remote_tags(tmp_path: Path) -> str:
    git = shutil.which('git') or 'git'
    bare = tmp_path / 'origin.git'
    return subprocess.run(
        [git, '-C', str(bare), 'tag'], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout


def test_a_branch_push_through_the_door_carries_no_tag_followtags_would_have(tmp_path: Path) -> None:
    """THE WALL (2026-11-13): ``push.followTags`` made a branch push carry another session's milestone tag.

    Only the pusher who NAMES a tag decided to push one, so the door pins ``--no-follow-tags``. PLANTED
    CONTROL: the same branch push typed bare does carry the tag -- the case is real, not a quiet config.
    """
    repo = _tagged_pushing_repo(tmp_path)
    door = spelled(['--', 'git', '-C', str(repo), 'push', '-q', 'origin', 'HEAD:refs/heads/a'])
    assert run_network_verb(door, attempts=1).attempts[-1].ok
    assert _remote_tags(tmp_path) == '', 'the door pushed the branch alone'
    git = shutil.which('git') or 'git'
    subprocess.run([git, '-C', str(repo), 'push', '-q', 'origin', 'HEAD:refs/heads/b'], check=True)
    assert 'v0.2.13.dev1' in _remote_tags(tmp_path), 'a bare push with followTags on carries the tag'


def test_a_tag_the_push_names_still_goes_through_the_door(tmp_path: Path) -> None:
    """The pin drops only the tags nobody named: an explicit tag refspec, or ``--follow-tags`` typed, still pushes."""
    repo = _tagged_pushing_repo(tmp_path)
    named = spelled(['--', 'git', '-C', str(repo), 'push', '-q', 'origin', 'v0.2.13.dev1'])
    assert run_network_verb(named, attempts=1).attempts[-1].ok
    assert 'v0.2.13.dev1' in _remote_tags(tmp_path)
    assert spelled(['push', '--follow-tags', 'origin']) == [
        'git',
        'push',
        '--no-follow-tags',
        '--follow-tags',
        'origin',
    ]


#: THE INCIDENT (consumer-a, 2026-10-19): `dep --bootstrap <worktree>` gave up "after 3 of 3 attempts, last
#: diagnosis unclassified" on a submodule whose URL is a LOCAL path -- deterministic, never transient.
_FILE_TRANSPORT = (
    "Cloning into 'D:/w/cases/winding/connection'...\n"
    "fatal: transport 'file' not allowed\n"
    "fatal: clone of 'D:/m/.git/modules/cases/winding/connection' into submodule path 'cases/...' failed\n"
)


def test_a_blocked_file_transport_is_refused_on_the_first_attempt_and_names_its_remedy(tmp_path: Path) -> None:
    """PLANTED, permanent side: git's own protocol policy repeats its answer, so one attempt and a remedy."""
    clock = _Clock()
    argv, counter = _child(tmp_path, fails=99, message=_FILE_TRANSPORT)
    report = run_network_verb(argv, backoff_s=0.0, sleep=clock)
    assert _ran(counter) == 1
    assert report.diagnosis is Diagnosis.TRANSPORT_REFUSED
    assert report.disposition is Disposition.REFUSED
    assert '-c protocol.file.allow=always' in report.remedy


def test_uvs_spelling_of_a_forge_auth_failure_is_transient_and_recovers(tmp_path: Path) -> None:
    """THE OTHER INCIDENT (consumer-a, 10-19): `uv sync` failed once on a git dependency's auth; a re-run passed."""
    message = (
        'error: Failed to download and build `ai-lab @ git+https://x/ai-lab`\n  remote: Failed to authenticate user\n'
    )
    argv, counter = _child(tmp_path, fails=1, message=message)
    report = run_network_verb(argv, backoff_s=0.0, sleep=_Clock())
    assert _ran(counter) == 2
    assert report.attempts[0].diagnosis is Diagnosis.TRANSIENT
    assert report.disposition is Disposition.RECOVERED


@pytest.mark.parametrize(
    'argv',
    [
        ['git', 'push', 'origin', 'HEAD'],
        ['git', '-C', 'x', 'fetch', '--prune'],
        ['/usr/bin/git', '-c', 'protocol.file.allow=always', '-C', 'x', 'submodule', 'update', '--init'],
        ['git', 'ls-remote', 'https://x'],
        ['git', 'clone', 'https://x', 'y'],
        ['git', 'pull'],
        ['uv', 'sync', '--frozen'],
        ['C:/uv.EXE', 'lock', '--upgrade'],
        ['uv', 'pip', 'install', '--python', 'p', 'x'],
        ['uv', 'add', 'x'],
        ['uv', 'remove', 'x'],
    ],
)
def test_every_network_verb_is_recognized(argv: list[str]) -> None:
    """The ONE predicate the arch scan, dep and the spelling all read."""
    assert is_network_verb(argv)


@pytest.mark.parametrize(
    'argv',
    [
        ['git', 'status'],
        ['git', '-C', 'x', 'log', '--', 'fetch'],
        ['git', 'submodule', 'status'],
        ['uv', 'run', 'python'],
        ['uv', 'pip', 'list'],
        ['python', '-m', 'pip', 'list'],
        [],
        # A repository named by a local path talks to no remote (measured 2026-11-16: a local fetch was hinted).
        ['git', '-C', '.', 'fetch', '.', 'lane/x:lane/y'],
        ['git', 'fetch', '../sibling', 'main'],
        ['git', 'pull', './other', 'main'],
        ['git', 'push', 'C:/x/repo', 'HEAD:lane/x'],
        ['git', 'clone', '/c/x/repo', 'copy'],
        ['git', 'fetch', 'file:///c/x/repo'],
    ],
)
def test_a_local_command_is_not_a_network_verb(argv: list[str]) -> None:
    """The planted near-misses: local git, a read-only uv, a `fetch` that is a pathspec."""
    assert not is_network_verb(argv)


@pytest.mark.parametrize(
    'argv',
    [
        ['cargo', 'update', '-p', 'contracts', '--dry-run'],
        ['cargo', 'fetch', '--locked', '--target', 'x86_64-pc-windows-msvc'],
        ['cargo', 'generate-lockfile', '--manifest-path', 'rust/Cargo.toml'],
        ['C:/Rust/bin/cargo.EXE', '--color', 'never', 'fetch'],
        ['cargo', '--config', 'net.git-fetch-with-cli=true', 'update', '-p', 'contracts'],
        ['cargo', '+stable', 'fetch'],
        ['cargo', '+nightly', '-Z', 'unstable-options', 'generate-lockfile'],
    ],
)
def test_cargo_dependency_verbs_use_the_same_network_door_without_rewriting_options(argv: list[str]) -> None:
    """Dependency resolution is a network operation, not a native build or test producer."""
    assert is_network_verb(argv)
    assert spelled(['--', *argv]) == argv


@pytest.mark.parametrize(
    'argv',
    [
        ['cargo', 'test', '--', 'fetch'],
        ['cargo', 'build'],
        ['cargo', 'check'],
        ['cargo', 'run', '--', 'update'],
        ['cargo', 'metadata', '--no-deps'],
        ['cargo', '--version', 'fetch'],
        ['cargo', '--list', 'update'],
        ['cargo', '--help', 'fetch'],
        ['cargo', '+stable', 'test'],
    ],
)
def test_cargo_local_or_producer_commands_do_not_become_network_verbs(argv: list[str]) -> None:
    """The dependency door must not masquerade as the native build/test admission door."""
    assert not is_network_verb(argv)
    with pytest.raises(NotANetworkVerb):
        spelled(['--', *argv])


@pytest.mark.parametrize(
    ('typed', 'expected'),
    [
        (['--', 'uv', 'lock', '--upgrade'], ['uv', 'lock', '--upgrade']),
        (['--', 'git', 'submodule', 'update', '--init'], ['git', 'submodule', 'update', '--init']),
    ],
)
def test_the_door_runs_every_network_verb_not_only_git(typed: list[str], expected: list[str]) -> None:
    """`netverb -- uv lock` is the door the deny row names, so it must be spelled, not refused."""
    assert spelled(typed) == expected


def test_the_door_refuses_a_non_network_uv_command() -> None:
    """`uv run` is no network verb: retrying an arbitrary program is not this door's job."""
    with pytest.raises(NotANetworkVerb):
        spelled(['--', 'uv', 'run', 'python'])


def test_uv_global_options_with_a_value_do_not_hide_the_verb() -> None:
    assert is_network_verb(['uv', '--directory', 'x', 'sync'])
    assert is_network_verb(['uv', '--project', 'x', 'lock'])
    assert not is_network_verb(['uv', '--directory', 'x', 'pip', 'list'])


#: What each of today's walls printed, the uv and git shapes they arrive in (2026-11-26).
_UNFIT = (
    'error: The requested interpreter resolved to Python 3.12.12, which is incompatible with the '
    "project's Python requirement: `>=3.13`"
)
_NO_LOCK = 'error: Unable to find lockfile at `uv.lock`, but `--frozen` was provided.'
_NO_PRE_COMMIT = (
    '/usr/bin/python3: No module named pre_commit\n'
    "error: failed to push some refs to 'https://forge.example/o/r.git'\nfatal: unable to access 'x'\n"
)


@pytest.mark.parametrize(
    ('output', 'diagnosis'),
    [
        (_UNFIT, Diagnosis.PYTHON_UNFIT),
        ('error: No interpreter found for Python >=3.13 in managed installations', Diagnosis.PYTHON_UNFIT),
        (_NO_LOCK, Diagnosis.LOCK_ABSENT),
        (_NO_PRE_COMMIT, Diagnosis.HOOK_UNRUNNABLE),
    ],
)
def test_todays_walls_are_permanent_never_transient(output: str, diagnosis: Diagnosis) -> None:
    """A misfit Python, a missing lock and an unrunnable hook were each retried 3/3 as transient; none can clear."""
    assert classify(output) is diagnosis
    assert not is_retryable(diagnosis)


def test_a_misfit_python_is_refused_naming_the_requirement_to_find() -> None:
    """The remedy names the requirement uv printed and the command that names a fitting interpreter."""
    report = run_network_verb(
        [sys.executable, '-c', f'import sys; sys.stderr.write({_UNFIT!r}); sys.exit(2)'],
        attempts=3,
        backoff_s=0.0,
        sleep=lambda _s: None,
    )
    assert report.disposition is Disposition.REFUSED
    assert report.attempt_count == 1
    assert 'uv python find ">=3.13"' in report.remedy
    assert 'dev_lab.dev.dep --bootstrap' in report.remedy


#: Measured 2026-12-04 downstream: `dep --sync` under the retry wrapper died on both shapes and
#: was retried 3/3 as "unclassified -- looks transient" while the wall named no volume.
_SQLITE_FULL = 'sqlite3.OperationalError: database or disk is full'
_ENOSPC = 'OSError: [Errno 28] No space left on device'


@pytest.mark.parametrize('output', [_SQLITE_FULL, _ENOSPC, 'There is not enough space on the disk.'])
def test_a_full_volume_is_permanent_and_names_the_checks(output: str) -> None:
    """A full volume (the file's, or SQLite's temp volume) is not cleared by a retry: refused once, naming checks."""
    report = run_network_verb(
        [sys.executable, '-c', f'import sys; sys.stderr.write({output!r}); sys.exit(1)'],
        attempts=3,
        backoff_s=0.0,
        sleep=lambda _s: None,
    )
    assert classify(output) is Diagnosis.DISK_FULL
    assert report.disposition is Disposition.REFUSED
    assert report.attempt_count == 1
    for named in ('TEMP', 'quota', 'integrity_check'):
        assert named in report.remedy


def test_a_planted_unrelated_missing_module_stays_unclassified() -> None:
    """PLANTED CONTROL: only the hook framework's module is the hook row; another missing module is unmeasured."""
    assert classify('No module named numpy') is Diagnosis.UNCLASSIFIED


@pytest.mark.parametrize(
    'argv',
    [
        ['uv', 'python', 'install', '3.14'],
        ['C:/x/uv.EXE', 'python', 'install', '--reinstall', '3.13'],
    ],
)
def test_uv_python_install_is_a_network_verb_and_the_door_runs_it(argv: list[str]) -> None:
    """2026-11-26 (v1 #1): `uv python install` downloads an interpreter, yet netverb refused it as no network verb."""
    assert is_network_verb(argv)
    assert spelled(['--', *argv]) == argv


@pytest.mark.parametrize('argv', [['uv', 'python', 'list'], ['uv', 'python', 'find', '3.14'], ['uv', 'python']])
def test_a_local_uv_python_subcommand_stays_no_network_verb(argv: list[str]) -> None:
    """The planted control: only `install` fetches; `list`/`find` read the host."""
    assert not is_network_verb(argv)
    with pytest.raises(NotANetworkVerb):
        spelled(['--', *argv])


@pytest.mark.parametrize(
    'argv',
    [
        ['uv', 'lock', '--offline'],
        ['uv', 'pip', 'compile', '--offline', 'requirements.in'],
        ['uv', '--offline', 'sync', '--frozen'],
        ['git', 'fetch', '~/repos/sibling', 'main'],
        ['git', 'fetch', '--depth', '1', '../sibling'],
    ],
)
def test_an_offline_command_is_no_network_verb(argv: list[str]) -> None:
    """2026-11-26 (v1 #1): `uv pip compile --offline` was hinted toward the retry door; it reaches no remote."""
    assert not is_network_verb(argv)


@pytest.mark.parametrize(
    'argv',
    [
        ['uv', 'lock', '--upgrade'],
        ['uv', 'pip', 'compile', 'requirements.in'],
        ['git', 'fetch', '--depth', '1', 'origin'],
    ],
)
def test_the_same_commands_online_stay_network_verbs(argv: list[str]) -> None:
    """PLANTED CONTROL: without --offline or a local path the very same verbs still reach a remote."""
    assert is_network_verb(argv)


#: What v1 saw retried 3x as "transient" (2026-11-26, v1 #1), and the deterministic shapes beside them.
_CERTAIN = (
    ("error: unexpected argument '--frozn' found\n\nUsage: uv sync [OPTIONS]", Diagnosis.USAGE_REFUSED),
    ('usage: x [-h]\nx: error: unrecognized arguments: --extra X', Diagnosis.USAGE_REFUSED),
    ("git: 'fetchh' is not a git command. See 'git --help'.", Diagnosis.USAGE_REFUSED),
    (
        '  x No solution found when resolving dependencies:\n  Because there is no version of foo==9 ...',
        Diagnosis.RESOLUTION_FAILED,
    ),
    (
        "error: Distribution `x==1` can't be installed because it doesn't have a source distribution or wheel",
        Diagnosis.RESOLUTION_FAILED,
    ),
    ('x.c(3): fatal error C1083: Cannot open include file\n  x Failed to build `x==1`', Diagnosis.BUILD_FAILED),
    ('error: could not compile `wdg` (lib) due to 2 previous errors', Diagnosis.COMPILE_FAILED),
    (
        # 2026-11-30 (a consumer): maturin's `cargo metadata` under a rustup with no default, as uv reports it.
        (
            '  x Failed to build `native @ file:///c/rust/pybind/native`\n'
            "error: rustup could not choose a version of cargo to run, because one wasn't specified explicitly, "
            "and no default is configured.\nhelp: run 'rustup default stable' to download the latest stable release"
        ),
        Diagnosis.TOOLCHAIN_UNCHOSEN,
    ),
    ("fatal: couldn't find remote ref refs/heads/nope", Diagnosis.REF_ABSENT),
    ('error: src refspec nope does not match any', Diagnosis.REF_ABSENT),
    ('git@forge: Permission denied (publickey).', Diagnosis.PERMISSION_REFUSED),
)


@pytest.mark.parametrize(('output', 'diagnosis'), _CERTAIN)
def test_a_certain_failure_is_refused_on_the_first_attempt(output: str, diagnosis: Diagnosis) -> None:
    """Bad arguments, a failed resolution or build, an absent ref, a refused key: no retry can change the answer."""
    assert classify(output) is diagnosis
    report = run_network_verb(
        [sys.executable, '-c', f'import sys; sys.stderr.write({output!r}); sys.exit(2)'],
        attempts=3,
        backoff_s=0.0,
        sleep=lambda _s: None,
    )
    assert report.attempt_count == 1
    assert report.disposition is Disposition.REFUSED
    assert 'retrying cannot change this answer' in report.remedy


@pytest.mark.parametrize(
    'output',
    [
        "fatal: unable to access 'https://forge.example/x.git/': Could not resolve host: forge.example",
        'error: RPC failed; curl 56 Recv failure: Connection reset by peer',
        'remote: Internal Server Error',
    ],
)
def test_a_planted_transient_still_retries(output: str) -> None:
    """PLANTED CONTROL: the new permanent rows do not swallow a network blip."""
    assert is_retryable(classify(output))


_HOOK_LAYER = '[[tool.dev_lab.hooks.pre-push]]\nid = "admission"\nrun = ["python", "-m", "x"]\nalways_run = true\n'


def _declaring_repo(tmp_path: Path) -> Path:
    root = tmp_path / 'declaring'
    root.mkdir()
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(root)], check=True, capture_output=True)
    (root / 'pyproject.toml').write_text(_HOOK_LAYER, encoding='utf-8')
    return root


def test_a_push_from_an_unwired_checkout_is_refused_before_the_forge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """HOOKS-ARE-WIRED (v1 FAM-14). PLANTED CONTROL: the wired tree's push reaches the runner; the unwired never."""
    ran: list[tuple[str, ...]] = []

    def runner(argv: tuple[str, ...], **_: object) -> object:
        ran.append(tuple(argv))
        return netverb.Report(
            argv=tuple(argv), attempts=(netverb.Attempt(1, 0, '', netverb.Diagnosis.SUCCEEDED),), allowed_attempts=1
        )

    monkeypatch.setattr(netverb, 'run_network_verb', runner)
    monkeypatch.setattr(netverb, 'pushed_head', lambda *_: None)
    repo = _declaring_repo(tmp_path)
    assert main(['--cwd', str(repo), '--', 'git', 'push', 'origin', 'HEAD']) == 2
    err = capsys.readouterr().out  # stdout's FIRST line: a pipe through grep cannot hide it (v1 #3239 gap B)
    assert err.startswith('HOOKS-ARE-WIRED: ')
    assert '-m dev_lab.dev.hook_install --repo' in err
    assert ran == []
    assert main(['--cwd', str(repo), '--', 'git', 'fetch', 'origin']) == 0, 'a fetch writes no history'
    hook_install.install(repo)
    assert main(['--cwd', str(repo), '--', 'git', 'push', 'origin', 'HEAD']) == 0
    assert ran[-1][:2] == ('git', 'push')
    assert ran[-1][-2:] == ('origin', 'HEAD')


def test_a_rustup_with_no_default_is_answered_with_both_doors() -> None:
    """The remedy names the cause and its doors, where the build row could only say "fix the error"."""
    said = "error: rustup could not choose a version of cargo to run, because one wasn't specified explicitly, "
    report = run_network_verb(
        [
            sys.executable,
            '-c',
            f'import sys; sys.stderr.write({said + "and no default is configured."!r}); sys.exit(1)',
        ],
        attempts=3,
        backoff_s=0.0,
        sleep=lambda _s: None,
    )
    assert report.attempt_count == 1, 'never retried: the same process is answered the same'
    assert report.diagnosis is Diagnosis.TOOLCHAIN_UNCHOSEN
    assert 'dev_lab.dev.rusttoolchain render' in report.remedy
    assert 'rustup default' in report.remedy


def _diverged_repo(tmp_path: Path) -> Path:
    """A clone 2 commits ahead of and 4 behind its upstream ``origin/main`` (consumer #1921)."""
    git = shutil.which('git') or 'git'
    bare, repo, other = tmp_path / 'origin.git', tmp_path / 'repo', tmp_path / 'other'
    ident = ['-c', 'user.name=t', '-c', 'user.email=t@t']
    subprocess.run([git, '-c', 'init.defaultBranch=main', 'init', '-q', '--bare', str(bare)], check=True)
    subprocess.run([git, '-c', 'init.defaultBranch=main', 'init', '-q', str(repo)], check=True)
    subprocess.run([git, '-C', str(repo), *ident, 'commit', '-q', '--allow-empty', '-m', 'base'], check=True)
    subprocess.run([git, '-C', str(repo), 'remote', 'add', 'origin', str(bare)], check=True)
    subprocess.run([git, '-C', str(repo), 'push', '-q', '-u', 'origin', 'main'], check=True, capture_output=True)
    subprocess.run([git, 'clone', '-q', str(bare), str(other)], check=True, capture_output=True)
    for n in range(4):
        subprocess.run([git, '-C', str(other), *ident, 'commit', '-q', '--allow-empty', '-m', f'o{n}'], check=True)
    subprocess.run([git, '-C', str(other), 'push', '-q', 'origin', 'main'], check=True, capture_output=True)
    for n in range(2):
        subprocess.run([git, '-C', str(repo), *ident, 'commit', '-q', '--allow-empty', '-m', f'l{n}'], check=True)
    return repo


def test_a_diverged_pull_is_refused_once_with_its_counts_and_the_sync_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Consumer #1921: `git pull --ff-only` on a diverged branch was 'unclassified' and retried 3 times."""
    repo = _diverged_repo(tmp_path)
    monkeypatch.setattr(_netverb_diverged, 'ledger', lambda: tmp_path / 'tasks')
    assert main(['--attempts', '3', '--backoff', '0', '--cwd', str(repo), '--', 'git', 'pull', '--ff-only']) != 0
    err = capsys.readouterr().err
    assert '[netverb] attempt 1/3: diverged' in err
    assert 'attempt 2/3' not in err
    assert '2 ahead, 4 behind' in err
    assert 'forge sync' in err


def test_a_diverged_tasks_ledger_names_its_publisher(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tasks ledger is append-only history its publisher merges: the door is the publisher, not `forge sync`."""
    repo = _diverged_repo(tmp_path)
    monkeypatch.setattr(_netverb_diverged, 'ledger', lambda: repo)
    git = shutil.which('git') or 'git'
    assert main(['--attempts', '3', '--backoff', '0', '--', git, '-C', str(repo), 'pull', '--ff-only']) != 0
    err = capsys.readouterr().err
    assert '2 ahead, 4 behind' in err
    assert 'python -m dev_lab.dev.taskpublish' in err
    assert 'forge sync' not in err.split('[netverb] diverged')[-1]


def test_the_ledger_publisher_door_merges_and_pushes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _diverged_repo(tmp_path)
    monkeypatch.setattr(taskpublish, 'ledger', lambda: repo)
    monkeypatch.setattr(taskpublish, '_sleep', lambda _s: None)
    assert taskpublish.main([]) == 0
    git = shutil.which('git') or 'git'
    behind = subprocess.run([git, '-C', str(repo), 'rev-list', '--count', 'HEAD..origin/main'],
                            capture_output=True, text=True, encoding='utf-8', check=True).stdout.strip()  # fmt: skip
    assert behind == '0'


#: git's own words when another LOCAL process moved a ref between this fetch's read and its write (v1 #705).
REF_LOCK_RACE = (
    "error: cannot lock ref 'refs/remotes/origin/main': is at 1111111 but expected 2222222\n"
    ' ! 2222222..3333333  main       -> origin/main  (unable to update local ref)\n'
)


def test_a_local_ref_lock_race_is_named_contention_not_a_network_failure() -> None:
    """v1 #705: seats fetching one ledger clone at once raced on its ref lock; it read as 'looks transient'."""
    assert classify(REF_LOCK_RACE) is Diagnosis.REF_LOCK_CONTENTION
    assert is_retryable(Diagnosis.REF_LOCK_CONTENTION), 'the other process finishes: a later attempt can land'
    assert classify(UNMEASURED) is Diagnosis.UNCLASSIFIED, 'the planted control: an unrelated output stays default'


def test_an_exhausted_ref_lock_race_names_the_local_cause_and_the_serialized_door(tmp_path: Path) -> None:
    script = tmp_path / 'race.py'
    script.write_text(f'import sys\nsys.stderr.write({REF_LOCK_RACE!r})\nsys.exit(1)\n', 'utf-8')
    report = run_network_verb([sys.executable, str(script)], attempts=2, backoff_s=0.0, sleep=_Clock())
    assert report.attempt_count == 2
    assert 'another process on this machine' in report.remedy
    assert 'python -m dev_lab.dev.taskpublish' in report.remedy
    assert 'looks transient' not in report.remedy


def test_a_pull_misled_by_a_shared_fetch_head_names_the_ref_based_door() -> None:
    """v1 #2117: concurrent fetches in one clone left FETCH_HEAD with several merge lines for `git pull`."""
    said = 'fatal: Cannot fast-forward to multiple branches.\n'
    assert classify(said) is Diagnosis.REF_LOCK_CONTENTION


#: git's exact words when an index.lock stands in the worktree (v1 #1556).
INDEX_LOCK_REFUSAL = (
    "fatal: Unable to create 'D:/r/.git/worktrees/lane/index.lock': File exists.\n\n"
    'Another git process seems to be running in this repository'
)


def test_an_index_lock_refusal_is_classified_and_names_the_lane_door(tmp_path: Path) -> None:
    """v1 #1556: a network verb surfacing a stale index.lock names indexlock's lane door, not 'looks transient'."""
    assert classify(INDEX_LOCK_REFUSAL) is Diagnosis.INDEX_LOCK
    assert classify("fatal: Unable to create 'D:/r/.git/config.lock': File exists.") is not Diagnosis.INDEX_LOCK
    packed = "error: cannot lock ref 'refs/x': Unable to create 'D:/r/.git/packed-refs.lock': File exists."
    assert classify(packed) is Diagnosis.INDEX_LOCK, 'its door, not the ref race a rerun settles'
    script = tmp_path / 'locked.py'
    script.write_text(f'import sys\nsys.stderr.write({INDEX_LOCK_REFUSAL!r})\nsys.exit(128)\n', 'utf-8')
    report = run_network_verb([sys.executable, str(script)], attempts=2, backoff_s=0.0, sleep=_Clock())
    assert 'python -m dev_lab.dev.indexlock reap --lane' in report.remedy
    assert 'looks transient' not in report.remedy


#: v1 #2397: the boxed native sync's rustc output, as cargo prints it under maturin and uv.
_RUSTC_E0063 = (
    '   Compiling wdg_native v0.1.0 (C:/w/rust/pybind/wdg_native)\n'
    'error[E0063]: missing fields `far_field` and `near_wall` in initializer of `ConformingOptions`\n'
    '    --> rust/pybind/wdg_native/src/lib.rs:1751:13\n'
    '     |\n'
    'error[E0425]: cannot find value `later` in this scope\n'
    'error: could not compile `wdg_native` (lib) due to 2 previous errors\n'
    '  x Failed to build `wdg-native @ file:///C:/w/rust/pybind/wdg_native`\n'
)


def test_a_rust_compile_error_is_permanent_and_names_the_first_error_and_its_door() -> None:
    """v1 #2397: a deterministic rustc error is never retried; the refusal quotes the FIRST error and its place."""
    assert classify(_RUSTC_E0063) is Diagnosis.COMPILE_FAILED
    assert classify('error: could not compile `wdg` (lib) due to 2 previous errors') is Diagnosis.COMPILE_FAILED
    report = run_network_verb(
        [sys.executable, '-c', f'import sys; sys.stderr.write({_RUSTC_E0063!r}); sys.exit(1)'],
        attempts=3,
        backoff_s=0.0,
        sleep=lambda _s: None,
    )
    assert report.attempt_count == 1
    assert report.disposition is Disposition.REFUSED
    first = 'error[E0063]: missing fields `far_field` and `near_wall` in initializer of `ConformingOptions`'
    assert f'{first} at rust/pybind/wdg_native/src/lib.rs:1751:13' in report.remedy, report.remedy
    assert 'E0425' not in report.remedy.split('the first compile error:')[1], 'only the first error is named'
    assert 'fix the code' in report.remedy, report.remedy
    assert 'python -m dev_lab.dev.forge sync' in report.remedy, report.remedy


def test_a_dependency_change_classifies_what_its_child_printed(capsys: pytest.CaptureFixture[str]) -> None:
    """v1 #2397: dep's runner streamed the child, so netverb read '' and retried as UNCLASSIFIED; it reads it now."""
    calls: list[dict[str, object]] = []

    def run(argv: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        calls.append(options)
        captured = options.get('stdout') == subprocess.PIPE
        return subprocess.CompletedProcess(argv, 1, _RUSTC_E0063 if captured else None, None)

    code = run_change(['uv', 'sync', '--locked'], run=run, timeout=60, cwd=None, environment=None)
    assert code == 1
    assert len(calls) == 1, 'a compile error is not retried'
    err = capsys.readouterr().err
    assert 'compile-failed' in err, err
    assert 'E0063' in err, err


_PREFIXED_REFUSAL = (
    'memory-adds: push REFUSED -- it edits, deletes or moves memory, or adds a misshapen entry (MEMORY-SHAPE).\n'
    'memory-adds:   PUBLISHED-PROBE-OVER-BUDGET: checking 9 memory paths against 400 origin refs did not finish '
    'in 20 s, so nothing could be judged. Remedy: drop stale origin refs with '
    '`python -m dev_lab.dev.netverb -- fetch --prune origin`, then push again.\n'
    'memory-adds: Remedy: commit each entry back to the text origin/<integration> holds.\n'
    '[githooks] pre-push: 1 hook(s) failed: memory-adds\n'
    "error: failed to push some refs to 'origin'\n"
)


def test_a_hook_refusal_prefixed_by_its_hook_id_reaches_the_remedy(tmp_path: Path) -> None:
    """A hook writing `<hook-id>:   <RULE>: cause` is quoted, not reduced to the runner's summary line.

    MEASURED (2026-12-07): memory-adds refused a push with PUBLISHED-PROBE-OVER-BUDGET and its door, and netverb
    printed only `1 hook(s) failed: memory-adds`.
    """
    argv, _counter = _child(tmp_path, fails=99, message=_PREFIXED_REFUSAL, stream='stderr')
    report = run_network_verb(argv, backoff_s=0.0, sleep=_Clock())
    assert report.diagnosis is Diagnosis.HOOK_REFUSED
    assert 'PUBLISHED-PROBE-OVER-BUDGET: checking 9 memory paths' in report.remedy
    assert 'fetch --prune origin`, then push again' in report.remedy
    assert 'memory-adds: Remedy: commit each entry back' in report.remedy
    assert 'failed: memory-adds' in report.remedy


#: THE INCIDENT (2026-12-07): NO-PUSH-ONTO-A-CLOSED-PR refused a push because the forge answered GitHub's rate limit;
#: the hook's line arrived wrapped and without the runner's indent, and git's own access-rights lines followed it.
_RATE_LIMITED_HOOK_REFUSAL = (
    'NO-PUSH-ONTO-A-CLOSED-PR: the forge cannot be read (ForgeCallFailed: 403 API rate\n'
    'limit exceeded for user ID 1), so whether pr/x/integration was closed unmerged is unknown.\n'
    'Door: retry this push through the retry wrapper once the forge answers\n'
    'fatal: Could not read from remote repository.\n\n'
    'Please make sure you have the correct access rights\nand the repository exists.\n'
)


@pytest.mark.parametrize(
    ('said', 'diagnosis'),
    [
        ("remote: Not found.\nfatal: repository 'https://f.example/o/r.git/' not found\n", Diagnosis.REMOTE_UNSEEN),
        ('kex_exchange: closed\nfatal: Could not read from remote repository.\n', Diagnosis.TRANSIENT),
    ],
)
def test_an_answer_that_proves_no_absence_is_asked_again(said: str, diagnosis: Diagnosis) -> None:
    """2026-12-30: seven pushes were called remote-absent, "retrying cannot change this", and passed minutes later."""
    assert classify(said) is diagnosis
    assert is_retryable(diagnosis)


def test_a_rate_limit_inside_a_hook_refusal_is_rate_limited_never_remote_absent() -> None:
    """A rate limit is named before git's access-rights tail, even wrapped across lines: retryable after reset."""
    assert classify(_RATE_LIMITED_HOOK_REFUSAL) is Diagnosis.RATE_LIMITED
    assert is_retryable(Diagnosis.RATE_LIMITED)


def test_a_rule_and_door_hook_refusal_is_hook_refused_before_remote_absent() -> None:
    """A `<RULE-ID>: cause` / `Door:` refusal followed by git's access-rights lines is the hook's, with its door."""
    said = _RATE_LIMITED_HOOK_REFUSAL.replace('403 API rate\nlimit exceeded for user ID 1', 'a closed PR')
    assert classify(said) is Diagnosis.HOOK_REFUSED


def test_a_rate_limit_that_does_not_clear_names_the_reset_door(tmp_path: Path) -> None:
    """Out of retries on a rate limit, the remedy says to retry after the reset, not "looks transient"."""
    argv, _counter = _child(tmp_path, fails=99, message=_RATE_LIMITED_HOOK_REFUSAL, stream='stderr')
    report = run_network_verb(argv, backoff_s=0.0, sleep=_Clock())
    assert report.diagnosis is Diagnosis.RATE_LIMITED
    assert 'retry after the rate limit resets' in report.remedy
