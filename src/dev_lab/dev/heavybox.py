"""HEAVY NATIVE WORK TAKES THE BOX: a cargo build or test runs at a DECLARED cost the one box ledger admits.

Part E of the multi-session design (user, 2026-11-29): several sessions on one workstation never run heavy work at
once. Pytest already queues through the box (:mod:`dev_lab.dev.verifybox`); a cargo ``clippy``/``doc``/``test``
compiles the workspace on every core it finds, so it takes the SAME claim -- :func:`lab_commons.box.command` at
:data:`CARGO_COST` within :data:`CARGO_WALL_S` -- and runs its ``-j`` at the cores it declared (declared == used).
``cargo fmt`` reads sources only and is :data:`LIGHT`: never boxed. A native build a dependency sync runs (maturin
through ``uv sync``) runs in the box at its OWN cost (:func:`build_cost`, :func:`build_boxed`, :func:`build_env`):
one cdylib links no test binaries, so it asks what the box MEASURED of this repo's last build (its peak times the
box headroom, learned by :func:`learn_build`), the declared :data:`BUILD_COST` only until one exists -- never the
test link's 8 GB -- on :data:`SYNC_JOBS` cores, and WAITS up to :data:`BUILD_WAIT_S` in the queue rather than
failing on a box that is briefly short (live 2026-11-29, v1 #1 host G: a sync's relock asked 8 GB of a box with
6.2 free and was refused after the 60 s of a targeted
measure). A wait past the bound ends in a refusal naming it and what holds the room.

A verify cargo step is priced the same way (:func:`cargo_cost`, :func:`learn_cargo`), keyed per crate manifest and
its source identity: a known crate claims its learned peak times the box headroom, at least :data:`CARGO_FLOOR_GB`;
an unknown one the declared cold :data:`CARGO_MEM_GB` (v1 forge #1 76467: the fixed 8 GB never admitted on a host
whose unqueued use left less free, five tries over 50 min).

A run that cannot be admitted within its queue ceiling ends with the box's own refusal, which names every holder of
what it lacks (``verify:<owner> (pid N) holds 4 until ...``): :func:`refused` turns that record into the step's
truncation, so the wait says what it waited for. No second lock: one ledger, one admission rule.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Mapping, Sequence
from math import ceil
from pathlib import Path
from typing import Final

from lab_commons.box import GB, ProcessEnd, Refused, command, holdings, inside_a_claim, read_ended
from lab_commons.box.machine import own_reserve, reserve_table
from lab_commons.box.supply import Reading
from lab_commons.compute import learned
from lab_commons.config import section
from lab_commons.proc import system_memory

from dev_lab.dev import devdeclared
from dev_lab.dev.gitdirs import run_owner
from dev_lab.dev.verifybox import MEASURE_WAIT_S, WAIT_S

__all__ = [
    'BUILD_COST',
    'BUILD_MEM_GB',
    'BUILD_PRODUCER',
    'BUILD_WAIT_S',
    'BUILD_WALL_S',
    'CAP_CRASH',
    'CARGO_COST',
    'CARGO_CPUS',
    'CARGO_FLOOR_CPUS',
    'CARGO_FLOOR_GB',
    'CARGO_MEM_GB',
    'CARGO_PACKAGE_MEM_GB',
    'CARGO_PRODUCER',
    'CARGO_WALL_S',
    'JOBS_ENV',
    'LEAN_ENV',
    'LEAN_PROFILE',
    'LEAN_SHARE',
    'LIGHT',
    'MEASURE_WAIT_S',
    'NO_NATIVE_HERE_DOOR',
    'OUT_OF_REACH',
    'SYNC_JOBS',
    'UNENFORCED_PLATFORMS',
    'WAIT_S',
    'boxed',
    'build_admitted',
    'build_boxed',
    'build_cost',
    'build_env',
    'cargo_cost',
    'fit_build',
    'jobs',
    'learn_build',
    'learn_cargo',
    'memory_killed',
    'never_fits',
    'profile_id',
    'reach_mem_gb',
    'refused',
    'reserve_mem_gb',
    'usable_cpus',
    'usable_mem_gb',
]

#: The cores a cargo build NEEDS, at most the box's usable ones (:func:`jobs`): the ``-j`` it runs at.
CARGO_CPUS: Final = 4
#: The fewest cores a cargo build claims: a box whose margin leaves less still runs it on one.
CARGO_FLOOR_CPUS: Final = 1
#: The memory a cargo build declares, in GB, until the box measured it (:func:`cargo_cost`): the COLD default of a
#: crate it never ran -- rustc and the linker of a workspace's test binaries.
CARGO_MEM_GB: Final = 8.0
#: The declared cold cost in GB of a cargo command on SELECTED packages (``-p``) never measured: one crate and its
#: dependencies, not the workspace's test binaries (v1 c165803: ``check -p <crate>`` asked the workspace's 10.7 GB).
CARGO_PACKAGE_MEM_GB: Final = 4.0
#: The declared cold cost in GB of a cargo command that LINKS NOTHING (:data:`UNLINKED`) on a whole workspace never
#: measured: measured 3.4 GB on three crates of a consumer whose linked test binaries take 15.6 (2026-12-23).
CARGO_CHECK_MEM_GB: Final = 5.0
#: The cargo commands that link no binary of the workspace: their memory is no measure of a linked build, nor it theirs.
UNLINKED: Final = frozenset({'check', 'clippy', 'doc'})
#: The wall a cargo command declares, in seconds: killed past it.
CARGO_WALL_S: Final = 3600
#: The cargo commands that compile nothing, run unboxed: ``clean`` also rejects the ``-j`` a box inserts.
LIGHT: Final = frozenset({'fmt', 'clean'})
#: The platforms the box has no enforcer on (it refuses there): the run goes unboxed, as verify's does.
UNENFORCED_PLATFORMS: Final = frozenset({'darwin'})


def usable_cpus() -> float:
    """The cores the box can ever admit here: the host's less the machine file's ``[reserve]`` margin.

    The box's own :class:`lab_commons.box.Capacity` cpu, read without measuring its seats.
    """
    cores = float(os.cpu_count() or 1)
    return cores - own_reserve({'cpu': cores}, reserve_table(section('reserve')))['cpu']


def usable_mem_gb() -> float:
    """The memory the box can ever admit here, in GB: the host's total less the ``[reserve]`` margin.

    The box's own :class:`lab_commons.box.Capacity` memory, read without probing its seats or devices. Unbounded when
    the machine's memory cannot be read (the box then admits nothing anyway and says so itself).
    """
    memory = system_memory()
    if memory is None:
        return float('inf')
    return memory.total_bytes / GB - reserve_mem_gb()


def reserve_mem_gb() -> float:
    """The ``[reserve]`` memory margin the box keeps free here, in GB (``0`` when the machine cannot be read)."""
    memory = system_memory()
    if memory is None:
        return 0.0
    total = memory.total_bytes / GB
    return own_reserve({'mem_gb': total}, reserve_table(section('reserve')))['mem_gb']


def jobs() -> int:
    """The Cargo width and claim, leaving spare capacity for activity outside the ledger.

    The greatest whole width strictly below usable capacity avoids claiming its entire partition:
    on a hosted runner with three usable cores even small external load left only 2.99803 free.
    Keep the normal width when it already fits with headroom, and the one-worker minimum.
    """
    return max(CARGO_FLOOR_CPUS, min(CARGO_CPUS, ceil(usable_cpus()) - 1))


#: A cargo build's declared claim on the box: what an unmeasured crate asks.
CARGO_COST: Final[dict[str, float]] = {'cpu': jobs(), 'mem_gb': CARGO_MEM_GB}
#: The least a measured cargo step claims, in GB: a warm run's tiny peak never prices a claim below it.
CARGO_FLOOR_GB: Final = 1.0
#: Under what the learned table keeps a cargo step's runs, keyed by its crate manifest (and source identity): each
#: peak normalized to :data:`CARGO_CPUS` jobs on write (:func:`learn_cargo`), whatever ``-j`` the run used.
CARGO_PRODUCER: Final = f'verify:cargo@j{CARGO_CPUS}'
#: Where the code before the normalization kept its peaks, each at the box's :func:`jobs` when it learned them: read
#: once at this box's own :func:`jobs` (a pure function of its cores and reserve) and rewritten (:func:`_normalized`).
_AT_BOX_JOBS_PRODUCER: Final = 'verify:cargo'


def _rescaled(peak_gb: float, learned_at: float, claimed_at: float) -> float:
    """*peak_gb* measured at *learned_at* jobs, at *claimed_at* jobs: :data:`CARGO_FLOOR_GB` plus a per-job share."""
    if peak_gb <= CARGO_FLOOR_GB:
        return peak_gb  # a warm run's peak below the base has no per-job share to scale
    return CARGO_FLOOR_GB + (peak_gb - CARGO_FLOOR_GB) * claimed_at / max(1.0, learned_at)


def _normalized(repo: str, crate: str, source: str) -> None:
    """Rewrite *crate*'s runs kept by the old code (at this box's :func:`jobs`) at :data:`CARGO_CPUS`, once."""
    for needs in ((crate,), (crate, source)):
        old = learned.run_of(repo, _AT_BOX_JOBS_PRODUCER, needs)
        if old is None or learned.run_of(repo, CARGO_PRODUCER, needs) is not None:
            continue
        peak = _rescaled(old.peak_mem_gb, CARGO_COST['cpu'], CARGO_CPUS)
        run = learned.Run(peak, old.cpu_s, old.wall_s, old.tree_files, old.env_files)
        learned.record_run(repo, CARGO_PRODUCER, needs, run, ended=learned.EXITED)


def cargo_cost(
    *, repo: str, crate: str, source: str, cap_gb: float | None = None, cold_gb: float = CARGO_MEM_GB
) -> dict[str, float]:
    """The claim of a cargo step on *crate* (its manifest) at *source* (:func:`dev_lab.dev.buildidentity.identity`).

    Its :func:`~lab_commons.compute.learned.demand`: a re-run of a measured source claims that measure, any other
    source of a measured crate the crate's largest (a rebuild) -- times
    :data:`~lab_commons.compute.learned.BOX_HEADROOM`, at least :data:`CARGO_FLOOR_GB`; a crate never measured (or
    no *repo* to learn under) claims *cold_gb* (:data:`CARGO_MEM_GB`; :data:`CARGO_PACKAGE_MEM_GB` for a package
    selection, :func:`dev_lab.dev.cargobox.priced_as`). Never above *cap_gb* (default :func:`usable_mem_gb`): a
    claim larger than the box could never be admitted, so it would wait forever (WS5, 2026-12-08: 13.15 GB learned on
    a 12.1 GB box). A measure (kept at :data:`CARGO_CPUS` jobs) is claimed at :data:`CARGO_COST`'s cores.
    """
    cap = usable_mem_gb() if cap_gb is None else cap_gb
    if not repo:
        return {**CARGO_COST, 'mem_gb': min(cold_gb, cap)}
    _normalized(repo, crate, source)
    run = learned.run_of(repo, CARGO_PRODUCER, (crate, source)) or learned.run_of(repo, CARGO_PRODUCER, (crate,))
    peak = cold_gb / learned.BOX_HEADROOM if run is None else _rescaled(run.peak_mem_gb, CARGO_CPUS, CARGO_COST['cpu'])
    return {**CARGO_COST, 'mem_gb': min(cap, max(CARGO_FLOOR_GB, round(peak * learned.BOX_HEADROOM, 3)))}


def learn_cargo(repo: str, record: Path, crate: str, source: str, *, jobs: float | None = None) -> None:
    """Keep what the box measured of the cargo step on *crate* at *source* recorded at *record*, if it ran.

    The crate's cold measure keeps its largest peak; a memory kill is learned at its peak (the claim it died at), so
    the retry claims the headroom above it, never the same. The peak of a run at *jobs* (default
    :data:`CARGO_COST`'s cores, what an unscaled claim runs at) is kept at :data:`CARGO_CPUS` jobs, a constant (a
    base plus a per-job share, :func:`_rescaled`), so a box of other cores reads it back at its own width: a box
    2026-12-11 died at -j 1 at 3.0 GB three times, its peak read as a full-width one below the known, never rising.
    """
    ended = read_ended(record)
    if not repo or not isinstance(ended, ProcessEnd) or ended.peak_mem_bytes <= 0:
        return
    _normalized(repo, crate, source)
    peak = _rescaled(ended.peak_mem_bytes / GB, jobs or CARGO_COST['cpu'], CARGO_CPUS)
    run = learned.Run(peak, ended.cpu_s, max(ended.wall_s, 1e-3))
    cold = learned.run_of(repo, CARGO_PRODUCER, (crate,))
    if ended.reason == 'memory' or cold is None or run.peak_mem_gb > cold.peak_mem_gb:
        learned.record_run(repo, CARGO_PRODUCER, (crate,), run, ended=ended.reason)
    learned.record_run(repo, CARGO_PRODUCER, (crate, source), run, ended=ended.reason)


#: The cores a dependency sync's native build declares and runs: ONE crate (maturin through ``uv sync``), not a
#: workspace's test binaries (2026-12-01: the full 8 GB ask
#: never admitted on a box with 5.2 GB free, so a stale native module could not be rebuilt).
SYNC_JOBS: Final = min(2, jobs())


#: The memory a dependency sync's native build declares, in GB: rustc and the link of ONE release cdylib (maturin),
#: no test binaries. The declared estimate, claimed until the box has measured one of the repo's builds.
BUILD_MEM_GB: Final = 4.0
#: A dependency sync's native-build claim on the box: :data:`SYNC_JOBS` cores, the build's own memory.
BUILD_COST: Final[dict[str, float]] = {'cpu': SYNC_JOBS, 'mem_gb': BUILD_MEM_GB}
#: The ceiling on a native dependency sync's wait in the box queue, in seconds: a box briefly short of memory is
#: waited out, a box held past it is refused with this bound named.
BUILD_WAIT_S: Final = 900.0


#: The wall a native dependency sync's build runs within, in seconds, until one its wall stopped was learned to need
#: more (:func:`dev_lab.dev._dep_build.build_wall`).
BUILD_WALL_S: Final = 30 * 60
#: Under what the learned table keeps a repo's native build (:mod:`lab_commons.compute.learned`).
BUILD_PRODUCER: Final = 'dep:native-build'
#: The variable cargo reads a build's cores from: the claim's, unless a host's build profile declares its own.
JOBS_ENV: Final = 'CARGO_BUILD_JOBS'


def profile_id(env: Mapping[str, str]) -> str:
    """The identity of a host's native build profile (``[dev] native_build_env``): ``''`` for the default.

    A stable, order-free hash of the overrides, so each profile's builds are learned and priced apart.
    """
    if not env:
        return ''
    text = '\n'.join(f'{key}={env[key]}' for key in sorted(env))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]


def _build_keys(source: str, profile: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The learned keys (warm, cold) of a build of *source* under *profile*; the default profile's carry no profile."""
    return ((f'{source}+{profile}',), (profile,)) if profile else ((source,), ())


def _guesses(repo: str, *keys: tuple[str, ...]) -> list[str]:
    """The rows among *keys* that price a build by a memory kill: a floor to retry above, never a measured need."""
    runs = learned.learned(repo).get('runs', {}) if repo else {}
    names = (f'{BUILD_PRODUCER}|{",".join(sorted(key))}' for key in keys)
    return [name for name in names if runs.get(name, {}).get('ended') == 'memory']


def _door(repo: str, source: str, profile: str) -> str:
    """The door of a build no claim fits: first the row a memory kill priced it by, then the doors every box has."""
    if not (rows := _guesses(repo, *_build_keys(source, profile))):
        return NO_NATIVE_HERE_DOOR
    drop = f'python -m lab_commons.compute.learned forget --repo {repo} --row "{rows[0]}"'
    return f'Its claim is a guess from a build killed for memory, no measure: `{drop}` drops it. {NO_NATIVE_HERE_DOOR}'


def _priced(repo: str, source: str, profile: str) -> float:
    """The memory a build of *source* under *profile* claims: its warm measure, else at least the cold floor."""
    warm_key, cold_key = _build_keys(source, profile)
    warm = learned.run_of(repo, BUILD_PRODUCER, warm_key) if repo else None
    if warm is not None:
        return round(warm.peak_mem_gb * learned.BOX_HEADROOM, 3)
    cold = learned.run_of(repo, BUILD_PRODUCER, cold_key) if repo else None
    return max(BUILD_MEM_GB, 0.0 if cold is None else round(cold.peak_mem_gb * learned.BOX_HEADROOM, 3))


def build_cost(*, native: bool, repo: str, source: str) -> dict[str, float]:
    """The cores and memory a dependency sync's DEFAULT build of *native* code claims; nothing for a pure-Python one.

    *source* is the native inputs' identity (:func:`dev_lab.dev.buildidentity.identity`): a re-run of a source the box
    measured claims that measure times :data:`~lab_commons.compute.learned.BOX_HEADROOM`; any other is a COLD build
    and claims at least :data:`BUILD_MEM_GB` -- a warm run's tiny peak never prices a rebuild (v1 forge #1 73371).
    Nothing inside a claim already holding this tree (never counted twice). :func:`fit_build` picks the profile.
    """
    if not native or inside_a_claim():
        return {}
    return {**BUILD_COST, 'mem_gb': _priced(repo, source, '')}


#: A LEAN native build's claim as a share of the default one it replaces: ``-j 1``, no LTO, fewer codegen units
#: (v1 #705 c163931: an 8.0 GB build on a box reaching 7.5 GB was refused forever). The declared estimate until the
#: box measured a lean build, which is learned under its own profile (:data:`LEAN_PROFILE`).
LEAN_SHARE: Final = 0.5
#: What makes a build lean: cargo's release profile with LTO off and fewer codegen units (cargo reads it from env).
LEAN_ENV: Final[dict[str, str]] = {'CARGO_PROFILE_RELEASE_LTO': 'off', 'CARGO_PROFILE_RELEASE_CODEGEN_UNITS': '4'}
#: The profile a lean build is learned under: its measure never prices the default build, nor the reverse.
LEAN_PROFILE: Final = 'lean'


def reach_mem_gb() -> float:
    """The most memory a claim could ever be admitted at here, in GB: what is free once every box claim ends.

    Free now plus every claim's own use, less the ``[reserve]`` margin, at most :func:`usable_mem_gb`. Memory held
    OUTSIDE the box ledger (editors, browsers, the OS) is never released by a drain, so a claim past the reach would
    wait forever (a consumer box 2026-12-11: 36.1 GB asked on a 63.7 GB box with ~22.7 GB held outside the ledger).
    """
    held = holdings()
    reading = Reading.now([one.pid for one in held])
    released = sum(use.resident_bytes for pid, use in reading.usage.items() if pid in {one.pid for one in held})
    return min(usable_mem_gb(), (reading.available_bytes + released) / GB - reserve_mem_gb())


def fit_build(
    cost: dict[str, float], *, repo: str, source: str, reach_gb: float
) -> tuple[dict[str, float], str, dict[str, str], str]:
    """``(claim, profile, env, note)``: the build profile of *source* and its claim, *cost* being the default's.

    The ONE reading of a build profile. A host that declares ``[dev] native_build_env``
    (:func:`~dev_lab.dev.devdeclared.native_build_env`) builds under it -- whatever the reach, even with no claim
    of its own (*cost* ``{}``) -- priced by its own measures (:func:`profile_id`), at the cores its
    :data:`JOBS_ENV` declares (declared == used). Otherwise *cost* stands when within *reach_gb*, else the build is
    LEAN: its own measure times the headroom, else :data:`LEAN_SHARE` of *cost*, on one core, with :data:`LEAN_ENV`.
    A claim still past the reach is returned anyway: the box refuses it OUT OF REACH and :func:`learn_build` names
    the doors (:data:`NO_NATIVE_HERE_DOOR`).
    """
    declared = devdeclared.native_build_env()
    if declared:
        profile = profile_id(declared)
        if not cost:
            return cost, profile, declared, ''
        claim = {**cost, 'mem_gb': _priced(repo, source, profile)}
        if JOBS_ENV in declared:
            claim['cpu'] = float(declared[JOBS_ENV])
        return claim, profile, declared, ''
    if not cost or cost['mem_gb'] <= reach_gb:
        return cost, '', {}, ''
    warm_key, _ = _build_keys(source, LEAN_PROFILE)
    warm = learned.run_of(repo, BUILD_PRODUCER, warm_key) if repo else None
    mem = round(warm.peak_mem_gb * learned.BOX_HEADROOM if warm else cost['mem_gb'] * LEAN_SHARE, 3)
    claim = {**cost, 'cpu': 1.0, 'mem_gb': mem}
    note = (
        f'dep: the native build claims {cost["mem_gb"]:g} GB, past the {reach_gb:.1f} GB this box can reach: it builds '
        f'lean (-j 1, LTO off, codegen-units {LEAN_ENV["CARGO_PROFILE_RELEASE_CODEGEN_UNITS"]}) at {mem:g} GB'
    )
    return claim, LEAN_PROFILE, dict(LEAN_ENV), note


def build_boxed(argv: Sequence[str], cost: dict[str, float], *, root: Path, outcome: Path, wall_s: int) -> list[str]:
    """*argv* (the sync that builds) run in the box at *cost* within *wall_s*, admitted within :data:`BUILD_WAIT_S`."""
    what = f'dep build:{run_owner(root)}'
    return command(argv, cost, wall_s, BUILD_WAIT_S, key=f'dep:{root}', what=what, outcome=outcome)


def build_admitted(root: Path) -> bool:
    """Whether the box holds the claim of *root*'s native dependency build (:func:`build_boxed`): admitted, working."""
    want = root.resolve()
    return any(one.key.startswith('dep:') and Path(one.key[4:]).resolve() == want for one in holdings())


def learn_build(repo: str, record: Path, source: str, *, profile: str = '') -> str | None:
    """Keep what the box measured of the build of *source* under *profile*; why it did not build, or ``None``.

    The first build of a *source* is the repo's cold measure too. A memory kill is learned so that the retry claims at
    least :data:`BUILD_MEM_GB`, never the claim it died at (v1 forge #1 73445); it is a guess, which the first build
    that completes replaces (2026-12-27: a build killed after 11 s asked 8 GB of every later one, and ninety that
    peaked under 2.3 GB could not lower it, so no small box was admitted). A wall
    kill is its caller's to learn and name (:meth:`dev_lab.dev._dep_build.NativeBuild.refusal`): it knows the tree,
    the cores and the wall it claimed.
    """
    ended = read_ended(record)
    if isinstance(ended, Refused) and (never_fits(str(ended)) or OUT_OF_REACH in str(ended)):
        return f'the box can never admit the native build here: {ended}. {_door(repo, source, profile)}'
    if isinstance(ended, Refused):
        return (
            f'the box did not admit the native build within {BUILD_WAIT_S:.0f} s (its bound): {ended}. '
            f'`python -m lab_commons.box claims` names what holds the room; re-issue when it drains.'
        )
    if not isinstance(ended, ProcessEnd):
        return f'the box crashed: it left no record at {record} of how the native build ended'
    killed = ended.reason == 'memory'  # died at its claim: record_run grows what it is told, the claim adds headroom
    if ended.peak_mem_bytes > 0 and repo and (killed or ended.returncode == 0):  # a failed compile measures no build
        # a kill at a trifle still asks the cold floor of the retry; a completed build asks what it took
        peak_gb = max(ended.peak_mem_bytes / GB, killed * BUILD_MEM_GB / learned.BOX_HEADROOM / learned.OOM_GROWTH)
        run = learned.Run(peak_gb, ended.cpu_s, max(ended.wall_s, 1e-3))
        warm_key, cold_key = _build_keys(source, profile)
        cold = learned.run_of(repo, BUILD_PRODUCER, cold_key)
        new = learned.run_of(repo, BUILD_PRODUCER, warm_key) is None or bool(_guesses(repo, warm_key))
        if killed or (new and (cold is None or _guesses(repo, cold_key) or peak_gb > cold.peak_mem_gb)):
            learned.record_run(repo, BUILD_PRODUCER, cold_key, run, ended=ended.reason)
        learned.record_run(repo, BUILD_PRODUCER, warm_key, run, ended=ended.reason)
    if killed:
        return (
            f'the box killed the native build at its memory claim ({ended.peak_mem_bytes / GB:.1f} GB): the next '
            f'sync claims more (learned); re-issue it.'
        )
    return None


def build_env(cost: dict[str, float]) -> dict[str, str]:
    """The environment that makes a sync's native build run at the cores *cost* declared (declared == used)."""
    return {JOBS_ENV: str(int(cost['cpu']))} if cost else {}


def unboxed(cargo_command: str) -> bool:
    """Whether ``cargo <cargo_command>`` runs as is: it compiles nothing, a claim holds the tree, or no enforcer."""
    return cargo_command in LIGHT or inside_a_claim() or sys.platform in UNENFORCED_PLATFORMS


def boxed(
    argv: Sequence[str],
    cargo_command: str,
    *,
    root: Path,
    queue_s: float,
    outcome: Path,
    cost: dict[str, float] = CARGO_COST,
) -> tuple[list[str], Path | None]:
    """*argv* (``cargo <cargo_command> ...``) run in the box at *cost* (:func:`cargo_cost`), and the record to read.

    An :func:`unboxed` command runs *argv* as is (record ``None``); otherwise ``-j`` is *cost*'s cores -- the claim,
    never more (v1 #1278) -- admitted within *queue_s*.
    """
    if unboxed(cargo_command):
        return list(argv), None
    at = list(argv).index(cargo_command) + 1
    run = [*argv[:at], '-j', str(int(cost['cpu'])), *argv[at:]]
    what = f'cargo {cargo_command}:{run_owner(root)}'
    return command(run, cost, CARGO_WALL_S, queue_s, key=f'cargo:{root}', what=what, outcome=outcome), outcome


#: What a crash cargo printed as the run died at the claim is: the box's memory cap, never the toolchain's fault.
#: The job object caps COMMIT, so the child's next allocation, stack growth or page-in fails where it stands and
#: rustc, a linker or a build script dies of it before the box's kill lands (2026-12-15: ``clippy`` on a pyo3 crate
#: printed a bus error at its 3.0 GB claim).
CAP_CRASH: Final = (
    'any crash cargo printed with it (a bus error, an access violation, STATUS_IN_PAGE_ERROR, "memory allocation '
    'failed", a build script or linker dying) is that cap refusing a commit, not a toolchain fault'
)

#: The words of the box's refusal of a claim that cannot start even once every claim ends (memory used outside it).
OUT_OF_REACH: Final = 'OUT OF REACH'

#: The door for a native build this box can never hold (v1 #705 c162294): waiting cannot open it, so the seat reads
#: native evidence where it is produced, or hands the native step to a seat whose box holds it.
NO_NATIVE_HERE_DOOR: Final = (
    'Waiting cannot help on this box. Door: push, and read the native verdict from the forge part tests/rust '
    '(VERDICTS-FROM-THE-FORGE); for a native step you must run, ask a native-capable seat CC (D632); stop '
    're-queuing the build here with `python -m dev_lab.dev.nativelane off <root>` (a source-only lane); or install '
    'the forge-published wheel instead of building: `[tool.dev_lab.native] prebuilt = true` in pyproject.toml '
    '(dev-lab #1774).'
)

#: The words the box's at-once refusal carries (:func:`lab_commons.box.ledger.claim`): a claim it can NEVER admit.
NEVER_FITS: Final = 'larger than this box'


def forge_door(crate: str | None = None) -> str:
    """The line a local refusal of a TEST run appends (D632): a refused test run is not a block -- the forge runs it."""
    return (
        'this box does not need to run tests: tests run on the forge -- push, post READY, and read the '
        f'tests/<part> verdict; the only local check worth running is `cargo check -p {crate or "<crate>"} --tests` '
        'for the crates you touched (D632)'
    )


def never_fits(text: str) -> bool:
    """Whether *text* (a refusal, or a cut quoting one) names a claim the box can never admit: waiting cannot help."""
    return NEVER_FITS in text


def refused(record: Path | None) -> tuple[str, ...]:
    """Why the box did not run or cut the command recorded at *record*, naming the holder; empty when it ran out."""
    if record is None:
        return ()
    ended = read_ended(record)
    if isinstance(ended, Refused):
        door = '`python -m lab_commons.box claims` names what holds the room; re-issue when it drains'
        if never_fits(str(ended)):
            door = (
                'a retry cannot admit it: the claim exceeds what this box can ever hold -- size the claim to the box '
                '(heavybox.jobs caps cargo at the usable cores: relock a dev-lab that has it) or run on a producer '
                'whose box is larger'
            )
        elif OUT_OF_REACH in str(ended):
            door = (
                'target one crate (`-p <crate> --lib`) and run it through `verify -- <paths>`, or declare the heavy '
                'job as a `[tool.dev_lab.requests.<name>]` row with `mem = "<n> GiB"` (dev_lab.dev.forgerequest); '
                f'{door}'
            )
        return (f'NOT RUN -- it never ran: the box did not admit it: {ended}; {door}',)
    if ended is None:
        return (f'the box crashed: it left no record at {record} of how cargo ended',)
    if ended.reason == 'memory':
        why = (
            f'the box killed cargo at its declared memory claim (peak {ended.peak_mem_bytes / GB:.1f} GB); '
            f'{CAP_CRASH}; '
            f'memory held now: {_memory_holders()}; `python -m lab_commons.box claims` names the '
            f'room -- re-issue when it drains, the next run claims more (learned)'
        )
        return (why,)
    if ended.killed:
        return (f'the box cut cargo at its {CARGO_WALL_S} s wall ({ended.reason}); a stuck build, see its output',)
    return ()


def memory_killed(record: Path) -> bool:
    """Whether the box ended the run recorded at *record* AT its declared memory claim (a retry's cue)."""
    ended = read_ended(record)
    return isinstance(ended, ProcessEnd) and ended.reason == 'memory'


def _memory_holders() -> str:
    """Every live claim holding memory on the box, ``what (pid N) holds X GB``; ``nothing`` when none."""
    held = [f'{one.what} (pid {one.pid}) holds {one.mem_bytes / GB:.1f} GB' for one in holdings() if one.mem_bytes]
    return '; '.join(held) or 'nothing on the ledger'
