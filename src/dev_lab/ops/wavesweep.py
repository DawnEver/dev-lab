"""An open break-glass wave lands what is green: the host's own tick merges each green, non-draft PR it serves.

User ruling 2026-11-11: while a wave is open, nobody should have to run the merge by hand. The break-glass host's
tick (:meth:`dev_lab.ops.breakglass.Server.tick`) is the one place that holds the wave AND the merge credential, so
the sweep runs there and nowhere else -- never on an agent. It needs no credential and no consent beyond the wave.

Each candidate goes through the SAME admission as ``forge pr breakglass`` (:meth:`Server._merge`): the repo is one the
host serves, the PR targets its integration branch at the head it was judged at, and its security check and test
parts stand green (merge-ready's own reading, ``_waits_for_the_wave``) -- checked HERE, since the admission no
longer refuses on tests (user ruling 2026-11-11: an explicit break-glass merge waives them; the sweep never does).
The sweep only decides WHICH PRs to ask for:

- a draft is left alone (a draft is never judged);
- a PR whose ``tests/merge-ready`` already stands ``success`` lands by the normal path, which wins;
- a PR the normal path has NOT YET JUDGED is the normal path's (W5, dev-lab#644): its newest ``tests/merge-ready``
  absent, ``pending``, or posted before its newest test part or security status. Measured 2026-11-26: 81 of the 129
  break-glass first-parent merges into dev-lab's integrate/main since 11-19 were this sweep, each taken 1-3 minutes
  after ``tests/base`` went green while ``tests/merge-ready`` -- re-judged by a merge tick that a status posted by the
  workflow token never triggers, so only its delayed cron -- said ``success`` 25-80 minutes later. The sweep lands only
  a head the normal decision judged on its current parts and REFUSED (``failure``): the emergency it exists for;
- a PR whose head is not current (``pr-current`` red) still lands: freshness is an ALARM (W5, dev-lab#644) and the
  forge's own merge refuses a head that does not merge cleanly;
- a PR whose security check or test parts do not stand green (red, pending, unrun) is left alone;
- a PR whose admission or merge is refused (off the integration branch, the forge's own refusal) is
  skipped with its reason logged, never forced, and the sweep goes on: one PR never stops the tick;
- a PR the admission holds back for its own consent (``needs-consent``, :meth:`Server._admit`) is skipped and
  logged once per wave by the server; *land* answers ``None`` for it. A HELD PR (the ``hold`` label, user ruling
  D48) is skipped the same way, its log naming the release door. A skip spends none of the cap.

A PR whose head the REVIEW MARKED LAND lands too (D637 (2), user ruling 2026-12-09): its verdicts read as ``forge land``
reads them (:func:`dev_lab.dev.forgelandverdict.sources`) end in a LAND naming its current head sha, and every
REQUIRED part stands PASS at that sha -- the green reading above (security check and test parts) and each part the
base declares in ``[tool.dev_lab.parts] hosted`` that a pull request's own job produces
(:func:`~dev_lab.dev.hostedparts.pull_request_parts`), posted ``success``. A consumer's compile line (D632) is such a
declared part. Such a head needs no refusal by the normal decision; a LAND that names another sha, names none, or
whose head lacks a required part WAITS, and the sweep says why in a line naming the PR and the door.

Every merge counts against the wave's cap; the merge that reaches it closes the wave, whose ONE summary is the alert.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from lab_commons.log import emit

from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgecontexts import MERGE_READY_CONTEXT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelandverdict import LAND_WORD, Resolved
from dev_lab.dev.forgemergewaits import green_waits
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.hostedparts import pull_request_parts
from dev_lab.dev.lanepolicy import Policy, policy_from
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.roles import TESTS, roles_of_url
from dev_lab.ops import request as requests

__all__ = ['Listing', 'Pull', 'land_waits', 'policy_at_base', 'reason_of', 'sweep']


@dataclass(frozen=True)
class Pull:
    """One open PR as the sweep reads it: its number, base branch, head commit and whether it is a draft."""

    number: int
    base: str
    head: str
    draft: bool


class Listing(Protocol):
    """What the sweep reads of one served repository's forge."""

    def declaration(self, ref: str) -> str:
        """The repository's ``pyproject.toml`` at *ref*; raises ``ValueError`` when it cannot be read."""
        ...

    def open_pulls(self) -> Sequence[Pull]:
        """Every open PR."""
        ...

    def statuses(self, head: str) -> Sequence[CommitStatus]:
        """The statuses *head* carries."""
        ...

    def review(self, number: int) -> Resolved:
        """PR *number*'s verdicts (:func:`dev_lab.dev.forgelandverdict.sources`)."""
        ...


def policy_at_base(forge: Listing, base: str, repo: str) -> Policy:
    """The ``[tool.dev_lab.integrator]`` *repo*'s declaration AT *base* holds: where a PR into *base* lands, on what.

    The ONE reading break-glass makes (admission and sweep): never the default branch, which may hold no declaration
    (2026-11-12: a member's ``main`` an old data commit, ``integrate/main`` the declared one).
    """
    return policy_from(forge.declaration(base), f'{repo}@{base}:pyproject.toml')


def reason_of(wave: str) -> str:
    """The reason a swept merge records: which wave landed it, and what it waived."""
    return f'wave {wave} lands what is green: the review is waived, its security and test parts stand green'


def _reviewed_reason(wave: str, head: str) -> str:
    """The reason a merge of a head the review marked LAND records."""
    return f'wave {wave}: the review marked LAND at {head[:12]} and its required parts stand PASS there'


def land_waits(said: Resolved, head: str, posted: Sequence[CommitStatus], *, green: Sequence[str],
               required: Collection[str]) -> str:  # fmt: skip
    """Why a head whose latest verdict is LAND does not land yet; empty when it lands.

    *green* is what :func:`green_waits` says the head lacks; *required* the declared parts each posted ``success``.
    """
    if not said.latest_sha:
        return f'its LAND names no head sha (the head is {head[:12]})'
    if not head.startswith(said.latest_sha):
        return f'its LAND names {said.latest_sha[:12]}, not the head {head[:12]}'
    latest = {one.context: one.state for one in posted}
    missing = [part_context(part) for part in sorted(required) if latest.get(part_context(part)) != 'success']
    lacks = [*green, *(f'{context} does not stand PASS' for context in missing)]
    return '; '.join(lacks)


def _reviewed(
    forge: Listing, pull: Pull, posted: Sequence[CommitStatus], *, wave: str, tests: str, systems: Collection[str],
    hosted: Collection[str],
) -> tuple[str, str]:  # fmt: skip
    """``(reason, '')`` when *pull*'s head the review marked LAND lands; ``('', why and door)`` when it waits.

    ``('', '')``: its latest verdict is no LAND, so the sweep has nothing to say for it.
    """
    said = forge.review(pull.number)
    if said.latest != LAND_WORD:
        return '', ''
    green = green_waits(pull.head, posted, tests=tests, systems=systems, hosted=hosted)
    if why := land_waits(said, pull.head, posted, green=green, required=hosted):
        door = f'the review posts `FIRST-REVIEW: {LAND_WORD} <head sha>` once the head would land'
        return '', f'{why} -- door: {door}, and each required part stands PASS at that sha'
    return _reviewed_reason(wave, pull.head), ''


def _waits_for_the_wave(
    posted: Sequence[CommitStatus], head: str, *, tests: str, systems: Collection[str], hosted: Collection[str]
) -> bool:
    """Whether *head* is green as its *producer* posts it (:func:`green_waits`) yet REFUSED by the normal decision.

    Refused means its newest ``tests/merge-ready`` is ``failure`` and was posted after every other ``tests/`` status:
    a decision not yet taken on the current parts is the normal path's turn, never the wave's.
    """
    if not _refused_on_current_parts(posted):
        return False
    return not green_waits(head, posted, tests=tests, systems=systems, hosted=hosted)


def _refused_on_current_parts(posted: Sequence[CommitStatus]) -> bool:
    ready = [one for one in posted if one.context == MERGE_READY_CONTEXT]
    if not ready:
        return False
    newest = max(ready, key=lambda one: one.id)
    parts = [one.id for one in posted if one.context != MERGE_READY_CONTEXT and one.context.startswith('tests/')]
    return newest.state == 'failure' and all(newest.id > part for part in parts)


def _integrating(forge: Listing, base: str, url: str) -> Policy | None:
    """The policy at *base* when *base* is the integration branch it names; else, or unreadable there, ``None``."""
    try:
        policy = policy_at_base(forge, base, url)
    except ValueError:
        return None
    return policy if policy.integration == base else None


def sweep(
    repos: Iterable[str], forge_for: Callable[[str], Listing], *, wave: Callable[[], str | None],
    land: Callable[[requests.Merge], str | None], refused: type[Exception],
) -> list[str]:  # fmt: skip
    """Ask *land* for every green, non-draft PR of each of *repos* while *wave* names an open wave; what each said.

    *land* is the server's one admission and merge (``None``: held back, logged by it); a PR it refuses
    with *refused*, or the forge refuses (:class:`ForgeCallFailed`), is skipped and logged, never forced. *wave* and
    *land* take the role lock themselves; the forge reads between them hold none. No open wave: nothing is read and
    nothing merges.
    """
    said: list[str] = []
    for url in repos:
        if (held := wave()) is None:
            return said
        forge = forge_for(url)
        for pull in forge.open_pulls():
            if pull.draft or (policy := _integrating(forge, pull.base, url)) is None:
                continue
            tests, systems = roles_of_url(url).kind(TESTS), policy.merge_systems
            hosted = pull_request_parts(forge.declaration(pull.base))
            posted = forge.statuses(pull.head)
            if _waits_for_the_wave(posted, pull.head, tests=tests, systems=systems, hosted=hosted):
                reason = reason_of(held)
            else:
                reason, waits = _reviewed(forge, pull, posted, wave=held, tests=tests, systems=systems, hosted=hosted)
                said += [f'[breakglass] wave {held}: {url} #{pull.number} waits: {waits}'] if waits else []
                if not reason:
                    continue
            try:
                landed = land(requests.Merge(forge_of_url(url).identity, pull.number, pull.head, reason))
            except (refused, ForgeCallFailed) as why:
                emit(f'[breakglass] wave {held}: {url} #{pull.number} skipped: {str(why).splitlines()[0]}', err=True)
                continue
            if landed is None:
                continue
            said.append(landed)
            if wave() is None:  # the cap closed the wave
                return said
    return said
