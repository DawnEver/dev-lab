"""The LOCAL WORKTREE CLEANUP DOOR: ``python -m dev_lab.dev.worktrees [--root R] [--prune [--limit N]]``.

User rulings 2026-10-04 (AUTO-MODE-RUNS-THE-DOORS): local cleanup is a checked door an agent may run
unattended and nothing here pushes or touches origin. D31 (2026-11-17): the work is what git
tracks plus every untracked, not-ignored file; only what git IGNORES goes with the tree. User ruling
2026-11-12: reclaiming useless trees is a REQUIRED part of the workflow, so a reclaimable tree's run outputs
move home, verified, before it goes.
``--remove NAME`` (:func:`remove`) is the ONE door for removing a named tree on a branch or DETACHED (wall
2026-11-17: ``branchset --discard`` takes a branch): it removes a tree holding nothing unlanded, its outputs moved
home first, and refuses one holding work with that work's doors. D31 (user, 2026-11-17) retired ``--archive``,
which saved a tree's work aside: a worktree's work is MERGED or the tree CLEANED, never parked.
``--salvage NAME`` (user ruling 2026-11-24, :mod:`dev_lab.dev.salvage`) records a dirty tree's work as a commit on
``salvage/<name>`` by plumbing, no hook judging it; ``--remove`` then takes a tree whose content IS that record
without the quiet wait. ``--reap-orphans`` removes a home directory git lists nowhere whose gitdir vanished, once
every file in it is reachable.

A THROWAWAY CHECKOUT (2026-11-10, a consumer, three times in one day: a detached base tree made to diff tests
against was kept by reclaim as ``not landed`` and refused to ``git worktree remove``, so each needed the user):
``--scratch NAME SHA`` makes it DETACHED under the worktree home and declares it DISPOSABLE; ``--discard NAME``
removes it now (:func:`dev_lab.dev.scratchtree.discard`), and ``--prune`` once it is quiet.
``--discard NAME --approved "<the user words>"`` drops a detached tree no ref holds (:mod:`dev_lab.dev.detachedtree`).
Disposable means its untracked content is scratch and it waits for no landing -- never that a tracked change, a
commit no ref holds, a lock or a live process may go with it.

THE INCIDENT IT ENCODES (a consumer, 2026-10-04): a cleanup loop ran ``mkdir -p "$D" && mv output "$D"``
and then ``; git worktree remove --force``. The archive helper failed, ``mv`` never ran, and the ``;``
let the removal delete five worktrees' ignored ``output/``. So:

* a worktree is a LEASE on a branch for one task, and the decision is ONE function,
  :func:`dev_lab.dev.reclaim.reclaimable`: a linked tree goes only when it is unlocked, holds nothing unlanded
  (:func:`dev_lab.dev.reclaim.unlanded_work`), its content is LANDED on the trunk or a declared session
  (``git cherry``, or a squash merge whose origin ref is gone) and no process occupies it. Its run outputs are
  moved home and VERIFIED first -- chained, never after a ``;`` -- then it is deleted and pruned; its branch then goes
  through ``branchset --apply``.
* a directory under ``.claude/worktrees/`` that git does not register: judged the same way, then deleted.
* every main-checkout session start, and every merge, checkout and push in any tree, runs it in the background
  (:mod:`dev_lab.dev.reclaimrun`), logged.
* ``--prune`` under a Claude Code hook payload (:func:`hook_payload`) never runs inline: INCIDENT 2026-11-12, old
  worktrees still carry a retired SessionStart row running it synchronously (6+ min over 108 trees), so it detaches
  that same locked, batched background reclaim of the main checkout and returns at once.
* ``--prune`` removes at most ``--limit N`` trees per run (default :data:`dev_lab.dev.reclaimrun.BATCH`; ``0``: no
  bound), the rest ``deferred`` with a ``next`` line naming the run that takes them. WALL 2026-11-17: an unbounded
  prune over ~90 trees outran an agent's 50-minute shell. MEASURED on 94 trees: judging them all took ~4.4 min
  (about 40% of it the per-tree process scan), and each removal deletes a tree's ~12.8k files (its ``.venv``),
  ~12 s apiece -- the removals are the part that grows without bound.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final, TextIO

from lab_commons.census import processes
from lab_commons.log import emit

from dev_lab.dev import reclaimrun
from dev_lab.dev._userwords import APPROVED_FILE_HELP, approval, record_in_utf8
from dev_lab.dev._worktree_spent import scratch_proof, superseded_proof
from dev_lab.dev.backgroundrun import repo_main
from dev_lab.dev.branchset import BranchSetNotDeclared, apply_local, declared_branchset, holders
from dev_lab.dev.checkout import authority_for, git_out, linked, worktrees, worktrees_or_why
from dev_lab.dev.detachedtree import APPROVED_WORDS, discard_detached, keep_door
from dev_lab.dev.liverun import Census, removal_holders
from dev_lab.dev.processkinds import describe
from dev_lab.dev.reclaim import QUIET_S, blockers, reclaim, removed_approved, unlanded_work, untracked_work
from dev_lab.dev.salvage import reap_orphans, salvage, salvaged
from dev_lab.dev.scratchtree import discard, lane, scratch
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'HOOK_READ_S',
    'PROBE_NAME',
    'RETIRED_ARCHIVE',
    'blockers',
    'hook_payload',
    'main',
    'probe_holder',
    'prune',
    'remove',
]


def worktrees_door(main: Path, flags: str) -> str:
    """The runnable ``worktrees`` door of checkout *main* with *flags*: what a printed line hands out."""
    where = main.as_posix()
    where = f'"{where}"' if any(c.isspace() for c in where) else where
    return f'{running_interpreter()} -m dev_lab.dev.worktrees --root {where} {flags}'


def unheld_head(tree: Path) -> str:
    """The detached HEAD sha no ref contains, or ``''`` -- a branch's commits survive the tree in its ref."""
    if (git_out(tree, 'branch', '--show-current') or '').strip():
        return ''
    head = (git_out(tree, 'rev-parse', 'HEAD') or '').strip()
    holders = git_out(tree, 'for-each-ref', '--contains', head, '--format=%(refname)')
    if holders is None:
        msg = f'git could not say which refs contain {head} in {tree}'
        raise RuntimeError(msg)
    return '' if holders.strip() else head


#: A PROBE tree's name: ``probe`` as a whole dash/underscore segment (``probe``, ``merge-probe-2999``). WALL
#: (consumer #3116): a merge probe's detached tree, left mid-merge, was refused by ``--remove`` (tracked changes),
#: ``--salvage`` and ``--discard`` (not declared disposable) alike -- no door.
PROBE_NAME: Final = re.compile(r'(?:^|[-_])probe(?:[-_]|$)', re.IGNORECASE)


def probe_holder(tree: Path, name: str) -> str:
    """The ref holding probe tree *name*'s detached HEAD, origin's first; ``''`` when *tree* is not such a probe.

    A probe's uncommitted content (a half merge, its conflict markers) is the probe's own scratch: once its HEAD is
    held by a ref, removing the tree loses nothing that exists only there.
    """
    if not PROBE_NAME.search(name) or (git_out(tree, 'branch', '--show-current') or '').strip():
        return ''
    refs = (git_out(tree, 'for-each-ref', '--contains', 'HEAD', '--format=%(refname:short)') or '').split()
    remote = [ref for ref in refs if ref.startswith('origin/')]
    return (remote or refs or [''])[0]


#: RETIRED-NAMES-REGISTERED: the flag D31 retired, refused by name with its doors, never parsed as unknown.
RETIRED_ARCHIVE: Final = (
    '[worktrees] `--archive` is retired (D31, 2026-11-17): a worktree is merged or cleaned, its work never saved '
    'aside. Commit its work on its branch and land it through a PR; `--remove NAME` removes a tree holding nothing '
    'unlanded; the user discards an unlanded lane: python -m dev_lab.dev.branchset --discard <branch> --approved '
    '"<the user words>"'
)

#: The longest a ``--prune`` waits on a piped stdin for a hook payload before running as a person's door.
HOOK_READ_S: Final = 1.0


def prune(
    root: Path,
    *,
    apply: bool,
    occupied: Callable[[Path], bool] | None = None,
    limit: int | None = None,
) -> tuple[str, ...] | None:
    """One line per linked worktree and orphan directory; with *apply*, reclaim them. ``None``: unreadable.

    The decision is :func:`dev_lab.dev.reclaim.reclaimable`. In a repo that declares its branch set the
    holders are its trunk and sessions, and *apply* runs :func:`dev_lab.dev.branchset.apply_local`, so a
    reclaimed tree's branch goes with it; otherwise the one holder is the main checkout's branch on origin.
    *limit* bounds the removals of one run; the rest are ``deferred`` lines, taken by the next run.
    """
    try:
        branchset = declared_branchset(root)
    except BranchSetNotDeclared:
        trees = worktrees(root)
        if not trees:
            return None
        return reclaim(root, (authority_for(root, trees[0][1]),), occupied=occupied, apply=apply, limit=limit)
    if apply:
        return apply_local(root, branchset, occupied=occupied, limit=limit)
    return reclaim(root, holders(root, branchset), occupied=occupied, apply=False)


def _next_batch(root: Path, lines: tuple[str, ...], limit: int | None) -> tuple[str, ...]:
    """The line naming the run that takes the next batch, when this one deferred any; else nothing."""
    deferred = sum(line.startswith('deferred') for line in lines)
    if not deferred or limit is None:
        return ()
    door = worktrees_door(root, f'--prune --limit {limit}')
    return (f'next     {deferred} deferred past the batch of {limit}; run it again to take the next: {door}',)


def _standing(main: Path, name: str) -> Path | tuple[bool, str]:
    """Linked tree *name* when its directory stands; else the removal's whole answer.

    dev-lab#791: a timed-out removal left the record but not the directory, and the next ``--remove`` crashed in
    ``unheld_head``. A gone directory holds nothing, so its stale record is pruned.
    """
    tree = linked(main, name)
    if isinstance(tree, str):
        return False, f'refused  {name}: {tree}; nothing was removed'
    if tree.is_dir():
        return tree
    if git_out(main, 'worktree', 'prune') is None:
        return False, f'refused  {name}: {tree} is already gone and git could not prune its record'
    return True, f'removed  {tree}  (its directory was already gone; its stale record was pruned)'


def _judged_head(main: Path, tree: Path, name: str, census: Census) -> tuple[bool, str] | None:
    """The removal's whole answer from who holds *tree* and its HEAD: live, an unheld detached commit, a probe."""
    if live := removal_holders(tree, census=census):
        return False, f'refused  {name}: the tree is live; nothing was removed\n{describe(live)}'
    if head := unheld_head(tree):
        return False, (
            f'refused  {name}: detached {head} -- a commit no ref contains would go with it; '
            f'{keep_door(main, name, worktrees_door(main, f"--salvage {name}"))}; or, on the user words dropping it: '
            f'{worktrees_door(main, f"--discard {name} --approved {APPROVED_WORDS}")}'
        )
    if holder := probe_holder(tree, name):
        if why := removed_approved(main, tree, quiet_s=0):
            return False, f'refused  {name}: {why}'
        return True, (
            f'removed  {tree}  (a probe tree detached at a commit {holder} holds; its uncommitted content was the '
            f"probe's scratch)"
        )
    return None


def _holder_refs(main: Path) -> tuple[str, ...]:
    """The refs whose history proves work landed: the declared trunk, integration and sessions, else the trunk."""
    try:
        return holders(main, declared_branchset(main))
    except BranchSetNotDeclared:
        trees = worktrees(main)
        return (authority_for(main, trees[0][1]),) if trees else ()


def _proven_spent(main: Path, tree: Path) -> tuple[str, str]:
    """``(what the tool proved, '')`` when every unlanded thing in *tree* is a spent leftover; else ``('', why)``.

    The proofs are :mod:`dev_lab.dev._worktree_spent`'s: untracked scratch every entry of which fits a provable
    discard reason, and a DETACHED tree's tracked edits that are each an older state of landed work. *why* names the
    first leftover no proof clears (``''`` when no proof applies).
    """
    changed, loose = blockers(tree), untracked_work(tree)
    if changed is None or loose is None:
        return '', ''
    said: list[str] = []
    if loose:
        proven, why = scratch_proof(tree, loose)
        if not proven:
            return '', why
        said.append(f'its untracked scratch proven spent: {why}')
    if changed:
        if (git_out(tree, 'branch', '--show-current') or '').strip():
            return '', ''
        if why := superseded_proof(tree, changed, _holder_refs(main)):
            return '', f'its tracked edits are not proven an older state of landed work: {why}'
        said.append(f'its tracked edits proven an older state of landed work: {", ".join(changed[:5])}')
    return '; '.join(said), ''


def remove(
    root: Path, name: str, *, approved: str = '', census: Census = processes, quiet_s: float = QUIET_S
) -> tuple[bool, str]:
    """THE NAMED-TREE REMOVAL DOOR: remove linked worktree *name*, branch or detached; ``(removed, the line)``.

    Refused, nothing touched: no linked tree of that name (the main checkout never is one); a process holding it
    (the REMOVAL lock, :func:`dev_lab.dev.liverun.removal_holders`); a detached commit no ref contains (its doors:
    :mod:`dev_lab.dev.detachedtree`); a PROBE tree
    (:data:`PROBE_NAME`) detached at a commit a ref holds goes with its uncommitted scratch
    (:func:`probe_holder`); unlanded work in it -- a tracked change or an untracked, not-ignored file
    (:func:`dev_lab.dev.reclaim.unlanded_work`), named with its doors (D31: merged or cleaned, never parked) --
    unless *approved* carries the user's words (issue dev-lab#1123: a DETACHED tree has no branch for
    ``branchset --discard``), echoed into the line as that door's record is.
    Then the same all-or-nothing delete ``branchset --discard`` uses (:func:`dev_lab.dev.reclaim.removed_approved`),
    whose own refusals stand: a live session, outputs that cannot move home. A branch stays for ``branchset --apply``.
    """
    tree = _standing(root.resolve(), name)
    if isinstance(tree, tuple):
        return tree
    main = ((worktrees(tree) or ()) or ((root,),))[0][0].resolve()  # the tree's own repository: --root may differ
    if answer := _judged_head(main, tree, name, census):
        return answer
    recorded = salvaged(tree, name)
    words = approved.strip()
    spent = ''
    if not recorded and not words and (work := unlanded_work(tree)):
        spent, why = _proven_spent(main, tree)
        if not spent:
            return (
                False,
                f'refused  {name}: {work.replace("<name>", name)}{f"; {why}" if why else ""}; nothing was removed',
            )
    if why := removed_approved(main, tree, quiet_s=0 if recorded else quiet_s):
        return False, f'refused  {name}: {why}'
    kept = f'{spent or "it held nothing unlanded"}; a branch it held stays for branchset --apply'
    return True, f'discarded {tree} -- approved: "{words}"' if words else f'removed  {tree}  ({kept})'


def hook_payload(stdin: TextIO, *, wait_s: float = HOOK_READ_S) -> dict[str, object] | None:
    """The Claude Code hook payload on *stdin* (a JSON object naming ``hook_event_name``); ``None`` otherwise.

    A terminal is never a hook. A pipe is read on a daemon thread for at most *wait_s*, so a stdin left open
    and empty (an agent's shell) costs that bound and reads as no hook.
    """
    with contextlib.suppress(AttributeError, ValueError, OSError):
        if stdin.isatty():
            return None
    box: list[str] = []

    def read() -> None:  # a stdin that refuses a read (pytest's captured one) is no hook, not a thread crash
        with contextlib.suppress(OSError, ValueError):
            box.append(stdin.read())

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(wait_s)
    try:
        payload = json.loads(box[0]) if box else None
    except ValueError:
        return None
    return payload if isinstance(payload, dict) and 'hook_event_name' in payload else None


def _discarded(args: argparse.Namespace, name: str) -> str:
    """``--discard NAME``: a scratch tree, or with the user's words a detached tree at a commit no ref contains."""
    if not (args.approved or args.approved_file):
        return discard(args.root.resolve(), name)
    record_in_utf8()  # the line echoes the user's words: the record, byte-exact
    try:
        words = approval(args.approved, args.approved_file, speaker='worktrees')
    except ValueError as lost:
        return f'refused  {name}: {lost}'
    tree = _standing(main := args.root.resolve(), name)
    return (
        tree[1]
        if isinstance(tree, tuple)
        else discard_detached(main, tree, name, unheld_head(tree), words, census=processes)[1]
    )


def _named(args: argparse.Namespace) -> int | None:
    """Run the doors that act on named trees or orphans; their exit code, or ``None`` when none was asked."""
    if args.add or args.scratch or args.discard:
        made = [lane(args.root.resolve(), *args.add)] if args.add else []
        made += [scratch(args.root.resolve(), *args.scratch)] if args.scratch else []
        lines = made + [_discarded(args, name) for name in args.discard]
        for line in lines:
            emit(line)
        return 1 if any(not line.startswith(('made', 'removed', 'discarded')) for line in lines) else 0
    if not (args.salvage or args.reap_orphans or args.remove):
        return None
    record_in_utf8()  # a --remove line echoes the user's --approved words: the record, byte-exact
    try:
        args.approved = approval(args.approved, args.approved_file, speaker='worktrees')
    except ValueError as lost:
        emit(str(lost), err=True)
        return 2
    done = [salvage(args.root, name) for name in args.salvage or ()]
    reaped = reap_orphans(args.root, salvage=args.salvage is not None) if args.reap_orphans else ()
    done += [remove(args.root, name, approved=args.approved) for name in args.remove]
    for line in (*(line for _, line in done), *reaped):
        emit(line)
    return 0 if all(ok for ok, _ in done) and not any(line.startswith('FAILED') for line in reaped) else 1


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """List worktrees and leftovers; ``--prune`` removes the clean ones. Exit 1 on a failure, 2 when unread."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.worktrees', description=main.__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument(
        '--prune',
        action='store_true',
        help='reclaim landed, unoccupied worktrees with no tracked change, run outputs moved home; never origin',
    )
    parser.add_argument(
        '--limit',
        type=int,
        default=reclaimrun.BATCH,
        metavar='N',
        help=f'with --prune: remove at most N trees per run, the rest deferred to the next (default '
        f'{reclaimrun.BATCH}; 0: no bound)',
    )
    parser.add_argument(
        '--remove',
        action='append',
        default=[],
        metavar='NAME',
        help='remove worktree NAME (branch or detached) holding nothing unlanded, its outputs moved home first',
    )
    parser.add_argument(
        '--approved',
        default='',
        metavar='WORDS',
        help="with --remove or --discard: the user's words approving the discard of the unlanded work in it",
    )
    parser.add_argument('--approved-file', default='', metavar='PATH', help=f'with --remove: {APPROVED_FILE_HELP}')
    parser.add_argument(
        '--add',
        nargs=3,
        metavar=('NAME', 'BRANCH', 'BASE'),
        help='make the lane NAME under the worktree home on a new BRANCH from BASE, its venv bootstrapped and its '
        'hooks wired (HOOKS-ARE-WIRED)',
    )
    parser.add_argument(
        '--scratch',
        nargs=2,
        metavar=('NAME', 'SHA'),
        help='make a DETACHED throwaway worktree NAME at SHA under the worktree home, declared disposable',
    )
    parser.add_argument(
        '--discard',
        action='append',
        default=[],
        metavar='NAME',
        help='remove the disposable worktree NAME now (made by --scratch; refused with tracked work or a process); '
        'with --approved, a DETACHED tree whose commit no ref contains, recorded under output/logs/.../prune/',
    )
    parser.add_argument(
        '--salvage',
        action='extend',
        nargs='*',
        default=None,
        metavar='NAME',
        help="record worktree NAME's work (tracked + untracked, ignored excluded) as a commit on salvage/NAME; "
        "no hook, nothing pushed, the tree untouched. Bare, with --reap-orphans: record each orphan's "
        'unreachable files on salvage/<dir> first, then reap it',
    )
    parser.add_argument(
        '--reap-orphans',
        action='store_true',
        help='remove home directories git lists nowhere whose gitdir vanished, once every file is reachable',
    )
    words = list(sys.argv[1:] if argv is None else argv)
    if any(word.partition('=')[0] == '--archive' for word in words):
        emit(RETIRED_ARCHIVE, err=True)
        return 2
    args = parser.parse_args(words)
    if (code := _named(args)) is not None:
        return code
    if args.prune and (payload := hook_payload(stdin or sys.stdin)) is not None:
        root = repo_main(Path(str(payload.get('cwd') or args.root)))
        with contextlib.suppress(OSError):  # a hook never blocks or fails the session it serves
            if root is not None:
                reclaimrun.detach(root)
        return 0
    limit = args.limit if args.limit > 0 else None
    lines = prune(args.root.resolve(), apply=args.prune, limit=limit)
    if lines is None:
        why = worktrees_or_why(args.root.resolve())
        cause = why if isinstance(why, str) else 'a branch or orphan read failed'
        emit(
            f'could not read the worktrees of {args.root} ({cause}); nothing was touched -- '
            'run from the repository or pass --root <checkout>'
        )
        return 2
    for line in (*lines, *_next_batch(args.root.resolve(), lines, limit)):
        emit(line)
    return 1 if any(line.startswith('FAILED') for line in lines) else 0


if __name__ == '__main__':
    raise SystemExit(main())
