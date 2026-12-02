"""WHAT GETS PRODUCED, AND IN WHAT ORDER -- one work queue, derived from git and the forge, never stored.

Every candidate is a part a ref's newest commit lacks -- ``(repo, ref, sha, part, scope)`` -- or an
issue REQUEST. Which parts a commit needs is DERIVED (:func:`dev_lab.dev.platformparts.derived`):
``base``, and every part its posted parts hand ids to. Each has a numeric VALUE and an expected COST; a
claimer takes the feasible candidate with the highest SCORE, value per cost (weighted shortest job first)::

    value = base[class] + boost + aging_rate * wait_hours
    score = weight[repo] * value / expected_cost

EVERY HOST SERVES EVERY CLASS, from this one queue: ORDER is the rank, FIT is the admission
(:func:`lab_commons.compute.admission.admit`); a host's ``[priority]`` orders, and claims nothing
(:mod:`lab_commons.compute.priority`). A candidate's class comes from where it is: the declared
integration branch is ``integration`` -- EVERY first-parent commit of it, not only its tip (D395, user ruling
2026-12-01: every verdict comes from the serve hosts, break-glass merges included): its last
:data:`INTEGRATION_HISTORY` commits and every sha an open :data:`BACKFILL_LABEL` issue names
(:mod:`dev_lab.dev.forgebackfill`) --, the head of an open PR into it ``pr`` (a draft too: it gets a verdict, never
readiness), a pushed branch a declared TRAIN pattern names (``[tool.dev_lab.forge] train_refs``, globs:
:func:`train_refs`) ``pr`` too, for its cargo part alone -- the integrator's train runs ``cargo test`` and clippy on the
fleet, its verdict read by ``forge watch <sha>`` --, an issue carrying the
request label ``request``, and any other origin branch the class ONE ORDERED RULE names
(``classes_by_ref``, first match); a branch no pattern matches is not served.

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

Every duration is a quantity string (:mod:`lab_commons.quantity`); the loader maps it onto
:class:`~lab_commons.compute.model.Schedule`'s hour fields, and a retired unit-suffixed key (``prior_cost_h``,
``starve_after_hours``, ...) is refused with its new line (user ruling 2026-11-25).

ONE RUN PER REF AND PART (D6, user ruling 2026-10-17). The integration branch is NEVER coalesced, whatever a
``coalesce`` declaration says (D395): each of its commits is its own verdict. A ref of a ``coalesce`` class has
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
import re
import subprocess
import tomllib
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.compute.model import (
    INTEGRATION,
    PR,
    REQUEST,
    SCHEDULE_TABLE,
    Candidate,
    Ranked,
    Schedule,
    starved,
)
from lab_commons.hpc.needsets import scarce_parts, vocabulary_at
from lab_commons.hpc.retired import RETIRED
from lab_commons.hpc.shell import FULL, INCREMENTAL

from dev_lab.dev import cargostep
from dev_lab.dev._forgeschedule_requests import issue_labels, request_candidates
from dev_lab.dev._schedule_durations import HOURS, SCHEDULE_RENAMED, in_hours, refuse_unit_keys
from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.forgealarm import STARVED, Alarm
from dev_lab.dev.forgecoalesce import WAITING_BEHIND
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeorigin import head_login, origin_host_of
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgerequest import (
    Declared,
    declared_request,
)
from dev_lab.dev.forgescope import scope_of
from dev_lab.dev.forgestatus import CARRIED_FROM
from dev_lab.dev.forgework import GITEA, Client, is_pull
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.partrefs import part_refs
from dev_lab.dev.partrows import row_part
from dev_lab.dev.roles import HPC, TESTS, roles_at

__all__ = [
    'BACKFILL_LABEL',
    'INTEGRATION_HISTORY',
    'NOT_ADMITTED',
    'NO_HOST',
    'NO_ROOM',
    'OVER_BUDGET',
    'backfilled',
    'candidates',
    'coalesced',
    'first_parents',
    'held',
    'host_weights',
    'labeled_issues',
    'load_schedule',
    'over_budget',
    'ref_usage',
    'repo_name',
    'starved_alarms',
    'tip_of',
    'train_refs',
]

#: Why a candidate is not claimed -- the prefix of :attr:`Ranked.blocked`.
NO_HOST: Final = 'no host'
OVER_BUDGET: Final = 'over budget'
NOT_ADMITTED: Final = 'not admitted'
#: Why a request is refused once its deadline passed unclaimed: an answer, never a wait (``forge try``).
NO_ROOM: Final = 'no room'

_TRACKING: Final = 'refs/remotes/origin/'
#: How many first-parent commits of the integration tip the serve offers each tick (D395): a break-glass wave lands
#: several merges between two ticks, and each needs its own verdict. Older ones are asked for by backfill.
INTEGRATION_HISTORY: Final = 32
#: The label of an issue naming integration commits to queue, one 40-hex sha a line (:mod:`dev_lab.dev.forgebackfill`).
BACKFILL_LABEL: Final = 'backfill'
_FULL_SHA: Final = re.compile(r'[0-9a-f]{40}')


def load_schedule(root: Path) -> Schedule:
    """*root*'s ``[tool.lab_commons.schedule]`` over the family default; an unknown key is refused."""
    manifest = root / 'pyproject.toml'
    declared: dict[str, Any] = {}
    if manifest.is_file():
        with manifest.open('rb') as handle:
            declared = tomllib.load(handle).get('tool', {}).get('lab_commons', {}).get(SCHEDULE_TABLE, {})
    default = Schedule()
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
    # D395 (user ruling 2026-12-01): every integration commit gets its own verdict, so integration never coalesces.
    schedule = dataclasses.replace(schedule, coalesce=tuple(one for one in schedule.coalesce if one != INTEGRATION))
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


def starved_alarms(queue: Sequence[Ranked], schedule: Schedule, repo: str) -> list[Alarm]:
    """A ``starved`` alarm for every candidate of *queue* past its class's bound, naming why it waits."""
    return [
        Alarm(
            STARVED,
            repo,
            f'{item.candidate.key} is starved',
            f'class {item.candidate.kind} waited {item.wait_h:.1f} h, past its '
            f'{schedule.starve_after_hours[item.candidate.kind]:g} h bound; not claimed: {item.blocked}',
            about=item.candidate.key,
        )
        for item in starved(queue, {one.candidate.repo: schedule for one in queue})
    ]


def held(blocked: str) -> bool:
    """Whether *blocked* is a fleet POLICY hold -- its ref's run in flight, its ref's budget spent, or carried.

    A held candidate is no work any host could claim now, so it never makes a host idle with work pending;
    only a block THIS host could have admitted past -- nothing, or its own capacity -- does.
    """
    return blocked.startswith((WAITING_BEHIND, OVER_BUDGET, CARRIED_FROM))


def over_budget(root: Path, wanted: Candidate, schedule: Schedule, usage: Mapping[str, float] | None) -> str:
    """Why *wanted* is over its class's daily budget on this host, ``''`` when it is not (or nothing meters)."""
    cap = schedule.daily_budget_core_h.get(wanted.kind)
    if cap is None or usage is None:
        return ''
    used = ref_usage(root, wanted.ref, usage)
    return f'{OVER_BUDGET}: {wanted.ref} used {used:.1f} of {cap:g} core-h in 24 h' if used >= cap else ''


def coalesced(root: Path, ref: str) -> bool:
    """Whether *ref* is of a ``coalesce`` class in *root*'s schedule, classed as :func:`_part_refs` serves it.

    The integration branch never is (:func:`load_schedule`, D395): each of its commits is tested.

    The integration branch; else a ``classes_by_ref`` child class; else an open PR head -- the serve runs no other
    ref, so a served ref no pattern names is a PR (``pr/*``). The candidate's kind and this classing must agree, or
    :func:`dev_lab.dev.forgecoalesce.behind` holds a newer tip behind a run that never stands down for it.
    """
    schedule, policy = load_schedule(root), load_policy(root)
    kind = INTEGRATION if ref == policy.integration else schedule.class_of(ref) or PR
    return kind in schedule.coalesce


def tip_of(root: Path, ref: str) -> str:
    """*ref*'s tip on ``origin`` as last fetched, ``''`` when it has none."""
    return _git(root, 'rev-parse', '--verify', '-q', f'{_TRACKING}{ref}')


def ref_usage(root: Path, ref: str, used: Mapping[str, float]) -> float:
    """Core-hours *ref*'s recent commits used in the last day (*used* keyed by sha12)."""
    if not used:
        return 0.0
    shas = _git(root, 'rev-list', '-n', '100', f'{_TRACKING}{ref}').split()
    return sum(used.get(sha[:12], 0.0) for sha in shas)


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


def first_parents(root: Path, ref: str, *, since: str = '', count: int = 0) -> list[str]:
    """*ref*'s first-parent commits on ``origin`` as last fetched, NEWEST FIRST: since *since*, at most *count*."""
    bounds = ([f'--since={since}'] if since else []) + (['-n', str(count)] if count else [])
    return _git(root, 'rev-list', '--first-parent', *bounds, f'{_TRACKING}{ref}').split()


def backfilled(client: Client) -> tuple[str, ...]:
    """Every sha an open :data:`BACKFILL_LABEL` issue names, in issue order, each once."""
    bodies = (str(raw.get('body') or '') for raw in labeled_issues(client, BACKFILL_LABEL))
    named = (line.strip().lower() for body in bodies for line in body.splitlines())
    return tuple(dict.fromkeys(line for line in named if _FULL_SHA.fullmatch(line)))


def _git(root: Path, *args: str) -> str:
    done = _door.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                     timeout=_GIT_TIMEOUT_S, check=False)  # fmt: skip
    return done.stdout.strip() if done.returncode == 0 else ''


def _when(root: Path, sha: str, fallback: datetime) -> datetime:
    stamp = _git(root, 'show', '-s', '--format=%cI', sha)
    return datetime.fromisoformat(stamp).astimezone(UTC) if stamp else fallback


def _tips(root: Path) -> dict[str, str]:
    listed = _git(root, 'for-each-ref', '--format=%(refname) %(objectname)', _TRACKING)
    return {ref.removeprefix(_TRACKING): sha for ref, sha in (line.split(' ') for line in listed.splitlines() if line)}


def labeled_issues(client: Client, label: str) -> tuple[dict[str, Any], ...]:
    """Open issues carrying *label*, raw (pull requests excluded) -- every page, one call shape on both forges.

    A page shorter than :data:`ISSUE_PAGE` is the last: request #51 is as visible as request #1.
    """
    query = client.backend.list_query.format(state='open', limit=ISSUE_PAGE) + '&labels=' + urllib.parse.quote(label)
    found: list[dict[str, Any]] = []
    page = 1
    while True:
        listed = client.call('GET', f'{client.repo}/issues?{query}&page={page}') or []
        found += [raw for raw in listed if not is_pull(raw) and label in issue_labels(raw)]
        if len(listed) < ISSUE_PAGE:
            return tuple(found)
        page += 1


#: Issues read per page of :func:`labeled_issues`.
ISSUE_PAGE: Final = 50


def optional[T](what: str, listing: Callable[[], Sequence[T]], say: Callable[[str], None]) -> Sequence[T]:
    """An OPTIONAL listing: one that fails is said and served as empty; a credential refusal still raises.

    The integration head and the claims are ESSENTIAL -- without them nothing can be produced, so they
    raise. Open PRs and request issues only ADD candidates: losing them must not cost the head its part.
    """
    try:
        return listing()
    except ForgeCallFailed as failed:
        if failed.credential_refused:
            raise
        say(f'[serve] skipped the {what}: {failed}')
        return ()


def _part_refs(
    root: Path, client: Client, schedule: Schedule, policy: Policy, *, say: Callable[[str], None]
) -> list[tuple[str, str, str, tuple[str, ...], int, str]]:
    """``(ref, newest sha, class, labels, PR number, PR author)`` of every served ref (module docstring)."""
    tips = _tips(root)
    refs: list[tuple[str, str, str, tuple[str, ...], int, str]] = [
        (policy.integration, sha, INTEGRATION, (), 0, '') for sha in _integration_shas(root, client, policy, say)
    ]
    # A draft is served as any PR (D395 overrides D53 for queuing): it gets a verdict, never readiness.
    for pull in optional('open pull requests', lambda: pr_list(client), say):
        sha = tips.get(pull.head, pull.head_sha)
        if pull.base == policy.integration and pull.head != policy.integration and sha:
            refs.append((pull.head, sha, PR, pull.labels, pull.number, pull.author))
    served = {ref for ref, *_ in refs}
    trains = train_refs(root)
    for branch, sha in sorted(tips.items()):
        kind = PR if _is_train(branch, trains) else schedule.class_of(branch)  # a PR-less train: a PR head for cargo
        if kind is not None and branch not in served and branch not in {policy.integration, policy.trunk}:
            refs.append((branch, sha, kind, (), 0, ''))
    return refs


def _integration_shas(root: Path, client: Client, policy: Policy, say: Callable[[str], None]) -> list[str]:
    """The integration commits served (D395): the last :data:`INTEGRATION_HISTORY`, then every backfilled one."""
    recent = first_parents(root, policy.integration, count=INTEGRATION_HISTORY)
    if not recent:
        return []
    asked = optional('backfill issues', lambda: backfilled(client), say)
    return list(dict.fromkeys([*recent, *asked]))


def _requests(
    root: Path,
    client: Client,
    repo: str,
    schedule: Schedule,
    now: datetime,
    *,
    say: Callable[[str], None],
    declare: Callable[..., Declared] = declared_request,
) -> list[Candidate]:
    """Every request issue as a job: its producer and sha from the body, its need-set as that sha declares it.

    A request whose producer is undeclared is still listed (part ``''``): the claim pass refuses it by name.
    One naming no full sha is work at no commit: it is SKIPPED and said, one line naming the issue.
    """
    issues = labeled_issues(client, schedule.request_label)
    return request_candidates(root, issues, repo, now, late=NO_ROOM, say=say, declare=declare)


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
) -> tuple[Candidate, ...]:
    """Every candidate, ONE per ref and part: the ref's newest sha (coalesced). Fetches nothing.

    *parts* names the parts a sha needs (:func:`dev_lab.dev.platformparts.derived` over its statuses).
    *waived* names, for a PR head sha, the scarce parts its diff does not reach
    (:func:`dev_lab.dev.forgescarce.unreached`): never a candidate. Every OTHER scarce part of a PR head is
    reached, so it is offered whatever its part's ref filter says.

    The integration branch, every open PR into it (labels from the PR), every branch ``classes_by_ref``
    classes, and every request issue -- each kept only where its part's ref filter admits its ref
    (:func:`dev_lab.dev.partrefs.part_refs`, the exclusion said through *say*) -- PRs and requests
    :func:`optional`, a failure said through *say*. *prefetch* is handed every served sha before *parts* asks of
    any one: the reads it may make concurrently (:meth:`~dev_lab.dev.forgesettled.SettledHistories.prefetch`).
    *declare* reads a request's declaration (:func:`~dev_lab.dev.forgerequest.declared_request`); a reader that
    asks it again of the same request passes one that answers once (:func:`dev_lab.dev.forgequeue.forge_queue`).
    A PR's origin is its author; any other head's is the
    login the forge resolves for its commit (:func:`~dev_lab.dev.forgeorigin.head_login`), ``''`` when none.

    On Gitea a commit tracking a Cargo workspace also needs :data:`~dev_lab.dev.cargostep.PART` (:func:`_with_cargo`):
    no Actions job derives it there (user ruling 2026-11-27).

    A repo whose serving checkout has ``tests`` bound to another kind than ``hpc`` (:mod:`dev_lab.dev.roles`)
    has NO candidate: that executor posts its parts, and no HPC host is ever offered one (D70-D72).
    """
    if (tests := roles_at(root).kind(TESTS)) != HPC:
        say(f'[serve] the family binds {repo} tests to "{tests}": its parts are never offered here')
        return ()
    found, reached = [], set()
    served = _part_refs(root, client, schedule, policy, say=say)
    prefetch(sha for _, sha, *_ in served)
    trains = train_refs(root)
    for ref, sha, kind, labels, number, pr_author in served:
        if not number and _is_train(ref, trains):  # a PR-less train needs its cargo part alone
            needed = [cargostep.PART] if cargostep.workspaces_at(root, sha) else []
        else:
            needed = _with_cargo(root, client, sha, parts(sha))
        if kind == PR:
            skipped = waived(sha)
            needed = [part for part in needed if part not in skipped]
            scarce = scarce_parts({row_part(row) for row in needed}, _scarce(root, sha))  # a row names its part
            reached |= {(ref, sha, row) for row in needed if row_part(row) in scarce}
        by = (pr_author or head_login(client, sha)) if needed else ''
        found += [
            Candidate(
                repo,
                ref,
                sha,
                platform,
                kind,
                _when(root, sha, now),
                scope_of(kind, labels),
                labels=labels,
                number=number,
                origin=by,
                origin_host=origin_host_of(root, sha) if by else '',
                session=ref,
            )
            for platform in needed
        ]
    found += optional(
        'request issues', lambda: _requests(root, client, repo, schedule, now, say=say, declare=declare), say
    )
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
        return frozenset(vocabulary_at(root, sha).scarce)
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
