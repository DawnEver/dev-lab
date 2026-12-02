"""The forge issues the schedule reads: request and backfill issues by label, and the optional-listing rule.

:mod:`dev_lab.dev.forgeschedule` turns these into candidates; this module only lists them.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev._forgeschedule_requests import issue_labels
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgework import is_pull

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.forgework import Client

#: The label of an issue naming integration commits to queue, one 40-hex sha a line (:mod:`dev_lab.dev.forgebackfill`).
BACKFILL_LABEL: Final = 'backfill'
_FULL_SHA: Final = re.compile(r'[0-9a-f]{40}')


def backfilled(client: Client) -> tuple[str, ...]:
    """Every sha an open :data:`BACKFILL_LABEL` issue names, in issue order, each once."""
    bodies = (str(raw.get('body') or '') for raw in labeled_issues(client, BACKFILL_LABEL))
    named = (line.strip().lower() for body in bodies for line in body.splitlines())
    return tuple(dict.fromkeys(line for line in named if _FULL_SHA.fullmatch(line)))


def labeled_issues(client: Client, label: str) -> tuple[dict[str, Any], ...]:
    """Open issues carrying *label*, raw (pull requests excluded) -- every page, one call shape on both forges.

    A page shorter than :data:`ISSUE_PAGE` is the last: request #51 is as visible as request #1.
    """
    query = client.backend.list_query.format(state='open', limit=ISSUE_PAGE) + '&labels=' + urllib.parse.quote(label)
    found: list[dict[str, Any]] = []
    page = 1
    while True:
        listed = client.call('GET', f'{client.repo}/issues?{query}&page={page}') or []
        found += [raw for raw in listed if not is_pull(raw) and label in issue_labels(raw)]
        if len(listed) < ISSUE_PAGE:
            return tuple(found)
        page += 1


#: Issues read per page of :func:`labeled_issues`.
ISSUE_PAGE: Final = 50


def optional[T](what: str, listing: Callable[[], Sequence[T]], say: Callable[[str], None]) -> Sequence[T]:
    """An OPTIONAL listing: one that fails is said and served as empty; a credential refusal still raises.

    The integration head and the claims are ESSENTIAL -- without them nothing can be produced, so they
    raise. Open PRs and request issues only ADD candidates: losing them must not cost the head its part.
    """
    try:
        return listing()
    except ForgeCallFailed as failed:
        if failed.credential_refused:
            raise
        say(f'[serve] skipped the {what}: {failed}')
        return ()
