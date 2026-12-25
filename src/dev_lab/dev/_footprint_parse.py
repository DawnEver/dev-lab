"""One module's text read for :mod:`dev_lab.dev.footprint`: what it imports, and whether it reaches the repo by path.

No execution and no other file: a parse depends on the path, the text and the repo's top-level names alone, so every
commit carrying the same blob shares it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from dev_lab.dev import fixturescope

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ['IMPORT', 'Parsed', 'ancestors', 'join', 'parse']

#: The pseudo-path prefix of an imported top-level name (module docstring).
IMPORT: Final = 'import:'

#: Modules whose import alone lets code reach a path it does not name.
_PATH_MODULES: Final = frozenset(
    {'subprocess', 'importlib', 'importlib_resources', 'pkgutil', 'runpy', 'pkg_resources'}
)

#: Names and attributes through which code reaches the repo (or runs arbitrary code) by path.
_PATH_NAMES: Final = frozenset(
    {
        '__file__', '__path__', '__spec__', '__loader__', '__import__', 'exec', 'eval', 'import_module',
        'getcwd', 'cwd', 'chdir', 'system', 'popen', 'rootpath', 'rootdir', 'fspath', 'invocation_params',
        'startpath', 'datadir', 'shared_datadir', 'original_datadir',
    }
)  # fmt: skip

#: Modules whose import lets code import a module by a name the AST cannot see (or run another interpreter);
#: ``importlib`` is judged by its one importing name (:data:`_DYNAMIC_NAMES`), since its ``resources`` and
#: ``metadata`` only read.
_DYNAMIC_MODULES: Final = frozenset({'subprocess', 'runpy', 'pkgutil', 'pkg_resources', 'multiprocessing'})

#: Names and attributes through which code imports by a computed name or runs arbitrary code.
_DYNAMIC_NAMES: Final = frozenset(
    {'__import__', 'exec', 'eval', 'import_module', 'importorskip', 'system', 'popen', 'spawnv', 'execv'}
)


@dataclass(frozen=True)
class Parsed:
    candidates: frozenset[str]
    by_path: bool
    sites: tuple[tuple[str, str], ...] = ()
    dynamic: str = ''


def ancestors(path: str) -> list[str]:
    """Every directory above *path*, nearest first, ending with the root (``''``)."""
    parts = PurePosixPath(path).parts[:-1]
    return ['/'.join(parts[:i]) for i in range(len(parts), -1, -1)]


def join(directory: str, name: str) -> str:
    return f'{directory}/{name}' if directory else name


def _dotted(dotted: str, roots: Iterable[str]) -> set[str]:
    """Every candidate file of *dotted* and its prefixes under each of *roots*."""
    parts = [part for part in dotted.split('.') if part]
    found = set()
    for root in roots:
        for i in range(1, len(parts) + 1):
            stem = join(root, '/'.join(parts[:i]))
            found |= {f'{stem}.py', f'{stem}/__init__.py'}
    return found


def parse(path: str, text: str, top: frozenset[str], skipped: frozenset[str] = frozenset()) -> Parsed:
    """The import candidates of module *path*, whether it reaches the repo by path, its import sites and dynamics.

    ONE pass over the tree: three walks per module (its candidates, its import sites, its dynamic imports) were 24 s
    of a v1 ``forge queue`` read (1249 modules, 2026-12-08). The body of a module-level fixture named in *skipped* is
    not read.
    """
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError, ValueError:
        return Parsed(frozenset(), by_path=True)
    roots = ['src', *ancestors(path)]
    found: set[str] = set()
    sites: dict[tuple[str, str], None] = {}
    by_path = False
    dynamic, dynamic_depth = '', -1
    module_level = 'at module level'
    todo: list[tuple[ast.AST, str, int]] = [(tree, module_level, 0)]
    while todo:  # preorder: the first dynamic at the shallowest depth is ast.walk's (breadth-first) first
        node, where, depth = todo.pop()
        by_path = _imports_of(node, path, roots, where=where, found=found, sites=sites) or by_path
        by_path = by_path or _reads_by_path(node, top)
        if (dynamic_depth < 0 or depth < dynamic_depth) and (mechanism := _dynamic_of(node)):
            dynamic, dynamic_depth = mechanism, depth
        inner = where
        if where == module_level and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner = f'inside {node.name}()'
        children = list(ast.iter_child_nodes(node))
        if skipped and where == module_level and fixturescope.fixture_name(node) in skipped:
            children = [child for child in children if not isinstance(child, ast.stmt)]
        todo += [(child, inner, depth + 1) for child in reversed(children)]
    return Parsed(frozenset(found), by_path=by_path, sites=tuple(sites), dynamic=dynamic)


def _imports_of(
    node: ast.AST, path: str, roots: list[str], *, where: str, found: set[str], sites: dict[tuple[str, str], None]
) -> bool:
    """Add what import *node* (at *where*) names to *found* and *sites*; whether it imports a by-path module."""
    by_path = False
    if isinstance(node, ast.Import):
        for alias in node.names:
            head = alias.name.split('.')[0]
            found |= _dotted(alias.name, roots) | {IMPORT + head}
            by_path = by_path or head in _PATH_MODULES
            sites[head, where] = None
    elif isinstance(node, ast.ImportFrom):
        found |= _from(path, node, roots)
        imported = (node.module or '').split('.')[0] if node.level == 0 else ''
        if imported:
            found.add(IMPORT + imported)
            sites[imported, where] = None
        by_path = imported in _PATH_MODULES
    elif isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == 'pytest_plugins' for t in node.targets
    ):
        for item in ast.walk(node.value):
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                found |= _dotted(item.value, roots) | {IMPORT + item.value.split('.')[0]}
                sites[item.value.split('.')[0], where] = None
    return by_path


def _dynamic_of(node: ast.AST) -> str:
    """The mechanism by which *node* can import by a name the AST cannot see, else ``''``."""
    if isinstance(node, ast.Import):
        hit = [a.name.split('.')[0] for a in node.names if a.name.split('.')[0] in _DYNAMIC_MODULES]
        return hit[0] if hit else ''
    if isinstance(node, ast.ImportFrom) and node.level == 0:
        if (top := (node.module or '').split('.')[0]) in _DYNAMIC_MODULES:
            return top
        hit = [a.name for a in node.names if a.name in _DYNAMIC_NAMES]
        return hit[0] if hit else ''
    if isinstance(node, ast.Name) and node.id in _DYNAMIC_NAMES:
        return node.id
    if isinstance(node, ast.Attribute) and node.attr in _DYNAMIC_NAMES:
        return node.attr
    return ''


def _from(path: str, node: ast.ImportFrom, roots: list[str]) -> set[str]:
    names = [alias.name for alias in node.names if alias.name != '*']
    if not node.level:
        base = node.module or ''
        return _dotted(base, roots) | {c for name in names for c in _dotted(f'{base}.{name}', roots)}
    package = ancestors(path)[node.level - 1] if node.level - 1 < len(ancestors(path)) else ''
    module = (node.module or '').replace('.', '/')
    stem = join(package, module) if module else package
    found = {join(package, '__init__.py')}
    if module:
        found |= {f'{stem}.py', f'{stem}/__init__.py'}
    for name in names:
        found |= {f'{join(stem, name)}.py', f'{join(stem, name)}/__init__.py'}
    return found


def _reads_by_path(node: ast.AST, top: frozenset[str]) -> bool:
    """Whether *node* reaches the repo by a path the import graph cannot see (module docstring)."""
    if isinstance(node, ast.Name):
        return node.id in _PATH_NAMES
    if isinstance(node, ast.Attribute):
        if node.attr == 'path':  # request.path / item.path / node.path -- but not os.path
            return not (isinstance(node.value, ast.Name) and node.value.id in {'os', 'sys'})
        return node.attr in _PATH_NAMES
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        head = node.value.replace('\\', '/').lstrip('./').split('/', 1)[0]
        return head in top
    return False


# ORIGINAL: split from footprint; the same static reading, no prior implementation.
__provenance__ = ('original',)
