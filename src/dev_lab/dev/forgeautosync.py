"""AUTO-SYNC: the forge merges integration INTO a ``pr/*`` head only when its lock alone conflicts, never when behind.

A head that is merely behind is LEFT ALONE: the merge decision trial-merges every head against the current
integration tip, so being behind blocks nothing, and every new head restarts every ``tests/<part>`` -- syncing
each behind head on each integration move kept every PR's tests from ever finishing (user report 2026-11-06).
The one conflict the machine resolves is ``uv.lock`` (relocked); any other conflict is the owner's. So no PR waits
for a hand ``forge sync`` it needs, and none is restarted by one it does not.

User ruling 2026-10-21: integration is an automatic mechanism; an integrator cannot hand-merge every PR whose base
moved. On wherever the forge merges PRs (``[tool.dev_lab.integrator] pr_merges_since``; no switch of its own),
the integration step of ``forge serve`` (:func:`dev_lab.dev.forgeintegration.tick`, given its host) asks
:func:`plan` of each open PR into integration that the forge did not merge this tick, and :func:`sync` carries
out a ``sync`` plan:

* a head whose trial merge with ``origin/<integration>`` conflicts in the lock alone is merged with it in a
  worktree under the repository's git directory -- a MERGE COMMIT on the head (first parent the head,
  ``Merged-Branch: <integration>``), never a rebase or a force -- and pushed under the head's own name, so
  origin's compare-and-swap refuses it if the author pushed meanwhile. The new head gets its parts by the normal
  path;
* its conflicted lock is relocked through the dependency door
  (:func:`dev_lab.dev.relock.door_upgrade`, the one writer of a lock) and the same staleness reading as
  the relock (:func:`dev_lab.dev.lockcheck.stale`) -- inside the merge commit, so no hand relock follows;
* a sync never rolls a lane back: every git pin both sides hold is carried to the side whose pin contains the
  other (:func:`dev_lab.dev.syncpins.carry`), and two pins that diverged refuse the sync (:data:`PINS`);
* the merge passes the merge audit (:func:`dev_lab.dev.mergeaudit.judge`) before it is committed, and the
  commit runs the repository's hooks (``MERGE-DEVIATIONS-NAMED``).

It REFUSES, naming why once in the head's :data:`CONTEXT` status and the PR's integration comment
(each sentence below is a module constant, said nowhere else):

* :data:`CONFLICTED` -- a textual conflict outside the lock is never resolved by the machine;
* :data:`STACKED` -- the head holds another open PR's unmerged head: it waits behind that PR, and is synced
  once that one merges (its commits then are integration's);
* :data:`QUIET` -- a head committed inside the declared ``auto_sync_quiet`` (default ``"10 min"``): a live
  author is not raced;
* :data:`NOT_EPHEMERAL` -- a head outside ``[tool.dev_lab.branchset] ephemeral`` is the author's branch;
* :data:`PINS` -- a git pin the two sides moved apart, or whose ancestry could not be read;
* :data:`AUDIT`, :data:`RELOCK`, :data:`LOCAL_BRANCH`, :data:`PUSH` -- the merge, relock or push could not finish.

ONCE PER INTEGRATION TIP. Every outcome is a status on the head naming the tip it was judged against, and a head
carrying one for the current tip is left alone (:func:`attempted`); a claim (``pending``) keeps N serving hosts
to one, and a claim older than :data:`CLAIM_STALE` is presumed dead. A new tip earns one new attempt.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.branchset import BranchSetNotDeclared, declared_branchset
from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.forgenotice import duration
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.labsession import machine_env
from dev_lab.dev.lockcheck import FRESHENED, LOCK, mount_submodules, refreshable, stale
from dev_lab.dev.mergeaudit import MergeAuditError, judge
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.relock import door_upgrade
from dev_lab.dev.sessionbranch import MERGED_BRANCH
from dev_lab.dev.syncpins import Ancestry, ancestor, carry
from dev_lab.dev.trialmerge import contains, shares_unmerged, trial

if TYPE_CHECKING:
    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client
    from dev_lab.dev.lanepolicy import Policy
    from dev_lab.dev.netverb import Report

__all__ = [
    'AUDIT', 'CLAIM_STALE', 'CONFLICTED', 'CONTEXT', 'LOCAL_BRANCH', 'NOT_EPHEMERAL', 'PINS', 'PUSH', 'QUIET', 'RELOCK',
    'STACKED', 'Open', 'Plan', 'SyncRefused', 'attempted', 'claim', 'merge_message', 'outcome', 'plan', 'quiet_after',
    'relocked_tree', 'step', 'sync',
]  # fmt: skip

#: The commit-status context an auto-sync outcome (or claim) is posted in, on the head it judged.
CONTEXT: Final = 'integration/sync'

#: The refusals, each said once, here.
CONFLICTED: Final = 'conflicts with {integration} in {paths}: the machine resolves no conflict -- merge it by hand'
STACKED: Final = 'waits behind #{number} ({branch}), whose commits it holds: synced once that one merges'
QUIET: Final = 'its head was committed inside auto_sync_quiet {quiet}: a live author is not raced'
NOT_EPHEMERAL: Final = '{branch} is not an ephemeral head ([tool.dev_lab.branchset] ephemeral): never synced'
AUDIT: Final = 'the merge audit refuses the machine merge: {problems}'
RELOCK: Final = 'the lock could not be relocked: {why}'
PINS: Final = 'the lock would roll a pin back: {why}'
LOCAL_BRANCH: Final = 'a local branch {branch} exists on this host: its owner pushes it'
PUSH: Final = 'the push of {branch} failed: {why}'

#: How old a claim grows before another host may take the head over: above the door's own resolution time.
CLAIM_STALE: Final = timedelta(hours=1)
#: The default ``auto_sync_quiet``.
DEFAULT_QUIET: Final = '10 min'

_CLAIMED: Final = 'claimed by'
_CLAIM: Final = re.compile(rf'^{_CLAIMED} \S+ at (?P<at>\S+) for (?P<tip>[0-9a-f]+)')
_TIP: Final = re.compile(r'\bat ([0-9a-f]{12})\b')
_SHORT: Final = 12


class SyncRefused(OSError):
    """A sync that could not be carried; its message is one of the module's refusals."""


@dataclass(frozen=True)
class Open:
    """Another open PR into integration: its number, head branch and head commit."""

    number: int
    branch: str
    head: str


@dataclass(frozen=True)
class Plan:
    """What auto-sync does with one head: ``skip`` (nothing to do or already tried), ``sync``, or ``refuse``."""

    action: str
    reason: str = ''


def quiet_after(policy: Policy) -> timedelta:
    """*policy*'s ``auto_sync_quiet`` as a :class:`timedelta`; a bare number or a non-duration is refused naming it."""
    return duration('auto_sync_quiet', policy.auto_sync_quiet)


#: How the machine resolves the one conflict it may (MERGE-RESOLUTION-DECLARED): integration's lock, relocked.
LOCK_RESOLUTION: Final = (
    f"{LOCK}: newer-structure -- integration's lock, relocked through the dependency door, "
    'each git pin carried to the side that contains the other'
)


def merge_message(policy: Policy, branch: str, tip: str, *, lock_conflicted: bool = False) -> str:
    """The machine merge's message: a subject, the lock's declared resolution if it conflicted, ``Merged-Branch``."""
    declared = f'{LOCK_RESOLUTION}\n\n' if lock_conflicted else ''
    return (
        f'chore(merge): {policy.integration} at {tip[:_SHORT]} into {branch}\n\n'
        f'Synced by the forge (dev_lab.dev.forgeautosync).\n\n{declared}{MERGED_BRANCH}: {policy.integration}\n'
    )


def outcome(state: str, tip: str, text: str) -> tuple[str, str]:
    """The ``(state, description)`` an outcome is posted as: it names the tip it was judged against."""
    return state, f'at {tip[:_SHORT]}: {text}'


def attempted(status: CommitStatus | None, tip: str, now: datetime) -> bool:
    """Whether the head carrying *status* was already synced, refused or claimed for integration tip *tip*."""
    if status is None:
        return False
    if (claim := _CLAIM.match(status.description)) is not None:
        try:
            fresh = now - datetime.fromisoformat(claim['at']) < CLAIM_STALE
        except ValueError:
            fresh = False  # an unreadable claim cannot hold a head forever
        return fresh and tip.startswith(claim['tip'])
    found = _TIP.match(status.description)
    return found is not None and tip.startswith(found.group(1))


def claim(host: str, tip: str, now: datetime) -> str:
    """The ``pending`` description a host posts before it syncs: every other host skips the head."""
    return f'{_CLAIMED} {host} at {now.isoformat(timespec="seconds")} for {tip[:_SHORT]}, syncing'


def _git(root: Path, *argv: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *argv], capture_output=True, text=True, encoding='utf-8', errors='replace',
        check=False, timeout=_GIT_TIMEOUT_S, env=machine_env(root),  # a machine merge is the forge's, no session's
    )  # fmt: skip
    return done.returncode, (done.stdout + done.stderr).strip()


def _must(root: Path, *argv: str) -> str:
    code, out = _git(root, *argv)
    if code != 0:
        msg = f'git {" ".join(argv[:2])} failed in {root}: {out}'
        raise SyncRefused(msg)
    return out


def plan(
    root: Path,
    policy: Policy,
    *,
    branch: str,
    head: str,
    ephemeral: bool,
    others: Sequence[Open],
    status: CommitStatus | None,
    now: datetime,
) -> Plan:
    """What auto-sync does with PR head *branch* at *head*, read from the object store alone; writes nothing."""
    base = f'refs/remotes/origin/{policy.integration}'
    tip = _must(root, 'rev-parse', '--verify', f'{base}^{{commit}}')
    if contains(root, head, tip):
        return Plan('skip')
    if attempted(status, tip, now):
        return Plan('skip', status.description if status is not None else '')
    age = now - datetime.fromtimestamp(int(_must(root, 'show', '-s', '--format=%ct', head)), UTC)
    conflicts = trial(root, tip, head).conflicts
    if not conflicts:
        return Plan('skip')  # merely behind: the merge decision trial-merges it, a sync would only restart its parts
    if ephemeral and age < quiet_after(policy):
        return Plan('skip', QUIET.format(quiet=policy.auto_sync_quiet))
    refused = _refusal(root, policy, branch=branch, head=head, tip=tip, ephemeral=ephemeral, others=others,
                       conflicts=conflicts)  # fmt: skip
    return Plan('sync') if refused is None else Plan('refuse', refused)


def _refusal(
    root: Path,
    policy: Policy,
    *,
    branch: str,
    head: str,
    tip: str,
    ephemeral: bool,
    others: Sequence[Open],
    conflicts: Sequence[str],
) -> str | None:
    """Why the head may not be synced for tip *tip* at all: not ephemeral, stacked, or conflicting."""
    if not ephemeral:
        return NOT_EPHEMERAL.format(branch=branch)
    for other in others:
        if other.head != head and shares_unmerged(root, head, other.head, tip):
            return STACKED.format(number=other.number, branch=other.branch)
    if outside := [path for path in conflicts if path != LOCK]:
        paths = ', '.join(f'`{path}`' for path in outside)
        return CONFLICTED.format(integration=policy.integration, paths=paths)
    return None


@contextlib.contextmanager
def _worktree(root: Path, branch: str, head: str) -> Iterator[Path]:
    """A worktree of *root* on a local branch *branch* at *head*, with its submodules; branch and tree removed after.

    A LOCAL branch, so the push publishes ``refs/heads/<branch>`` from ``refs/heads/<branch>``
    (PUBLISH-IS-THE-LOCAL-REF); one that already exists here is an author's, and is refused, never reset.
    """
    if _git(root, 'rev-parse', '--verify', '--quiet', f'refs/heads/{branch}')[0] == 0:
        raise SyncRefused(LOCAL_BRANCH.format(branch=branch))
    common = Path(_must(root, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    tree = common / 'autosync' / head[:_SHORT]
    _git(root, 'worktree', 'remove', '--force', str(tree))
    _must(root, 'worktree', 'add', '-q', '-b', branch, str(tree), head)
    try:
        mount_submodules(root, tree)
        yield tree
    finally:
        _git(root, 'worktree', 'remove', '--force', str(tree))
        _git(root, 'branch', '-D', branch)


def _push(tree: Path, branch: str) -> None:
    report = run_network_verb([_GIT, 'push', 'origin', f'refs/heads/{branch}'], cwd=tree, timeout=300)
    if not report.ok:
        raise SyncRefused(PUSH.format(branch=branch, why=report.remedy))


def _relock(
    tree: Path,
    *,
    conflicted: bool,
    resolve: Callable[[Path], Report] | None,
    upgrade: Callable[[Path], int],
    integration_side: str = '--theirs',
) -> None:
    if conflicted:  # integration's lock (*integration_side* of the merge), then the door resolves the merge
        _must(tree, 'checkout', integration_side, '--', LOCK)
        _must(tree, 'add', '--', LOCK)
    found = stale(tree) if resolve is None else stale(tree, resolve=resolve)
    if not conflicted and not found:
        return
    if unrun := [line for line in found if not refreshable(line)]:
        raise SyncRefused(RELOCK.format(why='; '.join(unrun)))
    if (exited := upgrade(tree)) != 0:
        raise SyncRefused(RELOCK.format(why=f'the dependency door exited {exited}'))
    _must(tree, 'add', '--', *(path for path in FRESHENED if (tree / path).is_file()))


def _carry_pins(root: Path, tree: Path, head: str, tip: str, ancestry: Ancestry | None) -> None:
    """Carry every git pin of the merged lock to the newer of *head*'s and *tip*'s; refuse a diverged one."""
    lock = tree / LOCK
    (head_code, ours), (tip_code, theirs) = _git(root, 'show', f'{head}:{LOCK}'), _git(root, 'show', f'{tip}:{LOCK}')
    if head_code or tip_code or not lock.is_file():
        return  # a side with no lock pins nothing to roll back
    if ancestry is None:
        ancestry = ancestor(Path(_must(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')) / 'syncpins')
    merged = lock.read_text(encoding='utf-8')
    try:
        carried = carry(ours, theirs, merged, ancestry)
    except (OSError, ValueError) as why:
        _git(tree, 'merge', '--abort')
        raise SyncRefused(PINS.format(why=why)) from why
    if carried != merged:
        lock.write_text(carried, encoding='utf-8', newline='')
        _must(tree, 'add', '--', LOCK)


def sync(
    root: Path,
    policy: Policy,
    *,
    branch: str,
    head: str,
    resolve: Callable[[Path], Report] | None = None,
    upgrade: Callable[[Path], int] = door_upgrade,
    push: Callable[[Path, str], None] = _push,
    ancestry: Ancestry | None = None,
) -> str:
    """Merge ``origin/<integration>`` into *branch* at *head*, relock, audit, commit and push; the new head.

    *resolve*, *upgrade*, *push* and *ancestry* (a pin's ancestry, default each dependency's own repository) are
    seams a test plants.
    """
    base = f'refs/remotes/origin/{policy.integration}'
    tip = _must(root, 'rev-parse', '--verify', f'{base}^{{commit}}')
    with _worktree(root, branch, head) as tree:
        _git(tree, 'merge', '--no-ff', '--no-commit', tip)
        unmerged = _must(tree, 'diff', '--name-only', '--diff-filter=U').split()
        message = merge_message(policy, branch, tip, lock_conflicted=LOCK in unmerged)
        if [path for path in unmerged if path != LOCK]:
            _git(tree, 'merge', '--abort')
            paths = ', '.join(f'`{path}`' for path in unmerged)
            raise SyncRefused(CONFLICTED.format(integration=policy.integration, paths=paths))
        _relock(tree, conflicted=LOCK in unmerged, resolve=resolve, upgrade=upgrade)
        _carry_pins(root, tree, head, tip, ancestry)
        merged = _must(tree, 'write-tree')
        try:
            problems = judge(root, [head, tip], merged, message, roots=policy.test_roots, label=branch)
        except MergeAuditError as error:
            problems = (str(error),)
        if problems:
            _git(tree, 'merge', '--abort')
            raise SyncRefused(AUDIT.format(problems='; '.join(problems)))
        title, _, body = message.partition('\n\n')
        _must(tree, 'commit', '-q', '-m', title, '-m', body.strip())
        new = _must(tree, 'rev-parse', 'HEAD')
        push(tree, branch)
    return new


def relocked_tree(
    root: Path,
    tip: str,
    head: str,
    *,
    resolve: Callable[[Path], Report] | None = None,
    upgrade: Callable[[Path], int] = door_upgrade,
    ancestry: Ancestry | None = None,
) -> str:
    """The tree of ``merge(tip, head)`` whose conflict in the lock ALONE is relocked (D125 (d)).

    The same door as :func:`sync` -- integration's lock, relocked through the dependency door, every git pin carried
    to the newer side -- with integration the FIRST parent, as a merge into integration has it; nothing is committed
    or pushed. Raises :class:`SyncRefused` naming any other conflict, a relock or a pin it could not resolve.
    """
    common = Path(_must(root, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    tree = common / 'relocked' / head[:_SHORT]
    _git(root, 'worktree', 'remove', '--force', str(tree))
    _must(root, 'worktree', 'add', '-q', '--detach', str(tree), tip)
    try:
        mount_submodules(root, tree)
        _git(tree, 'merge', '--no-ff', '--no-commit', head)
        unmerged = _must(tree, 'diff', '--name-only', '--diff-filter=U').split()
        if [path for path in unmerged if path != LOCK]:
            paths = ', '.join(f'`{path}`' for path in unmerged)
            raise SyncRefused(CONFLICTED.format(integration=tip[:_SHORT], paths=paths))
        _relock(tree, conflicted=LOCK in unmerged, resolve=resolve, upgrade=upgrade, integration_side='--ours')
        _carry_pins(root, tree, head, tip, ancestry)
        return _must(tree, 'write-tree')
    finally:
        _git(tree, 'merge', '--abort')
        _git(root, 'worktree', 'remove', '--force', str(tree))


def _ephemeral(root: Path, branch: str) -> bool:
    try:
        return declared_branchset(root).is_ephemeral(branch)
    except BranchSetNotDeclared:
        return False


def step(
    root: Path,
    client: Client,
    policy: Policy,
    *,
    branch: str,
    number: int,
    head: str,
    others: Sequence[Open],
    host: str,
    now: datetime,
    run: Callable[..., str] = sync,
) -> str | None:
    """Auto-sync PR *number* (*branch* at *head*) once for the current integration tip; the line its comment says.

    ``None`` when there is nothing to say (the head already holds integration). Every outcome is posted on the
    head in :data:`CONTEXT`, naming the tip, so a second tick on the same tip runs nothing.
    """
    latest = next((one for one in status_list(client, head) if one.context == CONTEXT), None)
    found = plan(
        root, policy, branch=branch, head=head, ephemeral=_ephemeral(root, branch), others=others,
        status=latest, now=now,
    )  # fmt: skip
    if found.action == 'skip':
        return f'auto-sync: {found.reason}' if found.reason else None
    tip = _must(root, 'rev-parse', '--verify', f'refs/remotes/origin/{policy.integration}^{{commit}}')
    if found.action == 'refuse':
        state, description = outcome('failure', tip, found.reason)
        status_post(client, head, context=CONTEXT, state=state, description=description)
        return f'auto-sync: {description}'
    status_post(client, head, context=CONTEXT, state='pending', description=claim(host, tip, now))
    try:
        new = run(root, policy, branch=branch, head=head)
    except SyncRefused as refused:
        state, description = outcome('failure', tip, str(refused))
        status_post(client, head, context=CONTEXT, state=state, description=description)
        return f'auto-sync: {description}'
    state, description = outcome('success', tip, f'synced as {new[:_SHORT]}')
    status_post(client, head, context=CONTEXT, state=state, description=description)
    return (
        f'auto-sync: merged `{policy.integration}` at {tip[:_SHORT]} into #{number} as {new[:_SHORT]}; its parts follow'
    )


__provenance__ = ('original',)
