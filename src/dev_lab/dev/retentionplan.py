"""WHAT RETENTION DELETES -- the policy, the one definition of IN FLIGHT, and the plan built from them.

A FILE IS AN HPC RESOURCE (user ruling 2026-10-15: control the NUMBER of files intermediate artifacts make).
Measured 2026-10-15 on the cluster accounts the forge serves (GPFS file quota 2 M or 4 M each):
``trees`` held 0.85-2.05 M files per account (40-81 per-sha trees, ~22 k files each) and ``envs``
0.54-1.32 M; everything else under 60 k. Trees and envs are the whole problem, so the rules for them are
derived from what each is FOR, not from what happens to name it:

* A TREE is the workdir of a run's jobs and the place its streams land until :func:`gather_run
  <lab_commons.hpc.gather.gather_run>` folds them into the record. Of its ~22 k files only the streams of the
  round in flight (``.lab-ci/<tag>.jsonl``, one file) are read after its jobs end: the carry takes a SUPERSEDED
  run's finished shards from them (:func:`lab_commons.hpc.records.held_cells`). So a tree is kept exactly
  while its sha is IN FLIGHT, by any repo's run -- ``tree-not-in-flight`` otherwise, once its parts finished --
  or, when a recorded part of it concluded FAIL, for ``failed_keep`` (ruled 30 days) to diagnose, its state with
  it (:mod:`dev_lab.dev.retentionfailed`). A file is the binding resource, so within that window only the newest
  ``runs_keep`` failed runs of each part keep a live tree; an older one is PACKED into one ``runs/<sha>/tree.tar``
  (``tree-packed``, never while in flight) and the tar goes with the window (``tree-not-in-flight``); a tree holds
  only a commit the cache keeps, so no reclaim loses work. Before an unrecorded run's tree goes its round's stream is
  KEPT as one file beside its state (:func:`lab_commons.hpc.records.stream_sources`). A run kept in the retired
  many-file shape (``runs/<sha>/streams/<tag>.txt``) is upgraded into that one file, ``streams-upgraded``.
  A re-run of the sha re-adds the tree from the bare cache (its env lives apart, keyed). Keeping the newest
  tree per branch would save one checkout at the price of ~22 k files; it does not.
* An ENV (``envs/<key>``), a NATIVE build and its ``cache/cargo/<key>`` are kept for exactly two reasons: it is
  the CURRENT build of a served repo -- the key the next tick builds, :func:`dev_lab.dev.forgedemand.seat_builds`
  of the served checkout's ``HEAD`` (*current*) -- or a run PROVEN in flight names it (a live run file, a queued or
  running job). ``env-unreferenced``/``native-unreferenced``/``cargo-unreferenced`` otherwise, once older than
  ``min_age`` (a prep building one now). Merely ACTIVE within ``min_age`` is no reference, nor is a repo's newest
  recorded run: measured 2026-12-01 on a verification account, 40 runs a failing tick re-touched each kept its env,
  eleven ~42 k-file envs where one per served repo is current. A proven sha whose builds cannot be read (a
  job-file job in a tree no run state names reads its env from the ``.lab-ci/env.sh`` it sources; an unreadable
  ``env.sh``, an unreadable queue, a served checkout whose current key cannot be computed) makes these rules decide
  nothing: an unprovable reference is a reference. So does a run STATE naming no builds while its run file is live
  or a job of it is queued: its prep has not named them yet, and envs are KEYED and REUSED, so the env it runs on
  may be days old (measured 2026-12-01 20:22Z: deleted under every in-flight prep, each head released
  ``no part log=<root>/envs/<key>.log class=environment``).
  uv HARDLINKS each env's files to ``UV_CACHE_DIR`` (``UV_LINK_MODE=hardlink``,
  :mod:`lab_commons.hpc.shell`), so an env's own inodes are its directories and the files uv writes; the
  rest go only once ``uv cache prune`` drops the cache entry too.

* An ARTIFACT (``artifacts/<sha>.<suffix>``, :mod:`lab_commons.hpc.artifact`) is the one file a job at a
  commit runs from. It is kept while its sha is in flight -- a queued or running job submits from
  ``jobs/<sha>/<run>`` -- and the newest artifact is kept besides, as the next job most likely runs the same
  commit; ``artifact-not-live`` otherwise. An unreadable queue keeps every artifact. A JOB DIRECTORY
  (``jobs/<sha>``) goes once its sha is not in flight and it is older than ``min_age``, ``job-not-in-flight``;
  an unreadable queue keeps every one.

IN FLIGHT IS ONE FUNCTION, :func:`in_flight`, and every rule that keeps something for being in flight
reads it: a sha a live run file names (``forge-runs/``), a sha a queued or running Slurm job of this
account works under (``squeue --me -o %Z`` at or under ``runs/<sha>/tree`` or ``jobs/<sha>``,
:mod:`dev_lab.dev.retentionqueue`), or a sha ACTIVE within ``min_age`` -- its run state, its tree, its artifact,
or a stream directory under ``.lab-ci`` touched (being built, or a round ended and not yet gathered). An unreadable
queue (``None``) keeps every tree but a FINISHED run's (every part recorded: no job of it is left to work there),
and says so in :attr:`Plan.notes` (measured 2026-11-30: a verification account's dry run, its kit retention
started outside the account's declared setup, selected no tree of 965,753 files under ``runs``). NOT "no record
yet": measured 2026-10-15 on the served accounts, 9 run states in 10 had no record -- runs SUPERSEDED by a
newer commit or released, which nobody will ever gather --
and that clause kept 79 trees of 81 and every env.

THE COLLECT CACHE (``collect/``, :mod:`lab_commons.hpc.collect`) is one ``<key>.json`` per collection key,
and the key moves with every build key, so an old key is never read again. Its budget is ``collect_files``:
the newest that many key files stay; anything else there -- an older key, a dead writer's ``.tmp``, a
directory of the retired one-file-per-test layout (~0.75-1 M files per account, measured 2026-10-16) --
goes as ``collect-over-budget`` once older than ``min_age``.

THE OTHER RULES. ``run-not-a-carry-source``: a recorded run of THIS serve's repo no origin branch tip
carries from (:func:`carry_sources`, the carry's own selection) -- its state goes; the kept sources are
the :attr:`Plan.harder` runs, removed oldest first only under quota pressure. ``run-abandoned``: no record,
not in flight, untouched ``abandon`` (a state is a few files, and the carry reads it).
``pack-not-in-flight``, ``slurm-out-finished``, ``log-over-size`` (rotated), and on a workstation
``forge-tree-stale``: a ``.claude/worktrees/forge-*``
its producer (:mod:`dev_lab.dev.shatree`) failed to remove -- the same rule, since a producer's tree is
in flight exactly while its producer runs. Each repository has its own ``cache/git/<slug>.git``
(:func:`lab_commons.hpc.shell.cache_dir`), whose worktrees are pruned every pass; a cache is regenerable.

THE UV CACHE IS BOUNDED BY AGE (``uv_cache_age``, :attr:`Plan.every`). ``uv cache prune`` drops only entries no cache
index names, never the wheels of an env since deleted, so the ONE cache grows by every env ever built: measured
2026-12-01, ``cache/uv`` held 308,499 of a verification account's 310,945 cache files (git caches 1,173, cargo 1,106,
packs 60, already bounded by their rules). Every pass the cache is pruned -- and CLEANED whole once its last clean
(``cache/uv.cleaned``) is older than ``uv_cache_age`` -- only under ``$UV_CACHE_DIR.lock`` held EXCLUSIVE WITHOUT
WAITING (:data:`lab_commons.hpc.shell.UV_CACHE_LOCK_FD`): every build holds it shared, so a build in flight skips the
pass and never loses an extraction. An env HARDLINKS its files from the cache, so a clean frees exactly the files no
standing env holds; a rebuild downloads again.

THE LAYOUT IS THE ACCOUNT'S DECLARED ROOT (:mod:`lab_commons.hpc.layout`): ``runs/<sha>`` with its ``tree``,
``envs``, ``native``, ``artifacts``, ``jobs``, ``cache/{git,packs,collect,uv,cargo}`` and ``serve`` (tick logs).

UNIT RESULTS ON THE FORGE (``unit-<unit hash>-<result hash>.*`` beside the run records,
:class:`dev_lab.dev.forgeunit.ForgeResults`) are a content-addressed cache, not evidence: no sha keeps
one, and a pruned result is recomputed on the next miss. ``unit_results`` is their budget -- the newest that
many attachments stay, older ones go (:func:`dev_lab.dev.forgerecords.prune`).

THE POLICY IS DATA: :class:`Policy` holds the kit defaults, the machine file's ``[retention]`` table
overrides any of them, and an unknown or retired key is refused.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shlex
import shutil
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from lab_commons.hpc.layout import ROOT
from lab_commons.hpc.records import stream_sources
from lab_commons.hpc.retired import refuse_retired_keys
from lab_commons.hpc.shell import UV_CACHE_LOCK_FD

from dev_lab.dev import retentionrust as _rust
from dev_lab.dev.familymanifest import family_rows, remote_key
from dev_lab.dev.forgecarry import read_by
from dev_lab.dev.retentionfailed import failed_shas
from dev_lab.dev.retentionqueue import UNREAD_QUEUE
from dev_lab.dev.storage import worktrees_root
from dev_lab.dev.tablequantity import quantity, values

__all__ = [
    'PRODUCERS',
    'Doomed',
    'Plan',
    'Policy',
    'carry_sources',
    'cluster_plan',
    'idle_for',
    'in_flight',
    'load_policy',
    'runs',
    'workstation_plan',
]

_MB: Final = 1024**2
#: A RECORDED run's tree is re-checked at removal over this short window, not ``min_age``: its jobs ended, so only a
#: re-run of the sha starting between the plan and the removal touches it -- the tree then stays.
RECHECK_HOURS: Final = 0.25
_HOUR: Final = 3600.0
_DAY: Final = 86400.0
_GIT: Final = shutil.which('git') or 'git'


#: EVERY DIRECTORY UNDER THE ACCOUNT ROOT (:mod:`lab_commons.hpc.layout`, by name) and what reclaims it: a rule here
#: or the producer that releases its own. ``tests/test_arch_every_account_directory_has_a_retention_row.py`` fails on
#: a layout directory with no row, so nothing a tick writes grows unjudged.
PRODUCERS: Final[Mapping[str, str]] = {
    'RUNS': 'run-abandoned, run-not-a-carry-source, tree-not-in-flight, tree-packed, streams-upgraded, run-emptied',
    'JOBS': 'job-not-in-flight',
    'ENVS': 'env-unreferenced',
    'NATIVE': 'native-unreferenced',
    'ARTIFACTS': 'artifact-not-live',
    'PACKS': 'pack-not-in-flight',
    'COLLECT': 'collect-over-budget',
    'CACHES': 'git worktree prune after a deleting pass; a bare cache per repo, regenerable and bounded by repos',
    'UV_CACHE': 'uv cache prune every pass, cleaned whole past uv_cache_age, under its lock (uv_prune)',
    'SERVE': 'log-over-size (rotated)',
    'BIN': 'the deploy rewrites its tools in place: a fixed set, no growth',
    'LEASES': 'released by its producer (lab_commons.hpc.lease): a record goes with its lease',
}


@dataclass(frozen=True)
class Policy:
    """The kit defaults; the machine file's ``[retention]`` overrides any key (module docstring).

    ``failed_keep`` is how long a FAILED run's tree and state stay after its last touch, to diagnose (ruled 30 days).
    ``min_age``, ``abandon``, ``failed_keep`` and ``slurm_out`` are durations and ``log_max`` a size, each declared
    with its unit
    (``min_age = "6 h"``) and held here in seconds or bytes (:mod:`dev_lab.dev.tablequantity`).
    """

    min_age: float = quantity('duration', 6 * _HOUR, retired=('min_age_hours', 'h'))
    abandon: float = quantity('duration', 7 * _DAY, retired=('abandon_days', 'd'))
    failed_keep: float = quantity('duration', 30 * _DAY)
    log_max: float = quantity('size', 20 * _MB, retired=('log_max_mb', 'MiB'))
    slurm_out: float = quantity('duration', 7 * _DAY, retired=('slurm_out_days', 'd'))
    uv_prune: bool = True
    uv_cache_age: float = quantity('duration', 3 * _DAY)  # the account uv cache is cleaned whole this often
    pressure: float = 0.85  # the WARNING line too (dev_lab.dev.quotawatch): warned and trying harder are one fact
    refuse: float = 0.95  # the refuse-new-work line: no deploy build, tick refresh or claim at or past it
    target: float = 0.70
    collect_files: int = 16
    runs_keep: int = 2  # the newest failed runs per part whose tree stays live; older cited trees are packed
    unit_results: int = 256


def load_policy(table: Mapping[str, Any]) -> Policy:
    """:class:`Policy` with *table* (the ``[retention]`` section) over its defaults; an unknown key raises."""
    refuse_retired_keys('retention', table)
    declared = values(Policy, table, '[retention]')
    known = {field.name for field in dataclasses.fields(Policy)}
    if unknown := sorted(set(declared) - known):
        msg = f'[retention] has no key {", ".join(unknown)}; the keys are {", ".join(sorted(known))}'
        raise ValueError(msg)
    return Policy(**declared)


@dataclass(frozen=True)
class Doomed:
    """One path the policy proved unreferenced, the rule that proved it, and how it goes."""

    path: Path
    rule: str
    rotate: bool = False
    keep: tuple[tuple[Path, Path], ...] = ()  # (round stream, kept file): kept before the path goes
    idle_hours: float | None = None  # re-checked at removal: touched within it, the path is kept (became active)
    if_empty: bool = False  # removed only if empty at removal: a sha's directory once its parts and tree went
    pack: bool = False  # packed into ONE ``<path>.tar`` beside it, then removed: a cited tree costs one file


@dataclass(frozen=True)
class Plan:
    """What goes now, what goes only under quota pressure (oldest first), and the commands after."""

    doomed: tuple[Doomed, ...]
    harder: tuple[Doomed, ...] = ()
    commands: tuple[tuple[str, ...], ...] = ()
    notes: tuple[str, ...] = ()  # why a rule decided less than it could, each naming its cause
    every: tuple[tuple[str, ...], ...] = ()  # run by every pass, deleting or not: the uv cache bound


def _age(path: Path, now: datetime) -> timedelta:
    return now - datetime.fromtimestamp(path.lstat().st_mtime, UTC)


def _entries(directory: Path) -> list[Path]:
    return sorted(directory.iterdir()) if directory.is_dir() else []


def _tree(root: Path, sha: str) -> Path:
    """A sha's test run tree, ``<root>/runs/<sha>/tree`` (:func:`lab_commons.hpc.layout.run_tree`)."""
    return root / 'runs' / sha / 'tree'


def _trees(root: Path) -> list[Path]:
    """Every run tree under *root*; a tree's sha is its parent's name."""
    return [run / 'tree' for run in _entries(root / 'runs') if (run / 'tree').is_dir()]


#: A cited run's tree packed into one file (:class:`Doomed` ``pack``), judged with the tree, not as a part.
PACKED: Final = 'tree.tar'


def _parts(run: Path) -> list[Path]:
    """A sha's run state, ``runs/<sha>/<part>``: all but its tree, live or packed (the tree rule's)."""
    return [p for p in _entries(run) if p.name not in {'tree', PACKED}]


#: Said when the family's repos cannot be read: the retired-repo rule then decides nothing.
NO_FAMILY: Final = (
    'run-repo-retired decided nothing: the machine file holds no [family_repos] table (the family layer hosts-config '
    'renders), so no repo is known retired -- redeploy the account so its machine file carries the family layer'
)


def current_remotes(family: Mapping[str, Any] | None) -> set[str] | None:
    """The remote of every repo *family* (``[family_repos]``) declares and has not ``retired``; ``None`` unread."""
    rows = family_rows({'family_repos': family}) if family else {}
    if not rows:
        return None
    return {remote_key(str(row.get('remote', ''))) for row in rows.values() if not row.get('retired')}


def _newest_per_part(ci: Path, shas: set[str], keep: int) -> set[str]:
    """The newest *keep* of *shas* per part (``runs/<sha>/<part>/state.json`` mtime): their trees stay live."""
    by_part: dict[str, list[tuple[float, str]]] = {}
    for sha in shas:
        for state in (ci / 'runs' / sha).glob('*/state.json'):
            by_part.setdefault(state.parent.name, []).append((state.stat().st_mtime, sha))
    return {sha for runs_of in by_part.values() for _, sha in sorted(runs_of, reverse=True)[:keep]}


def runs(ci: Path) -> list[tuple[Path, dict[str, Any], datetime]]:
    """Every ``runs/<sha>`` with the state of its least finished part and its newest mtime.

    Each part of a sha keeps its own ``runs/<sha>/<part>/state.json``; the sha is unrecorded while ANY part
    is. An unreadable state reads as ``{}`` (unrecorded) at the directory's mtime. The sha's test tree
    (``runs/<sha>/tree``) is no part: a sha holding no part is no run.
    """
    out = []
    for run in _entries(ci / 'runs'):
        if not _parts(run):
            continue
        read: list[tuple[dict[str, Any], datetime]] = []
        for state in sorted(run.glob('*/state.json')):
            try:
                data = json.loads(state.read_text(encoding='utf-8'))
                read.append(
                    (data if isinstance(data, dict) else {}, datetime.fromtimestamp(state.stat().st_mtime, UTC))
                )
            except OSError, ValueError:
                read.append(({}, datetime.fromtimestamp(run.lstat().st_mtime, UTC)))
        if not read:
            read = [({}, datetime.fromtimestamp(run.lstat().st_mtime, UTC))]
        data = min(read, key=lambda one: ('record' in one[0], -one[1].timestamp()))[0]
        out.append((run, data, max(when for _, when in read)))
    return out


def idle_for(tree: Path, now: datetime) -> timedelta:
    """How long since *tree* was last touched: itself, its ``.lab-ci``, or any stream directory in it."""
    lab = tree / '.lab-ci'
    return min(_age(path, now) for path in [tree, *([lab, *_entries(lab)] if lab.is_dir() else [])])


def in_flight(ci: Path, policy: Policy, *, now: datetime, live: Iterable[str], occupied: Iterable[str]) -> set[str]:
    """THE shas in flight (module docstring): live, occupied, or active within ``min_age``.

    A RECORDED run (every part concluded) is in flight only while live or occupied: its jobs ended and its verdict is
    stored, so recent activity in its tree is the job that just finished, not one still to come.
    """
    young = timedelta(seconds=policy.min_age)
    states = runs(ci)
    recorded = {path.name for path, state, _ in states if 'record' in state}
    shas = {path.name for path, _, when in states if now - when < young}
    shas |= {art.name.split('.')[0] for art in _entries(ci / 'artifacts') if _age(art, now) < young}
    shas |= {tree.parent.name for tree in _trees(ci) if idle_for(tree, now) < young}
    return (shas - recorded) | set(live) | set(occupied)


def carry_sources(root: Path, shas: Iterable[str], tips: Iterable[str]) -> set[str]:
    """The runs among *shas* a commit at or on top of any of *tips* would carry from (module docstring).

    A tip's own :func:`~dev_lab.dev.forgecarry.read_by` covers a child's: the child reads the tip's run
    and the tip's nearest, a subset of what the tip reads.
    """
    shas = set(shas)
    return {sha for tip in set(tips) for sha in read_by(root, tip, shas)}


def cluster_plan(
    home: Path,
    policy: Policy,
    *,
    root: Path,
    now: datetime,
    live: Iterable[str],
    repo: str,
    sources: Iterable[str],
    occupied: Iterable[str] | None = (),
    checkouts: Iterable[Path] = (),
    family: Mapping[str, Any] | None = None,
    stale_run_files: Iterable[Path] = (),
    current_builds: Sequence[tuple[str, object]] = (),
    idle: bool = False,
) -> Plan:
    """The plan for one cluster account: its declared *root* by the rules above, then its home's slurm outputs.

    *family* is the family's ``[family_repos]`` (``None``: unread). A run of a repo no current row declares -- absent,
    or its row ``retired`` -- goes whole, cited or not, unless in flight (``run-repo-retired``, user ruling
    2026-12-01: old repos' test data is garbage); its envs then lose their last reference.

    *home* is the login's home (slurm outputs, toolchains, uv's retired default cache); *root* the account layout.

    *occupied* is ``retentionqueue.slurm_occupied``: those trees are in flight; ``None`` (unreadable) keeps every tree.
    *checkouts* are the served checkouts, whose rust toolchain pins are kept (:mod:`.retentionrust`).
    *stale_run_files* are the ``forge-runs/`` files the queue proves dead (``retentionqueue.live_run_files``): each
    goes, ``run-file-stale``; *live* holds only the shas of the live ones.
    *current_builds* is ``(who, builds)`` per served repo: the ``{env, native}`` keys its next tick builds, ``None``
    when they cannot be computed (module docstring).
    *idle* says the queue was read and holds no job of this account: only then does an undeclared toolchain go
    (:mod:`.retentionrust`).
    """
    ci, sources = root, set(sources)
    flying = in_flight(ci, policy, now=now, live=live, occupied=occupied or ())
    failed = failed_shas(ci, timedelta(seconds=policy.failed_keep), now=now)  # cited by its FAIL: its tree stays
    kept = flying | failed
    packed = failed - flying - _newest_per_part(ci, failed, policy.runs_keep)
    current = current_remotes(family)
    retired = {path.name for path, state, _ in runs(ci) if path.name not in flying and current is not None
               and state.get('repo') and remote_key(str(state['repo'])) not in current}  # fmt: skip
    doomed: list[Doomed] = [Doomed(ci / 'runs' / sha, 'run-repo-retired') for sha in sorted(retired)]
    doomed += [Doomed(path, 'run-file-stale') for path in stale_run_files]
    states = [one for one in runs(ci) if one[0].name not in retired]
    kept |= retired  # gone whole above: no rule below judges a part of it
    packed -= retired
    harder: list[tuple[datetime, str]] = []
    for path, state, when in states:
        sha = path.name
        if sha in kept:
            continue
        if 'record' not in state:
            if now - when >= timedelta(seconds=policy.abandon):
                doomed += [Doomed(part, 'run-abandoned') for part in _parts(path)]
        elif state.get('repo') != repo:
            continue  # another repo's serve judges its own runs
        elif sha in sources:
            harder.append((when, sha))
        else:
            doomed += [Doomed(part, 'run-not-a-carry-source') for part in _parts(path)]
    unrecorded = {path.name: state for path, state, _ in states if 'record' not in state}
    # a recorded run's parts all ended, so no job of it works in its tree: an unreadable queue keeps only the rest
    finished = {path.name for path, state, _ in states if 'record' in state}
    doomed += [
        Doomed(
            tree,
            'tree-not-in-flight',
            keep=_kept_streams(ci, tree.parent.name, unrecorded.get(tree.parent.name)),
            idle_hours=RECHECK_HOURS if tree.parent.name in finished else policy.min_age / _HOUR,
        )
        for tree in _trees(ci)
        if tree.parent.name not in kept and (occupied is not None or tree.parent.name in finished)
    ]
    # a failed run is recorded, so finished: no job works in its tree, whatever the queue says
    doomed += [Doomed(tree, 'tree-packed', pack=True, idle_hours=RECHECK_HOURS)
               for tree in _trees(ci) if tree.parent.name in packed]  # fmt: skip
    doomed += [Doomed(run / PACKED, 'tree-not-in-flight') for run in _entries(ci / 'runs')
               if (run / PACKED).is_file() and run.name not in kept]  # fmt: skip
    doomed += _retired_kept_streams(ci, states)
    if occupied is not None:
        doomed += _dead_artifacts(ci / 'artifacts', flying)
        young = timedelta(seconds=policy.min_age)  # a submission being written is in flight
        doomed += [Doomed(job, 'job-not-in-flight') for job in _entries(ci / 'jobs')
                   if job.name not in flying and _age(job, now) >= young]  # fmt: skip
    needed = _needed_builds(states, ci, occupied, proven=set(live) | set(occupied or ()), current=current_builds)
    doomed += _unreferenced_builds(ci, [builds for _, builds in needed], now, policy)
    doomed += _collect_over_budget(ci / 'cache' / 'collect', policy, now)
    doomed += [Doomed(p, 'pack-not-in-flight') for p in _entries(ci / 'cache' / 'packs') if p.stem not in flying]
    doomed += _home_rules(home, ci, policy, now)
    doomed += _registry_rule(home, policy, now)
    toolchains, toolchain_note = _toolchains(home, ci, live=set(live), checkouts=checkouts, idle=idle)
    hard = tuple(Doomed(part, 'quota-pressure') for _, sha in sorted(harder) for part in _parts(ci / 'runs' / sha))
    commands = [(_GIT, '--git-dir', str(c), 'worktree', 'prune') for c in _entries(ci / 'cache' / 'git') if c.is_dir()]
    commands += _uv(policy)
    going = {d.path for d in doomed}
    doomed += [Doomed(run, 'run-emptied', if_empty=True) for run in _entries(ci / 'runs')
               if run.is_dir() and run.name not in retired and set(_entries(run)) <= going]  # fmt: skip
    doomed = [d for d in doomed if d.path.exists() or d.path.is_symlink()]
    notes = (
        (() if occupied is not None else (UNREAD_QUEUE,))
        + _undecided(needed)
        + (() if current is not None else (NO_FAMILY,))
        + (_kept_note(states, flying, failed, live=set(live), occupied=set(occupied or ())),)
        + toolchain_note
    )
    return Plan(
        tuple(doomed), hard, tuple(commands), notes, (*_uv_cache(policy, ci / 'cache' / 'uv', now), *toolchains)
    )


def _dead_artifacts(store: Path, flying: set[str]) -> list[Doomed]:
    """Every artifact whose sha is not in flight, except the newest built one (module docstring).

    A half-written ``.part`` is never the newest built; a live builder's is young, so in flight.
    """
    files = sorted((e for e in _entries(store) if e.is_file()), key=lambda e: e.stat().st_mtime)
    newest = [e for e in files if not e.name.endswith('.part')][-1:]
    return [Doomed(e, 'artifact-not-live') for e in files if e not in newest and e.name.split('.')[0] not in flying]


def _current_tag(state: Mapping[str, Any] | None) -> str:
    return str(((state or {}).get('current') or {}).get('tag', ''))


def _kept_streams(ci: Path, sha: str, state: Mapping[str, Any] | None) -> tuple[tuple[Path, Path], ...]:
    """An unrecorded run's round stream and the one file :func:`lab_commons.hpc.records.stream_sources` keeps."""
    if not (tag := _current_tag(state)):
        return ()
    live, kept = (ci / source.split(f'{ROOT}/', 1)[1] for source in stream_sources(sha, tag))
    return ((live, kept),)


def _retired_kept_streams(ci: Path, states: list[tuple[Path, dict[str, Any], datetime]]) -> list[Doomed]:
    """Each run kept in the retired ``streams/<tag>.txt`` shape, its current round upgraded into one file.

    Upgraded only while the run is unrecorded and its tree is gone -- the one case a reader opens it; a tree
    still present streams the round itself and is kept from (:func:`_kept_streams`) when it goes.
    """
    doomed = []
    for path, state, _ in states:
        old = path / 'streams'
        if not old.is_dir():
            continue
        tag = _current_tag(state)
        live = not _tree(ci, path.name).exists() and 'record' not in state and tag
        keep = ((old / f'{tag}.txt', _kept_streams(ci, path.name, state)[0][1]),) if live else ()
        doomed.append(Doomed(old, 'streams-upgraded', keep=keep))
    return doomed


def _sourced_builds(tree: Path) -> object:
    """The ``{env, native}`` keys a job-file job in *tree* sources from ``.lab-ci/env.sh``; ``None`` unread."""
    try:
        text = (tree / '.lab-ci' / 'env.sh').read_text(encoding='utf-8')
    except OSError:
        return None
    env, native = re.search(r'/envs/([^/"\s:]+)', text), re.search(r'/native/([^/"\s:]+)', text)
    return {'env': env.group(1), 'native': native.group(1) if native else None} if env else None


def _needed_builds(
    states: list[tuple[Path, dict[str, Any], datetime]],
    ci: Path,
    occupied: Iterable[str] | None,
    *,
    proven: set[str],
    current: Sequence[tuple[str, object]],
) -> list[tuple[str, object]]:
    """``(who, builds)`` of each run PROVEN in flight and each served repo's current build; ``None`` unread.

    A job in a tree no run state names reads the ``env.sh`` it sources; an unreadable queue reads nothing. A proven
    state naming no builds is unread: its prep may run on any existing env. *who* names the reference and the proof
    it would need, so an undecided rule says why (:func:`_undecided`).
    """
    by_sha = {path.name: state for path, state, _ in states}
    needed: list[tuple[str, object]] = [
        (f'in-flight run {sha} (its state names no builds)', by_sha[sha].get('builds'))
        for sha in sorted(proven) if sha in by_sha
    ]  # fmt: skip
    needed += [
        (f'queued job in {sha} (no run state, and no readable .lab-ci/env.sh)', _sourced_builds(_tree(ci, sha)))
        for sha in sorted(occupied or ()) if sha not in by_sha
    ]  # fmt: skip
    needed += [('the Slurm queue (unread)', None)] if occupied is None else []
    return needed + list(current)


def _undecided(needed: list[tuple[str, object]]) -> tuple[str, ...]:
    """The note an env/native/cargo rule that decided nothing says: each unprovable reference, by name."""
    unproven = [who for who, builds in needed if not isinstance(builds, dict)]
    if not unproven:
        return ()
    text = (
        'env-unreferenced, native-unreferenced and cargo-unreferenced decided nothing: an unprovable reference '
        f'is a reference, and {len(unproven)} cannot be proven -- {"; ".join(unproven[:5])}'
    )
    return (text,)


def _kept_note(
    states: list[tuple[Path, dict[str, Any], datetime]],
    flying: set[str],
    failed: set[str],
    *,
    live: set[str],
    occupied: set[str],
) -> str:
    """Why runs are kept, counted by cause: a pass that deletes nothing says what held everything."""
    shas = {path.name for path, _, _ in states}
    young = flying - live - occupied
    return (f'runs kept: {len(shas & flying)} of {len(shas)} in flight (live run file {len(shas & live)}, queued or '
            f'running job {len(shas & occupied)}, active within min_age {len(shas & young)}); '
            f'{len(shas & failed - flying)} failed within failed_keep')  # fmt: skip


def _unreferenced_builds(ci: Path, builds: list[object], now: datetime, policy: Policy) -> list[Doomed]:
    """Env and native directories none of *builds* names; nothing when one of them names none."""
    if not all(isinstance(b, dict) for b in builds):
        return []
    young, out = timedelta(seconds=policy.min_age), []
    # ``cache/cargo/<native key>`` is lab_commons.hpc.builds.cargo_target, keyed like ``native/<key>``
    for kind, where, rule in (
        ('env', 'envs', 'env'),
        ('native', 'native', 'native'),
        ('native', 'cache/cargo', 'cargo'),
    ):
        named = {b.get(kind) for b in builds if isinstance(b, dict)}
        out += [
            Doomed(e, f'{rule}-unreferenced')
            for e in _entries(ci / where)
            if e.name.split('.')[0] not in named and _age(e, now) >= young
        ]
    return out


def _collect_over_budget(store: Path, policy: Policy, now: datetime) -> list[Doomed]:
    """Every entry of ``collect/`` but its newest ``collect_files`` key files, once past ``min_age``."""
    keys = sorted((e for e in _entries(store) if e.suffix == '.json' and e.is_file()), key=lambda e: e.stat().st_mtime)
    kept = set(keys[-policy.collect_files :] if policy.collect_files > 0 else [])
    young = timedelta(seconds=policy.min_age)
    return [Doomed(e, 'collect-over-budget') for e in _entries(store) if e not in kept and _age(e, now) >= young]


def _home_rules(home: Path, root: Path, policy: Policy, now: datetime) -> list[Doomed]:
    out = [
        Doomed(p, 'slurm-out-finished')
        for p in sorted(home.glob('slurm-*.out'))
        if _age(p, now) >= timedelta(seconds=policy.slurm_out)
    ]
    out += [
        Doomed(p, 'log-over-size', rotate=True)
        for p in sorted((root / 'serve').glob('*.log'))
        if p.stat().st_size > policy.log_max
    ]
    # uv's default cache is retired: every uv on the account shares ``<root>/cache/uv`` (spec.uv_cache), so a
    # default cache is a second copy of the same wheels, ~450 k files (census 2026-11-14). Migrated once.
    out.append(Doomed(home / '.cache' / 'uv', 'uv-default-cache-retired'))
    return out


def _registry_rule(home: Path, policy: Policy, now: datetime) -> list[Doomed]:
    """Stale extracted crate sources (:mod:`.retentionrust`)."""
    young = timedelta(seconds=policy.min_age)
    return [Doomed(p, _rust.RULE_REGISTRY) for p in _rust.registry_sources(home / '.cargo', now, young)]


def _toolchains(
    home: Path, root: Path, *, live: set[str], checkouts: Iterable[Path], idle: bool
) -> tuple[tuple[tuple[str, ...], ...], tuple[str, ...]]:
    """``rustup toolchain uninstall`` of every undeclared toolchain while the queue is idle, and why not otherwise."""
    rustup = home / '.rustup'
    trees = [_tree(root, sha) for sha in sorted(live) if _tree(root, sha).is_dir()]
    names = _rust.unpinned_toolchains(rustup, _rust.declared_channels(rustup, [*checkouts, *trees]))
    if not names:
        return (), ()
    if not idle:
        why = f'toolchains {", ".join(names)} are declared by nothing; they go once no job of the account is queued'
        return (), (f'{why} or running',)
    command = _rust.uninstall_command(home, names)
    if command is None:
        why = f'toolchains {", ".join(names)} are declared by nothing, but no rustup is on PATH or in ~/.cargo/bin'
        return (), (f'{why} to uninstall them',)
    return (command,), ()


def _uv(policy: Policy, *caches: Path) -> list[tuple[str, ...]]:
    uv = shutil.which('uv')
    if not policy.uv_prune or uv is None:
        return []
    return [*((uv, 'cache', 'prune', '--cache-dir', str(c)) for c in caches if c.is_dir()), (uv, 'cache', 'prune')]


#: Beside the account's uv cache: touched by each whole clean, so its age says when the next is due.
UV_CLEANED: Final = 'uv.cleaned'


def _uv_cache(policy: Policy, cache: Path, now: datetime) -> tuple[tuple[str, ...], ...]:
    """The ONE command bounding the account's uv cache (module docstring): prune, or clean once ``uv_cache_age`` passed.

    Under ``<cache>.lock`` held exclusive and non-blocking: while any build holds it shared the pass says so and skips.
    """
    uv = shutil.which('uv')
    if not policy.uv_prune or uv is None or not cache.is_dir():
        return ()
    stamp = cache.parent / UV_CLEANED
    due = not stamp.exists() or _age(stamp, now) >= timedelta(seconds=policy.uv_cache_age)
    verb = 'clean' if due else 'prune'
    work = shlex.join([uv, 'cache', verb, '--cache-dir', str(cache)])
    work += f' && touch {shlex.quote(str(stamp))}' if due else ''
    fd, lock = UV_CACHE_LOCK_FD, shlex.quote(f'{cache}.lock')
    skip = f'echo "[retention] a build holds {cache}.lock: uv cache {verb} waits for the next pass"; exit 0'
    return (('sh', '-c', f'exec {fd}> {lock}; flock -xn {fd} || {{ {skip}; }}; {work}'),)


def workstation_plan(checkouts: Sequence[Path], policy: Policy, *, now: datetime) -> Plan:
    """The plan for a workstation: each checkout's stale ``forge-*`` trees, then ``git worktree prune``."""
    young = timedelta(seconds=policy.min_age)
    doomed: list[Doomed] = []
    commands: list[tuple[str, ...]] = []
    for checkout in checkouts:
        stale = [
            Doomed(t, 'forge-tree-stale')
            for t in _entries(worktrees_root(checkout))
            if t.name.startswith('forge-') and _age(t, now) >= young
        ]
        doomed += stale
        commands += [(_GIT, '-C', str(checkout), 'worktree', 'prune')] if stale else []
    return Plan(tuple(doomed), (), (*commands, *_uv(policy)))
