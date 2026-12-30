"""A pre-commit row that leaves the working tree changed: whether that aborts the commit, and what is said."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dev_lab.dev.githooks.table import Hook


def judged(hook: Hook, changed: Sequence[str], committed: Sequence[str], *, merging: bool, pathspec: bool) -> str:
    """The refusal of a commit during which row *hook* left *changed* changed, or ``''``: the commit goes on.

    In a *pathspec* commit (SHARED-CHECKOUT) only a change to a path the commit holds (*committed*) refuses it: a path
    outside it may be another session's live edit during the row, which no door of this commit can mend, so it is
    named in a note, shown though the row passed (:func:`outside_note`). A plain and a *merging* commit refuse any.
    """
    if pathspec and not merging:
        inside = [path for path in changed if path in set(committed)]
        if not inside:
            emit(outside_note(hook, changed), err=True)
            return ''
        changed = inside
    return rewrote_lines(hook, changed, merging=merging, pathspec=pathspec)


def outside_note(hook: Hook, paths: Sequence[str]) -> str:
    """*paths*, outside a pathspec commit, changed while row *hook* ran: named, never failing the commit."""
    named = ' '.join(paths)
    return (
        f'[githooks] pre-commit row {hook.id}: {named} changed while it ran but lies outside this pathspec commit '
        '(another session in this shared checkout, which this commit leaves alone); should it be a file this row '
        f'generates, commit it the same way: git commit -- {named}'
    )


def pathspec_commit(env: Mapping[str, str]) -> bool:
    """Whether the commit a pre-commit hook judges is a pathspec one (``git commit -- <paths>``).

    git builds such a commit in a temporary ``next-index-*.lock`` index handed down as ``GIT_INDEX_FILE``, leaving the
    shared index -- and whatever another session staged in it -- out of the commit.
    """
    return Path(env.get('GIT_INDEX_FILE', '')).name.startswith('next-index')


def rewrote_lines(hook: Hook, paths: Sequence[str], *, merging: bool, pathspec: bool = False) -> str:
    """A pre-commit row rewrote *paths*: the commit was NOT made, and the door is staging them (#6998).

    During a *merging* commit the door is one command repeated until it passes (#1737): a message given by ``-m``
    is retyped on every abort, so the resolution lines live in git's ``MERGE_MSG`` and ``--no-edit`` reuses them.
    A *pathspec* commit's door adds the rewritten paths to its pathspec, never ``git add``: the shared index may hold
    another session's staged files, which a plain commit after ``git add`` would sweep in (#1737 item 5, option A).
    """
    named = ' '.join(paths) or 'the working tree'
    if pathspec and not merging:
        return (
            f'{hook.wall_rule()}: commit aborted: {named} changed by pre-commit row {hook.id} in a pathspec commit\n'
            f'  Door: git commit -- {named} <the paths you committed> (the same pathspec commit with these added; '
            'never git add, which would sweep in what another session staged)'
        )
    if merging:
        return (
            f'{hook.wall_rule()}: commit aborted: {named} changed by pre-commit row {hook.id}; the merge is still '
            'in progress and its message (with every resolution line) belongs in MERGE_MSG '
            '(git rev-parse --git-path MERGE_MSG), never in -m\n'
            f'  Door: git add {named} && git commit --no-edit'
        )
    return (
        f'{hook.wall_rule()}: commit aborted: {named} changed by pre-commit row {hook.id}; '
        f'git add {named} and commit again\n  Door: git add {named}, review the change, and commit again'
    )
