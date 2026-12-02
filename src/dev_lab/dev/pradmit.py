"""PR ADVICE: NO-STACKED-PRS, told where a PR is born -- never a refusal.

THE INTENT (user ruling 2026-10-25): a PR is never what blocks the flow. So ``forge pr create`` always opens the
PR, and when the head holds another open PR's unmerged commits it says so -- on stderr and as an ``Admission:``
line in the PR body -- naming the other PR and the remedy.
There is no refusal, so there is no split list and no door around one.

A session may hold several PRs at once, one per branch it claimed: ownership is per BRANCH (ONE-BRANCH-ONE-OWNER,
:mod:`dev_lab.dev.taskclaim`, user design 2026-11-29), so a second PR of the same session is no advice.

NO-STACKED-PRS. A head holding a commit of another open head that integration does not hold is told it is
stacked (a commit both hold that integration lacks, read for EVERY open PR in one walk,
:func:`dev_lab.dev.trialmerge.unmerged`): one stalled base holds every PR stacked on it.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgework import PullRequest
from dev_lab.dev.trialmerge import present, reach, rev, unmerged

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['ADMISSION', 'advice', 'create_advice']

#: The PR-body line prefix each piece of advice is recorded under.
ADMISSION: Final = 'Admission'


def _label(pull: PullRequest) -> str:
    return f'#{pull.number} ({pull.head})' if pull.number else pull.head


def advice(root: Path, *, head: str, tip: str, others: Iterable[PullRequest]) -> tuple[str, ...]:
    """What *head* should know beside *others* (open heads) over integration *tip*; empty when nothing."""
    others = [other for other in others if other.head_sha and other.head_sha != head]
    graph = unmerged(root, [head, *(other.head_sha for other in others)], tip)  # one walk, however many PRs
    mine = reach(graph, head)
    said: list[str] = []
    for other in others:
        if other.head_sha not in graph:
            continue  # already in integration: nothing to tell
        if other.head_sha in mine:
            said.append(f'carries open PR {_label(other)} whole: landing this lands it')
        elif reach(graph, other.head_sha) & mine:  # a commit both hold that integration does not
            said.append(
                f'stacked on open PR {_label(other)} (NO-STACKED-PRS): it holds commits integration does not; '
                f'it lands only after {_label(other)}'
            )
    return tuple(said)


def create_advice(root: Path, client: Client, *, head: str, base: str) -> tuple[str, ...]:
    """``forge pr create``'s advice for *head* into *base*, against the forge's open PRs."""
    tip = f'refs/remotes/origin/{base}'
    sha = rev(root, f'refs/remotes/origin/{head}') or rev(root, f'refs/heads/{head}')
    if rev(root, tip) is None or sha is None:
        return (f'origin/{base} or {head} is not here, so no stack was judged: fetch origin to see it',)
    others = [pull for pull in pr_list(client) if pull.head != head]
    held = present(root, (pull.head_sha for pull in others if pull.head_sha))  # one git process for every head
    unseen = [_label(pull) for pull in others if pull.head_sha and pull.head_sha not in held]
    here = [pull for pull in others if not pull.head_sha or pull.head_sha in held]
    said = advice(root, head=sha, tip=tip, others=here)
    if unseen:
        said += (f'the heads of open PRs {", ".join(unseen)} are not here and were not judged: fetch origin',)
    return said
