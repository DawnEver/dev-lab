"""SUPERSEDED ENVIRONMENTS GO THROUGH A DOOR: list, then remove, the ``.venvs/<name>`` no launch will take again.

:mod:`dev_lab.dev.venvcurrent` publishes each new environment beside the live one and reclaims the old ones after a
publish; one a holder kept then, or one a checkout never re-published past, stays on disk. This door sweeps them
across many checkouts at once. Per checkout whose ``.venv`` is a link it KEEPS: the environment the link
names, the newest one (by its ``<utc stamp>``), and any a live process executes from (the holder
census of :func:`dev_lab.dev.liverun.removal_holders`, as ``dep`` reads it). Everything else is listed with its bytes
and, with ``--apply``, removed moved-aside first (:func:`dev_lab.dev.venvcurrent.reclaimed`). A checkout without a
pointer is the legacy layout and is left alone.

A HALF-BUILT environment (a ``<name>.building`` marker beside it, :func:`dev_lab.dev.venvcurrent.fresh`) is read in
every checkout with a ``.venvs/``, pointer or not (:func:`builds`): kept while its builder lives, else ABANDONED and
removed with its marker; the ``build.lock`` no process holds then goes too. One a live process executes from is
kept and named, abandoned or not.

A BUILD PRUNES ITS OWN ABANDONED KITS FIRST (v1 #2743: 10 GiB of ``.building`` kits filled a seat's disk and the
seat stopped on ENOSPC). ``dep --bootstrap/--sync`` calls :func:`prune_builds` first thing inside
:func:`dev_lab.dev.venvcurrent.exclusive_build`: holding the checkout's ``build.lock`` proves no other ``dep`` builds
there (one that does is refused by name before this runs), and :func:`builds` spares any other live builder.

A BUILD UNDER THE DISK FLOOR SWEEPS ITSELF (user ruling: no manual door an agent's classifier denies): ``dep``
calls :func:`make_room` before it builds and after each sync. When the checkout's volume is under the machine's
``[storage]`` floor it runs this sweep in-process over the checkout's family (:func:`sweep`: the linked checkouts as
above, a plain ``.venv`` checkout through :func:`dev_lab.dev.venvcurrent.reclaim`), re-measures, and refuses only
when still short, naming what it reclaimed and what still holds the space.

``python -m dev_lab.dev.venvprune [--apply] [ROOT ...]``: each ROOT is a checkout, or a directory whose children
(and their ``.claude/worktrees/*``) are; default the current directory. Dry run by default; always exits 0.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from lab_commons.census import processes
from lab_commons.log import emit

from dev_lab.dev.checkout import worktrees
from dev_lab.dev.diskusage import measure
from dev_lab.dev.liverun import Census, removal_holders
from dev_lab.dev.servelock import held
from dev_lab.dev.venvcurrent import BUILD_LOCK, BUILDING, RECLAIMING, building, is_own, native_spare, reclaimed
from dev_lab.dev.venvcurrent import reclaim as reclaim_plain
from dev_lab.dev.venvpointer import POINTER, is_link, named
from dev_lab.dev.venvpointer import home as venv_home
from dev_lab.dev.venvshare import borrowers

__all__ = ['Row', 'builds', 'checkouts', 'family_dir', 'main', 'make_room', 'plan', 'prune_builds', 'sweep']

#: The ``<utc stamp>`` :func:`dev_lab.dev.venvcurrent.fresh` puts in every environment's name.
_STAMP: Final = re.compile(r'\d{8}T\d{6}Z')


@dataclass(frozen=True)
class Row:
    """One environment: its bytes and why it is kept, ``''`` when it goes."""

    env: Path
    bytes: int
    keep: str


def checkouts(roots: Iterable[Path]) -> Iterator[Path]:
    """Each checkout (a :data:`POINTER` link or :data:`HOME`) at, under (one level) or in the worktrees of a root."""
    for root in map(Path, roots):
        if not root.is_dir():
            continue
        repos = [root] if _is_checkout(root) else sorted(p for p in root.iterdir() if p.is_dir())
        for repo in repos:
            if _is_checkout(repo):
                yield repo
            trees = repo / '.claude' / 'worktrees'
            if trees.is_dir():
                yield from (tree for tree in sorted(trees.iterdir()) if _is_checkout(tree))


def _is_checkout(path: Path) -> bool:
    return is_link(path / POINTER) or venv_home(path).is_dir()


def _stamp(env: Path) -> str:
    hit = _STAMP.search(env.name)
    return hit.group(0) if hit else ''


def plan(
    root: Path, *, census: Census = processes, trees: tuple[Path, ...] | None = None, sized: bool = True
) -> tuple[Row, ...]:
    """Each environment of *root* with its bytes and keep reason; ``()`` for a checkout with no pointer.

    *trees* are the worktrees of *root*'s repository when the caller already listed them (one ``worktree list`` cost
    ~27 s on a 163-tree repository, measured 2026-12-07). Without *sized* only a removable environment is measured
    (a kept one reads 0 bytes): one environment's walk cost ~190 s on a degraded disk.
    """
    root = Path(root)
    live, home = named(root), venv_home(root)
    if live is None or not home.is_dir():
        return ()
    marked = {m.name.removesuffix(BUILDING) for m in home.glob(f'*{BUILDING}')}
    envs = sorted(p for p in home.iterdir() if p.is_dir() and not p.name.endswith(BUILDING) and p.name not in marked)
    if not envs:
        return ()
    newest = max(envs, key=lambda p: (not p.name.endswith(RECLAIMING), _stamp(p), p.name))
    table = tuple(census())
    trees = trees or tuple(path for path, _ in worktrees(root) or ()) or (root,)
    native = native_spare(root, live)
    rows: list[Row] = []
    for env in envs:
        if env.name == live.name:
            keep = 'current'
        elif env == newest:
            keep = 'newest'
        elif lent := borrowers(env, checkouts=trees):
            keep = f'lent to {len(lent)} overlay(s)'
        elif env == native:
            keep = 'holds the native the current one lacks'
        elif is_own(env):
            keep = 'held by this process'
        elif users := removal_holders(env, census=lambda: table):
            keep = f'held by {len(users)} process(es)'
        else:
            keep = ''
        rows.append(Row(env, measure(env)[0] if sized or not keep else 0, keep))
    return tuple(rows)


def builds(root: Path, *, census: Census = processes) -> tuple[Row, ...]:
    """Each half-built environment of *root* (a :data:`BUILDING` marker in its :data:`HOME`) and its keep reason.

    A build is kept only while its builder is ALIVE: the pid the marker names is in the census and the marker is
    younger than :data:`BUILD_WALL_S` (an older one is a dead builder's, its pid possibly reused). Else it is
    abandoned, ``keep == ''`` -- unless a live process executes from it, then kept as held. Read for any checkout
    with a :data:`HOME`, pointer or not.
    """
    home = venv_home(Path(root))
    if not home.is_dir():
        return ()
    table = tuple(census())
    pids = {p.pid for p in table}
    rows = []
    for marker in sorted(home.glob(f'*{BUILDING}')):
        env = marker.with_name(marker.name.removesuffix(BUILDING))
        pid = marker.read_text(encoding='utf-8', errors='replace').strip()
        alive = building(env) and (not pid.isdigit() or int(pid) in pids)
        size = measure(env)[0] if env.is_dir() else 0
        users = () if alive else removal_holders(env, census=lambda: table)
        keep = f'builder pid {pid or "?"} alive' if alive else f'held by {len(users)} process(es)' if users else ''
        rows.append(Row(env, size, keep))
    return tuple(rows)


def prune_builds(root: Path, *, census: Census = processes) -> tuple[str, ...]:
    """Remove *root*'s abandoned builds before a build starts; a line per build reclaimed or held.

    Called holding *root*'s :data:`BUILD_LOCK`; a live build is never touched and gets no line.
    """
    lines: list[str] = []
    for row in builds(root, census=census):
        if row.keep.startswith('held'):
            lines.append(f'kept     {row.env}  (an abandoned build, {row.keep})')
        elif not row.keep:
            lines.append(f'{_abandon(row.env, apply=True)}  {_gib(row.bytes)}')
    return tuple(lines)


def _abandon(env: Path, *, apply: bool) -> str:
    """Remove an abandoned build: its environment (moved aside first), then its marker."""
    if not apply:
        return f'would remove {env.name}'
    line = reclaimed(env) if env.is_dir() else f'reclaimed {env}'
    if line.startswith('reclaimed'):
        env.with_name(env.name + BUILDING).unlink(missing_ok=True)
    return line


def _freed(line: str, size: int) -> int:
    """*size* when *line* says the environment went (or would go), 0 when it says it was kept."""
    return size if line.startswith(('reclaimed', 'would remove')) else 0


def _stale_lock(root: Path) -> str:
    """Remove :data:`BUILD_LOCK` when no process holds it and no build marker is left; the line saying so, or ``''``."""
    home = venv_home(Path(root))
    lock = home / BUILD_LOCK
    if not lock.is_file() or any(home.glob(f'*{BUILDING}')):
        return ''
    with held(lock) as mine:
        if not mine:
            return ''
    try:
        lock.unlink(missing_ok=True)
    except OSError as exc:  # a build took it between the release and the unlink
        return f'kept     {lock}  ({exc})'
    return f'reclaimed {lock}'


def _gib(size: int) -> str:
    return f'{size / 2**30:.2f} GiB'


def sweep(
    roots: Iterable[Path], *, census: Census = processes, own: Path | None = None, trees: tuple[Path, ...] | None = None
) -> tuple[list[str], list[str]]:
    """Remove every unkept environment and abandoned build of the checkouts under *roots*: (reclaimed, still kept).

    *own* is the checkout whose build lock the caller already holds (its plain-``.venv`` reclaim runs inside it).
    Never the current environment, the newest, one a live process runs from, or a live build. *trees*: every root
    is a worktree of ONE repository, already listed (:func:`plan`); only removable environments are measured.
    """
    table = tuple(census())
    done: list[str] = []
    kept: list[str] = []
    for root in checkouts(roots):
        plain = named(root) is None and (root / POINTER).is_dir() and not is_link(root / POINTER)
        if plain:
            said = reclaim_plain(root, census=lambda: table, building_here=own is not None and root == own)
            done.extend(line for line in said if line.startswith('reclaimed'))
            kept.extend(line.strip() for line in said if not line.startswith('reclaimed'))
        for row in plan(root, census=lambda: table, trees=trees, sized=False):
            if row.keep.startswith('held'):
                kept.append(f'{row.env}  ({row.keep})')
            elif not row.keep:
                done.append(f'{reclaimed(row.env)}  {_gib(row.bytes)}')
        for line in prune_builds(root, census=lambda: table):
            (done if line.startswith('reclaimed') else kept).append(line.removeprefix('kept').strip())
    return done, kept


def _short(root: Path) -> str | None:
    from lab_commons.box.disk import TREE, verdict  # noqa: PLC0415 -- read only by a build
    from lab_commons.storage import free_floor  # noqa: PLC0415

    return verdict({TREE: Path(root)}, free_floor())[0]


def family_dir(root: Path) -> Path:
    """The directory holding *root*'s main checkout and its siblings: what one volume's sweep covers."""
    root = Path(root).resolve()
    if root.parent.name == 'worktrees' and root.parent.parent.name == '.claude':
        root = root.parent.parent.parent
    return root.parent


def make_room(
    root: Path,
    *,
    census: Census = processes,
    short: Callable[[Path], str | None] = _short,
    family: Callable[[Path], Path] = family_dir,
) -> str | None:
    """Under the disk floor, sweep superseded environments in-process and re-measure; the refusal if still short."""
    if not (why := short(root)):
        return None
    done, kept = sweep([family(root)], census=census, own=Path(root))
    for line in done:
        emit(f'[dep] under the disk floor: {line}')
    if not (still := short(root)):
        emit(f'[dep] the disk floor holds again after reclaiming {len(done)} superseded environment(s); proceeding')
        return None
    holding = '; '.join(kept) or 'no superseded environment is left; the space is held outside .venvs/'
    return f'{still} (was: {why}). Reclaimed {len(done)} superseded environment(s); still holding: {holding}'


def main(argv: Sequence[str] | None = None, *, census: Census = processes) -> int:
    """List (or with ``--apply`` remove) every unkept environment under the roots; always 0."""
    out = sys.stdout
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.venvprune', description=__doc__.split('\n')[0])
    parser.add_argument('--apply', action='store_true', help='remove what the dry run lists')
    parser.add_argument('roots', nargs='*', type=Path, default=[Path.cwd()])
    args = parser.parse_args(argv)
    table = tuple(census())
    lines, total = [], 0
    for root in checkouts(args.roots):
        lines.append(str(root))
        for row in plan(root, census=lambda: table):
            if row.keep:
                lines.append(f'  keep         {row.env.name}  ({row.keep})')
                continue
            line = reclaimed(row.env) if args.apply else f'would remove {row.env.name}'
            total += _freed(line, row.bytes)
            lines.append(f'  {line}  {_gib(row.bytes)}')
        if half := builds(root, census=lambda: table):
            lines.append('  half-built (.building marker; abandoned builds go: builder dead or marker past the wall):')
        for row in half:
            if row.keep:
                lines.append(f'  keep         {row.env.name}  ({row.keep})')
                continue
            line = _abandon(row.env, apply=args.apply)
            total += _freed(line, row.bytes)
            lines.append(f'  {line}  {_gib(row.bytes)}')
        if args.apply and (line := _stale_lock(root)):
            lines.append(f'  {line}')
    verb = 'reclaimed' if args.apply else 'reclaimable'
    lines.append(f'{verb}: {total} bytes ({_gib(total)})')
    out.write('\n'.join(lines) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
