"""THE RECORD BEHIND A PART'S STATUS, read for ``forge status show`` (:mod:`dev_lab.dev.forgestatus`).

A verdict line answers "is it green"; why it is red is in the part's run record. That record is the status's
target when it is an attachment, else the newest ``run-<sha>-<part>-<req>.json.gz`` on the records home
(:mod:`dev_lab.dev.forgerecords`) -- a final record (one carrying ``cells``) over the in-flight ledger
(:mod:`dev_lab.dev.forgerunshow`). It is fetched through the forge client WITH its credential, so only from the
forge's own hosts over https -- a target elsewhere is refused unfetched, or it would carry the token there; a forge's
SIGN-IN page (what an unauthenticated read of a Gitea attachment answers) is never taken for a record but named an
authentication failure, and a lookup that finds nothing says which lookup it was, where, and the door.

Split out of :mod:`dev_lab.dev.forgestatus` (MODULE-SIZE-ALARM) along its seam: that module posts and lists
statuses; this one reads what a status points at.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final, cast
from urllib.parse import urlsplit

from lab_commons.hpc.testcells import TestCell
from lab_commons.outcomes import Status

from dev_lab.dev.forgecontexts import CONTEXT_PREFIX
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerecords import listing
from dev_lab.dev.forgetoken import TICK_SCOPES
from dev_lab.dev.venvpath import running_interpreter

if TYPE_CHECKING:
    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client

__all__ = [
    'ATTACHMENT_SEGMENTS',
    'FAILING_LIMIT',
    'RECORD_DOOR',
    'RECORD_SUFFIX',
    'WHY_TAIL',
    'attached',
    'not_ok',
    'record',
    'red_lines',
]

#: How many failing node ids ``status show`` prints before it says how many it left out.
FAILING_LIMIT: Final = 20
#: How many trailing lines of a not-ok test's reason ``status show`` prints under it.
WHY_TAIL: Final = 5

#: A run record's file suffix (``lab_commons.hpc.records``: ``run-<sha>-<part>-<req>.json.gz``).
RECORD_SUFFIX: Final = '.json.gz'
#: URL path segments of a forge ATTACHMENT: a Gitea attachment (``/attachments/<uuid>``, no suffix) or a release
#: asset. A target holding one is an attached record and is read as one; any other target -- an outage's Actions run
#: page -- is no record, and fetching it as one reads the HTML page's 406.
ATTACHMENT_SEGMENTS: Final = ('/attachments/', '/releases/download/')
#: The door that reads what a run published on the records home through the forge client (no ssh, no tree).
RECORD_DOOR: Final = 'python -m dev_lab.dev.forge run show {sha}'


def attached(url: str) -> bool:
    """Whether *url* is a forge attachment, read as a record; any other target is no record."""
    path = urlsplit(url).path
    return path.endswith(RECORD_SUFFIX) or any(segment in path for segment in ATTACHMENT_SEGMENTS)


#: What only a forge's SIGN-IN page holds: an unauthenticated read of an attachment answers it with 200.
_SIGN_IN_MARKS: Final = (b'/user/login', b'sign in', b'/login')
#: The door that stores a forge token.
_AUTH_DOOR: Final = f'{running_interpreter()} -m dev_lab.dev.forge auth login'

#: A record as read: its body and the URL it was read at.
_Read = tuple[Mapping[str, Any], str]


def _sign_in(payload: bytes) -> bool:
    """Whether *payload* is a forge's SIGN-IN page: an HTML document naming its login form."""
    head = payload[:65536].lower()
    return head.lstrip().startswith((b'<!doctype html', b'<html')) and any(mark in head for mark in _SIGN_IN_MARKS)


def _fetch(client: Client, url: str, door: str) -> _Read | str:
    """The run record at *url*, fetched with the client's credential, or why it is not one."""
    unreadable = f'  the record is attached at {url} but could not be read as a run record ({{}}); door: {door}'
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc.lower() not in client.backend.credential_hosts(client.forge):
        return f'  record target {url} is not on this forge ({client.forge.host}); not fetched; door: {door}'
    try:
        payload = client.download(url)
    except (ForgeCallFailed, OSError) as failed:
        return unreadable.format(failed)
    if _sign_in(payload):  # never a record: the forge refused the read and answered its login form
        return (
            f'  the record at {url} answered the forge SIGN-IN page, not a record: the read was not authenticated '
            f'-- the stored token is missing, expired or lacks the scopes {TICK_SCOPES}; store one: {_AUTH_DOOR}; '
            f'door: {door}'
        )
    try:
        body = json.loads(gzip.decompress(payload).decode('utf-8'))
    except (OSError, ValueError) as failed:
        return unreadable.format(failed)
    return (body, url) if isinstance(body, Mapping) else unreadable.format('not a JSON object')


def record(status: CommitStatus, client: Client, sha: str) -> _Read | str:
    """The record behind *status*: its attached target, else the newest on the records home; or which lookup failed.

    A target that is no attachment (none, or an outage's run page) sends the reader to the records home, where a
    part's records are ``run-<sha>-<part>-<req>.json.gz`` (:mod:`dev_lab.dev.forgerecords`); a final record (one
    carrying ``cells``) wins over the in-flight ledger.
    """
    door = RECORD_DOOR.format(sha=sha)
    if attached(status.url):
        return _fetch(client, status.url, door)
    target = f'its target {status.url} is no attachment' if status.url else 'the status names none'
    if not status.context.startswith(CONTEXT_PREFIX):  # only a part's records are named on the home
        no_part = f'{status.context} is no {CONTEXT_PREFIX}<part> the records home names'
        return f'  no record: {target}, and {no_part}; door: {door}'
    named = f'run-{sha}-{status.context.removeprefix(CONTEXT_PREFIX)}-'
    home = f'the records home of {client.forge.identity}'
    try:
        held = [item for item in listing(client) if item.name.startswith(named) and item.name.endswith(RECORD_SUFFIX)]
    except ForgeCallFailed as failed:
        return f'  no record read: {target}, and {home} could not be listed ({failed}); door: {door}'
    if not held:
        return (
            f'  no record: {target}, and {home} holds no {named}<req>{RECORD_SUFFIX} '
            f'(a final record or the in-flight ledger); door: {door}'
        )
    ledger: _Read | None = None
    for item in reversed(held):  # newest first
        read = _fetch(client, item.url, door)
        if isinstance(read, str) or 'cells' in read[0]:
            return read
        ledger = ledger or read
    return cast('_Read', ledger)


def not_ok(body: Mapping[str, Any]) -> tuple[dict[str, TestCell], int]:
    """``({node: cell} of every test not ``ok``, how many cells)`` in a run record's *body*."""
    cells = body.get('cells') or {}
    found = {node: TestCell.from_plain(plain) for node, plain in cells.items() if isinstance(plain, Mapping)}
    return {node: cell for node, cell in sorted(found.items()) if cell.status is not Status.OK}, len(cells)


def _tail(why: str) -> list[str]:
    """The last :data:`WHY_TAIL` non-empty lines of *why*, indented under the test they explain."""
    return [f'      {line}' for line in [line for line in why.splitlines() if line.strip()][-WHY_TAIL:]]


def _ledger_lines(body: Mapping[str, Any], url: str, door: str) -> tuple[str, ...]:
    """What an in-flight ledger's rounds lost so far: each id, its kind and why (:mod:`dev_lab.dev.forgerunshow`)."""
    lost = [one for done in body.get('rounds') or () for one in done.get('lost') or ()]
    shown = [f'  - {one.get("id")}  {one.get("kind")}  {one.get("why") or ""}'.rstrip() for one in lost]
    more = [f'  ... and {len(lost) - FAILING_LIMIT} more'] if len(lost) > FAILING_LIMIT else []
    said = f'  no final record: its in-flight ledger {url} lost {len(lost)} id(s)'
    return (said, *shown[:FAILING_LIMIT], *more, f'  what the run published: {door}')


def red_lines(
    status: CommitStatus, client: Client, sha: str, known: Mapping[str, frozenset[str]] | None
) -> tuple[str, ...]:
    """Every test the record behind *status* does not call ``ok``, with its own word and why, or why it cannot say.

    With *known* (the base's not-ok nodes per part), each is labeled ``inherited`` (red on the base too) or ``NEW``.
    """
    read = record(status, client, sha)
    if isinstance(read, str):
        return (read,)
    body, url = read
    if 'cells' not in body:
        return _ledger_lines(body, url, RECORD_DOOR.format(sha=sha))
    reds, total = not_ok(body)
    base = known.get(status.context) if known is not None else None

    def label(node: str) -> str:
        if known is None:
            return ''
        return '  inherited' if base is not None and node in base else '  NEW'

    nodes = list(reds)
    shown = [
        line
        for node in nodes[:FAILING_LIMIT]
        for line in (f'  - {node}  {reds[node].word()}{label(node)}', *_tail(reds[node].why))
    ]
    more = [f'  ... and {len(nodes) - FAILING_LIMIT} more'] if len(nodes) > FAILING_LIMIT else []
    tally = []
    if known is not None:
        new = sum(1 for node in nodes if label(node) == '  NEW')
        tally = [f'  against the base: {len(nodes) - new} inherited, {new} new']
    return (f'  not ok: {len(nodes)} of {total} test(s)', *tally, *shown, *more, f'  record: {url}')


__provenance__ = ('original',)
