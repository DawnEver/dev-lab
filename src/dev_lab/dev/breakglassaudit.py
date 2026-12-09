"""``forge breakglass audit``: every break-glass ``merged`` claim whose head its target branch does not hold.

READ-ONLY. It reads the forge's comments (every issue's since ``--since``, or the ``--pr`` threads named), keeps
each one claiming a merge (:data:`dev_lab.ops.breakglassrecord.CLAIM`), fetches each claim's target branch once into
``refs/remotes/origin/<target>`` (:func:`dev_lab.dev.prcurrent.fetch_ref`) and asks ``git merge-base --is-ancestor
<head> origin/<target>``. A claim the branch does not hold is listed with its PR, comment, wave and the PR's state
now: work a thread says landed and the branch never took (2026-12-02, a consumer repo: 25 such claims, each a merge
the forge refused after the claim was posted). Nothing is posted, merged or pushed.

Exit 0 every claim is held, 2 some are not (listed), 1 a target could not be fetched (named).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.issuecomments import COMMENT_PAGE, IssueComment, comments_since, issue_comments
from dev_lab.dev.prcurrent import fetch_ref
from dev_lab.ops.breakglassrecord import CLAIM

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['Audit', 'Unheld', 'audit', 'main']

#: How far back the repo-wide listing reads by default.
DAYS: Final = 30
#: The repo-wide listing's page bound: past it the audit says so, naming ``--since`` / ``--pr``.
PAGES: Final = 400

#: Fetches origin's branch into ``refs/remotes/origin/<branch>``; ``None``, or why it could not.
Fetch = Callable[[Path, str], 'str | None']


@dataclass(frozen=True)
class Unheld:
    """One ``merged`` claim whose *head* ``origin/<target>`` does not hold, and why."""

    comment: IssueComment
    wave: str
    head: str
    target: str
    why: str

    def line(self, state: str) -> str:
        """The audit line, the PR's *state* now beside it."""
        said = self.comment
        return (f'#{said.issue} comment {said.id} ({said.created}) wave {self.wave}: {self.head} NOT on '
                f'{self.target} -- {self.why}; the PR is {state}')  # fmt: skip


@dataclass
class Audit:
    """The claims read, those not held, and each target that could not be fetched."""

    claims: int = 0
    unheld: list[Unheld] = field(default_factory=list[Unheld])
    unread: list[str] = field(default_factory=list[str])


def audit(root: Path, comments: Iterable[IssueComment], *, fetch: Fetch = fetch_ref) -> Audit:
    """Judge every ``merged`` claim among *comments* against its target re-fetched into *root* (once per target)."""
    found, fetched = Audit(), dict[str, 'str | None']()
    for comment in comments:
        if (claim := CLAIM.search(comment.body)) is None:
            continue
        found.claims += 1
        target = claim['target']
        if target not in fetched:
            fetched[target] = fetch(root, target)
            if fetched[target] is not None:
                found.unread.append(f'origin/{target} could not be fetched, so its claims are unjudged: '
                                    f'{fetched[target]}')  # fmt: skip
        if fetched[target] is None and (why := _not_held(root, claim['head'], target)):
            found.unheld.append(Unheld(comment, claim['wave'], claim['head'], target, why))
    return found


def _not_held(root: Path, head: str, target: str) -> str:
    """Why ``origin/<target>`` does not hold *head*, or ``''`` when it does."""
    ref = f'refs/remotes/origin/{target}'
    tip = (git_out(root, 'rev-parse', '--verify', '--quiet', ref) or '').strip()[:12]
    full = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{head}^{{commit}}') or '').strip()
    if not full:
        return f'{head} names no single commit of this clone, so origin/{target} at {tip} does not hold it'
    if git_out(root, 'merge-base', '--is-ancestor', full, ref) is not None:
        return ''
    return f'origin/{target} at {tip} does not hold it (merge-base --is-ancestor fails)'


def _state(client: Client, number: int) -> str:
    try:
        pull = client.pr_view(number)
    except (ForgeCallFailed, KeyError, ValueError) as unread:
        return f'unread ({str(unread).splitlines()[0] if str(unread) else type(unread).__name__})'
    return 'merged' if pull.merged else pull.state


def main(
    argv: Sequence[str], *, cwd: Path | None = None, client: Client | None = None, fetch: Fetch = fetch_ref,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:  # fmt: skip
    """``breakglass audit [--since ISO] [--pr N ...]``: list every ``merged`` claim its target does not hold."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.forge breakglass audit', description=(__doc__ or '').split('\n')[0]
    )
    parser.add_argument(
        '--since', default='', help=f'read comments updated since this ISO time (default: {DAYS} d ago)'
    )
    parser.add_argument('--pr', type=int, action='append', default=[], metavar='N', help='read only these PR threads')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    client = client or client_for(root)
    since = args.since or (now() - timedelta(days=DAYS)).strftime('%Y-%m-%dT%H:%M:%SZ')
    if args.pr:
        comments: Sequence[IssueComment] = [one for number in args.pr for one in issue_comments(client, number)]
        read = f'the threads of {", ".join(f"#{n}" for n in args.pr)}'
    else:
        comments = comments_since(client, since, pages=PAGES)
        read = f'every comment updated since {since}'
        if len(comments) >= PAGES * COMMENT_PAGE:
            bound = PAGES * COMMENT_PAGE
            emit(f'[breakglass audit] the listing stopped at its bound of {bound} comments, the rest unread: '
                 'narrow it with a later --since, or name the threads with --pr N', err=True)  # fmt: skip
    found = audit(root, comments, fetch=fetch)
    for one in found.unheld:
        emit(one.line(_state(client, one.comment.issue)))
    for why in found.unread:
        emit(f'[breakglass audit] {why}', err=True)
    emit(f'[breakglass audit] {found.claims} merged claim(s) in {read}: {len(found.unheld)} not on their target')
    return 1 if found.unread else 2 if found.unheld else 0


# ORIGINAL: 2026-12-04, break-glass merged claims audited against the branch that should hold their heads
__provenance__ = ('original',)
