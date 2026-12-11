"""``frozen resolve``: settle a sync merge's :data:`~dev_lab.dev.spec.file` from pins the parents receipted.

THE WALL IT OPENS (a consumer, #3600 vs #3590). A task's integration branch merging the trunk conflicts in the freeze
file whenever the trunk landed another task's pin: both sides hold receipted rows, nothing new is frozen, yet no
agent may hand-resolve a frozen file, so the seat waited on the user. Mid-merge (``MERGE_HEAD`` present) this
door RECOMPUTES every row the two parents' freeze files disagree on from the merged index, and admits the result
ONLY when each such row's merged object (blob or tree) equals the pin one parent holds AND that parent's own tree
holds that object at the path -- the bytes are a side's already-receipted bytes, so the merge freezes nothing new.
A rows-mode entry, a ``self`` entry or a deletion on one side admits nothing: those are the user's.

It writes the freeze file (the parent's text whose rows it matches, else HEAD's text with the other side's rows set),
unions the two receipt files' entries when they differ (each entry verifies by its own signature), stages both, and
appends the resolution declaration line :mod:`dev_lab.dev.mergeresolution` accepts to ``MERGE_MSG`` when the parents
conflict on the file.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Final, NamedTuple

from dev_lab.dev._frozen_index import InspectionFailed, index_object
from dev_lab.dev._frozen_since import git

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_lab.dev.frozen import Freeze


class Freezing(NamedTuple):
    """What :mod:`dev_lab.dev.frozen` owns and hands in: its file names, its ``self`` pin and its parser."""

    file: str
    receipt: str
    self_pin: str
    parse: Callable[[str], Freeze]


__all__ = ['DECLARATION', 'REFUSED', 'Freezing', 'resolve']

#: The ``MERGE_MSG`` line this door writes for a conflicted freeze file (class ``both-needed``).
DECLARATION: Final = (
    '{file}: both-needed -- settled by `frozen resolve`: every changed pin is a parent`s receipted pin of '
    'identical bytes, receipts unioned'
)
#: Said after every refused ``resolve``: the merge holds a fact no parent's receipt covers, so it is the user's.
REFUSED: Final = (
    'resolve admits only rows whose merged bytes are one parent`s receipted pin; anything else is a new frozen fact'
)
_ROW: Final = re.compile(r'^"(?P<path>[^"]+)"\s*=\s*"(?P<oid>[^"]*)"', re.MULTILINE)


def _git_or_none(root: Path, *args: str) -> bytes | None:
    try:
        return git(root, *args)
    except RuntimeError:
        return None


def _object_at(root: Path, rev: str, path: str) -> str | None:
    found = _git_or_none(root, 'rev-parse', '--verify', '--quiet', f'{rev}:{path}')
    return found.decode().strip() if found else None


def _freeze_at(spec: Freezing, root: Path, rev: str) -> tuple[str, dict[str, str], frozenset[str]]:
    text = git(root, 'show', f'{rev}:{spec.file}').decode('utf-8')
    found = spec.parse(text)
    return text, dict(found.frozen), found.rows


def _admitted(root: Path, path: str, pins: dict[str, str | None]) -> tuple[str | None, str | None]:
    """The merged pin of *path* and ``None``, or ``None`` and the cause it is not admitted."""
    if git(root, 'ls-files', '--unmerged', '--', path):
        return None, f'{path}: still conflicted in the index -- resolve its files to one side`s bytes first'
    try:
        found = index_object(root, path)
    except InspectionFailed as failed:
        return None, f'{path}: its merged object cannot be read ({failed}) -- resolve its files first'
    if found is None:
        return None, f'{path}: absent from the merged tree, so the merge deletes a frozen path'
    merged = found[1]
    for rev, pin in pins.items():
        if pin == merged and _object_at(root, rev, path) == merged:
            return merged, None
    said = ', '.join(f'{rev} pins {pin[:12] if pin else "nothing"}' for rev, pin in pins.items())
    return None, f'{path}: merged {found[0]} {merged[:12]} is no parent`s receipted pin ({said})'


def _text(ours: str, theirs: str, merged: dict[str, str], their_rows: dict[str, str]) -> str:
    """The merged freeze file text: a parent's own text when its rows are the merge's, else ours with theirs set."""
    for text in (ours, theirs):
        if {m['path']: m['oid'] for m in _ROW.finditer(text)} == merged:
            return text
    lines = ours.splitlines(keepends=True)
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if (m := _ROW.match(line)) and m['path'] in merged:
            seen.add(m['path'])
        out.append(line.replace(f'"{m["oid"]}"', f'"{merged[m["path"]]}"', 1) if m and m['path'] in merged else line)
    if out and not out[-1].endswith('\n'):
        out[-1] += '\n'
    out += [their_rows[p] for p in merged if p not in seen]
    return ''.join(out)


def _receipts(spec: Freezing, root: Path) -> bytes | None:
    """The union of both parents' receipt entries, or ``None`` when they agree."""
    sides = [_git_or_none(root, 'show', f'{rev}:{spec.receipt}') for rev in ('HEAD', 'MERGE_HEAD')]
    if sides[0] == sides[1]:
        return None
    entries: list[object] = []
    for raw in filter(None, sides):
        for entry in json.loads(raw).get('receipts', []):
            if entry not in entries:
                entries.append(entry)
    return (json.dumps({'receipts': entries}, indent=2) + '\n').encode('utf-8')


def _merged(
    self_pin: str, root: Path, ours: dict[str, str], theirs: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    """Every row both parents agree on, and each row they do not recomputed and admitted; the causes refused."""
    merged: dict[str, str] = {}
    problems: list[str] = []
    for path in sorted(set(ours) | set(theirs)):
        pins = {'HEAD': ours.get(path), 'MERGE_HEAD': theirs.get(path)}
        if pins['HEAD'] == pins['MERGE_HEAD']:
            merged[path] = ours[path]
        elif self_pin in pins.values():
            problems.append(f'{path}: `{self_pin}` on one side only')
        else:
            pin, cause = _admitted(root, path, pins)
            problems += [cause] if cause is not None else []
            merged |= {path: pin} if pin is not None else {}
    return merged, problems


def resolve(spec: Freezing, root: Path) -> list[str]:
    """Settle *root*'s mid-merge freeze file; the causes it is not admitted, else empty (written and staged)."""
    from dev_lab.dev.mergeresolution import conflicted  # noqa: PLC0415 -- see the suppression's declaration

    if _git_or_none(root, 'rev-parse', '--verify', '--quiet', 'MERGE_HEAD') is None:
        return ['no merge is in progress (MERGE_HEAD absent): `frozen resolve` settles a sync merge only']
    try:
        ours_text, ours, ours_rows = _freeze_at(spec, root, 'HEAD')
        theirs_text, theirs, theirs_rows = _freeze_at(spec, root, 'MERGE_HEAD')
    except (RuntimeError, ValueError) as exc:
        return [f'a parent`s {spec.file} cannot be read: {exc}']
    merged, problems = _merged(spec.self_pin, root, ours, theirs)
    if ours_rows != theirs_rows:
        problems.append(f'the rows-mode paths differ ({sorted(ours_rows ^ theirs_rows)}): a mode change is the user`s')
    if problems:
        return [*problems, REFUSED]
    their_lines = {m['path']: m.group(0) + '\n' for m in _ROW.finditer(theirs_text)}
    (root / spec.file).write_text(_text(ours_text, theirs_text, merged, their_lines), encoding='utf-8')
    staged = [spec.file]
    if (receipts := _receipts(spec, root)) is not None:
        (root / spec.receipt).write_bytes(receipts)
        staged.append(spec.receipt)
    git(root, 'add', '--', *staged)
    _declare(root, [f for f in staged if f in conflicted(root, ['HEAD', 'MERGE_HEAD'])])
    return []


def _declare(root: Path, files: list[str]) -> None:
    """Append each conflicted *files*' declaration line to ``MERGE_MSG`` unless the message already names it."""
    msg_path = root / git(root, 'rev-parse', '--git-path', 'MERGE_MSG').decode().strip()
    message = msg_path.read_text(encoding='utf-8') if msg_path.exists() else ''
    lines = [DECLARATION.format(file=f) for f in files if not re.search(rf'^{re.escape(f)}:', message, re.MULTILINE)]
    if lines:
        sep = '' if not message or message.endswith('\n') else '\n'
        msg_path.write_text(message + sep + '\n'.join(lines) + '\n', encoding='utf-8')
