"""A PART AS A FACT -- one ``tests/<part>`` status read as (part, env, policy), contract 1 (test identity).

:class:`Part` is what one settled status says; :meth:`Part.description` is the one spelling it posts and
:func:`facts_of` the one reading of it. A forge keeps only the latest status per context, so a commit's
HISTORY is read: a later post replaces only the fact of its own (part, env, policy). Re-exported by
:mod:`dev_lab.dev.platformparts`, whose docstring holds the description's grammar.

A FAILED PART NAMES ITS TESTS (every-wall-teaches). A FAIL ends `` failing=<n>: <id>, <id>, +K more`` -- the first
:data:`NAMED_FAILING` red ids of its record, sorted -- and its door is :func:`failures_door`, the verb that prints
every red id from the run record the status's ``target_url`` names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from lab_commons.outcomes import Conclusion

from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, NOT_PARTS
from dev_lab.dev.forgestatus import CARRIED_FROM, CITED_FROM, DOCS_ONLY, SAME_TREE, state_for
from dev_lab.dev.partrows import is_row
from dev_lab.dev.statuscontinuation import incomplete
from dev_lab.dev.verdictenv import POLICY_CHARS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from lab_commons.hpc.testcells import TestCell

    from dev_lab.dev.forgestatus import CommitStatus

__all__ = [
    'NAMED_FAILING',
    'RESULT',
    'Part',
    'facts_of',
    'failing_of',
    'failures_door',
    'latest',
    'listed_failing',
    'parsed',
    'quoted',
    'red_ids',
]

#: How many red ids a failed part's description names before ``+K more``.
NAMED_FAILING: Final = 5

#: The forge state a settled part reads back as; ``error`` (INCONCLUSIVE) is never a settled part.
RESULT: Final = {state_for(result): result for result in (Conclusion.PASS, Conclusion.FAIL)}

_DESCRIPTION: Final = re.compile(
    r'^scope=(?P<scope>\w+) ran=(?P<ran>\d+) '
    r'hands=(?P<hands>-|[a-z0-9_+]+:\d+(?:,[a-z0-9_+]+:\d+)*)'
    r'(?: env=(?P<env>[0-9a-f]+))?(?: policy=(?P<policy>[0-9a-f]+))?'
    r'(?: kept=(?P<kept>[0-9a-f]{12}:\d+(?:,[0-9a-f]{12}:\d+)*))?'
    r'(?: base=(?P<base>[0-9a-f]{12}))?'
    r'(?: carried from (?P<carried>[0-9a-f]{12}): (?:docs-only|every outcome carried by footprint))?'
    r'(?: cited from (?P<cited>[0-9a-f]{12}): same tree)?'
    r'(?: failing=(?P<failed>\d+): (?P<failing>.+?)(?:, \+\d+ more)?)?$'
)
#: The failing tail alone, read off any description (a foreign one too): its ``+K more`` says the list is short.
_LISTED: Final = re.compile(r' failing=(?P<failed>\d+): (?P<failing>.+?)(?:, \+(?P<more>\d+) more)?$')


@dataclass(frozen=True)
class Part:
    """One part's result for a commit, as the forge holds it; *platform* is the part's name (its need-set)."""

    platform: str
    scope: str
    result: Conclusion
    ran: int
    hands: dict[str, int] = field(default_factory=dict)
    carried: str = ''  # the sha12 this verdict was judged at, when it is carried (dev_lab.dev.forgecarry)
    kept: dict[str, int] = field(default_factory=dict)  # outcomes carried in, per sha12 they ran at; never in ran
    cited: str = ''  # the sha12 whose stored record of the SAME tree this verdict cites (dev_lab.dev.verdictstore)
    env: str = ''  # the env key (POLICY_CHARS hex) of the run that judged it -- the SOURCE run's when carried or cited
    policy: str = ''  # the policy version (dev_lab.dev.verdictenv.verdict_policy) it was judged by
    base: str = ''  # an INCREMENTAL integration verdict's base: the sha12 whose PASS it extends (dev_lab.dev.increment)
    failing: tuple[str, ...] = ()  # the first NAMED_FAILING red ids of a FAIL, sorted (module docstring)
    failed: int = 0  # how many ids of a FAIL are red; failing names at most NAMED_FAILING of them

    @property
    def fact(self) -> tuple[str, str, str]:
        """``(part, env, policy)`` -- what makes two posts of one commit two facts (module docstring)."""
        return (self.platform, self.env, self.policy)

    @property
    def state(self) -> str:
        """The forge state its conclusion posts as (:func:`dev_lab.dev.forgestatus.state_for`)."""
        return state_for(self.result)

    def description(self) -> str:
        """The status description: ``scope= ran= hands=`` (module docstring)."""
        hands = ','.join(f'{name}:{count}' for name, count in sorted(self.hands.items())) or '-'
        kept = ' kept=' + ','.join(f'{sha}:{count}' for sha, count in sorted(self.kept.items())) if self.kept else ''
        carried = f' {CARRIED_FROM} {self.carried}: {DOCS_ONLY}' if self.carried else ''
        cited = f' {CITED_FROM} {self.cited}: {SAME_TREE}' if self.cited else ''
        env = f' env={self.env[:POLICY_CHARS]}' if self.env else ''
        policy = f' policy={self.policy[:POLICY_CHARS]}' if self.policy else ''
        base = f' base={self.base[:12]}' if self.base else ''
        more = f', +{self.failed - len(self.failing)} more' if self.failed > len(self.failing) else ''
        failing = f' failing={self.failed}: {", ".join(self.failing)}{more}' if self.failed else ''
        return f'scope={self.scope} ran={self.ran} hands={hands}{env}{policy}{kept}{base}{carried}{cited}{failing}'


def red_ids(cells: Mapping[str, TestCell]) -> list[str]:
    """Every id of *cells* that is a decided miss, sorted -- what a FAIL names."""
    return sorted(node for node, one in cells.items() if one.red)


def failing_of(cells: Mapping[str, TestCell]) -> dict[str, Any]:
    """The :class:`Part` fields that name *cells*' red ids: ``failing`` (the first few) and ``failed`` (all)."""
    red = red_ids(cells)
    return {'failing': tuple(red[:NAMED_FAILING]), 'failed': len(red)}


def failures_door(sha: str, part: str) -> str:
    """The verb that prints every red id of *part*'s run record at *sha* (:mod:`dev_lab.dev.forgerecordfailures`)."""
    return f'python -m dev_lab.dev.forge records failures {sha[:12]} --part {part}'


def latest(statuses: Sequence[CommitStatus]) -> list[CommitStatus]:
    """The latest status per context of *statuses* (a list or a history, oldest first)."""
    latest: dict[str, CommitStatus] = {}
    for status in statuses:
        latest.pop(status.context, None)
        latest[status.context] = status
    return list(latest.values())


def quoted(description: str) -> str:
    """*description* quoted for a problem line, naming why it is incomplete when it is (a cut, a lost continuation)."""
    return f'{description!r}' + (f': {cut}' if (cut := incomplete(description)) else '')


def parsed(status: CommitStatus) -> Part | None:
    """The settled part *status* says; ``None`` when it says none (a claim, an ``error``, a foreign description)."""
    if not status.context.startswith(CONTEXT_PREFIX) or status.context in NOT_PARTS:
        return None
    name = status.context.removeprefix(CONTEXT_PREFIX)
    if incomplete(status.description):  # a cut description can still match, short of its policy: never a part
        return None
    found = _DESCRIPTION.match(status.description)
    if status.state not in RESULT or found is None or not is_row(name):
        return None
    hands = {} if found['hands'] == '-' else dict(item.split(':') for item in found['hands'].split(','))
    return Part(
        platform=name,
        scope=found['scope'],
        result=RESULT[status.state],
        ran=int(found['ran']),
        hands={owner: int(count) for owner, count in hands.items()},
        carried=found['carried'] or '',
        cited=found['cited'] or '',
        kept={sha: int(n) for sha, n in (one.split(':') for one in filter(None, (found['kept'] or '').split(',')))},
        env=found['env'] or '',
        policy=found['policy'] or '',
        base=found['base'] or '',
        failing=tuple(found['failing'].split(', ')) if found['failing'] else (),
        failed=int(found['failed'] or 0),
    )


def listed_failing(description: str) -> frozenset[str] | str:
    """Every failing id *description* lists (`` failing=<n>: <id>, ...``), or why the list is not the whole set.

    Read when a status's record cannot be: a list cut by its forge (:func:`incomplete`, e.g. an unjoined
    `` >>k:<digest>``) or shortened (``, +K more``) is an unknown set, never the ids it happens to show.
    """
    if cut := incomplete(description):
        return f'its description is incomplete ({cut}): its failing set is unknown'
    found = _LISTED.search(description)
    if found is None:
        return 'its description lists no failing ids'
    ids = frozenset(found['failing'].split(', '))
    if found['more'] or len(ids) != int(found['failed']):
        return f'its description lists {len(ids)} of failing={found["failed"]}: its failing set is unknown'
    return ids


def facts_of(statuses: Sequence[CommitStatus]) -> dict[tuple[str, str, str], Part]:
    """Every settled fact of *statuses*, keyed ``(part, env, policy)``: a later post replaces only its own key."""
    facts: dict[tuple[str, str, str], Part] = {}
    for status in statuses:
        if (part := parsed(status)) is not None:
            facts.pop(part.fact, None)  # re-inserted: the order of facts is the order of their latest posts
            facts[part.fact] = part
    return facts
