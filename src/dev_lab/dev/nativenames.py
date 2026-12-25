"""The names a tree's own native packages register, read from their Rust: the seam neither compiler judges.

cargo judges the Rust and the import check judges the Python; a name Python takes from a pyo3 package that no longer
registers it passes both (measured 2026-12-25: a merge brought a renamed name back, and every native solve would have
failed at its first import).

A native package is the crate that holds a ``#[pymodule]`` function: that function is walked, with every function of
the crate it hands a module to, and what is added to each module is what the module binds. Read from GIT OBJECTS alone:
nothing is built or run. Names only, never signatures; a name behind ``#[cfg(...)]`` counts on every platform.

A REGISTRATION IN A FORM THIS READING DOES NOT KNOW IS SAID (:attr:`Natives.unread`), and its module is open: no name
of it is called missing.
"""

from __future__ import annotations

import ast
import re
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple

import lab_commons.launch as _door

__all__ = ['Natives', 'git', 'natives', 'read', 'reads']

_TIMEOUT_S: Final = 300.0
_ITEM: Final = re.compile(
    r'#\[(?:pyo3|pyfunction|pyclass|pymodule)\s*\((?P<said>[^\]]*)\)\](?:\s*#\[[^\]]*\])*\s*'
    r'(?:pub(?:\([^)]*\))?\s+)?(?:unsafe\s+)?(?:fn|struct|enum)\s+(?P<name>\w+)'
)
_NAMED: Final = re.compile(r'\bname\s*=\s*"(\w+)"')
_FUNCTION: Final = re.compile(r'\bfn\s+(?P<name>\w+)\s*(?:<[^>]*>)?\s*\((?P<parameters>[^{;]*?)\)\s*(?:->[^{;]*)?\{')
_MODULE: Final = re.compile(r'#\[pymodule\b[^\]]*\](?:\s*#\[[^\]]*\])*\s*(?:pub(?:\([^)]*\))?\s+)?fn\s+(\w+)')
_CHILD: Final = re.compile(  # a module made and kept, or made inside the call it is handed to
    r'(?:let\s+(?P<held>\w+)\s*=\s*)?(?:\w+::)*(?:new|new_bound|submodule)'
    r'\(\s*&?(?P<parent>\w+)(?:\.py\(\))?\s*,\s*"(?P<name>\w+)"\s*\)\??'
)
_ADD: Final = re.compile(
    r'(?P<held>\w+)\s*\.\s*(?P<how>add_function|add_class|add_wrapped|add)\s*(?=(?P<rest>(?:::<|\().{0,240}))',
    re.DOTALL,
)
_WHAT: Final = {
    'add_function': re.compile(r'\(\s*(?:pyo3::)?wrap_pyfunction!\(\s*([\w:]+)'),
    'add_wrapped': re.compile(r'\(\s*(?:pyo3::)?wrap_pyfunction!\(\s*([\w:]+)'),
    'add_class': re.compile(r'::<\s*([\w:]+)'),
    'add': re.compile(r'\(\s*"(\w+)"'),
}
_MACRO: Final = re.compile(r'\bmacro_rules!\s*(\w+)\s*(?=\{)')
_SPREAD: Final = re.compile(  # the crate's own macro, handed a module and then what it binds there
    r'\b(?P<macro>\w+)!\s*[(\[{]\s*&?(?P<held>\w+)\s*,(?P<rest>[\w\s:,]*)[)\]}]'
)
_CALL: Final = re.compile(r'(?P<path>(?:\w+::)*\w+)\((?P<handed>[^(){}]*(?:\([^()]*\)[^(){}]*)*)\)')


class Natives(NamedTuple):
    """Each native module and the names it binds, those a reading cannot list, and the registrations not understood."""

    names: Mapping[str, frozenset[str]]
    open_: frozenset[str]
    unread: Mapping[str, str]


def git(root: Path, *args: str, stdin: bytes = b'', ok: tuple[int, ...] = (0,)) -> bytes:
    """One git process in *root*; raises :class:`subprocess.CalledProcessError` with its stderr."""
    argv = ['git', '-c', 'core.quotepath=off', *args]
    done = _door.run(argv, cwd=root, input=stdin, capture_output=True, timeout=_TIMEOUT_S, check=False)
    if done.returncode not in ok:
        raise subprocess.CalledProcessError(done.returncode, argv, done.stdout, done.stderr.decode('utf-8', 'replace'))
    return done.stdout


def read(root: Path, tree: str, below: Iterable[str], suffixes: tuple[str, ...]) -> dict[str, bytes]:
    """Each file of *tree* under *below* that ends in one of *suffixes*, read in one git process."""
    listed = git(root, 'ls-tree', '-r', '-z', '--name-only', tree, '--', *below).decode('utf-8').split('\0')
    paths = [path for path in listed if path.endswith(suffixes)]
    out = git(root, 'cat-file', '--batch', stdin=''.join(f'{tree}:{path}\n' for path in paths).encode())
    found: dict[str, bytes] = {}
    at = 0
    for path in paths:
        end = out.index(b'\n', at)
        size = int(out[at:end].split()[-1])
        found[path] = out[end + 1 : end + 1 + size]
        at = end + 2 + size
    return found


class _Function(NamedTuple):
    file: str
    parameters: tuple[str, ...]
    body: str


def _block(text: str, at: int) -> str:
    depth = 0
    for end in range(at, len(text)):
        depth += (text[end] == '{') - (text[end] == '}')
        if not depth:
            return text[at:end]
    return text[at:]


class _Crate:
    """One crate's functions, and what walking its ``#[pymodule]`` registers."""

    def __init__(self, files: Mapping[str, str]) -> None:
        self.renamed: dict[str, str] = {}
        self.functions: dict[str, list[_Function]] = {}
        self.names: dict[str, set[str]] = {}
        self.open_: set[str] = set()
        self.unread: dict[str, str] = {}
        self.made: dict[str, str] = {}
        self._walked: set[tuple[str, str, tuple[str, ...]]] = set()
        #: The macros that bind each function they are handed, ``bind_fns!(&module, one, two)``.
        self._binding: set[str] = set()
        for file, text in files.items():
            self._binding |= {one[1] for one in _MACRO.finditer(text) if 'wrap_pyfunction!' in _block(text, one.end())}
            for item in _ITEM.finditer(text):
                if name := _NAMED.search(item['said']):
                    self.renamed[item['name']] = name[1]
            for one in _FUNCTION.finditer(text):
                parameters = tuple(re.findall(r'(\w+)\s*:(?!:)', one['parameters']))
                self.functions.setdefault(one['name'], []).append(
                    _Function(file, parameters, _block(text, one.end() - 1))
                )

    def _called(self, path: str, file: str) -> _Function | None:
        """The crate's own function *path* names in *file*; ``None`` for another crate's, or when several could be."""
        *within, name = path.split('::')
        found = self.functions.get(name, [])
        stem = within[-1] if within and within[-1] not in {'crate', 'self', 'super'} else ''
        if stem:
            found = [one for one in found if stem in PurePosixPath(one.file).with_suffix('').parts]
        elif len(found) > 1:
            found = [one for one in found if one.file == file]
        return found[0] if len(found) == 1 else None

    def _spread(self, body: str, held: Mapping[str, str], file: str) -> None:
        """What a macro binds in the module *body* hands it; a macro no reading knows leaves that module unlisted."""
        for spread in _SPREAD.finditer(body):
            if (module := held.get(spread['held'])) is None:
                continue
            if spread['macro'] in self._binding:
                said = [str(path).rpartition('::')[2] for path in re.findall(r'[\w:]+', spread['rest'])]
                self.names[module] |= {self.renamed.get(name, name) for name in said}
            else:
                self.open_.add(module)
                self.unread[f'{module}: handed to {spread["macro"]}!, a macro no reading knows'] = file

    def walk(self, function: _Function, modules: Mapping[str, str]) -> None:
        """Record what *function* adds to the *modules* its parameters name, and follow each it hands on."""
        seen = (function.file, function.body[:80], tuple(sorted(modules.values())))
        if seen in self._walked:
            return
        self._walked.add(seen)
        held = dict(modules)

        def child(made: re.Match[str]) -> str:
            word = made['held'] or f'made_{made.start()}'
            held[word] = f'{held.get(made["parent"]) or next(iter(modules.values()))}.{made["name"]}'
            self.names.setdefault(held[word], set())
            self.made[held[word]] = function.file
            return word

        body = _CHILD.sub(child, function.body)
        for add in _ADD.finditer(body):
            if (module := held.get(add['held'])) is None:
                continue
            if what := _WHAT[add['how']].match(add['rest']):
                name = what[1].rpartition('::')[2]
                self.names[module].add(name if add['how'] == 'add' else self.renamed.get(name, name))
            else:
                self.open_.add(module)
                self.unread[f'{module}: an {add["how"]} in a form no reading knows'] = function.file
        self._spread(body, held, function.file)
        for call in _CALL.finditer(body):
            handed = [word.strip().lstrip('&') for word in call['handed'].split(',')]
            if not (given := {at: held[word] for at, word in enumerate(handed) if word in held}):
                continue
            called = self._called(call['path'], function.file)
            if called is not None and len(called.parameters) >= len(handed):
                self.walk(called, {called.parameters[at]: module for at, module in given.items()})


def natives(root: Path, tree: str) -> Natives:
    """Every native module the crates of *tree* register; empty when it holds no ``#[pymodule]``."""
    said = git(root, 'grep', '-lz', '-F', '#[pymodule', tree, '--', '*.rs', ok=(0, 1)).decode('utf-8').split('\0')
    names: dict[str, frozenset[str]] = {}
    open_: set[str] = set()
    unread: dict[str, str] = {}
    for lib in sorted(one.partition(':')[2] for one in said if one):
        source = read(root, tree, [str(PurePosixPath(lib).parent)], ('.rs',))
        files = {path: re.sub(r'//[^\n]*', '', text.decode('utf-8', 'replace')) for path, text in source.items()}
        crate = _Crate(files)
        for name in _MODULE.findall(files[lib]):
            package = crate.renamed.get(str(name), str(name))
            crate.names[package] = set()
            for function in crate.functions.get(name, []):
                if function.file == lib and function.parameters:
                    crate.walk(function, {function.parameters[-1]: package})
        names |= {module: frozenset(held) for module, held in crate.names.items()}
        for module, file in crate.made.items():
            below = any(other.startswith(f'{module}.') for other in crate.names)
            if not crate.names[module] and not below and module not in crate.open_:
                open_.add(module)
                unread[f'{module}: made, and nothing read of what is added to it'] = file
        open_ |= crate.open_
        unread |= crate.unread
    return Natives(names, frozenset(open_), unread)


def _aliases(tree: ast.Module, modules: Iterable[str]) -> dict[str, str]:
    """The names *tree* binds to a whole native module: by import, by ``x = module`` or by ``cast``."""
    known, held = set(modules), dict[str, str]()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            held |= {one.asname: one.name for one in node.names if one.asname and one.name in known}
        elif isinstance(node, ast.ImportFrom) and not node.level:
            held |= {
                one.asname or one.name: f'{node.module}.{one.name}'
                for one in node.names
                if f'{node.module}.{one.name}' in known
            }
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            value = node.value
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == 'cast':
                value = value.args[-1]
            if isinstance(value, ast.Name) and value.id in held:
                held[node.targets[0].id] = held[value.id]
    return held


def reads(tree: ast.Module, modules: Iterable[str]) -> Iterator[tuple[int, str, str]]:
    """``(line, module, name)`` of each attribute *tree* reads off a native module it holds whole.

    A function whose own parameter or variable has the module's name reads that one, not the module.
    """
    if not (held := _aliases(tree, modules)):
        return
    local: set[int] = set()
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            words = [one for one in ast.walk(function) if isinstance(one, ast.Name)]
            own = {one.arg for one in ast.walk(function.args) if isinstance(one, ast.arg)}
            own |= {one.id for one in words if isinstance(one.ctx, ast.Store)}
            local |= {id(one) for one in words if one.id in own}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in held
            and id(node.value) not in local
            and not node.attr.startswith('__')
        ):
            yield node.lineno, held[node.value.id], node.attr


# ORIGINAL: 2026-12-25, a landing whose Python took a name its native package had renamed
__provenance__ = ('original',)
