"""FOOTPRINT -- every repo path a test file's outcome can depend on, derived STATICALLY at one commit.

A test's outcome at commit A stands at a descendant B when no path ``git diff A B`` names lies in its
footprint (:mod:`dev_lab.dev.forgecarry`). That is only sound if the footprint over-approximates
what the test can read, so it is built to be WIDE, never hopeful:

* the test file itself, and every ``conftest.py`` and ``__init__.py`` CANDIDATE in its directory chain
  up to the root -- candidates, not files that exist, so a conftest ADDED above the test reaches it;
* the transitive closure of its imports WITHIN THE REPO (``ast``, no execution): for a dotted name every
  prefix's ``<p>.py`` and ``<p>/__init__.py`` under each import root (the repo root, ``src/`` and every
  ancestor directory of the importing file) -- again candidates, so a module shadowed by a new package
  is reached; ``pytest_plugins`` strings count as imports; relative imports resolve against the package;
* :data:`ALWAYS` (pytest's configuration and the interpreter pin) and the declared ``everywhere`` globs,
  in every footprint -- a NATIVE extension built from the repo is reached only through these, so a repo
  building one declares its sources there;
* the TOP-LEVEL NAME of every absolute import in the closure, as the pseudo-path ``import:<name>``
  (:data:`IMPORT`) -- the door through which a :data:`LOCK` change reaches a test
  (:func:`dev_lab.dev.lockreach.resolve_lock`);
* a module in the closure that can REACH THE REPO BY PATH (:func:`_reads_by_path`: ``__file__``,
  ``import_module``, ``subprocess``, a cwd, a pytest path attribute, a string literal starting with a
  tracked top-level name) makes the footprint EVERYTHING -- unless the repo declares what it reads::

    [tool.dev_lab.carry]
    everywhere = ["rust/**"]                        # paths that reach every test (beyond ALWAYS)

    [tool.dev_lab.carry.reads]                  # module glob -> the path globs it reads
    "tests/test_docs.py" = ["docs-src/**"]

A LOCK CHANGE REACHES ONLY ITS IMPORTERS (user ruling D48-2): :data:`LOCK` is in no footprint's
:data:`ALWAYS`; :mod:`dev_lab.dev.lockreach` turns a changed lock into the ``import:<name>`` paths it reaches.
Rendered workflows (``.github/workflows/**``) are no Python, so they reach a test only by a read by path.

WHAT A TEST IMPORTS is a narrower question (:meth:`Footprints.imports`, asked by :mod:`dev_lab.dev.nativescope`): a
read by path loads no extension, so that walk goes past it, and only a module that can import by a name the AST
cannot see (:data:`_DYNAMIC_MODULES`, :data:`_DYNAMIC_NAMES`) leaves the answer open. An import inside the body of a
conftest fixture the test does not get is not the test's (:mod:`dev_lab.dev.fixturescope`); :meth:`Footprints.of`,
which carries verdicts, counts it still.

Globs are :func:`fnmatch.fnmatchcase` over repo-relative POSIX paths, so ``*`` crosses ``/``. A
declaration is the consumer's statement, like any declared table: a wrong one carries a stale outcome,
so it names the reads of a module, never a hope.
"""

from __future__ import annotations

import ast
import tomllib
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev import fixturescope
from dev_lab.dev.family import declared_table
from dev_lab.dev.forge import _GIT

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    'ALWAYS', 'EVERYTHING', 'IMPORT', 'LOCK', 'PARSES_HELD', 'Footprint', 'Footprints', 'Imports', 'declared',
    'test_files',
]  # fmt: skip

#: Paths in every footprint: pytest's own configuration and the interpreter pin.
ALWAYS: Final = frozenset({'pyproject.toml', 'pytest.ini', 'setup.cfg', 'tox.ini', '.python-version'})

#: The lock: in every footprint while UNRESOLVED; :func:`resolve_lock` turns it into the imports it reaches.
LOCK: Final = 'uv.lock'

#: The pseudo-path prefix of an imported top-level name (module docstring).
IMPORT: Final = 'import:'

#: The one glob meaning every path.
EVERYTHING: Final = '*'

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

#: pytest's default ``python_files``.
_DEFAULT_TEST_FILES: Final = ('test_*.py', '*_test.py')

_GIT_TIMEOUT_S: Final = 120
#: How many module parses :data:`_PARSES` holds: a repo's Python files across the trees one serve reads, bounded.
PARSES_HELD: Final = 50_000
#: ``(path, blob id, top-level names) -> parse``: a module's parse depends on nothing else, so every commit carrying
#: the same blob at the same path shares ONE parse (a consumer 2026-12-03: one footprint parse per earlier sha,
#: ~1.8 s each, bounded ``forge queue``). Least recently used dropped past :data:`PARSES_HELD`.
_PARSES: OrderedDict[tuple[str, str, frozenset[str]], _Parsed] = OrderedDict()


def _git(root: Path, *args: str, stdin: str | None = None) -> str:
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=_GIT_TIMEOUT_S,
        check=True,
    )
    return done.stdout


def declared(pyproject: str) -> tuple[tuple[str, ...], dict[str, tuple[str, ...]]]:
    """``(everywhere globs, reads by module glob)`` of ``[tool.dev_lab.carry]`` in *pyproject*.

    Raises:
        ValueError: a key is not the shape the module docstring shows; the message names it.

    """
    table = declared_table(tomllib.loads(pyproject), 'carry', {})
    everywhere = table.get('everywhere', [])
    reads = table.get('reads', {})
    ok = _globs(everywhere) and isinstance(reads, dict) and all(_globs(value) for value in reads.values())
    if not ok:
        msg = (
            '[tool.dev_lab.carry] must declare everywhere as an array of path globs and reads as a table '
            f'of module glob -> array of path globs, e.g. everywhere = ["rust/**"] -- not {table!r}'
        )
        raise ValueError(msg)
    return tuple(everywhere), {key: tuple(value) for key, value in reads.items()}


def _globs(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def test_files(pyproject: str, tracked: Iterable[str]) -> tuple[str, ...]:
    """The tracked paths pytest collects as test files, by ``python_files`` (pytest's default when unset)."""
    option = tomllib.loads(pyproject).get('tool', {}).get('pytest', {}).get('ini_options', {}).get('python_files')
    patterns = tuple(option.split() if isinstance(option, str) else option or _DEFAULT_TEST_FILES)
    return tuple(
        p for p in tracked if p.endswith('.py') and any(fnmatchcase(p.rpartition('/')[2], g) for g in patterns)
    )


@dataclass(frozen=True)
class Footprint:
    """The paths (exact) and globs one test file's outcome can depend on."""

    paths: frozenset[str]
    globs: tuple[str, ...] = ()
    unbounded_module: str | None = field(default=None, compare=False)

    def reaches(self, path: str) -> bool:
        """Whether a change to *path* can change the outcome."""
        return path in self.paths or any(fnmatchcase(path, glob) for glob in self.globs)

    def reaches_any(self, paths: Iterable[str]) -> bool:
        """Whether a change to any of *paths* can change the outcome."""
        return any(self.reaches(path) for path in paths)


@dataclass(frozen=True)
class Imports:
    """What one test file's closure imports (module docstring): who imports each top-level name, and where."""

    #: ``(module, top-level name, where)``: ``where`` is ``'at module level'`` or ``'inside <function>()'``.
    sites: tuple[tuple[str, str, str], ...]
    #: ``(module, mechanism)`` of each module that can import by a name the AST cannot see.
    dynamic: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class _Parsed:
    candidates: frozenset[str]
    by_path: bool
    sites: tuple[tuple[str, str], ...] = ()
    dynamic: str = ''


def _ancestors(path: str) -> list[str]:
    """Every directory above *path*, nearest first, ending with the root (``''``)."""
    parts = PurePosixPath(path).parts[:-1]
    return ['/'.join(parts[:i]) for i in range(len(parts), -1, -1)]


def _join(directory: str, name: str) -> str:
    return f'{directory}/{name}' if directory else name


def _seeds(test: str) -> set[str]:
    """*test* and every ``conftest.py`` / ``__init__.py`` candidate in its directory chain (module docstring)."""
    return {test} | {_join(d, n) for d in _ancestors(test) for n in ('conftest.py', '__init__.py')}


def _dotted(dotted: str, roots: Iterable[str]) -> set[str]:
    """Every candidate file of *dotted* and its prefixes under each of *roots*."""
    parts = [part for part in dotted.split('.') if part]
    found = set()
    for root in roots:
        for i in range(1, len(parts) + 1):
            stem = _join(root, '/'.join(parts[:i]))
            found |= {f'{stem}.py', f'{stem}/__init__.py'}
    return found


def _parse(path: str, text: str, top: frozenset[str], skipped: frozenset[str] = frozenset()) -> _Parsed:
    """The import candidates of module *path*, whether it reaches the repo by path, its import sites and dynamics.

    ONE pass over the tree: three walks per module (its candidates, its import sites, its dynamic imports) were 24 s
    of a v1 ``forge queue`` read (1249 modules, 2026-12-08). The body of a module-level fixture named in *skipped* is
    not read.
    """
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError, ValueError:
        return _Parsed(frozenset(), by_path=True)
    roots = ['src', *_ancestors(path)]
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
    return _Parsed(frozenset(found), by_path=by_path, sites=tuple(sites), dynamic=dynamic)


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
    package = _ancestors(path)[node.level - 1] if node.level - 1 < len(_ancestors(path)) else ''
    module = (node.module or '').replace('.', '/')
    stem = _join(package, module) if module else package
    found = {_join(package, '__init__.py')}
    if module:
        found |= {f'{stem}.py', f'{stem}/__init__.py'}
    for name in names:
        found |= {f'{_join(stem, name)}.py', f'{_join(stem, name)}/__init__.py'}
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


@dataclass
class Footprints:
    """Every test file's :class:`Footprint` at one commit, parsed once (:meth:`at`)."""

    tracked: frozenset[str]
    texts: Mapping[str, str]
    everywhere: tuple[str, ...]
    reads: Mapping[str, tuple[str, ...]]
    pyproject: str
    #: Each module's blob id (:meth:`at`), its text read only when no commit parsed it yet; a module without one
    #: (:meth:`working`) is parsed for this object alone.
    oids: Mapping[str, str] = field(default_factory=dict[str, str])
    _parsed: dict[str, _Parsed] = field(default_factory=dict)
    _taint: dict[tuple[str, ...], frozenset[str]] = field(default_factory=dict)
    _pieces: dict[str, tuple[_Parsed, dict[str, _Parsed]]] = field(
        default_factory=dict[str, tuple[_Parsed, dict[str, _Parsed]]]
    )
    _fixtures: dict[str, fixturescope.Facts] = field(default_factory=dict[str, fixturescope.Facts])
    _graph: frozenset[str] | None = None
    _top: frozenset[str] | None = None
    _modules: frozenset[str] | None = None

    @classmethod
    def at(cls, root: Path, sha: str) -> Footprints:
        """The footprints of commit *sha* of *root*; raises :class:`ValueError` on a malformed declaration.

        TWO git processes: ``ls-tree`` names every path and blob id, and ONE ``cat-file --batch`` reads the
        pyproject and only the modules no commit parsed yet (:data:`_PARSES`); a held parse is taken into this
        object at once, so a later eviction never loses it. A forge read builds this at one earlier sha per
        head, and reading every module's text each time cost most of a carry judgment (a consumer, 2026-12-03).
        """
        tracked: set[str] = set()
        oids: dict[str, str] = {}
        for entry in _git(root, 'ls-tree', '-r', '-z', sha).split('\0'):
            meta, _, path = entry.partition('\t')
            if not path:
                continue
            tracked.add(path)
            kind, _, oid = meta.partition(' ')[2].partition(' ')
            if kind == 'blob' and (path.endswith('.py') or path == 'pyproject.toml'):
                oids[path] = oid
        top = frozenset(path.split('/', 1)[0] for path in tracked)
        held = {path: parse for path, oid in oids.items() if (parse := _held_parse(path, oid, top)) is not None}
        wanted = sorted({oid for path, oid in oids.items() if path not in held})
        read = _read_blobs(root, wanted)
        pyproject = read.get(oids.get('pyproject.toml', ''), '')
        everywhere, reads = declared(pyproject)
        modules = {path: oid for path, oid in oids.items() if path.endswith('.py') and (path in held or oid in read)}
        texts = {path: read[oid] for path, oid in modules.items() if path not in held and oid in read}
        return cls(frozenset(tracked), texts, everywhere, reads, pyproject, modules, _parsed=held, _top=top)

    @classmethod
    def working(cls, root: Path) -> Footprints:
        """The footprints of *root*'s WORKING TREE: tracked and untracked-not-ignored files, as they are on disk.

        What ``verify --changed`` selects from (:mod:`dev_lab.dev.changeselect`): an uncommitted edit, or a new test
        file, has no commit to be read at.
        """
        listed = _git(root, 'ls-files', '--cached', '--others', '--exclude-standard', '-z').split('\0')
        tracked = frozenset(path for path in listed if path and (root / path).is_file())
        pyproject = (root / 'pyproject.toml').read_text(encoding='utf-8') if 'pyproject.toml' in tracked else ''
        everywhere, reads = declared(pyproject)
        texts = {
            path: (root / path).read_text(encoding='utf-8', errors='replace')
            for path in sorted(tracked)
            if path.endswith('.py')
        }
        return cls(tracked, texts, everywhere, reads, pyproject)

    @property
    def modules(self) -> frozenset[str]:
        """Every Python module of this commit: those with a blob id, else those with a text (built once)."""
        if self._modules is None:
            self._modules = frozenset(self.oids or self.texts)
        return self._modules

    def tests(self) -> tuple[str, ...]:
        """The test files of this commit (:func:`test_files`)."""
        return test_files(self.pyproject, sorted(self.tracked))

    def of(self, test: str) -> Footprint:
        """The footprint of test file *test* (module docstring)."""
        if not test.endswith('.py'):
            return Footprint(frozenset(), (EVERYTHING,))
        seeds = _seeds(test)
        paths, globs, todo, seen = set(seeds) | ALWAYS | {LOCK}, list(self.everywhere), sorted(seeds), set()
        while todo:
            module = todo.pop()
            if module in seen or module not in self.modules:
                continue
            seen.add(module)
            parsed = self._parse(module)
            paths |= parsed.candidates
            todo += sorted(parsed.candidates - seen)
            if parsed.by_path:
                declared_reads = self._declared_reads(module)
                if not declared_reads:
                    return Footprint(frozenset(paths), (EVERYTHING,), unbounded_module=module)
                globs += declared_reads
        return Footprint(frozenset(paths), tuple(dict.fromkeys(globs)))

    def imports(self, test: str) -> Imports:
        """What *test*'s whole closure imports (module docstring): walked past every read by path."""
        skipped = frozenset[str]()
        walked = self._walked(test, skipped)
        # a fixture left out may have been the only way to a module that requests another: narrowed until it stands
        while (fewer := fixturescope.unrequested(self._facts(m) for m in walked if self._is_tests(m, test))) != skipped:
            skipped = fewer
            walked = self._walked(test, skipped)
        sites = [(module, name, where) for module, parsed in walked.items() for name, where in parsed.sites]
        dynamic = [(module, parsed.dynamic) for module, parsed in walked.items() if parsed.dynamic]
        return Imports(tuple(sorted(sites)), tuple(sorted(dynamic)))

    def _walked(self, test: str, skipped: frozenset[str]) -> dict[str, _Parsed]:
        """*test*'s import closure, each module's parse, its conftests read without the fixtures of *skipped*."""
        walked: dict[str, _Parsed] = {}
        todo = sorted(_seeds(test))
        while todo:
            module = todo.pop()
            if module in walked or module not in self.texts:
                continue
            named = skipped and module.rsplit('/', 1)[-1] == 'conftest.py'
            left_out = skipped.intersection(self._facts(module).fixtures) if named else frozenset[str]()
            parsed = walked[module] = self._narrowed(module, left_out)
            todo += sorted(parsed.candidates - walked.keys())
        return walked

    def _narrowed(self, module: str, skipped: frozenset[str]) -> _Parsed:
        """:meth:`_parse` of *module* without the bodies of its fixtures *skipped*.

        Each fixture is parsed once and joined to what the module says without any: a conftest of 4700 lines parsed
        anew for each set its tests leave out did not end in 110 s (a consumer's 926 test files, 2026-12-25).
        """
        if not skipped:
            return self._parse(module)
        if module not in self._pieces:
            self._parse(module)  # the top-level names it is read with
            text, top = self.texts[module], self._top or frozenset[str]()
            every = frozenset(self._facts(module).fixtures)
            self._pieces[module] = (
                _parse(module, text, top, every),
                {name: _parse(module, piece, top) for name, piece in fixturescope.pieces(text).items()},
            )
        without, pieces = self._pieces[module]
        joined = [without, *(piece for name, piece in pieces.items() if name not in skipped)]
        return _Parsed(
            frozenset[str]().union(*(one.candidates for one in joined)),
            by_path=any(one.by_path for one in joined),
            sites=tuple(dict.fromkeys(site for one in joined for site in one.sites)),
            dynamic=next((one.dynamic for one in joined if one.dynamic), ''),
        )

    def _facts(self, module: str) -> fixturescope.Facts:
        if module not in self._fixtures:
            self._fixtures[module] = fixturescope.facts(self.texts[module])
        return self._fixtures[module]

    @staticmethod
    def _is_tests(module: str, test: str) -> bool:
        """Whether *module* lies in *test*'s own top directory, or is a root conftest: product code gets no fixture."""
        return module.split('/', maxsplit=1)[0] == test.split('/', maxsplit=1)[0] or module == 'conftest.py'

    def reaches(self, test: str, changed: Iterable[str]) -> bool:
        """``self.of(test).reaches_any(changed)``, judged by ONE pass over the import graph per *changed* set.

        The tests of a repo share most of their closure, so :meth:`of` per test file is quadratic in it: on
        5k test files it held a cluster serve tick for 33 min of pure CPU (Ada, 2026-10-17). Here a module is
        TAINTED when its closure reaches *changed* -- by a candidate path it names, or a read by path that
        is undeclared or matches -- and so is every importer of a tainted module, walked backwards once. A
        test reaches *changed* by a seed, :data:`ALWAYS` or unresolved :data:`LOCK` path, an ``everywhere``
        glob, or a tainted seed.
        """
        hit = tuple(sorted(set(changed)))
        if not hit:
            return False
        seeds = _seeds(test)
        if not test.endswith('.py') or not (seeds | ALWAYS | {LOCK}).isdisjoint(hit):
            return True
        if any(fnmatchcase(path, glob) for path in hit for glob in self.everywhere):
            return True
        graph = self._closures()
        if not {seed for seed in seeds if seed in self.modules} <= graph:  # not a test file this commit names
            return self.of(test).reaches_any(hit)
        return not self._tainted(hit).isdisjoint(seeds)

    def _tainted(self, hit: tuple[str, ...]) -> frozenset[str]:
        """The modules of :meth:`_closures` whose own closure reaches *hit* (memoized per changed set)."""
        if hit not in self._taint:
            changed, importers, tainted = frozenset(hit), {}, set()
            for module in self._closures():
                parsed = self._parse(module)
                for imported in parsed.candidates & self.modules:
                    importers.setdefault(imported, []).append(module)
                if not changed.isdisjoint(parsed.candidates) or (parsed.by_path and self._reads_reach(module, hit)):
                    tainted.add(module)
            todo = list(tainted)
            while todo:
                for importer in importers.get(todo.pop(), ()):
                    if importer not in tainted:
                        tainted.add(importer)
                        todo.append(importer)
            self._taint[hit] = frozenset(tainted)
        return self._taint[hit]

    def _reads_reach(self, module: str, hit: tuple[str, ...]) -> bool:
        """Whether by-path *module* reaches *hit*: always when it declares no reads, else when one matches."""
        declared_reads = self._declared_reads(module)
        return not declared_reads or any(fnmatchcase(path, glob) for path in hit for glob in declared_reads)

    def _declared_reads(self, module: str) -> list[str]:
        return [glob for key, value in self.reads.items() if fnmatchcase(module, key) for glob in value]

    def _closures(self) -> frozenset[str]:
        """Every module in some test file's closure, each walked once: the union of :meth:`of`'s walks."""
        if self._graph is None:
            seen: set[str] = set()
            todo = [seed for test in self.tests() for seed in _seeds(test) if seed in self.modules]
            while todo:
                module = todo.pop()
                if module not in seen:
                    seen.add(module)
                    todo += [m for m in self._parse(module).candidates if m in self.modules and m not in seen]
            self._graph = frozenset(seen)
        return self._graph

    def _parse(self, module: str) -> _Parsed:
        if module not in self._parsed:
            if self._top is None:  # once: it is every tracked path's top level
                self._top = frozenset(path.split('/', 1)[0] for path in self.tracked)
            self._parsed[module] = _shared_parse(module, self.texts[module], self._top, self.oids.get(module, ''))
        return self._parsed[module]


def _shared_parse(path: str, text: str, top: frozenset[str], oid: str) -> _Parsed:
    """:func:`_parse`, shared across commits through :data:`_PARSES` when the blob id *oid* is known."""
    if not oid:
        return _parse(path, text, top)
    key = (path, oid, top)
    if key in _PARSES:
        _PARSES.move_to_end(key)
        return _PARSES[key]
    parsed = _PARSES[key] = _parse(path, text, top)
    while len(_PARSES) > PARSES_HELD:
        _PARSES.popitem(last=False)
    return parsed


def _held_parse(path: str, oid: str, top: frozenset[str]) -> _Parsed | None:
    """The parse :data:`_PARSES` holds for *path* at blob *oid*, marked recently used; ``None`` when none."""
    key = (path, oid, top)
    if key not in _PARSES:
        return None
    _PARSES.move_to_end(key)
    return _PARSES[key]


def _read_blobs(root: Path, oids: list[str]) -> dict[str, str]:
    """The text of each blob of *oids*, by its id, through ONE ``git cat-file --batch``."""
    if not oids:
        return {}
    done = _door.run(
        [_GIT, '-C', str(root), 'cat-file', '--batch'],
        input=''.join(f'{oid}\n' for oid in oids).encode('utf-8'),
        capture_output=True,
        timeout=_GIT_TIMEOUT_S,
        check=True,
    )
    out, texts, at = done.stdout, dict[str, str](), 0
    for oid in oids:
        end = out.index(b'\n', at)
        header = out[at:end].split()
        at = end + 1
        if header[1:2] != [b'blob']:  # 'missing' (a race): no text, nothing parsed
            continue
        size = int(header[2])
        texts[oid] = out[at : at + size].decode('utf-8', errors='replace')
        at += size + 1
    return texts
