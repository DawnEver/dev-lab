"""The family's ONE verify entry point: ``python -m dev_lab.dev.verify``.

WHY IT IS HERE AND NOT IN A REPO. Four repos share this library, and exactly one of them --
consumer-a -- has an entry point that produces a :class:`~dev_lab.dev.verdict.Verdict`
(a 1770-line ``scripts/gate/runner.py`` that knows about cases, solvers and vendor engines, and
is not portable to a repo that has none of those). The other three have NOTHING, so an agent
working in one can only type a bare ``pytest`` line -- which the family's hooks deny, and they
deny it for the reason this module exists: a bare invocation returns an exit code, and an exit
code cannot say whether the run COVERED what it selected. This module is the portable remainder:
three steps, a log, and a verdict built out of the algebra in :mod:`dev_lab.dev.verdict` --
plus :data:`~dev_lab.dev.hook_install.HOOKS_STEP`, which fails the run when a hook the repo
declares is not installed.

THE POLARITY IS INHERITED, NOT RE-DECIDED. A run starts INCONCLUSIVE and is PROMOTED only on
proof. The measured case that motivates it is in that module's own docstring, and the parser that
catches it lives in :mod:`dev_lab.dev.reports` -- which is where every judgment about what a
step's output MEANS lives, so that this module can be about processes, logs and exit codes and
nothing else.

THE STEPS -- ruff check, ruff format --check, pytest in the box -- and the verdict they fold into are
:mod:`dev_lab.dev.verifysteps`; this module is the command around them: the cache, the box-wide run, the post.

EXIT CODES, and the two non-zero ones are DIFFERENT ON PURPOSE:

* ``0`` -- PASS. The proof held and nothing failed.
* ``1`` -- FAIL. The proof held and the failures are NAMED. Fix the code.
* ``3`` -- INCONCLUSIVE. The run cannot say. Re-run it, or fix what truncated it. A caller that
  collapses 1 and 3 has rebuilt the bug the verdict algebra exists to end.
* ``6`` -- REFUSED. The box (or the environment seat) refused admission within the ``--lock-wait`` queue bound:
  NOTHING WILL RUN, and waiting on this process gains nothing. Its last line is ``VERIFY REFUSED, will not run:
  <cause>`` naming the door -- wait for the first holder until its deadline and re-run, or shrink the ask
  (fewer targets, fewer workers with ``-n <k>``). See docs-src/dev/refusals.md#verify-refused.

``2`` stays argparse's refused argv: these are the producer exit contract (:mod:`dev_lab.dev.producer`).
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.box import POLL_S, Holding, Refused
from lab_commons.box.demand import not_admitted
from lab_commons.box.ledger import holdings
from lab_commons.hpc.needsets import BASE
from lab_commons.hpc.retired import refusal
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev import (
    cargostep,
    depneeds,
    diskfull,
    evidencestatus,
    heavybox,
    nativescope,
    ownerdag,
    passthrough,
    verifiedby,
)
from dev_lab.dev._hook_shim import INSTALL_COMMAND
from dev_lab.dev._verify_address import tree_address
from dev_lab.dev._verify_native import native_selection
from dev_lab.dev._verify_tree import foreign_import_refusal
from dev_lab.dev.changeselect import changed_selection
from dev_lab.dev.forgeclaim import this_machine
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgerequest import offer_line
from dev_lab.dev.forgestatus import head_sha, verdict_commit
from dev_lab.dev.forgework import Client
from dev_lab.dev.hook_install import HOOKS_STEP
from dev_lab.dev.inflight import RunKey, box_directory, run_once
from dev_lab.dev.irschema import stale_refusal
from dev_lab.dev.layout import scan_refusal
from dev_lab.dev.localpart import part_selection, post_cited, post_part
from dev_lab.dev.lockpins import lock_freshness
from dev_lab.dev.lockwait import lock_wait_arg
from dev_lab.dev.logref import UnverifiableLog
from dev_lab.dev.partshards import Sharded, narrowed
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.producer import Owner, ProducerExit, full_suite_refusal, unreachable
from dev_lab.dev.runcache import cache_path, cached, remember
from dev_lab.dev.selection import is_targeted, missing_paths
from dev_lab.dev.skipallowance import MalformedAllowance
from dev_lab.dev.treedirt import status_paths
from dev_lab.dev.verdict import Verdict
from dev_lab.dev.verdictenv import verdict_env
from dev_lab.dev.verdictstore import ContentKey, Found
from dev_lab.dev.verifybox import MEASURE_WAIT_S, WAIT_S, holders_line, serial_width
from dev_lab.dev.verifysteps import run_verify
from dev_lab.dev.workstationverdict import after_run, before_run, head_tree, workstation_fields, workstation_refusal

__all__ = [
    'EXIT_CODES',
    'is_targeted',
    'main',
    'missing_refusal',
    'project_root',
    'run_key',
]

#: The process exit code each outcome maps to. FAIL and INCONCLUSIVE are distinct because their
#: remedies are distinct: one is "fix the code", the other is "nobody knows yet".
EXIT_CODES: Final[dict[Conclusion, int]] = {outcome: ProducerExit[outcome.name] for outcome in Conclusion}


def project_root(start: Path | None = None) -> Path:
    """The checkout this verify run is about, from ``git rev-parse --show-toplevel``.

    ASKED OF GIT rather than walked up looking for a marker file. A marker walk finds the nearest
    directory holding a ``pyproject.toml``, which inside a monorepo or a nested package is a
    DIFFERENT tree from the one a reader would check -- and an address computed against the wrong
    root is a verdict about a repo nobody ran.

    Raises:
        SystemExit: *start* is not inside a git checkout, or git is not installed. Refused rather
            than guessed: every field of a verdict is anchored to this path, so a fallback root
            would produce a well-formed verdict about the wrong tree.

    """
    try:
        found = _door.run(
            ['git', 'rev-parse', '--show-toplevel'],
            cwd=start or Path.cwd(),
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        msg = (
            f'verify could not find a git checkout at {start or Path.cwd()}: {detail or exc}. Every '
            f'field of a verdict -- the tree address, the log, the paths the steps run over -- is '
            f'anchored to the repository root, so there is nothing to verify until this resolves.'
        )
        raise SystemExit(msg) from exc
    return Path(found.stdout.strip()).resolve()


def missing_refusal(root: Path, missing: Sequence[str]) -> str:
    """Why selected *missing* paths refuse: verify tests only *root*'s own tree, and the door that runs them."""
    return (
        f'verify: refused -- selected path(s) not in the checkout {root}: {", ".join(missing)}. verify tests only the '
        f'tree it runs in, never a sibling checkout or its build. Door: name paths relative to {root} that exist '
        'there, or run verify from the checkout that holds them (its own interpreter); a tree without the build '
        'those tests need pushes and reads the forge part tests/<part> (VERDICTS-FROM-THE-FORGE).'
    )


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.verify [-- pytest args]``: :func:`_main`, a full volume refused as DISK-FULL.

    A write that failed for want of space -- the box ledger, the run cache, a log -- measured nothing: one
    :mod:`dev_lab.dev.diskfull` line naming the volume, its holders and the door, and INCONCLUSIVE.
    """
    try:
        return _main(argv)
    except Exception as exc:
        if not diskfull.caused(exc):
            raise
        emit(f'verify: inconclusive -- nothing was measured: {diskfull.refusal(exc, project_root())}', err=True)
        return EXIT_CODES[Conclusion.INCONCLUSIVE]


def _main(argv: list[str] | None) -> int:
    """Run the verdict. Returns the process exit code.

    Output goes through :func:`lab_commons.log.emit` rather than ``print``: this family never
    waives ruff's T201, and ``emit`` is the shared one-line idiom that exists for exactly this --
    a CLI tool whose stdout IS the product. No module in ``lab_commons`` calls ``print``, and this
    one does not become the first.

    A :class:`~dev_lab.dev.skipallowance.MalformedAllowance` is turned into a one-line refusal here
    rather than allowed to reach the terminal as a traceback: the reader of that message is the
    person who typed the declaration, and a stack trace tells them about this module instead. It
    exits INCONCLUSIVE, because nothing was measured.

    :class:`~lab_commons.box.Refused` -- the environment seat held, or no room in the box -- takes one
    route, with one exit code, REFUSED (6): nothing ran and nothing will, which a waiting caller must tell
    apart from INCONCLUSIVE. The line NAMES the holder and the remedy, because "busy" sends its reader to the
    process table to guess and guessing wrong kills somebody's evidence.

    ONLY THE PRODUCER POSTS (VERDICTS-FROM-THE-FORGE): a run inside the process ``forge serve`` spawned for
    this part (:func:`~dev_lab.dev.producer.full_suite_refusal` answers ``None``) posts its settled run;
    any other run -- a developer's or an agent's targeted measure -- is never a verdict and posts NOTHING.
    Measured 2026-10-17/18: local measures posted ``tests/base`` on integrate/main shas 911a9f8, 1299048
    and 6b34c738b156, a partial selection claiming a whole part.

    A PRODUCER'S SETTLED RUN IS POSTED AS PARTS, ``tests/<part>`` -- one per need-set
    (:mod:`dev_lab.dev.platformparts`): its per-test outcomes become run records of the cluster's
    shape (scope ``full`` for a bare run, ``incremental`` for a selection), posted on HEAD only when the
    tree was clean before and after the run and HEAD did not move. ``--part <part>`` is the declared
    producer's form: it runs EXACTLY that part's need-set (:func:`lab_commons.hpc.needsets.selecting`) and
    posts that part alone; a bare run posts every part it judged whose needs this host has
    (:func:`dev_lab.dev.localpart.post_part`). An INCONCLUSIVE run is no part and posts nothing.
    A refused or failed post is one line; it changes neither the verdict nor
    the exit code.
    """
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.verify',
        description='Run ruff check, ruff format --check, typos and pytest, and print a citable verdict.',
        epilog='Exit codes: 0 pass, 1 fail (failures named), 2 refused argv, 3 inconclusive (the run cannot say), '
        '6 refused by the box (nothing will run; the last line names the door).',
    )
    parser.add_argument(
        '--lock-wait',
        type=lock_wait_arg,
        default=None,
        metavar='DURATION',
        help=(
            f'ceiling on the wait for this box, a duration such as "30 s" (default {MEASURE_WAIT_S:.0f} s for a '
            f'selection, {WAIT_S:.0f} s for the producer); "0 s" checks once and refuses'
        ),
    )
    parser.add_argument('--part', default='', help='produce this part (tests/<part>): exactly its need-set')
    parser.add_argument(
        '--changed',
        nargs='?',
        const='',
        default=None,
        metavar='RANGE',
        help='select only the tests a change reaches (dev_lab.dev.changeselect): the working tree, or a git RANGE',
    )
    parser.add_argument(
        '--serial', action='store_true', help='run with no workers (-n 0): a lost worker cannot hide which test hung'
    )
    parser.add_argument(
        '--price',
        action='store_true',
        help='price every test: serial, no per-test timeout (--timeout=0) and every duration (--durations=0)',
    )
    parser.add_argument('--rerun', action='store_true', help='run even when the run cache already judged this key')
    parser.add_argument(  # PROPOSED: the author's evidence/verify on the commit a clean run measured (D320)
        '--post', action='store_true', help='run afresh and post evidence/verify on HEAD (EVIDENCE-AT-HEAD)'
    )
    parser.add_argument(nativescope.NATIVE_FREE, action='store_true', help='only the tests no pending native reaches')
    parser.add_argument('pytest_args', nargs='*', help='extra arguments forwarded to pytest, after a bare --')
    if retired := _retired(sys.argv[1:] if argv is None else argv):
        emit(retired, err=True)
        return ProducerExit.USAGE
    parsed = parser.parse_args(argv)
    root = project_root()
    chosen = () if parsed.changed is None else changed_selection(root, parsed.changed)
    arguments = (*(() if isinstance(chosen, int) else chosen), *parsed.pytest_args, *_mode_args(parsed))
    arguments = nativescope.native_free(root, arguments) if parsed.native_free else arguments  # PROPOSED
    targeted = is_targeted(root, arguments)
    outside, workstation = _outside(root, parsed.part, arguments, targeted=targeted)
    missing = missing_paths(root, arguments)
    refused = missing_refusal(root, missing) if missing else None
    # #1429: verify tests THIS tree, never another checkout's src/ its interpreter would import
    refused = refused or foreign_import_refusal(root) or (None if targeted else outside)
    refused = refused or _env_refusal(root, parsed.part, arguments, targeted=targeted)
    posted, arguments, shard, why = _selection(root, parsed.part, arguments)
    parsed.rerun = parsed.rerun or shard is not None  # a slice never cites, nor is cited as, the whole part
    refused = refused or why or scan_refusal(root)  # DECLARED-LAYOUT / NO-BACKUP-COPIES, every run
    # IR-STALE-GENERATED / IR-GENERATED-NOT-IGNORED (dev.irschema); OWNER-DAG / NO-DETOUR, when declared
    refused = refused or stale_refusal(root) or ownerdag.refusal(root) or passthrough.refusal(root)
    if parsed.part == cargostep.PART:  # T8: the Rust suite is its own part, produced natively beside pytest
        early: int | None = cargostep.produce(root)
    else:
        early = chosen if isinstance(chosen, int) else _early(root, refused, producer=outside is None)
    if early is not None:
        return early
    wait_s = parsed.lock_wait if parsed.lock_wait is not None else (MEASURE_WAIT_S if targeted else WAIT_S)
    stale = lock_freshness(root)
    if stale:
        emit(f'verify: inconclusive -- nothing ran: {stale}', err=True)
        return EXIT_CODES[Conclusion.INCONCLUSIVE]
    key, cache = run_key(root, arguments), cache_path(root)
    cited = None if parsed.rerun or parsed.post else cached(cache, tree=key.tree, env=key.env, selector=key.selector)
    if cited is not None:
        emit(
            f'verify: CITED {cited.result} -- the run cache ({cache}) already judged this tree, env and selection; '
            f'evidence: {cited.log}. Nothing ran; --rerun runs it again.'
        )
        _post_cited(root, cited.log, posted, part=parsed.part, producer=outside is None)
        return EXIT_CODES[Conclusion(cited.result.lower())]

    post = None
    if outside is None:
        post = functools.partial(post_part, root, arguments=posted, part=parsed.part, extra=workstation)
    stored, check = _stored(root, parsed.part, key, producer=post is not None and not posted and not parsed.rerun)
    if stored is not None and check is None:
        return EXIT_CODES[stored.result]
    code = _lead(
        root,
        arguments,
        key,
        cache,
        wait_s=wait_s,
        post=shard.post if shard and post else post,
        evidence=functools.partial(evidencestatus.post_verify, root) if parsed.post else None,
    )
    if stored is not None and check is not None:
        emit(after_run(check, stored, _CONCLUSION_OF.get(code, Conclusion.INCONCLUSIVE)))
    return code


def _lead(
    root: Path,
    arguments: tuple[str, ...],
    key: RunKey,
    cache: Path,
    *,
    wait_s: float,
    post: Callable[..., str] | None,
    evidence: Evidence | None = None,
) -> int:
    """Run *key* once across the box -- leading it, or attaching to the run in flight; the exit code."""

    def lead() -> str:
        code, lines = _judge(root, arguments, key, cache, wait_s=wait_s, post=post, evidence=evidence)
        return json.dumps({'code': code, 'lines': lines})

    try:
        answer, attached = run_once(key, lead, directory=box_directory(), poll_s=POLL_S)
    except Refused as exc:  # the Box refused before any leader (a free-space floor): its own cause and door, unchanged
        code, _lines = _refused(exc, wait_s=wait_s, offer='', local=post is None)
        return unreachable(f'the box refused: {exc}', Owner.SCHEDULING) if post is not None else code
    shared = json.loads(answer)
    if attached:
        emit('verify: ATTACHED to the run already in flight for this tree, env and selection; its answer:')
        if evidence is not None:
            emit('verify --post: nothing posted by an attached run -- re-run with --post once it ends')
        for line in shared['lines']:
            emit(line)
    return int(shared['code'])


def _outside(root: Path, part: str, arguments: tuple[str, ...], *, targeted: bool) -> tuple[str | None, dict[str, str]]:
    """``(the full-suite refusal or None, a declared workstation's record keys)`` for this run.

    THE ONE EXCEPTION (ruling D50-1): outside a producer, a ``--part`` run is admitted when this box is a declared
    workstation posting the full part of a clean pushed tree (:mod:`dev_lab.dev.workstationverdict`); else the
    refusal names why it is not, beside the remedy.
    """
    outside = full_suite_refusal('verify', os.environ, part_context(part or BASE))
    if outside is None or not part or targeted:
        return outside, {}
    why = workstation_refusal(root, part, full=not arguments)
    return (None, workstation_fields(root)) if why is None else (f'{outside} Or: {why}.', {})


#: The ``verify --post`` poster: the verdict and the commit it is about (``None``: none) -> the line to print.
type Evidence = Callable[[Verdict, str | None], str]

#: The conclusion an exit code says (the inverse of :data:`EXIT_CODES`).
_CONCLUSION_OF: Final = {code: conclusion for conclusion, code in EXIT_CODES.items()}


def _post_cited(root: Path, log: str, posted: tuple[str, ...], *, part: str, producer: bool) -> None:
    """The PRODUCER's cited run posts from its own outcomes, beside *log*; nothing re-runs, and nobody else posts."""
    if producer:
        emit(post_cited(root, log, posted, head=head_sha(root), dirt=status_paths(root), part=part))


def _selection(
    root: Path, part: str, asked: tuple[str, ...]
) -> tuple[tuple[str, ...], tuple[str, ...], Sharded | None, str | None]:
    """``(asked, its pytest arguments, the shard, None)`` for *part* -- a slice under a shard (D179) -- or a refusal."""
    try:
        selected = (*part_selection(root, '' if part == cargostep.PART else part), *asked)
        return (asked, *narrowed(root, part, selected, os.environ), None)
    except ValueError as why:
        return asked, asked, None, f'verify: refused -- {why}'


def _stored(root: Path, part: str, key: RunKey, *, producer: bool) -> tuple[Found | None, Client | None]:
    """A *producer*'s dedupe of its full *part* by content key (:mod:`dev_lab.dev.workstationverdict`).

    ``(found, None)``: *found* was CITED on HEAD -- nothing runs. ``(found, client)``: a spot check -- run, then
    compare. ``(None, None)``: no producer of a full part, no hit, or the forge or HEAD unreadable -- run.
    """
    sha, tree = (head_sha(root), head_tree(root)) if producer and part else ('', '')
    if not sha or not tree:
        return None, None
    try:
        client = client_for(root)
    except OSError:
        return None, None
    decision = before_run(root, sha, ContentKey(tree, key.env, part), me=this_machine(), client=client)
    if decision.line:
        emit(decision.line)
    if decision.found is None:
        return None, None
    return decision.found, (None if decision.cited else client)


def _env_refusal(root: Path, part: str, asked: tuple[str, ...], *, targeted: bool) -> str | None:
    """The environment unfit to judge, refused with its sync door.

    A native built from other inputs than the tree's (:mod:`dev_lab.dev.buildidentity`), so neither the run cache
    nor pytest ever judges a stale binary -- unless a targeted run's tests never import it
    (:mod:`dev_lab.dev.nativescope`, which names why), or the runner routes the whole selection to Cargo.
    A part may also require an extra this environment lacks (D78).
    """
    if targeted and not part:
        pytest_args, scripts, crates = native_selection(root, asked)
        if crates and not (pytest_args or scripts):
            return None
    stale = nativescope.gate(root, asked, targeted=targeted)
    try:
        return stale or (depneeds.missing_for_part(root, part) if part else None)
    except ValueError as why:
        return f'verify: refused -- {why}'


def _early(root: Path, refused: str | None, *, producer: bool) -> int | None:
    """The exit code of a run that ends before any step: a refused argv, or a DATA repo's consumer run.

    A repo declaring ``[tool.dev_lab.verify] by`` is judged by its consumers' tests (:mod:`dev_lab.dev.verifiedby`);
    a malformed declaration is routed there too, which names it and answers INCONCLUSIVE.
    """
    if refused is not None:
        emit(refused, err=True)
        return ProducerExit.USAGE
    try:
        consumers = verifiedby.declared(root)
    except verifiedby.VerifyByRefused:
        consumers = None
    return None if consumers == () else verifiedby.main(root, producer=producer)


def _mode_args(parsed: argparse.Namespace) -> tuple[str, ...]:
    """The pytest arguments ``--serial`` / ``--price`` stand for, appended last so they win.

    PRICING IS ALWAYS SERIAL: a duration measured while siblings compete for the box is a fact about the box,
    not the test; and any finite ceiling censors the very duration being priced.
    """
    price = ('--timeout=0', '--durations=0') if parsed.price else ()
    return (*price, *(serial_width() if parsed.serial or parsed.price else ()))


def _retired(argv: list[str]) -> str | None:
    """The refusal of the first retired word in *argv* (:mod:`lab_commons.hpc.retired`), else ``None``."""
    return next(filter(None, (refusal('verify', word) for word in argv)), None)


def run_key(root: Path, pytest_args: tuple[str, ...]) -> RunKey:
    """What makes two verify requests ONE run: the tree address, the env key and the selection."""
    return RunKey(tree=tree_address(root), env=verdict_env(root), selector=' '.join(('verify', *pytest_args)))


def refused_line(exc: Refused, held: list[Holding], wait_s: float) -> str:
    """The ONE terminal line of a run the box refused: its cause and its door (docs-src/dev/refusals.md#verify-refused).

    The door's holder is read off the ledger (*held*, structured), never parsed out of the refusal text.
    """
    named = [h for h in held if h.what in str(exc)]  # the holders the box itself names as blocking, if any
    first = holders_line(named or held, mine='').split(', ')[0] if held else ''
    if not not_admitted(str(exc)):  # not a full queue (a disk floor, a seat): the refusal's own text is its door
        wait = 'clear the cause it names and re-run'
    else:
        wait = f'wait for {first} and re-run' if first else 're-run once the box has room'
    return (
        f'VERIFY REFUSED, will not run: {exc}. Door: {wait}; or shrink the ask -- fewer targets, or fewer workers '
        f'with -n <k> after -- ; --lock-wait "<duration>" sets the {wait_s:.0f} s queue bound.'
    )


def _refused(exc: Refused, *, wait_s: float, offer: str, local: bool) -> tuple[int, list[str]]:
    """A run the box refused: its offer (if any), then :func:`refused_line` LAST, and the REFUSED exit code.

    A *local* (non-producer) refusal is not a block: its line ends with the forge door (D632).
    """
    try:
        held = holdings()
    except OSError, sqlite3.Error:  # an unreadable ledger still refuses, with the door unnamed
        held = []
    if offer:
        emit(offer, err=True)
    line = refused_line(exc, held, wait_s) + (f' {heavybox.forge_door()}' if local else '')
    emit(line, err=True)
    return ProducerExit.REFUSED, [*([offer] if offer else []), line]


def _inconclusive(line: str) -> tuple[int, list[str]]:
    """A run that measured nothing: *line* to stderr, the INCONCLUSIVE exit code, and the line it printed."""
    emit(line, err=True)
    return EXIT_CODES[Conclusion.INCONCLUSIVE], [line]


#: The door out of each failed STEP (a test node's own output is in the log). 2026-11-13: ``failed: hooks-installed``
#: said nothing of why or what to do.
STEP_REMEDIES: Final = {
    HOOKS_STEP: f'no live hook shim in this checkout -- run: {INSTALL_COMMAND}',
    'ruff check .': 'lint findings -- run: ruff check --fix . (then fix what it cannot)',
    'ruff format --check .': 'unformatted files -- run: ruff format .',
    'typos': 'non-US or misspelled words -- run: python -m dev_lab.dev.spelling --write (then fix what it cannot)',
}


def failure_lines(failures: tuple[str, ...], log: Path) -> list[str]:
    """One summary line per failure: a step's remedy, else where its output is (the run's log)."""
    return [
        f'  failed: {failure} -- {STEP_REMEDIES.get(failure) or f"its output: {Path(log).as_posix()}"}'
        for failure in failures
    ]


def _judge(
    root: Path,
    arguments: tuple[str, ...],
    key: RunKey,
    cache: Path,
    *,
    wait_s: float,
    post: Callable[..., str] | None,
    evidence: Evidence | None = None,
) -> tuple[int, list[str]]:
    """The leader's run: judge, stamp, cache, post the parts, and return the exit code with the lines it printed.

    *arguments* is what pytest ran; *post* posts the parts (``None``: not the producer); *evidence* posts the
    author's ``evidence/verify`` on the commit the run is about (``verify --post``, :mod:`evidencestatus`).
    """
    head, start = head_sha(root), status_paths(root)
    try:
        verdict = run_verify(root, arguments, wait_s=wait_s, hooks=post is None, cargo=post is None)
    except MalformedAllowance as exc:
        return _inconclusive(f'verify refuses to run: {exc}')
    except Refused as exc:  # CAPACITY, never a verdict: a producer's claim goes back to claimable (UNREACHABLE)
        code, lines = _refused(exc, wait_s=wait_s, offer=offer_line(root, head, arguments), local=post is None)
        return (unreachable(f'the box is held: {exc}', Owner.SCHEDULING) if post is not None else code), lines
    except UnverifiableLog as exc:
        return _inconclusive(
            f'verify: inconclusive -- the run wrote no usable log ({exc}); fix what emptied it, then re-run.'
        )
    verdict.stamp()
    lines = [verdict.line(), f'verify: {verdict.result.render()}']
    lines += failure_lines(verdict.result.failures, verdict.log.path)
    emit('')
    for line in lines:
        emit(line)
    commit = verdict_commit(head, head_sha(root), start, status_paths(root))
    if run_key(root, ()).tree == key.tree:
        remember(cache, verdict, tree=key.tree, env=key.env, selector=key.selector, commit=commit or '')
    if post is not None:
        emit(post(verdict.log.path, commit, settled=verdict.result.outcome.settled))
    if evidence is not None:
        emit(evidence(verdict, commit))
    return EXIT_CODES[verdict.result.outcome], lines


if __name__ == '__main__':
    raise SystemExit(main())
