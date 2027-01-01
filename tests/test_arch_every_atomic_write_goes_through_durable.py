"""ONE ATOMIC WRITE: a file rewritten whole goes through :func:`lab_commons.compute.durable.durable_write`.

MEASURED 2026-12-03: sixteen functions hand-rolled ``tmp.write_text(...); tmp.replace(path)`` -- none fsynced, none
waited out a Windows reader holding the target open, most left their temp on failure; the one helper does all three.

THE SCAN. A function in ``src`` that renames a file IT WROTE over another -- ``X.write_text``/``X.write_bytes`` then
``X.replace(target)``, a ``mkstemp`` name then ``Path(name).replace(target)``, or any write then ``os.replace`` --
hand-rolls the helper. A rename of a file the function did not write (a move aside, a rotation) is not one. A module
whose write cannot go through the helper is EXEMPT BY NAME with its reason; the set is the ceiling.
"""

from __future__ import annotations

import ast
from typing import Final

import pytest
from _arch_corpus import assert_floor, parse, rel, source_modules

#: The door every refusal names.
DOOR: Final = 'lab_commons.compute.durable.durable_write (durable_text for text)'

#: Modules whose temp-then-rename cannot go through the helper, each with the reason: most set a mode (or an owner)
#: BEFORE the rename, so no reader ever sees the file without it; durable_write sets neither.
EXEMPT: Final[dict[str, str]] = {
    'src/dev_lab/ops/secretplace.py': 'a secret is created 0600 (O_EXCL) and chowned before the rename',
    'src/dev_lab/ops/forgeplace.py': 'a minted token is created at its mode (O_EXCL) and chowned before the rename',
    'src/dev_lab/dev/toolrelease.py': 'a tool binary gets its executable bit before the rename',
    'src/dev_lab/dev/hook_install.py': 'a hook shim gets its executable bit before the rename',
    'src/dev_lab/ops/configdoor.py': "a config file gets its predecessor's mode before the rename",
    'src/dev_lab/supervise/card.py': 'a card is made 0644 before the rename whatever the umask',
    'src/dev_lab/dev/_retention_paths.py': 'a pack is a tar streamed from a tree to its .part, never one bytes '
    'value in memory; durable_write takes the whole content',
    'src/dev_lab/dev/_retention_vendor.py': 'vendor results are a tar streamed from a tree or a pack to its .part, '
    'synced before the rename; durable_write takes the whole content',
}

#: One-argument renames in src; MEASURED 2026-12-03 (a floor refuses an unread corpus).
RENAME_FLOOR = 8

_WRITES: Final = frozenset({'write_text', 'write_bytes', 'fdopen', 'mkstemp', 'open'})


def _name(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''


def _rename_sources(scope: ast.AST) -> list[str]:
    """The spelled source of every one-argument ``.replace(...)`` rename in *scope*; ``os`` for ``os.replace``."""
    found = []
    for node in ast.walk(scope):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != 'replace':
            continue
        receiver = node.func.value
        if isinstance(receiver, ast.Name) and receiver.id == 'os':
            found.append('os')
        elif len(node.args) == 1 and not node.keywords and not isinstance(receiver, ast.Constant):
            if isinstance(receiver, ast.Call) and _name(receiver.func) == 'Path' and receiver.args:
                receiver = receiver.args[0]  # Path(name).replace(target): the file is name
            found.append(ast.unparse(receiver))
    return found


def _written(scope: ast.AST) -> set[str]:
    """What *scope* writes: each ``X.write_*`` receiver and ``mkstemp`` name, and ``os`` when it writes at all."""
    written = set()
    for node in ast.walk(scope):
        if isinstance(node, ast.Call) and _name(node.func) in _WRITES:
            written.add('os')
            if isinstance(node.func, ast.Attribute) and node.func.attr != 'fdopen':
                written.add(ast.unparse(node.func.value))  # X.write_text, X.open: the file X
            if _name(node.func) == 'open' and node.args:
                written.add(ast.unparse(node.args[0]))  # os.open(X, ...), open(X, ...): the file X
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and _name(node.value.func) == 'mkstemp':
            written.update(ast.unparse(one) for target in node.targets for one in ast.walk(target))
    return written


def _functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def hand_rolled(tree: ast.Module) -> list[int]:
    """The line of every function in *tree* that renames a file it wrote itself over another."""
    return [scope.lineno for scope in _functions(tree) if set(_rename_sources(scope)) & _written(scope)]


def test_every_atomic_write_in_the_kit_goes_through_durable_write() -> None:
    found = {rel(path): parse(path) for path in source_modules()}
    renames = sum(len(_rename_sources(f)) for tree in found.values() for f in _functions(tree))
    assert_floor(renames, RENAME_FLOOR, 'renames in src')
    raw = {path: lines for path, tree in found.items() if path not in EXEMPT and (lines := hand_rolled(tree))}
    assert raw == {}, f'ONE-ATOMIC-WRITE: hand-rolled temp-then-rename at {raw}\nDoor: write through {DOOR}'
    stale = sorted(path for path in EXEMPT if path not in found or not hand_rolled(found[path]))
    assert stale == [], f'exempt modules with no hand-rolled atomic write left -- delete their rows: {stale}'


@pytest.mark.parametrize(
    ('body', 'flagged'),
    [
        ('def f(p):\n    t = p.with_suffix(".tmp")\n    t.write_text("x")\n    t.replace(p)\n', True),
        ('def f(p, d):\n    with os.fdopen(d, "wb") as h:\n        h.write(b"x")\n    os.replace(n, p)\n', True),
        ('def f(p):\n    d, n = mkstemp()\n    Path(n).replace(p)\n', True),
        ('def f(p, q):\n    p.replace(q)\n', False),  # a move, no write
        ('def f(p, k, q):\n    k.write_text("x")\n    p.replace(q)\n', False),  # writes one file, rotates another
        ('def f(p):\n    p.write_text("a".replace("a", "b"))\n', False),  # a string replace
        ('def f(p):\n    durable_text(p, "x")\n', False),
    ],
)
def test_planted_hand_rolled_write_is_told_from_a_move(body: str, *, flagged: bool) -> None:
    assert bool(hand_rolled(ast.parse(body))) is flagged
