"""``dev_lab.dev.verify`` and ``.reports`` — the parser that must not read an interrupted run as a pass.

ONE SUITE FOR TWO MODULES, because they are one mechanism split at a seam rather than two features:
``reports`` decides what a step's output MEANS and ``verify`` runs the processes that produce it,
and every test below drives the pair the way the entry point does.

THE DECISIVE TEST IS THE MEASURED ONE. 2026-09-15, ``consumer_c`` as configured collected 307 tests,
hit 3 collection errors, printed ``Interrupted`` and ran ZERO of them -- and the same invocation
printed a ``307 passed``-shaped line. ``INTERRUPTED`` below is that output, with BOTH halves in it
on purpose: a parser that looks for the good news finds it there. So the assertion is not merely
"this is not a PASS" but the stronger pair -- it is INCONCLUSIVE, and it is not FAIL either, because
a run that executed nothing has nobody to blame.

THE FIXTURES ARE STRING CONSTANTS, not live subprocesses. The subject here is the READING of
pytest's output, and a live run would test this box's pytest instead: the interrupted case in
particular cannot be produced on demand, which is exactly why it went unnoticed in the first place.
The steps that DO shell out (:func:`~dev_lab.dev.verify.project_root`, ``_tee``) are covered
against this checkout rather than against a double.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Final

import _ir_fixture_repo
import pytest
from _box_fake import ended
from lab_commons import box, launch
from lab_commons.box import BOX_ENV, CPU_ENV, GB, INSIDE_ENV, Capacity, Refused, hold, write_ended
from lab_commons.compute import learned
from lab_commons.compute.model import Resources
from lab_commons.hpc.needsets import BASE, Vocabulary
from lab_commons.hpc.records import read_record
from lab_commons.hpc.retired import RETIRED
from lab_commons.hpc.testcells import TestCell
from lab_commons.outcomes import Cell, Conclusion, Expectation, Reason, Record, Status

from dev_lab.dev import (
    _verify_coverage,
    forgerequest,
    heavybox,
    inflight,
    localpart,
    platformparts,
    serialpass,
    verify,
    verifybox,
    verifysteps,
)
from dev_lab.dev.datedlog import UndeclaredOutput, date_parts
from dev_lab.dev.famtests import alwayson
from dev_lab.dev.inflight import RunKey, seat
from dev_lab.dev.irschema import stale_refusal
from dev_lab.dev.lockwait import lock_wait
from dev_lab.dev.logref import LogRef, UnverifiableLog, verify_log
from dev_lab.dev.platformparts import part_context, part_of
from dev_lab.dev.producer import OUTCOME_VAR, PRODUCING_VAR, RETRYABLE, Owner, ProducerExit, producing, release_reason
from dev_lab.dev.reports import StepReport, read_lint, read_pytest, read_stages, read_types
from dev_lab.dev.runcache import CachedRun, record, runs
from dev_lab.dev.skipallowance import SKIP_CEILING, MalformedAllowance, declared_skips, stale_declarations
from dev_lab.dev.test_outcomes import OUTCOMES_DIR_VAR, CellRecorder, outcomes_dir, read_cells
from dev_lab.dev.venvpath import running_interpreter
from dev_lab.dev.verdict import Verdict
from dev_lab.dev.verify import EXIT_CODES, project_root
from dev_lab.dev.verifysteps import LEDGER_PLUGIN, PYTEST_ARGS, build_verdict
from dev_lab.dev.verifysteps import _tee as tee_step

#: A clean run, in the shape pytest's ``-q`` footer prints it.
CLEAN = '.' * 70 + '\n307 passed in 12.3s\n'


class TestExactRecordedStageEvidence:
    """Live identity comes from existing cells; text remains an independent completeness witness."""

    @staticmethod
    def cells(directory: Path, entries: dict[str, TestCell]) -> tuple[dict[str, TestCell], frozenset[str]]:
        recorder = CellRecorder(directory / 'cells.jsonl')
        for node, cell in entries.items():
            recorder.record(node, cell)
        return read_cells(directory)

    def test_all_twenty_five_assertion_identities_survive_whitespace_and_summary_delimiters(
        self, tmp_path: Path
    ) -> None:
        failed = tuple(f'tests/test_a.py::test_case[same prefix {i} - [nested value]]' for i in range(25))
        entries = {
            node: TestCell(Cell(Status.REJECTED, reason=Reason('assertion', 'real residual'))) for node in failed
        }
        entries.update({f'tests/test_a.py::test_pass[{i}]': TestCell(Cell(Status.OK)) for i in range(71)})
        cells, flaky = self.cells(tmp_path, entries)
        text = '\n'.join(f'FAILED {node} - AssertionError: real residual' for node in failed)
        text += '\n25 failed, 71 passed in 1.0s\n'
        report = read_pytest(text, returncode=1, cells=cells, flaky=flaky)
        assert report.truncated == ()
        assert set(report.failures) == set(failed)
        assert set(report.reported) == {'pytest', *failed}

    def test_known_empty_records_are_not_the_log_only_none_option(self) -> None:
        assert read_pytest('1 passed in 0.1s\n', returncode=0, cells=None).truncated == ()
        assert read_pytest('1 passed in 0.1s\n', returncode=0, cells={}).truncated

    @pytest.mark.parametrize(('summary', 'code'), [('1 failed', 1), ('1 xpassed', 0)])
    def test_a_strict_or_nonstrict_xpass_is_the_same_decided_miss(self, summary: str, code: int) -> None:
        node = 'tests/test_a.py::test_expected[white space - [x]]'
        cell = TestCell(Cell(Status.OK), Expectation(Status.REJECTED, 'tracked failure'))
        report = read_pytest(f'{summary} in 0.1s\n', returncode=code, cells={node: cell})
        assert report.truncated == ()
        assert report.failures == (node,)

    def test_an_expected_rejection_is_not_a_failure(self) -> None:
        node = 'tests/test_a.py::test_known'
        cell = TestCell(
            Cell(Status.REJECTED, reason=Reason('assertion', 'residual')), Expectation(Status.REJECTED, 'known')
        )
        report = read_pytest('1 xfailed in 0.1s\n', returncode=0, cells={node: cell})
        assert report.truncated == ()
        assert report.failures == ()

    @pytest.mark.parametrize('status', [Status.ERROR, Status.TIMEOUT, Status.UNAVAILABLE])
    def test_a_retryable_cell_is_not_a_decided_failure_or_pass(self, status: Status) -> None:
        cell = TestCell(Cell(status, reason=Reason('runtime', 'unfinished')))
        report = read_pytest('1 passed in 0.1s\n', returncode=0, cells={'tests/a.py::test_a': cell})
        assert report.truncated
        assert report.failures == ()

    def test_a_declared_text_skip_cannot_hide_the_recorded_unmarked_skip_rejection(self) -> None:
        node = 'tests/test_a.py::test_skips'
        cells = {f'tests/test_a.py::test_pass[{i}]': TestCell(Cell(Status.OK)) for i in range(10)}
        cells[node] = TestCell(Cell(Status.REJECTED, reason=Reason('xfail_not_skip', 'undeclared skip')))
        report = read_pytest(
            f'SKIPPED {node} - no resource marker\n10 passed, 1 skipped in 0.1s\n',
            returncode=0,
            allowed_skips=(node,),
            cells=cells,
        )
        assert report.truncated == ()
        assert report.failures == (node,)

    @pytest.mark.parametrize('total', [0, 2])
    def test_missing_or_extra_records_refuse_even_a_clean_text_summary(self, total: int) -> None:
        cells = {f'tests/test_a.py::test_a[{i}]': TestCell(Cell(Status.OK)) for i in range(total)}
        assert read_pytest('1 passed in 0.1s\n', returncode=0, cells=cells).truncated

    @pytest.mark.parametrize(('summary', 'code'), [('1 failed', 1), ('1 xpassed', 0)])
    def test_a_red_summary_cannot_be_overruled_by_all_green_records(self, summary: str, code: int) -> None:
        report = read_pytest(
            f'{summary} in 0.1s\n', returncode=code, cells={'tests/a.py::test_a': TestCell(Cell(Status.OK))}
        )
        assert report.truncated

    def test_printed_failure_names_do_not_replace_real_record_identity(self) -> None:
        actual = 'tests/a.py::test_a[actual white space - [x]]'
        cell = TestCell(Cell(Status.REJECTED, reason=Reason('assertion', 'actual residual')))
        report = read_pytest(
            'FAILED tests/fake.py::test_fake - printed stdout\n1 failed in 0.1s\n', returncode=1, cells={actual: cell}
        )
        assert report.truncated == ()
        assert report.failures == (actual,)
        green = read_pytest(
            'FAILED tests/fake.py::test_fake - printed stdout\n1 passed in 0.1s\n',
            returncode=0,
            cells={actual: TestCell(Cell(Status.OK))},
        )
        assert green.truncated == ()
        assert green.failures == ()

    @pytest.mark.parametrize(
        'text',
        [
            'collected 2 items\n1 passed in 0.1s\n',
            '1 passed in 0.1s\n!!!! Interrupted: KeyboardInterrupt !!!!\n',
            '1 passed, 1 error in 0.1s\n',
            '[gw0] node down: Not properly terminated\n1 passed in 0.1s\n',
            '',
        ],
    )
    def test_complete_cells_do_not_erase_original_text_truncation_guards(self, text: str) -> None:
        report = read_pytest(text, returncode=0, cells={'tests/a.py::test_a': TestCell(Cell(Status.OK))})
        assert report.truncated

    def test_flaky_evidence_never_turns_green_and_never_falls_back_to_text(self) -> None:
        node = 'tests/a.py::test_a'
        assert read_pytest(
            '1 passed in 0.1s\n', returncode=0, cells={node: TestCell(Cell(Status.OK))}, flaky=frozenset({node})
        ).truncated
        assert read_pytest('1 passed in 0.1s\n', returncode=0, cells=None, flaky=frozenset({node})).truncated

    def test_stage_evidence_is_positional_and_not_a_whole_run_map_repeated_per_stage(self) -> None:
        a, b = 'tests/a.py::test_a[space - [a]]', 'tests/a.py::test_a[space - [b]]'
        red = TestCell(Cell(Status.REJECTED, reason=Reason('assertion', 'residual')))
        stages = (('1 failed in 0.1s\n', 1), ('1 failed in 0.1s\n', 1))
        report = read_stages(stages, stage_cells=(({a: red}, frozenset()), ({b: red}, frozenset())))
        assert report.truncated == ()
        assert set(report.failures) == {a, b}
        with pytest.raises(ValueError, match='stage'):
            read_stages(stages, stage_cells=(({a: red}, frozenset()),))

    def test_cross_stage_disagreement_cannot_be_lost_by_concluding_stages_separately(self) -> None:
        node = 'tests/a.py::test_a[shared identity]'
        expected = Expectation(Status.REJECTED, 'known failure')
        first = TestCell(Cell(Status.OK))
        second = TestCell(Cell(Status.REJECTED, reason=Reason('assertion', 'other decision')), expected)
        report = read_stages(
            (('1 passed in 0.1s\n', 0), ('1 xfailed in 0.1s\n', 0)),
            stage_cells=(({node: first}, frozenset()), ({node: second}, frozenset())),
        )
        assert report.truncated

    def test_an_empty_split_is_not_a_pass_and_an_exit_five_stage_cannot_hide_cells(self) -> None:
        assert read_stages((), stage_cells=()).truncated
        node = 'tests/a.py::test_a'
        report = read_stages(
            (('1 deselected in 0.1s\n', 5), ('1 passed in 0.1s\n', 0)),
            stage_cells=(
                ({node: TestCell(Cell(Status.OK))}, frozenset()),
                ({'tests/a.py::test_b': TestCell(Cell(Status.OK))}, frozenset()),
            ),
        )
        assert report.truncated


@pytest.mark.parametrize('recorded', [False, True], ids=['text-only', 'recorded'])
@pytest.mark.parametrize(
    ('census', 'settles', 'share'),
    [
        (((1, 4, 95),), False, '4 of 5'),
        (((1, 4, 95), (95, 0, 5)), True, None),
        (((1, 4, 195), (88, 7, 105)), False, '11 of 100'),
        (((1, 4, 195), (89, 6, 105)), True, None),
    ],
    ids=['deselection-cannot-dilute', 'split-global-four-percent', 'global-eleven-percent', 'exact-ten-percent'],
)
def test_skip_ceiling_uses_the_whole_executed_selection_not_deselected_items_or_stage_share(
    tmp_path: Path,
    *,
    recorded: bool,
    census: tuple[tuple[int, int, int], ...],
    settles: bool,
    share: str | None,
) -> None:
    """Opposite controls: neither a deselection nor the serial split changes the original 10% bar."""
    stages, evidence = [], []
    for stage, (passed, skipped, deselected) in enumerate(census):
        directory = tmp_path / f'stage-{stage}'
        recorder = CellRecorder(directory / 'cells.jsonl')
        for index in range(passed):
            recorder.record(f'tests/test_pass.py::test_{stage}_{index}', TestCell(Cell(Status.OK)))
        lines = []
        for index in range(skipped):
            node = f'tests/test_skip.py::test_{stage}_{index}'
            recorder.record(node, TestCell(Cell(Status.NOT_APPLICABLE, reason=Reason('not_applicable', 'known'))))
            lines.append(f'SKIPPED {node} - known')
        counts = [(passed, 'passed'), (skipped, 'skipped'), (deselected, 'deselected')]
        lines.append(', '.join(f'{count} {word}' for count, word in counts if count) + ' in 0.1s')
        stages.append(('\n'.join(lines) + '\n', 0))
        evidence.append(read_cells(directory))
    if len(stages) == 1:
        cells, flaky = evidence[0]
        report = read_pytest(
            stages[0][0],
            returncode=0,
            allowed_skips=('tests/test_skip.py',),
            cells=cells if recorded else None,
            flaky=flaky,
        )
    else:
        report = read_stages(
            tuple(stages),
            allowed_skips=('tests/test_skip.py',),
            stage_cells=tuple(evidence) if recorded else None,
        )
    assert not report.truncated if settles else report.truncated, report
    assert report.failures == ()
    if share is not None:
        assert share in ' '.join(report.truncated), report.truncated
        assert f'above the {SKIP_CEILING:.0%} ceiling' in ' '.join(report.truncated)


@pytest.mark.parametrize(
    'evidence', ['absent', 'corrupt', 'truncated', 'extra', 'flaky', 'green-versus-failed', 'unexecuted-stage']
)
def test_live_verify_refuses_missing_corrupt_extra_flaky_or_contradictory_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, evidence: str
) -> None:
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_planted.py').write_text('def test_one():\n    pass\n', encoding='utf-8')
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "out/logs"\n', encoding='utf-8')
    node = 'tests/test_planted.py::test_one'

    def step(_command, *, handle, extra_env=None, **_where: object) -> int:
        if extra_env:
            live = Path(extra_env[OUTCOMES_DIR_VAR])
            live.mkdir(parents=True, exist_ok=True)
            path = live / 'cells.jsonl'
            if evidence == 'corrupt':
                path.write_text('{}\n', encoding='utf-8')
            elif evidence == 'truncated':
                path.write_text('{"kind":', encoding='utf-8')
            elif evidence != 'absent':
                recorder = CellRecorder(path)
                recorder.record(node, TestCell(Cell(Status.OK)))
                if evidence == 'unexecuted-stage':
                    CellRecorder(live.parent / 'serial' / 'cells.jsonl').record(
                        'tests/test_planted.py::test_not_executed', TestCell(Cell(Status.OK))
                    )
                if evidence == 'extra':
                    recorder.record('tests/test_planted.py::test_extra', TestCell(Cell(Status.OK)))
                elif evidence == 'flaky':
                    recorder.record(
                        node, TestCell(Cell(Status.REJECTED, reason=Reason('assertion', 'second decision')))
                    )
        if evidence == 'green-versus-failed':
            handle.write(f'FAILED {node} - assertion\n1 failed in 0.1s\n')
            return 1
        handle.write('1 passed in 0.1s\n')
        return 0

    monkeypatch.setattr(verifysteps, 'boxed', _unboxed)
    monkeypatch.setattr(verifysteps, 'LINT_STEPS', ())
    monkeypatch.setattr(verifysteps, '_tee', step)
    verdict = verifysteps.run_verify(tmp_path, ('tests',), hooks=False)
    assert verdict.result.outcome is Conclusion.INCONCLUSIVE, verdict.result


#: A red run. The short summary NAMES the three, which is what lets a FAIL be actionable.
FAILING = """=========================== short test summary info ============================
FAILED tests/test_units.py::test_a_bare_float_is_refused - AssertionError: assert None
FAILED tests/test_paths.py::test_the_root_is_the_checkout - KeyError: 'root'
FAILED tests/test_log.py::test_emit_writes_one_line - AssertionError
3 failed, 304 passed in 14.8s
"""

#: THE MEASURED CASE: a collection error, an ``Interrupted`` banner, and a clean-looking count line
#: in ONE output. Anything that reads the last line and stops calls this a pass.
INTERRUPTED = """==================================== ERRORS ====================================
ERROR tests/test_optimiser.py - ModuleNotFoundError: No module named 'consumer-c'
!!!!!!!!!!!!!!!!!!! Interrupted: 3 errors during collection !!!!!!!!!!!!!!!!!!!!
collected 307 items / 3 errors
307 passed in 0.44s
"""

#: A run that said nothing at all -- a segfault, a killed worker, a wrapper that swallowed stdout.
SILENT = ''

#: A run whose summary names failures the output never attributes to a node id.
UNNAMED = '2 failed, 40 passed in 3.1s\n'

#: A run with skips, in the shape ``verify`` asks pytest for: ONE LINE PER SKIP, naming the NODE ID.
#: MEASURED 2026-10-07 against the installed pytest: ``--no-fold-skipped`` turns the grouped
#: ``SKIPPED [2] tests/test_vendor.py:31: reason`` into ``SKIPPED <node id> - <reason>``, which is
#: ``_pytest.terminal.show_skipped_unfolded``. The folded line is the one that carries a LINE NUMBER
#: and no node id, and a line number is what moves when an unrelated edit inserts a comment above it.
SKIPPING = """=========================== short test summary info ============================
SKIPPED tests/test_vendor.py::test_a - needs the vendor engine
SKIPPED tests/test_vendor.py::test_b - needs the vendor engine
300 passed, 2 skipped in 9.0s
"""

#: The same run WITHOUT ``-rs``: the skips are counted and not one of them is named.
COUNTED_NOT_NAMED = '300 passed, 2 skipped in 9.0s\n'

#: A suite that skipped itself into a green verdict. Every skip here could be declared, and the
#: ceiling is the only thing between this text and a PASS over five executed tests.
MOSTLY_SKIPPED = (
    """=========================== short test summary info ============================
"""
    + ''.join(f'SKIPPED tests/test_vendor.py::test_{n} - needs the vendor engine\n' for n in range(20))
    + """5 passed, 20 skipped in 1.0s
"""
)

#: The MODULE, which is a prefix of every node id inside it.
VENDOR = 'tests/test_vendor.py'

#: The two node ids :data:`SKIPPING` reports, spelled the way the allowance has to.
VENDOR_A = 'tests/test_vendor.py::test_a'
VENDOR_B = 'tests/test_vendor.py::test_b'


@pytest.fixture(autouse=True)
def _fresh_family(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every ``main`` here judges a planted run, never this box's forge: the family check is its own file."""
    monkeypatch.setattr(verify, 'lock_freshness', lambda _root: None)


def _verdict(reports: tuple[StepReport, ...], log: Path) -> Verdict:
    """Build a verdict over *reports*, with the two plumbing fields held constant.

    A helper rather than a fixture because two of these tests want DIFFERENT reports over the same
    tree and env, and the point of every one of them is the reports.
    """
    return build_verdict(reports, tree='sha256:deadbeef', env='cafe1234', spec='verify', log=LogRef.of(log))


@pytest.fixture
def log(tmp_path: Path) -> Path:
    path = tmp_path / 'verify.log'
    path.write_text('$ ruff check .\nAll checks passed!\n', encoding='utf-8')
    return path


class TestReadingPytest:
    def test_a_clean_run_reports_and_names_nothing(self) -> None:
        """The settling case: a summary, no failures, and nothing that could have cut it short."""
        report = read_pytest(CLEAN, returncode=0)
        assert report.truncated == ()
        assert report.failures == ()
        assert report.reported == ('pytest',)

    def test_a_failing_run_names_every_failure(self) -> None:
        """A red verdict that cannot say WHICH test was red is the refusal a count pin is."""
        report = read_pytest(FAILING, returncode=1)
        assert report.truncated == ()
        assert report.failures == (
            'tests/test_units.py::test_a_bare_float_is_refused',
            'tests/test_paths.py::test_the_root_is_the_checkout',
            'tests/test_log.py::test_emit_writes_one_line',
        )
        assert set(report.failures) <= set(report.reported), 'a named failure must be a node that reported'

    def test_the_interrupted_run_is_not_a_pass_and_is_not_a_fail(self) -> None:
        """THE MEASURED CASE. 307 collected, 3 collection errors, zero run, "307 passed" printed."""
        report = read_pytest(INTERRUPTED, returncode=2)
        assert report.reported == (), 'nothing reported an outcome, so nothing may be promoted'
        assert report.failures == (), 'a run that executed nothing has no failure to attribute'
        joined = ' | '.join(report.truncated)
        assert 'interrupted' in joined
        assert '3 error(s) during collection' in joined

    def test_output_with_no_summary_line_cannot_settle(self) -> None:
        """An empty output is a run that said nothing, which is not a run that found nothing wrong."""
        report = read_pytest(SILENT, returncode=0)
        assert 'no parsable summary line' in ' | '.join(report.truncated)

    def test_a_summary_that_outnumbers_its_named_failures_cannot_settle(self) -> None:
        """A summary naming 2 failures over zero node ids is a FAIL that cannot say what it blames."""
        report = read_pytest(UNNAMED, returncode=1)
        assert 'names 2 failure(s) and the output names 0 node id(s)' in ' | '.join(report.truncated)

    def test_a_run_that_executed_nothing_cannot_settle(self) -> None:
        """The floor under the skip allowance: a suite may not skip its way to a green verdict."""
        report = read_pytest('40 deselected in 0.4s\n', returncode=0)
        assert 'executed nothing it could be judged on' in ' | '.join(report.truncated)

    @pytest.mark.parametrize('code', [2, 3, 4, 5, -9])
    def test_every_exit_code_that_is_not_a_result_truncates(self, code: int) -> None:
        """0 and 1 are the only two exit codes that describe a run which reached its tests."""
        assert read_pytest(CLEAN, returncode=code).truncated != ()


class TestReadingRuff:
    def test_a_clean_step_reports_itself(self) -> None:
        assert read_lint('ruff check .', 0) == StepReport(name='ruff check .', reported=('ruff check .',))

    def test_violations_are_a_named_failure(self) -> None:
        assert read_lint('ruff check .', 1).failures == ('ruff check .',)

    def test_ruff_erroring_is_not_ruff_reporting(self) -> None:
        """A config ruff could not read is the same non-zero to a shell as a dirty tree. Not here."""
        report = read_lint('ruff check .', 2)
        assert report.failures == ()
        assert 'the checker erroring rather than reporting' in ' | '.join(report.truncated)


class TestReadingTypes:
    def test_a_crashed_pyright_is_a_named_failure_that_never_truncates_the_tests(self, tmp_path: Path) -> None:
        """Pyright crashing is pyright's red, not a hole in the pytest proof: every test still reports."""
        report = read_types('pyright', 2)
        assert report.truncated == ()
        assert report.failures == ('pyright',)
        log = tmp_path / 'v.log'
        log.write_text('1 passed\n', encoding='utf-8')
        verdict = _verdict((report, StepReport(name='pytest', reported=('pytest', 't.py::a'))), log)
        assert verdict.result.proof is not None
        assert verdict.result.proof.complete

    def test_a_clean_and_a_counted_pyright_read_as_lint(self) -> None:
        assert read_types('pyright', 0) == read_lint('pyright', 0)
        assert read_types('pyright', 1) == read_lint('pyright', 1)


class TestTheSkipRatchet:
    """BOTH DIRECTIONS, and the default that leaves every repo where it already was.

    The allowance exists because the strict reading -- any skip truncates -- is correct and
    unusable across four repos: a tool that answers INCONCLUSIVE on every invocation forever stops
    being read, and a refusal nobody reads is routed around rather than fixed. What makes the
    allowance a ratchet rather than a loophole is that BOTH sides refuse, and that declaring
    nothing is exactly today's behavior.
    """

    def test_pytest_is_always_asked_to_name_its_skips(self) -> None:
        """The skip letter is load-bearing: a count cannot say WHICH test went quiet.

        Asserted as MEMBERSHIP of the report set rather than as the literal ``-rs``, which is what
        this line used to read. That spelling pinned the whole set to skips-and-nothing-else, so it
        agreed with a `verify` that never asked pytest to name a failure -- and it went green
        throughout, because it was checking the flag against itself rather than against what the
        parser downstream needs. The letters each have their own reason; see `PYTEST_ARGS`.
        """
        assert 's' in PYTEST_ARGS[0]
        assert PYTEST_ARGS[0].startswith('-r')

    def test_pytest_is_asked_for_skips_that_carry_a_node_id(self) -> None:
        """THE OTHER HALF OF ``-rs``, AND IT IS A SEPARATE DECISION.

        MEASURED 2026-10-07 in the installed pytest: ``-rs`` FOLDS the skip summary, and the folded
        line -- ``SKIPPED [2] tests/test_vendor.py:31: needs the vendor`` -- groups skips by
        (file, line, reason). There is no node id in it to match, so every allowance keyed on that
        text is keyed on a LINE NUMBER. ``--no-fold-skipped`` is the documented option that turns
        the same summary into ``SKIPPED <node id> - <reason>``, and a node id is what does not move
        when an unrelated edit inserts five lines above a skip.
        """
        assert '--no-fold-skipped' in PYTEST_ARGS

    def test_a_declared_skip_lets_the_run_settle(self) -> None:
        assert read_pytest(SKIPPING, returncode=0, allowed_skips=(VENDOR,)).truncated == ()

    def test_an_undeclared_skip_truncates_and_is_named(self) -> None:
        """Forward side, and the remedy is printable: the message carries the strings to paste."""
        reasons = ' | '.join(read_pytest(SKIPPING, returncode=0).truncated)
        assert 'skipped and not declared' in reasons
        assert VENDOR_A in reasons
        assert VENDOR_B in reasons

    def test_a_declared_skip_that_did_not_happen_truncates_and_is_named(self) -> None:
        """The other side. Without it the list only ever grows, which is a waiver nothing uses."""
        allowed = (VENDOR, 'tests/test_retired.py::test_a')
        reasons = ' | '.join(read_pytest(SKIPPING, returncode=0, allowed_skips=allowed).truncated)
        assert 'declared in allowed_skips and NOT skipped' in reasons
        assert 'tests/test_retired.py::test_a' in reasons
        assert VENDOR not in reasons.split('NOT skipped')[1]

    def test_a_module_prefix_covers_every_node_in_it_and_a_node_id_pins_one(self) -> None:
        """ONE spelling, said twice: a module prefix covers every test in it, a node id pins one."""
        assert read_pytest(SKIPPING, returncode=0, allowed_skips=(VENDOR,)).truncated == ()
        assert read_pytest(SKIPPING, returncode=0, allowed_skips=(VENDOR_A, VENDOR_B)).truncated == ()
        pinned = ' | '.join(read_pytest(SKIPPING, returncode=0, allowed_skips=(VENDOR_A,)).truncated)
        named = pinned.split('allowed_skips:')[1].split('. A skip')[0].strip()
        assert named == VENDOR_B, 'a pin on one test leaves exactly the other one undeclared'

    def test_a_pin_survives_every_line_above_it_moving(self) -> None:
        """THE DEFECT, restated as the property that fixed it.

        MEASURED in consumer-b: a five-line comment inserted into a test file moved a skip from ``:101``
        to ``:106`` and silently invalidated a pin that had just been re-measured -- and the same
        list read 18 rows in one checkout, 20 in a second and 21 in a third. A node id is the name
        of the test, so the edit that moves the line cannot reach it.
        """
        moved = SKIPPING.replace('test_a', 'test_a')  # the node id is what pytest reports
        assert read_pytest(moved, returncode=0, allowed_skips=(VENDOR_A, VENDOR_B)).truncated == ()
        # And the SHAPE the folded summary prints is not silently read as a node id. It carries a
        # LINE and a bracket count, so no allowance can cover it and the naming floor is what says
        # so -- which is the loud half of the contract: a pytest that folded again would refuse,
        # never quietly re-key every declaration to a line number.
        folded = 'SKIPPED [2] tests/test_vendor.py:31: needs the vendor engine\n300 passed, 2 skipped in 9.0s\n'
        reasons = ' | '.join(read_pytest(folded, returncode=0, allowed_skips=(VENDOR,)).truncated)
        assert 'the short summary names 0' in reasons, (
            'a folded summary names no test, so it must refuse rather than match the bracket count'
        )

    def test_a_windows_spelled_node_id_matches_a_posix_declaration(self) -> None:
        r"""MEASURED 2026-09-16: the separator differs by platform.

        pytest prints ``tests\test_vendor.py`` on Windows and ``tests/...`` on Linux. One
        declaration is committed for both, so the comparison normalizes -- otherwise the same repo
        settles on one box and truncates on the other, which is not a verdict.
        """
        windows = SKIPPING.replace('tests/test_vendor.py', 'tests\\test_vendor.py')
        assert read_pytest(windows, returncode=0, allowed_skips=(VENDOR,)).truncated == ()
        assert VENDOR_A in ' | '.join(read_pytest(windows, returncode=0).truncated)

    def test_a_line_a_test_printed_is_not_read_as_a_skip(self) -> None:
        """``-s`` IS IN THE FAMILY'S addopts: a test's own stdout lands in the same log.

        MEASURED in consumer-b's ``[tool.pytest.ini_options]``, which passes ``-s``. A pattern that
        took any line beginning with the word would read a printed report as an undeclared skip, and
        the run would refuse over a line nothing skipped. Every node id pytest builds names a ``.py``
        path, so the shape is asked for and the printed line fails it.
        """
        printed = 'SKIPPED three cases the vendor does not cover\n300 passed in 9.0s\n'
        reasons = read_pytest(printed, returncode=0, allowed_skips=()).truncated
        assert not any('skipped and not declared' in reason for reason in reasons), reasons

    def test_skips_that_were_counted_but_not_named_truncate(self) -> None:
        """The naming floor: an allowance cannot be checked against skips nobody reported."""
        reasons = ' | '.join(read_pytest(COUNTED_NOT_NAMED, returncode=0, allowed_skips=(VENDOR,)).truncated)
        assert 'the short summary names 0' in reasons
        assert '--no-fold-skipped' in reasons

    def test_the_ceiling_refuses_a_suite_that_skipped_itself_green(self) -> None:
        """An escape hatch needs a CEILING, not just a reason -- and this one is a ratio."""
        reasons = ' | '.join(read_pytest(MOSTLY_SKIPPED, returncode=0, allowed_skips=(VENDOR,)).truncated)
        assert f'above the {SKIP_CEILING:.0%} ceiling' in reasons


class TestTheVanishedSubjectArm:
    """THE ARM THE RUNTIME RATCHET CANNOT BE, and the sibling of ``_debt.COST_IS_CONDITIONAL``.

    consumer-b's own docstring names the shape and says why it has to exist: *"a reason for a marker
    nobody carries is a hole ... A declaration whose subject left must leave with it."*
    ``COST_IS_CONDITIONAL`` has that arm as a test of its own. ``allowed_skips`` did not, because a
    LOCATION cannot be checked without a run -- nothing but pytest knows which line a skip is
    reported at. A node id CAN be: it names a file and a test that either exist or do not.

    The measured harm this closes is consumer-b's own note -- an entry pinned at ``:39`` while the
    marker sat at ``:48``, an *"allowance for a location that no longer exists"*, and every verdict
    from a checkout with no clone reading INCONCLUSIVE until somebody re-measured by hand.
    """

    #: A planted test module, used as the SUBJECT every direction below is taken against.
    BODY: Final = (
        'import pytest\n\n\n'
        '@pytest.mark.skipif(True, reason="no vendor")\n'
        'def test_grey() -> None: ...\n\n\n'
        'class TestGroup:\n'
        '    def test_inside(self) -> None: ...\n'
    )

    def _tree(self, tmp_path: Path) -> Path:
        (tmp_path / 'tests' / 'unit').mkdir(parents=True)
        (tmp_path / 'tests' / 'unit' / 'test_vendor.py').write_text(self.BODY, encoding='utf-8')
        return tmp_path

    def test_a_declaration_whose_file_is_gone_is_refused(self, tmp_path: Path) -> None:
        root = self._tree(tmp_path)
        (root / 'tests' / 'unit' / 'test_vendor.py').unlink()
        assert stale_declarations(root, (VENDOR_A,)) == (VENDOR_A,)

    def test_a_declaration_whose_test_is_gone_is_refused(self, tmp_path: Path) -> None:
        """The half a file check alone cannot see: the file is there and the subject is not."""
        root = self._tree(tmp_path)
        assert stale_declarations(root, ('tests/unit/test_vendor.py::test_deleted',)) == (
            'tests/unit/test_vendor.py::test_deleted',
        )

    def test_a_declaration_whose_subject_is_there_is_not_refused(self, tmp_path: Path) -> None:
        """THE OTHER DIRECTION, or an arm that refuses everything passes the two tests above."""
        root = self._tree(tmp_path)
        live = (
            'tests/unit/test_vendor.py',
            'tests/unit/test_vendor.py::test_grey',
            'tests/unit/test_vendor.py::test_grey[one-1]',
            'tests/unit/test_vendor.py::TestGroup::test_inside',
        )
        assert stale_declarations(root, live) == ()

    def test_a_declaration_that_reaches_outside_the_checkout_is_refused(self, tmp_path: Path) -> None:
        """An allowance is written by the repo it governs and names nothing outside it."""
        root = self._tree(tmp_path)
        outside = tmp_path / 'outside.py'
        outside.write_text('def test_a() -> None: ...\n', encoding='utf-8')
        assert stale_declarations(root, ('../outside.py::test_a',)) == ('../outside.py::test_a',)

    def test_the_arm_needs_no_run_at_all(self, tmp_path: Path) -> None:
        """It reads the tree, which is why it binds on an invocation that selected one test.

        ``skipallowance.skip_shortfall``'s stale arm is gated on a COMPLETE suite census -- a selected run cannot
        judge another test's allowance retired -- so without this the hole is open on every targeted
        invocation, which is most of them.
        """
        root = self._tree(tmp_path)
        assert read_pytest(SKIPPING, returncode=0, allowed_skips=(), complete_skip_census=False).truncated != ()
        assert stale_declarations(root, ()) == ()


class TestTheDeclaration:
    """Reading ``[tool.dev_lab.verify] allowed_skips`` out of a project's own pyproject."""

    def _write(self, root: Path, body: str) -> Path:
        (root / 'pyproject.toml').write_text(body, encoding='utf-8')
        return root

    def test_a_project_with_no_pyproject_declares_nothing(self, tmp_path: Path) -> None:
        assert declared_skips(tmp_path) == ()

    def test_a_pyproject_with_no_verify_table_behaves_exactly_as_today(self, tmp_path: Path) -> None:
        """The default that matters: a repo that declares nothing is unchanged, byte for byte."""
        root = self._write(tmp_path, '[project]\nname = "thing"\n\n[tool.ruff]\nline-length = 120\n')
        assert declared_skips(root) == ()
        assert read_pytest(SKIPPING, returncode=0, allowed_skips=declared_skips(root)).truncated != ()

    def test_a_declared_list_is_read_sorted_and_deduplicated(self, tmp_path: Path) -> None:
        root = self._write(
            tmp_path,
            '[tool.dev_lab.verify]\nallowed_skips = ["tests/b.py", "tests/a.py", "tests/b.py"]\n',
        )
        assert declared_skips(root) == ('tests/a.py', 'tests/b.py')

    @pytest.mark.parametrize(
        'body',
        [
            '[tool.dev_lab.verify]\nallowed_skips = "tests/a.py"\n',
            '[tool.dev_lab.verify]\nallowed_skips = [1, 2]\n',
            '[tool.dev_lab.verify]\nallowed_skips = ["tests/a.py", ""]\n',
        ],
        ids=['a bare string', 'a list of integers', 'a list holding an empty entry'],
    )
    def test_a_malformed_allowance_is_refused_rather_than_defaulted(self, tmp_path: Path, body: str) -> None:
        """NOT an empty set.

        A declaration nobody could parse exempts nothing while its author believes it exempted
        everything -- and the author never finds out, because the tool is
        green either way.
        """
        with pytest.raises(MalformedAllowance, match='not a list of non-empty strings'):
            declared_skips(self._write(tmp_path, body))


class TestTheVerdict:
    def test_three_clean_steps_pass(self, log: Path) -> None:
        reports = (
            read_lint('ruff check .', 0),
            read_lint('ruff format --check .', 0),
            read_pytest(CLEAN, returncode=0),
        )
        verdict = _verdict(reports, log)
        assert verdict.result.outcome is Conclusion.PASS
        assert EXIT_CODES[verdict.result.outcome] == 0

    def test_a_failing_suite_fails_with_its_failures_named(self, log: Path) -> None:
        reports = (
            read_lint('ruff check .', 0),
            read_lint('ruff format --check .', 0),
            read_pytest(FAILING, returncode=1),
        )
        verdict = _verdict(reports, log)
        assert verdict.result.outcome is Conclusion.FAIL
        assert 'tests/test_paths.py::test_the_root_is_the_checkout' in verdict.result.failures
        assert EXIT_CODES[verdict.result.outcome] == 1

    def test_the_interrupted_suite_leaves_the_whole_verdict_inconclusive(self, log: Path) -> None:
        """Two green steps cannot promote a third that never ran -- and the exit code says so."""
        reports = (
            read_lint('ruff check .', 0),
            read_lint('ruff format --check .', 0),
            read_pytest(INTERRUPTED, returncode=2),
        )
        verdict = _verdict(reports, log)
        assert verdict.result.outcome is Conclusion.INCONCLUSIVE
        assert 'pytest' in verdict.result.reason, 'the silent step must be named, not counted'
        assert EXIT_CODES[verdict.result.outcome] == 3, 'the producer contract: 2 is a refused argv'
        assert EXIT_CODES[Conclusion.FAIL] != EXIT_CODES[Conclusion.INCONCLUSIVE], 'the two remedies differ'

    def test_a_step_that_never_launched_is_silent_by_name(self, log: Path) -> None:
        """``selected`` comes from the step NAMES, which is the only way ``silent`` means anything."""
        reports = (
            read_lint('ruff check .', 0),
            StepReport(name='ruff format --check .'),
            read_pytest(CLEAN, returncode=0),
        )
        verdict = _verdict(reports, log)
        assert verdict.result.outcome is Conclusion.INCONCLUSIVE
        assert 'silent: ruff format --check .' in verdict.result.reason

    def test_the_verdict_stamps_a_log_a_later_reader_can_check(self, log: Path) -> None:
        """The stamp is the only artifact a reader who was not there gets, so it round-trips."""
        verdict = _verdict((read_lint('ruff check .', 0), read_pytest(CLEAN, returncode=0)), log)
        verdict.stamp()
        citation = verify_log(log)
        assert citation.result == 'pass'
        assert citation.tree == 'sha256:deadbeef'
        assert citation.spec == 'verify'


class TestTheRoot:
    def test_the_root_is_this_checkout(self) -> None:
        """Asked of git, against the REAL repo -- a marker walk would answer for a nested package."""
        assert project_root(Path(__file__).parent) == Path(__file__).resolve().parents[1]

    def test_a_directory_outside_any_checkout_is_refused(self, tmp_path: Path) -> None:
        """Refused rather than guessed: a fallback root is a well-formed verdict about another tree."""
        with pytest.raises(SystemExit, match='could not find a git checkout'):
            project_root(tmp_path)


class TestTheTee:
    def test_the_first_line_reaches_the_log_before_the_slow_step_exits(self, tmp_path: Path) -> None:
        """THE CONTROL FOR THE STREAMING DEFECT, MEASURED 2026-09-16 on consumer-b.

        A run sat 26+ minutes with nothing in its log but the two ruff lines while pytest was
        genuinely working the whole time -- the log's mtime was frozen, and settling whether the run
        was alive needed sampling the process's CPU counter from outside, a diagnosis nobody should
        need for their own ``verify``. ``.claude/rules/workflow.md`` states the property this test
        pins: "Tell slow from dead by PROGRESS PER WORKER, never by whether the run as a whole is
        still writing."

        Asserting only the FINAL log content (the shape every other test in this file uses) passes
        just as happily against the broken version -- both write everything eventually. So this test
        watches the log WHILE the step is still running, from a second thread. It plants a real
        subprocess rather than a fixture, because the defect was in the plumbing (``_tee``'s own
        flushing and the child's own stdout buffering), not in anything that could be modeled as a
        string.

        THE ASSERTION IS AN ORDERING, NOT A DEADLINE, and that is deliberate. It used to be a 1.1s
        watch against a 1.2s sleep -- a 100ms wall-clock margin, on a box that routinely runs
        several gates at once, and it flaked there once already. A margin that thin does not measure
        streaming, it measures scheduler luck, and a flaky guard is a guard somebody disables. So
        the child now BLOCKS on a sentinel file that the watcher writes only after it has SEEN the
        first line in the log: the step cannot exit until that observation has happened, so no
        timing holds the property up. The bound that remains is a generous liveness stop, not the
        property -- against the buffered version the first line never lands while the child runs,
        the watcher releases the child anyway so the test terminates instead of hanging, and the
        flag it failed to set is what reds.
        """
        script = tmp_path / 'slow_step.py'
        release = tmp_path / 'release'
        script.write_text(
            'import pathlib, time\n'
            "print('first line', flush=True)\n"
            f'release = pathlib.Path({str(release)!r})\n'
            'deadline = time.monotonic() + 10.0\n'
            'while not release.exists() and time.monotonic() < deadline:\n'
            '    time.sleep(0.02)\n'
            "print('second line', flush=True)\n",
            encoding='utf-8',
        )
        log = tmp_path / 'log.txt'
        seen_first_before_second_printed = False

        def watch() -> None:
            nonlocal seen_first_before_second_printed
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if log.exists() and 'first line' in log.read_text(encoding='utf-8'):
                    seen_first_before_second_printed = True
                    break
                time.sleep(0.02)
            release.write_text('go', encoding='utf-8')

        watcher = threading.Thread(target=watch)
        with log.open('w', encoding='utf-8') as handle:
            watcher.start()
            code = tee_step([sys.executable, str(script)], cwd=tmp_path, handle=handle)
        watcher.join()

        assert code == 0
        assert seen_first_before_second_printed, (
            'the first line must be visible in the log WHILE the step is still running, not only '
            'after it exits -- a reader watching a slow step must see it, not have to guess'
        )
        written = log.read_text(encoding='utf-8')
        assert 'first line' in written
        assert 'second line' in written


class TestThePlantedControl:
    @pytest.mark.parametrize(
        ('selection', 'output', 'expected'),
        [
            (
                ('tests/test_selected.py::test_a', 'tests/test_selected.py::test_b', 'tests/test_selected.py::test_c'),
                '3 passed in 0.1s\n',
                Conclusion.PASS,
            ),
            (
                ('tests/test_selected.py::test_a',),
                'SKIPPED tests/test_selected.py::test_a - unavailable\n20 passed, 1 skipped in 0.1s\n',
                Conclusion.INCONCLUSIVE,
            ),
            ((), '3 passed in 0.1s\n', Conclusion.INCONCLUSIVE),
            (('-v',), '3 passed in 0.1s\n', Conclusion.INCONCLUSIVE),
            (('-k', 'selected'), '3 passed in 0.1s\n', Conclusion.PASS),
            (('-m', 'selected'), '3 passed in 0.1s\n', Conclusion.PASS),
            (('--deselect', 'tests/test_other.py'), '3 passed in 0.1s\n', Conclusion.PASS),
            (('--deselect=tests/test_other.py',), '3 passed in 0.1s\n', Conclusion.PASS),
            (('--unknown-selection',), '3 passed in 0.1s\n', Conclusion.INCONCLUSIVE),
            (('tests/test_selected.py::test_a', '-n', '0'), '3 passed in 0.1s\n', Conclusion.PASS),
            (('tests/test_selected.py::test_a[slab-7]', '-n', '0'), '3 passed in 0.1s\n', Conclusion.PASS),
            (
                ('tests/test_selected.py::test_a', '--timeout=0', '--durations=0', '-n', '0'),
                '3 passed in 0.1s\n',
                Conclusion.PASS,
            ),
            (('tests/test_selected.py::test_a', '-n'), '3 passed in 0.1s\n', Conclusion.INCONCLUSIVE),
        ],
        ids=[
            'three-nodes-not-a-global-census',
            'scoped-undeclared-skip',
            'full-stale',
            'verbose-is-still-full',
            'keyword-scope',
            'marker-scope',
            'deselect-scope',
            'inline-deselect-scope',
            'unknown-scope-refuses',
            'serial-one-node',
            'serial-one-parametrized-node',
            'price-one-node',
            'a-width-with-no-value-refuses',
        ],
    )
    def test_verify_judges_skip_retirement_only_from_a_complete_census(
        self, tmp_path, monkeypatch, selection, output, expected
    ) -> None:
        """Drive the real runner/parser boundary; only process execution is a recorded-output double.

        The three-node selection reproduces the WDG 2026-10-05 raw-three-pass refusal. Another
        file's declaration cannot be called retired by a run that never selected it. Conversely,
        narrowing the selection cannot admit an observed undeclared skip, and a display flag
        cannot disable the full-suite reverse ratchet.
        """
        subprocess.run(
            [shutil.which('git') or 'git', 'init', '-q', str(tmp_path)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        (tmp_path / 'pyproject.toml').write_text(
            '[tool.dev_lab.verify]\nallowed_skips = ["tests/test_other.py"]\n' + _OUTPUT, encoding='utf-8'
        )
        # THE DECLARED SUBJECT IS PLANTED, because `stale_declarations` refuses one whose file is gone
        # before any step launches -- and this control is about the SCOPE of the runtime ratchet, not
        # about a vanished subject. Left unplanted, every case below would truncate for the same
        # unrelated reason and the parameterization would stop distinguishing anything.
        (tmp_path / 'tests').mkdir()
        (tmp_path / 'tests' / 'test_other.py').write_text('def test_a() -> None: ...\n', encoding='utf-8')
        commands = []

        def recorded_step(command, *, cwd, handle, extra_env=None, **_where: object) -> int:
            assert cwd == tmp_path
            commands.append(tuple(command))
            if 'pytest' in command:
                assert extra_env is not None
            text = output if 'pytest' in command else 'All checks passed!\n'
            if 'pytest' in command:
                _record_passes(extra_env, 20 if '1 skipped' in output else 3)
                if '1 skipped' in output:
                    CellRecorder(Path(extra_env[OUTCOMES_DIR_VAR]) / 'cells.jsonl').record(
                        'tests/test_selected.py::test_a',
                        TestCell(Cell(Status.NOT_APPLICABLE, reason=Reason('not_applicable', 'unavailable'))),
                    )
            handle.write(text)
            handle.flush()
            return 0

        monkeypatch.setattr(verifysteps, 'boxed', _unboxed)
        monkeypatch.setattr(verifysteps, '_tee', recorded_step)
        verdict = verifysteps.run_verify(tmp_path, selection)
        expected_command = (
            sys.executable,
            '-m',
            'pytest',
            *PYTEST_ARGS,
            *LEDGER_PLUGIN,
            *verifysteps.OUTCOME_PLUGIN,
            *serialpass.PLUGIN,
        )
        coverage = commands[-1][len(expected_command) : len(commands[-1]) - len(selection)]
        assert commands[-1] == (*expected_command, *coverage, *selection)
        assert coverage[0] == '--cov', coverage
        assert verdict.selector.spec == ' '.join(('verify', *selection))
        assert verdict.result.outcome is expected
        if selection == ('--unknown-selection',) or selection[-1:] == ('-n',):
            assert 'cannot establish skip census scope' in verdict.result.reason
        elif selection and selection != ('-v',) and expected is Conclusion.INCONCLUSIVE:
            assert 'not declared' in verdict.result.reason
        if not selection or selection == ('-v',):
            assert 'NOT skipped' in verdict.result.reason

    def test_a_declaration_whose_subject_left_refuses_before_anything_launches(self, tmp_path, monkeypatch) -> None:
        """THE WIRING, AND IT IS THE HALF THAT MAKES `stale_declarations` MORE THAN A READER.

        Driven through the REAL ``run_verify``: a checkout whose only declaration names a test that
        is not there must refuse, and it must refuse WITHOUT the pytest step having run -- that is
        the whole difference between this arm and the runtime ratchet, which needs a complete suite
        census and a completed run to say anything at all.
        """
        subprocess.run(
            [shutil.which('git') or 'git', 'init', '-q', str(tmp_path)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        (tmp_path / 'pyproject.toml').write_text(
            '[tool.dev_lab.verify]\nallowed_skips = ["tests/test_gone.py::test_vanished"]\n' + _OUTPUT, encoding='utf-8'
        )
        launched: list[tuple[str, ...]] = []

        def recorded_step(command, *, cwd, handle, extra_env=None, **_where: object) -> int:
            assert cwd == tmp_path
            launched.append(tuple(command))
            if 'pytest' in command:
                assert extra_env is not None
                _record_passes(extra_env)
            handle.write('1 passed in 0.1s\n')
            handle.flush()
            return 0

        monkeypatch.setattr(verifysteps, 'boxed', _unboxed)
        monkeypatch.setattr(verifysteps, '_tee', recorded_step)
        verdict = verifysteps.run_verify(tmp_path)
        assert verdict.result.outcome is Conclusion.INCONCLUSIVE
        assert 'tests/test_gone.py::test_vanished' in verdict.result.reason
        assert 'allowed_skips' in verdict.result.reason
        pytest_step = [command for command in launched if 'pytest' in command]
        assert pytest_step, 'the run must still have reached pytest -- the refusal is added, not an early exit'

    def test_a_planted_interruption_flips_a_clean_text(self) -> None:
        """THE CONTROL, and it has both halves: the guard fires on the plant and not on the clean text.

        The plant is the SMALLEST edit that matters -- the same clean output with the banner pytest
        prints when it stops early -- so what this proves is that the banner is what the parser is
        reading, and not some other difference between two hand-written fixtures.
        """
        assert read_pytest(CLEAN, returncode=0).truncated == (), 'the floor: the clean text must settle'
        planted = CLEAN + '!!!!!!!!!!!!!!!!!!! Interrupted: 3 errors during collection !!!!!!!!!!!!!!!!!!!!\n'
        assert read_pytest(planted, returncode=0).truncated != (), 'the banner alone must refuse promotion'

    def test_a_planted_skip_on_either_side_of_the_allowance_is_refused(self) -> None:
        """THE CONTROL FOR THE RATCHET, with its floor and both of its sides.

        The floor first -- the declared-and-observed case must SETTLE, or "it refuses everything"
        would pass for "it refuses the right things". Then each side is planted separately, so a
        ratchet that had quietly lost one half cannot hide behind the other.
        """
        assert read_pytest(SKIPPING, returncode=0, allowed_skips=(VENDOR,)).truncated == ()
        assert read_pytest(SKIPPING, returncode=0, allowed_skips=()).truncated != (), 'undeclared must refuse'
        stale = read_pytest(SKIPPING, returncode=0, allowed_skips=(VENDOR, 'tests/planted.py'))
        assert stale.truncated != (), 'a declaration nothing used must refuse'

    def test_the_pytest_flags_ASK_FOR_the_names_every_check_compares(self) -> None:
        """THE REGRESSION THIS FILE DID NOT CATCH, and the reason it did not.

        Every fixture here hands :func:`read_pytest` a text that ALREADY contains its ``FAILED``
        lines, so the parser was always tested against output no real invocation produced. The flag
        that decides whether pytest emits those lines lives in `verify.py` and was never asserted --
        so `PYTEST_ARGS` could ask for skips alone, and did, and every red run in every repo came
        back INCONCLUSIVE ("nobody knows") instead of FAIL ("these tests failed"). MEASURED on
        consumer-c before the fix: `2 failed, 130 passed` read as `the summary names 2 failure(s)
        and the output names 0 node id(s)`.

        The lesson is narrow and worth keeping: a parser tested only on synthetic input asserts the
        SHAPE it was handed, never that anything produces that shape. This closes the gap by pinning
        the request rather than the response -- `f` and `E` and `s` are each here because a check
        below compares NAMES, and a name pytest was not asked to print cannot be compared.
        """
        assert 'f' in PYTEST_ARGS[0], 'without -rf pytest names no FAILED line and every red run reads INCONCLUSIVE'
        assert 'E' in PYTEST_ARGS[0], 'without -rE an errored test is counted and never named'
        assert 's' in PYTEST_ARGS[0], 'without -rs the two-sided skip ratchet has only a number to check'
        assert PYTEST_ARGS[0].startswith('-r'), 'these letters are only meaningful as a -r report set'

    def test_a_failing_run_settles_as_FAIL_and_names_which_test(self) -> None:
        """The property the flags buy, asserted end to end rather than trusted.

        A red suite must reach FAIL -- a settled verdict a caller can act on -- and carry the node
        id with it. If this ever returns INCONCLUSIVE again, the failures stopped being named.
        """
        report = read_pytest(FAILING, returncode=1)
        assert report.truncated == (), f'a plainly-failing run must SETTLE, not truncate: {report.truncated}'
        assert report.failures, 'a failing run that names no test is the defect the -r set exists to prevent'

    def test_a_planted_uncovered_step_cannot_be_promoted(self, log: Path) -> None:
        """The other half of the control, at the verdict level rather than the parser level."""
        clean = (read_lint('ruff check .', 0), read_pytest(CLEAN, returncode=0))
        assert _verdict(clean, log).result.outcome is Conclusion.PASS
        planted = (*clean, StepReport(name='a step that never launched'))
        assert _verdict(planted, log).result.outcome is Conclusion.INCONCLUSIVE


class TestTheTeeOnAConsoleThatCannotCarryTheCharacter:
    """THE WHOLE CHAIN, planted: a child's character must not cost the run its verdict.

    THE REPRODUCTION, 2026-09-18. A consumer-b verify died with
    ``UnicodeEncodeError: 'charmap' codec can't encode character '\u2713'`` inside
    ``_tee -> lab_commons.log.emit``, on a cp1252 stdout. The run then had no verdict AND no log --
    the one state ``workflow.md`` says proves nothing. ``TestEmitOnAConsoleThatCannotCarryTheCharacter``
    in ``test_log.py`` controls the writer; this controls the PLUMBING around it, with a real child
    process, because that is where the character enters.

    IT ALSO PINS THE TWO PROMISES APART, which is the substantive claim of the fix. The LOG is
    opened utf-8 and keeps the character byte for byte -- it is the evidence a ``log=sha256:...``
    citation is re-read from. The CONSOLE is a VIEW of that log and may lose a glyph to ``?``. Only
    one of the two is evidence, so only one of them has to be lossless.
    """

    def test_a_planted_non_cp1252_character_leaves_a_verdict_and_a_lossless_log(self, tmp_path: Path) -> None:
        script = tmp_path / 'loud_step.py'
        script.write_text("print('spinner \u2713 done')\n", encoding='utf-8')
        log = tmp_path / 'log.txt'
        console = io.TextIOWrapper(io.BytesIO(), encoding='cp1252', newline='')

        with log.open('w', encoding='utf-8') as handle, contextlib.redirect_stdout(console):
            code = tee_step([sys.executable, str(script)], cwd=tmp_path, handle=handle)

        assert code == 0, 'the step must still report its own exit code rather than dying in the tee'
        assert 'spinner ✓ done' in log.read_text(encoding='utf-8'), 'the evidence keeps every byte'
        assert b'spinner ? done' in console.buffer.getvalue(), 'the view degrades, in the place it degraded'


class TestTheTeeOnAColoredStep:
    r"""THE WHOLE CHAIN, planted: a colored FAIL must stay a FAIL, and nothing else may change.

    THE REPRODUCTION, 2026-09-18, driven through the REAL reader. ``read_pytest`` over a short
    summary whose ``FAILED`` carries pytest's own ``--color=yes`` escapes answered
    ``truncated=('the summary names 1 failure(s) and the output names 0 node id(s)...',)`` -- a
    genuine red arriving as an INCONCLUSIVE, because ``_FAILED_NODE`` is anchored at ``^FAILED``
    and ``\x1b[31mFAILED`` does not start there. That is every red in every repo which colors its
    output, and the direction is SAFE, which is why it went unnoticed. ``_tee`` now strips CSI, so
    the log, the console and the parser all read ONE text.

    THREE DIRECTIONS, and the second and third are what make the first mean anything: the colored
    line must be caught, a PLAIN line must still come through byte for byte, and a line holding a
    literal ``ESC`` that is not a CSI sequence must not be mangled by a pattern that eats
    "anything after an ESC".
    """

    #: The exact bytes pytest prints for a failure under ``--color=yes`` -- MEASURED 2026-09-18 with
    #: ``FORCE_COLOR=1`` on this box rather than hand-written. The node id is ITSELF wrapped, which is
    #: why loosening the anchor would have produced a FAIL naming a test that does not exist.
    COLORED = (
        '\x1b[31mFAILED\x1b[0m test_c.py::\x1b[1mtest_a\x1b[0m - assert 0\n'
        '\x1b[31m==== \x1b[31m\x1b[1m1 failed\x1b[0m, \x1b[32m1 passed\x1b[0m\x1b[31m in 0.3s\x1b[0m ====\n'
    )

    #: The same run with no color at all: what the log has always held, and what must not move.
    PLAIN = 'FAILED test_c.py::test_a - assert 0\n==== 1 failed, 1 passed in 0.3s ====\n'

    def _teed(self, tmp_path: Path, text: str) -> str:
        """Drive the REAL ``_tee`` over a real child printing *text*, and answer what the LOG holds."""
        script = tmp_path / 'colored_step.py'
        script.write_text(f'import sys\nsys.stdout.write({text!r})\n', encoding='utf-8')
        log = tmp_path / 'log.txt'
        with log.open('w', encoding='utf-8') as handle, contextlib.redirect_stdout(io.StringIO()):
            assert tee_step([sys.executable, str(script)], cwd=tmp_path, handle=handle) == 0
        return log.read_text(encoding='utf-8')

    def test_the_parser_reads_a_raw_colored_red_as_a_refusal(self) -> None:
        """THE FLOOR: the defect is real AT THE PARSER, so stripping upstream is not a no-op."""
        assert read_pytest(self.PLAIN, returncode=1).failures == ('test_c.py::test_a',)
        assert read_pytest(self.COLORED, returncode=1).truncated != (), (
            'if the raw colored text already parsed cleanly there would be nothing here to fix, and '
            'every assertion below would pass for the wrong reason'
        )

    def test_a_planted_colored_failure_is_named_after_the_tee(self, tmp_path: Path) -> None:
        """DIRECTION ONE: through the real plumbing the red is a red, and it NAMES its node id."""
        report = read_pytest(self._teed(tmp_path, self.COLORED), returncode=1)
        assert report.truncated == (), f'a colored red must settle as a FAIL, not truncate: {report.truncated}'
        assert report.failures == ('test_c.py::test_a',), 'and the node id must be the one that failed, unwrapped'

    def test_a_plain_step_is_teed_byte_for_byte(self, tmp_path: Path) -> None:
        """DIRECTION TWO, and without it a lossy re-encode would have passed direction one.

        The log is the citable evidence. A fix that reached every line and changed ANY of them would
        rewrite what four repos' ``log=sha256:...@lines`` citations are re-read from.
        """
        banner = f'$ {sys.executable} {tmp_path / "colored_step.py"}\n'
        assert self._teed(tmp_path, self.PLAIN) == banner + self.PLAIN

    def test_a_literal_escape_in_legitimate_content_survives(self, tmp_path: Path) -> None:
        r"""DIRECTION THREE: CSI is a GRAMMAR, and a lone ESC is content rather than a sequence.

        A test asserting on ``\x1b`` -- this repo has one for the console writer -- prints it, and a
        pattern eating "ESC and then whatever" would silently delete the rest of that line from the
        evidence. The carriage return is in the same plant: universal-newline translation splits it
        into lines, which is ugly and never fatal, and that behavior predates this fix.
        """
        content = "FAILED t.py::test_esc - AssertionError: assert '\x1b' == '\x1bnot a csi'\n"
        assert self._teed(tmp_path, content).endswith(content), 'a lone ESC is not a CSI sequence and is not eaten'
        teed = self._teed(tmp_path, 'progress 1\rprogress 2\ndone\n')
        assert 'progress 1' in teed, 'a bare CR still splits into lines rather than being swallowed'
        assert 'progress 2' in teed
        assert 'done' in teed


@pytest.fixture(autouse=True)
def _as_the_producer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests here drive a FULL run, which only a producer ``forge serve`` spawned may take."""
    for name, value in producing(part_context(BASE), 'a' * 40).items():
        monkeypatch.setenv(name, value)


def test_a_full_run_outside_a_producer_is_refused_with_the_remedy(monkeypatch, tmp_path: Path, capsys) -> None:
    """VERDICTS-FROM-THE-FORGE: no claim, no full suite -- refused before anything runs or waits."""
    _cached(monkeypatch, tmp_path)
    monkeypatch.delenv(PRODUCING_VAR)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: pytest.fail('a full suite ran outside a producer'))
    assert verify.main(['--', '-q']) == ProducerExit.USAGE
    assert 'push; the forge produces the part' in capsys.readouterr().err


def test_a_selection_is_a_measure_needs_no_claim_and_waits_briefly(monkeypatch, tmp_path: Path) -> None:
    """THE CONTROL: a named path runs without a claim, on the short measure wait, never the producer's."""
    _cached(monkeypatch, tmp_path)
    monkeypatch.delenv(PRODUCING_VAR)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'a.py').write_text('', encoding='utf-8')
    waits: list[float] = []
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, wait_s, **_k: waits.append(wait_s) or _judged(tmp_path))
    assert verify.main(['--rerun', 'tests/a.py::test_x']) == ProducerExit.PASS
    assert waits == [verifybox.MEASURE_WAIT_S]


def test_a_selected_path_missing_from_the_checkout_is_refused_by_name(monkeypatch, tmp_path: Path, capsys) -> None:
    """O38: a missing path is named with the checkout it was looked for in, before any step runs.

    The planted control is the selection test above: an EXISTING path still runs unchanged.
    """
    _cached(monkeypatch, tmp_path)
    monkeypatch.delenv(PRODUCING_VAR)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'a.py').write_text('', encoding='utf-8')
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: pytest.fail('a step ran for a missing path'))
    argv = ['--', 'tests/a.py', 'tests/gone.mjs', '-k', 'not_a_path', 'tests/b.py::test_x']
    assert verify.main(argv) == ProducerExit.USAGE
    err = capsys.readouterr().err
    assert 'tests/gone.mjs' in err
    assert 'tests/b.py' in err
    assert str(tmp_path) in err
    assert 'not_a_path' not in err, 'an option VALUE is not a selected path'
    assert 'full suite' not in err, 'the refusal names the missing path, not the full-suite rule'


def test_missing_paths_reads_only_selected_paths(tmp_path: Path) -> None:
    (tmp_path / 'tests').mkdir()
    assert verify.missing_paths(tmp_path, ('tests', '-k', 'gone', '--deselect', 'x.py')) == ()
    assert verify.missing_paths(tmp_path, ('tests::t', 'gone.py::t', '-q')) == ('gone.py',)


def test_the_serial_width_value_is_no_path(tmp_path: Path) -> None:
    """`verify --serial` appends `-n 0`: the `0` is the option's value, never a selected path that is missing."""
    (tmp_path / 'tests').mkdir()
    for valued in (('-n', '0'), ('--numprocesses', '0'), ('--durations', '0'), ('--timeout', '0'), ('--dist', 'no')):
        assert verify.missing_paths(tmp_path, ('tests', *valued)) == (), valued
    assert verify.missing_paths(tmp_path, ('tests', '0')) == ('0',), 'PLANTED CONTROL: a bare `0` is a selection'


def test_only_an_argument_naming_the_tree_makes_a_run_targeted(tmp_path: Path) -> None:
    (tmp_path / 'tests').mkdir()
    assert verify.is_targeted(tmp_path, ('tests',))
    assert not verify.is_targeted(tmp_path, ('-k', 'tests_that_do_not_exist')), '-k narrows a full collection'
    assert not verify.is_targeted(tmp_path, ('-k', 'tests')), 'an option VALUE that happens to be a path'
    assert verify.is_targeted(tmp_path, ('-k', 'x', 'tests'))
    assert not verify.is_targeted(tmp_path, ('missing.py',))
    assert not verify.is_targeted(tmp_path, ())


def _judged(tmp_path: Path) -> Verdict:
    log = tmp_path / 'judged.log'
    log.write_text('ran\n', encoding='utf-8')
    report = StepReport(name='hooks', reported=('hooks',), failures=())
    return build_verdict((report,), tree='sha256:' + 'b' * 64, env='env:1', spec='verify', log=LogRef.of(log))


def _patched_main(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, heads: list[str], dirt: list[tuple[str, ...]]
) -> list:
    """Drive ``main`` with the run and the git readings replaced, recording what reaches the status queue."""
    posted: list = []
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "out"\n', encoding='utf-8')
    monkeypatch.setattr(verify, 'project_root', lambda: tmp_path)
    monkeypatch.setattr(verify, 'box_directory', lambda: tmp_path / 'inflight')
    monkeypatch.setattr(verify, 'cache_path', lambda _root: tmp_path / 'runs.jsonl')
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: _judged(tmp_path))
    monkeypatch.setattr(verify, 'head_sha', lambda _root: heads.pop(0))
    monkeypatch.setattr(verify, 'status_paths', lambda _root: dirt.pop(0))
    monkeypatch.setattr(localpart, 'read_cells', lambda _judged: ({'t::a': TestCell(Cell(Status.OK))}, frozenset()))
    monkeypatch.setattr(localpart, 'owners', lambda _root, _sha, reported, _collect: dict.fromkeys(reported, BASE))
    monkeypatch.setattr(localpart, 'present_here', lambda _root: frozenset({'windows'}))
    monkeypatch.setattr(localpart, 'local_record', lambda _root, **fields: fields)
    monkeypatch.setattr(localpart, 'post_local', lambda _root, record, _directory: posted.append(record) or 'posted')
    assert verify.main([]) == EXIT_CODES[Conclusion.PASS]
    return posted


def test_a_judged_clean_run_posts_its_base_part_on_head(monkeypatch, tmp_path: Path) -> None:
    posted = _patched_main(monkeypatch, tmp_path, heads=['a' * 40, 'a' * 40], dirt=[(), ()])
    assert [(record['sha'], record['part'], record['scope']) for record in posted] == [('a' * 40, BASE, 'full')]


def test_a_dirty_tree_queues_nothing_and_keeps_the_exit_code(monkeypatch, tmp_path: Path) -> None:
    posted = _patched_main(monkeypatch, tmp_path, heads=['a' * 40, 'a' * 40], dirt=[('M src/x.py',), ('M src/x.py',)])
    assert posted == []


def test_every_verify_run_loads_the_durations_ledger_plugin() -> None:
    """A targeted run records too: the ledger is a plugin verify passes, not a conftest binding."""
    assert LEDGER_PLUGIN == ('-p', 'dev_lab.dev.durations')


def test_a_duplicate_verify_attaches_to_the_run_in_flight_and_never_runs(monkeypatch, tmp_path: Path) -> None:
    """THE 95-OF-98 PATTERN: a second verify of the same key reads the leader's answer and runs nothing."""
    root, box = tmp_path / 'root', tmp_path / 'inflight'
    (root / 'tests').mkdir(parents=True)
    (root / 'tests' / 'a.py').write_text('', encoding='utf-8')
    box.mkdir()
    monkeypatch.setattr(verify, 'project_root', lambda: root)
    monkeypatch.setattr(verify, 'box_directory', lambda: box)
    monkeypatch.setattr(verify, 'cache_path', lambda _root: tmp_path / 'runs.jsonl')
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: pytest.fail('the duplicate ran the suite'))
    key = verify.run_key(root, ('tests/a.py',))
    answer = {'code': EXIT_CODES[Conclusion.FAIL], 'lines': ['[verdict] result=fail', 'verify: fail (1 failed)']}
    (box / f'{key.digest()}.r1.result').write_text(json.dumps(answer), encoding='utf-8')
    with hold({seat(key): 1}, 60, 'leader', 1, key=f'{seat(key)}:r1'):
        assert verify.main(['tests/a.py']) == EXIT_CODES[Conclusion.FAIL]


def test_the_run_key_is_the_tree_the_env_and_the_selection(tmp_path: Path) -> None:
    """Two selections are two runs; the same selection on the same tree is one."""
    assert verify.run_key(tmp_path, ('a',)) == verify.run_key(tmp_path, ('a',))
    assert verify.run_key(tmp_path, ('a',)) != verify.run_key(tmp_path, ('b',))


def _cached(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Route ``main`` at a planted root, inflight directory and run cache; returns the cache path."""
    cache = tmp_path / 'runs.jsonl'
    monkeypatch.setattr(verify, 'project_root', lambda: tmp_path)
    monkeypatch.setattr(verify, 'box_directory', lambda: tmp_path / 'inflight')
    monkeypatch.setattr(verify, 'cache_path', lambda _root: cache)
    monkeypatch.setattr(verify, 'head_sha', lambda _root: 'a' * 40)
    monkeypatch.setattr(verify, 'status_paths', lambda _root: ())
    return cache


def _unposted(monkeypatch: pytest.MonkeyPatch) -> None:
    """A producer's run whose posting is not the subject: both doors to the forge answer without a call."""
    monkeypatch.setattr(verify, 'post_part', lambda *_a, **_k: 'posted')
    monkeypatch.setattr(verify, 'post_cited', lambda *_a, **_k: 'posted')


def _plant(cache: Path, key: verify.RunKey, result: str) -> None:
    record(cache, CachedRun(key.tree, key.env, key.selector, result, '', 'x.log'))


def test_a_selection_the_cache_already_judged_is_cited_and_not_run(monkeypatch, tmp_path: Path) -> None:
    """THE LOOKUP BEFORE THE RUN: a cached FAIL on this key is the answer, and nothing runs."""
    _unposted(monkeypatch)
    cache = _cached(monkeypatch, tmp_path)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: pytest.fail('a judged selection ran again'))
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'a.py').write_text('', encoding='utf-8')
    _plant(cache, verify.run_key(tmp_path, ('tests/a.py',)), 'FAIL')
    assert verify.main(['tests/a.py']) == EXIT_CODES[Conclusion.FAIL]


def test_rerun_ignores_the_cache(monkeypatch, tmp_path: Path) -> None:
    _unposted(monkeypatch)
    cache = _cached(monkeypatch, tmp_path)
    _plant(cache, verify.run_key(tmp_path, ()), 'FAIL')
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: _judged(tmp_path))
    assert verify.main(['--rerun']) == EXIT_CODES[Conclusion.PASS]


def test_a_promoted_run_is_cached_with_its_commit(monkeypatch, tmp_path: Path) -> None:
    """The one writer: after promotion, the run's key, result and commit enter the cache."""
    _unposted(monkeypatch)
    cache = _cached(monkeypatch, tmp_path)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: _judged(tmp_path))
    assert verify.main([]) == EXIT_CODES[Conclusion.PASS]
    key = verify.run_key(tmp_path, ())
    assert [(run.tree, run.selector, run.result, run.commit) for run in runs(cache)] == [
        (key.tree, key.selector, 'PASS', 'a' * 40)
    ]


def test_an_inconclusive_run_is_not_cached_and_posts_no_part(monkeypatch, tmp_path: Path) -> None:
    """PLANTED: nobody-knows never enters the cache, so it can never be cited, and is no part."""
    cache = _cached(monkeypatch, tmp_path)
    log = tmp_path / 'cut.log'
    log.write_text('ran\n', encoding='utf-8')
    cut = StepReport(name='pytest', reported=(), failures=(), truncated=('the wall fired',))
    verdict = build_verdict((cut,), tree='sha256:' + 'b' * 64, env='env:1', spec='verify', log=LogRef.of(log))
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: verdict)
    assert verify.main([]) == EXIT_CODES[Conclusion.INCONCLUSIVE]
    assert runs(cache) == ()
    unsettled = localpart.post_part(tmp_path, log, 'a' * 40, (), settled=verdict.result.outcome.settled)
    assert unsettled == 'part: not posted -- an INCONCLUSIVE run is no part'


def _postable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, judged: dict[str, str]) -> list[Path]:
    """Route posting at a planted repo whose judged log has *judged* (id -> status) beside it; the records posted."""
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "out"\n', encoding='utf-8')
    record = Record(tmp_path / 'judged.outcomes' / 'cells.jsonl')
    for node, status in judged.items():
        record.outcome(node, Cell(Status(status)))
    monkeypatch.setattr(localpart, 'vocabulary_at', lambda _root, _sha: Vocabulary())
    posted: list[Path] = []
    monkeypatch.setattr(localpart, 'post', lambda _root, path: posted.append(path) or 'posted')
    return posted


def _posted_part(posted: list[Path]) -> tuple[Conclusion, int]:
    (path,) = posted
    assert 'out' in path.parts, 'the record is written under [tool.dev_lab.parts] output'
    part = part_of(read_record(path))
    return part.result, part.ran


def test_a_fresh_pass_posts_a_part_covering_what_it_judged(monkeypatch, tmp_path: Path) -> None:
    """Live 2026-10-11 (lab-commons ff3106e): a full windows verify posted nothing -- its record covered no test."""
    posted = _postable(monkeypatch, tmp_path, {'t::a': 'ok', 't::b': 'ok'})
    _cached(monkeypatch, tmp_path)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: _judged(tmp_path))
    assert verify.main([]) == ProducerExit.PASS
    assert _posted_part(posted) == (Conclusion.PASS, 2)


def test_a_cited_pass_posts_the_cited_runs_part(monkeypatch, tmp_path: Path) -> None:
    """Live 2026-10-11: CITED PASS exited 0 and posted nothing, so serve released it; the cache holds the evidence."""
    posted = _postable(monkeypatch, tmp_path, {'t::a': 'ok'})
    cache = _cached(monkeypatch, tmp_path)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: pytest.fail('a cited selection ran again'))
    key = verify.run_key(tmp_path, ())
    run = CachedRun(key.tree, key.env, key.selector, 'PASS', 'a' * 40, f'{tmp_path / "judged.log"}@sha256:x@1')
    record(cache, run)
    assert verify.main([]) == ProducerExit.PASS
    assert _posted_part(posted) == (Conclusion.PASS, 1)


def test_a_run_that_judged_no_test_still_posts_no_part(monkeypatch, tmp_path: Path) -> None:
    """PLANTED CONTROL: an empty selection is refused by name, never posted as a pass."""
    _postable(monkeypatch, tmp_path, {})
    monkeypatch.setattr(localpart, 'post', platformparts.post)
    said = localpart.post_part(tmp_path, tmp_path / 'judged.log', 'a' * 40, (), settled=True)
    assert 'covers no test' in said


def _unboxed(_root: Path, argv: list[str], **_k: object) -> tuple[list[str], Path | None]:
    """The pytest step as given: these tests are about what verify JUDGES, not the box it runs in."""
    return argv, None


def _record_passes(extra_env: dict[str, str], count: int = 1) -> None:
    """A planted passing process writes the same real Record as the live plugin."""
    recorder = CellRecorder(Path(extra_env[OUTCOMES_DIR_VAR]) / 'cells.jsonl')
    stage = extra_env[serialpass.STAGE_ENV]
    for index in range(count):
        recorder.record(f'tests/test_planted.py::test_{stage}_{index}', TestCell(Cell(Status.OK)))


#: Every verify run writes into the output tree, so a planted repo declares its root.
_OUTPUT: Final = '[tool.dev_lab.parts]\noutput = "out/logs"\n'

#: Why the box refused the step (the ``--outcome`` record ``lab_commons.box.__main__`` writes).
_REFUSED_WHY: Final = 'cpu: wants 4 of 3; verify:other (pid 7) holds 3 until 2026-10-15T00:00:00+00:00'


def _refusing(_root: Path, argv: list[str], *, outcome: Path, **_k: object) -> tuple[list[str], Path]:
    """The box refused the pytest step: its record says so, whatever code the step exits with."""
    write_ended(outcome, Refused(_REFUSED_WHY))
    return argv, outcome


def _unreadable(_path: Path) -> LogRef:
    msg = 'the log is empty'
    raise UnverifiableLog(msg)


def _planted_steps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, pytest_text: str, pytest_code: int) -> None:
    """Run the REAL ``main`` and ``run_verify`` with the seat free, the hooks clean and the steps planted."""
    _cached(monkeypatch, tmp_path)
    # A real checkout: the untargeted run's real ``baselines verify`` step reads ``git ls-files``, and a bare
    # temp directory made it inconclusive, so the planted PASS control could not say PASS.
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(tmp_path)], check=True, timeout=60)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'pyproject.toml').write_text(_OUTPUT, encoding='utf-8')
    monkeypatch.setattr(verify, 'lock_freshness', lambda _root: None)
    monkeypatch.setattr(verifysteps, 'boxed', _unboxed)
    clean = StepReport(name='hooks', reported=('hooks',), failures=())
    monkeypatch.setattr(verifysteps, 'read_hooks', lambda _root, **_kw: clean)

    def tee(command: list[str], *, handle: io.TextIOBase, **_where: object) -> int:
        is_pytest = 'pytest' in command
        if is_pytest and pytest_text == '1 passed in 0.1s\n':
            _record_passes(_where['extra_env'])
        handle.write(pytest_text if is_pytest else '')
        return pytest_code if is_pytest else 0

    monkeypatch.setattr(verifysteps, '_tee', tee)


@pytest.mark.parametrize(
    ('path', 'pytest_text', 'pytest_code', 'plant'),
    [
        ('box refused', '', 1, ('boxed', _refusing)),
        ('empty selection', 'no tests ran in 0.01s\n', 5, None),
        ('unusable log', '1 passed in 0.1s\n', 0, ('LogRef', SimpleNamespace(of=_unreadable))),
    ],
)
def test_every_inconclusive_path_exits_3_through_the_producer_contract(
    monkeypatch, tmp_path: Path, path: str, pytest_text: str, *, pytest_code: int, plant: tuple | None
) -> None:
    """LIVE 2026-10-11: a held-box verify printed `inconclusive` and a `verify && push` chain went on.

    INCONCLUSIVE is ``ProducerExit.INCONCLUSIVE`` (3) on every path: never 0 (a chain proceeds), never 1
    (a red nobody measured -- what ``raise SystemExit(<str>)`` exits with).
    """
    _planted_steps(monkeypatch, tmp_path, pytest_text=pytest_text, pytest_code=pytest_code)
    if plant is not None:
        monkeypatch.setattr(verifysteps, *plant)
    held = path == 'box refused'  # inside a producer the box's no-room is capacity: 4, re-queued (test below)
    assert verify.main(['--rerun']) == (ProducerExit.UNREACHABLE if held else ProducerExit.INCONCLUSIVE), path


def test_a_planted_clean_run_through_the_same_harness_exits_0(monkeypatch, tmp_path: Path) -> None:
    """THE CONTROL for the paths above: the harness can say PASS, so their 3 is each path's own."""
    _unposted(monkeypatch)
    _planted_steps(monkeypatch, tmp_path, pytest_text='1 passed in 0.1s\n', pytest_code=0)
    assert verify.main(['--rerun']) == ProducerExit.PASS


def test_a_held_box_exits_3_from_a_real_process(tmp_path: Path) -> None:
    """THE SHELL'S VIEW of the lock-wait path: ``verify && push`` must stop, so the PROCESS exits 3.

    A child holds every core of a PRIVATE box ledger, and a second ``python -m dev_lab.dev.verify
    --lock-wait "0 s"`` runs against that ledger: its pytest step is refused by the box.

    LIVE 2026-11-26/27: run in THIS checkout, the inner verify's whole-repo lint steps (pyright joined them that
    day) ran inside the enclosing verify's box claim, and the box ended the whole producer run at ~79%
    (``pytest exited 241``, tests/base INCONCLUSIVE). So it runs in a PLANTED git checkout of one probe file:
    its steps judge that checkout alone, and its log lands in the planted output tree, never the producer's.
    """
    records = {'LAB_COMMONS_RESOURCE_DIR': str(tmp_path), BOX_ENV: str(tmp_path / 'box.sqlite')}
    planted = _planted_checkout(tmp_path / 'repo')
    # stdout is the handshake channel; stderr (a box's low-disk watermark warning, say) goes to its own
    # file so a diagnostic line can never stand in front of 'held' -- and it is quoted when the handshake fails.
    diagnostics = tmp_path / 'holder.stderr'
    with diagnostics.open('w', encoding='utf-8') as errors:
        holder = subprocess.Popen(
            [sys.executable, '-c', _HOLD_SEAT],
            env=os.environ | records,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding='utf-8',
        )
    try:
        assert holder.stdout is not None
        handshake = holder.stdout.readline().strip()
        assert handshake == 'held', (
            f'the planted holder never took the light seats: {handshake!r}; '
            f'stderr: {diagnostics.read_text(encoding="utf-8")}'
        )
        done = subprocess.run(
            [
                sys.executable,
                '-m',
                'dev_lab.dev.verify',
                '--rerun',
                '--lock-wait',
                '0 s',
                '--',
                'tests/test_probe.py',
                '-k',
                'held_box_probe',
            ],
            cwd=planted,
            env={name: value for name, value in os.environ.items() if name not in {PRODUCING_VAR, INSIDE_ENV}}
            | records,
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=600,
            check=False,
        )
    finally:
        holder.kill()
        holder.wait(timeout=30)
    if sys.platform in verifybox.UNENFORCED_PLATFORMS:  # no enforcer: the step runs unboxed, held box or not
        assert 'box unenforced' in done.stderr, done.stdout + done.stderr
        # The probe selects no node, so the unboxed run is INCONCLUSIVE on its own proof (exit 3 too):
        # what an unenforced box rules out is the HELD refusal, not the exit code it shares.
        assert 'VERIFY REFUSED' not in done.stderr, 'an unenforced box cannot hold the step'
        return
    assert done.returncode == ProducerExit.REFUSED, done.stdout + done.stderr
    assert done.stderr.rstrip().splitlines()[-1].startswith('VERIFY REFUSED, will not run:'), done.stderr
    assert 'planted-holder' in done.stderr, 'the refusal names the holder'


#: The modules that stop ANOTHER process tree by pid: a verify that loads none cannot signal an enclosing run.
_STOPPERS: Final = frozenset({'dev_lab.dev.stoprun', 'dev_lab.dev.stopapproved', 'dev_lab.dev.shellreaper'})


def _loaded_stoppers(module: str) -> set[str]:
    probe = f'import sys, {module}; print(*sorted(sys.modules))'
    done = subprocess.run(
        [sys.executable, '-c', probe], capture_output=True, text=True, encoding='utf-8', timeout=120, check=True
    )
    return set(done.stdout.split()) & _STOPPERS


@pytest.mark.parametrize(('module', 'stops'), [('dev_lab.dev.verify', False), ('dev_lab.dev.shellreaper', True)])
def test_a_nested_verify_loads_no_door_that_stops_another_tree(module: str, *, stops: bool) -> None:
    """A verify run inside a producer's tree can end only its OWN children (stallwatch, the box it launched).

    The 2026-11-26 producer deaths were the enclosing box's memory claim, not a signal: this pins that no
    verify path can reach a pid-stopping door. PLANTED CONTROL: the shell reaper loads one, so the probe says no.
    """
    assert bool(_loaded_stoppers(module)) is stops, module


def _planted_checkout(root: Path) -> Path:
    """A git checkout of one lint-clean probe test: a real verify there judges it alone, never this repo."""
    (root / 'tests').mkdir(parents=True)
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(root)], check=True, timeout=60)
    (root / 'pyproject.toml').write_text(f'{_OUTPUT}\n[tool.pytest.ini_options]\n', encoding='utf-8')
    (root / 'tests' / '__init__.py').write_text(_PROBE_DOC, encoding='utf-8')
    (root / 'tests' / 'test_probe.py').write_text(_PROBE, encoding='utf-8')
    return root


#: The planted checkout's one test, lint-clean so the inner verify's own steps pass on it.
_PROBE_DOC: Final = '"""The planted probe."""\n'
_PROBE: Final = _PROBE_DOC + '\n\ndef test_held_box_probe() -> None:\n    """Never judged: the box is held."""\n'


#: A child that claims EVERY core of its box ledger and holds them until killed.
_HOLD_SEAT: Final = (
    'import math, time\n'
    'from lab_commons.box import Capacity, hold\n'
    'from lab_commons.compute.model import Demand\n'
    'from lab_commons.box.supply import Reading\n'
    'size = Capacity.read()\n'
    'cores = math.floor(size.cpu)\n'
    # a quiet reading, so the planted holder is ALWAYS admitted however loaded the machine running it is
    'whole = Reading(size.cpu + size.kept_cpu, size.cpu + size.kept_cpu, 2**40, 2**40)\n'
    "with hold(Demand(cpu=cores, mem_gb=0.5), 600, 'planted-holder', 5, key='planted',\n"
    '          read=lambda _pids: whole):\n'
    "    print('held', flush=True)\n"
    '    time.sleep(600)\n'
)


def test_a_producer_told_its_part_runs_exactly_its_need_set_and_posts_it_alone(monkeypatch, tmp_path: Path) -> None:
    """``verify --part femm`` is the declared producer's form: one -m selecting the need-set, one part posted."""
    _cached(monkeypatch, tmp_path)
    declared = '[tool.dev_lab.parts]\noutput = "out"\n[tool.lab_commons.tests]\nresources = ["femm", "jmag"]\n'
    (tmp_path / 'pyproject.toml').write_text(declared, encoding='utf-8')
    for name, value in producing(part_context('femm'), 'a' * 40).items():
        monkeypatch.setenv(name, value)
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(verify, 'run_verify', lambda _root, arguments, **_k: ran.append(arguments) or _judged(tmp_path))
    posts: list[tuple[tuple[str, ...], str]] = []

    def post(*_a: object, arguments: tuple[str, ...], part: str, **_k: object) -> str:
        posts.append((arguments, part))
        return 'posted'

    monkeypatch.setattr(verify, 'post_part', post)
    assert verify.main(['--part', 'femm']) == ProducerExit.PASS
    assert ran == [('-m', 'femm and not jmag')]
    assert posts == [((), 'femm')], 'its own selection is the part, of scope full'


def test_a_part_the_declaration_cannot_have_is_refused_before_it_runs(monkeypatch, tmp_path: Path, capsys) -> None:
    """PLANTED CONTROL: a need-set naming an undeclared resource selects nothing a test can carry."""
    _cached(monkeypatch, tmp_path)
    (tmp_path / 'pyproject.toml').write_text('[tool.lab_commons.tests]\nresources = ["femm"]\n', encoding='utf-8')
    for name, value in producing(part_context('matlab'), 'a' * 40).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: pytest.fail('a refused part ran'))
    assert verify.main(['--part', 'matlab']) == ProducerExit.USAGE
    assert "needs ['matlab']" in capsys.readouterr().err


_PART = '\n[tool.dev_lab.parts]\noutput = "out"\n[tool.lab_commons.tests]\nresources = ["femm"]\n'


def _producing_femm(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``verify --part femm`` as a producer runs it in *tmp_path*, its run and post faked."""
    _cached(monkeypatch, tmp_path)
    for name, value in producing(part_context('femm'), 'a' * 40).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: _judged(tmp_path))
    monkeypatch.setattr(verify, 'post_part', lambda *_a, **_k: 'posted')


def test_a_producer_in_a_fresh_tree_writes_its_ir_instead_of_refusing(monkeypatch, tmp_path: Path) -> None:
    """A fresh tree has no git-ignored IR: ``verify --part`` refused IR-STALE-GENERATED before pytest could write it."""
    _ir_fixture_repo.build(tmp_path)
    with (tmp_path / 'pyproject.toml').open('a', encoding='utf-8') as manifest:
        manifest.write(_PART)
    monkeypatch.syspath_prepend(str(tmp_path / 'src'))
    assert stale_refusal(tmp_path) is not None, 'PLANTED CONTROL: the tree starts without its IR'
    _producing_femm(monkeypatch, tmp_path)
    assert verify.main(['--part', 'femm']) == ProducerExit.PASS
    assert stale_refusal(tmp_path) is None


def test_planted_a_producer_over_a_malformed_ir_still_refuses_it_by_name(monkeypatch, tmp_path: Path, capsys) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.ir_schema]\nmodules = {}\n' + _PART, encoding='utf-8')
    _producing_femm(monkeypatch, tmp_path)
    assert verify.main(['--part', 'femm']) == ProducerExit.USAGE
    assert 'IR-NO-BOUNDARY' in capsys.readouterr().err


def _boxed_on(monkeypatch: pytest.MonkeyPatch, cpu: float, *, xdist: bool, free_gb: float = 16.0) -> None:
    monkeypatch.delenv(INSIDE_ENV, raising=False)
    monkeypatch.setenv(PRODUCING_VAR, 'tests/base@planted')  # naming a part is not being in the box
    box = Capacity(cpu=cpu, mem_bytes=16 * GB, seats={})
    monkeypatch.setattr(verifybox.Capacity, 'read', staticmethod(lambda: box))
    monkeypatch.setattr(verifybox, 'free_room', lambda size: Resources(cpu=size.cpu, mem_gb=free_gb))
    monkeypatch.setattr(verifybox, 'xdist_installed', lambda: xdist)
    monkeypatch.setattr(verifybox, 'refresh_checkout', lambda _root: 0)  # no forge in a unit test
    monkeypatch.setattr(verifybox, 'UNENFORCED_PLATFORMS', frozenset())  # the box logic, on any host OS


def _claimed(argv: list[str]) -> tuple[str, list[str]]:
    """The cores the box claim declares, and the pytest argv it runs."""
    return argv[argv.index('--cpu') + 1], argv[argv.index('--') + 1 :]


def test_a_selection_runs_its_pytest_step_in_the_box_and_a_producer_never_twice(monkeypatch) -> None:
    """The step is held to its declared claim; a tree the box ALREADY holds (a producer) is not claimed twice."""
    _boxed_on(monkeypatch, 2.0, xdist=True)
    argv, record = verifybox.boxed(Path('r'), ['py', '-m', 'pytest'], queue_s=5, outcome=Path('o.json'))
    assert argv[1:4] == ['-m', 'lab_commons.box', 'run']
    assert _claimed(argv) == ('1', ['py', '-m', 'pytest', '-n', '1']), 'one under the box ceiling, -n built from it'
    assert argv[argv.index('--queue-s') + 1] == '5'
    assert record == Path('o.json')
    assert argv[argv.index('--outcome') + 1] == 'o.json'
    monkeypatch.setenv(INSIDE_ENV, 'forge:tests/base')
    exported = verifybox.boxed(Path('r'), ['py'], queue_s=5, outcome=Path('o.json'))
    assert exported[1] == Path('o.json'), 'an exported key naming no live claim is boxed: the variable is not evidence'
    monkeypatch.setattr(verifybox, 'inside_a_claim', lambda: True)
    reboxed = verifybox.boxed(Path('r'), ['py'], queue_s=5, outcome=Path('o.json'))
    assert reboxed == (['py'], None), 'PLANTED CONTROL: a tree inside a live claim is not reboxed'


@pytest.mark.parametrize(
    ('selection', 'seats'),
    [
        (('-m', 'gpu and not vendor'), ['--seat=exclusive=1', '--seat=gpu=1']),
        (('-m', 'not gpu and not vendor'), []),  # PLANTED CONTROL: excluding the GPU asks none
        ((), []),  # PLANTED CONTROL: no part asks none
    ],
)
def test_a_part_needing_a_gpu_asks_the_box_for_one(monkeypatch, selection: tuple[str, ...], seats: list[str]) -> None:
    """dev-lab #1005: verify asked the box for cores and memory only, so a `gpu` part ran with no GPU granted.

    The part's need-set is its marker expression (:func:`~dev_lab.dev.localpart.part_selection`): each device kind
    it SELECTS is one device on the claim, which the box grants and names (``CUDA_VISIBLE_DEVICES``).
    """
    _boxed_on(monkeypatch, 2.0, xdist=True)
    argv, _ = verifybox.boxed(Path('r'), ['py', '-m', 'pytest', *selection], queue_s=5, outcome=Path('o.json'))
    assert [arg for arg in argv[: argv.index('--')] if arg.startswith('--seat=')] == seats


def test_a_platform_with_no_box_enforcer_runs_its_step_unboxed_and_says_so(monkeypatch, capsys) -> None:
    """No box enforcer on macOS (``lab_commons.box`` refuses there): the step runs as given, judged by pytest."""
    _boxed_on(monkeypatch, 2.0, xdist=True)
    monkeypatch.setattr(verifybox, 'UNENFORCED_PLATFORMS', frozenset({sys.platform}))
    assert verifybox.boxed(Path('r'), ['py'], queue_s=5, outcome=Path('o.json')) == (['py'], None)
    assert 'unenforced' in capsys.readouterr().err
    monkeypatch.setattr(verifybox, 'UNENFORCED_PLATFORMS', frozenset())
    assert verifybox.boxed(Path('r'), ['py'], queue_s=5, outcome=Path('o.json'))[1] == Path('o.json'), (
        'PLANTED CONTROL: an enforced platform is boxed'
    )


@pytest.mark.parametrize(
    ('xdist', 'given', 'cores', 'runs'),
    [
        (True, [], '3', ['-n', '3']),
        (False, [], '1', []),
        (True, ['-n0'], '1', ['-n0']),
        (True, ['-n', '2'], '2', ['-n', '2']),
        (True, ['--numprocesses=3'], '3', ['--numprocesses=3']),
        (True, ['-n', 'auto'], '3', ['-n', 'auto']),
        (True, ['-p', 'no:xdist'], '1', ['-p', 'no:xdist']),
    ],
)
def test_a_selection_declares_the_workers_its_pytest_runs(monkeypatch, xdist, given, cores, runs) -> None:
    """Declared == used: the claim's cores ARE the -n the step runs (one interpreter when serial).

    PLANTED CONTROLS: without xdist, ``-n0`` and ``-p no:xdist`` all run ONE interpreter and claim one
    core, never the cap; an explicit width is the caller's and is declared as given. The box has 4 cores, all
    free, so the width xdist is handed is one under that ceiling (:func:`verifybox.selection_width`).
    """
    _boxed_on(monkeypatch, 4.0, xdist=xdist)
    argv, _record = verifybox.boxed(Path('r'), ['py', '-m', 'pytest', *given], queue_s=5, outcome=Path('o.json'))
    assert _claimed(argv) == (cores, ['py', '-m', 'pytest', *runs])


@pytest.mark.parametrize(
    ('xdist', 'given', 'runs'),
    [
        (True, ['-n', 'auto'], ['-n', 'auto', '-n', '3']),
        (True, [], ['-n', '3']),
        (False, [], []),
        (True, ['-p', 'no:xdist'], ['-p', 'no:xdist']),
    ],
)
def test_a_producer_inside_the_box_runs_the_width_it_was_admitted_at(monkeypatch, xdist, given, runs) -> None:
    """Declared == used inside a claim: the part's pytest runs as many workers as its claim declared cores.

    A configured ``-n auto`` (a repository's addopts) is the WHOLE box, not the claim, so the declared cores are
    appended last and win. PLANTED CONTROLS: no xdist and ``-p no:xdist`` run one interpreter, nothing appended.
    """
    _boxed_on(monkeypatch, 16.0, xdist=xdist)
    monkeypatch.setenv(INSIDE_ENV, 'forge:tests/base')
    monkeypatch.setenv(CPU_ENV, '3')
    monkeypatch.setattr(verifybox, 'inside_a_claim', lambda: True)
    argv, record = verifybox.boxed(Path('r'), ['py', *given], queue_s=5, outcome=Path('o.json'))
    assert (argv, record) == (['py', *runs], None), 'not reboxed, and sized to the claim'


def test_a_selection_runs_the_width_its_files_and_free_memory_hold(monkeypatch, tmp_path: Path) -> None:
    """THE DECLARATION THAT LIED: a 1-file selection asked a fixed 4 workers it could never use.

    The width is :func:`verifybox.selection_width` of the files selected and the FREE room, and the -n
    the step runs IS the cores it declares. PLANTED CONTROL: a box with plenty runs the full width.
    """
    (tmp_path / 'tests').mkdir()
    for name in ('a', 'b', 'c', 'd', 'e', 'f'):
        (tmp_path / 'tests' / f'test_{name}.py').write_text('', encoding='utf-8')
    monkeypatch.setattr(verifybox, 'origin_url', lambda _root: 'https://g/none.git')
    _boxed_on(monkeypatch, 16.0, xdist=True)
    one, _ = verifybox.boxed(tmp_path, ['py', '-m', 'pytest', 'tests/test_a.py'], queue_s=5, outcome=Path('o.json'))
    assert _claimed(one) == ('1', ['py', '-m', 'pytest', 'tests/test_a.py', '-n', '1']), 'one file, one worker'
    full, _ = verifybox.boxed(tmp_path, ['py', '-m', 'pytest', 'tests'], queue_s=5, outcome=Path('o.json'))
    assert _claimed(full)[0] == '6', 'PLANTED CONTROL: plenty runs one worker a file'
    _boxed_on(monkeypatch, 16.0, xdist=True, free_gb=1.6)
    starved, _ = verifybox.boxed(tmp_path, ['py', '-m', 'pytest', 'tests'], queue_s=5, outcome=Path('o.json'))
    assert _claimed(starved) == ('1', ['py', '-m', 'pytest', 'tests', '-n', '1']), '1.6 GB free holds one 1 GB worker'
    assert starved[starved.index('--mem-gb') + 1] == '1', 'declared at the width it runs'


@pytest.mark.parametrize(
    ('cores', 'free_gb', 'per_gb', 'expect'),
    [
        (24.0, 63.0, 1.5, 24),  # a 24-core box with ample room: wider than the old fixed 4
        (4.0, 63.0, 1.5, 4),  # a 4-core box never runs more workers than it has cores
        (24.0, 20.9, 18.15, 1),  # memory still binds: one 18 GB worker fits, two do not
        (24.0, 30.0, 1.5, 20),  # memory narrows a wide box below its cores
    ],
)
def test_a_selections_width_is_the_machines_cores_narrowed_by_its_memory(cores, free_gb, per_gb, expect) -> None:
    """No fixed cap: the width is the FREE cores, narrowed by the free memory at the worker's price.

    Measured 2026-11-10: the fixed ``SELECTION_CPU = 4`` held a 24-core / 63 GB box to 4 workers, the CPU at
    ~15-20 %. PLANTED CONTROLS: the 4-core box and the memory rows prove the width still says no.
    """
    room = Resources(cpu=cores, mem_gb=free_gb)
    assert verifybox.selection_width(room, files=0, per_gb=per_gb) == expect
    assert verifybox.selection_width(room, files=3, per_gb=per_gb) == min(3, expect), 'one worker per file at most'


@pytest.mark.parametrize(
    ('free', 'ceiling', 'expect'),
    [
        (3.0, 3.0, 2),  # dev-lab #1882: a reading of the WHOLE ceiling asks one less, so a later reading admits it
        (24.0, 24.0, 23),
        (4.0, 24.0, 4),  # PLANTED CONTROL: a reading below the ceiling is unchanged
        (2.91, 3.0, 2),  # below the ceiling: floor, as before
        (1.0, 1.0, 1),  # never under one worker
    ],
)
def test_a_selection_never_asks_the_whole_admissible_cpu(free, ceiling, expect) -> None:
    """A width of every admissible core is admitted only by another perfectly idle reading: it takes one less."""
    room = Resources(cpu=free, mem_gb=63.0)
    assert verifybox.selection_width(room, files=0, per_gb=1.5, ceiling=ceiling) == expect


_ORDER_DEPENDENT: Final = """
seen = []

def test_a_writes() -> None:
    seen.append('a')

def test_b_reads_what_a_wrote() -> None:
    assert seen == ['a'], 'order-dependent: passes only after test_a in the same process'
"""


def _planted_run(tmp_path: Path, *width: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / 'test_planted.py').write_text(_ORDER_DEPENDENT, encoding='utf-8')
    # Its own pytest root (not the checkout it sits in), declaring its output root.
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.dev_lab.parts]\noutput = "out/logs"\n[tool.pytest.ini_options]\n', encoding='utf-8'
    )
    argv = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *width, 'test_planted.py']
    return subprocess.run(
        argv, cwd=tmp_path, capture_output=True, text=True, encoding='utf-8', timeout=120, check=False
    )


def test_the_door_runs_workers_and_a_test_that_leans_on_another_fails_under_them(tmp_path: Path) -> None:
    """The door's interpreter runs workers, and a test leaning on another's state fails under them.

    THE SUITE RAN SERIALLY BECAUSE THE PLUGIN WAS ABSENT: dev-lab declared no pytest-xdist, so
    :func:`verifybox.xdist_installed` answered False and every part ran one interpreter (2026-11-05: 483 s
    Linux, 2740 s Windows on a 4-vCPU hosted runner). It is a base dependency now, so every consumer's door has it.

    A test that passes only because another ran first in its process is shared state, and the workers expose
    it: the planted pair passes at ``-n 0`` (PLANTED CONTROL) and fails at two workers, which xdist's load
    scheduling deals one test each.
    """
    assert verifybox.xdist_installed(), 'the door`s own interpreter must be able to run workers'
    alone = _planted_run(tmp_path, '-n', '0')
    assert alone.returncode == 0, f'PLANTED CONTROL: serially the pair passes\n{alone.stdout}'
    sharded = _planted_run(tmp_path, '-n', '2')
    assert sharded.returncode == 1, f'two workers must expose the order dependence\n{sharded.stdout}'
    assert 'test_b_reads_what_a_wrote' in sharded.stdout


def test_the_box_ending_the_pytest_step_is_named_never_read_as_a_verdict(tmp_path: Path) -> None:
    """The box's RECORD decides: refused raises naming the holder, killed and crashed are truncations."""
    record = tmp_path / 'step.outcome.json'
    assert 'box crashed' in verifybox.ended_in_the_box(record)[0], 'no record: the box itself died'
    write_ended(record, Refused(_REFUSED_WHY))
    with pytest.raises(Refused, match='verify:other'):
        verifybox.ended_in_the_box(record)
    write_ended(record, ended(-9, 'memory'))
    (killed,) = verifybox.ended_in_the_box(record)
    assert 'the box killed pytest' in killed
    assert verifybox.ended_in_the_box(None) == (), 'a step the box did not run is judged by pytest'


@pytest.mark.parametrize('own', [69, 137])
def test_pytest_exiting_a_former_box_sentinel_is_judged_by_pytest(tmp_path: Path, own: int) -> None:
    """PLANTED (SR-20261015-002): a step exiting 69 or 137 ITSELF was read as refused or killed by the box."""
    record = tmp_path / 'step.outcome.json'
    write_ended(record, ended(own))
    assert verifybox.ended_in_the_box(record) == ()


def test_a_selection_declares_the_memory_its_files_measured_never_a_fixed_figure(tmp_path: Path) -> None:
    """D4/D5: each worker at the worst selected file's peak x the box headroom; an unmeasured file at its siblings'.

    PLANTED CONTROL: a repository with nothing measured falls back to the per-task floor, never to 8 GB.
    """
    (tmp_path / 'tests' / 'u').mkdir(parents=True)
    for name in ('test_a.py', 'test_b.py', 'test_new.py'):
        (tmp_path / 'tests' / 'u' / name).write_text('', encoding='utf-8')
    files = verifybox.selection_files(tmp_path, ['py', '-m', 'pytest', 'tests/u', '-q'])
    assert files == ('tests/u/test_a.py', 'tests/u/test_b.py', 'tests/u/test_new.py')
    assert verifybox.selection_files(tmp_path, ['tests/u/test_a.py::t']) == ('tests/u/test_a.py',)
    learned.learn_peaks('https://g/v.git', {'tests/u/test_a.py': 1024.0, 'tests/u/test_b.py': 2048.0}, learned.EXITED)
    assert verifybox.selection_mem_gb('https://g/v.git', ['tests/u/test_a.py'], 2) == 2 * 1.0 * learned.BOX_HEADROOM
    assert verifybox.selection_mem_gb('https://g/v.git', ['tests/u/test_new.py'], 1) == 1.5 * learned.BOX_HEADROOM
    assert verifybox.selection_mem_gb('https://g/none.git', ['tests/x.py'], 4) == 4.0, 'the 1 GB floor per worker'


def test_a_declared_worker_peak_prices_a_worker_where_nothing_was_learned(tmp_path: Path) -> None:
    """D101: a hosted runner has no learned table, so the repo's measured ``worker_mem`` is the price.

    PLANTED CONTROL: without the declaration the same unmeasured selection is priced at the 1 GB floor; with
    it each worker carries the declared peak x the box headroom, and a learned price above it still wins.
    """
    assert verifybox.declared_worker_gb(tmp_path) == 0.0, 'no pyproject declares nothing'
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.verify]\nworker_mem = "4 GiB"\n', encoding='utf-8')
    declared = verifybox.declared_worker_gb(tmp_path)
    assert declared == 4.0
    assert verifybox.selection_mem_gb('https://g/hosted.git', ['tests/x.py'], 2) == 2.0
    priced = verifybox.selection_mem_gb('https://g/hosted.git', ['tests/x.py'], 2, declared_gb=declared)
    assert priced == 2 * 4.0 * learned.BOX_HEADROOM
    learned.learn_peaks('https://g/big.git', {'tests/x.py': 8 * 1024.0}, learned.EXITED)
    assert (
        verifybox.selection_mem_gb('https://g/big.git', ['tests/x.py'], 1, declared_gb=1.0) == 8 * learned.BOX_HEADROOM
    )
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.verify]\nworker_mem = "4"\n', encoding='utf-8')
    with pytest.raises(ValueError, match='worker_mem = "4" is a bare number'):
        verifybox.declared_worker_gb(tmp_path)
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.verify]\nworker_mem_gb = 3.5\n', encoding='utf-8')
    with pytest.raises(ValueError, match=r'worker_mem_gb = 3.5 is retired.*write worker_mem = "3.5 GiB"'):
        verifybox.declared_worker_gb(tmp_path)


def test_a_selection_learns_its_whole_tree_peak_and_a_memory_kill_grows_it(tmp_path: Path, monkeypatch) -> None:
    """Per-file peaks under-price one process running many files: the box's own measurement of the tree wins.

    PLANTED CONTROL: a run that exited on its own teaches its peak once; the kill teaches twice the limit.
    """
    monkeypatch.setattr(verifybox, '_repo', lambda _root: 'https://g/w.git')
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    files = verifybox.selection_files(tmp_path, ['tests'])
    record = tmp_path / 'o.json'
    write_ended(record, box.ProcessEnd(-9, 'memory', 2 * GB, 1.0, 10.0, 'fake', 'k', None))
    verifybox.learn_ended(tmp_path, ['tests'], record)
    killed = verifybox.selection_mem_gb('https://g/w.git', files, 1)
    assert killed == pytest.approx(2 * 2 * learned.BOX_HEADROOM, abs=1e-6)  # GB: the 2 GB limit, doubled
    write_ended(record, box.ProcessEnd(0, 'exit', 3 * GB, 1.0, 10.0, 'fake', 'k', None))
    verifybox.learn_ended(tmp_path, ['tests'], record)
    assert verifybox.selection_mem_gb('https://g/w.git', files, 1) == pytest.approx(3 * learned.BOX_HEADROOM, abs=1e-6)
    verifybox.learn_ended(tmp_path, ['tests'], None)  # a step the box did not run teaches nothing


def test_planted_an_unfinished_selection_teaches_no_peak(tmp_path: Path, monkeypatch) -> None:
    """O53: a run the box's WALL cut (or any ending but exit/memory) stopped mid-climb -- its peak is no price.

    THE INCIDENT (2026-11-12): a timed-out measurement's peak was learned as the selection's need, and
    every later light measure of the tree was refused for memory it was never shown to need. PLANTED CONTROL: the
    same record ending ``exit`` teaches its peak.
    """
    monkeypatch.setattr(verifybox, '_repo', lambda _root: 'https://g/cut.git')
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    files = verifybox.selection_files(tmp_path, ['tests'])
    producer = verifybox.selection_producer(files)
    record = tmp_path / 'o.json'
    write_ended(record, box.ProcessEnd(1, 'wall', 30 * GB, 1.0, 10.0, 'fake', 'k', None))
    verifybox.learn_ended(tmp_path, ['tests'], record)
    assert learned.run_of('https://g/cut.git', producer, ()) is None
    write_ended(record, box.ProcessEnd(0, 'exit', 3 * GB, 1.0, 10.0, 'fake', 'k', None))
    verifybox.learn_ended(tmp_path, ['tests'], record)
    assert learned.run_of('https://g/cut.git', producer, ()).peak_mem_gb == pytest.approx(3.0, abs=1e-9)  # GB


def test_a_refused_selection_names_the_offer_to_another_host(tmp_path: Path, monkeypatch) -> None:
    """D5: the refusal prints the exact `forge request tests` command; a dirty tree cannot be offered."""
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    monkeypatch.setattr(forgerequest, 'status_paths', lambda _root: ())
    monkeypatch.setattr(forgerequest, 'ci_tests_door', lambda _root: '')  # a host-tested repo; a CI one says push
    offer = forgerequest.offer_line(tmp_path, 'b' * 40, ('tests/test_a.py',))
    door = f'{running_interpreter()} -m dev_lab.dev.forge request tests --sha {"b" * 40} --paths tests/test_a.py'
    assert door in offer, offer  # the interpreter by ABSOLUTE path: an agent runs it from any cwd
    monkeypatch.setattr(forgerequest, 'status_paths', lambda _root: ('tests/test_a.py',))
    assert 'cannot be offered' in forgerequest.offer_line(tmp_path, 'b' * 40, ('tests/test_a.py',)), 'PLANTED: dirty'


def test_a_local_measure_posts_no_part_and_the_producer_still_does(monkeypatch, tmp_path: Path) -> None:
    """VERDICTS-FROM-THE-FORGE. Live 2026-10-17/18: a local measure posted tests/base on integrate/main shas.

    A selection outside the producer serve spawned reaches no status call, on a clean unmoved HEAD; the
    PLANTED CONTROL is the same clean run inside the producer, which posts.
    """
    posted = _postable(monkeypatch, tmp_path, {'t::a': 'ok'})
    _cached(monkeypatch, tmp_path)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'a.py').write_text('', encoding='utf-8')
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: _judged(tmp_path))
    monkeypatch.delenv(PRODUCING_VAR)
    assert verify.main(['--rerun', 'tests/a.py']) == ProducerExit.PASS
    assert posted == [], 'a local measure is never a verdict'
    for name, value in producing(part_context(BASE), 'a' * 40).items():
        monkeypatch.setenv(name, value)
    assert verify.main(['--rerun']) == ProducerExit.PASS
    assert _posted_part(posted) == (Conclusion.PASS, 1)


def test_a_cited_measure_outside_the_producer_posts_nothing(monkeypatch, tmp_path: Path) -> None:
    """The cited path is the other door to the forge, and is shut the same way."""
    posted = _postable(monkeypatch, tmp_path, {'t::a': 'ok'})
    cache = _cached(monkeypatch, tmp_path)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'a.py').write_text('', encoding='utf-8')
    monkeypatch.delenv(PRODUCING_VAR)
    monkeypatch.setattr(verify, 'run_verify', lambda *_a, **_k: pytest.fail('a cited selection ran again'))
    key = verify.run_key(tmp_path, ('tests/a.py',))
    run = CachedRun(key.tree, key.env, key.selector, 'PASS', 'a' * 40, f'{tmp_path / "judged.log"}@sha256:x@1')
    record(cache, run)
    assert verify.main(['tests/a.py']) == ProducerExit.PASS
    assert posted == []


def test_the_lock_wait_is_a_duration_quantity(capsys: pytest.CaptureFixture[str]) -> None:
    """``--lock-wait`` carries its unit in the VALUE (user ruling 2026-10-19): a bare number has none."""
    assert lock_wait('30 s') == pytest.approx(30.0, abs=1e-9)  # s: a unit conversion, exact to rounding
    assert lock_wait('2 min') == pytest.approx(120.0, abs=1e-9)  # s
    for bad in ('30', '3 m'):
        with pytest.raises(Exception, match='duration'):
            lock_wait(bad)
    with pytest.raises(SystemExit):
        verify.main(['--lock-wait', '0'])
    retired = next(word for word in RETIRED if word.startswith('--lock-wait'))
    assert verify.main([retired, '0']) == ProducerExit.USAGE
    assert '--lock-wait "<duration>"' in capsys.readouterr().err


@pytest.mark.parametrize(('text', 'accepted'), [('60m', '"60 min"'), ('2.5 m', '"2.5 min"'), ('CONTROL-90 s', None)])
def test_a_minute_spelled_m_is_refused_naming_its_accepted_form(text: str, accepted: str | None) -> None:
    """``m`` is pint's METER: "60m" stays refused (the unit lives in the value), but the refusal names ``60 min``."""
    text = text.removeprefix('CONTROL-')
    if accepted is None:
        assert lock_wait(text) == pytest.approx(90.0, abs=1e-9)  # s
        return
    with pytest.raises(ValueError, match='duration') as refused:
        lock_wait(text)
    assert accepted in str(refused.value)
    assert 'meter' in str(refused.value)


@pytest.mark.parametrize('producer', [True, False], ids=['producer', 'CONTROL-developer'])
def test_a_box_with_no_room_releases_a_producers_claim_claimable(
    monkeypatch, tmp_path: Path, *, producer: bool
) -> None:
    """A capacity refusal is no verdict: inside a producer it exits UNREACHABLE, so serve releases the claim RETRYABLE.

    Live 2026-10-22: head 67d955f's tests/base read ``released: inconclusive (exit 3) -- no part`` after
    the box on the forge host had no room; exit 3 settles the part, so nothing re-claimed it. A developer's run keeps
    REFUSED (the control, exit 6): nothing re-queues a developer, and the code says nothing ran and nothing will.
    """

    def held(*_a: object, **_k: object) -> Verdict:
        why = 'not admitted: planted-holder holds every core'
        raise Refused(why)

    monkeypatch.setattr(verify, 'run_verify', held)
    monkeypatch.setattr(verify, 'head_sha', lambda _root: 'a' * 40)
    monkeypatch.setattr(verify, 'status_paths', lambda _root: ())
    monkeypatch.setattr(verify, 'offer_line', lambda *_a: '')
    post = (lambda *_a, **_k: pytest.fail('a refusal posted a part')) if producer else None
    key = RunKey(tree='t', env='e', selector='verify')
    code, lines = verify._judge(tmp_path, (), key, tmp_path / 'runs.jsonl', wait_s=0.0, post=post)
    assert code == (ProducerExit.UNREACHABLE if producer else ProducerExit.REFUSED)
    assert release_reason(code, outage=Owner.NETWORK if producer else None).startswith(RETRYABLE) is producer, (
        'serve re-queues exactly the capacity release'
    )
    assert 'planted-holder' in lines[0], 'the one line names the capacity reason'


def test_a_planted_outage_never_reaches_the_serve_record_running_these_tests(tmp_path: Path) -> None:
    """A test's declared outage is the test's own: the record ``forge serve`` handed THIS run stays untouched.

    Live 2026-11-13: integrate/main 61560e40's tests/base read ``unreachable: the box is held: not admitted:
    planted-holder holds every core class=scheduling``. No box was held: the producer case above called
    :func:`~dev_lab.dev.producer.unreachable`, which wrote its planted refusal into the inherited
    :data:`OUTCOME_VAR` -- the real record of the serve running the suite. PLANTED CONTROL: the same environment
    DOES carry the record to a child that declares an outage, so the untouched file is the isolation's.
    """
    real = tmp_path / 'serve-outcome.txt'
    env = os.environ | {OUTCOME_VAR: str(real)}
    declare = 'from dev_lab.dev.producer import Owner, unreachable; unreachable("control", Owner.SCHEDULING)'
    subprocess.run([sys.executable, '-c', declare], env=env, check=False, timeout=120)
    assert 'control' in real.read_text(encoding='utf-8'), 'the control: the record reaches a declaring child'
    real.unlink()
    done = subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', __file__, '-k', 'a_box_with_no_room_releases'],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, encoding='utf-8',
        timeout=600, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    # This checkout is a declared family checkout, so its required family items run beside the selection.
    assert f'{2 + len(alwayson.required_ids(Path(__file__).resolve().parents[1]))} passed' in done.stdout, done.stdout
    assert not real.exists(), f'a test wrote the real serve record: {real.read_text(encoding="utf-8")!r}'


# ------------------------------------------------------------------ the coverage REPORT (never a gate)


def test_the_pytest_step_writes_a_coverage_report_to_the_output_tree_and_never_gates(tmp_path, monkeypatch) -> None:
    """Every verify run measures coverage into ``<output>/<date>/coverage/<log stem>.coverage.md``; never a gate.

    PLANTED CONTROL: the serial stage APPENDS to the parallel stage's data, so its report is the union.
    """
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    (tmp_path / 'pyproject.toml').write_text(_OUTPUT, encoding='utf-8')
    dated = f'out/logs/{"/".join(date_parts())}/coverage'
    launched: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def recorded_step(command, *, cwd, handle, extra_env=None, **_where: object) -> int:
        assert cwd == tmp_path
        launched.append((tuple(command), dict(extra_env or {})))
        if 'pytest' in command and extra_env and extra_env.get(serialpass.STAGE_ENV) == 'parallel':
            Path(extra_env[serialpass.SEEN_ENV]).write_text('x', encoding='utf-8')
        if 'pytest' in command:
            _record_passes(extra_env)
        handle.write('1 passed in 0.1s\n')
        handle.flush()
        return 0

    monkeypatch.setattr(verifysteps, 'boxed', _unboxed)
    monkeypatch.setattr(verifysteps, '_tee', recorded_step)
    verifysteps.run_verify(tmp_path, ('tests',), hooks=False)
    steps = [(argv, env) for argv, env in launched if 'pytest' in argv]
    assert len(steps) == 2, steps
    for argv, env in steps:
        assert '--cov' in argv, argv
        assert not any(one.startswith('--cov-fail-under') for one in argv), argv
        (report,) = [one.split(':', 1)[1] for one in argv if one.startswith('--cov-report=markdown:')]
        assert report.startswith(f'{dated}/verify-'), report
        assert report.endswith('.coverage.md'), report
        # the data (and every worker's parallel file beside it) lives OUTSIDE the dated log while the run goes
        assert not Path(env['COVERAGE_FILE']).is_relative_to(tmp_path / 'out'), env
        assert env['COVERAGE_FILE'].endswith('.coverage'), env
    assert '--cov-append' not in steps[0][0]
    assert '--cov-append' in steps[1][0]


def test_planted_a_verify_run_writes_nothing_under_dot_verify(tmp_path, monkeypatch) -> None:
    """User ruling 2026-11-05: the run log and its records go to ``<output>/<date>/verify/``; ``.verify/`` is gone."""
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    (tmp_path / 'pyproject.toml').write_text(_OUTPUT, encoding='utf-8')

    def step(_command, *, handle, **_where: object) -> int:
        if 'pytest' in _command:
            _record_passes(_where['extra_env'])
        handle.write('1 passed in 0.1s\n')
        return 0

    monkeypatch.setattr(verifysteps, 'boxed', _unboxed)
    monkeypatch.setattr(verifysteps, '_tee', step)
    verifysteps.run_verify(tmp_path, ('tests',), hooks=False)
    assert not (tmp_path / '.verify').exists()
    (log,) = (tmp_path / 'out/logs' / '/'.join(date_parts()) / 'verify').glob('verify-*.log')
    assert '1 passed' in log.read_text(encoding='utf-8')


def test_per_test_cells_are_written_outside_the_tree_during_the_session_and_land_beside_the_log(
    tmp_path, monkeypatch
) -> None:
    """A consumer's session may guard its live output tree against writes; verify's own cells must not trip it.

    PLANTED: the pytest step writes a cell where the door points it; were that under the checkout, the first
    assertion says so, and were it not moved after the run, the second does.
    """
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    (tmp_path / 'pyproject.toml').write_text(_OUTPUT, encoding='utf-8')
    during: list[Path] = []

    def step(command, *, handle, extra_env=None, **_where: object) -> int:
        if 'pytest' in command and extra_env:
            live = Path(extra_env[OUTCOMES_DIR_VAR])
            during.append(live)
            live.mkdir(parents=True, exist_ok=True)
            CellRecorder(live / f'cells-gw{len(during)}.jsonl').record(
                'tests/test_planted.py::test_one', TestCell(Cell(Status.OK))
            )
        handle.write('1 passed in 0.1s\n')
        return 0

    monkeypatch.setattr(verifysteps, 'boxed', _unboxed)
    monkeypatch.setattr(verifysteps, '_tee', step)
    verifysteps.run_verify(tmp_path, ('tests',), hooks=False)
    assert during
    assert all(not live.resolve().is_relative_to(tmp_path.resolve()) for live in during), during
    (log,) = (tmp_path / 'out/logs' / '/'.join(date_parts()) / 'verify').glob('verify-*.log')
    assert sorted(p.relative_to(outcomes_dir(log)).as_posix() for p in outcomes_dir(log).rglob('*.jsonl')) == [
        'parallel/cells-gw1.jsonl'
    ]
    assert not any(live.exists() for live in during)


def test_the_coverage_total_is_read_from_the_markdown_report(tmp_path: Path) -> None:
    report = tmp_path / 'r.coverage.md'
    report.write_text(
        '| Name | Stmts | Miss | Cover |\n|--- | ---: | ---: | ---: |\n| m.py | 4 | 1 | 75% |\n'
        '| **TOTAL** | **7** | **1** | **86%** |\n',
        encoding='utf-8',
    )
    assert _verify_coverage.coverage_total(report) == '86%'
    assert _verify_coverage.coverage_total(tmp_path / 'absent.md') is None  # PLANTED: no report, no number


def test_pytest_cov_REALLY_writes_the_report_the_door_names(tmp_path: Path) -> None:
    """The arguments the door hands pytest, run for real: the report exists and carries a TOTAL."""
    (tmp_path / 'm.py').write_text('def f(x):\n    if x:\n        return 1\n    return 2\n', encoding='utf-8')
    (tmp_path / 'test_m.py').write_text('from m import f\n\n\ndef test_f():\n    assert f(1) == 1\n', encoding='utf-8')
    (tmp_path / 'pyproject.toml').write_text(_OUTPUT, encoding='utf-8')
    log = tmp_path / 'verify-x.log'
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    # `-p no:dev_lab_family`: this checkout installs dev-lab EDITABLE, so the always-on pytest11 plugin's
    # lines sit outside site-packages and an unscoped `--cov` measures them into this foreign project's
    # TOTAL (46% or 18% instead of m.py + test_m.py's 86%). A consumer installs dev-lab into site-packages.
    family_off = ('-p', 'no:dev_lab_family')
    done = subprocess.run(
        [
            sys.executable,
            '-m',
            'pytest',
            '-q',
            '-p',
            'no:cacheprovider',
            *family_off,
            *_verify_coverage.coverage_args(tmp_path, log),
        ],
        cwd=tmp_path,
        env={**os.environ, **_verify_coverage.coverage_env(scratch, log)},
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert _verify_coverage.coverage_total(_verify_coverage.coverage_report(tmp_path, log)) == '86%'
    data = _verify_coverage.coverage_data(tmp_path, log)
    assert not data.exists()  # PLANTED: nothing lands in the dated log while the run measures
    (scratch / f'{data.name}.box.pid7.X1x').write_text('', encoding='utf-8')  # a worker's leftover parallel file
    assert _verify_coverage.land_coverage(scratch, tmp_path, log) == data
    assert data.is_file()
    assert sorted(p.name for p in data.parent.iterdir()) == [data.name, f'{log.stem}.coverage.md']
    assert _verify_coverage.land_coverage(scratch, tmp_path, log) is None  # no combined record: nothing to land


def test_planted_an_UNDECLARED_output_root_is_refused_naming_the_key(tmp_path: Path) -> None:
    """No default root: a repo that declares none is told the key, never handed another repo's answer."""
    with pytest.raises(UndeclaredOutput, match=r'\[tool\.dev_lab\.parts\] output'):
        _verify_coverage.coverage_report(tmp_path, tmp_path / 'verify-x.log')


def test_each_failed_step_in_the_summary_names_its_door_and_a_failed_test_its_log(tmp_path: Path) -> None:
    """2026-11-13: ``failed: hooks-installed`` carried no cause and no door."""
    log = tmp_path / 'run.log'
    lines = verify.failure_lines(('hooks-installed', 'ruff check .', 'tests/a.py::test_a'), log)
    assert 'dev_lab.dev.hook_install --install' in lines[0]
    assert 'ruff check --fix' in lines[1]
    assert lines[2] == f'  failed: tests/a.py::test_a -- its output: {log.as_posix()}'


def test_an_unstaged_edit_to_any_tracked_file_moves_the_run_key(tmp_path: Path) -> None:
    """2026-11-13: a cited FAIL was reused for "the same tree" while a tracked file held unstaged edits.

    The address covered ``src``, ``tests`` and ``pyproject.toml`` only, so an edit to any other tracked file (a
    conftest at the root, a Makefile, a rendered hook) read as the tree already judged.
    PLANTED CONTROL: the untouched tree keys the same twice, and restoring the bytes restores the key.
    """
    git = shutil.which('git') or 'git'
    for args in (('init', '-q'), ('config', 'user.email', 'a@b.c'), ('config', 'user.name', 'a')):
        subprocess.run([git, '-C', str(tmp_path), *args], check=True, timeout=60)
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('def test_a(): pass\n', encoding='utf-8')
    (tmp_path / 'conftest.py').write_text('X = 1\n', encoding='utf-8')
    subprocess.run([git, '-C', str(tmp_path), 'add', '.'], check=True, timeout=60)
    subprocess.run([git, '-C', str(tmp_path), 'commit', '-q', '-m', 'x'], check=True, timeout=60)
    clean = verify.run_key(tmp_path, ('a',))
    assert verify.run_key(tmp_path, ('a',)) == clean, 'the control: an untouched tree keys the same'
    (tmp_path / 'conftest.py').write_text('X = 2\n', encoding='utf-8')
    assert verify.run_key(tmp_path, ('a',)).tree != clean.tree, 'an unstaged tracked edit kept the judged key'
    (tmp_path / 'conftest.py').write_text('X = 1\n', encoding='utf-8')
    assert verify.run_key(tmp_path, ('a',)) == clean
    (tmp_path / 'conftest.py').unlink()
    assert verify.run_key(tmp_path, ('a',)).tree != clean.tree, 'a deleted tracked file kept the judged key'


def test_a_repo_declares_its_selection_wall_and_the_box_holds_the_selection_to_it(tmp_path: Path) -> None:
    """learn-lab's full selection outgrew the one hard-coded 3600 s wall and was killed every night (2026-11-18).

    ``[tool.dev_lab.verify] wall`` is the repo's declared wall; undeclared is :data:`SELECTION_WALL_S`. A wall that
    is not a positive duration is refused naming the key. PLANTED CONTROL: undeclared stays the default.
    """
    assert verifybox.declared_wall_s(tmp_path) == verifybox.SELECTION_WALL_S, 'PLANTED CONTROL: undeclared'
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.verify]\nwall = "2 h"\n', encoding='utf-8')
    assert verifybox.declared_wall_s(tmp_path) == 7200
    for bad in ('"0 s"', '"-5 min"', 'true', '7200', '"7200"', '"2 GiB"'):
        (tmp_path / 'pyproject.toml').write_text(f'[tool.dev_lab.verify]\nwall = {bad}\n', encoding='utf-8')
        with pytest.raises(ValueError, match='wall = '):
            verifybox.declared_wall_s(tmp_path)
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.verify]\nwall_s = 7200\n', encoding='utf-8')
    with pytest.raises(ValueError, match=r'wall_s = 7200 is retired.*write wall = "7200 s"'):
        verifybox.declared_wall_s(tmp_path)


@pytest.mark.parametrize('sink', ['scratch/', 'work/sink/'])
def test_the_ruff_lints_never_judge_the_declared_scratch_but_still_judge_code_beside_it(tmp_path, sink) -> None:
    """#1037: OUTPUT-HOLDS-NO-CODE sends probes to scratch/, and verify's ruff then failed the verdict on them."""
    (tmp_path / 'layout.toml').write_text(f"scratch = '{sink}'\n", encoding='utf-8')
    (tmp_path / 'pyproject.toml').write_text('[tool.ruff.lint]\nselect = ["F401"]\n', encoding='utf-8')
    bad = 'import os\nx=1\n'  # F401 for ruff check, unformatted for ruff format --check
    for rel in (f'{sink}probe/x.py', 'src/pkg/kept.py'):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(bad, encoding='utf-8')
    ruff_lints = [arguments for name, arguments in verifysteps.LINT_STEPS if name.startswith('ruff')]
    assert len(ruff_lints) == 2
    for arguments in ruff_lints:
        argv = [sys.executable, '-m', *verifysteps.lint_arguments(tmp_path, arguments)]
        done = launch.run(
            [*argv, '--no-cache'], cwd=tmp_path, capture_output=True, text=True, encoding='utf-8', check=False
        )
        said = done.stdout + done.stderr
        assert 'probe' not in said, said
        assert 'kept.py' in said, said  # PLANTED CONTROL: tracked code outside scratch is still judged
    assert verifysteps.lint_arguments(tmp_path, ('dev_lab.dev.spelling',)) == ('dev_lab.dev.spelling',)


def _planted_hold(error: Exception) -> object:
    @contextlib.contextmanager
    def refusing(*_args: object, **_kwargs: object) -> Iterator[None]:  # a context manager whose ENTER refuses
        raise error
        yield

    return refusing


def test_lead_passes_the_box_refusal_through_with_its_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Box refusal from ledger.hold before any leader is the Box's own words on stderr, non-zero, no traceback.

    MEASURED: consumer wall v1 #2139 -- the disk floor refusal never reached the seat as its cause and door.
    """
    door = 'inflight:x: refused at once, a volume it writes is below the free-space floor -- free disk, then re-run'
    monkeypatch.setattr(inflight, 'hold', _planted_hold(Refused(door)))
    monkeypatch.setattr(inflight, 'box_directory', lambda: tmp_path)
    monkeypatch.setattr(verify, 'box_directory', lambda: tmp_path)
    key = RunKey('t', 'e', 's')
    code = verify._lead(tmp_path, (), key, tmp_path / 'cache', wait_s=0.0, post=None)
    assert code != 0
    assert door in capsys.readouterr().err


def test_lead_still_waits_out_a_genuine_not_admitted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CONTROL: NotAdmitted keeps meaning the seat is taken -- run_once waits for the leader, never prints it."""
    calls: list[int] = []

    @contextlib.contextmanager
    def seat_taken_once(*_args: object, **_kwargs: object) -> Iterator[None]:
        calls.append(1)
        if len(calls) == 1:
            msg = 'seat taken'
            raise box.NotAdmitted(msg)
        yield

    monkeypatch.setattr(inflight, 'hold', seat_taken_once)
    monkeypatch.setattr(inflight, 'leader_run', lambda _key: None)
    monkeypatch.setattr(verify, 'box_directory', lambda: tmp_path)
    monkeypatch.setattr(verify, '_judge', lambda *_a, **_k: (0, ['ok']))
    monkeypatch.setattr(verify, 'POLL_S', 0.01)
    assert verify._lead(tmp_path, (), RunKey('t', 'e', 's'), tmp_path / 'c', wait_s=0.0, post=None) == 0
    assert calls == [1, 1]


def test_a_selected_path_outside_the_checkout_names_the_checkout_that_must_run_it(tmp_path: Path) -> None:
    # v1 #705 c162294: "not in the checkout" named no door.
    why = verify.missing_refusal(tmp_path, ('../sibling/tests/test_x.py',))
    assert str(tmp_path) in why
    assert '../sibling/tests/test_x.py' in why
    assert 'relative to' in why
    assert 'tests/<part>' in why


def test_a_worker_dead_at_its_memory_claim_is_named_and_the_next_run_asks_the_next_size(
    tmp_path: Path, monkeypatch
) -> None:
    """c163894: an xdist worker died in collection ('node down') inside a 1.453 GB claim; the run 'exited' nonzero.

    On Windows the job's commit limit fails the allocation instead of the box killing the tree, so the record says
    ``exit``. A nonzero exit whose peak reached the claim is out of memory AT that size: it is learned as a memory
    kill (the next claim grows) and named with its door. PLANTED CONTROL: the same exit far below the claim, or
    exiting 0 at it, teaches its plain peak and names nothing.
    """
    monkeypatch.setattr(verifybox, '_repo', lambda _root: 'https://g/oom.git')
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    files = verifybox.selection_files(tmp_path, ['tests'])
    boxed_argv = ['py', '-m', 'lab_commons.box', 'run', '--cpu', '1', '--mem-gb', '1.453', '--wall', '9', '--', 'x']
    assert verifybox.claimed_mem_gb(boxed_argv) == pytest.approx(1.453, abs=1e-9)
    assert verifybox.claimed_mem_gb(['py', '-m', 'pytest']) == 0.0
    record = tmp_path / 'o.json'
    write_ended(record, box.ProcessEnd(1, 'exit', int(1.40 * GB), 1.0, 10.0, 'fake', 'k', None))
    named = verifybox.learn_ended(tmp_path, ['tests'], record, claim_gb=1.453)
    assert len(named) == 1, named
    assert 'out of memory at 1.453 GiB' in named[0], named
    assert 'worker_mem' in named[0], named  # the doors: a declared peak,
    assert 're-run' in named[0], named  # or the next size
    grown = verifybox.selection_mem_gb('https://g/oom.git', files, 1)
    assert grown >= 1.453 * learned.OOM_GROWTH, grown
    write_ended(record, box.ProcessEnd(1, 'exit', int(0.3 * GB), 1.0, 10.0, 'fake', 'k', None))
    assert verifybox.learn_ended(tmp_path, ['tests'], record, claim_gb=1.453) == (), 'PLANTED: a failure far below'
    write_ended(record, box.ProcessEnd(0, 'exit', int(1.40 * GB), 1.0, 10.0, 'fake', 'k', None))
    assert verifybox.learn_ended(tmp_path, ['tests'], record, claim_gb=1.453) == (), 'PLANTED: a pass at the claim'


def test_a_local_box_refusal_names_the_forge_as_its_door(monkeypatch: pytest.MonkeyPatch) -> None:
    """c161233 (D632): a refused LOCAL verify names the forge; a producer's line is unchanged."""
    monkeypatch.setattr(verify, 'holdings', list)
    _code, local = verify._refused(Refused('full'), wait_s=1.0, offer='', local=True)
    _code, producer = verify._refused(Refused('full'), wait_s=1.0, offer='', local=False)
    assert local[-1].endswith(heavybox.forge_door())
    assert heavybox.forge_door() not in producer[-1]


class TestARedTestIsNeverHiddenAsInconclusive:
    """lab-commons run 48806471347: a FAILED test beside an undeclared skip was posted ``class=environment``.

    An observed failure is a fact whatever else cut the run short: the verdict is FAIL naming it, and the cut
    stays its reason. Only a run that produced no failure for a cause outside the tests stays INCONCLUSIVE.
    """

    FAILED = 'tests/test_arch.py::test_no_staying_module_reaches_dev'
    SKIPPED = 'tests/test_launch.py::test_the_repro_plain_timeout'

    def _planted(self) -> StepReport:
        cells = {f'tests/test_a.py::test_pass[{i}]': TestCell(Cell(Status.OK)) for i in range(10)}
        cells[self.FAILED] = TestCell(Cell(Status.REJECTED, reason=Reason('assertion', 'reaches dev')))
        cells[self.SKIPPED] = TestCell(Cell(Status.REJECTED, reason=Reason('xfail_not_skip', 'undeclared skip')))
        text = f'FAILED {self.FAILED} - AssertionError\nSKIPPED {self.SKIPPED} - Skipped\n'
        text += '1 failed, 10 passed, 1 skipped in 1s\n'
        return read_pytest(text, returncode=1, cells=cells)

    def test_a_failure_with_a_truncating_skip_is_a_fail_naming_both(self, log: Path) -> None:
        report = self._planted()
        assert report.truncated, 'the undeclared skip still cuts the proof'
        verdict = _verdict((report,), log)
        assert verdict.result.outcome is Conclusion.FAIL
        assert verdict.result.failures == tuple(sorted((self.FAILED, self.SKIPPED)))
        assert 'not declared' in verdict.result.render(), verdict.result.render()

    def test_a_genuine_environment_cut_with_no_failure_stays_inconclusive_with_its_cause(self, log: Path) -> None:
        report = read_pytest('', returncode=-9)
        verdict = _verdict((report,), log)
        assert verdict.result.outcome is Conclusion.INCONCLUSIVE
        assert 'no parsable summary line' in verdict.result.reason
