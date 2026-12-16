"""THE PROVENANCE REGISTRY -- what a kit module says about the consumer file it replaced, as DATA.

SPLIT OUT OF :mod:`dev_lab.dev.supersede` because it is a different subject: that module GRADES a
roster against a kit, and this one reads and audits the kit's own declaration. Every name here is
re-exported there, so a consumer imports one module and never learns where the seam falls.

WHY THE DECLARATION IS DATA AND NOT PROSE. :mod:`dev_lab.dev.supersede`'s PROVENANCE detector
reads a docstring, which is a convention: a module that forgets to name its consumer is silent, and a
silent module is indistinguishable from one with nothing to say. MEASURED 2026-09-17 --
:mod:`dev_lab.dev.famtests.rulespages` published ``page_lines``/``ratchet_breaks``/
``assert_rules_ratchet`` over a consumer's whole subject, named no consumer path, and was imported by
nobody, so BOTH detectors went silent and the row graded UNTOUCHED. A registry turns the omission
into a RED: :func:`undeclared_modules` names a published module that has no row.

OVERLAP IS STILL NOT A DETECTOR, and this row is why the question was asked again rather than
answered by promoting it. MEASURED on that same file: the consumer shares exactly ONE of its six
public names with the kit module that supersedes it (``ratchet_breaks``; ``rule_pages`` became
``page_lines``), so a surface-overlap detector would have MISSED this row too while re-admitting the
``_symbol_coverage``/``checkout`` false positive the refusal was protecting against.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:  # a type-only import: `supersede` imports THIS module, and a cycle is not a type.
    from .supersede import KitModule

__all__ = [
    'ADOPTED_BY',
    'MODULE_DECLARATION',
    'ORIGINAL',
    'ORIGINAL_ROWS',
    'PROVENANCE_ROWS',
    'SUPERSEDES',
    'DeclaredTwice',
    'provenance_rows',
    'undeclared_modules',
]

#: Where a kit module states its provenance as DATA, read beside the directory it belongs to, and the
#: name the registry is bound to in it. Prose alone is a convention: MEASURED 2026-09-17,
#: ``famtests.rulespages`` published a superset of a consumer file's whole subject, named no consumer
#: and was imported by nobody -- so BOTH detectors were silent on the very shape this module exists
#: to catch. A row is a MECHANISM because :func:`undeclared_modules` reds on a module that has none.
PROVENANCE_ROWS = '_provenance_rows.py'
_ROWS_NAME = 'PROVENANCE'

#: The files of bare names declared :data:`ORIGINAL`, beside the claims: a name claims nothing, so it is no row.
#: Split by responsibility (remote doors, memory and rem, the IR schema, machine declaration, the static checks,
#: the verify run and its store, the toolchains and the lock, the agent hooks apart) at the module-size band. The
#: forge file is gone: its modules declare themselves (:data:`MODULE_DECLARATION`, O54).
ORIGINAL_ROWS = (
    '_original_rows.py',
    '_original_rows_remote.py',
    '_original_rows_memory.py',
    '_original_rows_ir.py',
    '_original_rows_guards.py',
    '_original_rows_machine.py',
    '_original_rows_checks.py',
    '_original_rows_verify.py',
    '_original_rows_toolchain.py',
    '_original_rows_hooks.py',
)
_ORIGINALS_NAME = 'ORIGINAL_MODULES'

#: The name a module binds its OWN provenance row to (O54, D87): ``__provenance__ = ('original',)`` or
#: ``('supersedes', <consumer path>, ...)``. Declared where the module lives, so no PR appends to a central list;
#: the central files above shrink as their modules move here, and one module declared in both is refused.
MODULE_DECLARATION = '__provenance__'

#: What a row may say, and only the first of them opens a provenance case. A consumer that DELEGATES
#: has not been replaced, and folding the two together is the false positive already measured here:
#: ``verify``'s prose names ``scripts/gate/runner.py`` as the tree it was carved from, and that file
#: shares 0 of its 51 names. :data:`ORIGINAL` is a module with no consumer fork behind it at all.
SUPERSEDES = 'supersedes'
ADOPTED_BY = 'adopted_by'
ORIGINAL = 'original'
_KINDS = frozenset({SUPERSEDES, ADOPTED_BY, ORIGINAL})


def provenance_rows(directory: Path) -> dict[str, tuple[str, ...]]:
    """Read :data:`PROVENANCE_ROWS`, :data:`ORIGINAL_ROWS` and each module's :data:`MODULE_DECLARATION` AS SOURCE.

    An absent file is no rows. Absent is permitted because a kit directory is an argument here and a
    planted one has no registry. What is NOT permitted is a shipped registry that misses a module,
    and that is :func:`undeclared_modules`. A module named in BOTH files is refused: one provenance each.
    """
    claims = cast('dict[str, tuple[str, ...]]', _literal(directory / PROVENANCE_ROWS, _ROWS_NAME, {}))
    originals = tuple(
        name
        for file in ORIGINAL_ROWS
        for name in cast('tuple[str, ...]', _literal(directory / file, _ORIGINALS_NAME, ()))
    )
    rows = {name: tuple(row) for name, row in claims.items()}
    if both := sorted(set(rows) & set(originals)):
        raise DeclaredTwice(both)
    rows |= dict.fromkeys(originals, (ORIGINAL,))
    own = _own_declarations(directory)
    if both := sorted(set(rows) & set(own)):
        raise DeclaredTwice(both)
    return rows | own


def _own_declarations(directory: Path) -> dict[str, tuple[str, ...]]:
    """Every published module's own :data:`MODULE_DECLARATION`, read as source (O54, D87).

    Named as the census names it: a module by its stem, a package by its directory (its ``__init__``).
    A private path declares nothing: it is not published, so it has no provenance to state.
    """
    out: dict[str, tuple[str, ...]] = {}
    for path in sorted(directory.rglob('*.py')):
        parts = path.relative_to(directory).parts
        package = parts[-1] == '__init__.py'
        if any(part.startswith('_') for part in (parts[:-1] if package else parts)):
            continue
        text = path.read_text(encoding='utf-8')
        if MODULE_DECLARATION not in text:
            continue
        row = _literal(path, MODULE_DECLARATION, None)
        if row is not None:
            out[path.parent.name if package else path.stem] = tuple(cast('tuple[str, ...]', row))
    return out


class DeclaredTwice(ValueError):
    """A module is declared ``original`` AND given a claiming row: one module has one provenance."""

    def __init__(self, names: list[str]) -> None:
        super().__init__(
            f'declared {ORIGINAL} in {" / ".join(ORIGINAL_ROWS)} and given a row in {PROVENANCE_ROWS}: {names}'
        )


def _literal(path: Path, name: str, absent: object) -> object:
    """The literal bound to *name* at the top level of *path*, read as source; *absent* when there is none."""
    if not path.is_file():
        return absent
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign):
            targets: list[ast.expr] = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        if node.value is not None and any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return ast.literal_eval(node.value)
    return absent


def undeclared_modules(modules: Iterable[KitModule], rows: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    """TWO-SIDED, and this is the half a convention cannot have: what the registry fails to say.

    A published module with no row, a row naming no published module, and a row whose first token is
    not one of :data:`SUPERSEDES` / :data:`ADOPTED_BY` / :data:`ORIGINAL`. Pure over its arguments.
    """
    names = {module.name for module in modules}
    missing = f'published with no provenance row -- name what it supersedes, or declare it {ORIGINAL}'
    out = [f'{name}: {missing}' for name in sorted(names - set(rows))]
    out += [f'{name}: a provenance row naming no published module' for name in sorted(set(rows) - names)]
    out += [
        f'{name}: the row opens with {row[:1]}, which is not one of {sorted(_KINDS)}'
        for name, row in sorted(rows.items())
        if row[:1] not in ((SUPERSEDES,), (ADOPTED_BY,), (ORIGINAL,))
    ]
    return tuple(out)
