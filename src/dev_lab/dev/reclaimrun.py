"""RECLAIM RUNS IN THE WORKFLOW: every session start reclaims landed worktrees in the background, never blocking.

User ruling 2026-10-27: cleanup of landed worktrees and branches is PART OF THE WORKFLOW and never blocks
development. MEASURED that day: a consumer carried 101 worktrees and 207 local branches, because the only
automation REPORTED debris and ``branchset --apply`` -- the owner of the deletable decision -- was never run,
being too slow to run inline. So this module decides nothing; it RUNS that owner
(:func:`dev_lab.dev.branchset.apply_local`, which reclaims through :func:`dev_lab.dev.reclaim.reclaim`):

* ``--session-start`` is the ``SessionStart`` hook (:data:`dev_lab.dev.agent_wiring.WIRING`): it reads the
  payload's ``cwd``, does nothing unless that is a MAIN checkout (a linked tree is somebody's lease), detaches
  a background run and returns at once;
* ``--background`` is the git hook's door (``githooks/base.toml``: ``post-merge``, user ruling 2026-11-12; a tree
  becomes reclaimable when its branch lands, which a checkout learns when it takes in upstream): from ANY tree of
  the repo it detaches a run of the MAIN checkout and returns at once, exit 0 whatever happens, so it never delays
  or fails the merge;
* a background run has no console, survives its parent, and holds a PER-REPO lock in the git common dir, so a
  second session's run is a no-op; a lock older than :data:`STALE_LOCK_S` is a crashed run's and is taken over;
* each run removes at most :data:`BATCH` trees, judges for at most :data:`BUDGET_S` (the rest is ``deferred`` to the
  next run), and writes every line THE MOMENT IT IS DECIDED -- removed, kept with its reason (a real edit is listed,
  never deleted), deferred -- to ``output/logs/<yy>/<mm>/<dd>/reclaim/``, so a run killed midway left its verdicts;
* a detached run then sweeps ORIGIN (:func:`dev_lab.dev._branch_sweep.sweep`, budgeted): each landed branch is
  lease-deleted through the network door, a closed-unmerged PR's head and a rescue branch are kept, and every
  unmerged branch idle past a week is listed ``stale`` with its task and seat -- never deleted;
* NEVER SILENT (v1 #705 c188472: two seats found their venv or review worktree gone after a restart, with no word
  why): every ``--session-start`` first says each worktree and environment the runs since the last one reclaimed,
  with its cause (:func:`unreported`, reading these runs' logs AND the machine pass's ``reclaim-machine/``, which
  took a donor's environment unsaid on 2026-12-16, :mod:`dev_lab.dev.machinereclaim`), and a run spares every
  worktree at a sha an open PR holds -- the head it asks a review for (:func:`gates`);
  a forge that cannot be read removes no tree that run;
* the same run is the repository's maintenance tick (:func:`dev_lab.dev.repomaint.tick`: over a threshold, once a day
  per common dir) and the task ledger's (:func:`dev_lab.dev.repomaint.ledger_tick`), and an origin run is the board's
  rollover tick (:func:`dev_lab.dev.boardroll.tick`): a retired board it could not lock is said at the next session
  start, which also names the live board (:func:`dev_lab.dev.boardroll.banner`).

``python -m dev_lab.dev.reclaimrun [--root R] [--batch N] [--background | --session-start]``; always exits 0.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from lab_commons.log import emit

from dev_lab.dev import boardroll, repomaint
from dev_lab.dev.backgroundrun import detach_argv, held, main_checkout, repo_main
from dev_lab.dev.branchset import BranchSetNotDeclared, apply_local, declared_branchset
from dev_lab.dev.checkout import git_out, worktrees
from dev_lab.dev.reclaim import QUIET_S
from dev_lab.dev.venvcurrent import reclaim as reclaim_envs

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['BATCH', 'BUDGET_S', 'REPORTED', 'detach', 'gate_of', 'gates', 'gates_or_none', 'main', 'run', 'unreported']

#: Trees removed per run at most: a run stays minutes, and the next session start takes the next batch.
BATCH: Final = 10
#: Seconds one run judges before deferring the rest: the branch phase must be reached on a repo of hundreds of trees.
BUDGET_S: Final = 600.0
#: The stamp, beside the main checkout's dated logs, naming the last reclaim log :func:`unreported` has said.
REPORTED: Final = 'reclaim.reported'
#: The dated log kinds a session start reports: these runs', and the machine pass's (:mod:`dev_lab.dev.machinereclaim`).
_LOGS: Final = ('reclaim', 'reclaim-machine')
#: The cause each reclaimed thing is said with: the criteria that held when it went.
_CAUSES: Final = {
    'removed ': (
        'worktree reclaimed',
        (
            'its content is landed on a holder, it held nothing unlanded, its HEAD was quiet, no process used it '
            'and no open PR holds its sha'
        ),
    ),
    'reclaimed ': (
        'environment reclaimed',
        (
            'superseded in its checkout (or its whole lane merged and idle), not being built, borrowed by no '
            'overlay, and nothing executed from it'
        ),
    ),
    f'{boardroll.PROBLEM} ': (
        'coordination board',
        'the board tick could not mend it; every reclaim tick retries -- door: python -m dev_lab.dev.boardroll --apply',
    ),
    f'{boardroll.NOT_LOCKED} ': (
        f'retired board {boardroll.NOT_LOCKED}',
        (
            'the forge refused its lock, so seats can still post to it; every reclaim tick retries -- door: '
            'python -m dev_lab.dev.boardroll --apply'
        ),
    ),
}


def run(
    root: Path,
    *,
    batch: int = BATCH,
    occupied: Callable[[Path], bool] | None = None,
    quiet_s: float = QUIET_S,
    budget_s: float | None = BUDGET_S,
    origin: bool = False,
) -> Path | None:
    """One locked reclaim of *root*; the log it wrote, or ``None`` when another run holds the lock (a no-op).

    With *origin* the landed-branch sweep of origin follows (:func:`dev_lab.dev._branch_sweep.sweep`, its own budget):
    one forge listing, each landed branch lease-deleted through the network door, the stale ones listed.
    """
    with held(root) as mine:
        if not mine:
            return None
        now = datetime.now().astimezone()
        log = root / 'output' / 'logs' / now.strftime('%y/%m/%d') / 'reclaim' / f'{now:%H%M%S}-{os.getpid()}.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('w', encoding='utf-8') as sink:

            def say(line: str) -> None:
                sink.write(line + '\n')
                sink.flush()

            gates = gates_or_none(root, say) if origin else {}
            try:
                lines = apply_local(
                    root, declared_branchset(root), occupied=occupied, limit=0 if gates is None else batch,
                    quiet_s=quiet_s, say=say, budget_s=budget_s, gate=lambda tree: gate_of(tree, gates),
                )  # fmt: skip
            except BranchSetNotDeclared as exc:
                lines = ()
                say(f'nothing reclaimed: {exc}')
            if lines is None:
                say(f'git could not read the branches of {root}; nothing was deleted')
            else:
                if origin:
                    _origin(root, say, budget_s)
                    for line in boardroll.tick(root):
                        say(line)
                for line in (*_envs(root), *repomaint.tick(root), *repomaint.ledger_tick()):
                    say(line)
        return log


def gates(client: Client) -> dict[str, str]:
    """Every head an open PR asks a review for, mapped to why: a worktree at one is a named gate (v1 #705 c188472)."""
    from dev_lab.dev.forgepulls import pr_list  # noqa: PLC0415 -- the forge only for an origin run

    return {
        p.head_sha: f'PR #{p.number} asks a review at its head {p.head_sha[:12]}' for p in pr_list(client) if p.head_sha
    }


def gate_of(tree: Path, gates: Mapping[str, str] | None) -> str:
    """Why *tree* is a named gate, else ``''``: its HEAD is a sha an open PR holds (:func:`gates`)."""
    if not gates or not (head := (git_out(tree, 'rev-parse', 'HEAD') or '').strip()):
        return ''
    why = next((why for sha, why in gates.items() if head.startswith(sha)), '')
    return f'a named gate: {why} (reclaimed once it merges)' if why else ''


def gates_or_none(root: Path, say: Callable[[str], None]) -> dict[str, str] | None:
    """The shas open PRs hold (:func:`gates`); ``None``, said, when the forge cannot be read."""
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415 -- the forge client is built only for an origin run
    from dev_lab.dev.forgefailure import ForgeCallFailed  # noqa: PLC0415

    try:
        return gates(client_for(root))
    except (ForgeCallFailed, OSError, ValueError) as failed:
        say(f'no tree removed: the open PRs` gates could not be read ({failed}); a tree at a held sha is never lost')
        return None


def unreported(root: Path) -> tuple[str, ...]:
    """Each worktree and environment the reclaim logs of *root* removed since the last call said, with its cause.

    Read once: the newest log read is stamped in :data:`REPORTED`, so the next session start says only what is new.
    """
    logs = root / 'output' / 'logs'
    stamp = logs / REPORTED
    seen = stamp.read_text(encoding='utf-8').strip() if stamp.is_file() else ''
    named = sorted(  # by day, then time, so the two kinds of log interleave as they were written
        (f'{path.parent.parent.relative_to(logs).as_posix()}/{path.name}/{path.parent.name}', path)
        for kind in _LOGS
        for path in logs.glob(f'*/*/*/{kind}/*.log')
    )
    fresh = [(name, path) for name, path in named if name > seen]
    out: list[str] = []
    for _name, path in fresh:
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            for head, (what, cause) in _CAUSES.items():
                if line.startswith(head):
                    out.append(f'[reclaim] {what}: {line[len(head) :].strip()} -- {cause} (log: {path})')
    if fresh:
        stamp.write_text(fresh[-1][0] + '\n', encoding='utf-8')
    return tuple(out)


def _origin(root: Path, say: Callable[[str], None], budget_s: float | None) -> None:
    """Sweep origin's landed branches into the run's log; a forge or git failure is one line, never a crash."""
    from dev_lab.dev._branch_sweep import sweep  # noqa: PLC0415 -- the forge client is built only for an origin run
    from dev_lab.dev.forge import fetch_origin  # noqa: PLC0415
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415
    from dev_lab.dev.forgefailure import ForgeCallFailed  # noqa: PLC0415
    from dev_lab.dev.forgepulls import ListingIncomplete  # noqa: PLC0415

    try:
        sweep(
            root, client=client_for(root), session='reclaim', fetch=fetch_origin, say=say, budget_s=budget_s,
            alarm=lambda raised: say(f'alarm    {raised}'),
        )  # fmt: skip
    except (BranchSetNotDeclared, ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:
        say(f'origin not swept: {failed}')


def _envs(root: Path) -> tuple[str, ...]:
    """Old environments nothing executes from, reclaimed in every checkout of *root* (dev-lab #632)."""
    trees = worktrees(root) or ()
    out: list[str] = []
    for tree in dict.fromkeys((root, *(path for path, _branch in trees))):
        try:
            out.extend(reclaim_envs(tree))
        except OSError as exc:
            out.append(f'environments of {tree} not reclaimed: {exc}')
    return tuple(out)


def detach(root: Path, *, batch: int = BATCH) -> None:
    """Start a background :func:`run` of *root* that outlives this process and opens no window."""
    detach_argv(root, ['-m', 'dev_lab.dev.reclaimrun', '--root', str(root), '--batch', str(batch)])


def _session_root(stdin: TextIO) -> Path | None:
    try:
        payload = json.load(stdin)
    except ValueError:
        payload = {}
    cwd = (payload if isinstance(payload, dict) else {}).get('cwd') or Path.cwd()
    return main_checkout(Path(cwd))


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """Reclaim landed worktrees and their branches: inline, ``--background``, or as the ``--session-start`` hook."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.reclaimrun', description=main.__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='the main checkout (default: cwd)')
    parser.add_argument('--batch', type=int, default=BATCH, help=f'trees removed per run (default {BATCH})')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--background', action='store_true', help='detach a run and return at once')
    mode.add_argument('--session-start', action='store_true', help='the SessionStart hook: main checkout only')
    args = parser.parse_args(argv)
    try:
        if args.session_start or args.background:
            root = _session_root(stdin or sys.stdin) if args.session_start else repo_main(args.root)
            if root is not None:
                for line in unreported(root) if args.session_start else ():
                    emit(line)
                if args.session_start and (board := boardroll.banner(root)):
                    emit(board)
                detach(root, batch=args.batch)
            return 0
        root = main_checkout(args.root)
        if root is None:
            return 0
        log = run(root, batch=args.batch, origin=True)
    except OSError as exc:  # a hook never blocks the session it serves
        emit(f'reclaim did not run: {exc}')
        return 0
    emit(f'reclaim log: {log}' if log else 'reclaim: another run holds the lock; nothing done')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
