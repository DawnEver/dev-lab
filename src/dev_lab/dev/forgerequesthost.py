"""How a serving host treats a request: whose it runs, the reminder it posts, and the result it settles.

Split from :mod:`dev_lab.dev.forgerequest` (the module-size band): what that module declares, this one does on
a ``forge serve`` host -- trust (:func:`untrusted`), the one unadmitted comment on the request's PR (:func:`remind`),
the one reply naming the request door to a free-text ask (:func:`answer_malformed`), and the exit code turned into
the verdict its status carries (:func:`result`, :func:`verdict`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

import lab_commons.launch as _door
from lab_commons.compute.model import REQUEST
from lab_commons.config import section

from dev_lab.dev.forge import _GIT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import Marker, comment_upsert
from dev_lab.dev.forgerequest import TESTS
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
    'UNADMITTED',
    'answer_malformed',
    'remind',
    'request_authors',
    'request_form',
    'result',
    'unclaimed_cause',
    'untrusted',
    'verdict',
]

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
    """Comment ONCE on the PR of each request of *queue* blocked past *hours*, naming why no host took it.

    The requester otherwise learns nothing but by polling ``forge queue``. *cause* is why no host took it
    (:func:`unclaimed_cause`). The PR's comments are read first: one carrying :data:`UNADMITTED` and the request's
    context means it was told. A request on a head with no PR (the integration tip) has nowhere to be told: skipped.
    A forge call that fails is said, never raised.
    """
    said = []
    for item in queue:
        one = item.candidate
        if one.kind != REQUEST or not one.number or not item.blocked or item.wait_h < hours:
            continue
        mark = f'{UNADMITTED} {one.ref} at {one.sha[:12]}'
        path = f'{client.repo}/issues/{one.number}/comments'
        try:
            if any(mark in str(raw.get('body') or '') for raw in client.call('GET', path) or ()):
                continue
            why = f' -- {named}' if (named := cause(one)) else ''
            client.issue_comment(
                one.number,
                f'{mark} for {item.wait_h:.0f} h: no host has claimed this request{why}. {host}: {item.blocked}',
            )
        except ForgeCallFailed as failed:
            said.append(f'could not tell PR #{one.number} its {one.ref} waits: {failed}')
        else:
            said.append(f'told PR #{one.number} its {one.ref} waited {item.wait_h:.0f} h unadmitted')
    return said


def result(code: int, host: str, *, outage: Owner | None, detail: str = '') -> tuple[str, str]:
    """The ``(state, description)`` a request's producer exiting *code* on *host* settles it with; *detail* ends it."""
    if code == ProducerExit.PASS:
        return 'success', f'request done: exit 0 on {host}{detail}'
    if code == ProducerExit.FAIL:
        return 'failure', f'request failed: exit 1 on {host}{detail}'
    return 'error', release_reason(code, outage=outage, detail=detail)


#: The label a request issue a host settled carried before D525 (read only by ``issuekind retire-notices``).
DONE_LABEL: Final = 'request:done'


def verdict(description: str, *, host: str, record: tuple[str, Sequence[tuple[str, str]]]) -> str:
    """The verdict line a request's status carries: *description*, where the record is kept on *host*, and its files.

    The line continues past the forge's limit (:func:`dev_lab.dev.forgestatus.status_post`), never cut.
    """
    kept, files = record
    where = f'record {kept} on {host}' if kept else f'no record declared on {host}'
    sums = ''.join(f'; {name} sha256 {digest}' for name, digest in files)
    return f'{description}; {where}{sums}'


__provenance__ = ('original',)


#: The label a free-text ask for a verification carries; serve answers one whose body is no request with the form.
NEED_VERIFY: Final = 'kind:need verify'


def request_form() -> str:
    """The reply naming the request door: a request is a status a ``forge serve`` host reads on a PR head (D525)."""
    return (
        'This issue asks for a run, but no host reads free text, and a request is no issue (D525): it is the '
        '`request/<producer>` status on a PR head. Ask with `python -m dev_lab.dev.forge try <paths>` (the '
        f'`{TESTS}` producer over named test files, at your pushed PR head), or `python -m dev_lab.dev.forge request '
        '<producer> --sha <head sha>` for a producer the repository declares under `[tool.dev_lab.requests]`. '
        'This is said once.'
    )


def answer_malformed(
    client: Client,
    issues: Sequence[Mapping[str, Any]],
    *,
    upsert: Callable[..., tuple[str, object]] = comment_upsert,
) -> list[str]:
    """Reply ONCE to each free-text ask in *issues*, naming the request door.

    The reply carries :attr:`Marker.REQUEST_FORM`, so a later tick finds it and posts nothing (``unchanged``). A
    forge call that fails is said, never raised.
    """
    said: list[str] = []
    for raw in issues:
        number = int(raw['number'])
        try:
            done, _ = upsert(client, number, kind=Marker.REQUEST_FORM, text=request_form())
        except ForgeCallFailed as failed:
            said.append(f'could not tell issue/{number} the request door: {failed}')
            continue
        if done == 'created':
            said.append(f'told issue/{number} the request door (a request is a status, D525)')
    return said
