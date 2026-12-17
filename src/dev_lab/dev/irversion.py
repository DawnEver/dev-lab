"""THE IR CHANGE CLASS: what a schema change IS, computed by diffing against a git revision.

The version is ``MAJOR.MINOR.PATCH`` in ``[tool.dev_lab.ir_schema] version_file``, one epoch per repo
(``docs-src/dev/ir-schema.md``, "Versioning"), and NO BRANCH WRITES IT (D220): the landing derives it from the class
computed here (:func:`dev_lab.dev.irstamp.stamp`). PATCH is docs only; MINOR is additive (a new optional field,
record, enum, enum value, quantity, constant, port domain, dim or module); MAJOR is everything else, and its tracked
records migrate once in the same change.

WHAT IS CLASSED IS THE BRANCH, NOT THE LAST COMMIT: :func:`change_since` compares the schema at the merge base with
the declared integration branch (:func:`judged_base`) against the head. The ``ir-change-class`` pre-push row
(``python -m dev_lab.dev.irversion``, git's ref lines on stdin) prints each pushed head's class and always exits 0:
it reports, it never asks a seat to edit a version.
"""

from __future__ import annotations

import dataclasses
import enum
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev._ir_errors import IRSchemaError
from dev_lab.dev.ircheck import records_reached
from dev_lab.dev.irmodel import parse
from dev_lab.dev.lanepolicy import policy_at
from dev_lab.dev.rangebase import EMPTY_TREE, NoMergeBaseError, range_base

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from dev_lab.dev._ir_catalogue import Constant
    from dev_lab.dev.irmodel import IR, Record

__all__ = [
    'Change',
    'Level',
    'at_revision',
    'change_since',
    'classify',
    'judged_base',
    'main',
    'pushed',
]

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 60.0
_ZERO: Final = '0' * 40
_REF_LINE_FIELDS: Final = 4


class Level(enum.IntEnum):
    """How far a change reaches; ordered, so a declared bump compares against a computed one."""

    NONE = 0
    PATCH = 1
    MINOR = 2
    MAJOR = 3


@dataclass(frozen=True)
class Change:
    """The class of a change, the records it touches (qualified), and one line per reason."""

    level: Level
    records: frozenset[str] = frozenset()
    why: tuple[str, ...] = ()


def _undocumented(record: Record) -> tuple:
    return tuple(dataclasses.replace(f, doc='') for f in record.fields)


def _record_level(old: Record, new: Record) -> tuple[Level, str]:
    if _undocumented(old) == _undocumented(new):
        return (Level.PATCH, 'docs') if (old.doc, old.fields) != (new.doc, new.fields) else (Level.NONE, '')
    before = {f.name: dataclasses.replace(f, doc='') for f in old.fields}
    after = {f.name: dataclasses.replace(f, doc='') for f in new.fields}
    if any(name not in after or after[name] != f for name, f in before.items()):
        return Level.MAJOR, 'a field was removed or changed'
    if any(not after[name].optional for name in after.keys() - before.keys()):
        return Level.MAJOR, 'a required field was added'
    return Level.MINOR, 'an optional field was added'


def _records(ir: IR) -> dict[str, Record]:
    return {f'{m.name}.{r.name}': r for m in ir.modules.values() for r in m.records.values()}


def _enum_users(ir: IR, qualified_enum: str) -> set[str]:
    return {
        name
        for name, record in _records(ir).items()
        for f in record.fields
        if qualified_enum in (f.type.target, f.type.item.target if f.type.item else '')
    }


def _containers(ir: IR, touched: set[str]) -> set[str]:
    """*touched* plus every record that holds one of them by value, transitively."""
    records = _records(ir)
    grown = set(touched)
    while True:
        more = {name for name, record in records.items() if grown & set(records_reached(record))} - grown
        if not more:
            return grown
        grown |= more


def _pinned(constant: Constant | None) -> tuple[float, str] | None:
    """What a reader depends on in a constant: its value and unit (its citation and reason are documentation)."""
    return None if constant is None else (constant.value, constant.unit)


def _catalogue_level(old: IR, new: IR) -> tuple[Level, str]:
    if any(new.quantities.get(n) != q for n, q in old.quantities.items()):
        return Level.MAJOR, 'a quantity was removed or changed'
    if any(new.port_domains.get(n) != d for n, d in old.port_domains.items()):
        return Level.MAJOR, 'a port domain was removed or changed'
    if any(_pinned(new.constants.get(n)) != _pinned(c) for n, c in old.constants.items()):
        return Level.MAJOR, 'a constant was removed or its value or unit changed'
    if new.quantities.keys() - old.quantities.keys() or new.port_domains.keys() - old.port_domains.keys():
        return Level.MINOR, 'a quantity or port domain was added'
    if new.constants.keys() - old.constants.keys():
        return Level.MINOR, 'a constant was added'
    return Level.NONE, ''


type _Note = tuple[Level, str, set[str]]


def _record_notes(old: IR, new: IR) -> Iterator[_Note]:
    before, after = _records(old), _records(new)
    for name in before.keys() - after.keys():
        yield Level.MAJOR, f'{name} was removed', {name}
    for name in after.keys() - before.keys():
        yield Level.MINOR, f'{name} was added', {name}
    for name in before.keys() & after.keys():
        found, reason = _record_level(before[name], after[name])
        yield found, f'{name}: {reason}', {name}


def _module_notes(old: IR, new: IR) -> Iterator[_Note]:
    for module in old.modules.values():
        other = new.modules.get(module.name)
        for enum_name, old_enum in module.enums.items():
            qualified = f'{module.name}.{enum_name}'
            new_enum = None if other is None else other.enums.get(enum_name)
            if new_enum is None or not set(old_enum.values) <= set(new_enum.values):
                yield Level.MAJOR, f'{qualified}: a value was removed', _enum_users(old, qualified)
            elif new_enum.values != old_enum.values:
                yield Level.MINOR, f'{qualified}: a value was added', _enum_users(new, qualified)
        if other is not None and any(other.dims.get(d) != b for d, b in module.dims.items()):
            yield Level.MAJOR, f'{module.name}: a dim bound was removed or changed', set()


def _text_moved(old: IR, new: IR) -> bool:
    sources = any(old.modules[m].source != n.source for m, n in new.modules.items() if m in old.modules)
    return sources or old.catalogue_source != new.catalogue_source


def classify(old: IR | None, new: IR) -> Change:
    """The class of the change from *old* (``None``: no IR before) to *new*."""
    if old is None:
        return Change(Level.MINOR, frozenset(_records(new)), ('the IR is new',))
    level, catalogue_why = _catalogue_level(old, new)
    notes = [(level, catalogue_why, set()), *_record_notes(old, new), *_module_notes(old, new)]
    notes = [note for note in notes if note[0] > Level.NONE]
    if not notes and _text_moved(old, new):
        notes = [(Level.PATCH, 'docs', set())]
    touched = set().union(*(names for _, _, names in notes))
    current = set(_records(new))
    records = _containers(new, touched & current) | (touched - current)
    return Change(max((n[0] for n in notes), default=Level.NONE), frozenset(records), tuple(n[1] for n in notes))


def at_revision(root: Path, revision: str, env: Mapping[str, str] | None = None) -> IR | None:
    """The repo's IR as committed at *revision* (any tree-ish); ``None`` when it declared none there.

    *env* is git's environment (a throwaway landing clone passes its credential header for a lazy blob fetch).
    """

    def read(relative: str) -> str:
        done = _door.run(
            [_GIT, '-C', str(root), 'show', f'{revision}:{relative}'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            timeout=_GIT_TIMEOUT_S,
            env=None if env is None else dict(env),
        )
        if done.returncode != 0:
            raise FileNotFoundError(relative)
        return done.stdout

    try:
        return parse(root, read)
    except FileNotFoundError:
        return None
    except IRSchemaError as error:
        if error.code == 'IR-NO-VERSION-FILE':  # history before D220 holds no stamp base: classed as new
            return None
        raise


def _git(root: Path, *args: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    return done.returncode, done.stdout


def judged_base(root: Path) -> tuple[str, str]:
    """What a branch's schema change is judged from: ``origin/<integration>``, else the local one, else ``HEAD``.

    The second item is empty for the integration branch, else the sentence naming why ``HEAD`` stands in.
    """
    try:
        integration = policy_at(root, 'HEAD').integration
    except ValueError, RuntimeError, OSError, subprocess.CalledProcessError:
        return 'HEAD', 'no [tool.dev_lab.integrator] integration is declared at HEAD, so the change is judged from HEAD'
    for ref in (f'origin/{integration}', integration):
        if _git(root, 'rev-parse', '--verify', '-q', f'{ref}^{{commit}}')[0] == 0:
            return ref, ''
    return 'HEAD', f'neither origin/{integration} nor {integration} exists here, so the change is judged from HEAD'


def change_since(root: Path, base: str, head: str) -> tuple[str, Change] | str:
    """``(merge base, class)`` of *head*'s IR against its merge base with *base*; the reason line when unreadable."""
    try:
        since = range_base(root, base, head)
    except NoMergeBaseError as error:
        return str(error)
    new = at_revision(root, head)
    if new is None:
        return since, Change(Level.NONE)
    return since, classify(None if since == EMPTY_TREE else at_revision(root, since), new)


def pushed(root: Path, ref_lines: str, base: str) -> list[str]:
    """One line per pushed head (git's pre-push lines) naming its IR change class since its merge base with *base*."""
    found: list[str] = []
    for line in ref_lines.splitlines():
        parts = line.split()
        if len(parts) != _REF_LINE_FIELDS or parts[1] == _ZERO:
            continue
        try:
            got = change_since(root, base, parts[1])
        except IRSchemaError as error:
            found.append(f'{parts[2]}: the IR could not be read: {error}')
            continue
        if isinstance(got, str):
            found.append(f'{parts[2]}: {got}')
        elif got[1].level > Level.NONE:
            since, change = got
            found.append(
                f'ir-change-class: {parts[2]} changes the IR, class {change.level.name} since {since[:12]} '
                f'({"; ".join(change.why)}); the landing stamps the version (D220), nothing to edit'
            )
    return found


def main(argv: Sequence[str] | None = None) -> int:
    """The ``ir-change-class`` pre-push row: git's ref lines on stdin; prints each head's class, exits 0."""
    del argv
    root = Path(_git(Path.cwd(), 'rev-parse', '--show-toplevel')[1].strip() or '.')
    base, why = judged_base(root)
    for line in pushed(root, '' if sys.stdin.isatty() else sys.stdin.read(), base):
        emit(f'{line} ({why})' if why else line, err=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
