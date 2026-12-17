"""THE CLAIM: one branch, one PR, one owner at a time (ONE-BRANCH-ONE-OWNER, user design 2026-11-29).

Three layers, each owning one thing. INTENT is the task ledger (``<slug>/TASK.md``, :mod:`dev_lab.dev.taskledger`).
COORDINATION is the forge branch ``pr/<slug>/integration`` and its PR: THE CLAIM IS THE BRANCH. EXECUTION is its
worktree, ``<worktree home>/<slug>-integration`` (:mod:`dev_lab.dev._task_worktree`).

* A FEATURE is never a claim (user ruling D103, 2026-12-13: only ``pr/<task>/integration`` lives on origin):
  ``task start <slug>/<feature>`` cuts the LOCAL lane ``lane/<slug>/<feature>`` from origin's
  ``pr/<slug>/integration`` in its own worktree, pushes nothing, opens no PR, and names the door that folds the lane
  into the integration branch (:func:`dev_lab.dev.taskhead.fold_door`).
* :func:`start` (``python -m dev_lab.dev.task start <slug>/integration``): a claim commit (empty, on the integration
  tip, carrying the session's trailers and what the commit-msg stage stamps, ``Forge-Host`` among them: ``commit-tree``
  runs no hook, so the claim runs the stage itself, :func:`dev_lab.dev.githooks.stamped_message`) is made as
  the local branch, pushed as itself (PUBLISH-IS-THE-LOCAL-REF; a claim publishes no work, so
  SESSION-COMMITS-UNDER-ITS-TASK does not ask it of the pushing checkout's HEAD) FROM
  the checkout running the command as a NEW ref -- never forced, so the forge refusing an existing ref IS the atomic
  claim -- and only once it LANDED is its worktree made and a DRAFT PR opened. A fresh worktree of a native repo has
  no venv for the push gates, and a refused claim must leave no directory (dev-lab #1472). The push
  LANDED only when origin shows the claim sha (read again over :data:`_LANDING` for a lagging forge). The push's
  exit, refusal or timeout, decides nothing: origin is read first (v1 #2544). Our sha there is the claim, kept;
  another sha is a lost race, refused naming its holder; nothing there means nothing is kept here and the refusal
  says the push's own words (v1 #705/#2387, dev-lab #1441).
* A RERUN after the process was killed mid-claim resumes it: a local claim branch held by this session is pushed
  again, and an origin branch held by this session is resumed as by ``--take``. A branch already there is
  refused naming its holder, since when, and the door. (The task door checks the task is open first.)
* OWNER is the tip commit's ``Lab-Session`` trailer (:func:`dev_lab.dev.labsession.holder`, the one reader);
  nothing else records ownership. LEASE is the tip's time; there is NO heartbeat.
* RESUME: the holding session itself takes its own claim at once, from any checkout (v1 #2388): ownership is
  the session id; the machine only picks the window for ANOTHER session.
* TAKEOVER (``start --take``): once the tip is older than ``[tasks] takeover_after`` (the family layer, a duration
  with its unit, default :data:`TAKEOVER_AFTER`). LOCAL FIRST: a branch with a worktree on THIS machine is taken in
  that worktree (its unpushed work is visible there); one held elsewhere waits ``[tasks] remote_takeover_after``
  (default twice ``takeover_after``). The taker continues ON the branch by fast-forward, never force; its next
  commit's trailer records the handoff.
* the end-of-turn push reminder is :mod:`dev_lab.dev.taskremind` (a light ``Stop`` row, never a block).
"""

from __future__ import annotations

import re
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

from lab_commons import config as machineconfig
from lab_commons.quantity import parse

from dev_lab.dev import nativelane
from dev_lab.dev._task_io import TaskRefused, refuse_if_dry
from dev_lab.dev._task_record import slug_of
from dev_lab.dev._task_worktree import add_worktree, must, place_for, wire_claim, worktree_of
from dev_lab.dev._task_worktree import git as _git
from dev_lab.dev.checkoutfollow import integration
from dev_lab.dev.forge import _GIT
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.githooks import stamped_message
from dev_lab.dev.harness import PYTHON_ENV, child_env
from dev_lab.dev.labsession import current, holder, trailers
from dev_lab.dev.netverb import Diagnosis, run_network_verb
from dev_lab.dev.taskhead import default_head, fold_door, integration_leaf
from dev_lab.dev.taskledger import LANE_PREFIX, LEDGER_TABLE, PREFIX, ledger, task_in
from dev_lab.dev.taskmodules import umbrella_refusal

__all__ = [
    'TAKEOVER_AFTER',
    'Opener',
    'Windows',
    'claim',
    'start',
    'windows',
]

#: The bound (s) on the claim push; a push past it may still have LANDED, so origin is read before anything goes.
_PUSH_TIMEOUT_S = 120
#: The waits (s) before each read of origin's claim ref after its push, whatever the push said (v1 #2544): a slow
#: or timed-out push may have landed, and a forge or mirror may show it late. About 30 s with the reads themselves.
#: A full object name as ls-remote prints it.
_SHA: Final = re.compile(r'[0-9a-f]{40}')
_LANDING: tuple[float, ...] = (0.0, 1.0, 3.0, 6.0, 10.0)
#: Each read of origin goes through the retry door: its attempts, and the bound (s) on each.
_READ_ATTEMPTS: Final = 2
_READ_TIMEOUT_S: Final = 10
#: The narrow fetch of ONE branch whose tip is not here yet: the bound (s) on each attempt, and on all of them.
_FETCH_TIMEOUT_S: Final = 60
_FETCH_DEADLINE_S: Final = 150
#: What a read of origin that did not answer is told to do.
_READ_DOOR: Final = (
    'Door: check origin answers through the retry door (`python -m dev_lab.dev.netverb -- git ls-remote origin '
    '<ref>`), then run the same `python -m dev_lab.dev.task start` again'
)
#: The default lease of a claim: a branch with no push for this long may be taken (``[tasks] takeover_after``).
TAKEOVER_AFTER: Final = '2 h'

#: How a task is opened: the user's grant, then the door.
_OPEN_DOOR: Final = '`/task open <slug>` in the user prompt, then `python -m dev_lab.dev.task open <slug> "<goal>"`'
#: Opens the draft PR: ``(head, base, title) -> its URL``.
Opener = Callable[[str, str, str], str]
_START: Final = 'python -m dev_lab.dev.task start'


@dataclass(frozen=True, slots=True)
class Windows:
    """The declared takeover waits: for a branch held on this machine, and for one held elsewhere."""

    local: timedelta
    remote: timedelta


def _duration(table: Mapping[str, object], key: str, default: str) -> timedelta:
    """``[tasks] <key>`` as a duration with its unit (a bare number is refused by the family parser)."""
    return timedelta(seconds=parse(f'{LEDGER_TABLE}.{key}', str(table.get(key, default)), 'duration'))


def windows(table: object = None) -> Windows:
    """The family layer's ``[tasks] takeover_after`` / ``remote_takeover_after`` (*table* stands in for it)."""
    raw: object = machineconfig.machine().get(LEDGER_TABLE) if table is None else table
    found: Mapping[str, object] = cast('dict[str, object]', raw) if isinstance(raw, dict) else {}
    local = _duration(found, 'takeover_after', TAKEOVER_AFTER)
    return Windows(local, _duration(found, 'remote_takeover_after', f'{2 * local.total_seconds()} s'))


def _head_sha(listing: str, branch: str) -> str:
    """The sha an ``ls-remote --heads`` *listing* names for *branch*; ``''`` when no line names it.

    Only a ``<sha> TAB refs/heads/<branch>`` line counts: a forge or credential helper's warning (which :func:`_git`
    returns when stdout is empty) is no ref, else a missing claim reads as held and its refusal masks the push's
    own words (v1 #2544).
    """
    for line in listing.splitlines():
        sha, _, ref = line.strip().partition('	')
        if ref == f'refs/heads/{branch}' and _SHA.fullmatch(sha):
            return sha
    return ''


def _network(root: Path, phase: str, args: list[str], *, timeout: float, deadline_s: float | None = None) -> str:
    """``git <args>`` against origin through the retry door; its output, or a refusal naming *phase*, time and door.

    No read of origin waits unbounded or ends as a bare "timed out": a seat on a large repo saw the claim's fetch
    time out twice after 120 s with nothing said but that.
    """
    began = time.monotonic()
    report = run_network_verb(
        [_GIT, '-C', str(root), *args], attempts=_READ_ATTEMPTS, timeout=timeout,
        deadline=None if deadline_s is None else began + deadline_s,
    )  # fmt: skip
    if report.ok:
        return report.attempts[-1].output
    msg = (
        f"the claim's {phase} (`git {' '.join(args)}`) did not answer: {report.diagnosis.value} after "
        f'{time.monotonic() - began:.0f} s over {report.attempt_count} of {report.allowed_attempts} attempts; '
        f'nothing was claimed or pushed by it.\n{report.remedy}\n{_READ_DOOR}'
    )
    raise TaskRefused(msg)


def _tips(root: Path, phase: str, *branches: str) -> dict[str, str]:
    """Origin's sha of each of *branches* (``''`` when absent): ONE ``ls-remote`` naming only their refs."""
    refs = [f'refs/heads/{branch}' for branch in branches]
    listing = _network(root, phase, ['ls-remote', 'origin', *refs], timeout=_READ_TIMEOUT_S)
    return {branch: _head_sha(listing, branch) for branch in branches}


def _exists(root: Path, branch: str) -> bool:
    return bool(_tips(root, f'read of {branch}', branch)[branch])


def _fetch(root: Path, branch: str, tip: str = '') -> str:
    """``refs/remotes/origin/<branch>`` at origin's tip (*tip*, else read by :func:`_tips`); its ref.

    Nothing is fetched when the tip commit is already here. Otherwise only that branch's refspec is fetched -- no
    tags, no other ref, haves negotiated from its own tracking ref, no auto-maintenance -- since the claim needs
    only that one commit, and a full fetch of a repo with hundreds of branches outlasts any bound.
    """
    ref = f'refs/remotes/origin/{branch}'
    tip = tip or _tips(root, f'read of {branch}', branch)[branch]
    if not tip:
        msg = f'origin shows no {branch}.\nDoor: check the branch name and origin, then run the same command again'
        raise TaskRefused(msg)
    if _git(root, 'cat-file', '-e', f'{tip}^{{commit}}')[0] == 0:
        must(root, 'update-ref', ref, tip)
        return ref
    args = ['fetch', '--quiet', '--no-tags', '--no-auto-maintenance', '--no-write-fetch-head']
    if _git(root, 'rev-parse', '--verify', '-q', ref)[0] == 0:
        args.append(f'--negotiation-tip={ref}')
    _network(
        root, f'fetch of {branch}', [*args, 'origin', f'+refs/heads/{branch}:{ref}'],
        timeout=_FETCH_TIMEOUT_S, deadline_s=_FETCH_DEADLINE_S,
    )  # fmt: skip
    return ref


def _held(root: Path, branch: str) -> tuple[str, datetime]:
    """The holder of origin's *branch* (its tip's trailer, else saying there is none) and its tip's time."""
    ref = _fetch(root, branch)
    who = holder(root, ref) or 'no Lab-Session (its tip was committed outside a session)'
    return who, datetime.fromtimestamp(int(must(root, 'log', '-1', '--format=%ct', ref)), UTC)


def _held_remote(root: Path, branch: str) -> tuple[str, datetime]:
    """:func:`_held` writing no ref: origin's tip by ``ls-remote``, judged only when that commit is already here."""
    tip = _origin_tip(root, branch)
    if _git(root, 'cat-file', '-e', f'{tip}^{{commit}}')[0] != 0:
        return 'unknown (its tip is not fetched; a dry run fetches nothing)', datetime.fromtimestamp(0, UTC)
    who = holder(root, tip) or 'no Lab-Session (its tip was committed outside a session)'
    return who, datetime.fromtimestamp(int(must(root, 'log', '-1', '--format=%ct', tip)), UTC)


def _when(moment: datetime) -> str:
    return moment.strftime('%Y-%m-%d %H:%M UTC')


def _wait(left: timedelta) -> str:
    hours, minutes = divmod(max(1, -(-int(left.total_seconds()) // 60)), 60)
    return f'{hours} h {minutes} min' if hours else f'{minutes} min'


def claim(
    cwd: Path, target: str, *, take: bool, opener: Opener | None = None, dry_run: bool = False,
    source_only: bool = False,
) -> str:  # fmt: skip
    """``task start [--take] <slug>/<feature>``: the task must be open in the ledger, then :func:`start` from *cwd*.

    A NEW claim of the umbrella task must pass its feature rule (:func:`dev_lab.dev.taskmodules.umbrella_refusal`).
    Only ``<slug>/integration`` is claimed; any other feature is a LOCAL lane (:func:`_lane`, D103). *dry_run*
    validates only (:func:`planned`) and writes nothing: no branch, worktree, push or PR.
    """
    slug, _, feature = target.partition('/')
    if not slug or not feature or '/' in feature:
        msg = f'{target!r} is no <slug>/<feature>: <slug>/integration claims pr/<slug>/integration, any other a lane'
        raise TaskRefused(msg)
    try:
        task_in(ledger(), slug_of(slug))
    except ValueError as closed:
        msg = f'{closed}: a branch claims a feature of an OPEN task.\nDoor: {_OPEN_DOOR}'
        raise TaskRefused(msg) from None
    if (base := integration(cwd)) is None:
        msg = f'{cwd.as_posix()} declares no integration branch to cut a claim from.\nDoor: run it in a family checkout'
        raise TaskRefused(msg)
    if not take and (why := umbrella_refusal(ledger(), slug, feature)):
        raise TaskRefused(why)
    if take and source_only:
        msg = '--source-only is for a new worktree. Door: omit it on --take to preserve the claimed lane.'
        raise TaskRefused(msg)
    if not integration_leaf(feature):
        return _lane(cwd, slug, feature, take=take, dry_run=dry_run, source_only=source_only)
    if dry_run:
        plan = planned(cwd, slug, feature, base=base, take=take)
        return f'{plan}; source-only worktree' if source_only else plan
    return start(cwd, slug, feature, base=base, opener=opener or _draft(cwd), take=take, source_only=source_only)


def _lane(root: Path, slug: str, feature: str, *, take: bool, dry_run: bool, source_only: bool) -> str:
    """``task start <slug>/<feature>``: a LOCAL lane cut from origin's ``pr/<slug>/integration``; what was done.

    The lane ``lane/<slug>/<feature>`` gets its worktree; nothing is pushed and no PR opened (D103: only the
    integration branch lives on origin), and the result ends with the door that folds the lane into it.
    """
    head, lane = default_head(slug), f'{LANE_PREFIX}{slug}/{feature}'
    if take:
        msg = f'{lane} is a local lane: there is nothing to take over.\nDoor: `{_START} {slug}/{feature}`'
        raise TaskRefused(msg)
    where = place_for(root, lane)
    if _git(root, 'rev-parse', '--verify', '-q', f'refs/heads/{lane}')[0] == 0 or where.exists():
        msg = f'{lane} or {where.as_posix()} already exists.\nDoor: work there, or merge or delete it (MERGE-OR-DELETE)'
        raise TaskRefused(msg)
    if not (tip := _tips(root, f'read of {head}', head)[head]):
        msg = f'origin shows no {head} to cut the lane {lane} from.\nDoor: `{_START} {slug}/integration`'
        raise TaskRefused(msg)
    if dry_run:
        return f'[task] would cut the local lane {lane} from origin/{head} ({tip[:12]}), worktree {where.as_posix()}'
    add_worktree(root, where, '--no-track', '-b', lane, str(where), _fetch(root, head, tip), source_only=source_only)
    wire_claim(where, lane, f'work in {where.as_posix()}')
    return (
        f'[task] cut the local lane {lane} from origin/{head} in {where.as_posix()}; nothing pushed, no PR (only '
        f'{head} is published, D103). When it is done:\n{fold_door(lane, head)}'
    )


def planned(
    root: Path, slug: str, feature: str, *, base: str, take: bool = False,
    now: datetime | None = None, policy: Windows | None = None, env: Mapping[str, str] | None = None,
) -> str:  # fmt: skip
    """What :func:`start` WOULD do, after its read-only checks (``ls-remote``, local refs); it writes nothing."""
    branch = f'{PREFIX}{slug}/{feature}'
    place = place_for(root, branch)
    if take:
        _take_check(root, branch, now or datetime.now(UTC), policy or windows(), current(env), fetch=False)
        here = worktree_of(root, branch) or place
        return f'[task] would take over {branch} from origin and continue in {here.as_posix()}'
    if _exists(root, branch):
        msg = (
            f'{branch} is already on origin: it is claimed.\nDoor: claim another feature, or take this one over once '
            f'its lease lapses: `python -m dev_lab.dev.task start --take {branch.removeprefix(PREFIX)}`'
        )
        raise TaskRefused(msg)
    stale = ''
    if _git(root, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}')[0] == 0:
        if not _stale(root, branch, f'refs/remotes/origin/{base}'):
            raise TaskRefused(_unlanded(branch, base))
        stale, place = f' (fast-forwarding the stale local {branch})', worktree_of(root, branch) or place
    elif place.exists():
        msg = f'{place.as_posix()} already exists.\nDoor: remove that stale directory, then claim'
        raise TaskRefused(msg)
    return (
        f'[task] would claim {branch}{stale}: cut from {base}, worktree {place.as_posix()}, push to origin, '
        f'open draft PR "{slug}: {feature}" against {base}'
    )


def _draft(cwd: Path) -> Opener:
    """The default opener: a DRAFT PR on the checkout's forge (DRAFT-UNTIL-READY)."""
    client = client_for(cwd)
    return lambda head, base, title: client.pr_create(title, f'Claims `{head}`.', head=head, base=base, draft=True).url


def start(
    root: Path, slug: str, feature: str, *, base: str, opener: Opener, take: bool = False,
    now: datetime | None = None, policy: Windows | None = None, env: Mapping[str, str] | None = None,
    source_only: bool = False,
) -> str:  # fmt: skip
    """Claim (with *take*: take over) ``pr/<slug>/<feature>`` from the checkout at *root*; what was done.

    *base* is the integration branch the claim is cut from; *opener* opens the draft PR; *env* stands in for this
    process's session environment (:func:`dev_lab.dev.labsession.trailers`).
    """
    branch = f'{PREFIX}{slug}/{feature}'
    me = current(env)
    if take:
        return _take(root, branch, now or datetime.now(UTC), policy or windows(), me)
    tips = _tips(root, 'pre-claim read (the feature ref, and the integration tip to cut from)', branch, base)
    if tips[branch]:
        held = _fetch(root, branch, tips[branch])
        if me and holder(root, held) == me:  # a rerun after a kill past the push: our own claim
            resumed = _take(root, branch, now or datetime.now(UTC), policy or windows(), me, source_only=source_only)
            return f'{resumed}\n{_draft_door(branch, base, f"{slug}: {feature}", "if its draft PR is missing")}'
        raise TaskRefused(_refusal(root, branch))
    tip = _fetch(root, base, tips[base])
    sha, place = _local_claim(root, branch, me, tip)
    if not sha:
        text = '\n'.join([f'chore(claim): {slug}/{feature}', '', *trailers(env)])  # + the stage's stamps
        sha = must(root, 'commit-tree', f'{tip}^{{tree}}', '-p', tip, '-m', stamped_message(root, text, TaskRefused))
        _point(root, branch, sha)
    code, said = _push(root, branch)
    if (seen := _landed(root, branch)) != sha:  # the sha carries our Lab-Session trailer: equal sha, our claim
        _git(root, 'branch', '-q', '-D', branch)  # it holds only the empty claim commit; no worktree exists yet
        raise TaskRefused(_refusal(root, branch, detail=_last(said)) if seen else _unpushed(branch, code, said))
    must(root, 'update-ref', f'refs/remotes/origin/{branch}', sha)
    must(root, 'branch', '-q', f'--set-upstream-to=origin/{branch}', branch)
    if worktree_of(root, branch) is None:
        add_worktree(root, place, str(place), branch, source_only=source_only)
    wire_claim(place, branch, f'rerun `python -m dev_lab.dev.task start {branch.removeprefix(PREFIX)}`')
    title = f'{slug}: {feature}'
    try:
        url = opener(branch, base, title)
    except Exception as failed:  # any opener: the claim stands complete, only its draft is missing
        msg = (
            f'{branch} is claimed and its worktree is {place.as_posix()}, but its draft PR did not open: {failed}.\n'
            f'{_draft_door(branch, base, title, "open it")}'
        )
        raise TaskRefused(msg) from failed
    return f'[task] claimed {branch} (draft PR {url}); work in {place.as_posix()}'


def _draft_door(branch: str, base: str, title: str, when: str) -> str:
    return f'Door: {when}, `python -m dev_lab.dev.forge pr create --head {branch} --base {base} --title "{title}"`'


def _stale(root: Path, branch: str, base: str) -> bool:
    """Whether the local *branch* holds nothing *base* lacks: a landed task's leftover, fast-forwarded (O78)."""
    return _git(root, 'merge-base', '--is-ancestor', f'refs/heads/{branch}', base)[0] == 0


def _unlanded(branch: str, base: str) -> str:
    """The refusal of a local *branch* holding work *base* lacks, with the door that keeps that work."""
    lane = f'{LANE_PREFIX}{branch.removeprefix(PREFIX)}-unlanded'
    return (
        f'{branch} already exists as a local branch here, holding commits {base} lacks.\nDoor: keep them on a lane '
        f'(`git branch -m {branch} {lane}`), claim again, then fold the lane in (`git merge {lane}`)'
    )


def _point(root: Path, branch: str, sha: str) -> None:
    """The local *branch* at the claim *sha*: made, or a stale one fast-forwarded (in its worktree when checked out)."""
    if (here := worktree_of(root, branch)) is None:
        must(root, 'branch', '-q', '-f', branch, sha)
    else:
        must(here, 'merge', '--ff-only', '-q', sha)


def _local_claim(root: Path, branch: str, me: str, base: str) -> tuple[str, Path]:
    """A claim a killed run left here unpushed: its sha (``''`` when none) and the place of its worktree-to-be.

    A local *branch* the *base* already holds (:func:`_stale`) is no claim: it is fast-forwarded to the new one.
    """
    code, sha = _git(root, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}')
    here = worktree_of(root, branch)
    place = here or place_for(root, branch)
    if here is None and place.exists():
        msg = (
            f'{place.as_posix()} already exists and git lists no worktree there (an orphan of an earlier claim).\n'
            'Door: `python -m dev_lab.dev.worktrees --reap-orphans` (it records any unreachable work first), then '
            'claim again'
        )
        raise TaskRefused(msg)
    if code != 0 or _stale(root, branch, base):
        return '', place
    if not me or holder(root, sha) != me:
        raise TaskRefused(_unlanded(branch, base))
    return sha, place


def _push(root: Path, branch: str) -> tuple[int, str]:
    """The claim push from *root*, as itself, through the retry door; a timeout is exit 124, never a raise.

    From the checkout running the command, never the task's worktree: that is made only once the claim landed, since
    a fresh worktree of a native repo has no venv for the push gates (dev-lab #1472). The push hands this
    interpreter to the hooks as ``LAB_PYTHON``: the one that runs this command imports dev_lab, so a checkout with
    no venv of its own borrows it rather than an older recorded one (v1 #2376).
    """
    refuse_if_dry(f'the claim push of {branch}')
    report = run_network_verb(
        [_GIT, '-C', str(root), 'push', 'origin', f'refs/heads/{branch}:refs/heads/{branch}'],
        timeout=_PUSH_TIMEOUT_S, env=child_env({PYTHON_ENV: sys.executable}),
    )  # fmt: skip
    output = report.attempts[-1].output.strip() if report.attempts else ''
    if report.ok:
        return 0, output
    return (124 if report.diagnosis is Diagnosis.TIMED_OUT else report.returncode or 1), output or report.remedy


def _last(said: str) -> str:
    return said.splitlines()[-1] if said else ''


def _origin_tip(root: Path, branch: str) -> str:
    """The sha origin shows for *branch*, read through the retry door; ``''`` when it shows none."""
    report = run_network_verb(
        [_GIT, '-C', str(root), 'ls-remote', '--heads', 'origin', f'refs/heads/{branch}'],
        attempts=_READ_ATTEMPTS, timeout=_READ_TIMEOUT_S,
    )  # fmt: skip
    return _head_sha(report.attempts[-1].output, branch) if report.ok and report.attempts else ''


def _landed(root: Path, branch: str) -> str:
    """Origin's sha for the just-pushed *branch*, read once per :data:`_LANDING` wait until it shows one."""
    for wait in _LANDING:
        time.sleep(wait)
        if seen := _origin_tip(root, branch):
            return seen
    return ''


def _unpushed(branch: str, code: int, said: str) -> str:
    """Why the claim push did not land (origin shows no ref after every read), and its door; nothing was kept."""
    again = f'`python -m dev_lab.dev.task start {branch.removeprefix(PREFIX)}`'
    if code != 0:
        return (
            f'the claim push of {branch} failed and origin shows no {branch} after {len(_LANDING)} reads, so '
            f'nothing was claimed and no branch, worktree or PR was kept:\n'
            f'{said}\nDoor: clear what the push names above, then claim again: {again}'
        )
    return (
        f'origin does not show {branch} at the claim commit after {len(_LANDING)} reads, though its push exited 0 '
        f'({said or "no output"}); no branch, worktree or PR was kept here.\nDoor: claim again, {again}; if the ref '
        f'appears on origin meanwhile, it is your own claim: `python -m dev_lab.dev.task start --take '
        f'{branch.removeprefix(PREFIX)}` resumes it at once'
    )


def _refusal(root: Path, branch: str, *, detail: str = '') -> str:
    who, since = _held(root, branch)
    pushed = f' (the push: {detail})' if detail else ''
    return (
        f'{branch} is claimed: held by {who} since {_when(since)}, its tip{pushed}.\n'
        f'Door: claim another feature (`python -m dev_lab.dev.task start <slug>/<feature>`), or take this one over '
        f'once its lease lapses: `python -m dev_lab.dev.task start --take {branch.removeprefix(PREFIX)}`'
    )


def _take_check(root: Path, branch: str, now: datetime, policy: Windows, me: str, *, fetch: bool = True) -> str:
    """The holder of *branch* once a takeover by *me* is admitted; *fetch* False reads origin with ``ls-remote``."""
    if not _exists(root, branch):
        msg = (
            f'{branch} is not on origin: there is nothing to take over.\n'
            f'Door: claim it, `python -m dev_lab.dev.task start {branch.removeprefix(PREFIX)}`'
        )
        raise TaskRefused(msg)
    who, since = _held(root, branch) if fetch else _held_remote(root, branch)
    here = worktree_of(root, branch)
    window, where = (policy.local, 'on this machine') if here else (policy.remote, 'on another machine')
    own = bool(me) and who == me  # the session id owns the claim; the machine only picks another's window
    if not own and (age := now - since) < window:
        msg = (
            f'{branch} is held by {who} {where}, last pushed {_when(since)}: it may be taken over after {window} '
            f'without a push, {_wait(window - age)} from now.\nDoor: ask its holder to push and hand it over, or '
            f'claim another feature of the task'
        )
        raise TaskRefused(msg)
    return who


def _take(root: Path, branch: str, now: datetime, policy: Windows, me: str, *, source_only: bool = False) -> str:
    who = _take_check(root, branch, now, policy, me)
    own = bool(me) and who == me
    here = worktree_of(root, branch)
    if here is None:
        here = place_for(root, branch)
        if _git(root, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}')[0] == 0:
            add_worktree(root, here, str(here), branch, source_only=source_only)
        else:
            add_worktree(root, here, '-b', branch, str(here), f'refs/remotes/origin/{branch}', source_only=source_only)
    elif source_only and not nativelane.opted_out(here):
        msg = (
            f'{branch} already has a build-enabled worktree at {here.as_posix()}; --source-only cannot prevent its '
            'creation-time build retroactively.\n'
            f'Door: resume without --source-only, or explicitly run python -m dev_lab.dev.nativelane off "{here}" '
            'before resuming.'
        )
        raise TaskRefused(msg)
    wire_claim(here, branch, f'rerun `python -m dev_lab.dev.task start --take {branch.removeprefix(PREFIX)}`')
    must(here, 'branch', '-q', f'--set-upstream-to=origin/{branch}', branch)
    code, said = _git(here, 'merge', '--ff-only', '-q', f'refs/remotes/origin/{branch}')
    if code != 0:
        msg = (
            f'{branch} in {here.as_posix()} diverged from origin ({said}): a takeover only fast-forwards.\n'
            f'Door: merge origin/{branch} there (never force), then push'
        )
        raise TaskRefused(msg)
    if own:
        return f'[task] resumed {branch}, your own claim; continue in {here.as_posix()}'
    return f'[task] took over {branch} from {who}; continue in {here.as_posix()} (your next commit records the handoff)'
