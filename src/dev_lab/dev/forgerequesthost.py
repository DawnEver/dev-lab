"""How a serving host treats a request: whose it runs, the reminder it posts, and the result it settles.

Split from :mod:`dev_lab.dev.forgerequest` (the module-size band): what that module declares, this one does on
a ``forge serve`` host -- trust (:func:`untrusted`), the one unadmitted comment (:func:`remind`), the one reply
naming the request form to an ask that is not one (:func:`answer_malformed`), and the exit code turned into a
status and an issue comment (:func:`result`, :func:`settle`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

import lab_commons.launch as _door
from lab_commons.compute.model import REQUEST
from lab_commons.config import section

from dev_lab.dev.forge import _GIT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import add_label
from dev_lab.dev.forgepulls import Marker, comment_upsert
from dev_lab.dev.forgerequest import TESTS, parse_body, request_body
from dev_lab.dev.producer import Owner, ProducerExit, release_reason

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from datetime import datetime
    from pathlib import Path

    from lab_commons.compute.model import Candidate, Ranked

    from dev_lab.dev.forgehosts import HostCard
    from dev_lab.dev.forgework import Client

__all__ = [
    'DONE_LABEL',
    'NEED_VERIFY',
    'REQUESTS_TABLE',
    'TAIL_LINES',
    'UNADMITTED',
    'answer_malformed',
    'remind',
    'request_authors',
    'request_form',
    'result',
    'settle',
    'unclaimed_cause',
    'untrusted',
]

#: How many log lines the result comment quotes.
TAIL_LINES: Final = 40


#: The machine-file table naming whose requests this host runs off the trunks: ``authors = ["<login>", ...]``.
REQUESTS_TABLE: Final = 'requests'


def request_authors() -> frozenset[str]:
    """The logins this host runs a request for at ANY served sha (its machine file's ``[requests] authors``)."""
    table = section(REQUESTS_TABLE)
    authors = table.get('authors', [])
    if set(table) - {'authors'} or not isinstance(authors, list) or not all(isinstance(a, str) for a in authors):
        msg = f'[{REQUESTS_TABLE}] takes only authors = ["<forge login>", ...]'
        raise ValueError(msg)
    return frozenset(authors)


def untrusted(root: Path, sha: str, author: str, *, trunks: Sequence[str], authors: Collection[str]) -> str:
    """Why this host does not run *author*'s request at *sha*, ``''`` when it does.

    A request runs its sha's code on another person's box: only code reviewed onto one of *trunks* (origin's
    integration branch or trunk) runs for anyone; code anywhere else runs only for an author this host's
    machine file allows (:func:`request_authors`).
    """
    if author and author in authors:
        return ''
    for ref in trunks:
        done = _door.run(
            [_GIT, '-C', str(root), 'merge-base', '--is-ancestor', sha, f'refs/remotes/origin/{ref}'],
            capture_output=True,
            check=False,
        )
        if done.returncode == 0:
            return ''
    who = author or 'its unresolved author'
    on = ' nor '.join(trunks)
    return (
        f"{sha[:12]} is on neither {on}, and {who} is not in this host's [{REQUESTS_TABLE}] authors: land it on "
        f"{trunks[0]}, or add {who} to [{REQUESTS_TABLE}] authors in this account's hosts/<cluster>-<user>.toml"
    )


#: The mark of the one comment a request waiting past ``request_unadmitted`` gets.
UNADMITTED: Final = '**unadmitted**'


def unclaimed_cause(
    needs: frozenset[str] | None, cards: Sequence[HostCard], *, here: frozenset[str], me: str, now: datetime
) -> str:
    """Why NO host took a request needing *needs*: no live host has them, or every one that has them is busy.

    *here* is what this host (*me*) has; *cards* every host card, a stale one no host. ``None`` needs: the
    request's producer is unreadable at its sha, so no host can take it.
    """
    if needs is None:
        return 'its producer is not declared readably at its sha: no host can take it'
    able = [me] if needs <= here else []
    able += [
        card.host
        for card in cards
        if card.host != me and not card.stale(now) and needs <= {*card.supply, *card.tools_present(), card.platform}
    ]
    if not able:
        return f'no live host has its needs ({", ".join(sorted(needs)) or "none"})'
    return f'all slots busy on every live host with its needs ({", ".join(sorted(able))})'


def remind(
    client: Client,
    queue: Sequence[Ranked],
    *,
    hours: float,
    host: str,
    cause: Callable[[Candidate], str] = lambda _one: '',
) -> list[str]:
    """Comment ONCE on each request of *queue* blocked past *hours*, naming why no host took it and why *host* did not.

    The requester otherwise learns nothing but by polling ``forge queue``. *cause* is why no host took it
    (:func:`unclaimed_cause`). The issue's comments are read first: one carrying :data:`UNADMITTED` means it was
    told. A forge call that fails is said, never raised.
    """
    said = []
    for item in queue:
        one = item.candidate
        if one.kind != REQUEST or not item.blocked or item.wait_h < hours:
            continue
        path = f'{client.repo}/issues/{one.number}/comments'
        try:
            if any(UNADMITTED in str(raw.get('body') or '') for raw in client.call('GET', path) or ()):
                continue
            why = f' -- {named}' if (named := cause(one)) else ''
            client.issue_comment(
                one.number,
                f'{UNADMITTED} for {item.wait_h:.0f} h: no host has claimed this request{why}. {host}: {item.blocked}',
            )
        except ForgeCallFailed as failed:
            said.append(f'could not tell issue/{one.number} it waits: {failed}')
        else:
            said.append(f'told issue/{one.number} it waited {item.wait_h:.0f} h unadmitted')
    return said


def result(code: int, host: str, *, outage: Owner | None, detail: str = '') -> tuple[str, str]:
    """The ``(state, description)`` a request's producer exiting *code* on *host* settles it with; *detail* ends it."""
    if code == ProducerExit.PASS:
        return 'success', f'request done: exit 0 on {host}{detail}'
    if code == ProducerExit.FAIL:
        return 'failure', f'request failed: exit 1 on {host}{detail}'
    return 'error', release_reason(code, outage=outage, detail=detail)


#: The label a request whose producer exited 0 gets as it is closed: done, its result on the closed issue.
DONE_LABEL: Final = 'request:done'


def settle(
    client: Client,
    number: int,
    state: str,
    description: str,
    *,
    log: str,
    host: str,
    record: tuple[str, Sequence[tuple[str, str]]],
) -> None:
    """Comment the outcome, where its record is kept, each file's sha256 and the log's tail on issue *number*.

    A success is labeled :data:`DONE_LABEL` and CLOSED (user ruling 2026-11-19: issues never pile up as event
    records); the result stays readable on the closed issue and on the sha's status. A failure stays OPEN: it is
    a need the requester still holds.
    """
    tail = '\n'.join(log.rstrip().splitlines()[-TAIL_LINES:])
    kept, files = record
    sums = ''.join(f'- `{digest}`  {name}\n' for name, digest in files) or '- (no file)\n'
    where = f'record: `{kept}` on {host}' if kept else f'record: none declared on {host}'
    body = f'**{state}** -- {description}\n\n{where}\n\nsha256:\n\n{sums}\nlog tail:\n\n```\n{tail}\n```'
    client.issue_comment(number, body)
    if state == 'success':
        add_label(client, number, DONE_LABEL)
        client.issue_close(number)


__provenance__ = ('original',)


#: The label a free-text ask for a verification carries; serve answers one whose body is no request with the form.
NEED_VERIFY: Final = 'kind:need verify'


def request_form(label: str) -> str:
    """The reply naming the exact request form: the TOML body a ``forge serve`` host parses, under *label*."""
    form = request_body(TESTS, '<40-hex commit>', ['tests/test_a.py'])
    return (
        f'This issue asks for a run, but its body is not a request: no host reads free text. A request is an issue '
        f'labeled `{label}` whose body is exactly this TOML (the producer a name the repository declares at that '
        f'sha under `[tool.dev_lab.requests]`, or `{TESTS}` with `paths`):\n\n```toml\n{form}```\n\n'
        f'Edit this body into that form and label it `{label}`, or open one with `python -m dev_lab.dev.forge try '
        f'<paths>`. This is said once.'
    )


def answer_malformed(
    client: Client,
    issues: Sequence[Mapping[str, Any]],
    *,
    label: str,
    upsert: Callable[..., tuple[str, object]] = comment_upsert,
) -> list[str]:
    """Reply ONCE to each of *issues* whose body names no ``producer`` and full ``sha``, naming the request form.

    The reply carries :attr:`Marker.REQUEST_FORM`, so a later tick finds it and posts nothing (``unchanged``); a
    body that is a request is never answered. A forge call that fails is said, never raised.
    """
    said: list[str] = []
    for raw in issues:
        if all(parse_body(str(raw.get('body') or ''))):
            continue
        number = int(raw['number'])
        try:
            done, _ = upsert(client, number, kind=Marker.REQUEST_FORM, text=request_form(label))
        except ForgeCallFailed as failed:
            said.append(f'could not tell issue/{number} the request form: {failed}')
            continue
        if done == 'created':
            said.append(f'told issue/{number} the request form (its body is no request)')
    return said
