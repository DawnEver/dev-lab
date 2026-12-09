"""The forge's records -- issue, comment, pull request -- identical in shape whichever forge answered.

Re-exported by :mod:`dev_lab.dev.forgework`, the client that reads them off the wire.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

__all__ = ['READY_ONLY', 'Comment', 'Issue', 'PullRequest', 'comment_of', 'is_pull', 'pull_of']


def is_pull(raw: Mapping[str, Any]) -> bool:
    """Whether a listed issue is a pull request: its ``pull_request`` is not null -- even `{}` marks a pull.

    Gitea sends ``"pull_request": null`` on every plain issue, so testing the key's presence read
    every issue as a pull: ``issue list`` printed nothing and the hosts lookup found no issue and
    opened a new one every tick (128 ``forge hosts`` issues on three repos, 2026-10-12).
    """
    return raw.get('pull_request') is not None


@dataclass(frozen=True)
class Issue:
    """An issue, identical in shape whichever forge answered."""

    number: int
    title: str
    state: str
    body: str
    url: str
    author: str
    #: The labels on it, as the forge returns them inline -- where a task's subscription (``task:<slug>``) is read.
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class Comment:
    """A comment on an issue."""

    id: int
    body: str
    url: str
    #: The login the FORGE records as its writer -- never a claim the body makes about itself.
    author: str = ''
    #: When the forge says it was posted (ISO 8601), empty unknown.
    created: str = ''


@dataclass(frozen=True)
class PullRequest:
    """A pull request, identical in shape whichever forge answered."""

    number: int
    title: str
    state: str
    body: str
    url: str
    author: str
    head: str
    base: str
    #: The head's commit; a fork's head branch is not in this repository, its commit is (``pull/N/head``).
    head_sha: str = ''
    #: The labels on the PR -- where a user's designation (``priority:user``, ``priority:<n>``) is read.
    labels: tuple[str, ...] = ()
    #: Whether the forge holds it as a draft (gitea: ``draft``, or a ``WIP:``/``[WIP]`` title prefix).
    draft: bool = False
    #: Whether the forge merged it (gitea ``merged``, GitHub ``merged_at``): a CLOSED one without it was refused.
    merged: bool = False
    #: Whether its head lives in another repository than its base (a fork; a deleted fork's head repo is ``null``).
    fork: bool = False
    #: The commit its merge made on the base (``merge_commit_sha``); empty while it is not merged.
    merge_sha: str = ''
    #: When the forge says it was OPENED (``created_at``, ISO 8601); empty when the answer names none.
    created: str = ''


#: Gitea's default title prefixes marking a PR work in progress (its ``WORK_IN_PROGRESS_PREFIXES``).
WIP_PREFIXES: Final = ('WIP:', '[WIP]')

#: Gitea's draft, as a PR is opened or moved back to one (D53, :mod:`dev_lab.dev.forgedraft`).
DRAFT_PREFIX: Final = 'WIP: '


def _wip(field: str) -> str:
    return ' || '.join(f"startsWith({field}, '{prefix}')" for prefix in WIP_PREFIXES)  # startsWith is case-blind


#: The Actions guard of every job a PR event starts: the PR is no draft as :func:`pull_of`
#: reads one (GitHub's ``draft``, Gitea's work-in-progress title). An event with no PR (a push, a schedule) passes.
#: No workflow subscribes ``edited``: Gitea readies by a title edit, but an edit of any kind joins the PR's
#: cancel-in-progress group and would cancel a live review for nothing, so a Gitea ready is the serve's next tick.
READY_ONLY: Final = f'!(github.event.pull_request.draft || {_wip("github.event.pull_request.title")})'


def draft_title(title: str) -> str:
    """*title* as Gitea reads a draft: :data:`DRAFT_PREFIX` once."""
    return title if title.upper().startswith(WIP_PREFIXES) else DRAFT_PREFIX + title


def ready_title(title: str) -> str:
    """*title* with its work-in-progress prefix removed."""
    for prefix in WIP_PREFIXES:
        if title.upper().startswith(prefix):
            return title[len(prefix) :].lstrip()
    return title


def _labels(raw: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(label['name']) for label in raw.get('labels') or ())


def _issue(raw: Mapping[str, Any]) -> Issue:
    return Issue(
        raw['number'],
        raw['title'],
        raw['state'],
        raw.get('body') or '',
        raw['html_url'],
        raw['user']['login'],
        _labels(raw),
    )


def pull_of(raw: Mapping[str, Any]) -> PullRequest:
    """A forge's pull-request JSON as a :class:`PullRequest`."""
    issue = _issue(raw)
    return PullRequest(
        issue.number,
        issue.title,
        issue.state,
        issue.body,
        issue.url,
        issue.author,
        raw['head']['ref'],
        raw['base']['ref'],
        raw['head'].get('sha') or '',
        issue.labels,
        bool(raw.get('draft')) or issue.title.upper().startswith(WIP_PREFIXES),
        bool(raw.get('merged') or raw.get('merged_at')),
        fork=_forked(raw),
        merge_sha=(raw.get('merge_commit_sha') or '') if raw.get('merged') or raw.get('merged_at') else '',
        created=raw.get('created_at') or '',
    )


def _forked(raw: Mapping[str, Any]) -> bool:
    """Whether a pull-request JSON's head repository is not its base's; an answer naming no head repo is not."""
    if 'repo' not in raw['head']:
        return False
    theirs, ours = raw['head']['repo'] or {}, raw['base'].get('repo') or {}
    return not theirs or theirs.get('full_name') != ours.get('full_name')


def comment_of(raw: Mapping[str, Any]) -> Comment:
    """A forge's comment JSON as a :class:`Comment`."""
    return Comment(raw['id'], raw.get('body') or '', raw['html_url'], (raw.get('user') or {}).get('login', ''),
                   raw.get('created_at') or '')  # fmt: skip
