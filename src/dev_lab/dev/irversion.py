"""THE IR VERSION CLASS: what a schema change IS, computed by diffing against a git revision.

``version`` in ``[tool.dev_lab.ir_schema]`` is ``MAJOR.MINOR.PATCH``, one epoch per repo (``docs-src/dev/ir-schema.md``,
"Versioning"). PATCH is docs only; MINOR is additive (a new optional field, record, enum, enum value, quantity,
constant, port domain, dim or module); MAJOR is everything else, and its tracked records migrate once in the same
change. The generator refuses a declared bump below the class it computes here (``IR-VERSION-NOT-BUMPED``).

WHAT IS JUDGED IS THE BRANCH, NOT THE LAST COMMIT: :func:`range_refusal` compares the schema at the merge base with
the declared integration branch (:func:`judged_base`) against the head (or the working tree), so a schema change
committed before regenerating is still asked for its bump, naming the commits that made it. ``verify``, ``irschema
check``/``generate``, the ``ir-version-bumped`` pre-push row (``python -m dev_lab.dev.irversion``, git's ref lines
on stdin) and ``integrate promote`` (the promoted range, from the trunk) all ask here.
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

from dev_lab.dev.ircheck import records_reached
from dev_lab.dev.irmodel import parse
from dev_lab.dev.lanepolicy import policy_at
from dev_lab.dev.rangebase import EMPTY_TREE, NoMergeBaseError, log_range, range_base

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from dev_lab.dev._ir_catalogue import Constant
    from dev_lab.dev.irmodel import IR, Record

__all__ = [
    'Change',
    'Level',
    'at_revision',
    'bump_refusal',
    'classify',
    'declared_level',
    'judged_base',
    'main',
    'pushed',
    'range_refusal',
]

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 60.0
_GENERATE: Final = 'python -m dev_lab.dev.irschema generate'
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


def declared_level(old: tuple[int, int, int], new: tuple[int, int, int]) -> Level | None:
    """The bump *old* -> *new* declares; ``None`` for a version that went backwards."""
    if new < old:
        return None
    for level, (a, b) in zip((Level.MAJOR, Level.MINOR, Level.PATCH), zip(old, new, strict=True), strict=True):
        if b != a:
            return level
    return Level.NONE


def bump_refusal(old: IR | None, new: IR) -> str | None:
    """``IR-VERSION-NOT-BUMPED`` naming the computed class and the reasons, or ``None`` when the bump covers it."""
    change = classify(old, new)
    if old is None or change.level == Level.NONE:
        return None
    was, now = old.declaration.version, new.declaration.version
    declared = declared_level(was, now)
    if declared is not None and declared >= change.level:
        return None
    return (
        f'IR-VERSION-NOT-BUMPED: version {old.declaration.version_text} -> {new.declaration.version_text} declares '
        f'{"a decrease" if declared is None else declared.name}, the change is {change.level.name} '
        f'({"; ".join(change.why)}) -- set [tool.dev_lab.ir_schema] version = "{_next(was, change.level)}" '
        f'(at least) in pyproject.toml, then {_GENERATE}'
    )


def _next(version: tuple[int, int, int], level: Level) -> str:
    """The smallest version above *version* declaring *level*."""
    major, minor, patch = version
    bumped = {Level.MAJOR: (major + 1, 0, 0), Level.MINOR: (major, minor + 1, 0)}.get(level, (major, minor, patch + 1))
    return '.'.join(map(str, bumped))


def at_revision(root: Path, revision: str) -> IR | None:
    """The repo's IR as committed at *revision*; ``None`` when it declared none there."""

    def read(relative: str) -> str:
        done = _door.run(
            [_GIT, '-C', str(root), 'show', f'{revision}:{relative}'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            timeout=_GIT_TIMEOUT_S,
        )
        if done.returncode != 0:
            raise FileNotFoundError(relative)
        return done.stdout

    try:
        return parse(root, read)
    except FileNotFoundError:
        return None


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


def _schema_paths(*irs: IR | None) -> list[str]:
    found = {path for ir in irs if ir for path in (*ir.declaration.modules.values(), ir.declaration.quantities)}
    return sorted(found)


def range_refusal(root: Path, base: str, new: IR | None, head: str = 'HEAD') -> str | None:
    """:func:`bump_refusal` of *new* (*head*'s IR, or the working tree's) against its merge base with *base*.

    The refusal names each commit since the merge base that touched a schema file, or says the change is uncommitted.
    """
    if new is None:
        return None
    try:
        since = range_base(root, base, head)
    except NoMergeBaseError as error:
        return str(error)
    old = None if since == EMPTY_TREE else at_revision(root, since)
    refused = bump_refusal(old, new)
    if refused is None:
        return None
    code, out = _git(root, 'log', '--format=%H %s', *log_range(since, head), '--', *_schema_paths(old, new))
    commits = [f'  {line[:12]}{line[40:]}' for line in out.splitlines() if line] if code == 0 else []
    named = '\n'.join(commits) or '  (uncommitted: the working tree)'
    return f'{refused}\nthe schema changed since {since[:12]} (merge base with {base}) in:\n{named}'


def pushed(root: Path, ref_lines: str, base: str) -> list[str]:
    """One refusal per pushed head (git's pre-push lines) whose IR changed since *base* without its bump."""
    found = []
    for line in ref_lines.splitlines():
        parts = line.split()
        if len(parts) == _REF_LINE_FIELDS and parts[1] != _ZERO:
            refused = range_refusal(root, base, at_revision(root, parts[1]), parts[1])
            found += [f'{parts[2]}: {refused}'] if refused else []
    return found


def main(argv: Sequence[str] | None = None) -> int:
    """The ``ir-version-bumped`` pre-push row: git's ref lines on stdin; exit 1 naming every unbumped head."""
    del argv
    root = Path(_git(Path.cwd(), 'rev-parse', '--show-toplevel')[1].strip() or '.')
    base, why = judged_base(root)
    found = pushed(root, '' if sys.stdin.isatty() else sys.stdin.read(), base)
    for problem in found:
        emit(f'{problem}\n({why})' if why else problem, err=True)
    return 1 if found else 0


if __name__ == '__main__':
    raise SystemExit(main())
