"""LANDED-PRS-CLOSE: an open PR whose head is already on its base is closed with an evidence comment.

User ruling 2026-10-22: a PR whose head reached its base some other way (a Break-Glass merge, a containment
merge) stays open, and its open PR then holds its branch against every delete. Closing it is a MECHANISM.

THE ONE CRITERION is ``git merge-base --is-ancestor <head sha> origin/<base>``, read from fetched refs; no
heuristic. A contained PR gets ONE comment (a hidden marker keyed by the head sha) and is closed. Its
branch is NEVER deleted here: remote ref deletion is a human decision expressed as data (``prune_merged``,
:mod:`dev_lab.dev.branchset`), and the forge's prune of merged branches (:mod:`dev_lab.dev.branchprune`),
which runs after this step on every serve tick, is the one deleter. A PR whose head is not contained is
never touched. A closed PR is not listed again, so a second pass does nothing.

Every ``forge serve`` tick runs it over every open PR (:func:`serve_close_landed`); a person or agent runs
``python -m dev_lab.dev.forge pr close-landed [<n>...]`` or ``python -m dev_lab.dev.prlanded [<n>...]``
(:func:`main`; Gitea's light merge job runs the latter, which imports the family alone), which refuses a named PR
whose head is not contained. Each close writes one :data:`EVENT` line.

A RESCUE PR (user ruling D533: the integrator preserves a seat's local-only work as a DRAFT PR titled
``rescue: ... (D533)``, and nothing rescued is discarded without the user) is read by its title (:func:`rescued`). When
its head lands it is closed only after one ``progress`` line, cited ``D533 batch``, is appended to its branch's task
journal through the task door (:func:`record_rescue`), so the user's D533 batch lists it; its comment names the landing
commit. A record that fails keeps the PR open and says the cause and door -- never silently.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

from dev_lab.dev.checkout import git_out
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgealarm import PRUNED, Alarm
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, Marker, comment_upsert, pr_list
from dev_lab.dev.native_session import current
from dev_lab.dev.taskissue import land_named

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'EVENT',
    'close_landed',
    'close_pr',
    'landing',
    'main',
    'moved_beyond',
    'record_rescue',
    'rescued',
    'serve_close_landed',
]

#: The ``event`` of the one structured line each close writes.
EVENT: Final = 'lab_commons.forge.pr-close-landed'
_ORIGIN: Final = 'refs/remotes/origin/'
#: D533's rescue mark: a title segment ``rescue:`` (after any ``WIP:`` and ``[tag]`` prefixes) or a ``(D533)`` cite.
_RESCUE: Final = re.compile(r'^(?:WIP:\s*|\[[^\]]*\]\s*)*rescue:|\(D533\)', re.IGNORECASE)

#: Records one journal line for a landed rescue PR; returns the line written (raises on failure).
Recorder = Callable[['PullRequest', str], str]


def rescued(pr: PullRequest) -> bool:
    """Whether *pr* is a D533 rescue PR, read from its title (how the integrator's rescue titles it)."""
    return bool(_RESCUE.search(pr.title))


def record_rescue(pr: PullRequest, text: str) -> str:
    """Append *text* as a ``progress`` line to the journal of *pr*'s branch task ``pr/<task>/...``; the line."""
    from dev_lab.dev import task as door  # noqa: PLC0415 -- the door's imports only when a rescue lands

    parts = pr.head.split('/')
    if len(parts) < 3 or parts[0] != 'pr':  # noqa: PLR2004 -- pr/<task>/<feature>
        msg = f'branch {pr.head!r} names no task (pr/<task>/<feature>)'
        raise LookupError(msg)
    return door.append(parts[1], 'log', text)


def _head_sha(root: Path, pr: PullRequest) -> str:
    return pr.head_sha or (git_out(root, 'rev-parse', '--verify', '--quiet', f'{_ORIGIN}{pr.head}') or '').strip()


def landing(root: Path, pr: PullRequest) -> str:
    """The commit on origin's base that carries *pr*'s head (``''`` when the head is not contained)."""
    sha, base = _head_sha(root, pr), f'{_ORIGIN}{pr.base}'
    if not sha or git_out(root, 'merge-base', '--is-ancestor', sha, base) is None:
        return ''
    path = git_out(root, 'rev-list', '--first-parent', '--ancestry-path', '--reverse', f'{sha}..{base}') or ''
    return (path.split() or [sha])[0]


def moved_beyond(root: Path, client: Client, pr: PullRequest, *, judged: str = '') -> str:
    """The refusal when *pr*'s CURRENT head (re-read from the forge now) is not on origin's base, else ``''``.

    v1 #796: a listing or a claim sha can be stale; closing on it dropped real work, so the decision reads the head
    the forge holds at this moment and names the commits the base lacks. LANDED MEANS ANCESTRY ONLY (v1 #3611): a
    head whose diff against the base is empty but which is no ancestor of it is NOT landed -- its content is already
    on the base or was dropped -- so it is said ``nothing to land`` and left open for its owner to judge.
    """
    now = client.pr_view(pr.number).head_sha
    base = f'{_ORIGIN}{pr.base}'
    if now and git_out(root, 'merge-base', '--is-ancestor', now, base) is not None:
        return ''
    if now and now == judged:
        return (
            f'#{pr.number}: NOT closed -- nothing to land: head {now[:12]} is no ancestor of {pr.base}; its content '
            f'is already on {pr.base} or was dropped -- door: close it yourself if that is intended, or push the '
            'change again'
        )
    lacks = (git_out(root, 'log', '--oneline', '--no-decorate', f'{base}..{now}') or '').strip() if now else ''
    listed = '; '.join(lacks.splitlines()) or '(not fetched here: fetch origin and look)'
    return (
        f'#{pr.number}: NOT closed -- its current head {now[:12] or "(unknown)"} is not on {pr.base}; '
        f'{pr.base} lacks: {listed}. Door: land the branch, then re-run pr close-landed {pr.number}'
    )


def close_pr(
    root: Path,
    client: Client,
    pr: PullRequest,
    *,
    head: str,
    merged_by: str,
    session: str,
    say: Callable[[str], None],
    record: Recorder = record_rescue,
    text: str = '',
) -> str:
    """Close *pr*, whose *head* landed on its base (*merged_by*: the commit or content holding it), commenting once.

    *text* is the comment (a landing that folds it says ``folded into #N``); empty: the landed evidence line.

    Every closer comes here; the PR's CURRENT head is re-read and must be on its base (:func:`moved_beyond`).
    ``''`` when the forge's answer holds it closed; else the refusal naming what stopped it and the door.
    Every task issue *pr* names is then marked landed with the same line (:func:`taskissue.land_named`).
    """
    if moved := moved_beyond(root, client, pr, judged=head):
        return moved
    text = text or f'landed: head {head[:12]} is on {pr.base} (merged by {merged_by[:12]})'
    if rescued(pr):
        cited = (
            f'D533 batch: rescue PR #{pr.number} ({pr.head}) closed -- head {head[:12]} landed on {pr.base} by '
            f'{merged_by[:12]}; nothing lost, the user confirms or reopens'
        )
        try:
            written = record(pr, cited)
        except (LookupError, OSError, ValueError) as failed:
            return (
                f'#{pr.number}: NOT closed -- a rescue (D533) whose record for the user failed: {failed}. '
                f'Door: fix the task ledger, then re-run pr close-landed {pr.number}'
            )
        say(f'#{pr.number}: recorded for the D533 batch: {written}')
        text = (
            f'landed: head {head[:12]} landed on {pr.base} by {merged_by[:12]}. This is a rescue (D533): '
            "closed and recorded for the user's D533 batch -- nothing rescued is discarded without the user."
        )
    comment_upsert(client, pr.number, kind=Marker.LANDED, key=head, text=text)
    answer = client.call('PATCH', f'{client.repo}/pulls/{pr.number}', {'state': 'closed'})
    if (state := cast('dict[str, object]', answer).get('state') if isinstance(answer, dict) else None) != 'closed':
        return f'#{pr.number}: NOT closed -- the forge answered state {state!r}. Door: {_close_door(pr.number)}'
    line = {'event': EVENT, 'pr': pr.number, 'head': pr.head, 'sha': head, 'base': pr.base}
    say(json.dumps(line | {'merged_by': merged_by, 'session': session or None}))
    for number in land_named(client, pr, text):
        say(f'#{number}: task issue landed via #{pr.number} and closed')
    return ''


def _close_door(number: int | str) -> str:
    return f'python -m dev_lab.dev.forge pr close {number} --reason "landed"'


def close_landed(
    root: Path,
    client: Client,
    numbers: Sequence[int] = (),
    *,
    session: str,
    fetch: Callable[[Path], None],
    say: Callable[[str], None],
    summarize: bool = False,
    record: Recorder = record_rescue,
) -> int:
    """Close every open PR (or those *numbers*) whose head is on its base; 1 when a named PR was refused.

    *summarize* (the verb's) ends with one line naming what closed, or ``none landed``; the serve tick stays quiet.
    """
    fetch(root)
    opened = pr_list(client)
    wanted = [pr for pr in opened if not numbers or pr.number in numbers]
    refused = [f'#{n}: refused -- not an open PR' for n in numbers if n not in {pr.number for pr in opened}]
    closed: list[int] = []
    for pr in wanted:
        merged_by = landing(root, pr)
        if not merged_by:
            if numbers:
                refused.append(f'#{pr.number}: refused -- head {_head_sha(root, pr)[:12]} is not on {pr.base}')
            continue
        if unclosed := close_pr(
            root, client, pr, head=_head_sha(root, pr), merged_by=merged_by, session=session, say=say, record=record
        ):
            refused.append(unclosed)
            continue
        closed.append(pr.number)
    for line in refused:
        say(line)
    if summarize:
        say(f'closed {len(closed)}: ' + ' '.join(f'#{n}' for n in closed) if closed else 'none landed')
    return 1 if refused else 0


def serve_close_landed(
    root: Path, client: Client, *, say: Callable[[str], None], alarm: Callable[[Alarm], object]
) -> None:
    """The serve tick's step on any host: :func:`close_landed` over every open PR; a failure only alarms."""
    try:
        close_landed(root, client, session='forge-serve', fetch=lambda _r: None, say=say)
    except (ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:
        alarm(Alarm(PRUNED, client.forge.repo, 'closing landed pull requests failed', str(failed)))


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """``python -m dev_lab.dev.forge pr close-landed [<n>...]``: close landed PRs (no number: every one)."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge pr close-landed', description=main.__doc__)
    parser.add_argument('numbers', nargs='*', type=int)
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        return close_landed(
            root,
            client_for(root),
            tuple(args.numbers),
            session=current(),
            fetch=fetch_origin,
            say=emit,
            summarize=True,
        )
    except (ForgeCallFailed, ListingIncomplete, OSError, LookupError, TypeError, ValueError) as failed:
        cause = f'{type(failed).__name__}: {failed}'
        door = f'fix the cause and re-run; a landed PR by hand: {_close_door("<n>")}'
        emit(f'[forge] pr close-landed FAILED -- {cause}. Door: {door}', err=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())


__provenance__ = ('original',)
