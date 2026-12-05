"""A REQUEST CLOSES ONCE NOTHING WAITS ON IT: superseded on its ref, its ref finished, or its verdict posted.

THE FLOOD (a consumer forge, 2026-12-04): 138 open request issues, 12 for the current head of an open PR. Each push
opened one more (``forge try``) and nothing closed the last; ``forge tidy``'s age rule (14 d) waited on the wrong key.

A request names the branch it was asked on (:func:`~dev_lab.dev.forgerequest.parse_ref`). Each rule closes it with a
comment on the issue naming its cause -- reopening undoes it:

* SUPERSEDED: a newer open request (higher number) for the same producer on the same ref at another sha -- ONE open
  request per (ref, producer). A unit request (:data:`~dev_lab.dev.forgerequest.UNIT`) is excepted: each is its own
  job, never a version of another. A DUPLICATE -- the same producer, sha and paths as a newer one -- goes whatever
  its ref. ``forge request`` and ``forge try`` close what their new request supersedes as they open it
  (:func:`close_superseded`); ``forge tidy`` closes the rest.
* ITS REF MOVED ON: its ref is the head of an open pull request whose head is now another commit -- a run of a
  head the branch left judges nothing the PR will merge.
* ITS REF FINISHED: its ref has no open pull request and its last one into the integration branch was merged or
  closed, or origin no longer holds the branch.
* ITS VERDICT POSTED: its ``request/<n>`` status on its sha is ``success`` or ``failure``, or ``error`` refused at
  its commit (:data:`~dev_lab.dev.forgeclaim.REFUSED_AT_COMMIT`). A released run (any other ``error``) is queued
  again, so it stays open.

``forge tidy`` (:mod:`dev_lab.dev.forgetidy`) applies every rule each serve tick and once by hand (``--dry-run``
lists each close and its cause, writing nothing).
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev._forgeschedule_issues import labeled_issues
from dev_lab.dev.forgeclaim import REFUSED_AT_COMMIT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import pr_by_head, pr_list
from dev_lab.dev.forgerequest import UNIT, parse_body, parse_paths, parse_ref, request_context
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.forgework import Client

__all__ = ['close_request', 'close_superseded', 'finished', 'superseded']

_NOT_FOUND: Final = 404
#: The verdict states a request settles with; ``error`` is one only when refused at its commit.
_VERDICTS: Final = frozenset({'success', 'failure'})


def superseded(requests: Sequence[Mapping[str, Any]]) -> dict[int, tuple[int, str]]:
    """Number -> (the newer request's number, why), for each of the open *requests* a newer one supersedes."""
    why: dict[int, tuple[int, str]] = {}
    newest_ask: dict[tuple[str, str, tuple[str, ...]], int] = {}
    newest_on: dict[tuple[str, str], tuple[int, str]] = {}
    for raw in sorted(requests, key=lambda raw: int(raw['number']), reverse=True):
        number, body = int(raw['number']), str(raw.get('body') or '')
        producer, sha = parse_body(body)
        if not sha:
            continue
        ask = (producer, sha, parse_paths(body))
        if (newer := newest_ask.setdefault(ask, number)) != number:
            why[number] = (newer, f'duplicate of #{newer}: the same {producer} request at {sha[:12]}')
            continue
        ref = parse_ref(body)
        if not ref or producer == UNIT:
            continue
        newer, at = newest_on.setdefault((ref, producer), (number, sha))
        if at != sha:
            why[number] = (newer, f'superseded by #{newer} at {at[:12]}: a newer {producer} request on {ref}')
    return why


def _branch_gone(client: Client, ref: str) -> bool:
    try:
        client.call('GET', f'{client.repo}/branches/{urllib.parse.quote(ref, safe="/")}')
    except ForgeCallFailed as failed:
        if failed.report.attempts and failed.report.attempts[-1].returncode == _NOT_FOUND:
            return True
        raise
    return False


def _ref_finished(client: Client, ref: str, integration: str) -> str:
    """Why nothing on *ref* waits any more (its last PR merged or closed, its branch gone); ``''`` while it may."""
    pull = pr_by_head(client, ref, integration)
    if pull is not None and pull.state != 'open':
        return (
            f'its pull request #{pull.number} into {integration} was {"merged" if pull.merged else "closed unmerged"}'
        )
    if _branch_gone(client, ref):
        return f'its branch {ref} is gone from origin'
    return ''


def _moved_on(pull: PullRequest | None, sha: str) -> str:
    """Why the open *pull* left the request at *sha* behind (its head is another commit); ``''`` while it is not."""
    if pull is None or not pull.head_sha or pull.head_sha == sha:
        return ''
    return f'superseded: its pull request #{pull.number} head moved on to {pull.head_sha[:12]}'


def _verdict(client: Client, number: int, sha: str) -> str:
    """The verdict posted on *sha* for request *number*, said; ``''`` while none is."""
    context = request_context(number)
    posted = next((one for one in status_list(client, sha) if one.context == context), None)
    if posted is None:
        return ''
    if posted.state in _VERDICTS or (posted.state == 'error' and REFUSED_AT_COMMIT in posted.description):
        return f'its verdict is posted: {context} {posted.state} at {sha[:12]} -- {posted.description}'
    return ''


def finished(
    client: Client, requests: Sequence[Mapping[str, Any]], *, integration: str, skip: Callable[[int], bool]
) -> dict[int, str]:
    """Number -> why, for each of the open *requests* (but those *skip* names) whose ref finished or verdict is posted.

    Open PR heads are read once; each other ref is asked once, and each sha's statuses once.
    """
    if not requests:
        return {}
    open_heads = {pull.head: pull for pull in pr_list(client) if not pull.fork}
    refs: dict[str, str] = {}
    why: dict[int, str] = {}
    for raw in requests:
        number, body = int(raw['number']), str(raw.get('body') or '')
        _producer, sha = parse_body(body)
        if skip(number) or not sha:
            continue
        ref = parse_ref(body)
        if ref and ref not in open_heads and ref not in refs:
            refs[ref] = _ref_finished(client, ref, integration)
        if cause := _moved_on(open_heads.get(ref), sha) or refs.get(ref, '') or _verdict(client, number, sha):
            why[number] = cause
    return why


def close_request(client: Client, number: int, why: str, *, by: str) -> None:
    """Close request *number*, its comment naming *why* and who closed it (*by*); reopening undoes it."""
    client.issue_comment(number, f'Closed by `{by}`: {why}. Reopen to undo.')
    client.issue_close(number)


def close_superseded(client: Client, newest: int, label: str) -> list[str]:
    """Close every open request (labeled *label*) the new request *newest* supersedes or duplicates; a line each."""
    said: list[str] = []
    for number, (newer, cause) in sorted(superseded(labeled_issues(client, label)).items()):
        if newer != newest:
            continue
        close_request(client, number, cause, by='forge request')
        said.append(f'closed #{number}: {cause}')
    return said


__provenance__ = ('original',)
