"""LAND VERDICTS RESOLVED BY THE HEAD THEY NAME, not by the PR number they cite.

A reviewer's verdict line -- ``FIRST-REVIEW: <word>`` anywhere in a line, or a line opening with the word ``LAND`` --
may cite a PR number (``#N``) and a head sha. A task PR that merges continues under a NEW number with the same head
branch (#3345 -> #3374), and reviewers keep citing the merged, dead number: read by number alone, that LAND is lost
(one was missed for 1h35m). So a line naming a sha is attached to the OPEN PR whose head is that sha, wherever it was
posted and whatever number it cites; a line naming no sha keeps its old meaning: the thread it is posted on.

Where verdicts are read (:func:`sources`): the PR's own thread, the threads of the closed PRs of its head branch (its
predecessors, where a dead number's LAND sits) and the declared board threads.

Every misdirection is SAID, one line each (:func:`resolve`): ``LAND for <sha> cites merged PR #N; the open PR with
that head is #M``, and when no open PR has the head, that the head moved or the PR is gone.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['LAND_WORD', 'Resolved', 'Verdict', 'is_verdict_line', 'resolve', 'sources', 'verdicts']

#: The verdict word a PR lands on; a bare ``LAND`` line says it too.
LAND_WORD: Final = 'land'
_FIRST: Final = re.compile(r'FIRST-REVIEW:\s*([a-z-]+)')
_LAND: Final = re.compile(r'^\W*LAND\b')
_CITED: Final = re.compile(r'#(\d+)')
_SHA: Final = re.compile(r'\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b')


def is_verdict_line(line: str) -> bool:
    """Whether *line* is a reviewer's verdict line in the family's verdict grammar, whatever its word."""
    return bool(_FIRST.search(line) or _LAND.match(line))


@dataclass(frozen=True)
class Verdict:
    """One verdict line: its word, the comment id it came in (forge-wide ascending), its thread, cited PR and sha."""

    word: str
    order: int
    thread: int
    cited: int = 0
    sha: str = ''


def verdicts(body: str, *, thread: int, order: int) -> list[Verdict]:
    """Every verdict line of one comment *body* posted on *thread*, in reading order."""
    found: list[Verdict] = []
    for line in body.splitlines():
        words = _FIRST.findall(line) or ([LAND_WORD] if _LAND.match(line) else [])
        if not words:
            continue
        cited = _CITED.search(line)
        sha = _SHA.search(line.replace('FIRST-REVIEW:', ''))
        found.extend(
            Verdict(word, order, thread, int(cited.group(1)) if cited else 0, sha.group(0) if sha else '')
            for word in words
        )
    return found


@dataclass(frozen=True)
class Resolved:
    """What one PR's verdicts say: the words attached to it, oldest first, and one line per misdirection.

    *shas* is the head sha each word names (``''`` for a sha-less line), aligned with *words*.
    """

    words: tuple[str, ...]
    notes: tuple[str, ...]
    shas: tuple[str, ...] = ()

    @property
    def latest(self) -> str:
        """The latest attached word; empty when none."""
        return self.words[-1] if self.words else ''

    @property
    def latest_sha(self) -> str:
        """The sha the latest attached word names; empty when it names none, or there is none."""
        return self.shas[-1] if self.shas else ''


def resolve(pull: PullRequest, found: Iterable[Verdict], *, open_heads: Mapping[str, int],
            states: Mapping[int, str]) -> Resolved:  # fmt: skip
    """*pull*'s verdicts among *found*: a sha-naming line by the open PR with that head, a sha-less one by thread.

    *open_heads* maps each open PR's head sha to its number; *states* the known state (``open``, ``merged``,
    ``closed``) of every PR number that may be cited.
    """
    words: list[str] = []
    shas: list[str] = []
    notes: list[str] = []
    for one in sorted(found, key=lambda verdict: verdict.order):
        if not one.sha:
            if one.thread == pull.number:
                words.append(one.word)
                shas.append('')
            continue
        owner = next((number for sha, number in open_heads.items() if sha.startswith(one.sha)), 0)
        cited = one.cited or one.thread
        if owner == pull.number:
            words.append(one.word)
            shas.append(one.sha)
            if cited != pull.number:
                notes.append(f'{one.word.upper()} for {one.sha[:12]} cites {states.get(cited, "another")} PR '
                             f'#{cited}; the open PR with that head is #{pull.number}')  # fmt: skip
        elif not owner and cited == pull.number:
            notes.append(f'{one.word.upper()} for {one.sha[:12]} cites PR #{cited}; no open PR has that head (the '
                         f'head moved to {pull.head_sha[:12]}, or the PR is gone)')  # fmt: skip
        elif not owner and states.get(cited, 'open') != 'open':
            notes.append(f'{one.word.upper()} for {one.sha[:12]} cites {states[cited]} PR #{cited}; no open PR has '
                         f'that head (the head moved, or the PR is gone)')  # fmt: skip
    return Resolved(tuple(words), tuple(dict.fromkeys(notes)), tuple(shas))


def _state(pull: PullRequest) -> str:
    return 'merged' if pull.merged else pull.state


def sources(client: Client, pull: PullRequest, *, boards: Sequence[int] = ()) -> Resolved:
    """*pull*'s verdicts read from its thread, its head branch's closed PRs and the *boards*, resolved by head."""
    # The forge client stays off the hook path: the walls read only the verdict grammar (test_dev_hook_budget).
    from dev_lab.dev.forgepulls import comment_list, pr_list  # noqa: PLC0415

    opened = pr_list(client)
    closed = [one for one in pr_list(client, state='closed') if one.head == pull.head and one.number != pull.number]
    states = {one.number: _state(one) for one in (*opened, *closed, pull)}
    threads = dict.fromkeys((pull.number, *(one.number for one in closed), *boards))
    found = [
        verdict
        for thread in threads
        for comment in comment_list(client, thread)
        for verdict in verdicts(comment.body, thread=thread, order=comment.id)
    ]
    open_heads = {one.head_sha: one.number for one in (*opened, pull) if one.state == 'open' and one.head_sha}
    return resolve(pull, found, open_heads=open_heads, states=states)


# ORIGINAL: 2026-12-07, a LAND cited on a merged task PR's dead number missed for 1h35m (resolve by head, not number)
__provenance__ = ('original',)
