"""WHAT GETS PRODUCED, AND IN WHAT ORDER -- one work queue, derived from git and the forge, never stored.

Every candidate is a part a ref's newest commit lacks -- ``(repo, ref, sha, part, scope)`` -- or a
REQUEST, a ``request/<producer>`` status a served head carries (user ruling D525). Which parts a commit
needs is DERIVED (:func:`dev_lab.dev.platformparts.derived`):
``base``, and every part its posted parts hand ids to. Each has a numeric VALUE and an expected COST; a
claimer takes the feasible candidate with the highest SCORE, value per cost (weighted shortest job first)::

    value = base[class] + boost + aging_rate * wait_hours
    score = weight[repo] * value / expected_cost

EVERY HOST SERVES EVERY CLASS, from this one queue: ORDER is the rank, FIT is the admission
(:func:`lab_commons.compute.admission.admit`); a host's ``[priority]`` orders, and claims nothing
(:mod:`lab_commons.compute.priority`). A candidate's class comes from where it is: the declared
integration branch is ``integration`` -- its TIP alone (user ruling 2026-12-02, replacing D395's every
first-parent commit: an older head is superseded like any coalesced ref's, :mod:`dev_lab.dev.forgesupersede`) --,
every task's integration branch ``pr/<task>/integration`` ``pr`` (D558; a draft PR too: it gets a verdict, never
readiness) -- the head of an open PR from any other branch is a retired per-feature head and NO candidate
(:func:`landing`, D558) --, a pushed branch a declared TRAIN pattern names (``[tool.dev_lab.forge] train_refs``, globs:
:func:`train_refs`) ``pr`` too, for its cargo part alone -- the integrator's train runs ``cargo test`` and
clippy on the fleet, its verdict read by ``forge watch <sha>`` --, a request status on any of those heads
``request``, and any other origin branch the class ONE ORDERED RULE names (``classes_by_ref``, first match); a
branch no pattern matches is not served.

``base`` is an OPEN table of classes (``integration``, ``pr``, ``feature``, ``branch``, ``request`` by family default),
``boost`` is what the user attached on the forge (a declared label such as ``priority:user``, or an
explicit ``priority:<n>``), and the aging term grows without bound, so no candidate starves forever.
``expected_cost`` is core-hours on a cluster and wall-hours on a box, predicted from what the
repository's last run measured (:mod:`lab_commons.compute.learned`); unmeasured work is priced at a declared
prior. ``weight`` belongs to the HOST (its machine file's ``[schedule] weights``), so a host serving
several repositories decides how to share itself while each repository ranks its own work. A host's
own user is served by its own reserve (:mod:`lab_commons.box.machine`), never by a lift in the order.

THE NUMBERS ARE DATA, declared once in ``[tool.lab_commons.schedule]``; :class:`Schedule` holds the
family default and a repository overrides key by key (a table key by table key)::

    [tool.lab_commons.schedule]
    classes = {integration = 100, pr = 60, feature = 45, branch = 30, request = 20}
    aging_rate = 10                  # value per hour waited
    starve_after = {integration = "6 h", pr = "12 h", feature = "18 h", branch = "24 h", request = "48 h"}
    daily_budget = {branch = "200 h"}      # core time per ref of the class, per 24 h; absent = unbounded
    boosts = {"priority:user" = 1000}
    classes_by_ref = {"feat/*" = "feature", "fix/*" = "feature", "lane/*" = "branch"}  # ordered; replaces whole
    prior_cost = "4 h"
    request_unadmitted = "6 h"         # a request waiting unclaimed this long is told why, once

``daily_budget`` is an OPTIONAL per-ref meter of a day's core time; it is not the HPC limit. What a cluster seat may
hold AT ONCE for CI parts is each grant's ``concurrent_cores`` (a ``[[hpc.grant]]`` override, else its Slurm
account's MEASURED ``GrpTRES`` cpu, else its declared ``cores``, else 16 on verification; U-HPC-CONCURRENT), and
for test requests the grant's ``request_cores`` (16 by family default, user 2026-12-10),
judged at admission as the supply's ``cpu`` (:mod:`dev_lab.dev.forgetake`).

Every duration is a quantity string (:mod:`lab_commons.quantity`); the loader maps it onto
:class:`~lab_commons.compute.model.Schedule`'s hour fields, and a retired unit-suffixed key (``prior_cost_h``,
``starve_after_hours``, ...) is refused with its new line (user ruling 2026-11-25).

ONE RUN PER REF AND PART (D6, user ruling 2026-10-17). A ref of a ``coalesce`` class (``integration`` among them by
family default; tip-only, user ruling 2026-12-02) has
at most one run of a part in flight across the fleet; its current tip waits behind that run
(:mod:`dev_lab.dev.forgecoalesce`) and is tested next as one batch -- its holder withdraws that
run's pending tasks for the tip at its next tick and lets its started ones drain (NEWEST-HEAD-ONLY, user ruling
2026-10-22, :mod:`dev_lab.dev.forgerun`). An
earlier tip never claimed is never a candidate. A lane is tested at every pushed sha.

WHY A CANDIDATE IS NOT CLAIMED is always named (:class:`Ranked`.``blocked``): waiting behind its ref's
run in flight, no host serves its part, over its ref's budget, or not admitted here -- naming the resources it lacks
(:func:`lab_commons.compute.admission.admit`). A candidate waiting longer than its class's
``starve_after`` is STARVED and raises a ``forgealarm`` naming that reason.

The pure scoring -- :class:`~lab_commons.compute.model.Schedule`, :func:`~lab_commons.compute.model.rank` -- lives
in :mod:`lab_commons.compute.model`; this module gathers candidates and loads the numbers (I/O).
"""

from __future__ import annotations

import dataclasses
import fnmatch
import subprocess
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast

from lab_commons.compute.model import (
    INTEGRATION,
    PR,
    REQUEST,
    SCHEDULE_TABLE,
    Candidate,
    Ranked,
    Schedule,
)
from lab_commons.hpc.needsets import scarce_parts
from lab_commons.hpc.retired import RETIRED
from lab_commons.hpc.shell import FULL, INCREMENTAL

from dev_lab.dev import cargostep, taskhead
from dev_lab.dev._forgeschedule_issues import optional
from dev_lab.dev._forgeschedule_requests import request_candidates
from dev_lab.dev._forgeschedule_since import waiting_since, walks
from dev_lab.dev._schedule_durations import HOURS, SCHEDULE_RENAMED, in_hours, refuse_unit_keys
from dev_lab.dev.fetchedrefs import commit_times, landed_refs, origin_tips, ref_usage
from dev_lab.dev.forgeabsorbed import unabsorbed
from dev_lab.dev.forgealarm import STARVED, Alarm
from dev_lab.dev.forgecoalesce import WAITING_BEHIND
from dev_lab.dev.forgeorigin import head_login, origin_hosts
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgerequest import (
    Declared,
    declared_request,
)
from dev_lab.dev.forgescope import scope_of
from dev_lab.dev.forgestatus import CARRIED_FROM, CommitStatus
from dev_lab.dev.forgework import GITEA, Client
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.partrefs import part_refs
from dev_lab.dev.partrows import row_part
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.roles import HPC, TESTS, optional_needs_each, optional_parts, roles_at
from dev_lab.dev.vocabularies import vocabulary

__all__ = [
    'NOT_ADMITTED',
    'NO_HOST',
    'NO_ROOM',
    'OVER_BUDGET',
    'SERVED_FIRST',
    'SLICE_SPENT',
    'candidates',
    'coalesced',
    'held',
    'host_weights',
    'landing',
    'load_schedule',
    'over_budget',
    'repo_name',
    'served_refs',
    'starved_alarms',
    'starving',
    'train_refs',
]

#: Why a candidate is not claimed -- the prefix of :attr:`Ranked.blocked`.
NO_HOST: Final = 'no host'
OVER_BUDGET: Final = 'over budget'
NOT_ADMITTED: Final = 'not admitted'
#: Why a request is refused once its deadline passed unclaimed: an answer, never a wait (``forge try``).
NO_ROOM: Final = 'no room'
#: A spent time slice: the pass considers no candidate but a request this tick (:func:`dev_lab.dev.forgetick.tick`).
SLICE_SPENT: Final = "this tick's time slice is spent"
#: The family's strict order (G-REQ-STARVE, 2026-12-03): integration, then REQUESTS, then PR heads. A targeted request
#: is small and a person waits on it; ranked below every PR head it waited hours behind a seat's PR runs. A repository
#: still declares its own ``served_first``.
SERVED_FIRST: Final = (INTEGRATION, REQUEST, PR)


def load_schedule(root: Path) -> Schedule:
    """*root*'s ``[tool.lab_commons.schedule]`` over the family default; an unknown key is refused."""
    manifest = root / 'pyproject.toml'
    declared: dict[str, Any] = {}
    if manifest.is_file():
        with manifest.open('rb') as handle:
            declared = tomllib.load(handle).get('tool', {}).get('lab_commons', {}).get(SCHEDULE_TABLE, {})
    default = Schedule(served_first=SERVED_FIRST)
    where = f'[tool.lab_commons.{SCHEDULE_TABLE}] in {manifest}:'
    refuse_unit_keys(where, declared)
    retired = [
        f'{key} is retired: {RETIRED[f"{SCHEDULE_TABLE}] {key}"]}'
        for key in declared
        if f'{SCHEDULE_TABLE}] {key}' in RETIRED
    ]
    if retired:
        msg = f'[tool.lab_commons.{SCHEDULE_TABLE}] in {manifest}: ' + '; '.join(retired)
        raise ValueError(msg)
    known = {one.name for one in dataclasses.fields(Schedule)} - set(SCHEDULE_RENAMED) | set(HOURS)
    unknown = sorted(set(declared) - known)
    if unknown:
        msg = (
            f'[tool.lab_commons.{SCHEDULE_TABLE}] in {manifest} has unknown key(s) {unknown}; '
            f'the keys are {sorted(known)}'
        )
        raise ValueError(msg)
    merged: dict[str, Any] = {}
    defaults = dataclasses.asdict(default)
    for key, given in in_hours(where, declared).items():
        current = defaults[key]
        replaces = key == 'classes_by_ref' or not isinstance(current, Mapping)
        merged[key] = given if replaces else {**current, **given}
    schedule = dataclasses.replace(default, **merged)
    undeclared = sorted(set(schedule.classes_by_ref.values()) - set(schedule.classes))
    if undeclared:
        msg = (
            f'[tool.lab_commons.{SCHEDULE_TABLE}] classes_by_ref in {manifest} names class(es) {undeclared} '
            f'that classes does not value: {sorted(schedule.classes)}'
        )
        raise ValueError(msg)
    return schedule


def host_weights(table: Mapping[str, Any]) -> dict[str, float]:
    """The machine file's ``[schedule] weights`` (repo ``owner/name`` -> multiplier); absent = 1 for all."""
    return {str(repo): float(weight) for repo, weight in dict(table.get('weights', {})).items()}


def starving(queue: Sequence[Ranked], schedule: Schedule) -> list[tuple[int, Ranked]]:
    """``(rank, item)`` of every candidate of *queue* past its class's ``starve_after``, blocked or not.

    A candidate merely ranked below a full pool counts; one held behind its own ref's run in flight does not.

    Measured 2026-12-07: every task integration tip waited unclaimed up to 31 h with no alarm: the alarm read only
    parts no host admits, and a tip ranked below a full pool carries no ``blocked`` reason at all.
    """
    found: list[tuple[int, Ranked]] = []
    for position, item in enumerate(queue, start=1):
        bound = schedule.starve_after_hours.get(item.candidate.kind)
        if bound is not None and item.wait_h > bound and not item.blocked.startswith(WAITING_BEHIND):
            found.append((position, item))
    return found


def starved_alarms(queue: Sequence[Ranked], schedule: Schedule, repo: str) -> list[Alarm]:
    """A ``starved`` alarm for every :func:`starving` candidate of *queue*, naming its rank and why it waits."""
    return [
        Alarm(
            STARVED,
            repo,
            f'{item.candidate.key} is starved',
            f'class {item.candidate.kind} waited {item.wait_h:.1f} h, past its '
            f'{schedule.starve_after_hours[item.candidate.kind]:g} h bound; ranked {position}/{len(queue)}, '
            f'not claimed: {item.blocked or "below a full pool"}',
            about=item.candidate.key,
        )
        for position, item in starving(queue, schedule)
    ]


def held(blocked: str) -> bool:
    """Whether *blocked* is a fleet POLICY hold -- its ref's run in flight, its ref's budget spent, or carried.

    A held candidate is no work any host could claim now, so it never makes a host idle with work pending;
    only a block THIS host could have admitted past -- nothing, or its own capacity -- does.
    """
    return blocked.startswith((WAITING_BEHIND, OVER_BUDGET, CARRIED_FROM, SLICE_SPENT))


def over_budget(root: Path, wanted: Candidate, schedule: Schedule, usage: Mapping[str, float] | None) -> str:
    """Why *wanted* is over its class's daily budget on this host, ``''`` when it is not (or nothing meters)."""
    cap = schedule.daily_budget_core_h.get(wanted.kind)
    if cap is None or usage is None:
        return ''
    used = ref_usage(root, wanted.ref, usage)
    return f'{OVER_BUDGET}: {wanted.ref} used {used:.1f} of {cap:g} core-h in 24 h' if used >= cap else ''


def coalesced(root: Path, ref: str) -> bool:
    """Whether *ref* is of a ``coalesce`` class in *root*'s schedule, classed as :func:`served_refs` serves it.

    The integration branch; else a ``classes_by_ref`` child class; else an open PR head -- the serve runs no other
    ref, so a served ref no pattern names is a PR (``pr/*``). The candidate's kind and this classing must agree, or
    :func:`dev_lab.dev.forgecoalesce.behind` holds a newer tip behind a run that never stands down for it.
    """
    schedule, policy = load_schedule(root), load_policy(root)
    kind = INTEGRATION if ref == policy.integration else schedule.class_of(ref) or PR
    return kind in schedule.coalesce


def train_refs(root: Path) -> tuple[str, ...]:
    """*root*'s ``[tool.dev_lab.forge] train_refs``: globs naming a pushed train branch served for cargo."""
    manifest = root / 'pyproject.toml'
    if not manifest.is_file():
        return ()
    with manifest.open('rb') as handle:
        tool: dict[str, Any] = tomllib.load(handle).get('tool', {})
    given: object = dict(dict(tool.get('dev_lab', {})).get('forge', {})).get('train_refs', [])
    if not isinstance(given, list):
        given = [given]
    refs = tuple(one for one in cast('list[object]', given) if isinstance(one, str) and one)
    if len(refs) != len(cast('list[object]', given)):
        msg = f'[tool.dev_lab.forge] train_refs in {manifest} is {given!r}: give branch globs, e.g. ["pr/*/train-*"]'
        raise ValueError(msg)
    return refs


def _is_train(ref: str, trains: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(ref, one) for one in trains)


def landing(root: Path, ref: str, schedule: Schedule, policy: Policy) -> bool:
    """Whether *ref* is a LANDING candidate under D558.

    The integration branch, a task's ``pr/<task>/integration``, the rolling relock (:mod:`dev_lab.dev.relock`'s
    branch: it lands as its own PR, so a serve host must produce its parts -- served only while that PR is open), a
    declared train, or a branch ``classes_by_ref`` classes. A per-feature ref is not, PR open or not: it is never
    offered, and a held run of it is cancelled and released (:func:`dev_lab.dev.forgesupersede.superseding_tip`).
    """
    return (
        ref in {policy.integration, RELOCK_BRANCH}  # the relock: measured 2026-12-19, #387 waited 30 h on parts
        or taskhead.task_of(ref) is not None  # D558: a task's integration branch (taskhead), PR opened or not
        or _is_train(ref, train_refs(root))
        or schedule.class_of(ref) is not None
    )


def served_refs(
    root: Path, client: Client, schedule: Schedule, policy: Policy, *, say: Callable[[str], None]
) -> list[tuple[str, str, str, tuple[str, ...], int, str]]:
    """``(ref, newest sha, class, labels, PR number, PR author)`` of every served ref (module docstring)."""
    tips = origin_tips(root)
    integration = tips.get(policy.integration, '')  # the tip alone (user ruling 2026-12-02)
    refs: list[tuple[str, str, str, tuple[str, ...], int, str]] = (
        [(policy.integration, integration, INTEGRATION, (), 0, '')] if integration else []
    )
    # A draft is served as any PR (D395 overrides D53 for queuing): it gets a verdict, never readiness.
    pulls = optional('open pull requests', lambda: pr_list(client), say)
    for pull in pulls:
        sha = tips.get(pull.head, pull.head_sha)
        into = pull.base == policy.integration and pull.head != policy.integration and sha
        if into and landing(root, pull.head, schedule, policy):  # D558: a per-feature PR head lands nothing
            refs.append((pull.head, sha, PR, pull.labels, pull.number, pull.author))
    served = {ref for ref, *_ in refs}
    # D558: a task's integration branch is its PR head, PR opened or not
    alone = unabsorbed(root, tips, served, pulls, policy.integration)
    refs += [(branch, sha, PR, (), 0, '') for branch, sha in alone]
    served = {ref for ref, *_ in refs}
    trains = train_refs(root)
    for branch, sha in sorted(tips.items()):
        kind = PR if _is_train(branch, trains) else schedule.class_of(branch)  # a PR-less train: a PR head for cargo
        if kind is not None and branch not in served and branch not in {policy.integration, policy.trunk}:
            refs.append((branch, sha, kind, (), 0, ''))
    return refs


def candidates(
    root: Path,
    client: Client,
    *,
    repo: str,
    parts: Callable[[str], Sequence[str]],
    schedule: Schedule,
    policy: Policy,
    now: datetime,
    say: Callable[[str], None] = lambda _: None,
    waived: Callable[[str], frozenset[str]] = lambda _: frozenset(),
    prefetch: Callable[[Iterable[str]], None] = lambda _: None,
    declare: Callable[..., Declared] = declared_request,
    spent: Callable[[], bool] = lambda: False,
    judging: Callable[[], bool] = lambda: True,
    history: Callable[[str], Sequence[CommitStatus]] = lambda _: (),
    prefetch_ages: Callable[[Iterable[str]], None] = lambda _: None,
) -> tuple[Candidate, ...]:
    """Every candidate, ONE per ref and part: the ref's newest sha (coalesced). Fetches nothing.

    *judging* says whether local git time is left (``forge queue``'s judgment budget): a ref reached once it is
    not lists its forge-derived parts whole, unfiltered by its cargo, scarce or ref-filter reading, and is said.

    *parts* names the parts a sha needs (:func:`dev_lab.dev.platformparts.derived` over its statuses).
    *waived* names, for a PR head sha, the scarce parts its diff does not reach
    (:func:`dev_lab.dev.forgescarce.unreached`): never a candidate. Every OTHER scarce part of a PR head is
    reached, so it is offered whatever its part's ref filter says.

    The integration branch, every open PR into it (labels from the PR), every branch ``classes_by_ref``
    classes, and every request status those heads carry (*history* reads a head's statuses,
    :func:`~dev_lab.dev._forgeschedule_requests.requests_on`) -- each kept only where its part's ref filter admits
    its ref
    (:func:`dev_lab.dev.partrefs.part_refs`, the exclusion said through *say*) -- PRs and requests
    :func:`optional`, a failure said through *say*. *prefetch* is handed every served sha before *parts* asks of
    any one: the reads it may make concurrently (:meth:`~dev_lab.dev.forgesettled.SettledHistories.prefetch`).
    *declare* reads a request's declaration (:func:`~dev_lab.dev.forgerequest.declared_request`); a reader that
    asks it again of the same request passes one that answers once (:func:`dev_lab.dev.forgequeue.forge_queue`).
    A PR's origin is its author; any other head's is the
    login the forge resolves for its commit (:func:`~dev_lab.dev.forgeorigin.head_login`), ``''`` when none.

    On Gitea a commit tracking a Cargo workspace also needs :data:`~dev_lab.dev.cargostep.PART` (:func:`_with_cargo`):
    no Actions job derives it there (user ruling 2026-11-27).

    A part's age runs from when its REF first waited for it, not from the tip's commit
    (:func:`~dev_lab.dev._forgeschedule_since.waiting_since`): a push never restarts a candidate's aging term.
    Every ref's walk is read in one git pass (:func:`~dev_lab.dev._forgeschedule_since.walks`) and its commits are
    handed to *prefetch_ages* before any row asks *history* of them (the reads it may make concurrently).

    A part needing a resource the sha's ``[tool.dev_lab.parts] optional_needs`` names is a LOCAL need, never a
    candidate (user ruling 2026-12-04, :func:`~dev_lab.dev.roles.optional_needs_each`): never claimed nor starved.

    A repo whose serving checkout has ``tests`` bound to another kind than ``hpc`` (:mod:`dev_lab.dev.roles`)
    has NO candidate: that executor posts its parts, and no HPC host is ever offered one (D70-D72).

    A HEAD ALREADY ON THE INTEGRATION BRANCH is no candidate (:func:`~dev_lab.dev.fetchedrefs.landed_refs`): it has
    nothing to land, and the trunk's own tip is tested as the trunk. A run claimed under such a name ran the tip
    incrementally and was superseded as soon as the branch moved (measured 2026-12-22, a queued trunk cargo run).

    THE SWEEP IS WITHIN THE TICK'S SLICE: once *spent* says so, no further ref is swept but the integration branch,
    and one line says how far it got (:data:`SLICE_SPENT`); the requests, read before the sweep, are all offered.
    Measured 2026-12-03 (Ada): a serve swept for its whole 40-min wall, claimed nothing and said nothing.
    """
    if (tests := roles_at(root).kind(TESTS)) != HPC:
        say(f'[serve] the family binds {repo} tests to "{tests}": its parts are never offered here')
        return ()
    found, reached = [], set()
    served = served_refs(root, client, schedule, policy, say=say)
    prefetch(sha for _, sha, *_ in served)
    requested = optional(  # read before the per-sha sweep: a spent budget still saw the requests (#1433)
        'request statuses',
        lambda: request_candidates(
            root,
            [(sha, number) for _ref, sha, _kind, _labels, number, _by in served],
            history,
            repo,
            now,
            late=NO_ROOM,
            declare=declare,
        ),
        say,
    )
    trains = train_refs(root)
    whens = commit_times(root, (sha for _, sha, *_ in served))  # one git each for every sha, never one per row
    hosts = origin_hosts(root, (sha for _, sha, *_ in served))
    cargostep.prefetch(root, (sha for _, sha, *_ in served))  # a few git processes for every sha's workspaces
    optional_needs = optional_needs_each(root, (sha for _, sha, *_ in served))  # one git for every sha's declaration
    walked = walks(root, {sha: '' if ref == policy.integration else policy.integration for ref, sha, *_ in served})
    prefetch_ages(sha for walk in walked.values() for sha, _ in walk)
    unjudged = swept = 0
    landed = landed_refs(root, policy.integration)
    for ref, sha, kind, labels, number, pr_author in served:
        if ref != policy.integration and spent():
            continue
        swept += 1
        if ref in landed:
            continue
        judged = judging()
        if not judged:  # the git budget is spent: its forge-derived parts, listed whole and unjudged
            unjudged += 1
            needed = [] if not number and _is_train(ref, trains) else list(parts(sha))
            reached |= {(ref, sha, row) for row in needed}
        elif not number and _is_train(ref, trains):  # a PR-less train needs its cargo part alone
            needed = [cargostep.PART] if cargostep.workspaces_at(root, sha) else []
        else:
            needed = _with_cargo(root, client, sha, parts(sha))
        local = optional_parts(needed, optional_needs.get(sha, frozenset()))  # never forge work (2026-12-04)
        needed = [row for row in needed if row not in local]
        if kind == PR and judged:
            skipped = waived(sha)
            needed = [part for part in needed if part not in skipped]
            scarce = scarce_parts({row_part(row) for row in needed}, _scarce(root, sha))  # a row names its part
            reached |= {(ref, sha, row) for row in needed if row_part(row) in scarce}
        by = (pr_author or head_login(client, sha)) if needed else ''
        stop = '' if ref == policy.integration else policy.integration
        tip_at = whens.get(sha, now)
        since = (
            waiting_since(root, sha, needed, history, integration=stop, tip_at=tip_at, walked=walked.get(sha))
            if judged
            else {}
        )
        found += [
            Candidate(
                repo,
                ref,
                sha,
                platform,
                kind,
                since.get(platform, tip_at),
                scope_of(kind, labels),
                labels=labels,
                number=number,
                origin=by,
                origin_host=hosts.get(sha, '') if by else '',
                session=ref,
            )
            for platform in needed
        ]
    if swept < len(served):
        say(f'[serve] {SLICE_SPENT}: candidates swept {swept} of {len(served)} served refs; the rest next tick')
    if unjudged:
        say(f'[serve] {unjudged} of {len(served)} refs listed unjudged: the local git budget was spent')
    found += requested
    return tuple(one for one in found if (one.ref, one.sha, one.platform) in reached or _ref_served(root, one, say))


def _with_cargo(root: Path, client: Client, sha: str, needed: Sequence[str]) -> list[str]:
    """*needed*, plus the cargo part when *client* is Gitea and commit *sha* tracks a Cargo workspace.

    GitHub's Actions matrix derives it (:func:`dev_lab.dev.jobparts.matrix`); on Gitea nothing else would, and
    :func:`dev_lab.dev.platformparts.derived` only grows through posted hands (user ruling 2026-11-27).
    """
    if client.backend is not GITEA or cargostep.PART in needed or not cargostep.workspaces_at(root, sha):
        return list(needed)
    return [*needed, cargostep.PART]


def _scarce(root: Path, sha: str) -> frozenset[str]:
    """The scarce resources commit *sha* declares (:mod:`dev_lab.dev.forgescarce`); none when unreadable."""
    try:
        return frozenset(vocabulary(root, sha).scarce)
    except ValueError, OSError, subprocess.SubprocessError:
        return frozenset()


def _ref_served(root: Path, wanted: Candidate, say: Callable[[str], None]) -> bool:
    """Whether every ref filter on a resource *wanted*'s part needs admits its ref; an exclusion is SAID.

    A request is no part: it is asked for by name at its sha, so no part's ref filter applies to it.
    """
    if wanted.kind == REQUEST:
        return True
    filters = {
        resource: (wanted.scope, admits) for resource, admits in part_refs(root, wanted.platform, wanted.scope).items()
    }
    if wanted.scope == INCREMENTAL:  # a subset of the full run: never served where full is not
        for resource, admits in part_refs(root, wanted.platform, FULL).items():
            filters.setdefault(resource, (FULL, admits))
    for resource, (scope, admits) in filters.items():
        if not any(fnmatch.fnmatchcase(wanted.ref, one) for one in admits):
            say(
                f'[serve] {wanted.ref} is not served tests/{wanted.platform} at {scope}: '
                f'[tool.dev_lab.parts.refs.{resource}] {scope} admits {list(admits)}'
            )
            return False
    return True


def repo_name(client: Client) -> str:
    """``owner/name`` -- how a host's weights and an alarm name a repository."""
    return f'{client.forge.owner}/{client.forge.repo}'


__provenance__ = ('original',)
