"""Which local hook row catches each formatter and linter a forge part runs (user ruling D218).

A forge red that a local hook could have caught is a hook gap. The forge's checks are DERIVED, never listed here:
the verify lint steps (:data:`dev_lab.dev.verifysteps.LINT_STEPS`) and the cargo part's commands
(:data:`dev_lab.dev.cargostep.COMMANDS`, named ``cargo <command>``). Each one is answered once, below: the hook
``(stage, id)`` that runs it locally, or the reason no hook can (a compile or whole-program check that is not
second-scale, toolchain plan P3). :func:`forge_checks` and :func:`uncovered` are what the architecture test
``tests/test_arch_every_forge_formatter_has_a_local_hook.py`` judges: a new forge check with no answer is red.
"""

from __future__ import annotations

from typing import Final

from dev_lab.dev import cargostep, verifysteps
from dev_lab.dev.githooks.table import Hook

__all__ = ['LOCAL', 'NOT_LOCAL', 'forge_checks', 'uncovered']

#: A forge check -> the local hook rows ``(stage, id)`` that run it. ``ruff`` and ``ruff-format`` are a repo's own
#: rows (its linter at its locked version, never a kit row); ``cargo-fmt`` is a base row.
LOCAL: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    'ruff check .': (('pre-commit', 'ruff'),),
    'ruff format --check .': (('pre-commit', 'ruff-format'),),
    'cargo fmt': (('pre-commit', 'cargo-fmt'), ('pre-push', 'cargo-fmt')),
}

#: A forge check no hook runs, and why. An OPEN GAP is named as one: it waits for its row, never hides here.
NOT_LOCAL: Final[dict[str, str]] = {
    'pyright': 'whole-program type check, minutes per tree: not second-scale (P3)',
    'cargo clippy': 'compiles the workspace (BOXED-CARGO): not second-scale (P3)',
    'cargo doc': 'compiles the workspace (BOXED-CARGO): not second-scale (P3)',
    'cargo test': 'a test run, the forge verdict itself (VERDICTS-FROM-THE-FORGE)',
    'typos': 'OPEN GAP (D218): second-scale, its local row is PROPOSED',
    'cargo lints': 'OPEN GAP (D218): reads the manifests only, its local row is PROPOSED',
}


def forge_checks() -> tuple[str, ...]:
    """Every formatter and linter a forge part runs, as the forge names it."""
    return (*(name for name, _ in verifysteps.LINT_STEPS), *(f'cargo {one}' for one in cargostep.COMMANDS))


def uncovered(table: dict[str, tuple[Hook, ...]]) -> dict[str, str]:
    """Each forge check *table* leaves without its local row (or any answer at all) -> what is missing."""
    present = {(stage, hook.id) for stage, hooks in table.items() for hook in hooks}
    gaps: dict[str, str] = {}
    for check in forge_checks():
        if check in NOT_LOCAL:
            continue
        rows = LOCAL.get(check)
        if rows is None:
            gaps[check] = 'no answer: add its local hook row to LOCAL, or its reason to NOT_LOCAL'
        elif missing := [f'{stage} {id_}' for stage, id_ in rows if (stage, id_) not in present]:
            gaps[check] = f'missing hook row(s): {", ".join(missing)}'
    return gaps


# ORIGINAL: written for this family (user ruling D218).
__provenance__ = ('original',)
