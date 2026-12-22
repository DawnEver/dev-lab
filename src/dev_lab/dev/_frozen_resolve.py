"""``frozen resolve``: settle a sync merge's :data:`~dev_lab.dev.spec.file` from pins the parents receipted.

THE WALL IT OPENS (a consumer, #3600 vs #3590). A task's integration branch merging the trunk conflicts in the freeze
file whenever the trunk landed another task's pin: both sides hold receipted rows, nothing new is frozen, yet no
agent may hand-resolve a frozen file, so the seat waited on the user. Mid-merge (``MERGE_HEAD`` present) this
door RECOMPUTES every row the two parents' freeze files disagree on from the merged index, and admits the result
ONLY when each such row's merged object (blob or tree) equals the pin one parent holds AND that parent's own tree
holds that object at the path -- the bytes are a side's already-receipted bytes, so the merge freezes nothing new.
A rows-mode entry, a ``self`` entry or a deletion on one side admits nothing: those are the user's.

ROW UNION (user rulings D70, D78). A pinned TOML file often merges to bytes neither parent pinned although every row
in them was receipted on one side -- each side added its own row. Such a file is admitted ROW BY ROW
(:func:`dev_lab.dev._frozen_rows.union_problems`): against the pinned blobs of HEAD, MERGE_HEAD and their merge base,
every merged row must equal that row on one side or at the base, and no row may have changed differently on both
sides. A file git left conflicted is first composed by git's own ``merge-file --union`` and must still parse. The
file is re-pinned to its merged blob, and ``MERGE_MSG`` records why, naming both parents (:data:`RECORD`); a refusal
names each new or conflicting row, the rows a forum pass or the user's receipt still has to settle.

It writes the freeze file (the parent's text whose rows it matches, else HEAD's text with the other side's rows set),
unions the two receipt files' entries when they differ (each entry verifies by its own signature), stages both, and
appends the resolution declaration line :mod:`dev_lab.dev.mergeresolution` accepts to ``MERGE_MSG`` when the parents
conflict on the file.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Final, NamedTuple

from dev_lab.dev import _frozen_rows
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


__all__ = ['DECLARATION', 'RECORD', 'REFUSED', 'UNION_DECLARATION', 'Freezing', 'resolve']

#: The ``MERGE_MSG`` line this door writes for a conflicted freeze file (class ``both-needed``).
DECLARATION: Final = (
    '{file}: both-needed -- settled by `frozen resolve`: every changed pin is a parent`s receipted pin of '
    'identical bytes, receipts unioned'
)
#: The ``MERGE_MSG`` line for a conflicted pinned TOML file this door composed as a row union.
UNION_DECLARATION: Final = (
    '{file}: both-needed -- settled by `frozen resolve`: a row-level union, every row one parent`s receipted row'
)
#: The ``MERGE_MSG`` line recording each re-pin of a row union, naming both parents (conflicted or not).
RECORD: Final = (
    'Frozen-Row-Union: {file} re-pinned to {oid} -- every row is a receipted row of HEAD {ours} or MERGE_HEAD '
    '{theirs} (or of their base), none changed differently on both sides (user rulings D70, D78)'
)
#: Said after every refused ``resolve``: the merge holds a fact no parent's receipt covers, so it is the user's.
REFUSED: Final = (
    'resolve admits only pins whose merged bytes are one parent`s receipted pin, or a TOML file whose every row is '
    'one parent`s receipted row; each row named above is new or conflicting: a forum pass or the user`s receipt '
    'settles it'
)
#: The index stages of a conflicted path: the merge base, HEAD and MERGE_HEAD.
_BASE, _OURS, _THEIRS = 1, 2, 3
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


def _text(ours: str, theirs: str, merged: dict[str, str]) -> str:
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
    out += [f'"{p}" = "{merged[p]}"\n' for p in merged if p not in seen]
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


def _blob_text(root: Path, rev: str, path: str, pin: str | None) -> tuple[str | None, str | None]:
    """The text *rev*'s pin of *path* holds (``None``: it pins none) and ``None``, or ``None`` and why it cannot."""
    if pin is None:
        return None, None
    kind = _git_or_none(root, 'cat-file', '-t', pin)
    if kind is None:
        return None, f'{path}: {rev} pins {pin[:12]}, which this repository does not hold -- fetch it, resolve again'
    if kind.strip() != b'blob':
        return None, f'{path}: {rev} pins a {kind.decode().strip()}, not a file, so it has no rows to union'
    try:
        return git(root, 'cat-file', 'blob', pin).decode('utf-8'), None
    except UnicodeDecodeError:
        return None, f'{path}: {rev}`s pinned blob is not UTF-8 text, so it has no rows to union'


def _merged_bytes(root: Path, path: str) -> tuple[bytes | None, bool, str | None]:
    """*path*'s merged bytes and whether this door composed them (git left it conflicted), or why there are none."""
    staged = git(root, 'ls-files', '--unmerged', '-z', '--', path).decode('utf-8')
    if staged:
        entries = (entry.partition('\t')[0].split() for entry in staged.split('\0') if entry)
        stages = {int(stage): oid for _, oid, stage in entries}
        if _OURS not in stages or _THEIRS not in stages:
            return None, False, f'{path}: one parent deletes it, and a deletion of a frozen path is the user`s'
        if _BASE not in stages:
            return None, False, f'{path}: both parents add it with no common base, so no row has a base to union from'
        union = git(root, 'merge-file', '-p', '--union', '--object-id', stages[_OURS], stages[_BASE], stages[_THEIRS])
        return union, True, None
    try:
        found = index_object(root, path)
    except InspectionFailed as failed:
        return None, False, f'{path}: its merged object cannot be read ({failed}) -- resolve its files first'
    if found is None:
        return None, False, f'{path}: absent from the merged tree, so the merge deletes a frozen path'
    return git(root, 'cat-file', 'blob', found[1]), False, None


def _union(root: Path, path: str, pins: dict[str, str | None]) -> tuple[bytes | None, list[str]]:
    """The bytes to write for TOML *path* (``None``: the index holds them), or the causes it is no row union.

    *pins*: HEAD's, MERGE_HEAD's and the base's pin of *path*, each side's receipted blob.
    """
    texts: dict[str, str | None] = {}
    for rev, pin in pins.items():
        texts[rev], cause = _blob_text(root, rev, path, pin)
        if cause is not None:
            return None, [cause]
    data, composed, cause = _merged_bytes(root, path)
    if cause is not None or data is None:
        return None, [cause or f'{path}: no merged bytes']
    try:
        merged = data.decode('utf-8')
    except UnicodeDecodeError:
        return None, [f'{path}: its merged bytes are not UTF-8 text, so they have no rows to union']
    sides = texts['the base'], texts['HEAD'], texts['MERGE_HEAD']
    if (unparsed := _frozen_rows.parse_problem(path, merged)) is not None:
        conflicts = _frozen_rows.union_problems(path, None, *sides)
        return None, [*conflicts, f'{unparsed} -- the merged file is no TOML file, so its rows cannot be judged']
    problems = _frozen_rows.union_problems(path, merged, *sides)
    return (data if composed else None), problems


def _merged(
    self_pin: str, root: Path, sides: tuple[dict[str, str], dict[str, str], dict[str, str]]
) -> tuple[dict[str, str], list[str], dict[str, bytes | None]]:
    """Every row both parents agree on, and each row they do not recomputed and admitted; the causes refused.

    *sides*: the pins of HEAD, MERGE_HEAD and their merge base. The third result holds each TOML file admitted as a
    row union, with the bytes to write when this door composed them (``None``: the index holds them).
    """
    ours, theirs, base = sides
    merged: dict[str, str] = {}
    problems: list[str] = []
    unions: dict[str, bytes | None] = {}
    for path in sorted(set(ours) | set(theirs)):
        pins = {'HEAD': ours.get(path), 'MERGE_HEAD': theirs.get(path)}
        if pins['HEAD'] == pins['MERGE_HEAD']:
            merged[path] = ours[path]
        elif self_pin in pins.values():
            problems.append(f'{path}: `{self_pin}` on one side only')
        else:
            pin, cause = _admitted(root, path, pins)
            if cause is not None and path.endswith('.toml'):
                data, causes = _union(root, path, pins | {'the base': base.get(path)})
                if not causes:
                    unions[path] = data
                    continue
                cause = '; '.join(causes)
            problems += [cause] if cause is not None else []
            merged |= {path: pin} if pin is not None else {}
    return merged, problems, unions


def _base_pins(spec: Freezing, root: Path) -> dict[str, str]:
    """The pins of HEAD's and MERGE_HEAD's merge base; empty when they share none or it freezes nothing."""
    found = _git_or_none(root, 'merge-base', 'HEAD', 'MERGE_HEAD')
    try:
        return _freeze_at(spec, root, found.decode().strip())[1] if found else {}
    except RuntimeError, ValueError:
        return {}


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
    merged, problems, unions = _merged(spec.self_pin, root, (ours, theirs, _base_pins(spec, root)))
    if ours_rows != theirs_rows:
        problems.append(f'the rows-mode paths differ ({sorted(ours_rows ^ theirs_rows)}): a mode change is the user`s')
    if problems:
        return [*problems, REFUSED]
    for path, data in unions.items():
        if data is not None:
            (root / path).write_bytes(data)
    if unions:
        git(root, 'add', '--', *unions)
        merged |= {path: git(root, 'rev-parse', f':{path}').decode().strip() for path in unions}
    (root / spec.file).write_text(_text(ours_text, theirs_text, merged), encoding='utf-8')
    staged = [spec.file]
    if (receipts := _receipts(spec, root)) is not None:
        (root / spec.receipt).write_bytes(receipts)
        staged.append(spec.receipt)
    git(root, 'add', '--', *staged)
    parents = {rev: git(root, 'rev-parse', '--short=12', rev).decode().strip() for rev in ('HEAD', 'MERGE_HEAD')}
    conflicts = conflicted(root, ['HEAD', 'MERGE_HEAD'])
    declared = dict.fromkeys(staged, DECLARATION) | dict.fromkeys(unions, UNION_DECLARATION)
    lines: list[tuple[str | None, str]] = [(f, said.format(file=f)) for f, said in declared.items() if f in conflicts]
    lines += [
        (None, RECORD.format(file=f, oid=merged[f], ours=parents['HEAD'], theirs=parents['MERGE_HEAD'])) for f in unions
    ]
    _declare(root, lines)
    return []


def _declare(root: Path, wanted: list[tuple[str | None, str]]) -> None:
    """Append each line of *wanted* to ``MERGE_MSG`` unless the message already holds it or declares its file."""
    msg_path = root / git(root, 'rev-parse', '--git-path', 'MERGE_MSG').decode().strip()
    message = msg_path.read_text(encoding='utf-8') if msg_path.exists() else ''
    lines = [
        line
        for f, line in wanted
        if line not in message and (f is None or not re.search(rf'^{re.escape(f)}:', message, re.MULTILINE))
    ]
    if lines:
        sep = '' if not message or message.endswith('\n') else '\n'
        msg_path.write_text(message + sep + '\n'.join(lines) + '\n', encoding='utf-8')
