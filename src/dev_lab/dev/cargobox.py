"""THE BOXED CARGO DOOR: an agent's own ``cargo test|build|clippy|bench|run`` claims the box like verify's steps.

Consumer #705 (comment 101384): a bare ``cargo test -j 2 --release -p <crate> --lib`` from a lane held 17.6 GB
outside the box ledger and starved every verify on the machine; only verify's cargo steps claimed the box. The
``BOXED-CARGO`` deny row refuses the bare line and names this door, which runs it at the price
:func:`dev_lab.dev.heavybox.cargo_cost` learned for the crate (the declared cold cost until one is measured), at the
cores it claims -- the agent's own ``-j`` gives way to the claim -- and teaches the box what it ran at. ``cargo fmt``
is :data:`~dev_lab.dev.heavybox.LIGHT` and runs as spelled. Usage::

    python -m dev_lab.dev.cargobox -- cargo test --release -p <crate> --lib -- <filter>
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import lab_commons.launch as _door
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import buildidentity, gitdirs, heavybox
from dev_lab.dev.platformparts import origin_url

__all__ = ['declared_keys', 'main', 'manifest', 'spelled', 'unjobbed']

_USAGE = 'usage: python -m dev_lab.dev.cargobox -- cargo <command> [args...]'


def unjobbed(args: Sequence[str]) -> list[str]:
    """*args* without the caller's ``-j``/``--jobs`` before cargo's own ``--``: the claim alone sets the cores."""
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


def declared_keys(args: Sequence[str], crate: str) -> tuple[str, ...]:
    """Keys a declared cold claim may name for *args*: each ``-p``/``--package`` before cargo's ``--``, then *crate*."""
    words = list(args[: list(args).index('--')] if '--' in args else args)
    named = [words[at + 1] for at, one in enumerate(words[:-1]) if one in {'-p', '--package'}]
    named += [one.removeprefix('--package=') for one in words if one.startswith('--package=')]
    return (*named, crate)


def _command(args: Sequence[str]) -> str | None:
    """The cargo subcommand of *args*: the first word that is no option and no ``+toolchain``."""
    return next((one for one in args if not one.startswith(('-', '+'))), None)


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
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
        declared = heavybox.declared_gb(root, declared_keys(args, crate))
        cost = heavybox.cargo_cost(repo=repo, crate=crate, source=source, declared=declared)
        run, record = spelled(args, root=root, cost=cost, outcome=Path(scratch) / 'outcome.json')
        code = _door.run(run, cwd=cwd, check=False).returncode
        if record is None:
            return code
        heavybox.learn_cargo(repo, record, crate, source)
        if cut := heavybox.refused(record):
            emit(f'cargobox: {"; ".join(cut)}', err=True)
            return code or 1  # a refusal or a missing record never passes as the box's 0
    return code


if __name__ == '__main__':
    raise SystemExit(main())
