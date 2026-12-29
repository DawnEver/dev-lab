"""``frozen resolve``: settle a merge's :data:`~dev_lab.dev.spec.file`; every pin becomes the merged object.

A merge conflicts in the freeze file whenever the other side moved or added a pin. A changed frozen file never stops a
commit (user ruling 2026-12-23), so this door, mid-merge (``MERGE_HEAD`` present), keeps the rows of BOTH parents and
sets each pin to the object the merged index holds at its path; the row of a path the merge drops leaves the file, and
so does a pin the merge base held and one side took out (2026-12-29: every merge brought back two pins a ruling had
dropped). It judges no consent: what no receipt covers is listed by ``frozen unreceipted`` and refused by
``integrate promote``.

ROW UNION (user rulings D70, D78). A pinned TOML file git left conflicted is composed by git's own ``merge-file
--union`` when that is a row-level union of the two sides (:func:`dev_lab.dev._frozen_rows.union_problems`), and
``MERGE_MSG`` records it (:data:`RECORD`). Any other conflicted pinned file is the seat's to resolve; it keeps one
side's pin until the commit moves it (:mod:`dev_lab.dev._frozen_pins`), and is named.

It writes the freeze file, unions the two receipt files' entries when they differ (each entry verifies by its own
signature), stages both, and appends the resolution declaration line :mod:`dev_lab.dev.mergeresolution` accepts to
``MERGE_MSG`` when the parents conflict on the file.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Final, NamedTuple

from dev_lab.dev import _frozen_pins, _frozen_rows
from dev_lab.dev._frozen_apply import set_row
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


__all__ = ['DECLARATION', 'RECORD', 'UNION_DECLARATION', 'Freezing', 'resolve']

#: The ``MERGE_MSG`` line this door writes for a conflicted freeze file (class ``both-needed``).
DECLARATION: Final = (
    '{file}: both-needed -- settled by `frozen resolve`: the rows of both sides, every pin at the merged '
    'object, receipts unioned'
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
#: The index stages of a conflicted path: the merge base, HEAD and MERGE_HEAD.
_BASE, _OURS, _THEIRS = 1, 2, 3
_ROW: Final = re.compile(r'^"(?P<path>[^"]+)"\s*=\s*"(?P<oid>[^"]*)"', re.MULTILINE)


def _git_or_none(root: Path, *args: str) -> bytes | None:
    try:
        return git(root, *args)
    except RuntimeError:
        return None


def _freeze_at(spec: Freezing, root: Path, rev: str) -> tuple[str, dict[str, str], frozenset[str]]:
    text = git(root, 'show', f'{rev}:{spec.file}').decode('utf-8')
    found = spec.parse(text)
    return text, dict(found.frozen), found.rows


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


def _composed(root: Path, path: str) -> tuple[bytes | None, str | None]:
    """Git's own union of conflicted *path*'s three stages, or why there is none."""
    staged = git(root, 'ls-files', '--unmerged', '-z', '--', path).decode('utf-8')
    entries = (entry.partition('\t')[0].split() for entry in staged.split('\0') if entry)
    stages = {int(stage): oid for _, oid, stage in entries}
    if _OURS not in stages or _THEIRS not in stages:
        return None, f'{path}: one parent deletes it'
    if _BASE not in stages:
        return None, f'{path}: both parents add it with no common base, so no row has a base to union from'
    return git(root, 'merge-file', '-p', '--union', '--object-id', stages[_OURS], stages[_BASE], stages[_THEIRS]), None


def _union(root: Path, path: str, pins: dict[str, str | None]) -> tuple[bytes | None, list[str]]:
    """The composed bytes of conflicted TOML *path*, or the causes it is no row union of the two sides.

    *pins*: HEAD's, MERGE_HEAD's and the base's pin of *path*, the blob each side froze.
    """
    texts: dict[str, str | None] = {}
    for rev, pin in pins.items():
        texts[rev], cause = _blob_text(root, rev, path, pin)
        if cause is not None:
            return None, [cause]
    data, cause = _composed(root, path)
    if data is None:
        return None, [cause or f'{path}: no merged bytes']
    try:
        merged = data.decode('utf-8')
    except UnicodeDecodeError:
        return None, [f'{path}: its merged bytes are not UTF-8 text, so they have no rows to union']
    sides = texts['the base'], texts['HEAD'], texts['MERGE_HEAD']
    unparsed = _frozen_rows.parse_problem(path, merged)
    problems = _frozen_rows.union_problems(path, None if unparsed else merged, *sides)
    return data, [*problems, *([unparsed] if unparsed else [])]


def _unions(
    spec: Freezing, root: Path, sides: tuple[dict[str, str], dict[str, str], dict[str, str]]
) -> tuple[dict[str, bytes], list[str]]:
    """Each pinned file git left conflicted: its composed bytes, or a line naming why the seat resolves it."""
    ours, theirs, base = sides
    unions: dict[str, bytes] = {}
    left: list[str] = []
    for path in sorted((set(ours) | set(theirs)) - {spec.file}):
        if not git(root, 'ls-files', '--unmerged', '--', path):
            continue
        pins = {'HEAD': ours.get(path), 'MERGE_HEAD': theirs.get(path), 'the base': base.get(path)}
        data, causes = _union(root, path, pins) if path.endswith('.toml') else (None, [])
        if data is not None and not causes:
            unions[path] = data
        else:
            left.append(
                f'{path} is still conflicted{": " + "; ".join(causes) if causes else ""} -- resolve it and `git add` '
                'it; the commit moves its pin'
            )
    return unions, left


def _base_pins(spec: Freezing, root: Path) -> dict[str, str]:
    """The pins of HEAD's and MERGE_HEAD's merge base; empty when they share none or it freezes nothing."""
    found = _git_or_none(root, 'merge-base', 'HEAD', 'MERGE_HEAD')
    try:
        return _freeze_at(spec, root, found.decode().strip())[1] if found else {}
    except RuntimeError, ValueError:
        return {}


def resolve(spec: Freezing, root: Path) -> tuple[list[str], list[str]]:
    """Settle *root*'s mid-merge freeze file: ``(why it cannot be, the pinned files still the seat's to resolve)``."""
    from dev_lab.dev.mergeresolution import conflicted  # noqa: PLC0415 -- see the suppression's declaration

    if _git_or_none(root, 'rev-parse', '--verify', '--quiet', 'MERGE_HEAD') is None:
        return ['no merge is in progress (MERGE_HEAD absent): `frozen resolve` settles a merge only'], []
    try:
        ours_text, ours, ours_rows = _freeze_at(spec, root, 'HEAD')
        theirs_text, theirs, theirs_rows = _freeze_at(spec, root, 'MERGE_HEAD')
    except (RuntimeError, ValueError) as exc:
        return [f'a parent`s {spec.file} cannot be read: {exc}'], []
    base = _base_pins(spec, root)
    dropped = {path for path in base if (path in ours) != (path in theirs)}
    unions, left = _unions(spec, root, (ours, theirs, base))
    for path, data in unions.items():
        (root / path).write_bytes(data)
    if unions:
        git(root, 'add', '--', *unions)
    merged = {path: pin for path, pin in (theirs | ours).items() if path not in ours_rows | theirs_rows | dropped}
    waiting = {line.split(' is still conflicted', 1)[0] for line in left}
    now = {path: oid for path, oid in _frozen_pins.moved(root, merged).items() if path not in waiting}
    text = _frozen_pins.repinned(
        _text(ours_text, theirs_text, merged), dict.fromkeys(dropped - ours_rows - theirs_rows)
    )
    for path in sorted(theirs_rows - ours_rows):
        text = set_row(text, path, f'{{ mode = "{_frozen_rows.MODE}" }}')
    (root / spec.file).write_text(_frozen_pins.repinned(text, now), encoding='utf-8')
    staged = [spec.file]
    if (receipts := _receipts(spec, root)) is not None:
        (root / spec.receipt).write_bytes(receipts)
        staged.append(spec.receipt)
    git(root, 'add', '--', *staged)
    parents = {rev: git(root, 'rev-parse', '--short=12', rev).decode().strip() for rev in ('HEAD', 'MERGE_HEAD')}
    conflicts = conflicted(root, ['HEAD', 'MERGE_HEAD'])
    declared = dict.fromkeys(staged, DECLARATION) | dict.fromkeys(unions, UNION_DECLARATION)
    lines: list[tuple[str | None, str]] = [(f, said.format(file=f)) for f, said in declared.items() if f in conflicts]
    for path in unions:
        oid = git(root, 'rev-parse', f':{path}').decode().strip()
        lines.append((None, RECORD.format(file=path, oid=oid, ours=parents['HEAD'], theirs=parents['MERGE_HEAD'])))
    _declare(root, lines)
    return [], left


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
