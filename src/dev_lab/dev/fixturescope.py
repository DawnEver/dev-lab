"""FIXTURE SCOPE -- which fixtures of its ``conftest.py`` chain a test file gets, read off the AST.

pytest runs a conftest's fixture only for a test that gets it: by a parameter's name, through another fixture, by
``usefixtures``, ``getfixturevalue`` with a literal name, or because it is ``autouse``. So an import INSIDE another
fixture's body is not that test's (:meth:`dev_lab.dev.footprint.Footprints.imports`). Measured 2026-12-25 on a consumer
of 926 test files: counting every fixture's imports for every test below it left 25 files free of the native.

WIDE, NEVER HOPEFUL: every parameter name and every string literal of the test's own closure counts as a request (a
literal may be a fixture's name wherever it stands), an overridden fixture counts beside its override, and a
``getfixturevalue`` or ``usefixtures`` with a computed name gets every fixture (:attr:`Facts.computed`). Only a
fixture's BODY is ever left out: a helper, a hook and module level always count.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ['Facts', 'Fixture', 'facts', 'fixture_name', 'pieces', 'unrequested']

type _Function = ast.FunctionDef | ast.AsyncFunctionDef

#: The calls that request a fixture by a name given as their arguments.
_REQUESTING: Final = frozenset({'getfixturevalue', 'usefixtures'})


@dataclass(frozen=True)
class Fixture:
    """One fixture of a module: whether every test gets it, and the names its own body and parameters request."""

    autouse: bool
    requests: frozenset[str]


@dataclass(frozen=True)
class Facts:
    """What one module says of fixtures: those it defines, what the rest of it requests, a request by computed name."""

    fixtures: Mapping[str, tuple[Fixture, ...]] = field(default_factory=dict[str, tuple[Fixture, ...]])
    requests: frozenset[str] = frozenset()
    computed: bool = False


def _called(node: ast.expr) -> str:
    """The last name of a called expression: ``c`` of ``a.b.c`` and of ``c``; ``''`` for any other."""
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ''


def _decorator(node: _Function) -> ast.expr | None:
    """The ``fixture`` decorator of *node* (``@fixture``, ``@pytest.fixture(...)``), else ``None``."""
    for one in node.decorator_list:
        called = one.func if isinstance(one, ast.Call) else one
        if _called(called) == 'fixture':
            return one
    return None


def _keywords(decorator: ast.expr) -> dict[str | None, ast.expr]:
    return {one.arg: one.value for one in decorator.keywords} if isinstance(decorator, ast.Call) else {}


def fixture_name(node: ast.AST) -> str:
    """The name a test requests fixture *node* by; ``''`` for no fixture, and for one named by a computed value."""
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or (found := _decorator(node)) is None:
        return ''
    given = _keywords(found)
    if None in given:  # **options: its name and its autouse are unread
        return ''
    name = given.get('name')
    if name is None:
        return node.name
    return name.value if isinstance(name, ast.Constant) and isinstance(name.value, str) else ''


def _requests(node: ast.AST) -> tuple[set[str], bool]:
    """Every parameter name and string literal under *node*, and whether it requests a fixture by a computed name."""
    names, computed = set[str](), False
    for one in ast.walk(node):
        if isinstance(one, ast.arg):
            names.add(one.arg)
        elif isinstance(one, ast.Constant) and isinstance(one.value, str):
            names.add(one.value)
        elif isinstance(one, ast.Call):
            given = [*one.args, *(keyword.value for keyword in one.keywords)]
            computed |= _called(one.func) in _REQUESTING and not all(isinstance(arg, ast.Constant) for arg in given)
    return names, computed


def facts(text: str) -> Facts:
    """The :class:`Facts` of module *text*; one that does not parse requests every fixture."""
    try:
        tree = ast.parse(text)
    except SyntaxError, ValueError:
        return Facts(computed=True)
    fixtures: dict[str, tuple[Fixture, ...]] = {}
    requests, computed = set[str](), False
    for node in tree.body:
        names, unread = _requests(node)
        if (name := fixture_name(node)) and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            autouse = _keywords(_decorator(node) or node.decorator_list[0]).get('autouse')
            every = autouse is not None and not (isinstance(autouse, ast.Constant) and autouse.value is False)
            # its computed request is its own: it asks for every fixture once the fixture itself runs
            got = frozenset({*names, '*'} if unread else names)
            fixtures[name] = (*fixtures.get(name, ()), Fixture(every, got))
        else:
            requests |= names
            computed |= unread
    return Facts(fixtures, frozenset(requests), computed)


def pieces(text: str) -> dict[str, str]:
    """The source of each fixture of module *text* by its name, overrides in one module joined; it parses."""
    lines, found = text.splitlines(keepends=True), dict[str, str]()
    for node in ast.parse(text).body:
        if name := fixture_name(node):
            found[name] = found.get(name, '') + ''.join(lines[node.lineno - 1 : node.end_lineno]) + '\n'
    return found


def unrequested(modules: Iterable[Facts]) -> frozenset[str]:
    """The fixtures *modules* (a test's closure, its conftests among them) define and no test of it gets."""
    held = list(modules)
    defined: dict[str, list[Fixture]] = {}
    for one in held:
        for name, fixtures in one.fixtures.items():
            defined.setdefault(name, []).extend(fixtures)
    if any(one.computed for one in held):
        return frozenset()
    todo = [name for name in defined if any(one.autouse for one in defined[name])]
    todo += [name for one in held for name in one.requests if name in defined]
    got = set[str]()
    while todo:
        if (name := todo.pop()) in got:
            continue
        got.add(name)
        for fixture in defined[name]:
            if '*' in fixture.requests:
                return frozenset()
            todo += [asked for asked in fixture.requests if asked in defined]
    return frozenset(defined) - got


# ORIGINAL: read off pytest's documented fixture resolution; no prior implementation.
__provenance__ = ('original',)
