"""THE JUDGE'S FINDINGS AT LANDING (user ruling D173): security holds the merge; every other finding is filed as work.

The forge's own PR review -- the judge (:mod:`dev_lab.dev.forgereview_bundle`) -- replaced the per-PR seat first
review (D150/D441, retired by D173: "in PR review, design and correctness issues should also be fixed, they just
do not block the merge", user, translated). Its verdict body is rendered here (:func:`finding_line`,
:data:`SECURITY_HEADING`, :data:`ADVICE_HEADING`) and read back here
(:func:`parsed`), one grammar in one place:

* a SECURITY finding holds the merge: :func:`security_walls` is :data:`JUDGE_SECURITY` for each one the judge's
  standing verdict at the head names, asked by the landing gate at every door -- break-glass too (D172);
* a DESIGN or CORRECTNESS finding -- every finding not security -- never holds the merge, and each MUST become a
  backlog row of the PR's task (:func:`file_findings`): ``task backlog add`` with ``--source #<pr>@<head12>`` and
  the finding's stable id in its title, so filing is idempotent per finding (the same id on a later head files
  nothing), and the row is tracked to done through the task's own queue.

Who posted a security verdict is not vetted: a security wall only HOLDS a merge, it never lets one through, so a
standing ``REQUEST_CHANGES`` or failed :data:`~dev_lab.dev.forgecontexts.JUDGE_CHECK` run at the head counts
whoever posted it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev import taskbacklog
from dev_lab.dev._forgebackends import GITHUB
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgepulls import pages
from dev_lab.dev.reviewgate import app_verdicts, standing_verdicts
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
    'SECURITY_HEADING',
    'Judged',
    'file_findings',
    'file_pull',
    'finding_line',
    'judge_bodies',
    'parsed',
    'security_walls',
]

JUDGE_SECURITY: Final = 'LANDING-HELD-BY-SECURITY-FINDING'
#: The verdict body's section headings: the security findings, and the design and correctness findings filed as work.
SECURITY_HEADING: Final = 'Security (holds the merge)'
ADVICE_HEADING: Final = 'Design and correctness (filed as backlog rows, never holds the merge)'
#: A filed finding's estimate, in working days: the task's owner re-estimates it when it takes the row.
ESTIMATE: Final = '0.5d'

_LINE: Final = re.compile(
    r'^- `(?P<id>[^`]+)` \*\*(?P<severity>[A-Z]+)\*\* (?P<where>\S+) \[(?P<rule>[^\]]*)\] (?P<summary>.+)$'
)
_TAG: Final = re.compile(r'\[judge (?P<id>[^\]]+)\]')
_CHANGES: Final = frozenset({'REQUEST_CHANGES', 'CHANGES_REQUESTED'})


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


def judge_bodies(client: Client, pull: PullRequest) -> list[str]:
    """The bodies of every standing judge verdict at *pull*'s head: PR reviews, and on GitHub the judge's check runs."""
    rows = pages(client, f'{client.repo}/pulls/{pull.number}/reviews', {})
    logins = {_text(row.get('user'), 'login') for row in rows}
    bodies = [str(row.get('body') or '') for login in sorted(logins)
              for row in standing_verdicts(rows, login=login, head=pull.head_sha)]  # fmt: skip
    if client.backend is GITHUB:
        bodies += [_text(run.get('output'), 'summary') for run in app_verdicts(client, pull.head_sha)]
    return bodies


def _text(holder: object, key: str) -> str:
    """*holder*'s *key* as text: ``''`` when *holder* is no mapping or holds none."""
    return str(cast('dict[str, object]', holder).get(key) or '') if isinstance(holder, dict) else ''


def _findings(client: Client, pull: PullRequest) -> list[Judged]:
    seen: dict[str, Judged] = {}
    for body in judge_bodies(client, pull):
        for one in parsed(body):
            seen.setdefault(one.id, one)
    return list(seen.values())


def security_walls(client: Client, pull: PullRequest) -> list[Wall]:
    """:data:`JUDGE_SECURITY` for each security finding the judge's standing verdict at *pull*'s head names."""
    return [
        Wall(
            JUDGE_SECURITY,
            f'#{pull.number} head {pull.head_sha[:12]}: the judge found a security finding `{one.id}` '
            f'({one.severity}) at {one.where} [{one.rule}]: {one.summary}',
            'fix it and push: the judge reviews the new head; a security finding is never waived, not by break-glass '
            '(D172)',
        )
        for one in _findings(client, pull)
        if one.security
    ]


def file_findings(
    ledger: Path, slug: str, pull: PullRequest, findings: Sequence[Judged], *,
    add: Callable[..., taskbacklog.Item] = taskbacklog.add, dry_run: bool = False,
) -> list[str]:  # fmt: skip
    """File each design or correctness finding of *findings* as a backlog row of task *slug*; the lines said.

    Idempotent per finding: a row of *slug* whose title carries ``[judge <id>]`` already files it, whatever head
    it was filed from.
    """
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
    client: Client, pull: PullRequest, ledger: Path, *, add: Callable[..., taskbacklog.Item] = taskbacklog.add,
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


# ORIGINAL: D173, the judge's findings at landing -- security holds, design and correctness become backlog rows
__provenance__ = ('original',)
