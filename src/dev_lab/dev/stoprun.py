"""STOP ONE OWN RUN: ``python -m dev_lab.dev.stoprun --pid PID [--lane WORKTREE] | --lane [WORKTREE]``.

A LANE'S OWN PROCESSES ARE ITS RUNS (2026-12-03): a ``cargo test`` binary under ``<lane>/target`` carries no
signature; a process whose executable or cwd lies in the lane or a cargo target dir it declares is the lane's run
(:mod:`dev_lab.dev.lanerun`). ``--lane`` stops every one, children first, naming each it could not stop and why.
``--pid N --lane WORKTREE`` adopts one run of a NAMED worktree outside the caller's checkout: the pid is judged
against that worktree (its lane predicate and its ownership) instead of the caller's.

Generalized 2026-10-04 from a consumer's process-tree killer (its ``--pid`` mode) (AUTO-MODE-RUNS-THE-DOORS):
an agent stopping its OWN superseded run was refused as a raw ``taskkill /T /F``. The door replaces the
raw kill with a checked one: the NORMAL path REFUSES unless the pid's command line is a run it can identify
(:data:`RUN_SIGNATURES` -- the family verify, a gate runner, pytest, a ``forge serve`` -- plus any the repo
declares), and then stops that pid's subtree only, children first, never an ancestor or a sibling. Local only.

An explicitly user-approved, otherwise unrecognized controller has a separate identity mode:
``--approved-created STAMP --approved-command-sha256 HASH --approved-user-words WORDS``. All three are
mandatory. It stops the verified actual controller FIRST so its child cannot cause the next file to launch.
The bounded original subtree is rechecked before each stop; uncertainty reports partial completion. This is
neither inferred session ownership nor atomic process control; see ``docs-src/dev/auto-doors.md``.

AN ORPHANED WORKER IS PROVEN, NOT RECOGNIZED (2026-10-23). A child that outlives the run that started it is
unreachable by any signature: the root that identified it is gone. A multiprocessing worker names the process
it exists to serve (``spawn_main(parent_pid=N)``), so it is an orphan exactly when N is absent, or N was created
after the worker (the pid was reused). :func:`orphaned_worker` reads that from the table; a worker whose parent
lives is somebody's running pool and stays refused. A widened signature would trust the command line's shape
instead of this fact, so none is offered.

A ``forge serve`` IS STOPPED SO ITS CLAIM IS RELEASED: its producers are noted as stopped on purpose
(:func:`dev_lab.dev.servelock.note_stopped`) and stopped first, then the serve itself is given
:data:`SERVE_GRACE_S` to release the claim as ``error: stopped`` and exit before it is killed too.

A repo adds its own signatures as DATA, in ONE place -- its ``pyproject.toml`` (the repo of the cwd,
or ``--repo``)::

    [tool.dev_lab.stoprun]
    signatures = ["jcwrap"]   # regexes searched in the pid's own command line, like the built-ins

A declaration that is not a list of valid regex strings raises :class:`SignaturesNotDeclared`.

AN ORPHAN IS STOPPABLE TOO, BY THREE CONDITIONS THAT MUST ALL HOLD (added 2026-10-21: two orphaned JMAG
Designers, a node-side ``JobSystem.exe -s`` and a leftover ``scratch/`` shell watcher matched no run
signature, RAW-PROCESS-KILL forbade ``taskkill``, and the memory they held kept a box from admitting a solve):

* its PARENT IS GONE -- the ppid is absent, is init (POSIX reparents an orphan to pid 1), or is a younger
  process wearing the recycled number;
* NO BOX CLAIM is held by it or a descendant (:func:`lab_commons.box.ledger.holdings`; a Designer a claim
  was handed over to is that claim's, and is released through its own door). An unreadable ledger refuses;
* its command line is a DECLARED vendor tool, a ``scratch/`` script or a multiprocessing spawn/forkserver
  worker (:data:`BUILTIN_ORPHANS`)::

      [tool.dev_lab.stoprun]
      orphans = ["designer.exe.* --process-link", "JobSystem.exe -s "]

A ROOT'S ORPHANS ARE FOUND BY ITS PID (dev-lab #1222). ``timeout`` kills only its child: an agent's background
root died at its bound and the runs it forked lived on for hours, while the pid the agent recorded was recycled.
``--pid`` naming a DEAD root, or one whose number now names a younger process that is no run, stops the children
the old root left behind (:func:`orphans_of`, by creation time), each only when it is the caller's checkout's run.

A refusal names the condition that failed -- a live parent is named, so the run it belongs to is stopped instead.
A REFUSAL IS NEVER BARE (2026-11-13: an agent got "no signature" and nothing to act on): it says WHAT the pid is
(its command line), WHO started it (its parent), whether it descends from this session (:func:`whose`), and the
exit -- ask the user, or declare the run's command line as a signature when it is a run of this repo.
``--dry-run`` names the signature that matched.

A RUN IS STOPPED ONLY BY ITS OWN CHECKOUT (2026-11-26). Two repos each held a worktree of the same name; an agent
in one stopped the other's pytest, because the run was identified by its signature and its worktree NAME. A run
matched by signature is now owned by the checkout its cwd sits in (:func:`dev_lab.dev.gitdirs.checkout_of`), compared
by RESOLVED PATH (:func:`dev_lab.dev.gitdirs.same_owner`) with the caller's (``--repo`` or the cwd's). Another
checkout's run, or one whose owner cannot be read, is refused naming the owner and the door: ask the user.

No new dependency: the process table is :func:`lab_commons.census.processes` (Win32 calls on Windows,
``/proc`` on Linux, ``ps -ww`` on macOS) -- the one census :mod:`dev_lab.dev.liverun` reads too;
:func:`stop` takes the table as an argument so a test can plant one.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import signal
import sqlite3
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.box.ledger import holdings
from lab_commons.liveness import creation_stamp
from lab_commons.log import emit
from lab_commons.proc import pid_alive

from dev_lab.dev._reap_rows import ORPHANS as REAP_ROWS
from dev_lab.dev.checkout import git_out
from dev_lab.dev.gitdirs import checkout_of, run_owner, same_owner
from dev_lab.dev.lanerun import lane_roots, lane_run, stop_lane
from dev_lab.dev.proctable import INIT, Proc, process_cwds, process_table, subtree, unstoppable, whose
from dev_lab.dev.reap import DOOR as REAP_DOOR
from dev_lab.dev.servelock import note_stopped
from dev_lab.dev.stopapproved import ApprovedRun, stop_approved
from dev_lab.dev.stopsignatures import (
    BUILTIN_ORPHANS,
    SERVE,
    TABLE,
    declared_orphans,
    declared_signatures,
    orphan_role,
    why_stoppable,
)
from dev_lab.dev.venvpointer import current

__all__ = [
    'SERVE_GRACE_S',
    'main',
    'names_checkout',
    'orphans_of',
    'owner_refusal',
    'repo_root',
    'stop',
    'stop_subtree',
]

#: How long a serve whose producers were stopped may take to release its claim and exit, in seconds.
SERVE_GRACE_S: Final = 60.0


def repo_root(start: Path) -> Path:
    """The git top level containing *start*, else *start* itself."""
    top = git_out(start, 'rev-parse', '--show-toplevel')
    return Path(top.strip()) if top and top.strip() else start


def _claimed() -> set[int]:
    """The pids holding a claim in this machine's box ledger now."""
    return {held.pid for held in holdings()}


def _orphan_refusal(
    pid: int,
    table: Mapping[int, Proc],
    orphans: tuple[str, ...],
    claimed: Callable[[], set[int]],
    born: Callable[[int], int | None],
) -> str | None:
    """Why *pid* is NOT a stoppable orphan, or ``None`` when it is (the module docstring's three conditions)."""
    cmdline = table[pid][1]
    if not orphan_role(cmdline, orphans) and not any(row.pattern.search(cmdline) for row in REAP_ROWS):
        builtin = ', '.join(repr(sig.pattern) for sig in BUILTIN_ORPHANS)
        return f'no orphan signature either (built-in {builtin} or {TABLE} orphans)'
    ppid = table[pid][0]
    if ppid > INIT and ppid in table:  # POSIX reparents an orphan to init: its parent is gone
        parent, child = born(ppid), born(pid)
        if parent is None or child is None or parent <= child:
            return f'its parent {ppid} is alive ({table[ppid][1][:120]!r}) -- stop that run instead'
    try:
        held = claimed() & set(subtree(table, pid))
    except (OSError, sqlite3.Error) as exc:
        return f'the box ledger could not be read, so a claim cannot be ruled out: {exc}'
    if held:
        return f'{sorted(held)} holds a box claim -- release it through the door that took it'
    return None


#: The exit every refusal ends with: the two ways forward, never a bare "refused".
EXIT: Final = (
    f'exit: a leaked family process or an idle session tree is stopped by the reap door, {REAP_DOOR}; else '
    'ask the user to stop it, or -- when it is a run of this repo -- declare its command line as a regex in '
    '`{table} signatures = [...]` of {manifest}'
)


def _refusal(table: Mapping[int, Proc], pid: int, why: str, me: int, manifest: str) -> list[str]:
    """The refusal of *pid*: what it is, who started it, whose it is, and the exit."""
    ppid = table[pid][0]
    parent = f'{ppid} {table[ppid][1][:120]!r}' if ppid in table else f'{ppid} (gone)'
    return [
        f'refused: {pid} matches no run signature (built-in or {TABLE}) and {why}',
        f'what: {table[pid][1][:200]!r}',
        f'parent: {parent}',
        f'whose: {whose(table, pid, me)}',
        EXIT.format(table=TABLE, manifest=manifest),
    ]


def owner_refusal(pid: int, table: Mapping[int, Proc], cwds: Mapping[int, str | None], checkout: Path) -> list[str]:
    """Why *pid* is not *checkout*'s run to stop (its owner is another checkout, or unreadable); empty when it is."""
    cwd = cwds.get(pid)
    owner = checkout_of(Path(cwd)) if cwd else None
    if owner is not None and same_owner(owner, checkout):
        return []
    if names_checkout(table[pid][1], checkout):
        return []
    named = run_owner(owner) if owner is not None else f'unknown (cwd {cwd!r} is in no checkout)'
    return [
        (
            f'refused: {pid} is not a run of {run_owner(checkout)} -- its owner is {named}, and its command line '
            f'names neither that checkout nor its interpreter ({current(checkout)})'
        ),
        f'what: {table[pid][1][:200]!r}',
        (
            f'exit: a run of a worktree you own: stoprun --pid {pid} --lane <that worktree> (the one its command '
            f'line names); a leaked family process: {REAP_DOOR}; else ask the user to stop it -- a run of another '
            f'checkout is never stopped from here'
        ),
    ]


def _folded(text: str) -> str:
    return text.replace('\\', '/').rstrip('/').casefold()


def names_checkout(cmdline: str, checkout: Path) -> bool:
    """*cmdline* runs *checkout*'s own interpreter or names the checkout's path: a run of it wherever its cwd is.

    MEASURED (2026-12-05): a verify run's cwd is the temp dir, so its cwd named no checkout and ``--lane`` refused it.
    """
    line = _folded(cmdline)
    return any(_folded(str(place)) in line for place in (checkout, current(checkout)))


def _kill(pid: int) -> None:
    if os.name == 'nt':
        _door.run(
            [shutil.which('taskkill') or 'taskkill', '/PID', str(pid), '/F'],
            capture_output=True,
            check=False,
            timeout=60,
        )
        return
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)


def _gone(pid: int, seconds: float) -> bool:
    """Whether *pid* exits within *seconds*."""
    deadline = time.monotonic() + seconds
    while pid_alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.5)
    return True


def stop(
    pid: int,
    table: Mapping[int, Proc],
    *,
    dry_run: bool,
    kill: Callable[[int], None] = _kill,
    signatures: tuple[str, ...] = (),
    gone: Callable[[int, float], bool] = _gone,
    notes: Path | None = None,
    orphans: tuple[str, ...] = (),
    claimed: Callable[[], set[int]] = _claimed,
    born: Callable[[int], int | None] = creation_stamp,
    me: int | None = None,
    manifest: str = 'the repo`s pyproject.toml',
    approved: ApprovedRun | None = None,
    fresh: Callable[[], Mapping[int, Proc]] = process_table,
    checkout: Path | None = None,
    cwds: Mapping[int, str | None] | None = None,
) -> tuple[int, list[str]]:
    """Stop *pid*'s subtree if it is an identifiable run, a lane run or a stoppable orphan. 3 when refused.

    With *checkout*, a run matched by signature must be that checkout's (its cwd per *cwds*), else it is refused,
    and an unsigned process whose executable or cwd lies in the checkout's lane roots
    (:func:`dev_lab.dev.lanerun.lane_roots`) is its run -- a ``cargo test`` binary under ``target/``.
    """

    def stop_orphans(left: list[int], why: str) -> tuple[int, list[str]]:
        return _stop_orphans(
            left, table, why, dry_run=dry_run, kill=kill, gone=gone, born=born, checkout=checkout, cwds=cwds
        )

    if never := unstoppable(pid, table):
        left = [] if pid in table else orphans_of(pid, table, born)
        return stop_orphans(left, f'{pid} is dead') if left else (3, [f'refused: {never}'])
    if approved is not None:
        return stop_approved(
            pid,
            table,
            approved,
            dry_run=dry_run,
            born=born,
            fresh=fresh,
            kill=kill,
            gone=gone,
            signatures=signatures,
            orphans=orphans,
        )
    matched = why_stoppable(table, pid, signatures, born)
    if matched is None and checkout and (lane := lane_run(pid, table, cwds or {}, lane_roots(checkout))):
        lines = [f'a run of this lane: {lane}']
    elif matched is None:
        if why := _orphan_refusal(pid, table, orphans, claimed, born):
            if left := orphans_of(pid, table, born):
                why_left = f'{pid} is a recycled pid (now {table[pid][1][:80]!r})'
                return stop_orphans(left, why_left)
            return 3, _refusal(table, pid, why, os.getpid() if me is None else me, manifest)
        lines = [f'an orphan: its parent is gone and it holds no box claim: {table[pid][1][:120]!r}']
    else:
        if checkout is not None and (foreign := owner_refusal(pid, table, cwds or {}, checkout)):
            return 3, foreign
        lines = [f'matched signature {matched!r}']
    return stop_subtree(pid, table, matched, lines, dry_run=dry_run, kill=kill, gone=gone, notes=notes, born=born)


def orphans_of(pid: int, table: Mapping[int, Proc], born: Callable[[int], int | None] = creation_stamp) -> list[int]:
    """The children a DEAD or RECYCLED *pid* left behind, by creation time: the agent's record names only the root.

    Windows never clears a child's recorded parent, so a root killed alone (``timeout`` signals only its child)
    still names its orphans. When *pid* is gone every child naming it is one; when the number now names a younger
    process, only the children born BEFORE that process are the old root's -- a younger child is the new one's, and
    a stamp that cannot be read proves nothing, so it is not taken (POSIX hands an orphan to init instead).
    """
    kids = [child for child, (ppid, *_) in table.items() if ppid == pid and child != pid]
    if pid not in table:
        return kids
    now = born(pid)
    return [kid for kid in kids if now is not None and (stamp := born(kid)) is not None and stamp < now]


def _stop_orphans(
    left: list[int],
    table: Mapping[int, Proc],
    why: str,
    *,
    dry_run: bool,
    kill: Callable[[int], None],
    gone: Callable[[int, float], bool],
    born: Callable[[int], int | None],
    checkout: Path | None,
    cwds: Mapping[int, str | None] | None,
) -> tuple[int, list[str]]:
    """Stop each orphan in *left* (a dead root's children) with its subtree, when it is the caller checkout's run."""
    lines = [f'{why}: {len(left)} orphan(s) it left behind, found by creation time']
    refused = False
    for orphan in left:
        if never := unstoppable(orphan, table):  # an orphan above this session is its desktop, never a leak
            lines.append(f'refused: {never}')
            refused = True
            continue
        if checkout is not None and (foreign := owner_refusal(orphan, table, cwds or {}, checkout)):
            lines += foreign
            refused = True
            continue
        lines += stop_subtree(orphan, table, None, [], dry_run=dry_run, kill=kill, gone=gone, born=born)[1]
    return (3 if refused else 0), lines


def stop_subtree(
    pid: int,
    table: Mapping[int, Proc],
    matched: str | None,
    lines: list[str],
    *,
    dry_run: bool,
    kill: Callable[[int], None] = _kill,
    gone: Callable[[int, float], bool] = _gone,
    notes: Path | None = None,
    born: Callable[[int], int | None] = creation_stamp,
) -> tuple[int, list[str]]:
    """Stop *pid*'s subtree children first, a member whose pid was recycled skipped; a serve gets its grace.

    The ONE tree-kill path: the identified-run and orphan modes reach it after :func:`stop` judged *pid*, and
    :mod:`dev_lab.dev.shellreaper` after its own judgment (an agent shell past its bound, no seat, no spare).
    """
    serve = matched == SERVE.pattern
    # Each member's creation stamp as the snapshot saw it: a pid recycled during the serve grace is not ours.
    stamps = {member: born(member) for member in subtree(table, pid)} if not dry_run else {}
    if serve and not dry_run:
        for child in (p for p, (ppid, *_) in table.items() if ppid == pid and p != pid):
            note_stopped(child, root=notes)
    for member in subtree(table, pid):
        if serve and member == pid and not dry_run and gone(pid, SERVE_GRACE_S):
            lines.append(f'serve {pid} released its claim and exited')
            continue
        if not dry_run and born(member) != stamps[member]:
            lines.append(f'skipped {member}: its pid now names another process (creation stamp moved)')
            continue
        lines.append(f'{"would stop" if dry_run else "stopped"} {member}  {table[member][1][:120]}')
        if not dry_run:
            kill(member)
    return 0, lines


def main(argv: list[str] | None = None) -> int:
    """Stop one identifiable run, or one orphan, and its subtree. Exit 3 when refused."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.stoprun', description=main.__doc__)
    parser.add_argument('--pid', type=int)
    parser.add_argument(
        '--lane', nargs='?', const=True, default=None, type=Path, metavar='WORKTREE',
        help='alone: stop every run whose executable or cwd is in the lane (default: the caller checkout); '
        'with --pid: that pid is judged as a run of WORKTREE instead of the caller checkout',
    )  # fmt: skip
    parser.add_argument('--repo', type=Path, default=None, help='repo whose pyproject declares signatures')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument(
        '--approved-created', type=int, help='creation stamp of the explicitly user-approved controller'
    )
    parser.add_argument('--approved-command-sha256', help='SHA256 of its complete command line, without normalization')
    parser.add_argument('--approved-user-words', help='the actual explicit user authorization; not inferred ownership')
    args = parser.parse_args(argv)
    if args.pid is None and args.lane is None:
        parser.error('one of --pid or --lane is required')
    facts = (args.approved_created, args.approved_command_sha256, args.approved_user_words)
    approved = None
    if any(fact is not None for fact in facts):
        if any(fact is None for fact in facts):
            parser.error('approved-created, approved-command-sha256 and approved-user-words must be supplied together')
        try:
            approved = ApprovedRun(*facts)
        except ValueError as exc:
            parser.error(str(exc))
    root = args.repo or repo_root(Path.cwd())
    lane = args.lane.resolve() if isinstance(args.lane, Path) else root
    if args.pid is None:
        code, lines = stop_lane(
            process_table(), process_cwds(), lane_roots(lane), dry_run=args.dry_run, kill=_kill, gone=_gone
        )
    else:
        code, lines = _stop_pid(args.pid, root, lane, approved, dry_run=args.dry_run)
    for line in lines:
        emit(f'[stoprun] {line}', err=bool(code))
    return code


def _stop_pid(
    pid: int, root: Path, lane: Path, approved: ApprovedRun | None, *, dry_run: bool
) -> tuple[int, list[str]]:
    """:func:`stop` on the live table, with *root*'s declarations, judged as a run of *lane* (its checkout)."""
    return stop(
        pid,
        process_table(),
        dry_run=dry_run,
        signatures=declared_signatures(root),
        orphans=declared_orphans(root),
        manifest=str(root / 'pyproject.toml'),
        approved=approved,
        checkout=lane,
        cwds=process_cwds(),
    )


if __name__ == '__main__':
    sys.exit(main())
