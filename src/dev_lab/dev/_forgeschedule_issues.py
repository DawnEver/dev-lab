"""The forge issues read by label, and the optional-listing rule the schedule applies to every optional listing."""

from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgework import is_pull

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_lab.dev.forgework import Client


def issue_labels(raw: Mapping[str, Any]) -> tuple[str, ...]:
    """The label names a raw forge issue carries."""
    return tuple(str(label['name']) for label in raw.get('labels') or ())


def labeled_issues(client: Client, label: str) -> tuple[dict[str, Any], ...]:
    """Open issues carrying *label*, raw (pull requests excluded) -- every page, one call shape on both forges.

    A page shorter than :data:`ISSUE_PAGE` is the last: issue #51 is as visible as issue #1.
    """
    query = client.backend.list_query.format(state='open', limit=ISSUE_PAGE) + '&labels=' + urllib.parse.quote(label)
    found: list[dict[str, Any]] = []
    page = 1
    while True:
        listed: list[dict[str, Any]] = client.call('GET', f'{client.repo}/issues?{query}&page={page}') or []
        found += [raw for raw in listed if not is_pull(raw) and label in issue_labels(raw)]
        if len(listed) < ISSUE_PAGE:
            return tuple(found)
        page += 1


#: Issues read per page of :func:`labeled_issues`.
ISSUE_PAGE: Final = 50


def optional[T](what: str, listing: Callable[[], Sequence[T]], say: Callable[[str], None]) -> Sequence[T]:
    """An OPTIONAL listing: one that fails is said and served as empty; a credential refusal still raises.

    The integration head and the claims are ESSENTIAL -- without them nothing can be produced, so they
    raise. Open PRs and requests only ADD candidates: losing them must not cost the head its part.
    """
    try:
        return listing()
    except ForgeCallFailed as failed:
        if failed.credential_refused:
            raise
        say(f'[serve] skipped the {what}: {failed}')
        return ()
