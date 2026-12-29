"""The CLEAR half of :mod:`dev_lab.dev.scratch`: untracked entries, their owners, the door that deletes them, the hooks.

Split out of :mod:`dev_lab.dev.scratch` by size; that module's docstring states the contract and is the one entry
point (``python -m dev_lab.dev.scratch``). Its constants live here because this is the lower module; who made each
entry is :mod:`dev_lab.dev._scratch_owners`.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import stat
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons import launch
from lab_commons.log import emit

from dev_lab.dev import walls
from dev_lab.dev._scratch_owners import (
    CLAIM_WINDOW_S,
    RECENT_S,
    Owner,
    beat,
    born,
    claim,
    dated,
    entries,
    heard,
    live,
    owners,
    release,
    spelled,
    touched,
    unit,
)
from dev_lab.dev._scratch_verdict import DISCARD_DOOR, door, held_files
from dev_lab.dev.codeplace import PlacementNotDeclared, checkout_root, scratch_placement
from dev_lab.dev.native_session import valid

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from typing import TextIO

_SECONDS_PER_DAY = 86400.0
RULE: Final = 'SCRATCH-IS-NEVER-COMMITTED'
#: How many one-offs the notice names before it elides the rest.
_SHOWN = 20
#: The ONE tracked file under scratch: it anchors the directory and states the two exits.
SCRATCH_README = 'README.md'
DOOR: Final = DISCARD_DOOR


class ScratchEscape(ValueError):
    """A link or junction inside a scratch entry points outside scratch: nothing is cleared."""


class ScratchInUse(ValueError):
    """A named entry belongs to another live session or was touched within the hour's half: nothing is cleared."""


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _size(path: Path) -> int:
    """The bytes at or under *path*, never following a link; a file vanishing mid-walk counts nothing (#1442)."""
    if _is_link(path) or not path.is_dir():
        return path.lstat().st_size
    total = 0
    for p in path.rglob('*'):
        with contextlib.suppress(FileNotFoundError):
            total += p.lstat().st_size if not _is_link(p) and p.is_file() else 0
    return total


def _row(rel: str, entry: Path, now: float) -> tuple[str, int, float] | None:
    """*entry*'s ``(path, bytes, age in days)``; ``None`` when it vanished since the listing -- already cleared."""
    try:
        return rel, _size(entry), (now - entry.lstat().st_mtime) / _SECONDS_PER_DAY
    except FileNotFoundError:
        return None


def untracked_scratch(root: Path) -> list[tuple[str, int, float]]:
    """``[(root-relative path, bytes, age in days), ...]`` of every UNTRACKED scratch entry, oldest first.

    An entry holding any tracked file is tracked, and the README anchor is never an entry. Git decides, so a
    main checkout and a linked worktree are judged alike.
    """
    rel = scratch_placement(root).scratch.strip('/')
    scratch = root / rel
    if not scratch.is_dir():
        return []
    done = launch.run(
        ['git', '-C', str(root), 'ls-files', '-z', '--', rel],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
    )
    tracked = {unit(path[len(rel) + 1 :].split('/')) for path in filter(None, done.stdout.split('\0'))}
    now = time.time()
    rows = [
        row
        for name, entry in entries(scratch).items()
        if name not in tracked and name != SCRATCH_README and (row := _row(f'{rel}/{name}', entry, now)) is not None
    ]
    return sorted(rows, key=lambda row: -row[2])


def _escapes(entry: Path, scratch: Path) -> list[Path]:
    """Every link or junction under the directory *entry* whose target lies outside *scratch*."""
    found = []
    stack = list(entry.iterdir()) if entry.is_dir() and not _is_link(entry) else []
    while stack:
        path = stack.pop()
        if _is_link(path):
            if not path.resolve().is_relative_to(scratch):
                found.append(path)
        elif path.is_dir():
            stack.extend(path.iterdir())
    return found


def _writable(func: Callable[[str], object], path: str, _exc: BaseException) -> None:
    """The tree delete's error hook: clear read-only (and Windows hidden/system) attributes, then retry once."""
    if sys.platform == 'win32':
        launch.run(['attrib', '-R', '-H', '-S', str(path)], check=False, capture_output=True)
    Path(path).chmod(stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    func(path)


def entry_name(entry: str, scratch: str) -> str:
    """An entry's name below *scratch* from *entry*, given bare, as ``<scratch>/<name>`` or with a trailing slash."""
    return entry.replace('\\', '/').strip('/').removeprefix(f'{scratch.strip("/")}/')


def prune_dates(folder: Path, scratch: Path) -> None:
    """Remove *folder* and the date directories above it, each only while it is an EMPTY date directory of *scratch*."""
    while folder != scratch and dated(folder.relative_to(scratch).parts):
        try:
            folder.rmdir()
        except OSError:  # not empty, or a peer is writing there: it stays
            return
        folder = folder.parent


def minutes(seconds: float) -> str:
    return f'{seconds / 60:.0f} min'


def in_use(root: Path, rel: str, session: str, records: Mapping[str, Owner], *, now: float) -> str | None:
    """Why *session* may not clear entry *rel* without the user's approval; ``None`` when it may.

    Its own entry it always may. Another LIVE session's never; anyone else's (a gone session's, or one no session
    claimed) once it has been quiet :data:`RECENT_S` -- a fresh one is somebody's work in progress.
    """
    owner = records.get(entry_name(rel, scratch_placement(root).scratch))
    if owner is not None and owner.session == session:
        return None
    if owner is not None and live(owner.session, now=now):
        return (
            f'{rel} belongs to live session {owner.session} (heard {minutes(now - (heard(owner.session) or now))} ago)'
        )
    quiet = now - touched(root / rel)
    if quiet < RECENT_S:
        whose = 'no session claimed it' if owner is None else f"its claim is gone session {owner.session}'s"
        return (
            f"{rel} was touched {minutes(quiet)} ago and {whose}, so it may be anyone's work in progress (quiet "
            f'{minutes(RECENT_S)} frees it); its own session discards it at once once claimed -- a tool call naming '
            f'{rel} (a write under it, or a shell command spelling it, by any absolute path) within '
            f'{minutes(CLAIM_WINDOW_S)} of its birth claims it'
        )
    return None


def clear_scratch(root: Path, names: Iterable[str], *, session: str = '', now: float | None = None) -> list[str]:
    """Delete the untracked scratch entries of *root* named in *names*; return them root-relative.

    A link or junction entry is unlinked, never followed; a date directory left empty goes too. Nothing is deleted
    when a name is no untracked entry (a tracked file never is one), when a link inside an entry escapes scratch, or
    when an entry is in use by anyone but *session* (:func:`in_use`).

    Raises:
        ScratchEscape: a name is no untracked entry, or a link inside an entry points outside scratch.
        ScratchInUse: an entry is another live session's, or freshly touched.

    """
    home = scratch_placement(root).scratch
    scratch = (root / home).resolve()
    found = {entry_name(rel, home): rel for rel, _, _ in untracked_scratch(root)}
    wanted = list(dict.fromkeys(entry_name(name, home) for name in names))
    if missing := [name for name in wanted if name not in found]:
        msg = f'{missing}: not an untracked entry of scratch (tracked, or absent); nothing deleted'
        raise ScratchEscape(msg)
    records = owners(root)
    stamp = time.time() if now is None else now
    if busy := [why for name in wanted if (why := in_use(root, found[name], session, records, now=stamp))]:
        msg = (
            f'{RULE}: nothing deleted -- {"; ".join(busy)}. Leave it to its owner (its own Stop names it), or wait '
            f'until it has been quiet {minutes(RECENT_S)}, then discard it with its reason'
        )
        raise ScratchInUse(msg)
    doomed = [(found[name], root / found[name]) for name in wanted]
    if escaping := [link for _, path in doomed for link in _escapes(path, scratch)]:
        shown = ', '.join(link.relative_to(root).as_posix() for link in escaping)
        msg = f'{shown}: a link inside scratch points outside it; nothing deleted. Ask the user before removing it.'
        raise ScratchEscape(msg)
    for _, path in doomed:
        if path.is_junction():
            path.rmdir()
        elif path.is_symlink():
            path.unlink()
        elif not path.is_dir():
            path.chmod(stat.S_IWRITE | stat.S_IREAD)
            path.unlink()
        else:
            shutil.rmtree(path, onexc=_writable)
        prune_dates(path.parent.resolve(), scratch)
    release(root, wanted)
    return [rel for rel, _ in doomed]


def by_owner(root: Path, session: str, *, now: float) -> tuple[list[str], list[tuple[str, Owner | None]]]:
    """*root*'s untracked entries *session* made, and those no live session owns."""
    records, home = owners(root), scratch_placement(root).scratch
    mine: list[str] = []
    loose: list[tuple[str, Owner | None]] = []
    for rel, _, _ in untracked_scratch(root):
        owner = records.get(entry_name(rel, home))
        if owner is not None and owner.session == session:
            mine.append(rel)
        elif owner is None or not live(owner.session, now=now):
            loose.append((rel, owner))
    return mine, loose


def own_entries(root: Path, session: str) -> list[str]:
    """The untracked entries of *root*'s scratch *session* made, oldest first."""
    return by_owner(root, session, now=time.time())[0]


def shown(rels: list[str]) -> str:
    """*rels* joined, eliding past the first :data:`_SHOWN`."""
    return ', '.join(rels[:_SHOWN]) + (' ...' if len(rels) > _SHOWN else '')


def doors(root: Path, rels: list[str]) -> str:
    """How each of *rels* leaves scratch: its suggested class and its door, one per line."""
    held = held_files([root / rel for rel in rels[:_SHOWN]])
    lines = '\n'.join(f'  {door(rel, root / rel, held)}' for rel in rels[:_SHOWN])
    more = '\n  ...' if len(rels) > _SHOWN else ''
    return f'each is promoted to its one owner or discarded, one entry per call, naming why:\n{lines}{more}'


def plural(rels: Sequence[object]) -> str:
    """``N untracked scratch entr(y|ies)``."""
    return f'{len(rels)} untracked scratch entr{"y" if len(rels) == 1 else "ies"}'


def root_of(path: Path) -> tuple[Path, str] | None:
    """The checkout holding *path* and its declared scratch; ``None`` outside one or with no placement."""
    root = path if (path / '.git').exists() else checkout_root(path)
    if root is None:
        return None
    try:
        return root, scratch_placement(root).scratch.strip('/')
    except PlacementNotDeclared:
        return None


def _spelled_roots(command: str, cwd: Path) -> dict[Path, set[str]]:
    """``{checkout root: entry names}`` *command* spells: a relative spelling is the cwd's, an absolute one its own."""
    found: dict[Path, set[str]] = {}
    here = root_of(cwd)
    for prefix in {pre for pre, _ in spelled(command, here[1] if here else 'scratch')} | {''}:
        at = here if not prefix else root_of(Path(prefix).resolve())
        if at is not None:
            names = {name for pre, name in spelled(command, at[1]) if pre == prefix}
            found.setdefault(at[0], set()).update(names)
    return found


def _claim(kind: str, payload: dict, session: str) -> None:
    """Claim for *session* the scratch entries its tool call names: a write by path, a shell command by spelling."""
    tool = payload.get('tool_input') or {}
    now = time.time()
    if kind == 'shell':
        spelled_at: dict[Path, set[str]] = _spelled_roots(
            str(tool.get('command') or ''), Path(payload.get('cwd') or Path.cwd()).resolve()
        )
    else:
        raw = tool.get('file_path') or tool.get('notebook_path')
        if not raw:
            return
        target = Path(raw) if Path(raw).is_absolute() else Path(payload.get('cwd') or Path.cwd()) / raw
        found = root_of(target.resolve().parent)
        if found is None:
            return
        root, rel = found
        inside: tuple[str, ...] = target.resolve().relative_to(root.resolve()).parts
        prefix = tuple(rel.split('/'))
        under = len(inside) > len(prefix) and inside[: len(prefix)] == prefix
        spelled_at: dict[Path, set[str]] = {root: {unit(inside[len(prefix) :])} if under else set()}
    for root, names in spelled_at.items():
        rel = scratch_placement(root).scratch.strip('/')
        for name in {name for name in names if name != SCRATCH_README and not dated(name.split('/'))}:
            path = root / rel / name
            if not (path.exists() or path.is_symlink()):
                if kind == 'write':  # before the write: it is about to make the entry
                    claim(root, name, session, now=now)
            elif now - (made := born(path)) <= CLAIM_WINDOW_S:
                claim(root, name, session, born_at=made, now=now)


def hook_payload(stdin: TextIO | None) -> dict | None:
    """The hook payload on *stdin*; ``None`` when it is no object or names no valid session."""
    try:
        payload = json.load(stdin or sys.stdin)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not valid(str(payload.get('session_id'))):
        return None
    return payload


def _hook(mode: str, rest: list[str], stdin: TextIO | None) -> int:
    """``claim write|shell`` records who made an entry; ``stop`` blocks on what this session made."""
    payload = hook_payload(stdin)
    if payload is None:
        return 0
    session = str(payload['session_id'])
    beat(session)
    if mode == 'claim':
        # a claim is bookkeeping: an unreadable path or placement leaves the entry ownerless, never a fault
        with contextlib.suppress(OSError, ValueError):
            _claim(rest[0] if rest else '', payload, session)
        return 0
    found = None if payload.get('stop_hook_active') else root_of(Path(payload.get('cwd') or Path.cwd()).resolve())
    if found is None:
        return 0
    root = found[0]
    if mine := own_entries(root, session):
        hint = f'{RULE}: this session left {plural(mine)}; {doors(root, mine)}'
        walls.refused_text(root, hint, reason='stop', rule=RULE, session=session)
        emit(json.dumps({'decision': 'block', 'reason': hint}))
    return 0


def owner_label(records: Mapping[str, Owner], name: str, session: str, *, now: float) -> str:
    """Whose entry *name* is, for ``list``: ``this``, ``live <id>``, ``gone <id>``, or ``-``."""
    owner = records.get(name)
    if owner is None:
        return '-'
    if owner.session == session:
        return 'this'
    return f'{"live" if live(owner.session, now=now) else "gone"} {owner.session}'
