"""``python -m dev_lab.dev.storage {where|render|check|migrate|publish}`` -- the storage kinds of a checkout.

Where a kind (run output, venvs, worktrees, caches) of a repo lives is :func:`lab_commons.storage.root`; this
module is dev-lab's ONE adapter onto it (:func:`kind_root`, :func:`output_path`) plus the three doors:

* ``where [<kind>...]`` prints each kind's root for this checkout and whether it is bound.
* ``render [--to P]`` writes the rclone remotes this machine reaches -- the family's options plus each remote's
  secret, read ONLY from the remote's own declared ``credentials_file`` (placed there by ``ops secret place``) -- to an
  owner-only file outside every repo (:func:`dev_lab.dev.artifactstores.check_rclone_config`). Nobody
  hand-edits an rclone config; the secret never reaches argv, a log or this module's output.
* ``check <remote> [--to P]`` renders, then lists the remote's top level through the pinned rclone: the one proof a
  placed secret reaches it (rclone absent names :func:`dev_lab.dev.toolrelease.door`).
* :func:`lock_objects` is that proof for the family's ONE store of lock-named objects (``[storage] objects``,
  capped by ``objects_cap``): it returns the :class:`lab_commons.objects.RcloneObjects` whose ``put`` is the one
  upload door, or refuses by name. Run output is never uploaded (user ruling 2026-11-30).
* ``publish [--to P]`` writes the bound roots as JSON (:func:`publish`) for the agent-guard engine, which reads no
  TOML: a worktree under a bound ``worktrees`` root is admitted by WORKTREES-STAY-INSIDE only through it.
* ``migrate <kind>`` moves the in-tree default of a bound kind to its bound root ONCE and leaves a marker; a
  later in-tree copy of a bound kind is refused by name (:func:`refuse_stale`) -- never read as a fallback.

The repo name a root's ``{repo}`` takes is the MAIN checkout's directory name, so every worktree of one repo
shares one bound root.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons import launch as _door
from lab_commons import storage as _storage
from lab_commons.compute.durable import durable_text
from lab_commons.config import config_path
from lab_commons.log import emit

from dev_lab.dev.gitdirs import common_dir

if TYPE_CHECKING:
    from lab_commons import objects as _objects

__all__ = [
    'MARKER',
    'ROOTS_ENV',
    'Run',
    'StaleTree',
    'StoreUnreached',
    'bound_root',
    'check',
    'checkout_output_path',
    'kind_root',
    'lock_objects',
    'main_of',
    'migrate',
    'output_path',
    'publish',
    'rclone_exe',
    'refuse_stale',
    'render',
    'rendered',
    'roots_file',
    'worktrees_root',
]

#: The file a migration leaves at the bound root, naming the tree it came from.
MARKER: Final = '.storage-migrated'

#: A check answers in seconds or says why: rclone's default retries made a refused key look like a hung terminal
#: (measured 2026-11-20).
CHECK_BOUNDS: Final = ('--contimeout', '15s', '--timeout', '30s', '--retries', '1', '--low-level-retries', '1')
#: Where ``publish`` writes the machine's bound roots for readers with no TOML parser (the agent-guard engine).
DEFAULT_ROOTS: Final = Path('~/.config/lab-commons/storage-roots.json')
#: The variable that moves :data:`DEFAULT_ROOTS` (a test's own file).
ROOTS_ENV: Final = 'LAB_COMMONS_STORAGE_ROOTS'


class StaleTree(RuntimeError):
    """A bound kind still has an in-tree copy: migrate it once, or delete the leftover."""


class StoreUnreached(_storage.StorageError):
    """The family declares a run store this machine does not reach: the message names the store and its door."""


def main_of(tree: Path) -> Path:
    """The MAIN checkout of *tree*, read off ``.git``/``commondir`` (no git process); *tree* itself outside one.

    Every writer asks this, the walls ledger on each stop among them, so it reads files rather than starting git
    (:func:`dev_lab.dev.gitdirs.common_dir`).
    """
    common = common_dir(Path(tree))
    return common.parent if common is not None else Path(tree)


def kind_root(kind: str, tree: Path, *, declared: _storage.Storage | None = None) -> Path | None:
    """Where *kind* of the checkout *tree* lives: bound by this machine, or its in-tree default."""
    main = main_of(tree)
    return _storage.root(kind, main.name, main, storage=declared)


def bound_root(kind: str, tree: Path, *, declared: _storage.Storage | None = None) -> Path | None:
    """Where this machine BINDS *kind* of the checkout *tree*; ``None`` when it is unbound (the caller's default)."""
    held = declared if declared is not None else _storage.declared()
    return kind_root(kind, tree, declared=held) if kind in held.roots else None


def worktrees_root(tree: Path, *, declared: _storage.Storage | None = None) -> Path:
    """Where the linked worktrees of *tree*'s repository live: the bound ``worktrees`` root, else in-tree."""
    found = kind_root('worktrees', tree, declared=declared)
    if found is None:  # pragma: no cover -- worktrees always has an in-tree default
        msg = 'the worktrees storage kind has no root'
        raise _storage.StorageError(msg)
    return found


def output_path(tree: Path, *parts: str, declared: _storage.Storage | None = None) -> Path:
    """A path under the checkout's ``output`` kind -- every dev-lab writer's ``output/...`` goes through here."""
    found = kind_root('output', tree, declared=declared)
    if found is None:  # pragma: no cover -- output always has an in-tree default
        msg = 'the output storage kind has no root'
        raise _storage.StorageError(msg)
    return found.joinpath(*parts)


def checkout_output_path(tree: Path, *parts: str, declared: _storage.Storage | None = None) -> Path:
    """:func:`output_path` for a writer that belongs to a checkout (the forge outbox, the intent journal).

    Raises:
        RuntimeError: when *tree* is in no git repository -- a deployed judge runs from ``/`` and must never
            write a checkout-shaped tree under whatever directory it was started in.

    """
    if common_dir(Path(tree)) is None:
        msg = f'not a git repository: {tree} -- this journal lives in a checkout'
        raise RuntimeError(msg)
    return output_path(tree, *parts, declared=declared)


def refuse_stale(kind: str, tree: Path, *, declared: _storage.Storage | None = None) -> None:
    """Refuse a bound *kind* whose in-tree default still holds data: it was never migrated, or came back."""
    declared = _storage.declared() if declared is None else declared
    default = _storage.KINDS[kind]
    if kind not in declared.roots or default is None:
        return
    leftover = main_of(tree) / default
    if leftover.exists() and any(leftover.iterdir()):
        msg = (
            f'{leftover} holds {kind!r} data, but this machine binds {kind!r} to {declared.roots[kind]}: '
            f'run `python -m dev_lab.dev.storage migrate {kind}` once, or delete the leftover'
        )
        raise StaleTree(msg)


def migrate(kind: str, tree: Path, *, declared: _storage.Storage | None = None) -> Path:
    """Move *kind*'s in-tree default to its bound root once; return the bound root."""
    declared = _storage.declared() if declared is None else declared
    if kind not in declared.roots:
        msg = f'{kind!r} is not bound on this machine: declare [storage.roots] {kind} first'
        raise _storage.StorageError(msg)
    default = _storage.KINDS[kind]
    if default is None:
        msg = f'{kind!r} has no in-tree copy to migrate (its default is the tool cache)'
        raise _storage.StorageError(msg)
    main = main_of(tree)
    source, target = main / default, kind_root(kind, tree, declared=declared)
    target = target if target is not None else source  # a bound kind always has a root
    if (target / MARKER).is_file():
        refuse_stale(kind, tree, declared=declared)
        return target
    if target.exists() and any(target.iterdir()):
        msg = f"{target} is not empty and carries no {MARKER}: it is not this migration's; choose an empty root"
        raise _storage.StorageError(msg)
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.exists():
        if target.exists():
            target.rmdir()
        shutil.move(str(source), str(target))
    else:
        target.mkdir(parents=True, exist_ok=True)
    (target / MARKER).write_text(f'{source}\n', encoding='utf-8')
    return target


def roots_file(environ: dict[str, str] | None = None) -> Path:
    """The published roots file: :data:`ROOTS_ENV` when set, else :data:`DEFAULT_ROOTS`."""
    env = os.environ if environ is None else environ
    return Path(env.get(ROOTS_ENV) or DEFAULT_ROOTS).expanduser()


def publish(to: Path, *, declared: _storage.Storage | None = None) -> Path:
    """Write every BOUND kind as ``{kind: {"root": <template>, "default": <in-tree default>}}`` JSON to *to*.

    The agent-guard engine (node, no TOML) reads this to admit a worktree under a bound home
    (``bound-worktree-home``, :mod:`dev_lab.dev._deny_worktree_row`): the binding stays ONE fact in the machine
    file, and this file is its rendering. No kind bound: an empty object, which admits nothing.
    """
    declared = _storage.declared() if declared is None else declared
    table = {kind: {'root': root, 'default': _storage.KINDS[kind]} for kind, root in sorted(declared.roots.items())}
    durable_text(to, f'{json.dumps(table, indent=2)}\n')
    return to


def rendered(declared: _storage.Storage) -> str:
    """The rclone config text for every reached remote: family options, then its declared credentials_file's keys."""
    blocks = []
    for remote in declared.reach:
        secret_file = remote.credentials_file or Path()  # lab_commons.storage refuses a reach without one
        if not secret_file.is_file():
            msg = (
                f'no secret for remote {remote.name!r} at its declared credentials_file {secret_file}: place it with '
                f'`python -m dev_lab.ops.secretplace place --path {secret_file} --grant <id>` (TOML of the transport '
                'keys; the request comes first: `python -m dev_lab.ops.secretplace request --path ...`)'
            )
            raise _storage.StorageError(msg)
        secret = tomllib.loads(secret_file.read_text(encoding='utf-8'))
        if clash := sorted(set(secret) & set(remote.options)):
            msg = (
                f'{secret_file} restates {clash[0]!r}, a declared fact of {remote.name!r}: it holds only '
                f'{list(remote.secret_keys)}; run once '
                f'`python -m dev_lab.ops.secretplace migrate --remote {remote.name}`'
            )
            raise _storage.StorageError(msg)
        lines = [f'[{remote.name}]', *(f'{k} = {v}' for k, v in {**remote.options, **secret}.items())]
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks) + ('\n' if blocks else '')


def render(to: Path, *, repo: Path, declared: _storage.Storage | None = None) -> Path:
    """Write :func:`rendered` to *to* (owner-only, outside *repo*); return the path."""
    from dev_lab.dev.artifactstores import ArtifactRefused, check_rclone_config  # noqa: PLC0415 -- writers import this module

    declared = _storage.declared() if declared is None else declared
    if (to := to.expanduser()).resolve().is_relative_to(repo.resolve()):
        msg = f'the rclone config is never in a repo: render it outside {repo} (e.g. {_rclone_config()})'
        raise ArtifactRefused(msg)
    to.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(to, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as out:
        out.write(rendered(declared))
    if os.name != 'nt':
        to.chmod(0o600)
    check_rclone_config(to, repo=repo)
    return to


def rclone_exe() -> str:
    """The pinned rclone (:mod:`dev_lab.dev.toolrelease`); absent raises naming its install door."""
    from dev_lab.dev.toolrelease import ToolAbsent, resolve  # noqa: PLC0415 -- only render needs the tool table

    try:
        return str(resolve('rclone'))
    except ToolAbsent as absent:
        raise _storage.StorageError(str(absent)) from absent


def _rclone() -> str:
    """The rclone the rendered config serves, or why not (its install door)."""
    try:
        return rclone_exe()
    except _storage.StorageError as absent:
        return f'not installed -- {absent}'


#: Run one argv, captured (``subprocess.run``'s shape).
def _rclone_config() -> Path:
    from lab_commons import objects as _objects  # noqa: PLC0415 -- 0.4 s of imports, only for rclone

    return _objects.RCLONE_CONFIG


type Run = Callable[..., subprocess.CompletedProcess[str]]


def check(
    remote: str, *, repo: Path, to: Path | None = None, declared: _storage.Storage | None = None,
    run: Run = _door.run, rclone: Sequence[str] = (),
) -> str:  # fmt: skip
    """Render, then list *remote*'s top level through rclone; what was reached, value-free.

    Raises:
        StorageError: *remote* is not a reached remote, rclone is not installed (naming its door), or rclone refused
            the listing (its own words, which never carry the secret).

    """
    declared = _storage.declared() if declared is None else declared
    to = _rclone_config() if to is None else to
    if remote not in {each.name for each in declared.reach}:
        msg = f'{remote!r} is not a remote this machine reaches; reached: {[each.name for each in declared.reach]}'
        raise _storage.StorageError(msg)
    written = render(to, repo=repo, declared=declared)
    exe = list(rclone) or [rclone_exe()]
    done = run([*exe, '--config', str(written), *CHECK_BOUNDS, 'lsd', f'{remote}:'], capture_output=True, text=True,
               encoding='utf-8', errors='replace', timeout=120, check=False)  # fmt: skip
    if done.returncode != 0:
        said = [line for line in (done.stderr or done.stdout).strip().splitlines() if 'ERROR' in line][-1:] or (
            (done.stderr or done.stdout).strip().splitlines()[-1:]
        )
        msg = f'rclone could not list {remote}: (exit {done.returncode}) {" | ".join(said)}'
        raise _storage.StorageError(msg)
    return f'{remote}: reached ({len(done.stdout.splitlines())} top-level entr(y/ies)) through {written}'


def lock_objects(
    repo: Path, *, declared: _storage.Storage | None = None, rclone: Sequence[str] = (), run: Run = _door.run,
    to: Path | None = None,
) -> _objects.RcloneObjects | None:  # fmt: skip
    """The object store every run on this machine uses: the family's ``[storage] objects``, proven reached.

    THE ONE CALL a dev-lab consumer needs: it hands its checkout (*repo*, which the rendered rclone config stays
    outside) and never reads hosts-config. ``None`` when the family declares no run store.

    Raises:
        StoreUnreached: the store is declared but this machine does not reach it -- no reach, no placed secret, or
            the listing refused -- naming the store and the door that places its secret.

    """
    declared = _storage.declared() if declared is None else declared
    if declared.objects is None or declared.objects_remote is None:
        return None
    to = _rclone_config() if to is None else to
    from lab_commons import objects as _objects  # noqa: PLC0415 -- 0.4 s of imports, only for a run store

    name = declared.objects_remote
    try:
        check(name, repo=repo, to=to, declared=declared, run=run, rclone=rclone)
    except _storage.StorageError as cause:
        msg = (
            f'the family declares run store {declared.objects!r} and this machine does not reach {name!r}: {cause} -- '
            f'on a workstation `python -m dev_lab.ops.secretplace enter --remote {name}`, for an HPC account '
            f'`python -m dev_lab.ops.secretplace distribute --remote {name}`; then '
            f'`python -m dev_lab.dev.storage check {name}`'
        )
        raise StoreUnreached(msg) from cause
    return _objects.declared_objects(declared, rclone=tuple(rclone) or (rclone_exe(),), config=to)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one door; 2 on a refusal (named on stderr)."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.storage', description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='verb', required=True)
    where = sub.add_parser('where', help='print each kind root of this checkout')
    where.add_argument('kinds', nargs='*')
    out = sub.add_parser('render', help='write the reached rclone remotes, owner-only, outside every repo')
    out.add_argument('--to', type=Path, default=None)
    probe = sub.add_parser('check', help='render, then list one reached remote through rclone')
    probe.add_argument('remote')
    probe.add_argument('--to', type=Path, default=None)
    move = sub.add_parser('migrate', help='move a bound kind out of the checkout once')
    move.add_argument('kind')
    shown = sub.add_parser('publish', help='write the bound roots for the agent-guard engine')
    shown.add_argument('--to', type=Path, default=None)
    for each in (where, out, probe, move, shown):
        each.add_argument('--tree', type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    from dev_lab.dev.hpcaccount.grantslice import read_machine  # noqa: PLC0415 -- the CLI only

    try:
        read_machine(config_path())  # an unreadable machine file names its cause and its door, not a parser line
        declared = _storage.declared()
        if args.verb == 'where':
            for kind in args.kinds or list(_storage.KINDS):
                bound = 'bound' if kind in declared.roots else 'default'
                emit(f'{kind}: {kind_root(kind, args.tree, declared=declared)} ({bound})')
        elif args.verb == 'render':
            written = render(args.to or _rclone_config(), repo=args.tree, declared=declared)
            emit(f'rendered {len(declared.reach)} remote(s) to {written}')
            emit(f'rclone: {_rclone()}')
        elif args.verb == 'check':
            emit(check(args.remote, repo=args.tree, to=args.to, declared=declared))
        elif args.verb == 'publish':
            emit(
                f'published {len(declared.roots)} bound root(s) to '
                f'{publish(args.to or roots_file(), declared=declared)}'
            )
        else:
            emit(f'{args.kind}: migrated to {migrate(args.kind, args.tree, declared=declared)}')
    except (_storage.StorageError, StaleTree, ValueError, RuntimeError) as refused:
        emit(f'refused: {refused}', err=True)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
