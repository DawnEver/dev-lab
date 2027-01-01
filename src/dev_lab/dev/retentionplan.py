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
  without its build caches (``tree-packed``, never while in flight) and the tar goes with the window
  (``tree-not-in-flight``); a tree holds only a commit the cache keeps, so no reclaim loses work. Before an unrecorded
  run's tree goes its round's stream is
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

BYTES BIND TOO (user order 2026-12-05: an account at 1001/1000 GB, a pass that deleted 0 paths). A tree KEPT although
its run finished -- cited by its FAIL within ``failed_keep`` -- loses its build caches (``rust/target``,
``.lab-native``, every ``__pycache__``), ``build-cache-finished``, and a PACKED one what an
older kit packed with it that a job makes again (:data:`~dev_lab.dev._retention_paths.REMADE`), ``pack-slimmed``; a
finished tree past its window already goes whole (``tree-not-in-flight``: its result is RECORDED, the ``record`` of
every part's state, before the rule may judge it).
The served checkouts' superseded venvs (``<root>/repos/<repo>/.venvs/<name>`` the ``.venv`` pointer does not name) go
every pass, ``venv-not-current``, except in a checkout holding a commit on no remote: that one is salvaged, never
deleted (:mod:`dev_lab.dev._retention_trees`).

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
packs 60, already bounded by their rules). Each pass that reads a queue holding NO job of the account (a lock
file on the shared filesystem is not proven to exclude another node, and a live build lost its temporaries under
one, 2026-12-21) the cache is pruned -- and CLEANED whole once its last clean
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
import shutil
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from lab_commons.hpc.home import QUOTA
from lab_commons.hpc.layout import ROOT
from lab_commons.hpc.records import stream_sources
from lab_commons.hpc.retired import refuse_retired_keys

from dev_lab.dev._retention_builds import needed_builds, undecided, unreferenced_builds
from dev_lab.dev._retention_home import home_rules, registry_rule, toolchains, uv_cache_bound, uv_prunes
from dev_lab.dev._retention_paths import Doomed, age, entries, fat, idle_for, run_tree
from dev_lab.dev._retention_trees import byte_rules
from dev_lab.dev.familymanifest import family_rows, remote_key
from dev_lab.dev.forgecarry import read_by_each
from dev_lab.dev.retentionfailed import failed_shas
from dev_lab.dev.retentionqueue import SETTLE_S, UNREAD_QUEUE, worked_s_ago
from dev_lab.dev.storage import worktrees_root
from dev_lab.dev.tablequantity import quantity, values

__all__ = [
    'PRODUCERS',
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
    'RUNS': 'run-abandoned, run-not-a-carry-source, tree-not-in-flight, tree-packed, streams-upgraded, run-emptied, '
    'build-cache-finished, pack-slimmed',
    'JOBS': 'job-not-in-flight',
    'ENVS': 'env-unreferenced',
    'NATIVE': 'native-unreferenced',
    'ARTIFACTS': 'artifact-not-live',
    'PACKS': 'pack-not-in-flight',
    'COLLECT': 'collect-over-budget',
    'CACHES': 'git worktree prune after a deleting pass; a bare cache per repo, regenerable and bounded by repos',
    'UV_CACHE': 'pruned in a pass with no job queued or running, cleaned whole past uv_cache_age (uv_prune)',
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
    # Both lines default to lab_commons' home door (QUOTA: soft 0.80, hard 0.90), the ONE place they are set: at
    # its hard line ``run submit`` is refused (HOME-QUOTA-HARD), so a refuse line above it (0.95, until 2026-12-07)
    # let the door stop every run while retention still judged the account below its own line and never got harder.
    pressure: float = QUOTA.soft  # the WARNING line too (dev_lab.dev.quotawatch): warned and trying harder are one fact
    refuse: float = QUOTA.hard  # the refuse-new-work line: no deploy build, tick refresh or claim at or past it
    target: float = 0.70
    collect_files: int = 16
    runs_keep: int = 2  # the newest failed runs per part whose tree stays live; older cited trees are packed
    unit_results: int = 256
    # PROPOSED 2026-12-08 (Ada GPFS slowdown): the every-tick streamed sweep removes at most ``sweep_files`` entries
    # per pass (0: unbounded) and sleeps ``sweep_pause`` after every ``sweep_batch`` -- never one mass delete
    sweep_files: int = 50_000
    sweep_batch: int = 1_000
    sweep_pause: float = quantity('duration', 1.0)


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
class Plan:
    """What goes now, what goes only under quota pressure (oldest first), and the commands after."""

    doomed: tuple[Doomed, ...]
    harder: tuple[Doomed, ...] = ()
    commands: tuple[tuple[str, ...], ...] = ()
    notes: tuple[str, ...] = ()  # why a rule decided less than it could, each naming its cause
    every: tuple[tuple[str, ...], ...] = ()  # run by every pass, deleting or not: the uv cache bound


def _trees(root: Path) -> list[Path]:
    """Every run tree under *root*; a tree's sha is its parent's name."""
    return [run / 'tree' for run in entries(root / 'runs') if (run / 'tree').is_dir()]


#: A cited run's tree packed into one file (:class:`Doomed` ``pack``), judged with the tree, not as a part.
PACKED: Final = 'tree.tar'


def _parts(run: Path) -> list[Path]:
    """A sha's run state, ``runs/<sha>/<part>``: all but its tree, live or packed (the tree rule's)."""
    return [p for p in entries(run) if p.name not in {'tree', PACKED}]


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
    for run in entries(ci / 'runs'):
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


def in_flight(
    ci: Path, policy: Policy, *, now: datetime, live: Iterable[str], occupied: Iterable[str] | None,
    held: Iterable[str] = (),
) -> set[str]:  # fmt: skip
    """THE shas in flight (module docstring): live, occupied, or active within ``min_age``.

    A RECORDED run (every part concluded) is in flight only while live or occupied: its jobs ended and its verdict is
    stored, so recent activity in its tree is the job that just finished, not one still to come. A run state with NO
    ``record`` and no round submitted is in flight while younger than ``abandon`` AND *held* -- a run file names it
    (B125: it waits for room, with no job in the queue). The tick drops that file when it supersedes or releases a run,
    so one without it is finished, verdict or none: measured 2026-12-22, 49 such trees were kept for ``abandon`` and
    filled an account to 88 % of its files. One whose round (``current``) left the queue ungathered past ``min_age``
    was superseded or released too: with the queue read (*occupied* not ``None``), such a run is active only within
    :data:`~dev_lab.dev.retentionqueue.SETTLE_S` of the last work in it (integrator D291).
    """
    young = timedelta(seconds=policy.min_age)
    states = runs(ci)
    recorded = {path.name for path, state, _ in states if 'record' in state}
    shas = {path.name for path, _, when in states if now - when < young}
    shas |= {art.name.split('.')[0] for art in entries(ci / 'artifacts') if age(art, now) < young}
    shas |= {tree.parent.name for tree in _trees(ci) if idle_for(tree, now) < young}
    abandon = timedelta(seconds=policy.abandon)
    waiting = {path.name for path, state, when in states
               if 'record' not in state and not state.get('current') and now - when < abandon}  # fmt: skip
    if occupied is not None:
        ended = {path.name for path, state, _ in states if state.get('current')} & shas
        shas -= {sha for sha in ended if worked_s_ago(ci, sha, now) >= SETTLE_S}
    return (shas - recorded) | (waiting & set(held)) | set(live) | set(occupied or ())


def carry_sources(root: Path, shas: Iterable[str], tips: Iterable[str]) -> set[str]:
    """The runs among *shas* a commit at or on top of any of *tips* would carry from (module docstring).

    A tip's own :func:`~dev_lab.dev.forgecarry.read_by` (every tip from one history read,
    :func:`~dev_lab.dev.forgecarry.read_by_each`) covers a child's: the child reads the tip's run
    and the tip's nearest, a subset of what the tip reads.
    """
    return {sha for read in read_by_each(root, tips, shas).values() for sha in read}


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
    salvage: Iterable[Path] | None = (),
) -> Plan:
    """The plan for one cluster account: its declared *root* by the rules above, then its home's slurm outputs.

    *family* is the family's ``[family_repos]`` (``None``: unread). A run of a repo no current row declares -- absent,
    or its row ``retired`` -- goes whole, cited or not, unless in flight (``run-repo-retired``, user ruling
    2026-12-01: old repos' test data is garbage); its envs then lose their last reference.

    *home* is the login's home (slurm outputs, toolchains, uv's retired default cache); *root* the account layout.

    *occupied* is ``retentionqueue.slurm_occupied``: those trees are in flight; ``None`` (unreadable) keeps every tree.
    *checkouts* are the served checkouts, whose rust toolchain pins are kept (:mod:`.retentionrust`).
    *stale_run_files* are the ``forge-runs/`` files with no queued job (``retentionqueue.live_run_files``): each of a
    run not in flight goes, ``run-file-stale``; *live* holds only the shas of the live ones.
    *current_builds* is ``(who, builds)`` per served repo: the ``{env, native}`` keys its next tick builds, ``None``
    when they cannot be computed (module docstring).
    *idle* says the queue was read and holds no job of this account: only then does an undeclared toolchain go
    (:mod:`.retentionrust`) and is the shared uv cache bounded.
    *salvage* are the checkouts under ``<root>/repos`` holding a commit on no remote: their venvs are never judged
    (``None``: unread, so no venv is; :mod:`._retention_trees`).
    """
    # a run file is ``<repo hash>-<sha>-<part>-<scope>.json``
    ci, sources, files = root, set(sources), {path: path.stem.split('-')[1] for path in stale_run_files}
    flying = in_flight(ci, policy, now=now, live=live, occupied=occupied, held=files.values())
    failed = failed_shas(ci, timedelta(seconds=policy.failed_keep), now=now)  # cited by its FAIL: its tree stays
    kept = flying | failed
    packed = failed - flying - _newest_per_part(ci, failed, policy.runs_keep)
    current = current_remotes(family)
    retired = {path.name for path, state, _ in runs(ci) if path.name not in flying and current is not None
               and state.get('repo') and remote_key(str(state['repo'])) not in current}  # fmt: skip
    doomed: list[Doomed] = [Doomed(ci / 'runs' / sha, 'run-repo-retired') for sha in sorted(retired)]
    doomed += [Doomed(path, 'run-file-stale') for path, sha in files.items() if sha not in flying]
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
    # a KEPT tree of a finished run (cited by its FAIL) loses what its jobs built; a tree in flight is never entered
    doomed += (by_bytes := byte_rules(
        ci, [t for t in _trees(ci) if t.parent.name in finished and t.parent.name in kept - flying - retired],
        now=now, min_age=policy.min_age, recheck_hours=RECHECK_HOURS, salvage=salvage,
    ))[0]  # fmt: skip
    # a failed run is recorded, so finished: no job works in its tree, whatever the queue says
    doomed += [Doomed(tree, 'tree-packed', pack=True, idle_hours=RECHECK_HOURS)
               for tree in _trees(ci) if tree.parent.name in packed]  # fmt: skip
    doomed += _packs(ci, kept, flying)
    doomed += _retired_kept_streams(ci, states)
    if occupied is not None:
        doomed += _dead_artifacts(ci / 'artifacts', flying)
        young = timedelta(seconds=policy.min_age)  # a submission being written is in flight
        doomed += [Doomed(job, 'job-not-in-flight') for job in entries(ci / 'jobs')
                   if job.name not in flying and age(job, now) >= young]  # fmt: skip
    needed = needed_builds(states, ci, occupied, proven=set(live) | set(occupied or ()), current=current_builds)
    doomed += unreferenced_builds(ci, [builds for _, builds in needed], now, policy)
    doomed += _collect_over_budget(ci / 'cache' / 'collect', policy, now)
    doomed += [Doomed(p, 'pack-not-in-flight') for p in entries(ci / 'cache' / 'packs') if p.stem not in flying]
    doomed += [*home_rules(home, ci, policy, now), *(registry_rule(home, policy, now) if idle else ())]
    pinned_out, toolchain_note = toolchains(home, ci, live=set(live), checkouts=checkouts, idle=idle)
    hard = tuple(Doomed(part, 'quota-pressure') for _, sha in sorted(harder) for part in _parts(ci / 'runs' / sha))
    commands = [(_GIT, '--git-dir', str(c), 'worktree', 'prune') for c in entries(ci / 'cache' / 'git') if c.is_dir()]
    going = {d.path for d in doomed}
    doomed += [Doomed(run, 'run-emptied', if_empty=True) for run in entries(ci / 'runs')
               if run.is_dir() and run.name not in retired and set(entries(run)) <= going]  # fmt: skip
    doomed = [d for d in doomed if d.path.exists() or d.path.is_symlink()]
    bound = uv_cache_bound(policy, ci / 'cache' / 'uv', now) if idle else ()
    notes = (
        (() if occupied is not None else (UNREAD_QUEUE,))
        + undecided(needed)
        + (() if current is not None else (NO_FAMILY,))
        + (_kept_note(states, flying, failed, live=set(live), occupied=set(occupied or ())),)
        + toolchain_note
        + by_bytes[1]
    )
    return Plan(tuple(doomed), hard, tuple(commands), notes, (*bound, *pinned_out))


def _dead_artifacts(store: Path, flying: set[str]) -> list[Doomed]:
    """Every artifact whose sha is not in flight, except the newest built one (module docstring).

    A half-written ``.part`` is never the newest built; a live builder's is young, so in flight.
    """
    files = sorted((e for e in entries(store) if e.is_file()), key=lambda e: e.stat().st_mtime)
    newest = [e for e in files if not e.name.endswith('.part')][-1:]
    return [Doomed(e, 'artifact-not-live') for e in files if e not in newest and e.name.split('.')[0] not in flying]


def _current_tag(state: Mapping[str, Any] | None) -> str:
    return str(((state or {}).get('current') or {}).get('tag', ''))


def _kept_streams(ci: Path, sha: str, state: Mapping[str, Any] | None) -> tuple[tuple[Path, Path], ...]:
    """Each round in flight's stream of an unrecorded run, a slow one beside its repeat (``lagging``) too.

    Every one goes into the one file :func:`lab_commons.hpc.records.stream_sources` keeps.
    """
    lagging = [str(one['tag']) for one in (state or {}).get('lagging', ())]
    found: list[tuple[Path, Path]] = []
    for tag in (*lagging, _current_tag(state)):
        if tag:
            live, kept = (ci / source.split(f'{ROOT}/', 1)[1] for source in stream_sources(sha, tag))
            found.append((live, kept))
    return tuple(found)


def _packs(ci: Path, kept: Collection[str], flying: Collection[str]) -> list[Doomed]:
    """What goes of the packed trees: whole once uncited, else the caches of a :func:`fat` one, the largest first."""
    packs = [run / PACKED for run in entries(ci / 'runs') if (run / PACKED).is_file()]
    slim = [pack for pack in packs if pack.parent.name in kept and pack.parent.name not in flying and fat(pack)]
    return [
        *(Doomed(pack, 'pack-slimmed', slim=True) for pack in sorted(slim, key=lambda one: -one.stat().st_size)),
        *(Doomed(pack, 'tree-not-in-flight') for pack in packs if pack.parent.name not in kept),
    ]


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
        live = not run_tree(ci, path.name).exists() and 'record' not in state and tag
        keep = ((old / f'{tag}.txt', _kept_streams(ci, path.name, state)[0][1]),) if live else ()
        doomed.append(Doomed(old, 'streams-upgraded', keep=keep))
    return doomed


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


def _collect_over_budget(store: Path, policy: Policy, now: datetime) -> list[Doomed]:
    """Every entry of ``collect/`` but its newest ``collect_files`` key files, once past ``min_age``."""
    keys = sorted((e for e in entries(store) if e.suffix == '.json' and e.is_file()), key=lambda e: e.stat().st_mtime)
    kept = set(keys[-policy.collect_files :] if policy.collect_files > 0 else [])
    young = timedelta(seconds=policy.min_age)
    return [Doomed(e, 'collect-over-budget') for e in entries(store) if e not in kept and age(e, now) >= young]


def workstation_plan(checkouts: Sequence[Path], policy: Policy, *, now: datetime, uv_cache: Path | None = None) -> Plan:
    """The plan for a workstation: each checkout's stale ``forge-*`` trees, ``git worktree prune``, uv prunes.

    *uv_cache* is the machine's own cache (:func:`dev_lab.dev.devdeclared.uv_cache`), pruned beside uv's default.
    """
    young = timedelta(seconds=policy.min_age)
    doomed: list[Doomed] = []
    commands: list[tuple[str, ...]] = []
    for checkout in checkouts:
        stale = [
            Doomed(t, 'forge-tree-stale')
            for t in entries(worktrees_root(checkout))
            if t.name.startswith('forge-') and age(t, now) >= young
        ]
        doomed += stale
        commands += [(_GIT, '-C', str(checkout), 'worktree', 'prune')] if stale else []
    return Plan(tuple(doomed), (), (*commands, *uv_prunes(policy, *([uv_cache] if uv_cache else []))))
