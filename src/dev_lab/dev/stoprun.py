"""STOP ONE OWN RUN: ``python -m dev_lab.dev.stoprun --pid PID [--repo PATH] [--dry-run]``.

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

AN ORPHAN OF THIS CHECKOUT (2026-11-28, forge comment 44829 on v1 #1): TaskStop killed the shell above a
``sh mutate2.sh`` tree (sh -> rustup -> cargo -> a growing test exe); it matched no signature and no orphan role, and
RAW-PROCESS-KILL left no door. The third condition is also met by an orphan of the caller's checkout (``--repo`` or the
cwd's) that is THIS SESSION'S: its root works in the checkout's ``output/`` or ``scratch/``, its environment names this
session, and no live holder could own it -- :mod:`dev_lab.dev.stoporphan` states why each is needed (place alone is
not ownership: every worktree's output resolves to the main checkout's ``output/``). An orphan is stopped ROOT FIRST,
then its descendants, then any child born after the snapshot (:func:`~dev_lab.dev.stoporphan.stop_root_first`): a loop
root stopped last starts its next child meanwhile. A refusal names EVERY condition that failed, and an orphan's
refusal ends with its own exit -- a signature cannot reach a process whose run is gone.

ONE SNAPSHOT PER DECISION (#1128 review): :func:`main` reads :func:`dev_lab.dev.proctable.snapshot` once -- table,
cwds, executables and creation stamps -- and refuses a decision touching a pid that moved while it was read; the stamps
it was judged on are the ones every kill is checked against, and an orphan's root is re-read right before the first.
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
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.box.ledger import holdings
from lab_commons.liveness import CreationClock, creation_stamp
from lab_commons.log import emit
from lab_commons.proc import pid_alive

from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgeintent import journaled
from dev_lab.dev.gitdirs import checkout_of, run_owner, same_owner
from dev_lab.dev.harness import Session, session
from dev_lab.dev.procenv import IDENTITY_KEYS, process_identity
from dev_lab.dev.proctable import Proc, Snapshot, process_table, snapshot, subtree, unstoppable, whose
from dev_lab.dev.servelock import note_stopped
from dev_lab.dev.stopapproved import ApprovedRun, stop_approved
from dev_lab.dev.stoporphan import Holder, Verdict, changed, judge, regenerable_place, stop_root_first
from dev_lab.dev.stopsignatures import SERVE, TABLE, declared_orphans, declared_signatures, why_stoppable

__all__ = ['SERVE_GRACE_S', 'main', 'owner_refusal', 'repo_root', 'stop', 'stop_subtree']

#: How long a serve whose producers were stopped may take to release its claim and exit, in seconds.
SERVE_GRACE_S: Final = 60.0


def repo_root(start: Path) -> Path:
    """The git top level containing *start*, else *start* itself."""
    top = git_out(start, 'rev-parse', '--show-toplevel')
    return Path(top.strip()) if top and top.strip() else start


def _claimed() -> set[int]:
    """The pids holding a claim in this machine's box ledger now."""
    return {held.pid for held in holdings()}


def _live_holders(root: Path) -> list[Holder]:
    """Every live holder on this box: a ledger claim's pid, and a journaled forge run's producer."""
    found = {held.pid: Holder(held.pid, held.what) for held in holdings() if pid_alive(held.pid)}
    for run in journaled(root):
        if run.pid and pid_alive(run.pid):
            found.setdefault(run.pid, Holder(run.pid, f'forge run {run.context} on {run.sha[:12]}'))
    return list(found.values())


#: The exit a refused RUN ends with: the two ways forward, never a bare "refused".
EXIT: Final = (
    'exit: ask the user to stop it, or -- when it is a run of this repo -- declare its command line as a regex in '
    '`{table} signatures = [...]` of {manifest}'
)
#: The exit a refused ORPHAN ends with: a signature cannot reach a process whose run is gone.
ORPHAN_EXIT: Final = (
    'exit: an orphan is stopped from the session that started it (its environment names that session), with '
    '--repo <the checkout it works in>; otherwise ask the user to stop it'
)


def _refusal(table: Mapping[int, Proc], pid: int, failed: Sequence[str], me: int, manifest: str) -> list[str]:
    """The refusal of *pid*: what it is, who started it, whose it is, and its exit (an orphan's: its parent is gone)."""
    ppid = table[pid][0]
    parent = f'{ppid} {table[ppid][1][:120]!r}' if ppid in table else f'{ppid} (gone)'
    orphan = not any(why.startswith('its parent ') for why in failed)
    return [
        f'refused: {pid} matches no run signature (built-in or {TABLE}) and {"; and ".join(failed)}',
        f'what: {table[pid][1][:200]!r}',
        f'parent: {parent}',
        f'whose: {whose(table, pid, me)}',
        ORPHAN_EXIT if orphan else EXIT.format(table=TABLE, manifest=manifest),
    ]


def owner_refusal(
    pid: int,
    table: Mapping[int, Proc],
    cwds: Mapping[int, str | None],
    checkout: Path,
    executables: Mapping[int, str | None] | None = None,
) -> list[str]:
    """Why *pid* is not *checkout*'s run to stop (its owner is another checkout, or unreadable); empty when it is.

    The owner is the checkout its cwd is in. A cwd in NO checkout (a Windows venv launcher's reads as the temp
    directory, measured 2026-11-28; WS5's own verify was refused for it) defers to the checkout its EXECUTABLE is
    under -- the run's own venv interpreter. An executable in a shared or global location names no checkout: refused.
    """
    cwd, executable = cwds.get(pid), (executables or {}).get(pid)
    owner = checkout_of(Path(cwd)) if cwd else None
    if owner is None and executable:
        owner = checkout_of(Path(executable))
    if owner is not None and same_owner(owner, checkout):
        return []
    named = (
        run_owner(owner)
        if owner is not None
        else f'unknown (cwd {cwd!r} and executable {executable!r} are in no checkout)'
    )
    return [
        f'refused: {pid} is not a run of this checkout -- its owner is {named}, the caller is {run_owner(checkout)}',
        f'what: {table[pid][1][:200]!r}',
        'exit: ask the user to stop it; a run of another checkout is never stopped from here',
    ]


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
    born: CreationClock = creation_stamp,
    me: int | None = None,
    manifest: str = 'the repo`s pyproject.toml',
    approved: ApprovedRun | None = None,
    fresh: Callable[[], Mapping[int, Proc]] = process_table,
    checkout: Path | None = None,
    cwds: Mapping[int, str | None] | None = None,
    executables: Mapping[int, str | None] | None = None,
    stamps: Mapping[int, int | None] | None = None,
    moved: frozenset[int] = frozenset(),
    mine: Session | None = None,
    identity_of: Callable[[int], Mapping[str, str] | None] = process_identity,
    holders: Callable[[], Sequence[Holder]] | None = None,
    refresh: Callable[[], Snapshot] | None = None,
) -> tuple[int, list[str]]:
    """Stop *pid*'s subtree if it is an identifiable run or a stoppable orphan. ``(exit code, lines)``; 3 refused.

    The decision rests on ONE snapshot: *table*, *cwds*, *executables* and the creation *stamps* pinned with them
    (default: read now through *born*), *moved* naming the pids it could not hold still. With *checkout*, a run
    matched by signature must be that checkout's, and an orphan may be its (:mod:`dev_lab.dev.stoporphan`) when its
    environment names this session (*mine*, read through *identity_of*) and no live holder (*holders*) could own it.
    """
    if never := unstoppable(pid, table):
        return 3, [f'refused: {never}']
    if approved is not None:
        return stop_approved(
            pid, table, approved, dry_run=dry_run, born=born, fresh=fresh, kill=kill, gone=gone,
            signatures=signatures, orphans=orphans,
        )  # fmt: skip
    clock = _pinned(born, stamps)
    members = subtree(table, pid, clock)
    if unstable := moved & {pid, table[pid][0], *members}:
        return 3, [f'refused: the process table moved under {sorted(unstable)} while it was read -- run it again']
    matched = why_stoppable(table, pid, signatures, clock)
    if matched is not None:
        if checkout is not None and (foreign := owner_refusal(pid, table, cwds or {}, checkout, executables)):
            return 3, foreign
        lines = [f'matched signature {matched!r}']
        return stop_subtree(
            pid, table, matched, lines, dry_run=dry_run, kill=kill, gone=gone, notes=notes, born=born, clock=clock
        )
    place = None
    if checkout is not None:
        place = regenerable_place(checkout, (cwds or {}).get(pid), (executables or {}).get(pid))
    verdict = judge(
        pid, table, orphans=orphans, born=clock, claimed=claimed, place=place,
        mine=session(IDENTITY_KEYS) if mine is None else mine, identity_of=identity_of,
        holders=holders or (lambda: _live_holders(checkout or Path.cwd())),
    )  # fmt: skip
    return _stop_orphan(
        pid, table, verdict, members, dry_run=dry_run, kill=kill, gone=gone, born=born, clock=clock,
        refresh=refresh or (lambda: snapshot(born)), checkout=checkout, refused=lambda: _refusal(
            table, pid, verdict.failed, os.getpid() if me is None else me, manifest
        ),
    )  # fmt: skip


def _stop_orphan(
    pid: int,
    table: Mapping[int, Proc],
    verdict: Verdict,
    members: Sequence[int],
    *,
    dry_run: bool,
    kill: Callable[[int], None],
    gone: Callable[[int, float], bool],
    born: CreationClock,
    clock: CreationClock,
    refresh: Callable[[], Snapshot],
    checkout: Path | None,
    refused: Callable[[], list[str]],
) -> tuple[int, list[str]]:
    """Act on an orphan's *verdict*: refuse, list a dry run, or re-read the root right before the first kill, then stop.

    The re-read checks its row and creation stamp and, when it was admitted by place, that it still sits there.
    """
    if verdict.admitted is None:
        return 3, refused()
    lines = [verdict.admitted]
    if dry_run:
        return 0, [*lines, *(f'would stop {one}  {table[one][1][:120]}' for one in reversed(members))]
    where = checkout if verdict.by_place else None
    if why := changed(pid, table, refresh(), born=born, clock=clock, checkout=where):
        return 3, [*lines, f'refused: {why} -- nothing was stopped']
    return stop_root_first(pid, table, lines, kill=kill, gone=gone, born=born, clock=clock, refresh=refresh)


def _pinned(born: CreationClock, stamps: Mapping[int, int | None] | None) -> CreationClock:
    """A clock that answers as the decision saw it: the snapshot's stamp, else one read through *born* and pinned."""
    pinned: dict[int, int | None] = dict(stamps or {})

    def clock(one: int) -> int | None:
        if one not in pinned:
            pinned[one] = born(one)
        return pinned[one]

    return clock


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
    born: CreationClock = creation_stamp,
    clock: CreationClock | None = None,
) -> tuple[int, list[str]]:
    """Stop *pid*'s subtree children first, a member whose pid was recycled skipped; a serve gets its grace.

    The tree-kill path of an identified RUN (an orphan is stopped root first, :func:`stop_root_first`), and of
    :mod:`dev_lab.dev.shellreaper` after its own judgment (an agent shell past its bound, no seat, no spare). *clock*
    answers each creation stamp as the decision saw it (default: pinned now); *born* reads it live before each kill.
    """
    serve = matched == SERVE.pattern
    clock = clock or _pinned(born, None)  # a pid recycled since the decision is not ours
    members = subtree(table, pid, clock)
    if serve and not dry_run:
        for child in (p for p, (ppid, *_) in table.items() if ppid == pid and p != pid):
            note_stopped(child, root=notes)
    for member in members:
        if serve and member == pid and not dry_run and gone(pid, SERVE_GRACE_S):
            lines.append(f'serve {pid} released its claim and exited')
            continue
        if not dry_run and born(member) != clock(member):
            lines.append(f'skipped {member}: its pid now names another process (creation stamp moved)')
            continue
        lines.append(f'{"would stop" if dry_run else "stopped"} {member}  {table[member][1][:120]}')
        if not dry_run:
            kill(member)
    return 0, lines


def main(argv: list[str] | None = None) -> int:
    """Stop one identifiable run, or one orphan, and its subtree. Exit 3 when refused."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.stoprun', description=main.__doc__)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument(
        '--repo',
        type=Path,
        default=None,
        help='the checkout this stop acts for (default: the cwd`s): its pyproject declares signatures and orphans, a '
        'run must work in it, and an orphan of it works in its output/ or scratch/',
    )
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument(
        '--approved-created', type=int, help='creation stamp of the explicitly user-approved controller'
    )
    parser.add_argument('--approved-command-sha256', help='SHA256 of its complete command line, without normalization')
    parser.add_argument('--approved-user-words', help='the actual explicit user authorization; not inferred ownership')
    args = parser.parse_args(argv)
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
    snap = snapshot(creation_stamp)
    code, lines = stop(
        args.pid,
        snap.table,
        dry_run=args.dry_run,
        signatures=declared_signatures(root),
        orphans=declared_orphans(root),
        manifest=str(root / 'pyproject.toml'),
        approved=approved,
        checkout=root,
        cwds=snap.cwds,
        executables=snap.executables,
        stamps=snap.stamps,
        moved=snap.moved,
    )
    for line in lines:
        emit(f'[stoprun] {line}', err=bool(code))
    return code


if __name__ == '__main__':
    sys.exit(main())
