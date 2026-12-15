"""The ``Cargo.toml`` tables the family OWNS: one ``[workspace.lints]`` base, rustc and clippy.

User-agreed 2026-11-25 (consumer v1 ledger D107). Measured that day: no family workspace declared any lint table
(a consumer's ``rust/Cargo.toml`` and numerics-lab's root ``Cargo.toml``), and famfiles rendered no ``Cargo.toml``
table at all -- so every lint level was each crate's silent default. The base is the floor the family agrees on;
:mod:`dev_lab.dev.cargolints` refuses a workspace whose tables drift from it, and a member crate that does not
inherit them (``[lints] workspace = true``), since a workspace table no member reads lints nothing.

WHY THESE KEYS. ``clippy::all`` denied is the lint set clippy itself calls correct-or-useless; ``pedantic`` warns,
never denies, because it is opinion. ``dbg_macro`` and ``todo`` are left-in debugging and unfinished code.
``unsafe_op_in_unsafe_fn`` makes every unsafe operation its own audited block (Rust 2024's default), and
``unused_must_use`` turns an ignored ``Result`` into an error; the rustc default-warn groups and ``deprecated`` keep a
plain rustc warning fatal without denying ``warnings`` (which would deny pedantic). ``unsafe_code`` is NOT
forbidden: a workspace's FFI crates need it, and which crates may is ``dependencies.toml`` ``[rust.std] unsafe``'s
(OWNER-DAG), not a lint's.

THE NAMED PEDANTIC DENIES (:data:`DENIED_PEDANTIC`, the family's rule): three pedantic lints guard numeric casts that
silently lose a value -- truncation, a lost sign, lost precision -- so they are denied while the rest of ``pedantic``
stays warn. They are declared HERE once: the rendered ``[workspace.lints.clippy]`` denies them, and the cargo step's
clippy flags restate the same rows (:func:`clippy_flags`), so CI denies exactly what the manifest denies and a
pedantic warning outside the set warns, never fails the step (machine-application-cli D46).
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

#: rustc's default-warn GROUPS denied whole (toolchain 2026-12-14, replacing ``-D warnings`` in the clippy step): a
#: plain rustc warning -- an unused variable or import, dead or unreachable code, a non-snake-case name, a
#: future-incompatibility -- still fails the step, while ``warnings`` itself stays undenied because it would promote
#: every pedantic warning machine-application-cli D46 keeps ``warn``. ``deprecated`` is the default-warn lint outside
#: them a change most often trips; any other rustc default-warn lint warns.
_RUSTC_DENIED_GROUPS: Final[tuple[str, ...]] = ('unused', 'nonstandard_style', 'future_incompatible')

#: ``(dotted path, EXACT scalars, SETS)``, the shape of every section rows table.
CARGO_SECTION_ROWS: Final[dict[str, tuple[tuple[str, ...], dict[str, object], dict[str, tuple[str, ...]]]]] = {
    RUST_LINTS: (
        ('workspace', 'lints', 'rust'),
        {
            **{group: {'level': 'deny', 'priority': -1} for group in _RUSTC_DENIED_GROUPS},
            'deprecated': 'deny',
            'unsafe_op_in_unsafe_fn': 'deny',
            'unused_must_use': 'deny',
        },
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


#: A row's level as the rustc flag that sets it.
_FLAG: Final = {'forbid': '-F', 'deny': '-D', 'warn': '-W', 'allow': '-A'}


def _priority(value: object) -> int:
    """A lint row's priority: a table's ``priority``, else cargo's default 0."""
    return int(cast('dict[str, int]', value).get('priority', 0)) if isinstance(value, dict) else 0


def clippy_flags() -> list[str]:
    """Clippy's lint flags: every row of the rendered ``[workspace.lints]`` as its own level, nothing else.

    The rows are the one source (machine-application-cli D46, 2026-12-14: pedantic WARNS workspace-wide, enforced as
    a ratchet on the files a change touches, never a one-shot sweep). rustc applies lint flags in order and the last
    one naming a lint wins, so the rows go lowest priority first, as cargo orders them: the ``clippy::all`` deny and the
    ``pedantic`` warn, then the named pedantic denies over the group. No ``-D warnings``: it would deny every pedantic
    warning the rows leave ``warn``; and no ``-A clippy::pedantic``: it would silence the warnings the rows keep.
    """
    rows = [
        (_priority(value), f'{prefix}{lint}', _level(value))
        for table, prefix in ((CLIPPY_LINTS, 'clippy::'), (RUST_LINTS, ''))
        for lint, value in CARGO_SECTION_ROWS[table][1].items()
    ]
    return [f for _, lint, level in sorted(rows, key=lambda row: row[0]) for f in (_FLAG[cast('str', level)], lint)]
