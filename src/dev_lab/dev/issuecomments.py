"""An issue's comments, normalized across forges: one issue's thread, one comment, the repo-wide listing.

Split from :mod:`dev_lab.dev.forgeissue` by concept: every reader of comments (the derived state, the leased claims
of :mod:`dev_lab.dev.issueclaim`, the review door) reads them here. A 404 is a refusal by name, never a retry report.
"""

from __future__ import annotations

import dataclasses
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Final

from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete
from dev_lab.dev.forgework import Client, Issue

__all__ = [
    'COMMENT_PAGE',
    'IssueComment',
    'IssueThread',
    'comment_view',
    'comments_since',
    'comments_unread',
    'issue_comments',
    'issue_thread',
]


#: The issue a comment is on: its ``issue_url`` -- or, on Gitea's repo-wide listing, which leaves that empty for a
#: pull request's comment, its ``pull_request_url``.
_ISSUE_OF: Final = re.compile(r'/(?:issues|pulls)/(\d+)/?$')


COMMENT_PAGE: Final = 50


_COMMENT_PAGES: Final = 20


@dataclass(frozen=True)
class IssueComment:
    """One comment, normalized across forges: which issue, its id, who, what, and when (ISO 8601)."""

    issue: int
    id: int
    author: str
    body: str
    created: str


@dataclass(frozen=True)
class IssueThread:
    """An issue and its comments, oldest first: what ``issue view N --comments`` shows."""

    issue: Issue
    comments: tuple[IssueComment, ...]


def _comment(raw: Mapping[str, Any]) -> IssueComment:
    matched = _ISSUE_OF.search(raw.get('issue_url') or raw.get('pull_request_url') or '')
    user: Mapping[str, Any] = raw.get('user') or {}
    author = str(user.get('login') or '')
    issue = int(matched.group(1)) if matched else 0
    return IssueComment(issue, raw['id'], author, raw.get('body') or '', raw.get('created_at') or '')


def _absent(failed: ForgeCallFailed, what: str, client: Client) -> ValueError | ForgeCallFailed:
    """A 404 is the forge saying *what* does not exist: a refusal by name, never a retry report."""
    if failed.report.attempts[-1].returncode != HTTPStatus.NOT_FOUND:
        return failed
    return ValueError(f'{what} does not exist on {client.forge.identity} (the forge answered 404)')


def issue_thread(client: Client, number: int, *, since: str | None = None, last: int | None = None) -> IssueThread:
    """Issue *number* and its comments, oldest first: those updated at or after *since*, or the newest *last*.

    Raises:
        ValueError: the issue does not exist.

    """
    try:
        issue = client.issue_view(number)
    except ForgeCallFailed as failed:
        raise _absent(failed, f'issue #{number}', client) from failed
    comments = issue_comments(client, number, since=since)
    if last is not None:
        comments = comments[len(comments) - max(last, 0) :]
    return IssueThread(issue, comments)


def comment_view(client: Client, comment: int) -> IssueComment:
    """One issue comment by its *comment* id: ``issues/comments/{id}`` on GitHub and Gitea alike.

    Raises:
        ValueError: no comment has that id.

    """
    try:
        return _comment(client.call('GET', f'{client.repo}/issues/comments/{comment}'))
    except ForgeCallFailed as failed:
        raise _absent(failed, f'comment {comment}', client) from failed


def _listed(
    client: Client, collection: str, since: str | None, pages: int = _COMMENT_PAGES
) -> tuple[IssueComment, ...]:
    query = {client.backend.page_param: str(COMMENT_PAGE)} | ({'since': since} if since else {})
    found: dict[int, IssueComment] = {}
    for page in range(1, pages + 1):
        listed = client.call('GET', f'{client.repo}/{collection}?{urllib.parse.urlencode(query | {"page": page})}')
        fresh = {raw['id']: _comment(raw) for raw in listed if raw['id'] not in found}
        found |= fresh
        # Gitea's issue-comments listing has no paging: every page answers the whole thread, so a page bringing
        # nothing new is the end -- reading on repeated the thread once per page.
        if len(listed) < COMMENT_PAGE or not fresh:
            break
    return tuple(found.values())


def issue_comments(client: Client, number: int, *, since: str | None = None) -> tuple[IssueComment, ...]:
    """Issue *number*'s comments, oldest first, optionally only those updated at or after *since*."""
    return tuple(dataclasses.replace(one, issue=number) for one in _listed(client, f'issues/{number}/comments', since))


def comments_since(client: Client, since: str, *, pages: int = _COMMENT_PAGES) -> tuple[IssueComment, ...]:
    """Every comment on every issue updated at or after *since* (ISO 8601): the repo-wide listing, *pages* at most."""
    return _listed(client, 'issues/comments', since, pages)


#: The door of an unread thread: the read again through the retry wrapper, and the credential the forge refused.
UNREAD_DOOR: Final = (
    're-read it through the retry wrapper (python -m dev_lab.dev.netverb -- python -m dev_lab.dev.forge issue view '
    '<N> --comments); a 401/403/404 is the stored git credential for this forge: its token must grant issue reads'
)


def comments_unread(client: Client, number: int) -> tuple[tuple[IssueComment, ...], None] | tuple[None, str]:
    """``(comments, None)``, or ``(None, reason)`` when the thread of *number* could not be read.

    A view never turns a failed read into an empty thread: an empty thread is "nobody wrote", an unread one is
    "you cannot see what was written" (orders missed for hours, 2026-12-05). *reason* names the cause -- the HTTP
    status and the forge's words, the spent budget, the cut listing -- and :data:`UNREAD_DOOR`.
    """
    try:
        return issue_comments(client, number), None
    except ForgeCallFailed as failed:
        status = failed.report.attempts[-1].returncode if failed.report.attempts else 0
        cause = f'HTTP {status}: {failed}' if status else str(failed)
    except (BudgetSpent, ListingIncomplete) as stopped:
        cause = f'{type(stopped).__name__}: {stopped}'
    return None, f'{cause} -- {UNREAD_DOOR}'


# issue comment reads, split from forgeissue (2026-11-30)
__provenance__ = ('original',)
