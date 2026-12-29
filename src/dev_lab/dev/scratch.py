"""SCRATCH-IS-NEVER-COMMITTED: the one place an agent may leave a one-off, and its two exits.

USER RULING 2026-10-22: "scratch is tracked by git, but committing it is forbidden" -- and, the same
day, scratch is THE one place agents may dump junk so the rest of the worktree stays clean. Every
one-off leaves by one of TWO exits: PROMOTED into ``src/`` with tests when it is useful, DELETED when
it is not; a finding it produced goes to memory as numbers. ``scripts/`` is NOT an exit -- it holds
dev mechanisms only. The archive-to-memory exit this replaced is retired with no compatibility path.

VISIBLE, NEVER COMMITTED. The directory is never git-ignored (the family ``.gitignore`` bans the line),
so an untracked one-off shows in ``git status``; it is anchored by one tracked :data:`SCRATCH_README`
stating the two exits, and nothing else under it is ever committed. It is the stray census's declared
sink (:func:`dev_lab.dev.strays.stray_files`), so a one-off there is never a stray.

ONE DECLARATION, read off the repo's ``layout.toml`` by
:func:`dev_lab.dev.codeplace.scratch_placement` (the family default without a layout):
``scratch`` (the directory, the family's
``scratch/`` when omitted), ``max_age`` (a duration: when the notice starts naming a one-off) and
``scratch_anchor`` (default true: the tracked README anchors it; false, user ruling 2026-11-17 "scratch
should hold nothing": no README, and the tracked set under scratch is EMPTY).

TWO ENFORCEMENT POINTS, and only the forge blocks (toolchain plan P3: a local copy of a forge check
refused the same commit twice; ``python -m dev_lab.dev.scratch check <paths>`` remains for a repo that
declares it as a row of its own, naming both exits through :func:`staged_scratch`):

* the forge body :func:`assert_scratch_never_committed` holds the TRACKED set to exactly the README
  (empty when unanchored),
  so a commit made with hooks off still reds on the forge;
* the ``SessionStart`` notice (``remind``) lists one-offs older than ``max_age`` and prints
  NOTHING when there are none -- a reminder that never blocks and costs no tokens when clean.

THE CLI, so a consumer needs no ``scripts/`` adopter: ``list`` (every untracked entry, its size, age
and owner, oldest first) and ``discard <entry> --as <reason>`` -- THE door out of scratch, named by RECURSIVE-DELETE
(PROPOSED 2026-12-08, :mod:`dev_lab.dev._scratch_verdict`): ONE file or entry per call, naming why, the
reason checked against the content. A directory goes through :func:`clear_scratch` as this session: never a tracked
file, never outside scratch or its README, refused whole when a link or junction inside points out of scratch, and
the read-only/hidden attributes Windows sets are cleared so a nested ``.git`` deletes. There is no holding area and
no bulk delete (user ruling 2026-12-08): each entry is PROMOTED to its one owner or DISCARDED.

EVERY ENTRY CARRIES THE SESSION THAT MADE IT (:mod:`dev_lab.dev._scratch_owners`; 2026-11-25: a start-snapshot diff
named a live agent's entry as the stopping session's own, and a bulk delete took files a running agent used). An entry
is ``scratch/<yy>/<mm>/<dd>/<name>`` where a date path is used, else ``scratch/<name>``; a date directory is no entry
and has no owner, so ``discard`` of one names the entries in it, and one left empty goes by itself. The ``claim``
rows, wired by :mod:`dev_lab.dev.agent_wiring`, record it where the entry is made: before a write tool writes under
scratch, and after a shell command that spells the path of a freshly born entry. So:

* ``stop`` blocks on the entries THIS session made -- never on another session's -- naming each with its suggested
  class and door; the integrator is told of the entries no live session owns, once quiet, the same way, by a
  detached row (:mod:`dev_lab.dev.scratchorphans`);
* ``discard`` refuses, by name and naming the owner, an entry another LIVE session owns, or one not this session's
  touched within the last half hour.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons import launch
from lab_commons.log import emit

from dev_lab.dev._scratch_clear import (
    _SECONDS_PER_DAY,
    _SHOWN,
    SCRATCH_README,
    ScratchEscape,
    ScratchInUse,
    _hook,
    clear_scratch,
    entry_name,
    in_use,
    own_entries,
    owner_label,
    plural,
    prune_dates,
    untracked_scratch,
)
from dev_lab.dev._scratch_owners import dated, live, owners, unit
from dev_lab.dev._scratch_verdict import DISCARD_DOOR, REASONS, misfits, worktree_misfit
from dev_lab.dev.codeplace import PRUNED_NAMES, PlacementNotDeclared, checkout_root, scratch_placement
from dev_lab.dev.native_session import session_of
from dev_lab.dev.scratchrecords import DOOR as RECORDS_DOOR
from dev_lab.dev.scratchrecords import RULE_ID as RECORDS_RULE
from dev_lab.dev.scratchrecords import record_kind

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import TextIO

__all__ = [
    'SCRATCH_README',
    'ScratchCommitted',
    'ScratchEscape',
    'ScratchInUse',
    'assert_scratch_never_committed',
    'clear_scratch',
    'discard_scratch',
    'in_use',
    'main',
    'overdue_scratch',
    'own_entries',
    'pending_scratch',
    'scratch_reminder',
    'staged_scratch',
    'untracked_scratch',
]

_VERBS = frozenset({'list', 'discard', 'remind', 'check', 'claim', 'stop'})
#: The two exits, spelled once for every refusal and notice that names them.
_EXITS = (
    'PROMOTE it into src/ with tests, or DISCARD it (python -m dev_lab.dev.scratch discard <path> --as <reason>); '
    'a finding it produced goes to memory as numbers. scripts/ is not an exit (dev mechanisms only).'
)


def pending_scratch(scratch: Path, *, root: Path, now: float | None = None) -> list[tuple[str, float]]:
    """``[(root-relative path, age in days), ...]`` of every one-off in *scratch*, oldest first; the README is none."""
    if not scratch.is_dir():
        return []
    stamp = time.time() if now is None else now
    rows = [
        (path.relative_to(root).as_posix(), (stamp - path.stat().st_mtime) / _SECONDS_PER_DAY)
        for path in scratch.rglob('*')
        if path.is_file()
        and path != scratch / SCRATCH_README
        and not PRUNED_NAMES.intersection(path.relative_to(scratch).parts)
    ]
    return sorted(rows, key=lambda row: -row[1])


def overdue_scratch(scratch: Path, *, root: Path, max_age_days: float, now: float | None = None) -> list[str]:
    """The one-offs in *scratch* older than *max_age_days*, oldest first."""
    return [path for path, age in pending_scratch(scratch, root=root, now=now) if age > max_age_days]


def staged_scratch(paths: Iterable[str], *, scratch: str, anchor: bool = True) -> list[str]:
    """The repo-relative POSIX *paths* under *scratch* a commit may never carry: all but an *anchor* README."""
    prefix = f'{scratch.strip("/")}/'
    kept = f'{prefix}{SCRATCH_README}' if anchor else None
    return sorted(p for p in paths if p.startswith(prefix) and p != kept)


class ScratchCommitted(AssertionError):
    """The tracked files under a repo's scratch are not exactly its README."""


def assert_scratch_never_committed(root: Path) -> None:
    """THE FORGE BODY: the tracked files under *root*'s declared scratch are exactly its README, or none.

    Anchored (the default), a missing README reds too: it keeps the directory visible, and an empty tracked
    set would read exactly like a clean one. Declared ``scratch_anchor = false``, the tracked set is EMPTY.

    Raises:
        ScratchCommitted: a one-off is committed, or the README's presence contradicts the declaration.

    """
    placement = scratch_placement(root)
    scratch = placement.scratch
    done = launch.run(
        ['git', '-C', str(root), 'ls-files', '-z', '--', scratch],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
    )
    tracked = set(filter(None, done.stdout.split('\0')))
    readme = f'{scratch}{SCRATCH_README}'
    want = {readme} if placement.scratch_anchor else set()
    if tracked == want:
        return
    door = (
        f'git rm --cached each one-off (then {_EXITS}); a missing README: commit {readme}, or declare '
        f'scratch_anchor = false in layout.toml so scratch holds nothing tracked'
        if placement.scratch_anchor
        else f'scratch_anchor = false in layout.toml declares no README: git rm --cached each '
        f'(a README too), then {_EXITS}'
    )
    msg = (
        f'SCRATCH-IS-NEVER-COMMITTED: the tracked files under {scratch} must be {sorted(want)}, '
        f'and are {sorted(tracked)}.\nDoor: {door}'
    )
    raise ScratchCommitted(msg)


def scratch_reminder(root: Path) -> str | None:
    """The SessionStart notice: one-offs past the declared age with both exits, and the RECORDS under scratch.

    A record (:func:`dev_lab.dev.scratchrecords.record_kind`) is named with its door whatever its age: scratch is
    cleared, and the record with it (RECORDS-NEVER-LAND-IN-SCRATCH, PROPOSED). ``None`` when there is neither.
    """
    try:
        placement = scratch_placement(root)
    except PlacementNotDeclared:
        return None
    scratch = root / placement.scratch
    late = overdue_scratch(scratch, root=root, max_age_days=placement.max_age / 86400)
    held = [path for path, _ in pending_scratch(scratch, root=root) if record_kind(Path(path).name)]
    said: list[str] = []
    if late:
        said.append(
            f'SCRATCH-IS-NEVER-COMMITTED: {len(late)} one-off(s) older than {placement.max_age / 86400:g} days: '
            f'{", ".join(late[:_SHOWN])}{" ..." if len(late) > _SHOWN else ""}. For each: {_EXITS}'
        )
    if held:
        said.append(
            f'{RECORDS_RULE}: {len(held)} record(s) under scratch, lost when it is cleared: '
            f'{", ".join(held[:_SHOWN])}{" ..." if len(held) > _SHOWN else ""}. Door: {RECORDS_DOOR} '
            'Census: python -m dev_lab.dev.scratchcensus (read-only).'
        )
    return '\n'.join(said) or None


_PROMOTE_DOOR: Final = (
    f'move its content to its owner (src/ with tests, memory, output/logs), then {DISCARD_DOOR} <entry> --as promoted'
)


def _refusal(raw: str, path: Path, *, scratch: Path, root: Path) -> str:
    """Why *raw* (resolved to *path*) is no discardable target, with its own door; a relative *raw* names *root*."""
    where = '' if Path(raw).is_absolute() else f' (relative to the checkout root {root}, or bare under scratch)'
    rel = scratch.relative_to(root).as_posix() if scratch.is_relative_to(root) else scratch
    if not path.exists():
        return (
            f'{raw}: absent -- resolved to {path}{where}; name the entry bare, as {rel}/<entry>, or by its absolute '
            f'path; python -m dev_lab.dev.scratch list shows what exists'
        )
    if not path.is_relative_to(scratch) or path == scratch:
        return (
            f'{raw}: outside scratch -- resolved to {path}{where}, not under {scratch}. discard deletes only '
            'scratch one-offs; anything else goes through git'
        )
    if path == scratch / SCRATCH_README:
        return f'{raw}: the scratch {SCRATCH_README} anchors the directory and is never discarded'
    top = unit(path.relative_to(scratch).parts)
    return (
        f'{raw}: a directory below the entry {top} -- discard takes whole entries or single files: '
        f'{DISCARD_DOOR} {top} --as <reason>, or each file by its path'
    )


def _discard_date(raw: str, path: Path, *, root: Path, scratch: Path, session: str) -> str:
    """Remove the date directory *path* when no file is under it; else refuse, naming each entry, its owner and door."""
    rel = path.relative_to(root).as_posix()
    records, home, now = owners(root), scratch.relative_to(root).as_posix(), time.time()
    rows = [row for row, _, _ in untracked_scratch(root) if row.startswith(f'{rel}/')]
    if rows:
        labels = {row: owner_label(records, entry_name(row, home), session, now=now) for row in rows[:_SHOWN]}
        named = '\n'.join(f'  {row} ({whose}): {DISCARD_DOOR} {row} --as <reason>' for row, whose in labels.items())
        msg = (
            f'{raw}: a date directory, not an entry: it holds {plural(rows)} '
            f'and goes by itself once empty; nothing deleted. Discard each of this session, one per call; a live '
            f"session's is its own to discard:\n{named}{chr(10) + '  ...' if len(rows) > _SHOWN else ''}"
        )
        raise ValueError(msg)
    for folder in sorted((p for p in path.rglob('*') if p.is_dir()), reverse=True):
        prune_dates(folder, scratch)
    prune_dates(path, scratch)
    if path.exists():
        msg = f'{raw}: a date directory still holding tracked files; nothing deleted. Door: git rm --cached each first'
        raise ValueError(msg)
    return rel


def discard_scratch(raw: str, reason: str, *, root: Path, session: str = '') -> str:
    """Delete ONE entry or file under *root*'s declared scratch for the named *reason*; return it repo-relative.

    A file is unlinked, unless its entry is another live session's; an entry directory is deleted as *session* by
    :func:`clear_scratch`, so its own entry always goes and another live session's, or a freshly touched one, is
    refused (:func:`in_use`). The *reason* must fit the content (:func:`~dev_lab.dev._scratch_verdict.misfits`).

    A date directory is no entry: one holding entries is refused, naming each with its owner and door; an empty one
    goes.

    *raw* is the entry's repo-relative path, its absolute path, or its bare name under scratch.

    Raises:
        ValueError: the reason is unknown or contradicted by the content; the path is outside scratch, its README, a
            directory below an entry, a date directory holding entries, or absent; or :func:`clear_scratch` refuses it.

    """
    if reason not in REASONS:
        msg = (
            f'--as {reason!r}: not a discard reason; the reasons are '
            + '; '.join(f'{name} ({what})' for name, what in REASONS.items())
            + f'. Content no reason fits has an owner: {_PROMOTE_DOOR}'
        )
        raise ValueError(msg)
    scratch = (root / scratch_placement(root).scratch).resolve()
    path = (Path(raw) if Path(raw).is_absolute() else root / raw).resolve()
    if not path.exists() and not Path(raw).is_absolute() and (scratch / raw).exists():
        path = (scratch / raw).resolve()  # a bare entry name: the scratch entry it names
    parts = path.relative_to(scratch).parts if path.is_relative_to(scratch) else ()
    if dated(parts) and path.is_dir():
        return _discard_date(raw, path, root=root.resolve(), scratch=scratch, session=session)
    entry = bool(parts) and unit(parts) == '/'.join(parts) and path.is_dir()
    if not entry and not (path.is_relative_to(scratch) and path != scratch / SCRATCH_README and path.is_file()):
        raise ValueError(_refusal(raw, path, scratch=scratch, root=root.resolve()))
    if entry and (said := worktree_misfit(path)):
        msg = f'{raw}: {said}; nothing deleted'
        raise ValueError(msg)
    if wrong := misfits(path, reason):
        msg = (
            f'{raw}: --as {reason} requires {REASONS[reason]}, and it does not fit: {", ".join(wrong[:_SHOWN])}; '
            f'nothing deleted. A file that fits another reason leaves alone ({DISCARD_DOOR} {raw}/<file> --as '
            f'<reason>); the reasons: {", ".join(REASONS)}. {_PROMOTE_DOOR.replace("<entry>", raw)}'
        )
        raise ValueError(msg)
    if entry:
        return clear_scratch(root, ['/'.join(parts)], session=session)[0]
    owner = owners(root).get(unit(parts))
    if owner is not None and owner.session != session and live(owner.session):
        msg = f'{raw}: its entry {unit(parts)} belongs to live session {owner.session}; nothing deleted. Leave it to it'
        raise ScratchInUse(msg)
    path.unlink()
    prune_dates(path.parent, scratch)
    return path.relative_to(root.resolve()).as_posix()


def _discard(rest: list[str], root: Path) -> int:
    """``discard <entry> --as <reason>``: exactly one target and its reason."""
    if len(rest) != 3 or rest[1] != '--as':  # noqa: PLR2004 -- <entry> --as <reason>
        emit(
            f'usage: {DISCARD_DOOR} <entry> --as <reason> -- one entry per discard, naming why; the reasons: '
            f'{", ".join(REASONS)}. Got: {" ".join(rest) or "nothing"}'
        )
        return 2
    try:
        rel = discard_scratch(rest[0], rest[2], root=root, session=session_of())
    except ValueError as exc:
        emit(str(exc))
        return 2
    emit(f'discarded {rel} ({rest[2]})')
    return 0


def _remind(stdin: TextIO | None) -> int:
    """The ``SessionStart`` notice for the checkout the payload's ``cwd`` is in; silent when nothing is overdue."""
    try:
        payload = json.load(stdin or sys.stdin)
    except ValueError:
        payload = {}
    cwd = Path((payload if isinstance(payload, dict) else {}).get('cwd') or Path.cwd()).resolve()
    root = cwd if (cwd / '.git').exists() else checkout_root(cwd)
    notice = None if root is None else scratch_reminder(root)
    if notice is not None:
        emit(notice)
    return 0


def _verb(mode: str, rest: list[str], root: Path) -> int:
    """``list``, ``discard <entry> --as <reason>`` and ``check <paths>`` over the checkout *root*."""
    try:
        placement = scratch_placement(root)
    except PlacementNotDeclared as exc:
        if mode == 'check':
            return 0  # an undeclared checkout is not judged; its own placement test reds on the table
        emit(str(exc))
        return 2
    if mode == 'check':
        found = staged_scratch(rest, scratch=placement.scratch, anchor=placement.scratch_anchor)
        if found:
            emit(
                f'SCRATCH-IS-NEVER-COMMITTED: {", ".join(found)} staged.\n'
                f'Door: unstage (git restore --staged), then {_EXITS}'
            )
        return 1 if found else 0
    if mode == 'list':
        records, session, now = owners(root), session_of(), time.time()
        for rel, size, age in untracked_scratch(root):
            whose = owner_label(records, entry_name(rel, placement.scratch), session, now=now)
            emit(f'{size:>14,}  {age:7.1f}d  {whose:<12}  {rel}')
    if mode == 'list':
        return 0
    return _discard(rest, root)


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """``python -m dev_lab.dev.scratch {list | discard | remind | check | claim | stop}``.

    Exit 0 on success and from ``remind``, ``claim`` and ``stop`` always; 1 from ``check`` on a staged one-off; 2 on a
    usage error or a refused ``discard``.
    """
    mode, *rest = argv or [None]
    if mode not in _VERBS:
        emit(f'usage: python -m dev_lab.dev.scratch {{{" | ".join(sorted(_VERBS))}}} [args]')
        return 2
    if mode in {'claim', 'stop'}:
        return _hook(mode, rest, stdin)
    return _remind(stdin) if mode == 'remind' else _verb(mode, rest, Path.cwd())


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
