"""Every name a tree imports from its own Python must be bound there: the half of "compiles" Python never says.

Two heads that each import can merge cleanly into a tree that does not: one drops a function the other newly imports
(measured 2026-12-23: a trunk whose package could not be imported, landed by break-glass). cargo says it of Rust;
nothing said it of Python before the tests ran.

:func:`unbound` reads the tree from GIT OBJECTS alone: no checkout, no environment, no import, so nothing of the tree
runs. Its own packages are what stands directly under ``src/``, and ``tests``. It sees names, not errors raised while
importing.

A NAME A MODULE EXPORTS IS ASKED OF THE MODULE ITSELF: a merge that keeps an old ``__all__`` beside its renamed names
exports what is not there, and no import says so until somebody asks for it.

A NAME BOUND FOR THE TYPE CHECKER ALONE (under ``if TYPE_CHECKING:``) is not there when an import runs (measured
2026-12-24: 103 modules of a merged tree did not load, each side importing on its own); only an import that itself
stands under ``if TYPE_CHECKING:`` may ask for it.

WHAT IS NOT JUDGED, because the reading cannot know: a module that binds names at run time (a star import, a module
``__getattr__``, ``globals()``); an import under ``try`` with a handler, which states its own way on; a module the
tree's ignore rules leave out, which a build makes.
"""

from __future__ import annotations

import ast
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple

import lab_commons.launch as _door

__all__ = ['unbound']

_SOURCES: Final = ('src', 'tests')
_SUFFIXES: Final = ('.py', '.pyi')
_BUILT: Final = ('.py', '/__init__.py', '.pyd', '.so')  # a generated module, or a compiled extension
_TIMEOUT_S: Final = 300.0


class _Module(NamedTuple):
    path: str
    names: frozenset[str]
    open_: bool  # it binds names no reading of its text can list
    typed: frozenset[str]  # those of its names bound under `if TYPE_CHECKING:` alone


class _Wanted(NamedTuple):
    at: str
    module: str
    name: str | None
    runs: bool = False  # an import that runs, not one for the type checker


def _git(root: Path, *args: str, stdin: bytes = b'', ok: tuple[int, ...] = (0,)) -> bytes:
    argv = ['git', '-c', 'core.quotepath=off', *args]
    done = _door.run(argv, cwd=root, input=stdin, capture_output=True, timeout=_TIMEOUT_S, check=False)
    if done.returncode not in ok:
        raise subprocess.CalledProcessError(done.returncode, argv, done.stdout, done.stderr.decode('utf-8', 'replace'))
    return done.stdout


def _sources(root: Path, tree: str) -> dict[str, bytes]:
    """Each Python file of *tree* under :data:`_SOURCES`, read in one git process."""
    listed = _git(root, 'ls-tree', '-r', '-z', '--name-only', tree, '--', *_SOURCES).decode('utf-8').split('\0')
    paths = [path for path in listed if path.endswith(_SUFFIXES)]
    out = _git(root, 'cat-file', '--batch', stdin=''.join(f'{tree}:{path}\n' for path in paths).encode())
    found: dict[str, bytes] = {}
    at = 0
    for path in paths:
        end = out.index(b'\n', at)
        size = int(out[at:end].split()[-1])
        found[path] = out[end + 1 : end + 1 + size]
        at = end + 2 + size
    return found


def _dotted(path: str) -> tuple[str, bool]:
    """The module *path* is, and whether it is a package's ``__init__``."""
    parts = PurePosixPath(path).with_suffix('').parts
    parts = parts[1:] if parts[0] == 'src' else parts
    return ('.'.join(parts[:-1]), True) if parts[-1] == '__init__' else ('.'.join(parts), False)


def _aliases(node: ast.Import | ast.ImportFrom) -> set[str]:
    return {(one.asname or one.name).split('.')[0] for one in node.names}


def _typing_only(node: ast.AST) -> bool:
    """Whether *node* is an ``if TYPE_CHECKING:``: its body never runs, its ``else`` does."""
    test = node.test if isinstance(node, ast.If) else None
    return (isinstance(test, ast.Name) and test.id == 'TYPE_CHECKING') or (
        isinstance(test, ast.Attribute) and test.attr == 'TYPE_CHECKING'
    )


def _bound(body: Iterable[ast.AST], *, runs: bool = False) -> Iterator[str]:
    """Every name *body* binds at module level, through its compound statements, never into a function or a class.

    *runs*: only the names bound when the module runs, so nothing under ``if TYPE_CHECKING:``.
    """
    for node in body:
        match node:
            case ast.If() if runs and _typing_only(node):
                yield from _bound(node.orelse, runs=True)
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                yield node.name
            case ast.Import() | ast.ImportFrom():
                yield from _aliases(node)
            case ast.Name(ctx=ast.Store()):
                yield node.id
            case ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
                yield name
                yield from _bound(ast.iter_child_nodes(node), runs=runs)
            case ast.Lambda():
                pass
            case _:
                yield from _bound(ast.iter_child_nodes(node), runs=runs)


def _module(path: str, tree: ast.Module) -> _Module:
    names = set(_bound(tree.body))
    open_ = '__getattr__' in names or '*' in names
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):  # a function binds it when called
            names.update(node.names)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'globals':
            open_ = True
    return _Module(path, frozenset(names), open_, frozenset(set(_bound(tree.body)) - set(_bound(tree.body, runs=True))))


def _imports(node: ast.AST, *, runs: bool = True) -> Iterator[tuple[ast.Import | ast.ImportFrom, bool]]:
    """Every import below *node* and whether it runs, but those a ``try`` with a handler makes optional."""
    typing = _typing_only(node)
    for field_, value in ast.iter_fields(node):
        for below in value if isinstance(value, list) else [value]:
            if isinstance(below, ast.AST):
                yield from _imports_of(below, runs=runs and not (typing and field_ == 'body'))


def _imports_of(below: ast.AST, *, runs: bool) -> Iterator[tuple[ast.Import | ast.ImportFrom, bool]]:
    match below:
        case ast.Import() | ast.ImportFrom():
            yield below, runs
        case ast.Try() if below.handlers:
            for rest in (*below.handlers, *below.orelse, *below.finalbody):
                yield from _imports_of(rest, runs=runs)
        case _:
            yield from _imports(below, runs=runs)


def _exported(tree: ast.Module) -> Iterator[ast.Constant]:
    """Each name *tree*'s ``__all__`` states as a literal, wherever a statement of the module sets or extends it."""
    for node in tree.body:
        if not isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
            continue
        targets, value = node.targets if isinstance(node, ast.Assign) else [node.target], node.value
        if any(isinstance(one, ast.Name) and one.id == '__all__' for one in targets) and value is not None:
            yield from (
                item
                for held in ast.walk(value)
                if isinstance(held, ast.List | ast.Tuple)
                for item in held.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            )


def _wanted(path: str, tree: ast.Module) -> Iterator[_Wanted]:
    here, package = _dotted(path)
    yield from (_Wanted(f'{path}:{one.lineno}', here, str(one.value)) for one in _exported(tree))
    for node, runs in _imports(tree):
        at = f'{path}:{node.lineno}'
        if isinstance(node, ast.Import):
            yield from (_Wanted(at, one.name, None, runs) for one in node.names)
            continue
        base = [node.module] if node.module else []
        if node.level:
            parts = here.split('.')
            base = [*parts[: len(parts) - node.level + package], *base]
        yield from (_Wanted(at, '.'.join(base), None if one.name == '*' else one.name, runs) for one in node.names)


def _ignored(root: Path, modules: Iterable[str]) -> set[str]:
    """Those of *modules* whose file the ignore rules leave out of git: a build makes them."""
    files = {f'src/{module.replace(".", "/")}{end}': module for module in modules for end in _BUILT}
    if not files:
        return set()
    asked = ''.join(f'{file}\0' for file in files).encode()
    said = _git(root, 'check-ignore', '--no-index', '-z', '--stdin', stdin=asked, ok=(0, 1))
    return {files[file] for file in said.decode('utf-8').split('\0') if file}


def _missing(want: _Wanted, modules: Mapping[str, _Module], packages: set[str]) -> str:
    """What *want* names that is not there: a module, a name of one, or ``''``."""
    held = modules.get(want.module)
    if held is None and want.module not in packages:
        return f'no module {want.module}'
    below = f'{want.module}.{want.name}'
    if want.name is None or below in modules or below in packages:
        return ''
    if held is not None and want.runs and want.name in held.typed and not held.open_:
        return f'{want.module} binds {want.name} for the type checker only'
    if held is not None and (held.open_ or want.name in held.names):
        return ''
    return f'{want.module} binds no {want.name}'


def unbound(root: Path, tree: str) -> dict[str, str]:
    """Each import and export of *tree*'s own Python that names nothing: what is missing -> the first place asking it.

    A file that is no Python is named with its own error. Keyed by what is missing, not by line, so two trees compare.
    """
    parsed: dict[str, ast.Module] = {}
    found: dict[str, str] = {}
    for path, source in _sources(root, tree).items():
        try:
            parsed[path] = ast.parse(source, path)
        except SyntaxError as bad:
            found[f'{path} is no Python: {bad.msg}'] = f'{path}:{bad.lineno}'
    modules = {_dotted(path)[0]: _module(path, one) for path, one in parsed.items()}
    packages = {'.'.join(parts[:n]) for name in modules for parts in [name.split('.')] for n in range(1, len(parts))}
    own = {name.split('.')[0] for name in modules}
    unread = {_dotted(said.split(' is no Python')[0])[0] for said in found}  # its own error is the one said
    wants = [
        want for path, one in parsed.items() for want in _wanted(path, one)
        if want.module.split('.')[0] in own and want.module not in unread
        and f'{want.module}.{want.name}' not in unread
    ]  # fmt: skip
    absent = {want.module for want in wants if want.module not in modules and want.module not in packages}
    named = {f'{want.module}.{want.name}' for want in wants if want.name and want.module in packages}
    built = _ignored(root, absent | (named - set(modules) - packages))
    for want in wants:
        if want.module in built or f'{want.module}.{want.name}' in built:
            continue
        if said := _missing(want, modules, packages):
            found.setdefault(said, want.at)
    return found


# ORIGINAL: 2026-12-23, a trunk landed by break-glass whose package could not be imported
__provenance__ = ('original',)
