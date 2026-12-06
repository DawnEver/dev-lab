"""THE LAND TICK: the break-glass host's timer merges every PR that is READY, has a VERDICT and is MARKED LAND.

User ruling 2026-12-06 (PROPOSED vocabulary): across every repo the host serves (``[ops.breakglass] repos``, GitHub
and Gitea alike, each on its own forge as that forge's identity), a PR is merged by the host's tick when ALL hold:

* READY -- it is open, not a draft, into the integration branch its base declares
  (:func:`dev_lab.ops.wavesweep.policy_at_base`);
* VERDICT -- its head's statuses lack nothing the merge decision waits on
  (:func:`dev_lab.dev.forgemergewaits.status_waits`: the declared merge checks, else what its ``tests`` executor
  posts). The INCREMENTAL verdict counts: a part carried from an ancestor's PASS to a reach-equivalent descendant
  (:mod:`dev_lab.dev.forgecarry`, ``carried from <sha>``) is a part like any other;
* MARKED LAND -- the thread's latest ``FIRST-REVIEW: <word>`` says ``land``
  (:func:`dev_lab.dev.forgeland.land_verdict`).

Nothing is judged twice: these are the merge decision's and ``forge land``'s own readings. And it never merges:

* while landing is PAUSED (:mod:`dev_lab.dev.forgepause`), or a PR is HELD (:mod:`dev_lab.dev.forgehold`);
* while the integration TIP IS RED (the tip-red stop, dev-lab#1455): a tip whose newest post of some ``tests/<part>``
  context is ``failure`` or ``error`` stops every merge into it until it is fixed.

The merge is the forge's normal one (``force=False``: the branch protection judges it as any other), its message the
merge decision's (:func:`dev_lab.dev.forgemerge.merge_message`), and it is MERGED only when the re-read integration
branch holds the head (:func:`dev_lab.ops.breakglassrecord.judged`). A PR it does not merge is WAITING, its cause and
its door named (every wall teaches); a forge failure is REFUSED, named, and the tick goes on: one PR never stops it.

THE HEALTH LINE (:func:`health`): the same pass yields one line per repo -- its open PRs, the oldest one's age, the
first blocker and whether the integration tip has stood red past :data:`RED_ALARM_S` -- which the server posts every
:data:`HEALTH_EVERY_S` (:meth:`dev_lab.ops.breakglass.Server.tick`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehold import HELD, is_held
from dev_lab.dev.forgeland import LAND_WORD, land_verdict
from dev_lab.dev.forgemerge import merge_message
from dev_lab.dev.forgemergewaits import status_waits
from dev_lab.dev.forgepause import refusal
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.hostedparts import pull_request_parts
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.roles import TESTS, roles_of_url
from dev_lab.ops.breakglassforge import Forge
from dev_lab.ops.breakglassrecord import judged
from dev_lab.ops.wavesweep import Pull, policy_at_base

__all__ = ['HEALTH_EVERY_S', 'MERGED', 'RED_ALARM_S', 'REFUSED', 'WAITING', 'Landed', 'RepoPass', 'health', 'land']

#: How often the health line is posted, in seconds (user ruling 2026-12-06: every 2 h).
HEALTH_EVERY_S: Final = 2 * 3600.0
#: An integration tip red longer than this is flagged on the health line (user ruling 2026-12-06: 4 h).
RED_ALARM_S: Final = 4 * 3600.0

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


def _tip_red(forge: Forge, integration: str, head: str) -> tuple[str, float | None]:
    """The integration tip's red -- ``(cause, since)`` -- or ``('', None)`` when its parts do not stand FAIL."""
    tip, _ = forge.contains(integration, head)
    latest: dict[str, CommitStatus] = {}
    for one in sorted(forge.statuses(tip), key=lambda status: status.id):
        latest[one.context] = one  # the newest post of each context stands
    failed = [one for one in latest.values() if one.context.startswith('tests/') and one.state in _RED]
    if not failed:
        return '', None
    since = min((one.created.timestamp() for one in failed if one.created is not None), default=None)
    named = ', '.join(sorted({one.context for one in failed})) or 'a part'
    return f'the integration tip {integration}@{tip[:12]} is red ({named})', since


@dataclass
class _Repo:
    url: str
    forge: Forge
    reds: dict[str, tuple[str, float | None]]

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
            self.reds[policy.integration] = _tip_red(self.forge, policy.integration, head)
        if red := self.reds[policy.integration][0]:
            return (
                f'tip-red stop: {red}',
                f'fix {policy.integration} first (a fix or revert PR); merges resume once its tip stands PASS',
            )
        tests = roles_of_url(self.url).kind(TESTS)
        posted: Sequence[CommitStatus] = self.forge.statuses(head)
        hosted = pull_request_parts(self.forge.declaration(pull.base))
        if waits := status_waits(policy, head, posted, tests=tests, hosted=hosted):
            return f'no verdict at {head[:12]}: {"; ".join(waits)}', f'let its parts settle PASS; {_RERUN}'
        word = land_verdict(self.forge.comments(number))
        if word != LAND_WORD:
            said = f'the latest verdict is `{word}`' if word else 'no `FIRST-REVIEW:` verdict'
            return (
                f'not marked LAND: {said}',
                f'the reviewing seat posts `FIRST-REVIEW: {LAND_WORD}` on #{number} once it would land',
            )
        return None


def _one(url: str, forge_for: Callable[[str], Forge]) -> RepoPass:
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
    return RepoPass(at.repo, tuple(outcomes), red, since)


def land(repos: Iterable[str], forge_for: Callable[[str], Forge]) -> list[RepoPass]:
    """Judge, and merge where all three conditions hold, every open PR of each of *repos*; one :class:`RepoPass` each.

    A repo whose forge cannot be read is a pass naming why (:attr:`RepoPass.unread`), and the tick goes on.
    """
    passes: list[RepoPass] = []
    for url in repos:
        try:
            passes.append(_one(url, forge_for))
        except (ForgeCallFailed, OSError, ValueError) as why:
            passes.append(RepoPass(forge_of_url(url).identity, unread=str(why).splitlines()[0]))
    return passes


def _age_h(created: str, now: float) -> float | None:
    try:
        return (now - datetime.fromisoformat(created).timestamp()) / 3600.0
    except ValueError:
        return None


def health(passes: Sequence[RepoPass], *, now: float) -> str:
    """The health text: one line per repo -- open PRs, the oldest one's age, the first blocker, red past 4 h."""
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
        lines.append(f'{one.repo}: {len(open_)} open, oldest {oldest}, merged {merged}; blocker: {blocker}{red}')
    return '\n'.join(lines) or 'no repo served'
