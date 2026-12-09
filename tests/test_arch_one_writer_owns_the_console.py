"""ONE WRITER OWNS THE CONSOLE, so one fix can own its encoding.

WHY THIS GUARD EXISTS, MEASURED 2026-09-18 on consumer-b. ``dev_lab.dev.verifysteps._tee`` streamed a
test's U+2713 to a cp1252 stdout -- the Windows DEFAULT whenever nothing overrides it -- and
:func:`lab_commons.log.emit` raised ``UnicodeEncodeError`` out through the verdict runner. The run
then produced AN INCONCLUSIVE WITH NO LOG: the one state that proves nothing and carries no verdict.
A kit defect here does not corrupt one answer, it removes the ability to answer, for whatever test
happened to print a character the console cannot carry.

THE FIX IS IN ``emit`` AND THIS IS WHAT KEEPS IT THERE. Twenty-three other call sites across six
modules wrote to ``sys.stdout``/``sys.stderr`` directly on the day this was written, each of them
one non-cp1252 character away from the same crash, and a fix to one while three siblings keep the
defect is the shape this migration exists to remove. They now go through ``emit``, and this guard is
the ratchet: a module that reaches past it owns an encoding it did not choose, so the kit would
again have several answers to the same question.

WHAT THE SET IS, AND WHY IT IS NAMED. The corpus is every tracked module under ``src/``; the
offenders are reported as a NAMED SET of ``module:line`` sites rather than a count, because a count
cannot say WHICH writer came back and invites being edited when it disagrees.
:mod:`lab_commons.log` itself is the one permitted writer and is named here as data.

BOTH SIDES OF THE FLOOR are bound through :mod:`dev_lab.dev.floors`: the low side so an empty
scan is not read as a clean one, and the high side so the floor cannot be outgrown into a waiver
nothing uses.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _arch_corpus import parse, rel, source_modules

from dev_lab.dev.floors import assert_floor, assert_floor_still_binds

#: The only module allowed to hold a real stream. Every other writer borrows it through ``emit``.
THE_ONE_WRITER = 'src/lab_commons/log.py'

#: The streams whose encoding this library never chooses -- it is the terminal's, or the pipe's.
NOT_OURS = ('stdout', 'stderr')

#: NAMED EXEMPTIONS {module: reason} (user ruling 2026-11-27, #1040): a module that cannot import ``emit`` because
#: it never runs inside the kit. Each carries its reason; :data:`EXEMPTION_CEILING` keeps the set from growing
#: into a waiver -- raising it is a ruling, not an edit.
EXEMPT: dict[str, str] = {
    'src/dev_lab/dev/hpcaccount/archivestream.py': (
        'stdlib-only text streamed to a cluster interpreter, which has no lab_commons to import emit from'
    ),
}
EXEMPTION_CEILING = 1

#: RE-MEASURED 2026-09-19: 117 tracked modules under ``src/``, and BOTH NUMBERS STAY ON RECORD.
#: The row above read "MEASURED 2026-09-18: 88" and the tree held 111 that day -- a stored reading
#: that had already stopped agreeing with its derivation, which is precisely what
#: :mod:`dev_lab.dev.famtests.storedreadings` (landed in this same merge) exists to convict.
#: The floor was not repriced with it, so the headroom absorbed the drift silently until the merge
#: that added six modules pushed the scan 47 clear of a 45 headroom and the arm finally said so.
#:
#: SET BELOW THE MEASUREMENT ON PURPOSE, the same shape as before: a floor refuses an UNREAD tree
#: and is not a second pin on the count, so it carries room for ordinary deletion. THE HEADROOM IS
#: UNCHANGED AT 45, and that is the half worth checking -- raising the floor TIGHTENS what a walk
#: must read, while raising the headroom would widen the waiver, which is the move this guard's own
#: docstring calls giving up the arm to keep it.
#:
#: RE-MEASURED 2026-10-03: 149 tracked modules. ``dev_lab.supervise`` landed that day and
#: carried the population past the 140 this pair allowed, so the arm said so -- which is what it is
#: for. NOTE HOW IT SAID SO LATE: ``source_modules()`` walks TRACKED files, so while the package was
#: untracked this guard could not see twelve new modules and stayed green. The number below is the
#: MEASUREMENT OF THE DAY THE PACKAGE BECAME VISIBLE, not of the day it was written. A projection
#: was deliberately not written here first; a stored reading that has stopped agreeing with its
#: derivation is the failure this file's own row above describes.
#:
#: THE FLOOR MOVED; THE HEADROOM DID NOT. 95 -> 119, the same ~80% both earlier readings used, and
#: still 45 of room above it. Raising the headroom instead would widen the waiver, which is the move
#: this guard's docstring calls giving up the arm to keep it.
#:
#: RE-MEASURED 2026-10-08: the scan read 203 once ``lab_commons.hpc`` (and ``width``) became tracked,
#: eight past the 195 this pair allowed. The new modules write through ``emit`` like every other;
#: the floor is re-taken at the same ~80% and THE HEADROOM STAYS AT 45. 150 -> 160.
#: Re-taken 2026-10-12 at 258: forge-schedule's split modules, artifacts/artifactstores, forgeship, selection.
#: Re-taken 2026-10-12 at 267 (serve-task, serve-lock, forge-produce, forge-provides, a retired hook): 220 -> 227.
#: Re-taken 2026-10-13 at 273 (six modules since): 227 -> 232.
#: Re-taken 2026-10-13 at 278-279 (compute.probe and two lease modules, merged): 232 -> 237.
#: Re-taken 2026-10-13 at 288 (admission, forgeorigin, forgetake, a lease module; retention, diskusage): 237 -> 247.
#: Re-taken 2026-10-14 at 293 (box: __init__, demand, ledger): 247 -> 253.
#: Re-taken 2026-10-14 at 299 (box: run, _win, _linux, __main__ and the two before): 253 -> 259.
#: Re-taken 2026-10-16 at 306 (the locks, presence and durable lanes): 259 -> 266, the same 40 under.
#: Re-taken 2026-10-17 at 313 (compute: unit, graph, store, execute; forgeunit): 266 -> 273, the same 40 under.
#: Re-taken 2026-10-17 at 320 (hpc allocate, forge records, serve prune/tick, session cap, paging): 273 -> 280.
#: Re-taken 2026-10-17 at 327 (outcomes, the forge run state and deploy account splits): 280 -> 287, the same 40 under.
#: Re-taken 2026-10-18 at 333 (hpc.testcells; dev.test_outcomes replaces dev.outcomes): 287 -> 293, the same 40 under.
#: Re-taken 2026-10-19 at 340 (dev.unit_slices; box._store, dev._forgesource split): 293 -> 300, same 40 under.
#: Re-taken 2026-10-20 at 347 (hpc gather/sacct, dev breakglass/lockwait, the retired compute half): 300 -> 307.
#: Re-taken 2026-10-21 at 354 (dev forgeautosync, labsession, pradmit, _rule_rows_pr_flow): 307 -> 314.
#: Re-taken 2026-10-21 at 353 (dev._rule_rows_branches, famtests restatedrules/sizesplits): 307 -> 313.
#: Re-taken 2026-10-22 at 360 (the two above merged): 314 -> 320.
#: Re-taken 2026-10-22 at 362 (pr/no-ephemeral-refs merged: dev.ephemeralrefs, dev._rule_rows_citations): 320 -> 322.
#: Re-taken 2026-10-22 at 240 when the split left lab-commons' trees behind: 322 -> 200.
#: RE-MEASURED 2026-11-05: 402 modules (the judge, upgrade, mirrors and accounts modules of #99); headroom unchanged.
#: RE-MEASURED 2026-11-27 at 819 (the kit doubled since 11-05: hpcaccount, famtests, the split modules), so 370 no
#: longer bound; re-taken the same 40 under: 370 -> 779, headroom unchanged.
MODULE_FLOOR = 779
MODULE_HEADROOM = 45


def _writes_a_stream(node: ast.AST) -> bool:
    """``sys.stdout.write(...)`` / ``sys.stderr.write(...)`` -- the shape, not a spelling."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != 'write':
        return False
    owner = node.func.value
    return isinstance(owner, ast.Attribute) and owner.attr in NOT_OURS


def _is_print(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'print'


def _name(path: Path) -> str:
    """The repo-relative spelling every refusal uses; a planted file outside the tree keeps its own."""
    try:
        return rel(path)
    except ValueError:
        return path.name


def refused_exemptions(exempt: dict[str, str], *, ceiling: int = EXEMPTION_CEILING) -> tuple[str, ...]:
    """Why *exempt* is refused: an entry with no reason, or more entries than *ceiling*."""
    out = [f'{name}: an exemption names its reason' for name, why in sorted(exempt.items()) if not why.strip()]
    if len(exempt) > ceiling:
        out.append(f'{len(exempt)} exemptions exceed the ceiling of {ceiling}: {", ".join(sorted(exempt))}')
    return tuple(out)


def unowned_console_writes(paths: tuple[Path, ...], *, exempt: dict[str, str] = EXEMPT) -> tuple[str, ...]:
    """Every site outside :data:`THE_ONE_WRITER` and *exempt* that writes text to a stream it did not open."""
    out: list[str] = []
    for path in paths:
        name = _name(path)
        if name == THE_ONE_WRITER or name in exempt:
            continue
        out.extend(
            f'{name}:{node.lineno}'
            for node in ast.walk(parse(path))
            if isinstance(node, ast.expr) and (_writes_a_stream(node) or _is_print(node))
        )
    return tuple(sorted(out))


def test_every_console_write_in_the_kit_goes_through_emit() -> None:
    """THE CHECK, over this repo's own source tree."""
    modules = source_modules()
    assert_floor(len(modules), floor=MODULE_FLOOR, what='console-writer')
    assert_floor_still_binds(len(modules), floor=MODULE_FLOOR, headroom=MODULE_HEADROOM, what='console-writer')
    assert refused_exemptions(EXEMPT) == ()
    sites = unowned_console_writes(modules)
    assert sites == (), (
        'these sites write text to a stream whose encoding the kit did not choose, so each of them '
        'can raise UnicodeEncodeError and take the run down with no verdict and no log. Route them '
        'through lab_commons.log.emit:\n  ' + '\n  '.join(sites)
    )


def test_a_planted_raw_stream_write_is_refused(tmp_path: Path) -> None:
    """THE PLANTED CONTROL -- the real scanner, over a module that reaches past ``emit``."""
    offender = tmp_path / 'loud.py'
    offender.write_text('import sys\n\n\ndef shout() -> None:\n    sys.stdout.write("hi\\n")\n', encoding='utf-8')
    clean = tmp_path / 'quiet.py'
    clean.write_text('from lab_commons.log import emit\n\n\ndef shout() -> None:\n    emit("hi")\n', encoding='utf-8')

    assert unowned_console_writes((clean,)) == ()
    found = unowned_console_writes((offender,))
    assert len(found) == 1
    assert found[0].endswith(':5')


def test_planted_control_without_its_exemption_the_cluster_stream_is_named() -> None:
    """The exemption is what passes ``archivestream``; the scan itself still sees its write."""
    stream = next(path for path in source_modules() if _name(path) == 'src/dev_lab/dev/hpcaccount/archivestream.py')
    assert unowned_console_writes((stream,)) == ()
    assert 'src/dev_lab/dev/hpcaccount/archivestream.py:100' in unowned_console_writes((stream,), exempt={})


def test_planted_control_an_exemption_without_a_reason_or_over_the_ceiling_is_refused() -> None:
    assert refused_exemptions({'src/a.py': '  '}) == ('src/a.py: an exemption names its reason',)
    over = {**EXEMPT, 'src/b.py': 'a second reason'}
    assert len(refused_exemptions(over)) == 1
    assert 'exceed the ceiling of 1' in refused_exemptions(over)[0]
