"""THE BOXED CARGO DOOR: an agent's own ``cargo test|build|clippy|bench|run`` claims the box like verify's steps.

Consumer #705 (comment 101384): a bare ``cargo test -j 2 --release -p <crate> --lib`` from a lane held 17.6 GB
outside the box ledger and starved every verify on the machine; only verify's cargo steps claimed the box. The
``BOXED-CARGO`` deny row refuses the bare line and names this door, which runs it at the price
:func:`dev_lab.dev.heavybox.cargo_cost` learned for the crate (the declared cold cost until one is measured), at the
cores it claims -- the agent's own ``-j`` gives way to the claim -- and teaches the box what it ran at. ``cargo fmt``
is :data:`~dev_lab.dev.heavybox.LIGHT` and runs as spelled. A machine binding ``[storage.roots] build`` (a full
checkout volume, a Windows workstation: os error 112) has the build land there (:func:`targeted`). Usage::

    python -m dev_lab.dev.cargobox -- cargo test --release -p <crate> --lib -- <filter>
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import lab_commons.launch as _door
from lab_commons.box import Refused, read_ended
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import buildidentity, cargoincremental, gitdirs, harness, heavybox, storage
from dev_lab.dev.devdeclared import native_build_env
from dev_lab.dev.platformparts import origin_url

__all__ = [
    'again',
    'asked_jobs',
    'fitted',
    'main',
    'manifest',
    'priced',
    'priced_as',
    'scaled',
    'spelled',
    'targeted',
    'taught',
    'unjobbed',
]

_USAGE = 'usage: python -m dev_lab.dev.cargobox -- cargo <command> [args...]'


def asked_jobs(args: Sequence[str], env: Mapping[str, str] | None = None) -> int | None:
    """The jobs asked for: the caller's ``-j``/``--jobs`` before cargo's ``--``, its ``CARGO_BUILD_JOBS``, the host's.

    Cargo reads the first two, the flag first; the claim scales with any (:func:`scaled`), so a smaller count asks
    less. The host's is the ``CARGO_BUILD_JOBS`` of its declared ``native_build_env``: a host ruled to one compile job
    is ruled so for a ``cargo check`` too (2027-01-02: it ran at two). ``None``: nobody says.
    """
    for at, one in enumerate(args):
        if one == '--':
            break
        if one in {'-j', '--jobs'} and at + 1 < len(args) and args[at + 1].isdigit():
            return int(args[at + 1])
        if one.startswith('--jobs=') and one[7:].isdigit():
            return int(one[7:])
        if one.startswith('-j') and one[2:].isdigit():
            return int(one[2:])
    return harness.cargo_jobs(env) or harness.cargo_jobs(native_build_env())


def unjobbed(args: Sequence[str]) -> list[str]:
    """*args* without the caller's ``-j``/``--jobs`` before cargo's own ``--``: the box re-spells it."""
    kept: list[str] = []
    rest = list(args)
    while rest:
        one = rest.pop(0)
        if one == '--':
            return [*kept, one, *rest]
        if one in {'-j', '--jobs'}:
            rest = rest[1:]
        elif not (one.startswith('--jobs=') or (one.startswith('-j') and one[2:].isdigit())):
            kept.append(one)
    return kept


def scaled(cost: dict[str, float], jobs: int) -> dict[str, float]:
    """*cost* (learned at its own ``cpu`` jobs) claimed at *jobs*: a base plus *jobs* times the per-job memory.

    The base is :data:`~dev_lab.dev.heavybox.CARGO_FLOOR_GB` (cargo and the link that do not widen with ``-j``).
    """
    base = heavybox.CARGO_FLOOR_GB
    per_job = max(0.0, cost['mem_gb'] - base) / max(1.0, cost['cpu'])
    return {**cost, 'cpu': float(jobs), 'mem_gb': round(base + jobs * per_job, 3)}


def fitted(cost: dict[str, float], asked: int | None, usable_gb: float) -> tuple[dict[str, float] | None, str]:
    """The claim to run at within *usable_gb* (the reach), and what to say; ``None`` and the refusal when none fits.

    An *asked* job count is kept exactly; the default (*cost*'s cores) lowers to the largest ``-j`` that fits, down
    to 1. The claim is never above *usable_gb*: past it the box could never admit it, so it is refused NOW naming
    the cause and the doors, never left to wait for a drain that cannot free memory held outside the ledger.
    """
    top = asked or int(cost['cpu'])
    for jobs in range(top, 0, -1):
        claim = scaled(cost, jobs)
        if claim['mem_gb'] <= usable_gb:
            if jobs == top:
                return claim, ''
            if asked is None:
                return claim, (
                    f'cargobox: -j lowered from {top} to {jobs}: the claim at -j {top} '
                    f'({scaled(cost, top)["mem_gb"]:g} GB) exceeds usable memory {usable_gb:g} GB{_REACH}; '
                    f'-j {jobs} claims {claim["mem_gb"]:g} GB'
                )
            return None, (
                f'cargobox: refused -- the asked -j {asked} claims {scaled(cost, asked)["mem_gb"]:g} GB, which '
                f'exceeds usable memory {usable_gb:g} GB{_REACH}, so it could never be admitted (waiting would '
                f'not help); ask -j {jobs} or CARGO_BUILD_JOBS={jobs} (or omit both), or close what holds memory '
                f'outside the box ledger'
            )
    return None, (
        f'cargobox: refused -- even -j 1 claims {scaled(cost, 1)["mem_gb"]:g} GB, which exceeds usable memory '
        f'{usable_gb:g} GB{_REACH}, so it could never be admitted here; close what holds memory outside the box '
        f'ledger, run it as the forge tests/rust part, or take the compile check (CC <sha>, D632) from another '
        f'native-capable seat'
    )


#: What "usable" means in a refusal: the reach (:func:`dev_lab.dev.heavybox.reach_mem_gb`).
_REACH = (
    ' (free once every box claim ends, less the [reserve] margin: memory held outside the box ledger by editors, '
    'browsers and the OS counts against it)'
)


def manifest(args: Sequence[str], *, root: Path, cwd: Path) -> str:
    """The crate manifest the run builds, as learned: the named ``--manifest-path``, else the nearest ``Cargo.toml``."""
    if '--manifest-path' in args:
        return args[list(args).index('--manifest-path') + 1]
    for folder in (cwd, *cwd.parents):
        if (folder / 'Cargo.toml').is_file():
            return (folder / 'Cargo.toml').relative_to(root).as_posix()
        if folder == root:
            break
    return 'Cargo.toml'


def priced_as(args: Sequence[str], crate: str) -> str:
    """The key the run is priced and learned under: *crate* (the manifest), plus the verb and packages it selects.

    ``-p``/``--package`` before cargo's ``--`` narrows the build to those packages, so it is priced by its own
    measure, not the workspace's (v1 c165803: ``check -p <crate>`` asked 10.7 GB); ``--workspace``/``--all`` or no
    selection builds the whole manifest, under a key of its own when the verb links nothing
    (:data:`~dev_lab.dev.heavybox.UNLINKED`: a landing's ``check`` asked the 13.5 GB of the test binaries).
    """
    head = list(args[: list(args).index('--')] if '--' in args else args)
    command = _command(head)
    whole = f'{crate}#{command}' if command in heavybox.UNLINKED else crate
    if '--workspace' in head or '--all' in head:
        return whole
    picked: set[str] = set()
    for at, one in enumerate(head):
        if one in {'-p', '--package'} and at + 1 < len(head):
            picked.add(head[at + 1])
        elif one.startswith('--package='):
            picked.add(one[10:])
        elif one.startswith('-p') and one != '-p':
            picked.add(one[2:])
    if not picked:
        return whole
    return f'{crate}#{command} ' + ' '.join(f'-p {one}' for one in sorted(picked))


def priced(key: str, crate: str, *, repo: str, source: str) -> dict[str, float]:
    """The uncapped claim of the run learned under *key* (:func:`priced_as`) on *crate*, cold priced by its scope."""
    cold = heavybox.CARGO_PACKAGE_MEM_GB if ' -p ' in key else heavybox.CARGO_CHECK_MEM_GB
    cold = heavybox.CARGO_MEM_GB if key == crate else cold
    return heavybox.cargo_cost(repo=repo, crate=key, source=source, cap_gb=float('inf'), cold_gb=cold)


def targeted(args: Sequence[str], *, root: Path) -> list[str]:
    """*args* building into the machine's bound ``build`` root (``--target-dir`` after the subcommand), else as is.

    The caller's own ``--target-dir`` before cargo's ``--`` wins; an unbound machine keeps cargo's own target.
    """
    words = list(args)
    head = words[: words.index('--')] if '--' in words else words
    bound = storage.bound_root('build', root)
    command = _command(words)
    if bound is None or command is None or any(w == '--target-dir' or w.startswith('--target-dir=') for w in head):
        return words
    at = words.index(command) + 1
    return [*words[:at], '--target-dir', str(bound), *words[at:]]


def _command(args: Sequence[str]) -> str | None:
    """The cargo subcommand of *args*: the first word that is no option and no ``+toolchain``."""
    return next((one for one in args if not one.startswith(('-', '+'))), None)


#: The cargo subcommands that run tests: a local refusal of one is not a block (D632).
_TESTS = frozenset({'test', 'nextest', 'bench'})


def _package(args: Sequence[str]) -> str | None:
    """The crate named by ``-p``/``--package`` before cargo's own ``--``; ``None`` when none is named."""
    for at, one in enumerate(args):
        if one == '--':
            break
        if one in {'-p', '--package'} and at + 1 < len(args):
            return args[at + 1]
        if one.startswith('--package='):
            return one.partition('=')[2]
    return None


def taught(args: Sequence[str], cut: tuple[str, ...]) -> tuple[str, ...]:
    """*cut*, with the forge door appended when the refused command runs tests (:func:`heavybox.forge_door`)."""
    return (*cut, heavybox.forge_door(_package(args))) if _command(args) in _TESTS else cut


def _capped(cost: dict[str, float], usable_gb: float) -> str:
    """Why a kill of a claim lowered to fit the box is the box's cap, not the need, and the doors past it."""
    return (
        f'the claim ran at -j {int(cost["cpu"])} ({cost["mem_gb"]:g} GB), lowered to fit the usable {usable_gb:g} GB '
        f'(free once every box claim ends, less the machine file [reserve] margin, heavybox.reach_mem_gb); '
        f'the next run claims more '
        f'(a lower -j as it must; refused by name once even -j 1 cannot fit) -- or run it on a box with more '
        f'memory, as the forge tests/rust part; or drop debuginfo for this run (WS5-1: a 2.9 GB kill compiled in '
        f'2m26s): CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0'
    )


def spelled(args: Sequence[str], *, root: Path, cost: dict[str, float], outcome: Path) -> tuple[list[str], Path | None]:
    """``cargo <args>`` as the box runs it at *cost*, and the record to read (``None`` when it runs unboxed)."""
    run = ['cargo', *unjobbed(args)]
    return heavybox.boxed(run, _command(args) or '', root=root, queue_s=heavybox.WAIT_S, outcome=outcome, cost=cost)


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``cargo <args>`` in the box; its exit code, or the box's refusal by name."""
    words = list(sys.argv[1:] if argv is None else argv)
    args = words[words.index('--') + 1 :] if '--' in words else words
    args = args[1:] if args[:1] == ['cargo'] else args
    if _command(args) is None:
        emit(f'cargobox: refused -- no cargo command to run; {_USAGE}', err=True)
        return 2
    cwd = Path.cwd()
    root = gitdirs.checkout_of(cwd) or cwd
    try:
        repo = origin_url(root)
    except OSError, ValueError:
        repo = ''
    crate = manifest(args, root=root, cwd=cwd)
    source = buildidentity.identity((root / crate).parent)
    key = priced_as(args, crate)
    asked = asked_jobs(args)
    usable = heavybox.reach_mem_gb()
    learned = priced(key, crate, repo=repo, source=source)
    cost, said = fitted(learned, asked, usable)
    if said:
        emit(said, err=True)
    retried = False
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
        while cost is not None:
            outcome = Path(scratch) / f'outcome-{int(retried)}.json'
            code, record = _ran(args, root=root, cwd=cwd, cost=cost, outcome=outcome)
            if record is None:
                return code
            heavybox.learn_cargo(repo, record, key, source, jobs=cost['cpu'])
            if not (cut := heavybox.refused(record)):
                return code
            relearned = priced(key, crate, repo=repo, source=source)
            next_cost, said = (None, '') if retried else again(record, cost, asked, relearned)
            if next_cost is None:
                if said:
                    cut = (*cut, said)
                elif heavybox.memory_killed(record) and cost['mem_gb'] < learned['mem_gb']:
                    cut = (*cut, _capped(cost, usable))
                emit(f'cargobox: {"; ".join(taught(args, cut))}', err=True)
                return code or 1  # a refusal or a missing record never passes as the box's 0
            emit(f'cargobox: {"; ".join(cut)}; {said}', err=True)
            cost, usable, retried = next_cost, heavybox.reach_mem_gb(), True
    return 2


def _ran(
    args: Sequence[str], *, root: Path, cwd: Path, cost: dict[str, float], outcome: Path
) -> tuple[int, Path | None]:
    """Run ``cargo <args>`` in the box at *cost*: its exit code, and the box's record (``None`` when unboxed)."""
    run, record = spelled(targeted(args, root=root), root=root, cost=cost, outcome=outcome)
    code = _door.run(run, cwd=cwd, check=False).returncode
    if bound := cargoincremental.bound(root):
        emit(f'cargobox: {bound}', err=True)
    return code, record


def again(
    record: Path, cost: dict[str, float], asked: int | None, relearned: dict[str, float]
) -> tuple[dict[str, float] | None, str]:
    """The claim to re-run a refused or killed run at, and why; ``None`` and the door past it when it is not re-run.

    Both re-runs are the box's own resource decision, made once (the caller re-runs at most one time):

    - the box refused admission OUT OF REACH -- free memory moved below the reach read before it: the default
      ``-j`` lowers to the largest claim strictly under the refused one that fits the reach read now (an *asked*
      ``-j`` is the caller's, kept, and refused naming the doors);
    - the box killed the run at its memory claim -- a crash cargo printed is that cap
      (:data:`~dev_lab.dev.heavybox.CAP_CRASH`): it re-runs at the claim it just learned (*relearned*), when that
      rises above the one it died at and fits the reach.
    """
    ended = read_ended(record)
    if isinstance(ended, Refused) and heavybox.OUT_OF_REACH in str(ended):
        return _lowered(cost, asked)
    if heavybox.memory_killed(record):
        higher, _ = fitted(relearned, asked, heavybox.reach_mem_gb())
        if higher is not None and higher['mem_gb'] > cost['mem_gb']:
            return higher, (
                f'retrying once at the claim it learned: -j {int(higher["cpu"])}, {higher["mem_gb"]:g} GB '
                f'(it died at {cost["mem_gb"]:g} GB)'
            )
    return None, ''


def _lowered(cost: dict[str, float], asked: int | None) -> tuple[dict[str, float] | None, str]:
    """*cost* refused OUT OF REACH at admission, refitted strictly below itself to the reach now (:func:`again`)."""
    if asked is not None:
        return None, (
            f'the asked -j {asked} is kept: ask a lower -j (or omit it, and the box lowers it to fit), or run one '
            f'crate (-p <crate>) at a time'
        )
    lower, _ = fitted(cost, None, min(heavybox.reach_mem_gb(), cost['mem_gb'] - 1e-3))
    if lower is None:
        return None, 'even -j 1 cannot fit the free memory: run one crate (-p <crate>) at a time'
    return lower, (
        f'admission found less memory free than the reach read before it; -j lowered from {int(cost["cpu"])} to '
        f'{int(lower["cpu"])} ({lower["mem_gb"]:g} GB), re-running'
    )


if __name__ == '__main__':
    raise SystemExit(main())
