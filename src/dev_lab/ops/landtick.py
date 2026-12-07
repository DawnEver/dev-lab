"""THE LAND TICK: the break-glass host's timer merges every PR that is READY, has a VERDICT and is MARKED LAND.

User ruling 2026-12-06 (PROPOSED vocabulary: "LAND tick"): across every repo of the family -- DERIVED from the
family layer's ``[family_repos]``, every row but a ``retired`` one (:func:`family_repos`), never restated in a host
file; GitHub and Gitea alike, each on its own forge as that forge's identity -- a PR is merged by the host's tick when
ALL hold:

* READY -- it is open, not a draft, into the integration branch its base declares
  (:func:`dev_lab.ops.wavesweep.policy_at_base`);
* VERDICT -- its head's statuses lack nothing the merge decision waits on
  (:func:`dev_lab.dev.forgemergewaits.status_waits`: the declared merge checks, else what its ``tests`` executor
  posts). The INCREMENTAL verdict counts: a part carried from an ancestor's PASS to a reach-equivalent descendant
  (:mod:`dev_lab.dev.forgecarry`, ``carried from <sha>``) is a part like any other;
* MARKED LAND -- the thread's latest ``FIRST-REVIEW: <word>`` says ``land``
  (:func:`dev_lab.dev.forgelandverdict.verdicts`).

Nothing is judged twice: these are the merge decision's and ``forge land``'s own readings. And it never merges:

* while landing is PAUSED (:mod:`dev_lab.dev.forgepause`), or a PR is HELD (:mod:`dev_lab.dev.forgehold`);
* while the integration TIP IS RED (the tip-red stop, dev-lab#1455): a tip whose newest post of some ``tests/<part>``
  context is ``failure`` or ``error`` stops every merge into it until it is fixed.

The merge is the forge's normal one (``force=False``: the branch protection judges it as any other), its message the
merge decision's (:func:`dev_lab.dev.forgemerge.merge_message`), and it is MERGED only when the re-read integration
branch holds the head (:func:`dev_lab.ops.breakglassrecord.judged`). A PR it does not merge is WAITING, its cause and
its door named (every wall teaches); a forge failure is REFUSED, named, and the tick goes on: one PR never stops it.

THE MERGE RULES (user ruling 2026-12-06): on the server's first run, and again whenever a merge is refused, the tick
reads each repo's merge permission and the protection on its integration branch (GitHub's required checks, Gitea's
status checks: :meth:`dev_lab.ops.breakglassforge.Forge.merge_rules`); a rule that would block a normal merge -- a
required context no status carries -- is named on the health line with its cause and door (:func:`rule_walls`). The
tick never falls back to a forced merge.

THE HEALTH LINE (:func:`health`): the same pass yields one line per repo -- its open PRs, the oldest one's age, the
first blocker and whether the integration tip has stood red past :data:`RED_ALARM_S` -- which the server posts every
:data:`HEALTH_EVERY_S` (:meth:`dev_lab.ops.breakglass.Server.tick`) on the ONE open issue labelled
:data:`HEALTH_LABEL` (PROPOSED) in the toolchain's own repo (:func:`health_issue`): found by its label, never
configured; opened once when none is; two open ones are refused, naming both.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from dev_lab.dev.familymanifest import TOOLCHAIN
from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehold import HELD, is_held
from dev_lab.dev.forgelandverdict import LAND_WORD, verdicts
from dev_lab.dev.forgemerge import merge_message
from dev_lab.dev.forgemergewaits import status_waits
from dev_lab.dev.forgepause import refusal
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.hostedparts import pull_request_parts
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.roles import TESTS, roles_of_url
from dev_lab.ops.breakglassforge import Forge, MergeRules
from dev_lab.ops.breakglassrecord import judged
from dev_lab.ops.wavesweep import Pull, policy_at_base

__all__ = [
    'HEALTH_EVERY_S',
    'HEALTH_LABEL',
    'HEALTH_TITLE',
    'MAX_BLOCKER',
    'MAX_REPOS',
    'MAX_RULES',
    'MERGED',
    'RED_ALARM_S',
    'REFUSED',
    'SCHEMA',
    'STATE_FILE',
    'WAITING',
    'HealthIssueRefused',
    'Landed',
    'RepoPass',
    'family_repos',
    'health',
    'health_issue',
    'land',
    'landing_state',
    'report',
    'rule_walls',
    'toolchain_repo',
]

#: How often the health line is posted, in seconds (user ruling 2026-12-06: every 2 h).
HEALTH_EVERY_S: Final = 2 * 3600.0
#: An integration tip red longer than this is flagged on the health line (user ruling 2026-12-06: 4 h).
RED_ALARM_S: Final = 4 * 3600.0

#: The label marking THE landing health issue, and the title it is opened with.
HEALTH_LABEL: Final = 'landing-health'
HEALTH_TITLE: Final = 'Landing health'
#: The landing state's schema (:func:`landing_state`), and its bounds -- the dashboard's reader refuses more.
SCHEMA: Final = 1
MAX_REPOS: Final = 50
MAX_BLOCKER: Final = 200
MAX_RULES: Final = 10
#: The file in the role's state directory the tick records the landing state in, and ``breakglass landing`` prints.
STATE_FILE: Final = 'landing-state.json'

MERGED: Final = 'MERGED'
WAITING: Final = 'WAITING'
REFUSED: Final = 'REFUSED'

_RERUN: Final = 'the next tick re-judges it'
_RED: Final = frozenset({'failure', 'error'})


@dataclass(frozen=True)
class Landed:
    """One PR's outcome this tick: :data:`MERGED`, :data:`WAITING` or :data:`REFUSED`, its cause and its door."""

    repo: str
    pr: int
    kind: str
    cause: str = ''
    door: str = ''
    #: When it was opened (ISO 8601), empty unknown.
    created: str = ''

    def line(self) -> str:
        """The one line the tick says for it."""
        if self.kind == MERGED:
            return f'[land] {self.repo}#{self.pr} MERGED {self.cause}'
        return f'[land] {self.repo}#{self.pr} {self.kind}: {self.cause} -- door: {self.door}'


@dataclass(frozen=True)
class RepoPass:
    """One repo's tick: every PR's outcome, and the integration tip's red (its cause, since when) if it is red."""

    repo: str
    outcomes: tuple[Landed, ...] = ()
    red: str = ''
    #: When the tip's oldest failing status was posted (epoch seconds), ``None`` unknown or green.
    red_since: float | None = None
    #: Why the repo could not be read at all; empty when it was.
    unread: str = ''
    #: The merge-rule walls found when its rules were read this tick (:func:`rule_walls`); ``None`` when not read.
    rules: tuple[str, ...] | None = None


def _tip_red(forge: Forge, integration: str, head: str, seen: set[str]) -> tuple[str, float | None]:
    """The integration tip's red -- ``(cause, since)`` -- or ``('', None)``; every context it carries joins *seen*."""
    tip, _ = forge.contains(integration, head)
    latest: dict[str, CommitStatus] = {}
    posted = forge.statuses(tip)
    seen.update(one.context for one in posted)
    for one in sorted(posted, key=lambda status: status.id):
        latest[one.context] = one  # the newest post of each context stands
    failed = [one for one in latest.values() if one.context.startswith('tests/') and one.state in _RED]
    if not failed:
        return '', None
    since = min((one.created.timestamp() for one in failed if one.created is not None), default=None)
    named = ', '.join(sorted({one.context for one in failed})) or 'a part'
    return f'the integration tip {integration}@{tip[:12]} is red ({named})', since


def rule_walls(rules: MergeRules, branch: str, seen: Collection[str]) -> tuple[str, ...]:
    """Each forge rule that would block a NORMAL merge into *branch*, with its cause and door.

    *seen* is every status context this tick read on the repo's heads and tip: a required context none carries is one
    the forge never posts, so the protection refuses every merge -- and the tick never falls back to a forced one.
    """
    walls: list[str] = []
    if rules.can_merge is False:
        walls.append('the merge identity lacks push permission -- door: grant it write on the repo')
    walls += [
        f'{branch} requires `{context}`, which no status read this tick carries -- door: have its producer post it, '
        'or drop it from the rule (`forge protect apply`)'
        for context in rules.required
        if context not in seen
    ]
    return tuple(walls)


@dataclass
class _Repo:
    url: str
    forge: Forge
    reds: dict[str, tuple[str, float | None]]
    #: Every status context read this tick, and every integration branch a PR targets.
    seen: set[str] = field(default_factory=set[str])
    integrations: set[str] = field(default_factory=set[str])

    @property
    def repo(self) -> str:
        return forge_of_url(self.url).identity

    def judge(self, pull: Pull, policy: Policy) -> Landed:
        """*pull*'s outcome: the first condition that holds it, else its merge."""
        number, head = pull.number, pull.head
        wait = self._wait(pull, policy)
        if wait is not None:
            return Landed(self.repo, number, WAITING, *wait, created=pull.created)
        message = merge_message(pull.branch or f'pull/{number}', number, policy)
        failed: Exception | None = None
        try:
            self.forge.merge(number, head=head, message=message, force=False)
        except (OSError, ValueError) as error:  # judged by the re-read branch, never by the call's answer
            failed = error
        tip, cause = judged(self.forge.contains, policy.integration, head, failed)
        if cause:
            return Landed(self.repo, number, REFUSED, cause=cause, created=pull.created,
                          door='read the forge refusal named; fix what it names on the PR, and ' + _RERUN)  # fmt: skip
        return Landed(self.repo, number, MERGED, cause=f'at {head[:12]} into {policy.integration}@{tip[:12]}')

    def _wait(self, pull: Pull, policy: Policy) -> tuple[str, str] | None:
        """``(cause, door)`` of the first condition holding *pull*; ``None`` when it may merge."""
        number, head = pull.number, pull.head
        if pull.draft:
            return 'not ready: a draft', f'`forge pr ready {number}`'
        if is_held(pull.labels):
            return HELD.format(n=number).split(': ', 1)[0], HELD.format(n=number).split(': ', 1)[-1]
        if policy.integration not in self.reds:
            self.reds[policy.integration] = _tip_red(self.forge, policy.integration, head, self.seen)
        if red := self.reds[policy.integration][0]:
            return (
                f'tip-red stop: {red}',
                f'fix {policy.integration} first (a fix or revert PR); merges resume once its tip stands PASS',
            )
        tests = roles_of_url(self.url).kind(TESTS)
        posted: Sequence[CommitStatus] = self.forge.statuses(head)
        self.seen.update(one.context for one in posted)
        hosted = pull_request_parts(self.forge.declaration(pull.base))
        if waits := status_waits(policy, head, posted, tests=tests, hosted=hosted):
            return f'no verdict at {head[:12]}: {"; ".join(waits)}', f'let its parts settle PASS; {_RERUN}'
        said = [one.word for at, body in enumerate(self.forge.comments(number))
                for one in verdicts(body, thread=number, order=at)]  # fmt: skip
        word = said[-1] if said else ''
        if word != LAND_WORD:
            said = f'the latest verdict is `{word}`' if word else 'no `FIRST-REVIEW:` verdict'
            return (
                f'not marked LAND: {said}',
                f'the reviewing seat posts `FIRST-REVIEW: {LAND_WORD}` on #{number} once it would land',
            )
        return None


def _one(url: str, forge_for: Callable[[str], Forge], *, check: bool) -> RepoPass:
    forge = forge_for(url)
    at = _Repo(url, forge, {})
    stop = forge.paused()
    outcomes: list[Landed] = []
    for pull in forge.open_pulls():
        try:
            policy = policy_at_base(forge, pull.base, at.repo)
        except ValueError:
            continue  # a base declaring nothing is no integration branch: not this tick's PR
        if policy.integration != pull.base:
            continue
        at.integrations.add(policy.integration)
        if stop is not None:
            cause, _, door = refusal(stop).partition(' -- ')
            outcomes.append(Landed(at.repo, pull.number, WAITING, cause, door or 'resume landing', pull.created))
            continue
        try:
            outcomes.append(at.judge(pull, policy))
        except (ForgeCallFailed, ValueError) as why:
            outcomes.append(Landed(at.repo, pull.number, REFUSED, cause=str(why).splitlines()[0],
                                   door=f'the forge call failed; {_RERUN}', created=pull.created))  # fmt: skip
    red, since = next(iter(at.reds.values()), ('', None))
    rules = None
    if (check or any(one.kind == REFUSED for one in outcomes)) and at.integrations:
        rules = tuple(wall for branch in sorted(at.integrations)
                      for wall in rule_walls(forge.merge_rules(branch), branch, at.seen))  # fmt: skip
    return RepoPass(at.repo, tuple(outcomes), red, since, rules=rules)


def land(
    repos: Iterable[str], forge_for: Callable[[str], Forge], *, check: Callable[[str], bool] = lambda _repo: False
) -> list[RepoPass]:
    """Judge, and merge where all three conditions hold, every open PR of each of *repos*; one :class:`RepoPass` each.

    A repo whose forge cannot be read is a pass naming why (:attr:`RepoPass.unread`), and the tick goes on. Its merge
    rules are read (:attr:`RepoPass.rules`) when *check* says so for its identity -- the server's first run -- and
    whenever one of its merges was refused.
    """
    passes: list[RepoPass] = []
    for url in repos:
        try:
            passes.append(_one(url, forge_for, check=check(forge_of_url(url).identity)))
        except (ForgeCallFailed, OSError, ValueError) as why:
            passes.append(RepoPass(forge_of_url(url).identity, unread=str(why).splitlines()[0]))
    return passes


def _age_h(created: str, now: float) -> float | None:
    try:
        return (now - datetime.fromisoformat(created).timestamp()) / 3600.0
    except ValueError:
        return None


def health(passes: Sequence[RepoPass], *, now: float, rules: Mapping[str, Sequence[str]] | None = None) -> str:
    """The health text: one line per repo -- open PRs, the oldest one's age, the first blocker, red past 4 h.

    *rules* maps a repo to its standing merge-rule walls (:func:`rule_walls`, as last read); each is named on its line.
    """
    lines: list[str] = []
    for one in passes:
        if one.unread:
            lines.append(f'{one.repo}: UNREAD ({one.unread}) -- door: check the host can reach its forge')
            continue
        open_ = [o for o in one.outcomes if o.kind != MERGED]
        ages = [age for o in open_ if (age := _age_h(o.created, now)) is not None]
        oldest = f'{max(ages):.0f} h' if ages else '-'
        blocker = next((f'#{o.pr} {o.cause}' for o in open_), 'none')
        merged = sum(o.kind == MERGED for o in one.outcomes)
        red = ''
        if one.red:
            over = one.red_since is not None and now - one.red_since > RED_ALARM_S
            red = f'; RED > {RED_ALARM_S / 3600:g} h' if over else '; red'
        walls = ''.join(f'; RULE: {wall}' for wall in (rules or {}).get(one.repo, ()))
        lines.append(f'{one.repo}: {len(open_)} open, oldest {oldest}, merged {merged}; blocker: {blocker}{red}{walls}')
    return '\n'.join(lines) or 'no repo served'


def _iso(epoch: float | None) -> str | None:
    return None if epoch is None else datetime.fromtimestamp(epoch, UTC).isoformat(timespec='seconds')


def landing_state(
    passes: Sequence[RepoPass], *, now: float, rules: Mapping[str, Sequence[str]] | None = None
) -> dict[str, Any]:
    """The landing state the tick records and ``breakglass landing`` prints: the dashboard's Landing payload.

    Its shape::

        {"schema": 1, "repos": [{"name": "<owner>/<repo>", "open": <n>, "oldest_s": <seconds>|null,
                                 "blocker": "<text>"|null, "red_since": "<ISO 8601>"|null, "rules": ["<text>"]}]}

    At most :data:`MAX_REPOS` repos, a blocker of at most :data:`MAX_BLOCKER` characters, :data:`MAX_RULES` rules;
    ``oldest_s`` is null when nothing is open. It raises no alert: the reader derives them.
    """
    repos: list[dict[str, Any]] = []
    for one in passes[:MAX_REPOS]:
        open_ = [o for o in one.outcomes if o.kind != MERGED]
        ages = [age for o in open_ if (age := _age_h(o.created, now)) is not None]
        blocker = f'unread: {one.unread}' if one.unread else next((f'#{o.pr} {o.cause}' for o in open_), None)
        repos.append({
            'name': one.repo.split('/', 1)[-1], 'open': len(open_),
            'oldest_s': round(max(ages) * 3600) if ages else None,
            'blocker': None if blocker is None else blocker[:MAX_BLOCKER],
            'red_since': _iso(one.red_since) if one.red else None,
            'rules': list((rules or {}).get(one.repo, ()))[:MAX_RULES],
        })  # fmt: skip
    return {'schema': SCHEMA, 'repos': repos}


def report(state: Path) -> tuple[str, int]:
    """The recorded landing state under *state* as one JSON line, and the exit code (1: none recorded yet).

    Read-only: it prints what the last tick recorded (:data:`STATE_FILE`) and computes nothing live.
    """
    path = state / STATE_FILE
    if not path.is_file():
        return json.dumps({'schema': SCHEMA, 'repos': []}), 1
    return json.dumps(json.loads(path.read_text(encoding='utf-8'))), 0


def _rows(family: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    return {str(name): row for name, row in family.items() if isinstance(row, Mapping)}


def family_repos(family: Mapping[str, object]) -> list[str]:
    """The remote of every ``[family_repos]`` row of *family* but a ``retired`` one, in declared order."""
    return [str(row['remote']) for row in _rows(family).values() if row.get('remote') and not row.get('retired')]


def toolchain_repo(family: Mapping[str, object]) -> str:
    """The remote of the toolchain's own ``[family_repos]`` row (:data:`dev_lab.dev.familymanifest.TOOLCHAIN`).

    Raises :class:`HealthIssueRefused` naming the row to declare when the family has none.
    """
    row = _rows(family).get(TOOLCHAIN)
    if row is None or not row.get('remote'):
        msg = f'[family_repos] names no {TOOLCHAIN} row with a remote: declare it in the family layer'
        raise HealthIssueRefused(msg)
    return str(row['remote'])


class HealthIssueRefused(RuntimeError):
    """The landing health issue cannot be named: its message is the cause and the door."""


def health_issue(forge: Forge, *, body: str) -> int:
    """THE open issue labelled :data:`HEALTH_LABEL` on *forge*; opened once with *body* when none is.

    Two or more open ones raise :class:`HealthIssueRefused` naming every one: which is THE issue is the user's call.
    """
    found = sorted(forge.labeled_issues(HEALTH_LABEL))
    if len(found) > 1:
        named = ', '.join(f'#{number}' for number in found)
        msg = (f'{len(found)} open issues carry the `{HEALTH_LABEL}` label ({named}): close all but one, and the '
               'next health post goes to the one left')  # fmt: skip
        raise HealthIssueRefused(msg)
    return found[0] if found else forge.open_issue(HEALTH_TITLE, body, HEALTH_LABEL)
