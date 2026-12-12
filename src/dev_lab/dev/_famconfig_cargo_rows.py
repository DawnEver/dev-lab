"""The ``Cargo.toml`` tables the family OWNS: one ``[workspace.lints]`` base, rustc and clippy.

User-agreed 2026-11-25 (consumer v1 ledger D107). Measured that day: no family workspace declared any lint table
(a consumer's ``rust/Cargo.toml`` and numerics-lab's root ``Cargo.toml``), and famfiles rendered no ``Cargo.toml``
table at all -- so every lint level was each crate's silent default. The base is the floor the family agrees on;
:mod:`dev_lab.dev.cargolints` refuses a workspace whose tables drift from it, and a member crate that does not
inherit them (``[lints] workspace = true``), since a workspace table no member reads lints nothing.

WHY THESE KEYS. ``clippy::all`` denied is the lint set clippy itself calls correct-or-useless; ``pedantic`` warns,
never denies, because it is opinion. ``dbg_macro`` and ``todo`` are left-in debugging and unfinished code.
``unsafe_op_in_unsafe_fn`` makes every unsafe operation its own audited block (Rust 2024's default), and
``unused_must_use`` turns an ignored ``Result`` into an error. ``unsafe_code`` is NOT forbidden: a workspace's FFI
crates need it, and which crates may is ``dependencies.toml`` ``[rust.std] unsafe``'s (OWNER-DAG), not a lint's.

THE NAMED PEDANTIC DENIES (:data:`DENIED_PEDANTIC`, the family's rule): three pedantic lints guard numeric casts that
silently lose a value -- truncation, a lost sign, lost precision -- so they are denied while the rest of ``pedantic``
stays warn. They are declared HERE once: the rendered ``[workspace.lints.clippy]`` denies them, and the cargo step's
clippy flags derive from the same rows (:func:`denied_lints`), so CI denies exactly what the manifest denies and a
pedantic warning outside the set never fails the step.
"""

from __future__ import annotations

from typing import Final, cast

__all__ = [
    'CARGO_FILE',
    'CARGO_SECTION_PREFIX',
    'CARGO_SECTION_ROWS',
    'CLIPPY_LINTS',
    'DENIED_PEDANTIC',
    'RUST_LINTS',
    'clippy_flags',
    'denied_lints',
]

CARGO_FILE: Final = 'Cargo.toml'
RUST_LINTS: Final = '[workspace.lints.rust]'
CLIPPY_LINTS: Final = '[workspace.lints.clippy]'
#: One home, as the pyproject tables: the tables live in the workspace manifest under their full path.
CARGO_SECTION_PREFIX: Final[tuple[str, ...]] = ()

#: The pedantic lints denied by name; the rest of ``pedantic`` warns.
DENIED_PEDANTIC: Final[tuple[str, ...]] = ('cast_possible_truncation', 'cast_sign_loss', 'cast_precision_loss')

#: ``(dotted path, EXACT scalars, SETS)``, the shape of every section rows table.
CARGO_SECTION_ROWS: Final[dict[str, tuple[tuple[str, ...], dict[str, object], dict[str, tuple[str, ...]]]]] = {
    RUST_LINTS: (
        ('workspace', 'lints', 'rust'),
        {'unsafe_op_in_unsafe_fn': 'deny', 'unused_must_use': 'deny'},
        {},
    ),
    CLIPPY_LINTS: (
        ('workspace', 'lints', 'clippy'),
        {
            'all': {'level': 'deny', 'priority': -1},
            'pedantic': {'level': 'warn', 'priority': -1},
            'dbg_macro': 'deny',
            'todo': 'deny',
            **dict.fromkeys(DENIED_PEDANTIC, 'deny'),
        },
        {},
    ),
}


def _level(value: object) -> object:
    """A lint row's level: the scalar itself, or a table's ``level``."""
    return cast('dict[str, object]', value).get('level') if isinstance(value, dict) else value


def denied_lints() -> tuple[str, ...]:
    """Every lint the rows deny, as a ``-D`` flag names it: ``clippy::<lint>`` for clippy's, bare for rustc's."""
    found: list[str] = []
    for table, prefix in ((CLIPPY_LINTS, 'clippy::'), (RUST_LINTS, '')):
        _, exact, _ = CARGO_SECTION_ROWS[table]
        found += [f'{prefix}{lint}' for lint, value in exact.items() if _level(value) == 'deny']
    return tuple(found)


def clippy_flags() -> list[str]:
    """Clippy's lint flags: every warning denied, pedantic allowed, then every lint the family's rows deny.

    rustc applies lint flags in order and the last one naming a lint wins, so ``-A clippy::pedantic`` after
    ``-D warnings`` lifts only pedantic (which stays ``warn`` in the rendered manifest, seen locally), and the rows'
    denies after it put the named pedantic lints back: every rustc and default-group warning still fails CI.
    """
    return ['-D', 'warnings', '-A', 'clippy::pedantic', *(f for lint in denied_lints() for f in ('-D', lint))]
