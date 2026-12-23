"""A DETACHED tree at a commit no ref contains: how it is kept, and how the user's words drop it.

Wall 2026-12-13: an old relock's detached tree had no door -- ``worktrees --remove`` asked for salvage,
``--discard`` took only scratch trees, and ``--salvage`` would publish a ``salvage/*`` side head
``pr_heads = "integration"`` (the family default, D103) forbids. :func:`keep_door` names the keeping door that
repo allows (the fold onto ``pr/<task>/integration``, else salvage); :func:`discard_detached` is ``worktrees
--discard NAME --approved "<the user words>"``, the evidence bar ``branchprune discard`` sets for an unmerged branch,
its sha, subject and files recorded as one dated :data:`PRUNE_LOG_KIND` record (:func:`write_prune_log`, shared with
``branchprune sweep --log``). The commit stays recoverable by sha from the object store until git gc prunes it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from dev_lab.dev.checkout import git_out
from dev_lab.dev.lanepolicy import IntegrationNotDeclared, load_policy
from dev_lab.dev.liverun import Census, removal_holders
from dev_lab.dev.processkinds import describe
from dev_lab.dev.reclaim import removed_approved

__all__ = [
    'APPROVED_WORDS',
    'DETACHED_DISCARD_EVENT',
    'PRUNE_LOG_KIND',
    'discard_detached',
    'keep_door',
    'write_prune_log',
]

#: The placeholder a printed door carries for the user's own words.
APPROVED_WORDS: Final = '"<the user words>"'

#: The record event of a detached tree whose unreachable commit the user ordered dropped.
DETACHED_DISCARD_EVENT: Final = 'dev_lab.worktrees.detached-discard'

#: The dated record kind of every cleanup that drops work: ``output/logs/<yy>/<mm>/<dd>/prune/``.
PRUNE_LOG_KIND: Final = 'prune'


def write_prune_log(root: Path, lines: Sequence[str]) -> Path:
    """Write *lines* as one dated :data:`PRUNE_LOG_KIND` record under *root*; its path."""
    now = datetime.now().astimezone()
    log = root / 'output' / 'logs' / now.strftime('%y/%m/%d') / PRUNE_LOG_KIND / f'{now:%H%M%S}-{os.getpid()}.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return log


def _folds(main: Path) -> bool:
    """Whether *main*'s ``pr_heads`` is ``"integration"`` (the default); only ``"any"`` allows side heads."""
    try:
        return load_policy(main).pr_heads == 'integration'
    except IntegrationNotDeclared:
        return False


def keep_door(main: Path, name: str, salvage_door: str) -> str:
    """How tree *name*'s unreachable commit is KEPT: the fold where side heads are forbidden, else salvage."""
    if _folds(main):
        return (
            f'keep it by folding it into its task integration branch: cherry-pick it onto pr/<task>/integration '
            f'in that lane, then --remove {name}'
        )
    return f'keep it by salvage ({salvage_door} records it on salvage/{name}), then --remove {name}'


def _refusal(tree: Path, name: str, head: str, census: Census) -> str:
    """Why *tree* at unreachable *head* may not be dropped on the user's words; ``''`` when it may."""
    if live := removal_holders(tree, census=census):
        return f'the tree is live; nothing was removed\n{describe(live)}'
    if not head:
        return f'not detached at a commit no ref contains; it goes by --remove {name}'
    if (git_out(tree, 'status', '--porcelain') or '').strip():
        return (
            f'uncommitted changes in it -- the user words cover the commit {head[:12]}, not unsaved work; commit '
            f'it in the tree, then --discard {name} --approved {APPROVED_WORDS} again'
        )
    return ''


def discard_detached(
    main: Path, tree: Path, name: str, head: str, approved: str, *, census: Census
) -> tuple[bool, str]:
    """Drop *tree* (named *name*), detached at *head* no ref contains, on the user's *approved* words.

    ``(dropped, the line)``. Refused, nothing touched: no words, no unreachable *head*, a live tree, and UNSAVED
    work in it -- the words cover the commit, never a change that exists only in the tree.
    """
    words = ' '.join(approved.split())
    if not words:
        return False, f'refused  {name}: no user words -- --discard {name} --approved {APPROVED_WORDS}'
    if why := _refusal(tree, name, head, census) or removed_approved(main, tree, quiet_s=0):
        return False, f'refused  {name}: {why}'
    subject = (git_out(main, 'log', '-1', '--format=%s', head) or '').strip()
    files = (git_out(main, 'show', '--name-only', '--format=', head) or '').split()
    record = {
        'event': DETACHED_DISCARD_EVENT, 'tree': name, 'sha': head, 'subject': subject, 'files': files,
        'approved': words,
        'recover': f'git branch <name> {head} -- the commit stays in the object store until git gc prunes it',
    }  # fmt: skip
    log = write_prune_log(main, [json.dumps(record, ensure_ascii=False)])
    return True, f'discarded {tree} at {head[:12]} ({subject}) -- approved: "{words}"; recorded in {log}'


# ORIGINAL: 2026-12-13, the detached-tree discard door (user wall 2026-12-13)
__provenance__ = ('original',)
