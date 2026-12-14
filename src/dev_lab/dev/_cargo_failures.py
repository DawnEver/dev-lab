"""A RED CARGO CELL NAMES ITS FAILING TESTS (every-wall-teaches; numerics-lab #206, 2026-12-14).

``tests/cargo`` said only ``failing=1: cargo test Cargo.toml`` with the reason ``exited 101``: the failing test,
its panic location and its message lived in the Actions log alone. :func:`cells` reads the captured output of one
``cargo <command> <manifest>`` run and returns its cells: the command's own cell (:func:`dev_lab.dev.cargostep.node`)
plus, for a ``cargo test`` whose tests failed, one rejected child cell per failing test,
``<node>::<test binary>::<test path>``, its reason ``panicked at <file>:<line>:<col>: <first message line>``.
The parent's reason lists them, so the status's ``failing=`` list and the record both name the test.

A run that COMPILED NOTHING it could test is a distinct reason: kind :data:`COMPILE`, naming the first
``error[...]`` line (else the first ``error:`` line), so a build break never reads as a test assertion.
Every reason text is bounded at :data:`REASON_CHARS`.

THE SAME CELLS ON EVERY PATH (#1999 follow-up). The cluster item (:func:`item_result`) raises the array's
``Failed`` with the parent cell's reason and carries every failing test's reason back in its value, so the
released record names them; verify's targeted and workspace steps read their teed output through :class:`Tap`
and :func:`step_report`, so a red names ``<node>::<binary>::<test>`` beside the step.
"""

from __future__ import annotations

import re
import subprocess
from typing import IO, TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.hpc.testcells import TestCell
from lab_commons.hpc.worker import Failed
from lab_commons.log import emit
from lab_commons.outcomes import Cell, Reason, Status

from dev_lab.dev.reports import StepReport

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['COMPILE', 'REASON_CHARS', 'Tap', 'cells', 'failures', 'item_result', 'spawn_captured', 'step_report']

#: The reason kind of a cargo run that failed before any test ran (a compile error).
COMPILE: Final = 'compile'
#: The longest reason text a cargo cell carries; a longer one is cut with an ellipsis.
REASON_CHARS: Final = 300
#: ``Running tests/x.rs (<target dir>/deps/<binary>-<hash>)`` -- the test binary the next results belong to.
_RUNNING: Final = re.compile(r'^\s*Running \S+ \((?:.*[/\\])?(?P<binary>[^/\\]+?)-[0-9a-f]+(?:\.exe)?\)\s*$')
#: ``Doc-tests numerics`` -- the doctest binary of a crate.
_DOC_TESTS: Final = re.compile(r'^\s*Doc-tests (?P<crate>\S+)\s*$')
#: ``test path::to::name ... FAILED``.
_FAILED_TEST: Final = re.compile(r'^test (?P<test>.+?) \.\.\. FAILED\s*$')
#: ``---- path::to::name stdout ----`` opens one failure's captured output.
_STDOUT_BLOCK: Final = re.compile(r'^---- (?P<test>.+?) stdout ----\s*$')
#: ``thread 'name' panicked at file:line:col:`` (the message follows on the next line).
_PANICKED: Final = re.compile(r"^thread '.*' panicked at (?P<at>\S+?):?\s*$")
#: ``error[E0308]: mismatched types`` -- a rustc diagnostic with a code; the first one is named.
_CODED_ERROR: Final = re.compile(r'^error\[\w+\]: .+')
#: ``error: could not compile ...`` -- any cargo/rustc error line.
_ERROR: Final = re.compile(r'^error: .+')


def _bounded(text: str) -> str:
    return text if len(text) <= REASON_CHARS else text[: REASON_CHARS - 3] + '...'


def _panic(block: list[str]) -> str:
    """``panicked at <loc>: <first message line>`` out of one ``---- <test> stdout ----`` block."""
    for at, line in enumerate(block):
        if found := _PANICKED.match(line):
            message = next((one.strip() for one in block[at + 1 :] if one.strip()), '')
            return f'panicked at {found["at"]}: {message}' if message else f'panicked at {found["at"]}'
    return next((one.strip() for one in block if one.strip()), 'failed (no panic message captured)')


def failures(output: str) -> tuple[list[tuple[str, str]], str]:
    """``([(<binary>::<test>, reason), ...], compile error)`` read from one ``cargo test`` *output*.

    The compile error is ``''`` once any test ran; each failing test's reason is its panic location and message.
    """
    lines = output.splitlines()
    binary, ran = '', False
    failed: list[str] = []
    blocks: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in lines:
        if found := _RUNNING.match(line):
            binary, current, ran = found['binary'], None, True
        elif found := _DOC_TESTS.match(line):
            binary, current, ran = f'{found["crate"]}-doctests', None, True
        elif found := _FAILED_TEST.match(line):
            failed.append(f'{binary}::{found["test"]}')
        elif found := _STDOUT_BLOCK.match(line):
            current = blocks.setdefault(f'{binary}::{found["test"]}', [])
        elif line.startswith(('failures:', 'test result:')):
            current = None
        elif current is not None:
            current.append(line)
    named = [(one, _bounded(_panic(blocks.get(one, [])))) for one in dict.fromkeys(failed)]
    if ran or named:
        return named, ''
    first = next((one for one in lines if _CODED_ERROR.match(one)), '') or next(
        (one for one in lines if _ERROR.match(one)), ''
    )
    return [], first.strip()


def cells(name: str, command: str, code: int, output: str) -> dict[str, TestCell]:
    """The cells of one completed ``cargo <command>`` run named *name*: its own, plus one per failing test."""
    if not code:
        return {name: TestCell(Cell(Status.OK))}
    exited = f'{name} exited {code}'
    if command != 'test':
        return {name: TestCell(Cell(Status.REJECTED, reason=Reason('assertion', exited)))}
    named, compile_error = failures(output)
    if compile_error:
        why = _bounded(f'{exited} before any test ran: {compile_error}')
        return {name: TestCell(Cell(Status.REJECTED, reason=Reason(COMPILE, why)))}
    listed = f': {len(named)} failing test(s): {", ".join(test for test, _ in named)}' if named else ''
    rows = [(name, _bounded(exited + listed))] + [(f'{name}::{test}', why) for test, why in named]
    return {one: TestCell(Cell(Status.REJECTED, reason=Reason('assertion', why))) for one, why in rows}


def spawn_captured(command: list[str], *, cwd: Path) -> tuple[int, str]:
    """Run *command*, streaming its merged output to this process's stdout; ``(exit code, that output)``."""
    seen: list[str] = []
    with _door.popen(
        command,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding='utf-8',
        errors='replace',
    ) as child:
        for line in child.stdout or ():
            emit(line.rstrip(chr(10)), flush=True)
            seen.append(line)
        code = child.wait()
    return code, ''.join(seen)


def item_result(name: str, command: str, code: int, output: str) -> dict[str, object]:
    """A cluster item's value: ``{'exit': 0, 'node': name}`` on a pass; a red raises ``Failed`` naming its tests.

    The raise carries the parent cell's reason (:func:`cells`) and ``failures`` -- each failing test's cell id ->
    its reason -- so the released record names the test, its panic or the compile error, not ``exited N``.
    """
    if not code:
        return {'exit': 0, 'node': name}
    found = cells(name, command, code, output)
    reason = found[name].cell.reason or Reason('exit', f'{name} exited {code}')
    named = {one: (cell.cell.reason.text if cell.cell.reason else '') for one, cell in found.items() if one != name}
    raise Failed(reason, {'exit': code, 'node': name, 'failures': named})


def step_report(name: str, command: str, code: int, output: str) -> StepReport:
    """A verify step's report: red by *name* and by each failing test it names; its reason emitted on a red."""
    if not code:
        return StepReport(name=name, reported=(name,))
    found = cells(name, command, code, output)
    for one, cell in found.items():
        if cell.cell.reason is not None:
            emit(f'{one}: {cell.cell.reason.text}', err=True)
    return StepReport(name=name, reported=tuple(found), failures=tuple(found))


class Tap:
    """A write-through text handle: every write reaches *handle* and is kept, so a teed step's output is read."""

    def __init__(self, handle: IO[str]) -> None:
        """Wrap *handle*; :attr:`text` is everything written so far."""
        self._handle, self._seen = handle, list[str]()

    def write(self, text: str) -> int:
        """Write *text* through and keep it."""
        self._seen.append(text)
        return self._handle.write(text)

    def flush(self) -> None:
        """Flush the wrapped handle."""
        self._handle.flush()

    @property
    def text(self) -> str:
        """Everything written through this tap."""
        return ''.join(self._seen)
