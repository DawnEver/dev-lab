"""STORAGE RETENTION -- serve deletes what its own runs left behind, EVERY TICK, and alarms when that is not enough.

WHAT GOES is :mod:`dev_lab.dev.retentionplan`: the policy, the one definition of IN FLIGHT, and the
rules derived from it (a tree only while its sha is in flight; an env only while a run proven in flight was
built with it or it is a served repo's current build). This module RUNS that plan.

EVERY FORGE TICK (user ruling 2026-10-15: files are an HPC resource, and a budget read once a day is
exceeded between reads). ``forge serve`` (:mod:`dev_lab.dev.forgeserve`) calls :func:`serve_pass`
each tick, under one lock per account (``forge-retention.lock`` beside the machine file), so the several
serves of one account (one per served repo) never delete side by side. A tick with nothing to delete
deletes nothing and runs no command but the uv cache bound; ``git worktree prune`` runs only after a pass
that deleted something, so git forgets what went (:attr:`~dev_lab.dev.retentionplan.Plan.every`).

THE FILE BUDGET IS THE ACCOUNT'S QUOTA, read once and used twice: ``mmlsquota`` (a workstation's disk) is
read every tick (:func:`dev_lab.dev.diskusage.read_usage`), and the same reading is the ``files``
supply admission compares (:mod:`dev_lab.dev.forgeslurm`). At ``pressure`` of the block OR file quota
the pass also removes the :attr:`~dev_lab.dev.retentionplan.Plan.harder` runs -- this repo's kept
carry sources, never one in flight, OLDEST FIRST, or MOST FILES FIRST when files bind -- until usage is
back to ``target``. Still over: the outcome carries a ``storage`` alarm (:mod:`dev_lab.dev.forgealarm`)
whose body is :func:`dev_lab.dev.diskusage.pressure_text` -- which limit, used/limit for each, and the
home's biggest directories by file count, the ones the forge does not own named and never touched. The
host alarms; it does not let jobs fail on a full quota in silence.

A TREE IS RE-CHECKED IMMEDIATELY BEFORE IT GOES: a build may touch it (``.lab-ci``) between the plan and the
removal, so :func:`apply` re-reads :func:`~dev_lab.dev.retentionplan.idle_for` against the plan's window
(:attr:`~dev_lab.dev._retention_paths.Doomed.idle_hours`) and keeps a tree that turned active, one ``kept`` line.

EVERY DELETION IS ONE JSON LINE (path, bytes, files, rule), and ``python -m dev_lab.dev.retention``
prints this host's plan without deleting anything.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import itertools
import json
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.config import config_path, section
from lab_commons.hpc.layout import RootUndeclared, local_root
from lab_commons.log import emit

from dev_lab.dev import devdeclared, oldcopies, quotawatch
from dev_lab.dev._retention_paths import Doomed, cached_bytes, remove
from dev_lab.dev._retention_vendor import vendor_computed
from dev_lab.dev.diskusage import Usage, files_first, measure, pressure_text, read_usage
from dev_lab.dev.familyroot import main_checkout
from dev_lab.dev.forgedemand import seat_builds
from dev_lab.dev.forgerunstate import directory as run_files
from dev_lab.dev.hpcaccount.inventory import UNPUSHED
from dev_lab.dev.platformparts import origin_url
from dev_lab.dev.retentionplan import (
    Plan,
    Policy,
    carry_sources,
    cluster_plan,
    idle_for,
    load_policy,
    runs,
    workstation_plan,
)
from dev_lab.dev.retentionqueue import live_run_files, queued_ids, slurm_occupied
from dev_lab.dev.servelock import held

__all__ = ['EVENT', 'ROOT_DOOR', 'Freed', 'apply', 'main', 'serve_pass', 'summary', 'unpushed_checkouts']

#: The ``event`` of every deletion line.
EVENT: Final = 'lab_commons.forge.retention'

#: The door of a ``--cluster`` run with no declared root. Never "deploy first": an account whose quota is full
#: cannot finish a deploy, and this is the verb that frees the space (measured 2026-11-22, a deadlock).
ROOT_DOOR: Final = (
    'run it from the workstation, which passes the declared root and needs no finished deploy: '
    'python -m dev_lab.dev.hpcaccount retention --account <user> [--apply]'
)

_MB: Final = 1024**2
_GIT: Final = shutil.which('git') or 'git'


@dataclass(frozen=True)
class Freed:
    """What one apply freed, and whether usage is still at the pressure line; *by_rule* is (paths, bytes, files)."""

    freed_bytes: int
    freed_files: int
    over: bool
    by_rule: Mapping[str, tuple[int, int, int]] = dataclasses.field(default_factory=dict)
    alarm: str = ''  # still over: the body of the storage alarm (dev_lab.dev.diskusage.pressure_text)
    watch: str = ''  # still over: ``QUOTA-NEAR on files`` -- the named warning and the ceiling that binds


def _kept_active(doomed: Doomed, say: Callable[[str], None]) -> bool:
    """The plan's activity predicate re-read at removal; a path touched within its window is kept, one line."""
    if doomed.idle_hours is None or not doomed.path.is_dir():
        return False
    if idle_for(doomed.path, datetime.now(UTC)) >= timedelta(hours=doomed.idle_hours):
        return False
    say(json.dumps({'event': EVENT, 'path': str(doomed.path), 'rule': doomed.rule, 'kept': 'became active'}))
    return True


def _guarded_remove(doomed: Doomed, *, dry_run: bool, say: Callable[[str], None]) -> tuple[int, int] | None:
    """*doomed*'s size and files, removed unless *dry_run*, under its build lock; ``None``, said, while one holds it."""
    lock = doomed.guard if doomed.guard is not None and doomed.guard.is_file() else None  # never made here
    with held(lock) if lock is not None else contextlib.nullcontext(enter_result=True) as free:
        if not free:
            kept = f'a build holds {doomed.guard}'
            say(json.dumps({'event': EVENT, 'path': str(doomed.path), 'rule': doomed.rule, 'kept': kept}))
            return None
        size, files = measure(doomed.path)
        if vendor := vendor_computed(doomed.path):
            say(json.dumps({'event': EVENT, 'path': str(doomed.path), 'rule': doomed.rule, 'held_apart': vendor}))
        if not dry_run:
            try:
                remove(doomed)
            except OSError as error:  # one path the OS refuses is reported and kept; the sweep goes on
                say(json.dumps({'event': EVENT, 'path': str(doomed.path), 'rule': doomed.rule, 'kept': str(error)}))
                return None
        return size, files


def _skipped(doomed: Doomed, *, dry_run: bool, say: Callable[[str], None]) -> bool:
    """Gone already, became active, or an ``if_empty`` directory still holding (or, dry, not yet emptied)."""
    if not (doomed.path.exists() or doomed.path.is_symlink()) or _kept_active(doomed, say):
        return True
    return doomed.if_empty and (dry_run or any(doomed.path.iterdir()))


def _until[T](spent: Callable[[], bool], items: Iterable[T]) -> Iterator[T]:
    """*items* while *spent* answers false, asked before each one."""
    return itertools.takewhile(lambda _item: not spent(), items)


def apply(
    plan: Plan,
    policy: Policy,
    *,
    usage: Usage | None,
    dry_run: bool,
    say: Callable[[str], None],
    run: Callable[..., Any] = _door.run,
    spent: Callable[[], bool] = lambda: False,
) -> Freed:
    """Delete *plan*'s paths -- then its harder ones, oldest first, while *usage* is over ``target``: one line each.

    Once *spent* answers true it stops between paths and between commands: the next pass plans the rest again.
    """
    freed = [0, 0]
    by_rule: dict[str, tuple[int, int, int]] = {}

    def one(doomed: Doomed) -> None:
        if _skipped(doomed, dry_run=dry_run, say=say):
            return
        cached = cached_bytes(doomed.path) if doomed.slim else 0  # asked before it goes: only that much is freed
        if (measured := _guarded_remove(doomed, dry_run=dry_run, say=say)) is None:
            return
        size, files = (cached, 0) if doomed.slim else measured
        files = 0 if doomed.rotate else files - 1 if doomed.pack else files  # a pack leaves its one tar
        freed[0], freed[1] = freed[0] + size, freed[1] + files
        paths, total, count = by_rule.get(doomed.rule, (0, 0, 0))
        by_rule[doomed.rule] = (paths + 1, total + size, count + files)
        row = {'path': str(doomed.path), 'bytes': size, 'files': files, 'rule': doomed.rule, 'dry_run': dry_run}
        say(json.dumps({'event': EVENT, **row}))

    for doomed in _until(spent, plan.doomed):
        one(doomed)
    if usage is not None and usage.fraction(*freed) > policy.target:
        files_bind = usage.binding(*freed) == 'files'  # then the sha holding most files first
        for doomed in _until(spent, files_first(plan.harder, lambda d: d.path.parent) if files_bind else plan.harder):
            if usage.fraction(*freed) <= policy.target:
                break
            one(doomed)
    # nothing went: nothing for git or the cache to forget -- but the uv cache bound runs every pass (plan.every)
    for argv in _until(spent, (*(plan.commands if by_rule else ()), *plan.every)):
        say(json.dumps({'event': EVENT, 'command': list(argv), 'dry_run': dry_run}))
        if not dry_run:
            run(list(argv), capture_output=True, text=True, encoding='utf-8', errors='replace', check=False)
    over = usage is not None and usage.fraction(*freed) >= policy.pressure
    return Freed(freed[0], freed[1], over, by_rule)


def summary(done: Freed, usage: Usage | None, *, applied: bool, policy: Policy | None = None) -> list[str]:
    """One line per rule (paths, MB, files), the total, then usage now -> after for bytes and FILES.

    With *policy*, what is left is then judged against its two lines (:mod:`dev_lab.dev.quotawatch`): files and
    bytes with their headroom, and the named warning -- of usage as it stands, so a dry run warns of now.
    """
    verb = 'deleted' if applied else 'would delete'
    lines = [
        f'[retention] {verb} {rule}: {paths} paths, {size / _MB:.1f} MB, {files} files'
        for rule, (paths, size, files) in sorted(done.by_rule.items())
    ]
    total = sum(paths for paths, _, _ in done.by_rule.values())
    lines.append(f'[retention] {verb} {total} paths, {done.freed_bytes / _MB:.1f} MB, {done.freed_files} files')
    after = usage.after(done.freed_bytes, done.freed_files) if usage is not None else []
    left = quotawatch.freed(usage, done.freed_bytes, done.freed_files) if applied else usage
    after += quotawatch.lines(left, policy) if policy is not None else []
    return lines + [f'[retention] {line}' for line in after]


def _run_files(now: datetime, policy: Policy, account: Path) -> tuple[set[str], list[Path]]:
    """The live shas and the stale files of ``forge-runs/``, proven by the queue (:func:`live_run_files`)."""
    return live_run_files(run_files(), queued=queued_ids(), now=now, bound=policy.min_age, root=account)


def _origin_tips(root: Path) -> list[str]:
    """Every origin branch tip *root* fetched: the integration tip, PR heads and lane tips alike."""
    done = _door.run(
        [_GIT, '-C', str(root), 'for-each-ref', '--format=%(objectname)', 'refs/remotes/origin'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', check=True, timeout=60,
    )  # fmt: skip
    return done.stdout.split()


def current_builds(checkouts: Sequence[Path]) -> list[tuple[str, object]]:
    """``(who, {env, native})`` each served checkout's next tick builds: :func:`seat_builds` of its ``HEAD``.

    A checkout declaring no ``[tool.lab_commons.hpc]`` builds nothing and names nothing; one whose key cannot be
    computed (git cannot read it) is ``None`` -- an unprovable reference (:mod:`dev_lab.dev.retentionplan`).
    """
    out: list[tuple[str, object]] = []
    for checkout in checkouts:
        if not (checkout / '.git').exists():
            continue
        who = f'the current build of {checkout.name} (its HEAD could not be keyed)'
        try:
            head = _door.run(
                [_GIT, '-C', str(checkout), 'rev-parse', 'HEAD'],
                capture_output=True, text=True, encoding='utf-8', errors='replace', check=True, timeout=60,
            ).stdout.strip()  # fmt: skip
            builds = seat_builds(checkout, head)  # a key without dependency inputs is the commit's own
        except ValueError:
            continue
        except OSError, subprocess.SubprocessError:
            out.append((who, None))
            continue
        out.append((who, {'env': builds.env_key, 'native': builds.native_key}))
    return out


def unpushed_checkouts(repos: Path, run: Callable[..., Any] = _door.run) -> list[Path] | None:
    """Each git checkout under *repos* holding a commit on no remote (:data:`~.hpcaccount.inventory.UNPUSHED`).

    ``None`` when git cannot answer for one of them: an unread checkout may hold work, so nothing is judged.
    """
    held: list[Path] = []
    for checkout in sorted(repos.iterdir()) if repos.is_dir() else []:
        if not (checkout / '.git').exists():
            continue
        try:
            done = run(
                [_GIT, '-C', str(checkout), 'rev-list', '--count', *UNPUSHED.split()],
                capture_output=True, text=True, encoding='utf-8', errors='replace', check=False, timeout=60,
            )  # fmt: skip
        except OSError, subprocess.SubprocessError:
            return None
        if done.returncode or not done.stdout.strip().isdigit():
            return None
        if int(done.stdout.strip()):
            held.append(checkout)
    return held


def _crontab(run: Callable[..., Any] = _door.run) -> str | None:
    """The account's ``crontab -l`` (``''``: it has none); ``None`` when it cannot be read."""
    try:
        done = run(['crontab', '-l'], capture_output=True, text=True, encoding='utf-8', errors='replace', check=False)
    except OSError:
        return None
    if done.returncode:
        return '' if 'no crontab' in (done.stderr or '') else None
    return done.stdout or ''


def _with_left_behind(plan: Plan, home: Path, account: Path, say: Callable[[str], None]) -> Plan:
    """*plan* and the account's old copies (:mod:`dev_lab.dev.oldcopies`); a referenced one is kept and said."""
    doomed, kept = oldcopies.plan(home, account, cwd=Path.cwd(), crontab=_crontab, family=section('family_repos'))
    for line in kept:
        say(line)
    return dataclasses.replace(plan, doomed=(*plan.doomed, *doomed))


def _plan_for(
    root: Path,
    policy: Policy,
    *,
    cluster: bool,
    home: Path,
    account: Path,
    now: datetime,
    live: tuple[set[str], list[Path]],
) -> Plan:
    if cluster:
        repo = origin_url(root)
        mine = [p.name for p, state, _ in runs(account) if state.get('repo') == repo]
        sources = carry_sources(root, mine, _origin_tips(root))
        occupied = slurm_occupied()
        checkouts = [c for c in root.parent.iterdir() if c.is_dir()]  # the served checkouts, side by side
        return cluster_plan(
            home,
            policy,
            root=account,
            now=now,
            live=live[0],
            stale_run_files=live[1],
            repo=repo,
            sources=sources,
            occupied=occupied,
            checkouts=checkouts,
            family=section('family_repos'),
            current_builds=current_builds(checkouts),
            idle=queued_ids() == set(),  # a toolchain goes only while no job of the account is queued or running
            salvage=unpushed_checkouts(account / 'repos'),
        )
    found = devdeclared.uv_cache(door='retention')
    return workstation_plan([main_checkout(root)], policy, now=now, uv_cache=found[0] if found else None)


def serve_pass(
    root: Path,
    *,
    cluster: bool,
    home: Path | None = None,
    account: Path | None = None,
    lock: Path | None = None,
    table: Mapping[str, Any] | None = None,
    usage: Callable[[], Usage | None] | None = None,
    live: Callable[[datetime, Policy, Path], tuple[set[str], list[Path]]] = _run_files,
    say: Callable[[str], None] = emit,
    run: Callable[..., Any] = _door.run,
    now: datetime | None = None,
    planner: Callable[..., Plan] | None = None,
    only_over: bool = False,
    spent: Callable[[], bool] = lambda: False,
) -> Freed | None:
    """One pass, every tick (module docstring): ``None`` when another serve of the account holds it.

    *only_over* is the QUOTA GUARD's pass, run before a tick claims: ``None`` -- nothing planned -- unless the
    measured usage is at the ``pressure`` line (an unread quota leaves it to the routine pass that ends the tick).

    *account* is the declared account root (:func:`lab_commons.hpc.layout.local_root` unless given); *spent* bounds
    the deletions (:func:`apply`).
    """
    home = Path.home() if home is None else home
    account = Path(local_root().root) if account is None and cluster else (account or root)
    lock = config_path().parent / 'forge-retention.lock' if lock is None else lock
    policy = load_policy(section('retention') if table is None else table)
    now = datetime.now(UTC) if now is None else now
    measured = (usage or (lambda: read_usage(home if cluster else root, cluster=cluster)))()
    if only_over and not quotawatch.judge(measured, policy).near:
        return None
    with held(lock) as mine:  # one deleter per account
        if not mine:
            return None
        plan = (planner or _plan_for)(
            root, policy, cluster=cluster, home=home, account=account, now=now, live=live(now, policy, account)
        )
        for note in plan.notes:
            say(f'[retention] {note}')
        plan = _with_left_behind(plan, home, account, say) if cluster else plan
        done = apply(plan, policy, usage=measured, dry_run=False, say=say, run=run, spent=spent)
    for line in quotawatch.lines(quotawatch.freed(measured, done.freed_bytes, done.freed_files), policy):
        say(f'[retention] {line}')
    if done.over:
        freed = (done.freed_bytes, done.freed_files)
        watch = quotawatch.judge(quotawatch.freed(measured, *freed), policy)  # which line, which ceiling, the door
        body = pressure_text(measured, freed, home if cluster else None, account)
        named = f'{watch.name} on {watch.binding}' if watch.near else ''
        alarm = '\n'.join(filter(None, (watch.text, body)))
        done = dataclasses.replace(done, alarm=alarm, watch=named)
    return done


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.retention [--cluster] [--apply]``: a DRY RUN unless ``--apply``; 0, or 2 refused.

    One JSON line per path (path, bytes, files, rule), then :func:`summary` -- per rule, the total, and usage
    now -> after for bytes and files (Ada's binding ceiling is its FILE quota). Run it in the served checkout:
    on a cluster it judges that repo's runs only. ``--cluster`` with no declared root in the environment is
    refused naming the cause and :data:`ROOT_DOOR`, never a traceback.
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.retention', description=__doc__.splitlines()[0])
    parser.add_argument(
        '--cluster', action='store_true', help="plan the account's declared root (default: this checkout's forge trees)"
    )
    parser.add_argument('--apply', action='store_true', help='delete; without it nothing is touched')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    policy, home, now = load_policy(section('retention')), Path.home(), datetime.now(UTC)
    try:
        account = Path(local_root().root) if args.cluster else Path.cwd()
    except RootUndeclared as undeclared:
        emit(f'[retention] refused: {str(undeclared).partition(" -- ")[0]} -- {ROOT_DOOR}')
        return 2
    plan = _plan_for(
        Path.cwd(), policy, cluster=args.cluster, home=home, account=account, now=now,
        live=_run_files(now, policy, account),
    )  # fmt: skip
    for note in plan.notes:
        emit(f'[retention] {note}')
    plan = _with_left_behind(plan, home, account, emit) if args.cluster else plan
    usage = read_usage(home if args.cluster else Path.cwd(), cluster=args.cluster)
    done = apply(plan, policy, usage=usage, dry_run=not args.apply, say=emit)
    for line in summary(done, usage, applied=args.apply, policy=policy):
        emit(line)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
