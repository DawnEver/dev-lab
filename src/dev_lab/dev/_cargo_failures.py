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

THE SAME CELLS ON EVERY PATH (#1999 follow-up). The cluster item (:func:`item_result`) returns its exit with the
parent cell's reason and every failing test's reason, so the released record names them;
verify's targeted and workspace steps read their teed output through :class:`Tap`
and :func:`step_report`, so a red names ``<node>::<binary>::<test>`` beside the step.

A RED LINT CELL NAMES EACH FINDING (D107 (1): break-glass refuses a failing id new at the head, and a command cell
with no child hides what changed). ``cargo clippy`` and ``cargo doc`` run with ``--message-format=json``; each
lint diagnostic (:func:`findings`: clippy's errors, rustdoc's warnings and errors) is a child cell
``<node>::<lint>@<file>``, the k-th finding of one lint in one file ``<node>::<lint>@<file>#<k>`` (k >= 2), its
reason the rendered diagnostic. The id carries no line: an edit above a finding shifts its line, never its id, and
adding a finding adds exactly one id. A diagnostic coded ``E<digits>`` is a build break: the run is kind
:data:`COMPILE` with no child; a run with nothing parsable is kind :data:`ENVIRONMENT` with no child.
:func:`shown` renders the JSON stream back to the human diagnostics on the console and in the log.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from codecs import getincrementaldecoder
from contextlib import nullcontext
from queue import Empty, SimpleQueue
from threading import Thread
from typing import IO, TYPE_CHECKING, Any, Final, cast

import lab_commons.launch as _door
from lab_commons.hpc.testcells import TestCell
from lab_commons.log import emit
from lab_commons.outcomes import Cell, Reason, Status
from lab_commons.proc import kill_pid, process_tree

from dev_lab.dev.reports import StepReport

if TYPE_CHECKING:
    from pathlib import Path, PurePath

__all__ = [
    'COMPILE',
    'ENVIRONMENT',
    'JSON',
    'LINTED',
    'REASON_CHARS',
    'Tap',
    'cells',
    'failures',
    'findings',
    'item_result',
    'kept_log',
    'shown',
    'slowest',
    'spawn_captured',
    'step_report',
]

#: The reason kind of a cargo run that failed before any test ran (a compile error).
COMPILE: Final = 'compile'
#: The reason kind of a cargo run that failed with nothing parsable (e.g. a toolchain absent or refused).
ENVIRONMENT: Final = 'environment'
#: The flag a linted command runs with: one JSON record per line, each diagnostic read by :func:`findings`.
JSON: Final = '--message-format=json'
#: The commands run with ``--message-format=json`` whose lint diagnostics are child cells, and the levels counted.
LINTED: Final = {'clippy': frozenset({'error'}), 'doc': frozenset({'error', 'warning'})}
#: The longest reason text a cargo cell carries; a longer one is cut with an ellipsis.
REASON_CHARS: Final = 300
#: How much of a broken run's own words its record keeps (:func:`_excerpt`): lines, and characters.
EXCERPT: Final = 60
EXCERPT_CHARS: Final = 4000
SCRIPT_LINES: Final = 8
#: ``Running tests/x.rs (<target dir>/deps/<binary>-<hash>)``, or ``Running unittests src/lib.rs (...)`` -- the test
#: binary the next results belong to.
_RUNNING: Final = re.compile(
    r'^\s*Running (?:unittests )?\S+ \((?:.*[/\\])?(?P<binary>[^/\\]+?)-[0-9a-f]+(?:\.exe)?\)\s*$'
)
#: ``Doc-tests numerics`` -- the doctest binary of a crate.
_DOC_TESTS: Final = re.compile(r'^\s*Doc-tests (?P<crate>\S+)\s*$')
#: ``test path::to::name ... FAILED``.
_FAILED_TEST: Final = re.compile(r'^test (?P<test>.+?) \.\.\. FAILED\s*$')
#: ``test path::to::name ... `` with no end yet: the test one thread runs now; and a line that ended one.
_BEGUN: Final = re.compile(r'^test (?P<test>\S.*?) \.\.\. $')
_ENDED: Final = re.compile(r'^test (?P<test>\S.*?) \.\.\. \S')
#: ``test path::to::name has been running for over 60 seconds`` -- said only with several test threads.
_SLOW: Final = re.compile(r'^test (?P<test>\S+) has been running for over \d+ seconds\s*$')
#: ``test result: ok. 3 passed; ...; finished in 12.34s`` -- how long one binary's tests ran.
_FINISHED: Final = re.compile(r'^test result: .*; finished in (?P<seconds>[\d.]+)s\s*$')
#: ``---- path::to::name stdout ----`` opens one failure's captured output.
_STDOUT_BLOCK: Final = re.compile(r'^---- (?P<test>.+?) stdout ----\s*$')
#: ``thread 'name' (1234) panicked at file:line:col:`` (the message follows on the next line; the id since Rust 1.91).
_PANICKED: Final = re.compile(r"^thread '.*'(?: \(\d+\))? panicked at (?P<at>\S+?):?\s*$")
#: ``  left: [1, 2]`` -- one side of a failed ``assert_eq!``, below the message.
_SIDE: Final = re.compile(r'^\s*(?:left|right): ')
#: ``error[E0308]: mismatched types`` -- a rustc diagnostic with a code; the first one is named.
_CODED_ERROR: Final = re.compile(r'^error\[\w+\]: .+')
#: ``error: could not compile ...`` -- any cargo/rustc error line.
_ERROR: Final = re.compile(r'^error: .+')
#: ``warning: <crate>@<version>: ...`` -- what a build script said through cargo, a C compiler's own words among it.
_SCRIPT_SAID: Final = re.compile(r'^warning: \S+@\d\S*: ')
#: ``E0308`` -- a rustc error code, a build break rather than a lint.
_RUSTC_CODE: Final = re.compile(r'^E\d+$')


#: The command cargo repeats in ``process didn't exit successfully: `rustc ...` (signal: 9, SIGKILL: kill)``.
_REPEATED_COMMAND: Final = re.compile(r"(process didn't exit successfully: `)([^\s`]+) [^`]*`")


def _bounded(text: str) -> str:
    return text if len(text) <= REASON_CHARS else text[: REASON_CHARS - 3] + '...'


def _panic(block: list[str]) -> str:
    """``panicked at <loc>: <first message line>``, an ``assert_eq!``'s two sides after it, out of one test's block."""
    for at, line in enumerate(block):
        if found := _PANICKED.match(line):
            said = [one.strip() for one in block[at + 1 :] if one.strip()]
            message = '; '.join([*said[:1], *(one for one in said[1:] if _SIDE.match(one))])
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
    return [], _first_error(output)


def slowest(output: str, keep: int = 8) -> str:
    """The *keep* test binaries of one ``cargo test`` *output* that ran longest: what a split or more CPUs gain."""
    binary, took = '', list[tuple[float, str]]()
    for line in output.splitlines():
        if found := _RUNNING.match(line):
            binary = found['binary']
        elif found := _DOC_TESTS.match(line):
            binary = f'{found["crate"]}-doctests'
        elif found := _FINISHED.match(line):
            took.append((float(found['seconds']), binary))
    return ', '.join(f'{name} {seconds:.0f} s' for seconds, name in sorted(took, reverse=True)[:keep])


def _first_error(output: str) -> str:
    """The first ``error[...]`` line of *output*, else its first ``error:`` line, else ``''``."""
    lines = output.splitlines()
    first = next((one for one in lines if _CODED_ERROR.match(one)), '') or next(
        (one for one in lines if _ERROR.match(one)), ''
    )
    return first.strip()


def _excerpt(output: str) -> str:
    """What a broken run said from its first error on -- a build script's stderr stands well below it -- bounded.

    Before it stand the last lines a build script said through cargo: cargo prints them above the error, and there alone
    is why a C or assembly file did not build (measured 2026-12-22: the record held the ``cc`` command, not its words).

    A failed process's repeated command is cut to its program: rustc's alone fills the bound, and how it ended -- an
    exit status, or the signal of a machine out of memory -- stands behind it (measured 2026-12-23).
    """
    lines = [text for line in output.splitlines() if (text := shown(line)) and not text.lstrip().startswith('cargo:')]
    lines = [_REPEATED_COMMAND.sub(r'\1\2 ...`', one) for one in lines]
    at = next((n for n, one in enumerate(lines) if _ERROR.match(one) or _CODED_ERROR.match(one)), len(lines) - EXCERPT)
    at = max(0, at)
    said = [one[:REASON_CHARS] for one in lines[:at] if _SCRIPT_SAID.match(one)][-SCRIPT_LINES:]
    return '\n'.join([*said, *lines[at:][:EXCERPT]])[:EXCERPT_CHARS]


def _object(value: object) -> dict[str, object]:
    """*value* as a JSON object; ``{}`` when it is none."""
    return cast('dict[str, object]', value) if isinstance(value, dict) else {}


def _record(line: str) -> dict[str, object] | None:
    """The cargo JSON record *line* holds (an object with a ``reason``); ``None`` for any other line."""
    if not line.startswith('{'):
        return None
    try:
        record = _object(json.loads(line))
    except ValueError:
        return None
    return record if 'reason' in record else None


def _messages(output: str) -> list[dict[str, object]]:
    """The ``compiler-message`` diagnostics of one ``--message-format=json`` *output*, in order."""
    found: list[dict[str, object]] = []
    for line in output.splitlines():
        record = _record(line) or {}
        if record.get('reason') == 'compiler-message' and (message := _object(record.get('message'))):
            found.append(message)
    return found


def _primary_file(message: dict[str, object]) -> str:
    """The posix file of *message*'s primary span (else its first span); ``<no file>`` when it has none."""
    listed = message.get('spans')
    spans = [_object(one) for one in cast('list[object]', listed)] if isinstance(listed, list) else []
    primary = next((one for one in spans if one.get('is_primary')), spans[0] if spans else {})
    return str(primary.get('file_name', '')).replace(chr(92), '/') or '<no file>'


def findings(command: str, output: str) -> tuple[list[tuple[str, str]], str]:
    """``([(<lint>@<file>[#k], reason), ...], compile error)`` read from one JSON ``cargo clippy|doc`` *output*.

    A diagnostic coded ``E<digits>`` is a build break: no finding, its message the compile error.
    """
    levels = LINTED[command]
    named: list[tuple[str, str]] = []
    seen: dict[str, int] = {}
    for message in _messages(output):
        code = str(_object(message.get('code')).get('code', ''))
        level, text = message.get('level'), str(message.get('message', ''))
        if level == 'error' and _RUSTC_CODE.match(code):
            return [], f'error[{code}]: {text}'
        if not code or level not in levels:
            continue
        key = f'{code}@{_primary_file(message)}'
        seen[key] = seen.get(key, 0) + 1
        rendered = str(message.get('rendered') or f'{level}: {text}').strip()
        named.append((key if seen[key] == 1 else f'{key}#{seen[key]}', _bounded(rendered)))
    return named, ''


def shown(line: str) -> str | None:
    """What the console shows for one *line* of a cargo run: a JSON diagnostic rendered, other JSON ``None``."""
    if (record := _record(line)) is None:
        return line
    rendered = _object(record.get('message')).get('rendered')
    return str(rendered).rstrip(chr(10)) if record['reason'] == 'compiler-message' and rendered else None


def _linted(name: str, command: str, exited: str, output: str) -> dict[str, TestCell]:
    """The cells of a red ``cargo clippy|doc``: one per finding, else the parent alone naming why."""
    named, compile_error = findings(command, output)
    if not named:
        broke = compile_error or _first_error(output)
        last = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), '')
        silent = f'{exited} with no parsable finding' + (f'; it last said: {last}' if last else '')
        kind, why = (COMPILE, f'{exited}: {broke}') if broke else (ENVIRONMENT, silent)
        return {name: TestCell(Cell(Status.REJECTED, reason=Reason(kind, _bounded(why))))}
    listed = f': {len(named)} finding(s): {", ".join(one for one, _ in named)}'
    rows = [(name, _bounded(exited + listed))] + [(f'{name}::{one}', why) for one, why in named]
    return {one: TestCell(Cell(Status.REJECTED, reason=Reason('assertion', why))) for one, why in rows}


def cells(name: str, command: str, code: int, output: str) -> dict[str, TestCell]:
    """The cells of one completed ``cargo <command>`` run named *name*: its own, plus one per failing test/finding."""
    if not code:
        return {name: TestCell(Cell(Status.OK))}
    exited = f'{name} exited {code}'
    if command in LINTED:
        return _linted(name, command, exited, output)
    if command != 'test':
        return {name: TestCell(Cell(Status.REJECTED, reason=Reason('assertion', exited)))}
    named, compile_error = failures(output)
    if compile_error:
        why = _bounded(f'{exited} before any test ran: {compile_error}')
        return {name: TestCell(Cell(Status.REJECTED, reason=Reason(COMPILE, why)))}
    listed = f': {len(named)} failing test(s): {", ".join(test for test, _ in named)}' if named else ''
    rows = [(name, _bounded(exited + listed))] + [(f'{name}::{test}', why) for test, why in named]
    return {one: TestCell(Cell(Status.REJECTED, reason=Reason('assertion', why))) for one, why in rows}


def kept_log[P: PurePath](root: P, name: str) -> P:
    """Where a cluster item *name* keeps what its command says, in the run's tree: ``look reds`` reads it there."""
    return root / '.lab-ci' / f'{re.sub("[^A-Za-z0-9]+", "-", name).strip("-")}.log'


class _Said:
    """What a cargo run says, taken as it comes: each line shown and kept, the test that runs now known by name.

    One thread of libtest writes ``test <name> ... `` BEFORE it runs the test and ends the line after it, so a read by
    lines hides the one name that matters (measured 2026-12-29: a crate was silent for 4 h in a test no log named).
    With more threads it says ``has been running for over 60 seconds`` instead.
    """

    def __init__(self, kept: IO[str] | None) -> None:
        self._kept, self._partial, self._told, self._slow = kept, '', 0, dict[str, None]()
        self.seen = list[str]()

    def _keep(self, text: str) -> None:
        if self._kept is not None:
            self._kept.write(text)
            self._kept.flush()

    def take(self, text: str) -> None:
        """Take *text*, however it was cut: whole lines are shown, a begun test is kept at once."""
        *lines, self._partial = (self._partial + text).split(chr(10))
        for line in lines:
            self.seen.append(line + chr(10))
            if (said := shown(line.rstrip(chr(13)))) is not None:
                emit(said, flush=True)
                self._keep(said[self._told :] + chr(10))
            self._told = 0
            if found := _SLOW.match(line):
                self._slow[found['test']] = None
            elif found := _ENDED.match(line):
                self._slow.pop(found['test'], None)
        if _BEGUN.match(self._partial):
            self._keep(self._partial[self._told :])
            self._told = len(self._partial)

    def close(self) -> None:
        """Take a last line that no newline ended."""
        if self._partial:
            self.take(chr(10))

    def running(self) -> list[str]:
        """The tests that run now, as far as the run named them."""
        begun = _BEGUN.match(self._partial)
        return [begun['test']] if begun else list(self._slow)

    def unreturned(self, tests: list[str], wall_s: float) -> None:
        """End each of *tests* in libtest's own words, so it is read as the failing test it is."""
        why = f'did not return within {wall_s / 60:g} min: its binary was ended, the tests after it there did not run'
        self.take('FAILED' + chr(10) if self._partial else ''.join(f'test {one} ... FAILED{chr(10)}' for one in tests))
        self.take(''.join(f'---- {one} stdout ----{chr(10)}{why}{chr(10)}' for one in tests))


def _pump(pipe: IO[bytes], chunks: SimpleQueue[bytes]) -> None:
    """Hand on what *pipe* holds the moment it holds it; the empty chunk is its end."""
    while chunk := os.read(pipe.fileno(), 65536):
        chunks.put(chunk)
    chunks.put(b'')


def _end_leaves(pid: int) -> None:
    """Kill what runs at the bottom of *pid*'s tree: the test binary, never the cargo (or its proxy) above it."""
    for one in process_tree(pid) - {pid}:
        if not process_tree(one) - {one}:
            kill_pid(one)


def spawn_captured(
    command: list[str], *, cwd: Path, keep: Path | None = None, wall_s: float | None = None
) -> tuple[int, str]:
    """Run *command*, streaming its merged output to this process's stdout; ``(exit code, that output)``.

    Each line shown also goes to *keep*, after what an earlier attempt left there: a task cut at its time limit
    returns nothing and its node's scratch is gone with it. Measured 2026-12-27: one crate was cut on three commits in
    a row and no record said which of its tests ran.

    A test silent for *wall_s* is ended BY NAME: its binary is killed and cargo goes on to the next one. Silence while
    no test runs (a long link) ends nothing.
    """
    if keep is not None:
        keep.parent.mkdir(parents=True, exist_ok=True)
    held = nullcontext() if keep is None else keep.open('a', encoding='utf-8', newline=chr(10))
    decoder, chunks = getincrementaldecoder('utf-8')('replace'), SimpleQueue[bytes]()
    with held as kept, _door.popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        said = _Said(kept)
        Thread(target=_pump, args=(child.stdout, chunks), daemon=True).start()
        ending = False
        while True:
            try:
                chunk = chunks.get(timeout=wall_s)
            except Empty:
                tests = said.running()
                if wall_s is not None and (tests or ending):
                    _end_leaves(child.pid)
                    ending = True
                if wall_s is not None and tests:
                    said.unreturned(tests, wall_s)
                continue
            if not chunk:
                break
            ending = False
            said.take(decoder.decode(chunk).replace(chr(13) + chr(10), chr(10)))
        code = child.wait()
    said.close()
    return code, ''.join(said.seen)


def item_result(name: str, command: str, code: int, output: str) -> dict[str, Any]:
    """A cluster item's value: ``{'exit': 0, 'node': name}`` on a pass; on a red its exit, ``reason`` and ``failures``.

    The ``reason`` is the parent cell's (:func:`cells`). Of a run that broke before it judged anything it also holds
    what cargo said there (:func:`_excerpt`): the task's output is gone with the task, and its first line alone misled.
    A judged red lists EVERY failing test or finding below its first line, one a line, and the slowest test binaries:
    the cluster records this one cell, and its first line, cut at :data:`REASON_CHARS`, named 3 of 14 (2026-12-22).
    ``failures`` maps each failing test's cell id to its reason.

    RETURNED, never raised: the entry runner records a returned non-zero exit as REJECTED (a decided red, the part a
    FAIL), but anything RAISED as ERROR -- retryable, no answer. Measured 2026-12-19: raising ``Failed`` made every red
    cargo item unanswered, so the part was refused as INCONCLUSIVE, never posted, and requeued on the other account.
    """
    if not code:
        return {'exit': 0, 'node': name}
    found = cells(name, command, code, output)
    reason = found[name].cell.reason or Reason('exit', f'{name} exited {code}')
    named = {one: (cell.cell.reason.text if cell.cell.reason else '') for one, cell in found.items() if one != name}
    said = [f'{one.removeprefix(f"{name}::")} -- {" ".join(why.split())}' for one, why in named.items()]
    said += [f'slowest test binaries: {took}'] if command == 'test' and (took := slowest(output)) else []
    broke = reason.kind in {COMPILE, ENVIRONMENT}
    text = '\n'.join([reason.text, *([_excerpt(output)] if broke else said)])
    return {'exit': code, 'node': name, 'reason': {'kind': reason.kind, 'text': text}, 'failures': named}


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
    """A write-through text handle: every line reaches *handle* as :func:`shown` and is kept raw, so it is read."""

    def __init__(self, handle: IO[str]) -> None:
        """Wrap *handle*; :attr:`text` is everything written so far."""
        self._handle, self._seen, self._partial = handle, list[str](), ''

    def write(self, text: str) -> int:
        """Keep *text*; write each completed line through as it is shown (a JSON diagnostic rendered)."""
        self._seen.append(text)
        *done, self._partial = (self._partial + text).split(chr(10))
        for line in done:
            if (one := shown(line)) is not None:
                self._handle.write(one + chr(10))
        return len(text)

    def flush(self) -> None:
        """Write a pending partial line through (never a partial JSON record), then flush the wrapped handle."""
        if self._partial and not self._partial.startswith('{'):
            self._handle.write(self._partial)
            self._partial = ''
        self._handle.flush()

    @property
    def text(self) -> str:
        """Everything written through this tap."""
        return ''.join(self._seen)
