"""Every verify cargo step runs through the Box (:func:`dev_lab.dev.heavybox.boxed`): ONE helper tees it.

v1 #1 (2026-12-01): the targeted crate step (``cargostep.crate_step``) teed ``cargo test --locked`` straight to the
host while the workspace step was boxed, so a targeted cargo run escaped the Box's admission and limits. Every
``tee(...)`` in the cargo owner now sits in :data:`HELPER`, which boxes what it runs.
"""

from __future__ import annotations

import ast
from pathlib import Path

#: The cargo owner and the one function there allowed to call ``tee``.
OWNER = Path(__file__).resolve().parents[1] / 'src' / 'dev_lab' / 'dev' / 'cargostep.py'
HELPER = '_boxed_tee'


def _tee_callers(tree: ast.Module) -> list[str]:
    found: list[str] = []
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef):
            found += [
                function.name
                for call in ast.walk(function)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'tee'
            ]
    return found


def test_every_cargo_tee_goes_through_the_boxing_helper() -> None:
    tree = ast.parse(OWNER.read_text(encoding='utf-8'))
    callers = _tee_callers(tree)
    assert callers, 'the floor: the cargo owner tees its steps'
    assert set(callers) == {HELPER}, f'a cargo step tees outside {HELPER}, escaping the Box: {sorted(set(callers))}'
    helper = next(f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == HELPER)
    assert 'heavybox.boxed' in ast.unparse(helper), f'{HELPER} boxes what it runs'


def test_planted_control_an_unboxed_tee_is_found() -> None:
    planted = ast.parse('def crate_step(tee):\n    return tee(["cargo", "test"])\n')
    assert _tee_callers(planted) == ['crate_step']
