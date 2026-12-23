"""THE JUDGE'S FINDINGS AT LANDING (user ruling D173): security holds the merge; every other finding is filed as work.

The forge's own PR review -- the judge (:mod:`dev_lab.dev.forgereview_bundle`) -- replaced the per-PR seat first
review (D150/D441, retired by D173: "in PR review, design and correctness issues should also be fixed, they just
do not block the merge", user, translated). Its verdict body is rendered here (:func:`finding_line`,
:data:`SECURITY_HEADING`, :data:`ADVICE_HEADING`) and read back here
(:func:`parsed`), one grammar in one place:

* the hold keys on the verdict STATE, failing closed (first review of #2116): :func:`security_walls` is
  :data:`JUDGE_SECURITY` for any standing changes verdict at the head, whatever a parser reads of its body, and --
  when the landing needs a review -- for no verdict at all; asked at every door, break-glass too (D172);
* a DESIGN or CORRECTNESS finding -- every finding not security -- never holds the merge, and each MUST become a
  backlog row of the PR's task (:func:`file_findings`): ``task backlog add`` with ``--source #<pr>@<head12>`` and
  the finding's stable id in its title, so filing is idempotent per finding (the same id on a later head files
  nothing), and the row is tracked to done through the task's own queue. Every landing door files
  (:func:`file_landed`: ``forge land``, the serve's merge decision, ``forge pr breakglass``), and every one of them
  catches up the newest merged PRs first (:func:`file_recent`), so a PR the wave sweep landed on a host with no
  ledger is filed too.

Who posted a changes verdict is not vetted: it only HOLDS a merge, never lets one through. Clearing is vetted where
the forge vets authors (:func:`standing`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev import taskbacklog, taskledger
from dev_lab.dev._forgebackends import GITHUB
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgepulls import pages, pr_list
from dev_lab.dev.reviewgate import APPROVED, DeclarationUnread, app_verdicts, standing_verdicts
from dev_lab.dev.taskhead import task_of

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_lab.dev.forgereview_findings import Finding
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'ADVICE_HEADING',
    'ESTIMATE',
    'JUDGE_SECURITY',
    'NOT_REVIEWED',
    'SECURITY_HEADING',
    'Judged',
    'Standing',
    'file_findings',
    'file_landed',
    'file_pull',
    'file_recent',
    'finding_line',
    'parsed',
    'security_walls',
    'standing',
]

JUDGE_SECURITY: Final = 'LANDING-HELD-BY-SECURITY-FINDING'
#: A head whose landing needs a review and that the judge has not reviewed: nothing was found, nothing was read.
NOT_REVIEWED: Final = 'LANDING-NEEDS-REVIEW'
#: The verdict body's section headings: the security findings, and the design and correctness findings filed as work.
SECURITY_HEADING: Final = 'Security (holds the merge)'
ADVICE_HEADING: Final = 'Design and correctness (filed as backlog rows, never holds the merge)'
#: A filed finding's estimate, in working days: the task's owner re-estimates it when it takes the row.
ESTIMATE: Final = '0.5d'

_LINE: Final = re.compile(
    r'^- `(?P<id>[^`]+)` \*\*(?P<severity>[A-Z]+)\*\* (?P<where>\S+) \[(?P<rule>[^\]]*)\] (?P<summary>.+)$'
)
_TAG: Final = re.compile(r'\[judge (?P<id>[^\]]+)\]')


@dataclass(frozen=True)
class Judged:
    """One finding as the judge's verdict body states it."""

    id: str
    severity: str
    where: str
    rule: str
    summary: str
    security: bool


def finding_line(finding: Finding) -> str:
    """*finding* as its verdict-body line: the one spelling :func:`parsed` reads back."""
    return f'- `{finding.id}` **{finding.severity}** {finding.file}:{finding.anchor} [{finding.rule}] {finding.summary}'


def parsed(body: str) -> list[Judged]:
    """Every finding line of a judge verdict *body*, each marked security by the section it sits in."""
    found: list[Judged] = []
    security = False
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith('### '):
            security = line[4:] == SECURITY_HEADING
        elif m := _LINE.match(line):
            found.append(Judged(m['id'], m['severity'], m['where'], m['rule'], m['summary'], security))
    return found


@dataclass(frozen=True)
class Standing:
    """One standing judge verdict at a head: whether it APPROVES, and its body (the findings, as rendered)."""

    approves: bool
    body: str


def standing(client: Client, pull: PullRequest) -> list[Standing]:
    """Every standing judge verdict at *pull*'s head: PR reviews, and on GitHub the judge App's completed check runs.

    Where the forge vets authors (GitHub) a PR review's APPROVAL never counts -- any account may post one there --
    while its request for changes still holds: holding is safe from anyone, clearing is not.
    """
    found: list[Standing] = []
    vetted = client.backend is GITHUB
    if vetted:
        runs = [run for run in app_verdicts(client, pull.head_sha) if run.get('status') == 'completed']
        found += [Standing(run.get('conclusion') == 'success', _text(run.get('output'), 'summary')) for run in runs]
    rows = pages(client, f'{client.repo}/pulls/{pull.number}/reviews', {})
    for login in sorted({_text(row.get('user'), 'login') for row in rows}):
        found += [Standing(row.get('state') == APPROVED, str(row.get('body') or ''))
                  for row in standing_verdicts(rows, login=login, head=pull.head_sha)
                  if not (vetted and row.get('state') == APPROVED)]  # fmt: skip
    return found


def _text(holder: object, key: str) -> str:
    """*holder*'s *key* as text: ``''`` when *holder* is no mapping or holds none."""
    return str(cast('dict[str, object]', holder).get(key) or '') if isinstance(holder, dict) else ''


def _findings(client: Client, pull: PullRequest) -> list[Judged]:
    seen: dict[str, Judged] = {}
    for one in standing(client, pull):
        for found in parsed(one.body):
            seen.setdefault(found.id, found)
    return list(seen.values())


def security_walls(client: Client, pull: PullRequest, *, needs_review: bool) -> list[Wall]:
    """:data:`JUDGE_SECURITY` keyed on the verdict STATE at *pull*'s head, failing CLOSED (first review of #2116).

    Holds: any standing changes verdict (the judge requests changes only for a security finding, unreadable code or
    a refused bundle), whatever its body says or a parser reads of it; and, when *needs_review* (the head is
    admission-substantive), no approving verdict at all -- absent or unread is open, never clear. The body's
    parsed findings only NAME the cause.
    """
    door = ('fix it and push: the judge reviews the new head; a security finding is never waived, not by break-glass '
            '(D172)')  # fmt: skip
    said = f'#{pull.number} head {pull.head_sha[:12]}'
    try:
        verdicts = standing(client, pull)
    except (ForgeCallFailed, DeclarationUnread, OSError) as unread:
        return [Wall(JUDGE_SECURITY, f"{said}: the judge's verdict could not be read ({unread}): held open", door)]
    changes = [one for one in verdicts if not one.approves]
    if changes:
        named = [found for one in changes for found in parsed(one.body) if found.security]
        what = '; '.join(f'`{one.id}` ({one.severity}) at {one.where} [{one.rule}]: {one.summary}' for one in named)
        cause = what or 'its verdict names no finding a reader parses; the state holds'
        return [Wall(JUDGE_SECURITY, f'{said}: the judge requests changes -- {cause}', door)]
    if needs_review and not verdicts:
        cause = f'{said} is not reviewed yet: no judge verdict at this head, and the landing needs one'
        door = (
            'wait for tests/review at this head, then land it; a break-glass attempt asks the judge at once. On a '
            'Gitea repository the judge has never reviewed, a seat of another task may stand in (D188): it reads '
            f'the diff for security and comments, from its own worktree, SECURITY-REVIEW: clean at {pull.head_sha}'
        )
        return [Wall(NOT_REVIEWED, cause, door)]
    return []


def file_findings(
    ledger: Path, slug: str, pull: PullRequest, findings: Sequence[Judged], *,
    add: Callable[..., taskbacklog.Item] | None = None, dry_run: bool = False,
) -> list[str]:  # fmt: skip
    """File each design or correctness finding of *findings* as a backlog row of task *slug*; the lines said.

    Idempotent per finding: a row of *slug* whose title carries ``[judge <id>]`` already files it, whatever head
    it was filed from.
    """
    add = add or taskbacklog.add  # read at the call: the ledger door is the one taskbacklog holds now
    filed = {m['id'] for item in taskbacklog.items(ledger, slug) if (m := _TAG.search(item.title))}
    said: list[str] = []
    for one in findings:
        if one.security or one.id in filed:
            continue
        title = f'[judge {one.id}] {one.severity} {one.where} [{one.rule}] {one.summary}'
        item = add(ledger, slug, title, source=f'#{pull.number}@{pull.head_sha[:12]}', estimate=ESTIMATE,
                   dry_run=dry_run)  # fmt: skip
        filed.add(one.id)
        said.append(f'#{pull.number}: judge finding {one.id} filed as {slug} {item.id}')
    return said


def file_pull(
    client: Client, pull: PullRequest, ledger: Path, *, add: Callable[..., taskbacklog.Item] | None = None,
    dry_run: bool = False,
) -> list[str]:  # fmt: skip
    """File the judge's design and correctness findings at *pull*'s head into its task's backlog; the lines said."""
    findings = [one for one in _findings(client, pull) if not one.security]
    if not findings:
        return []
    slug = task_of(pull.head)
    if slug is None:
        said = (f'#{pull.number}: {len(findings)} judge finding(s) and no task: {pull.head} heads no pr/<task>/...; '
                f'file them with python -m dev_lab.dev.task backlog add --task <slug>')  # fmt: skip
        return [said]
    return file_findings(ledger, slug, pull, findings, add=add, dry_run=dry_run)


def file_landed(client: Client, pull: PullRequest, *, dry_run: bool = False) -> list[str]:
    """:func:`file_pull` into the ledger, from any door a PR lands through; the lines said.

    A ledger it cannot reach is said, never raised: filing is idempotent, so the next door that reaches it files what
    this one could not (:func:`file_recent`).
    """
    try:
        if not any(not one.security for one in _findings(client, pull)):
            return []  # nothing to file: the ledger is not even resolved
        return file_pull(client, pull, taskledger.ledger(), dry_run=dry_run)
    except (taskledger.LedgerUnresolvedError, TaskRefused, ForgeCallFailed, OSError) as unfiled:
        why = f'the judge findings could not be filed ({unfiled}); a later landing pass files them'
        return [f'#{pull.number}: {why}']


#: How many of the newest closed PRs :func:`file_recent` reads.
RECENT: Final = 30


def file_recent(client: Client, *, dry_run: bool = False) -> list[str]:
    """:func:`file_landed` over the newest :data:`RECENT` merged PRs; the lines said.

    The catch-up for a landing door that holds no ledger (the break-glass server's wave sweep), run by every door
    that does. Idempotent per finding.
    """
    merged = [one for one in pr_list(client, state='closed') if one.merged][-RECENT:]
    return [line for pull in merged for line in file_landed(client, pull, dry_run=dry_run)]


# ORIGINAL: D173, the judge's findings at landing -- security holds, design and correctness become backlog rows
__provenance__ = ('original',)
