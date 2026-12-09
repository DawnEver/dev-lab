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

ITS OWN BOUND (#1923). The advice is LOCAL git work, so it never spends the network verb's deadline
(FORGE-VERB-DEADLINE): its reads share :data:`TRIAL_BUDGET_S`, measured from a large consumer checkout where one
walk took 14-17 s. Past it the create proceeds and says ``trial merge not judged (timed out after N s)``.
"""

from __future__ import annotations

import contextlib
import subprocess
import time
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgework import PullRequest
from dev_lab.dev.trialmerge import present, reach, rev, unmerged

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from dev_lab.dev.forgework import Client

__all__ = ['ADMISSION', 'TRIAL_BUDGET_S', 'advice', 'create_advice']

#: The PR-body line prefix each piece of advice is recorded under.
ADMISSION: Final = 'Admission'
#: The advice's whole local git budget, in seconds: about 4x the 14-17 s walk measured on a large checkout (#1923).
TRIAL_BUDGET_S: Final = 60.0


def _label(pull: PullRequest) -> str:
    return f'#{pull.number} ({pull.head})' if pull.number else pull.head


def advice(
    root: Path, *, head: str, tip: str, others: Iterable[PullRequest], timeout_s: float = TRIAL_BUDGET_S
) -> tuple[str, ...]:
    """What *head* should know beside *others* (open heads) over integration *tip*; empty when nothing."""
    others = [other for other in others if other.head_sha and other.head_sha != head]
    graph = unmerged(root, [head, *(other.head_sha for other in others)], tip, timeout_s=timeout_s)  # one walk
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


def create_advice(
    root: Path,
    client: Client,
    *,
    head: str,
    base: str,
    budget_s: float = TRIAL_BUDGET_S,
    aside: Callable[[], AbstractContextManager[None]] = contextlib.nullcontext,
) -> tuple[str, ...]:
    """``forge pr create``'s advice for *head* into *base*, against the forge's open PRs, within *budget_s* of git.

    The one listing is the only forge read; the git work runs inside *aside* (the verb's
    :meth:`~dev_lab.dev.forgefailure.NetworkClock.aside`), so it never spends the network budget.
    """
    others = [pull for pull in pr_list(client) if pull.head != head]  # the network read stays under the verb's own
    end = time.monotonic() + budget_s

    def left() -> float:
        return max(end - time.monotonic(), 0.001)

    with aside():
        try:
            return _judged(root, head=head, base=base, others=others, left=left)
        except subprocess.TimeoutExpired:
            return (f'trial merge not judged (timed out after {budget_s:g} s)',)


def _judged(
    root: Path, *, head: str, base: str, others: list[PullRequest], left: Callable[[], float]
) -> tuple[str, ...]:
    tip = f'refs/remotes/origin/{base}'
    sha = rev(root, f'refs/remotes/origin/{head}', timeout_s=left()) or rev(
        root, f'refs/heads/{head}', timeout_s=left()
    )
    if rev(root, tip, timeout_s=left()) is None or sha is None:
        return (f'origin/{base} or {head} is not here, so no stack was judged: fetch origin to see it',)
    held = present(root, (pull.head_sha for pull in others if pull.head_sha), timeout_s=left())  # one git process
    unseen = [_label(pull) for pull in others if pull.head_sha and pull.head_sha not in held]
    here = [pull for pull in others if not pull.head_sha or pull.head_sha in held]
    said = advice(root, head=sha, tip=tip, others=here, timeout_s=left())
    if unseen:
        said += (f'the heads of open PRs {", ".join(unseen)} are not here and were not judged: fetch origin',)
    return said


__provenance__ = ('original',)
