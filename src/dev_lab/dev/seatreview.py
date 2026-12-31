"""A SEAT'S SECURITY REVIEW STANDS IN UNTIL THE JUDGE HAS SPOKEN (user ruling integrator D188, standing).

A head that needs a review waits for the forge's judge. While the judge has posted no verdict on a repository, a review
by ANOTHER seat that found no security problem meets that wait (:func:`stands`). The review is a comment on the PR, on
a line of its own (spelling PROPOSED): ``SECURITY-REVIEW: clean at <the full head sha>``; ``problem at`` holds.

* It counts for that exact head only: a push asks for a new one.
* Another seat: every seat posts with the user's login, so the login proves nothing. The provenance stamp each posting
  door writes (:mod:`dev_lab.dev.forgestamp`) names the branch the reviewer sat on, and its task must not be the PR's.
  That keeps an honest seat from clearing itself by mistake; it is no proof against a forged comment.
* It ends by itself with the judge's first verdict on the repository (:func:`judge_spoke`), and the judge's own request
  for changes holds as ever (:func:`dev_lab.dev.judgefindings.security_walls`).
* Anything unread holds. Gitea only: on GitHub any account may comment, and the ruling names no repository there.

THE FORGE'S OWN MERGE NEEDS A REVIEW THAT SAYS LAND (user ruling integrator D269, 2026-12-31): every head it merges by
itself, whatever it changes, carries another seat's line ``REVIEW: LAND at <the full head sha>`` (spelling PROPOSED),
counted as above; ``REVIEW: FIX at`` by anybody holds it (:func:`unlanded`).
"""

from __future__ import annotations

import re
import urllib.parse
from typing import TYPE_CHECKING, Final

from dev_lab.dev._forgebackends import GITEA
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import comment_list, pages
from dev_lab.dev.forgereview_declared import review_at
from dev_lab.dev.reviewgate import VERDICT_STATES, DeclarationUnread
from dev_lab.dev.taskhead import task_of

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['CLEAN', 'LAND', 'judge_spoke', 'stands', 'uncounted', 'unlanded', 'unstamped']

#: The line a clean review carries, with the head it read.
CLEAN: Final = 'SECURITY-REVIEW: clean at {head}'
_LINE: Final = re.compile(r'^SECURITY-REVIEW: (?P<word>clean|problem) at (?P<head>[0-9a-f]{40})\s*$', re.MULTILINE)
#: The line of a review that lets the forge merge the head it read.
LAND: Final = 'REVIEW: LAND at {head}'
_LAND_LINE: Final = re.compile(r'^REVIEW: (?P<word>LAND|FIX) at (?P<head>[0-9a-f]{40})\s*$', re.MULTILINE)
_STAMP: Final = re.compile(r'^\[[^\]\n]+ · (?P<branch>\S+)\]\s*$', re.MULTILINE)
#: The day of the ruling: no judge verdict is older, so no pull request last touched before it can hold one.
_SINCE: Final = '2026-12-22'
_PAGE: Final = 50


def _reviewer(body: str) -> str | None:
    """The task of the branch the provenance stamp OPENING *body* names; ``None`` without one."""
    found = _STAMP.match(body)
    return task_of(found['branch']) if found else None


def _reviewed(client: Client, pull: PullRequest, line: re.Pattern[str] = _LINE, against: str = 'problem') -> bool:
    """Whether another task's seat spoke *line* for *pull*'s head and nobody said the word *against* it."""
    author = task_of(pull.head)
    spoken = False
    for comment in comment_list(client, pull.number):
        said = {one['word'] for one in line.finditer(comment.body) if one['head'] == pull.head_sha}
        if against in said:
            return False
        spoken = spoken or (bool(said) and author is not None and _reviewer(comment.body) not in {None, author})
    return spoken


def unlanded(client: Client, pull: PullRequest) -> str:
    """Why no review lets the forge merge *pull*'s head by itself; ``''`` when one does, and on GitHub."""
    if client.backend is not GITEA:
        return ''
    try:
        if _reviewed(client, pull, _LAND_LINE, 'FIX'):
            return ''
    except ForgeCallFailed as unread:
        return f'the reviews of #{pull.number} are unread ({unread})'
    return (
        f'no review says LAND at #{pull.number} head {pull.head_sha[:12]}: a seat of ANOTHER task reads it and '
        f'comments, on a line of its own, {LAND.format(head=pull.head_sha)}'
    )


def unstamped(body: str, branch: str) -> str:
    """Why a comment *body* written on *branch* must not be posted; ``''`` when it may.

    A review line counts by the task its stamp names, so one written off a task's integration branch counts for
    nothing and nobody is told (measured 2026-12-24: a landing refused as unreviewed beside its own review).
    """
    if not (_LINE.search(body) or _LAND_LINE.search(body)) or task_of(branch) is not None:
        return ''
    return (
        f'the review line would count for nothing: its stamp names {branch or "no branch"}, which is no '
        "task's integration branch. Nothing was posted. Door: post it from the worktree of your seat's "
        'pr/<task>/integration'
    )


def uncounted(client: Client, pull: PullRequest) -> str:
    """Why the clean reviews standing at *pull*'s head do not count, by their stamps; ``''`` when none is there."""
    try:
        comments = comment_list(client, pull.number)
    except ForgeCallFailed:
        return ''
    author = task_of(pull.head)
    said = [
        f'comment {one.id} by {"a stamp that names no task" if task is None else f"the author task {task}"}'
        for one in comments
        if any(line['head'] == pull.head_sha and line['word'] == 'clean' for line in _LINE.finditer(one.body))
        and (task := _reviewer(one.body)) in {None, author}
    ]
    if not said:
        return ''
    return f"a SECURITY-REVIEW stands at this head and does not count: {', '.join(said)}; another task's seat posts it"


def judge_spoke(root: Path, client: Client, base: str) -> bool:
    """Whether the judge *base* declares has posted any verdict on the repository, on whatever head.

    A base that declares no judge has none that could have spoken.
    """
    login = review_at(root, base).judge_login
    page = 0
    while login:
        page += 1
        query = {'state': 'all', 'sort': 'recentupdate', client.backend.page_param: str(_PAGE), 'page': str(page)}
        listed = client.call('GET', f'{client.repo}/pulls?{urllib.parse.urlencode(query)}')
        for raw in listed:
            if str(raw.get('updated_at') or _SINCE) < _SINCE:
                return False
            rows = pages(client, f'{client.repo}/pulls/{raw["number"]}/reviews', {})
            if any(
                (row.get('user') or {}).get('login') == login and row.get('state') in VERDICT_STATES for row in rows
            ):
                return True
        if not listed:  # a gitea capped below _PAGE answers short pages: only an empty one ends the read
            return False
    return False


def stands(root: Path, client: Client, pull: PullRequest) -> bool:
    """Whether a seat's review meets the review *pull*'s head needs (module docstring); anything unread does not."""
    if client.backend is not GITEA:
        return False
    try:
        return _reviewed(client, pull) and not judge_spoke(root, client, pull.base)
    except ForgeCallFailed, DeclarationUnread, OSError:
        return False


# ORIGINAL: D188, another seat's security review while the judge has never spoken
__provenance__ = ('original',)
