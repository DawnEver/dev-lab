"""THE VERIFY DOOR'S BOX CLAIM: a selection's pytest step runs IN THE BOX, at a declared, enforced claim.

Every run on a machine declares its demand on the one box ledger and is held to it (:mod:`lab_commons.box`,
user ruling 2026-10-14) and declares only the cores it uses (user ruling 2026-10-15). A selection declares
:func:`selection_demand` of :func:`selection_workers` -- the ONE number its pytest ``-n`` is built from, one
core when it runs serial -- the MEMORY ITS FILES MEASURED (:func:`selection_mem_gb`, D4/D5: each worker at the
worst selected file's peak from the forge-derived learned table, an unmeasured file at its siblings' median)
and :data:`SELECTION_WALL_S`, and
:func:`boxed` spells its pytest argv through :func:`lab_commons.box.command`, so the box admits it
within the caller's queue ceiling and kills it past its claim. A tree the box already holds (its
``INSIDE_ENV`` naming a LIVE claim, :func:`lab_commons.box.inside_a_claim`; e.g. a producer serve spawned) is
NOT boxed again: it is already held to its claim, and runs
the workers that claim declared (:func:`claimed_width` of the box's ``CPU_ENV``).

:func:`ended_in_the_box` reads the box's RECORD back (``--outcome``, never the exit code, which is pytest's own):
a refusal means nothing ran (raised, so the door reports INCONCLUSIVE naming the holder), a kill means the
run was cut short and no record means the box itself crashed (each a truncation). While the box queues the run,
:func:`announced_queue` says whom it waits for and until when, at least once a minute: no wait is silent.
"""

from __future__ import annotations

import hashlib
import importlib.util
import itertools
import math
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lab_commons.box import CPU_ENV, GB, Capacity, Holding, ProcessEnd, Refused, command, inside_a_claim, read_ended
from lab_commons.box.ledger import holdings
from lab_commons.box.supply import Reading, room
from lab_commons.compute import learned
from lab_commons.compute.model import Demand, Resources
from lab_commons.dimensions import EXCLUSIVE, GPU, NPU
from lab_commons.file_io import read_toml
from lab_commons.log import emit
from lab_commons.quantity import Renamed, parse, refuse_renamed

from dev_lab.dev.family import declared_table
from dev_lab.dev.forgedemand import refresh_checkout
from dev_lab.dev.gitdirs import run_owner
from dev_lab.dev.platformparts import origin_url

__all__ = [
    'ARGV_BOUND',
    'AT_CLAIM_SHARE',
    'MEASURE_WAIT_S',
    'QUEUE_NOTICE_S',
    'SELECTION_WALL_S',
    'UNENFORCED_PLATFORMS',
    'WAIT_S',
    'announced_queue',
    'box_what',
    'boxed',
    'claimed_mem_gb',
    'claimed_width',
    'declared_wall_s',
    'declared_worker_gb',
    'ended_in_the_box',
    'free_room',
    'holders_line',
    'learn_ended',
    'selection_demand',
    'selection_files',
    'selection_mem_gb',
    'selection_needs',
    'selection_producer',
    'selection_width',
    'selection_workers',
    'serial_width',
    'wall_of',
    'xdist_installed',
]

#: The ceiling on a SELECTION's wait for the box and its environment, in seconds: a developer's measure must
#: never block development, so a held box is a fast refusal naming the holder, not a queue.
MEASURE_WAIT_S: Final = 60.0

#: The ceiling on the PRODUCER's wait for its environment seat, in seconds (its box claim is serve's).
WAIT_S: Final = 1800.0

#: The platforms ``lab_commons.box`` has no enforcer on (it refuses there), where a selection runs UNBOXED:
#: no claim, no ledger row, no kill, its width the repo's own, judged by pytest's exit alone. Only the macOS
#: CI row lands here, and it runs on push only (D84) on a single-tenant hosted VM with no ledger to share.
UNENFORCED_PLATFORMS: Final = frozenset({'darwin'})

#: The wall a selection declares, in seconds: killed past it.
SELECTION_WALL_S: Final = 3600  # the default; a repo declares its own as [tool.dev_lab.verify] wall (declared_wall_s)
#: Unit-suffixed keys retired by the 2026-11-25 ruling (a value carries its unit), refused with their new line.
_UNIT_RENAMED: Final = {'wall_s': Renamed('wall', 's'), 'worker_mem_gb': Renamed('worker_mem', 'GiB')}


#: The spellings of an explicit pytest-xdist width, and the ones that mean "as many as the box".
_WIDTH_FLAGS: Final = ('-n', '--numprocesses')
_AUTO: Final = frozenset({'auto', 'logical'})


def xdist_installed() -> bool:
    """Whether this interpreter -- the one the step's pytest runs in -- can run workers at all."""
    return importlib.util.find_spec('xdist') is not None


def _explicit_width(argv: Sequence[str]) -> str | None:
    """The width *argv* names itself (last one wins, as in pytest), ``'0'`` for ``-p no:xdist``, else ``None``."""
    width = None
    for index, arg in enumerate(argv):
        following = argv[index + 1] if index + 1 < len(argv) else None
        if arg in _WIDTH_FLAGS:
            width = following
        elif arg.startswith('--numprocesses='):
            width = arg.partition('=')[2]
        elif arg.startswith('-n'):  # '-n' itself is a _WIDTH_FLAGS token above
            width = arg[2:]
        elif (arg == '-p' and following == 'no:xdist') or arg == '-pno:xdist':
            return '0'
    return width


def free_room(capacity: Capacity) -> Resources:
    """The box's FREE room now beside the ledger's claims (:func:`lab_commons.box.supply.room`, the one formula)."""
    held = holdings()
    return room(capacity, held, Reading.now([one.pid for one in held]))


def selection_width(room: Resources, *, files: int, per_gb: float, ceiling: float | None = None) -> int:
    """The workers a selection of *files* (``0``: unknown) runs in *room*: one a file, at most its cores.

    A MEASURED *room* whose cores reach the box's whole admissible *ceiling* (:attr:`Capacity.cpu`) takes one
    less (never under one): a width asking every core is admitted only by another perfectly idle reading, and
    dev-lab #1882 tests/base queued 30 min asking 3 of 3 against 2.91 then 2.995 free. ``None``: no reading
    (a declared size), so the room's cores stand.

    No fixed cap: :func:`~lab_commons.compute.learned.fit_width` of the *room*'s cores, narrowed by its memory
    at *per_gb* a worker -- memory is the binding constraint, the cores only the ceiling. Measured 2026-11-10:
    a fixed cap of 4 held a 24-core / 63 GB box to 4 workers with its CPU at ~15-20 %.
    """
    cores = max(1, math.floor(room['cpu']))
    if ceiling is not None and cores >= math.floor(ceiling):
        cores = max(1, math.floor(ceiling) - 1)
    return learned.fit_width(min(cores, files or cores), cpu=cores, mem_gb=room['mem_gb'], per_gb=per_gb)


def selection_workers(
    argv: Sequence[str], free: Resources, *, files: int, per_gb: float, xdist: bool, ceiling: float | None = None
) -> tuple[int, list[str]]:
    """The workers *argv*'s pytest runs, and the ``-n`` to append so it runs exactly that many.

    The caller's own width is honored as given; else (and for ``auto``) xdist runs :func:`selection_width`
    of the *free* room, and without xdist the step is one interpreter: ``0``.
    """
    fit = selection_width(free, files=files, per_gb=per_gb, ceiling=ceiling)
    if not xdist:
        return 0, []
    given = _explicit_width(argv)
    if given is None:
        return fit, ['-n', str(fit)]
    return (fit if given in _AUTO else int(given)), []


def selection_files(root: Path, argv: Sequence[str]) -> tuple[str, ...]:
    """The test FILES *argv* selects, as root-relative posix paths.

    A file or node id names itself, a directory every ``test_*.py`` under it; naming nothing is the
    whole ``tests`` tree.
    """
    named = [root / arg.split('::', 1)[0] for arg in argv if not arg.startswith('-')]
    paths = [path for path in named if path.is_dir() or (path.is_file() and path.suffix == '.py')]
    if not paths and (root / 'tests').is_dir():
        paths = [root / 'tests']
    found = {one for path in paths for one in ((path,) if path.is_file() else path.rglob('test_*.py'))}
    return tuple(sorted(one.relative_to(root).as_posix() for one in found))


def selection_mem_gb(repo: str, files: Sequence[str], workers: int, *, declared_gb: float = 0.0) -> float:
    """The memory a selection's tree declares: each worker at the worst file's peak times the box headroom.

    The peaks are the forge's (:mod:`dev_lab.dev.forgedemand`); an unmeasured file is priced at its
    siblings' median (:meth:`~lab_commons.compute.measured.Measured.prior_mb`), and a repository nothing was
    ever measured for at :class:`~lab_commons.hpc.config.Cost`'s per-task floor. A per-file peak is what one
    SMALL item reached, and one process running many files holds more: a selection that ran before is also
    priced at its own whole-tree peak (:func:`learn_ended`) times the headroom -- one the box killed for
    memory at twice the limit it died at -- whichever is larger. Never under *declared_gb*
    (:func:`declared_worker_gb`) a worker times the headroom: the price where nothing was learned.
    """
    ran = learned.run_of(repo, selection_producer(files), ())
    priced = learned.selection_gb(repo, files, workers, whole_gb=0.0 if ran is None else ran.peak_mem_gb)
    return max(priced, round(max(1, workers) * declared_gb * learned.BOX_HEADROOM, 3))


def declared_wall_s(root: Path) -> int:
    """``[tool.dev_lab.verify] wall``: the repo's selection wall in seconds; :data:`SELECTION_WALL_S` when undeclared.

    One hard-coded wall killed a repo whose full selection outgrew it every night (learn-lab, 2026-11-18); the
    repository is the one place both a CI run and a forge host read, so it declares its own.

    Raises:
        ValueError: the key is present and is not a positive duration (``wall = "2 h"``).

    """
    manifest = root / 'pyproject.toml'
    table = declared_table(read_toml(manifest), 'verify', {}) if manifest.is_file() else {}
    return wall_of(table, manifest)


def wall_of(table: Mapping[str, object], where: object) -> int:
    """The ``wall`` of one ``[tool.dev_lab.verify]`` *table* (read at *where*) in whole seconds, else the default."""
    refuse_renamed(f'[tool.dev_lab.verify] in {where}:', table, _UNIT_RENAMED)
    if 'wall' not in table:
        return SELECTION_WALL_S
    return math.ceil(parse(f'[tool.dev_lab.verify] in {where}: wall', table['wall'], 'duration', positive=True))


def declared_worker_gb(root: Path) -> float:
    """``[tool.dev_lab.verify] worker_mem``: one worker's MEASURED peak (a size), in GiB, ``0.0`` when undeclared.

    D101: a hosted runner holds no learned table (it lives beside the machine config, never in a checkout,
    and no CI step carries it), so every worker there was priced at :class:`~lab_commons.hpc.config.Cost`'s
    1 GB floor and the width filled the runner -- a consumer repo's windows row ran 2 workers, stalled ~400 tests
    in and died ``0xC0000017`` (out of memory) at 3600 s. The repository is the one place a CI run can read,
    so it declares the peak its last run measured, and :func:`selection_mem_gb` prices each worker at it.

    Raises:
        ValueError: the key is present and is not a size (``worker_mem = "4 GiB"``).

    """
    manifest = root / 'pyproject.toml'
    table = declared_table(read_toml(manifest), 'verify', {}) if manifest.is_file() else {}
    refuse_renamed(f'[tool.dev_lab.verify] in {manifest}:', table, _UNIT_RENAMED)
    if 'worker_mem' not in table:
        return 0.0
    return parse(f'[tool.dev_lab.verify] in {manifest}: worker_mem', table['worker_mem'], 'size') / GB


def selection_producer(files: Sequence[str]) -> str:
    """The learned-table producer name of the selection *files*: one per distinct set of files."""
    return 'verify:' + hashlib.sha256('|'.join(sorted(files)).encode()).hexdigest()[:16]


#: The share of its memory claim a nonzero exit's peak must reach to have died OUT OF MEMORY at that claim. On
#: Windows the job's commit limit fails an allocation rather than the box killing the tree, so an xdist worker
#: dies ('node down: Not properly terminated') and the record says ``exit`` (c163894, a 1.453 GB claim).
AT_CLAIM_SHARE: Final = 0.9


def claimed_mem_gb(argv: Sequence[str]) -> float:
    """The ``--mem-gb`` a boxed *argv* (:func:`lab_commons.box.command`) claims; ``0.0`` unboxed."""
    for flag, value in itertools.pairwise(argv):
        if flag == '--':
            break
        if flag == '--mem-gb':
            return float(value)
    return 0.0


def learn_ended(root: Path, argv: Sequence[str], record: Path | None, *, claim_gb: float = 0.0) -> tuple[str, ...]:
    """Keep what the box measured of this selection's whole tree, by how it ended; the out-of-memory cause, named.

    ``record_run`` prices only an exit and a memory kill (a floor that grows): a run the wall cut stopped
    mid-climb teaches nothing, so it never refuses the next measure for memory it was never shown to need. A
    nonzero exit whose peak reached :data:`AT_CLAIM_SHARE` of its *claim_gb* died out of memory AT that claim
    (a worker's allocation failed under the limit): it is learned as a memory kill, so the next claim is the next
    size, and returned as the truncation naming the size and the doors.
    """
    ended = None if record is None else read_ended(record)
    if not isinstance(ended, ProcessEnd) or ended.peak_mem_bytes <= 0:
        return ()
    peak_gb = ended.peak_mem_bytes / GB
    failed = ended.reason == 'exit' and ended.returncode != 0
    starved = failed and claim_gb > 0 and peak_gb >= AT_CLAIM_SHARE * claim_gb
    run = learned.Run(max(peak_gb, claim_gb) if starved else peak_gb, ended.cpu_s, max(ended.wall_s, 1e-3))
    files = selection_files(root, argv)
    repo, producer = _repo(root), selection_producer(files)
    learned.record_run(repo, producer, (), run, ended=learned.MEMORY_KILLED if starved else ended.reason)
    if not starved:
        return ()
    nxt = selection_mem_gb(repo, files, 1)
    why = (
        f'pytest ran out of memory at {claim_gb:g} GiB: it exited {ended.returncode} at a peak of {peak_gb:.3f} GiB '
        f'of that claim (an xdist worker that died "node down" here died of it, collection included). Learned: the '
        f'next run claims {nxt:g} GiB. Door: re-run verify (it asks the next size), or declare the measured peak '
        f'in pyproject.toml [tool.dev_lab.verify] worker_mem = "<size> GiB".'
    )
    return (why,)


def claimed_width(argv: Sequence[str], cpu: str | None, *, xdist: bool) -> list[str]:
    """The ``-n`` a pytest INSIDE a claim appends so it runs the *cpu* cores the claim declared (declared == used).

    Appended last, it wins over a configured width -- a repository's ``-n auto`` is the whole box, not the claim.
    Nothing without xdist, for a serial ``-p no:xdist``, or for a claim that names no cores.
    """
    if not xdist or cpu is None or _explicit_width(argv) == '0':
        return []
    return ['-n', cpu]


def selection_demand(workers: int, mem_gb: float, needs: frozenset[str] = frozenset()) -> Demand:
    """A selection's box claim: one core per worker (one when serial), its measured memory, a device per kind it needs.

    Each accelerator kind in *needs* (``gpu``, ``npu``: :mod:`lab_commons.dimensions`) is one whole device (a GPU
    taken exclusive) on the claim, which the box grants and names to the run (``CUDA_VISIBLE_DEVICES``); a box
    that cannot read its devices refuses it, naming why (dev-lab #1005: a ``gpu`` part asked none and ran with none).
    """
    devices = {kind: 1 for kind in (GPU.name, NPU.name) if kind in needs}
    if GPU.name in devices:  # a part states no GPU memory, so it takes its GPU whole (the box's EXCLUSIVE)
        devices[EXCLUSIVE] = 1
    return Demand({'cpu': max(1, workers), 'mem_gb': mem_gb, **devices})


def selection_needs(argv: Sequence[str]) -> frozenset[str]:
    """The markers every ``-m`` expression in *argv* REQUIRES: its positive ``and`` terms (a part's need-set).

    A part selects as ``gpu and not vendor`` (:func:`lab_commons.hpc.needsets.selecting`); a term under ``not``,
    or any expression with ``or`` or parentheses, requires nothing.
    """
    found: set[str] = set()
    for flag, expression in itertools.pairwise(argv):
        if flag != '-m' or ' or ' in f' {expression} ' or '(' in expression:
            continue
        found.update(term.strip() for term in expression.split(' and ') if not term.strip().startswith('not '))
    return frozenset(found - {''})


#: The longest command line a run is spelled on, in characters; past it the selected arguments go through pytest's
#: ``@file``. Windows refuses past 32767 (2026-12-16: ``--changed`` over 830 tests, WinError 206).
ARGV_BOUND: Final = 8000


def boxed(
    root: Path, argv: list[str], *, queue_s: float, outcome: Path, args: tuple[str, ...] = ()
) -> tuple[list[str], Path | None]:
    """:func:`_boxed` *argv*, its run of *args* moved into pytest's ``@file`` (one per line) past :data:`ARGV_BOUND`.

    The box sizes the run from the full *argv*; the file lands beside *outcome* (``.args.log``), one run, one verdict.
    """
    run, record = _boxed(root, argv, queue_s=queue_s, outcome=outcome)
    width, n = len(args), len(run)
    at = next((i for i in range(n - width, -1, -1) if width and run[i : i + width] == list(args)), None)
    if at is None or len(' '.join(run)) <= ARGV_BOUND:
        return run, record
    listed = outcome.with_suffix('.args.log')
    listed.write_text(''.join(f'{argument}\n' for argument in args), encoding='utf-8')
    return [*run[:at], f'@{listed}', *run[at + width :]], record


def _boxed(root: Path, argv: list[str], *, queue_s: float, outcome: Path) -> tuple[list[str], Path | None]:
    """*argv* run in the box at :func:`selection_demand` of the workers it runs, and its record.

    The ``-n`` it appends and the cores it declares are ONE number (:func:`selection_workers`). The record
    is *outcome* when the box runs it, ``None`` for a tree the box already holds (not reboxed) or a platform
    in :data:`UNENFORCED_PLATFORMS` (run unboxed).
    """
    if sys.platform in UNENFORCED_PLATFORMS:
        emit(f'verify: box unenforced on {sys.platform}; the step runs unboxed', err=True)
        return argv, None
    if inside_a_claim():
        return [*argv, *claimed_width(argv, os.environ.get(CPU_ENV), xdist=xdist_installed())], None
    size = Capacity.read()
    refresh_checkout(root)
    repo, files = _repo(root), selection_files(root, argv)
    declared = declared_worker_gb(root)
    per = selection_mem_gb(repo, files, 1, declared_gb=declared)
    workers, width = selection_workers(
        argv, free_room(size), files=len(files), per_gb=per, xdist=xdist_installed(), ceiling=size.cpu
    )
    demand = selection_demand(
        workers, selection_mem_gb(repo, files, workers, declared_gb=declared), selection_needs(argv)
    )
    run = [*argv, *width]
    return command(
        run,
        demand,
        declared_wall_s(root),
        queue_s,
        key=f'verify:{root}',
        what=box_what(root),
        outcome=outcome,
        capacity=size,
    ), outcome


def box_what(root: Path) -> str:
    """The name *root*'s verify claims and queues under on the box ledger."""
    return f'verify:{run_owner(root)}'


#: The longest a queued verify stays silent, in seconds: it says whom it waits for at least this often.
QUEUE_NOTICE_S: Final = 60.0


def _when(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='seconds')


def holders_line(held: Sequence[Holding], *, mine: str) -> str:
    """Who holds the box besides *mine*, the first to free its room first: ``what (pid N) until <time>, ...``.

    This process's own claims are never named: its in-flight seat (:func:`dev_lab.dev.inflight.run_once`) waits on
    the very run that queues, and the box already counts only their use against its ask (dev-lab #1882).
    """
    others = sorted((h for h in held if h.what != mine and h.pid != os.getpid()), key=lambda h: h.deadline)
    named = ', '.join(f'{h.what} (pid {h.pid}) until {_when(h.deadline)}' for h in others)
    return named or 'no claim on the ledger (the room is held outside it)'


@contextmanager
def announced_queue(
    what: str,
    queue_s: float,
    *,
    every_s: float = QUEUE_NOTICE_S,
    read: Callable[[], Sequence[Holding]] = holdings,
) -> Generator[None]:
    """Say, every *every_s* while *what* waits in the box queue, whom it waits for and when it gives up.

    The box's own ``_wait`` prints once (STUCK AT THE HEAD) and then nothing until its refusal: an agent read
    that silence as a run. Admission is read off the ledger (a NEW claim named *what*), never off the child's text.
    """
    gives_up = time.time() + queue_s
    stop = threading.Event()
    try:  # a claim of the same name already held (a sibling run of this tree) is not this run's admission
        before: set[int] | None = {h.id for h in read() if h.what == what}
    except OSError, sqlite3.Error:
        before = None

    def watch() -> None:
        if before is None:
            return
        while not stop.wait(min(every_s, 10.0)) and time.time() < gives_up:
            try:
                held = read()
            except OSError, sqlite3.Error:
                return
            if any(h.what == what and h.id not in before for h in held):
                return
            emit(
                f'verify: QUEUED for the box -- {what} waits for {holders_line(held, mine=what)}; '
                f'it gives up at {_when(gives_up)}',
                err=True,
                flush=True,
            )

    thread = threading.Thread(target=watch, name='verify-queue', daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)


def _repo(root: Path) -> str:
    try:
        return origin_url(root)
    except OSError:  # no origin is no learned table, never a crashed verify
        return ''


def ended_in_the_box(record: Path | None) -> tuple[str, ...]:
    """Why the box ended the step it recorded at *record*, as a truncation; raises :class:`Refused` when it never ran.

    ``None`` is a step the box did not run (already inside a claim): pytest's own code judges it.
    """
    if record is None:
        return ()
    ended = read_ended(record)
    if isinstance(ended, Refused):
        raise ended
    if ended is None:
        return (f'the box crashed: it left no record at {record} of how pytest ended',)
    if ended.killed:
        return (f'the box killed pytest past its declared memory or wall ({ended.reason})',)
    return ()


def serial_width() -> list[str]:
    """The ``-n 0`` the serial stage appends (:mod:`dev_lab.dev.serialpass`): last, so it wins over a configured width.

    ``-n 0`` and not ``-p no:xdist``: a repository whose ``addopts`` carries ``-n`` would reject the flag without the
    plugin. :func:`selection_workers` reads it as the caller's own width, so the claim is one core.
    """
    return ['-n', '0'] if xdist_installed() else []
