"""PARTS -- one commit's result COMPOSED of a part per NEED-SET, held on the FORGE.

A part is named for the resources its tests need (:mod:`lab_commons.hpc.needsets`): ``tests/base`` for the
tests needing no declared resource, ``tests/jmag``, ``tests/femm+windows``... PARTS ARE DERIVED, never
declared: every collected id belongs to exactly ONE part, its need-set, read off the markers it carries
against the commit's ``[tool.lab_commons.tests] resources``. A part's selection is therefore a pure
function of the commit's declaration and its collected ids; no part reads another part, so every part can
start at any time and in parallel. Each part says what it HANDS to other parts.

A PART IS A COMMIT STATUS (forge plan, user ruling 2026-10-09): context :func:`part_context`
(``tests/<part>``), state ``success`` (PASS) or ``failure`` (FAIL), and a description every
workstation can read without the record -- :meth:`Part.description`::

    scope=full ran=1234 hands=femm+windows:12,jmag:3 env=0123abcd policy=89abcdef kept=0123456789ab:900

``env`` and ``policy`` name WHICH fact it is (contract 1, test identity): the run's env key
(:func:`dev_lab.dev.verdictenv.verdict_env`) and the policy it was judged by
(:func:`dev_lab.dev.verdictenv.verdict_policy`), each cut to
:data:`~dev_lab.dev.verdictenv.POLICY_CHARS` hex digits. A forge keeps only the latest status per context, so
:func:`parts_of` reads a commit's HISTORY: two posts of one part under another env or policy are two facts and
neither overwrites the other. A part carried or cited keeps its SOURCE run's env and policy.

``kept`` (absent when none) counts, per sha12 they RAN at, the outcomes this part CARRIED from an earlier
run of the same part because no changed path reaches them (:mod:`dev_lab.dev.forgecarry`); they are
judged like any outcome and never counted in ``ran``.

``hands`` is, per OTHER part, how many collected ids belong to it. That is how a commit's parts are
DISCOVERED (:func:`derived`): ``base`` is always wanted, and so is every part a posted part hands to. A
part CARRIED to a reach-equivalent descendant (:mod:`dev_lab.dev.forgecarry`) ends ``carried from
<sha12>: docs-only`` and is a part like any other: the sha it was judged at is named,
never hidden. So is a part CITED from a stored record of the SAME tree (:mod:`dev_lab.dev.verdictstore`): it
ends ``cited from <sha12>: same tree``, nothing ran for it, and its ``target_url`` is that record.
The full per-id outcome stays in the run record, attached on the forge and linked as the
status's ``target_url`` (:mod:`dev_lab.dev.forgerecords`). A ``pending`` status in the same context
is a CLAIM on the part (:mod:`dev_lab.dev.forgetick`), not a part.

* A part comes from a RUN record (``run-<sha>-<part>-<req>.json.gz``; its ``platform`` key holds the
  part's name): ``python -m lab_commons.hpc run gather`` writes it, and ``python -m
  dev_lab.dev.platformparts post <record>`` queues its status and the record
  (:mod:`dev_lab.dev.forgeoutbox`) -- posted once the commit is on origin. :func:`part_of` derives
  the part STRICTLY, as :func:`lab_commons.hpc.testcells.conclude` over the record's test cells: PASS only
  when every covered cell is DECIDED and meets its expectation, FAIL on any decided miss. An INCONCLUSIVE
  record -- a RETRYABLE cell (never reported, lost, killed) and no miss, or a flaky id -- is REFUSED, never
  posted: measured 2026-10-09 a record of 50349 ids lost to a build that never produced a venv was written
  as a FAIL. Nothing covered is refused, and so is a record handing off an id of its own part.
* Any other producer (a consumer's door, run as the declared ``produce``) calls :func:`select` with a
  collector over its own checkout, runs the ids of its part and writes a record of the same shape.

COMPOSITION (:func:`compose`). The latest part per need-set for the commit -- under a *policy*, the latest fact
of that policy, and a FAIL of it in any env outranks a PASS in another. ``base`` must have a part,
and so must every part some part hands ids to; any FAIL part makes it FAIL. "Every derived part green"
is therefore what a PASS means. ``integrate promote`` also requires every part the commit DECLARES required::

    [tool.dev_lab.parts]
    required = ["base", "jmag"]            # optional: parts promotion requires even if none was ever posted

and every part of the commit's own policy, with an env named (:func:`standing`).

HOW A PART IS PRODUCED IS DECLARED ONCE, in the consuming repo's pyproject. A LOCAL part is the ONE
declared argv (:func:`producer_argv`, read at the claimed commit, ``{part}`` filled) run by the own venv
interpreter of a tree the producer builds at that commit, cwd = that tree (:mod:`dev_lab.dev.shatree`);
a CLUSTER part is a run advanced one step per ``forge serve`` tick on the cluster's login node
(:mod:`dev_lab.dev.forgerun`), from :func:`cluster_part`::

    [tool.lab_commons.hpc]                 # a part produced on the cluster; its venv's sync is derived from
                                           # [tool.dev_lab.dep] for the part's need-set (lab_commons.extras)
    needs = ["cargo", "cc"]                # optional: login-node commands beyond git and uv
    collect = "tests"                      # optional: pytest arguments selecting the tests

    [tool.dev_lab.parts]
    output = "output/logs"                 # base of the dated run-record directory (datedlog)

    [tool.lab_commons.tests]
    resources = ["femm", "jmag"]           # the markers naming a resource (lab_commons.hpc.needsets)
    produce = ["-m", "dev_lab.dev.verify", "--part", "{part}"]   # a local part: argv after the interpreter

    [tool.dev_lab.parts.refs.heavy]        # optional: the refs (fnmatch) a part NEEDING heavy is produced for
    full = ["integrate/main", "main"]          # absent = every ref the serving mode serves

A ref filter is keyed by a RESOURCE and binds every part whose need-set holds it (``heavy`` binds
``femm+heavy`` too); a part under several is served only where each admits the ref (user ruling 2026-11-07).
It is what keeps HEAVY work off development branches (user ruling 2026-10-13): the scheduler
(:func:`dev_lab.dev.forgeschedule.candidates`) never offers a ref the part's filter excludes, and
says so. It is read from the SERVING checkout, so a branch cannot widen the filter that judges it.

The repo url is origin's, spelled https. A missing declaration is refused naming the key to add --
never a command with a hole in it.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.hpc.builds import RETIRED_INSTALL
from lab_commons.hpc.declared import kit_tables, pyproject_at
from lab_commons.hpc.needsets import BASE, PART_NAME, need_sets, selecting, vocabulary_at
from lab_commons.hpc.records import cells_of, read_record
from lab_commons.hpc.retired import refusal
from lab_commons.hpc.testcells import conclude
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev.datedlog import dated_log
from dev_lab.dev.family import declared_in
from dev_lab.dev.forge import forge_from_remote
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, HOLD_CONTEXT, NOT_PARTS, REVIEW_CONTEXT
from dev_lab.dev.forgeoutbox import Post, PostFailed, enqueue, flush, run_attempt
from dev_lab.dev.partenvironment import elided, fault
from dev_lab.dev.partfacts import Part, facts_of, failing_of, latest, parsed, quoted
from dev_lab.dev.partrows import is_row, needs_of_row, row_part
from dev_lab.dev.producer import AUTHORS_RED, Owner, unreachable, whose
from dev_lab.dev.verdictenv import POLICY_CHARS, verdict_policy_at

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_lab.dev.forgestatus import CommitStatus

__all__ = [
    'BASE',
    'CONTEXT_PREFIX',
    'HOLD_CONTEXT',
    'PART_FIELD',
    'REVIEW_CONTEXT',
    'UNCLAIMED',
    'ClusterPart',
    'Composition',
    'Part',
    'PartRefusal',
    'Standing',
    'UndeclaredPart',
    'cluster_part',
    'compose',
    'declared_strings',
    'declared_tables',
    'derived',
    'facts_of',
    'main',
    'origin_url',
    'part_context',
    'part_of',
    'parts_of',
    'producer_argv',
    'required_at',
    'run_tag',
    'select',
    'split',
    'standing',
]

#: The placeholder the declared producer carries; the claimed part's name replaces it.
PART_FIELD: Final = '{part}'

#: How many hex digits of the sha a run's log prefix shows (:func:`run_tag`).
_TAG_SHA: Final = 8

#: The remedy a missing part names: a host whose resources admit it claims it and runs :func:`producer_argv`.
_PRODUCE: Final = 'a `dev_lab.dev.forge serve` host having every resource it needs claims and produces it'

#: An example of the one declared producer.
_PRODUCE_EXAMPLE: Final = '["-m", "dev_lab.dev.verify", "--part", "{part}"]'

#: Where the run records a cluster part gathers land, under the declared dated base.
_RECORD_KIND: Final = 'parts'


class PartRefusal(ValueError):
    """A part that cannot be posted -- posting it would claim a run nobody made."""


class UndeclaredPart(ValueError):
    """The repo does not declare how to produce a part; the message names the pyproject key to add."""


def part_context(part: str) -> str:
    """``tests/<part>`` -- the one status context a part (and a claim on it) uses."""
    return f'{CONTEXT_PREFIX}{part}'


def run_tag(part: str, sha: str) -> str:
    """``[<part>@<sha8>]`` -- the one prefix a run's log lines carry, so two runs of one part read apart."""
    return f'[{part}@{sha[:_TAG_SHA]}]'


def _text(table: Mapping[str, Any], name: str, key: str, example: str, *, required: bool) -> str:
    value = table.get(key, None if required else '')
    if not isinstance(value, str) or (required and not value):
        msg = f'pyproject.toml must declare [{name}] {key} as a non-empty string, e.g. {key} = {example}'
        raise UndeclaredPart(msg)
    return value


def declared_strings(value: object, name: str, key: str, example: str, *, required: bool) -> list[str]:
    """*value* as the non-empty array of strings ``[name] key`` must declare; ``[]`` when absent and optional."""
    if value is None and not required:
        return []
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item for item in value):
        msg = f'pyproject.toml must declare [{name}] {key} as a non-empty array of strings, e.g. {key} = {example}'
        raise UndeclaredPart(msg)
    return list(value)


def record_directory(root: Path, head: str) -> Path:
    """The dated directory *head*'s run records go to, under ``[tool.dev_lab.parts] output``.

    Every part writes there: the cluster's (:func:`cluster_part`) and a local verify's
    (:func:`dev_lab.dev.localpart.post_part`, a fresh or a cited run alike). *root* is the tree that was
    judged, clean at *head*, so its working tree IS the commit's declaration.

    Raises:
        UndeclaredPart: the output is not declared; the message names the key.

    """
    return _records(root, head, declared_tables(root, name='parts'))


def _records(root: Path, head: str, parts: Mapping[str, Any]) -> Path:
    output = _text(parts, 'tool.dev_lab.parts', 'output', '"output/logs"', required=True)
    return dated_log(root, head, base=output, kind=_RECORD_KIND)


def producer_argv(root: Path, part: str, *, sha: str) -> list[str]:
    """The ONE declared producer's argv for *part*, as commit *sha* declares it, ``{part}`` filled.

    It is what follows the interpreter: the producer runs it with the own venv interpreter of the tree it
    built at *sha* (:mod:`dev_lab.dev.shatree`), so neither half depends on where the serving checkout is.

    Raises:
        UndeclaredPart: the producer is absent, malformed or never told its part; the message names the key.

    """
    needs_of_row(part)  # a name that is no need-set is refused by name
    declared = declared_tables(root, sha).get('tests', {}).get('produce')
    produce = declared_strings(declared, 'tool.lab_commons.tests', 'produce', _PRODUCE_EXAMPLE, required=True)
    if not any(PART_FIELD in item for item in produce):
        msg = f'[tool.lab_commons.tests] produce must carry {PART_FIELD} so the producer is told its part: '
        raise UndeclaredPart(msg + _PRODUCE_EXAMPLE)
    return [item.replace(PART_FIELD, part) for item in produce]


def declared_tables(root: Path, sha: str | None = None, name: str = '') -> dict[str, Any]:
    """The kit's tables at commit *sha* (else *root*'s working tree); ``[tool.dev_lab.<name>]`` when named."""
    text = pyproject_at(root, sha) if sha else (root / 'pyproject.toml').read_text(encoding='utf-8')
    return declared_in(text, name) if name else kit_tables(text)


def origin_url(root: Path) -> str:
    """*root*'s ``origin``, spelled https -- the read-only remote a cluster fetches a commit from."""
    forge = forge_from_remote(root)
    return f'https://{forge.host}/{forge.owner}/{forge.repo}.git'


@dataclass(frozen=True)
class ClusterPart:
    """What a cluster run of one commit needs from the checkout: where to fetch, what to collect, where records go."""

    repo_url: str
    collect: str
    output: Path
    outputs: tuple[str, ...] = ()  # declared outputs to pack and store (dev_lab.dev.artifacts); none by default


def cluster_part(root: Path, head: str) -> ClusterPart:
    """A cluster (scope full) part of commit *head*, filled from the declarations alone.

    The build (its derived sync, needs) is NOT here: ``hpc`` reads it from the commit itself at *head*.

    Raises:
        UndeclaredPart: a declaration it needs is absent or malformed; the message names the key.

    """
    tables, name = declared_tables(root, head), 'tool.lab_commons.hpc'
    if 'hpc' not in tables:
        msg = f'{head[:12]} declares no [{name}] table: a cluster part needs it (its venv: [tool.dev_lab.dep])'
        raise UndeclaredPart(msg)
    if 'install' in (hpc := tables['hpc']):
        raise UndeclaredPart(RETIRED_INSTALL)
    collect = _text(hpc, name, 'collect', '"tests"', required=False)
    outputs = declared_strings(hpc.get('outputs'), name, 'outputs', '["output/fields/*.h5"]', required=False)
    return ClusterPart(
        repo_url=origin_url(root),
        collect=collect,
        output=_records(root, head, declared_tables(root, head, 'parts')),
        outputs=tuple(outputs),
    )


def part_of(record: Mapping[str, Any]) -> Part:
    """The part a run record proves, by the strict rule in the module docstring.

    Each refusal LEADS WITH ITS CAUSE, the record's part and short sha after: a forge status keeps ~139 characters
    behind its own prefix, and three releases of 2026-12-19 were cut before saying why.

    The part, scope, env key and policy are the record's own -- read, never re-declared. Its ``handed`` maps every id it
    did not cover to the part that id belongs to.
    """
    platform, scope, sha = str(record['platform']), str(record['scope']), str(record['sha'])
    covered = cells_of(dict(record))
    if not covered:
        msg = f'covers no test: the {platform} record of {sha[:12]} -- an empty part is not a pass'
        raise PartRefusal(msg)
    if why := fault(record):
        raise PartRefusal(why)  # the host's, released class=environment (forgerunpost)
    flaky = sorted(record.get('flaky', ()))
    result = conclude(covered.values(), flaky)
    if result is Conclusion.INCONCLUSIVE:
        unanswered = sorted(node for node, one in covered.items() if one.met is None)
        msg = (
            f'INCONCLUSIVE: {len(unanswered)} of {len(covered)} covered test(s) gave no answer ({elided(unanswered)}) '
            f'in the {platform} record of {sha[:12]}'
            + (f' and {len(flaky)} were decided both ways ({elided(flaky)})' if flaky else '')
            + ' -- gather again or re-submit; it is not posted, so no admission can cite it'
        )
        raise PartRefusal(msg)
    handed = {node: str(owner) for node, owner in record['handed'].items()}
    disowned = sorted(node for node, owner in handed.items() if owner == row_part(platform))
    if disowned:
        msg = f'hands off {len(disowned)} test(s) of its own part: {elided(disowned)} ({platform} record {sha[:12]})'
        raise PartRefusal(msg)
    unowned = sorted(node for node, owner in handed.items() if not PART_NAME.match(owner))
    if unowned:
        msg = f'hands {len(unowned)} test(s) to no part: {elided(unowned)} (the {platform} record of {sha[:12]})'
        raise PartRefusal(msg)
    kept = dict(Counter(origin[:12] for node, origin in record.get('carried', {}).items() if node in covered))
    return Part(
        platform=platform, scope=scope, result=result,
        ran=len(covered) - sum(kept.values()), hands=dict(Counter(handed.values())), kept=kept,
        **failing_of(covered),
        env=str(record.get('env', ''))[:POLICY_CHARS],
        policy=str(record.get('policy', ''))[:POLICY_CHARS],
        base=str(record.get('base', ''))[:12],
        awaiting=len(record.get('awaiting', {})),
    )  # fmt: skip


def parts_of(statuses: Sequence[CommitStatus], *, policy: str | None = None) -> tuple[dict[str, Part], tuple[str, ...]]:
    """``(parts by name, problems)`` from a commit's statuses -- its latest per context, or its whole history.

    A ``tests/<part>`` context whose LATEST status is not a settled part -- a claim still ``pending``, an
    ``error``, or a description this module did not write -- is a problem naming itself. Each part is its
    latest fact; under a *policy*, its latest fact of that policy, a FAIL of it in any env outranking a PASS.
    An ``error`` problem names its owner (:func:`~dev_lab.dev.producer.whose`): only ``class=code`` is its author's.
    """
    problems = [
        f'{status.context} is {status.state} ({quoted(status.description)}) -- not a settled part'
        + whose(status.state, status.description)
        for status in latest(statuses)
        if status.context.startswith(CONTEXT_PREFIX) and status.context not in NOT_PARTS and parsed(status) is None
    ]
    parts: dict[str, Part] = {}
    for part in facts_of(statuses).values():
        if policy is not None and part.policy != policy[:POLICY_CHARS]:
            continue
        held = parts.get(part.platform)
        if policy is None or held is None or held.result is not Conclusion.FAIL:
            parts[part.platform] = part
    return dict(sorted(parts.items())), tuple(problems)


def derived(statuses: Sequence[CommitStatus]) -> tuple[str, ...]:
    """The parts a commit is known to need, sorted: :data:`BASE`, every posted part, and every part one hands to."""
    parts, _ = parts_of(statuses)
    return tuple(sorted({BASE, *parts, *(name for part in parts.values() for name in part.hands)}))


def split(owners: Mapping[str, str], part: str) -> tuple[list[str], dict[str, str]]:
    """``(the ids of *part*, every other id with the part it belongs to)`` from *owners* (id -> part)."""
    mine = [node for node, owner in owners.items() if owner == part]
    handed = {node: owner for node, owner in owners.items() if owner != part}
    return mine, handed


def select(
    root: Path, sha: str, part: str, *, collect: Callable[[str], Sequence[str]]
) -> tuple[list[str], dict[str, str]]:
    """:func:`split` of what *collect* yields, by the vocabulary commit *sha* of *root* declares.

    *collect* takes a pytest marker expression (``''`` for none) and returns the node ids it collects
    in the consumer's checkout: once for everything, once per declared resource.
    """
    from dev_lab.dev.famtests.alwayson import resource_nodes  # noqa: PLC0415 -- pulls pytest; only a split collects

    vocabulary = vocabulary_at(root, sha)
    selecting(vocabulary, part)  # a part that is no need-set over the vocabulary is refused by name
    ids = list(collect(''))
    carrying = {name: set(resource_nodes(root, collect(name))) for name in vocabulary.resources}
    return split(need_sets(ids, carrying), part)


@dataclass(frozen=True)
class Composition:
    """The composed answer: the parts it rests on, PASS/FAIL, and why it cannot be cited (empty when it can)."""

    parts: tuple[Part, ...]
    result: Conclusion
    problems: tuple[str, ...]


def compose(parts: Mapping[str, Part], *, head: str, waived: frozenset[str] = frozenset()) -> Composition:
    """Compose *parts* by the rule in the module docstring; a *waived* part is neither read nor required."""
    ordered = tuple(parts[name] for name in sorted(parts) if name not in waived)
    result = Conclusion.FAIL if any(part.result is not Conclusion.PASS for part in ordered) else Conclusion.PASS
    problems: list[str] = []
    if BASE not in parts and BASE not in waived:
        problems.append(f'no {part_context(BASE)} part is posted for {head}; {_PRODUCE}')
    for name in sorted({name for part in ordered for name in part.hands}):
        handing = {part.platform: part.hands[name] for part in ordered if part.hands.get(name)}
        if handing and name not in parts and name not in waived:
            by = ', '.join(f'{owner} hands {count}' for owner, count in sorted(handing.items()))
            problems.append(f'missing the {name} part ({by}); {_PRODUCE}')
    return Composition(parts=ordered, result=result, problems=tuple(problems))


def required_at(root: Path, sha: str) -> frozenset[str]:
    """The parts commit *sha* of *root* declares required: :data:`BASE` and ``[tool.dev_lab.parts] required``.

    Raises:
        UndeclaredPart: ``required`` is not an array of part names; the message names the key.

    """
    value = declared_tables(root, sha, 'parts').get('required')
    names = declared_strings(value, 'tool.dev_lab.parts', 'required', '["base", "jmag"]', required=False)
    if bad := sorted(name for name in names if not is_row(name)):
        msg = f'[tool.dev_lab.parts] required names no part: {", ".join(bad)}'
        raise UndeclaredPart(msg)
    return frozenset({BASE, *names})


#: The reading of a commit with NO ``tests/<part>`` status at all: no producer has claimed it. Distinct from
#: INCONCLUSIVE, which says a producer posted something that does not settle (a claim, an ``error``, a part missing).
UNCLAIMED: Final = 'UNCLAIMED'


@dataclass(frozen=True)
class Standing:
    """A commit's result as its parts on the forge say it: PASS, FAIL, or INCONCLUSIVE while unsettled.

    THE ONE READING of a commit's parts, shared by push admission and the integrator's queue: a FAIL
    part, or an ``error`` naming ``class=code`` (the commit's own defect), is ``FAIL`` whatever else is missing;
    an ``error`` of another owner is not the author's (:func:`~dev_lab.dev.producer.whose`). Else any problem (a part
    missing, unsettled, or of the wrong scope) leaves it INCONCLUSIVE -- never PASS; else PASS.
    """

    result: Conclusion
    parts: tuple[Part, ...]
    problems: tuple[str, ...]
    #: The state to SAY: :data:`UNCLAIMED` when nothing is posted, else the result's name.
    reading: str

    def cited(self) -> str:
        """The parts it rests on, one ``part=RESULT/scope ran=N`` each."""
        return ', '.join(f'{part.platform}={part.result.name}/{part.scope} ran={part.ran}' for part in self.parts)


def standing(
    statuses: Sequence[CommitStatus],
    *,
    head: str,
    scope: str | None = None,
    waived: frozenset[str] = frozenset(),
    required: frozenset[str] = frozenset(),
    policy: str | None = None,
    door: Callable[[str], str] = lambda _name: _PRODUCE,
) -> Standing:
    """The :class:`Standing` of commit *head* from its statuses; *scope* requires every part at it.

    A *waived* part -- a scarce part a PR's diff does not reach (:mod:`dev_lab.dev.forgescarce`) -- is neither
    read nor required, and an unsettled status of it is no problem. Every *required* part (the commit's
    declaration, :func:`required_at`) must stand whether or not anything posted or handed to it. Under a
    *policy* only facts of that policy are read (:func:`parts_of`), and each must name the env it ran in. A missing
    required part names *door* of its name (its producer's remedy, :func:`dev_lab.dev.partdoor.door`), else a serve
    host's claim.
    """
    parts, unsettled = parts_of(statuses, policy=policy)
    unsettled = tuple(one for one in unsettled if not any(one.startswith(part_context(n) + ' ') for n in waived))
    composed = compose(parts, head=head, waived=waived)
    problems = [*unsettled, *composed.problems]
    of = f' of policy {policy[:POLICY_CHARS]}' if policy is not None else ''
    problems += [
        f'missing the required {n} part{of} (declared in [tool.dev_lab.parts] required); {door(n)}'
        for n in sorted(required - set(parts))
    ]
    if policy is not None:
        problems += [
            f'{part.platform} names no env: a part of policy {policy[:POLICY_CHARS]} must say which env judged it'
            for part in composed.parts
            if not part.env
        ]
    if scope is not None:
        problems += [
            f'{part.platform} is {part.result.name} of scope {part.scope}; only a PASS of scope {scope} counts here'
            for part in composed.parts
            if part.result is not Conclusion.PASS or part.scope != scope
        ]
    refused = any(one.endswith(AUTHORS_RED) for one in unsettled)  # the commit's own defect, though no part
    failed = refused or any(part.result is Conclusion.FAIL for part in composed.parts)
    result = _settled(failed=failed, problems=problems)
    reading = UNCLAIMED if result is Conclusion.INCONCLUSIVE and not (parts or unsettled) else result.name
    return Standing(result=result, parts=composed.parts, problems=tuple(problems), reading=reading)


def _settled(*, failed: bool, problems: Sequence[str]) -> Conclusion:
    if failed:
        return Conclusion.FAIL
    return Conclusion.INCONCLUSIVE if problems else Conclusion.PASS


def post(root: Path, path: Path, onto: str = '', *, base: str = '') -> str:
    """Queue the part *path*'s record proves, with the record attached, and flush; returns the lines.

    *onto* names a reach-equivalent descendant (:mod:`dev_lab.dev.forgecarry`): the same part is
    posted THERE instead, naming the record's sha it was judged at. *base* names the PASS an INCREMENTAL
    integration run extends (:mod:`dev_lab.dev.increment`) when its record does not say it.
    """
    record = read_record(path)
    part = part_of(record)
    part = dataclasses.replace(part, base=base[:12]) if base else part
    if not part.policy:  # a record its producer did not stamp: the policy the judged commit declares
        part = dataclasses.replace(part, policy=verdict_policy_at(root, str(record['sha'])))
    part = dataclasses.replace(part, carried=str(record['sha'])[:12]) if onto else part
    sha = onto or str(record['sha'])
    held = Post(sha, part_context(part.platform), part.state, part.description(), attempt=run_attempt())
    enqueue(root, held, record=path)
    lines = flush(root)
    return '\n'.join([f'[platformparts] {part.platform} part {part.result.name}: {part.description()}', *lines])


def main(argv: Sequence[str] | None = None) -> int:
    """``post <run-record>``: queue and post the part a run record proves."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.platformparts', description=__doc__.splitlines()[0])
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and (refused := refusal('platformparts', argv[0])):
        parser.error(refused)
    verbs = parser.add_subparsers(dest='verb', required=True)
    posting = verbs.add_parser('post', help='post a run record as its part')
    posting.add_argument('record', type=Path, help='the run record `python -m lab_commons.hpc run gather -o` wrote')
    posting.add_argument('--root', type=Path, default=Path.cwd(), help='the checkout whose origin receives the part')
    args = parser.parse_args(argv)
    try:
        emit(post(args.root, args.record))
    except PostFailed as why:
        emit(f'[platformparts] unreachable: {why}', err=True)
        return unreachable(str(why), Owner.STATUS_PUBLISHING)
    except PartRefusal as why:
        emit(f'[platformparts] refused: {why}', err=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
