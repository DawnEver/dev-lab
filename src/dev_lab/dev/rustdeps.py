"""OWNER-DAG over Rust: each crate's Cargo dependencies and std uses against ``[rust.*]`` of ``dependencies.toml``.

A crate is every tracked ``Cargo.toml`` with a ``[package]`` (its name with ``-`` read as ``_``). A crate under
:data:`CRATES` is a STAGE: ``rust/crates/<owner>/<child>`` belongs to that owner path of the Python owner graph and is
named for it (``<owner>_<child>``), so the one graph of ``[python.owners]`` and ``[python.siblings.*]`` judges its
edges (:func:`dev_lab.dev.deptable.hop`) -- a stage whose only implementation is the crate is a sibling like any other
(NATIVE-FIRST). A crate elsewhere (``rust/pybind/<package>_native``) is an EXIT to Python: it may depend on every
crate, and no crate depends on it. Cargo is authoritative for crate edges -- a ``use`` of a crate the manifest
does not declare does not compile -- so the graph is read from ``[dependencies]`` and ``[build-dependencies]``
(also under ``[target.<cfg>]``), a renamed dependency by its ``package``, an inherited one (``workspace = true``)
with the workspace's features. Refused, by manifest and name:

* a workspace crate dependency the owner graph does not permit between the two stages, a parent stage depending on
  its child, and any crate depending on an exit (``[dev-dependencies]`` are tests: free);
* a stage crate named other than its path, or lying under no ``[python.owners]`` row;
* an external crate no ``[rust.external]`` row names, one the row does not allow in this crate, one of another
  kind (a ``normal`` row grants ``[dependencies]`` and ``[dev-dependencies]``, its ``dev_crates`` only the
  latter; ``build`` and ``dev`` only their own; a normal or dev row's ``build_crates`` grant ``[build-dependencies]``
  in exactly those crates), or one missing a feature the row requires;
* in the crate's ``src/`` (``#[cfg(test)]`` items, ``tests/`` and ``benches/`` are not judged), a restricted
  ``[rust.std]`` path -- ``use`` trees expanded, ``core``/``alloc`` read as ``std``, the longest row wins -- or token
  (``unsafe``, ``extern "C"``) outside the row's crates; a ``kind = "build"`` row judges the crate's ``build.rs``
  (Cargo's default name; a custom ``build =`` path is not seen) instead, and a normal row never does;
* a holder or ``build_crates`` entry naming a crate neither in the tree nor declared by a layout.toml
  ``<crate dir>/Cargo.toml`` row (a crate not created yet is allowed, and named for its declared path like one that
  exists), and a ``build_crates`` entry naming a crate in the tree without a ``build.rs``.

``build_crates`` is an external-crate grant only: ``[rust.std]`` judging of ``build.rs`` stays with the std rows of
kind ``build``.

Source reading is :mod:`dev_lab.dev.rustsource`'s.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev import rustsource
from dev_lab.dev.deptable import ALL, Declared, Grant, crate_key, hop
from dev_lab.dev.layout_table import allowed

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from dev_lab.dev.layout_table import Layout

__all__ = ['CRATES', 'Crate', 'crates', 'problems', 'stage_of', 'stages']

#: Where stage crates live: ``rust/crates/<owner path>``.
CRATES: Final = 'rust/crates'
_MANIFEST: Final = 'Cargo.toml'
_SECTIONS: Final = {'dependencies': 'normal', 'build-dependencies': 'build', 'dev-dependencies': 'dev'}
#: Which dependency kinds a ``[rust.external]`` row of each kind grants.
_GRANTS: Final = {'normal': {'normal', 'dev'}, 'build': {'build'}, 'dev': {'dev'}}


@dataclass(frozen=True, slots=True)
class Crate:
    """A crate in the tree: its name (``_`` for ``-``), its repo-relative directory, its parsed manifest."""

    name: str
    directory: str
    manifest: Mapping[str, Any]

    @property
    def manifest_path(self) -> str:
        """The repo-relative ``Cargo.toml``."""
        return f'{self.directory}/{_MANIFEST}' if self.directory else _MANIFEST

    @property
    def stage(self) -> tuple[str, ...] | None:
        """The owner path the crate implements (:func:`stage_of`); ``None`` for an exit."""
        return stage_of(self.directory)


def stage_of(directory: str) -> tuple[str, ...] | None:
    """The owner path of a crate directory under :data:`CRATES` (``("compile", "assemble")``), else ``None``."""
    parts = PurePosixPath(directory).parts
    base = PurePosixPath(CRATES).parts
    return tuple(parts[len(base) :]) if parts[: len(base)] == base and len(parts) > len(base) else None


def _planned(layout: Layout | None) -> dict[str, str]:
    """Crate name -> directory for each layout.toml row declaring a ``Cargo.toml`` (a crate not created yet)."""
    out: dict[str, str] = {}
    for pattern, allows in layout.rows.items() if layout is not None else ():
        if '*' not in pattern and allowed(_MANIFEST, allows):
            stage = stage_of(pattern)
            out[crate_key('_'.join(stage) if stage else pattern.rpartition('/')[2])] = pattern
    return out


def stages(root: Path, files: Iterable[str], layout: Layout | None) -> dict[str, tuple[str, ...]]:
    """Every stage crate -- in the tree, or declared by layout.toml before it exists -- by name -> owner path."""
    out = {n: s for n, d in _planned(layout).items() if (s := stage_of(d)) is not None}
    out.update({c.name: c.stage for c in crates(root, files).values() if c.stage is not None})
    return out


def _manifests(root: Path, files: Iterable[str]) -> Iterator[tuple[str, dict[str, Any] | str]]:
    for rel in files:
        if PurePosixPath(rel).name == _MANIFEST:
            try:
                yield rel, tomllib.loads((root / rel).read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                yield rel, f'{rel}: does not parse: {exc}'


def crates(root: Path, files: Iterable[str]) -> dict[str, Crate]:
    """Every crate the tracked *files* hold, by name."""
    out: dict[str, Crate] = {}
    for rel, data in _manifests(root, files):
        package = data.get('package') if isinstance(data, dict) else None
        if isinstance(package, dict) and isinstance(package.get('name'), str):
            directory = str(PurePosixPath(rel).parent).removeprefix('.')
            out[crate_key(package['name'])] = Crate(crate_key(package['name']), directory, data)
    return out


def _dependencies(manifest: Mapping[str, Any]) -> Iterator[tuple[str, str, Any]]:
    tables = [manifest, *(t for t in manifest.get('target', {}).values() if isinstance(t, dict))]
    for table in tables:
        for section, kind in _SECTIONS.items():
            for key, spec in table.get(section, {}).items():
                yield kind, key, spec


def _real_name(key: str, spec: object, workspace: Mapping[str, Any]) -> str:
    if isinstance(spec, dict) and spec.get('workspace') is True and isinstance(workspace.get(key), dict):
        spec = workspace[key]
    return crate_key(spec['package'] if isinstance(spec, dict) and isinstance(spec.get('package'), str) else key)


def _features(key: str, spec: object, workspace: Mapping[str, Any]) -> set[str]:
    own = set(spec.get('features', [])) if isinstance(spec, dict) else set()
    inherited = workspace.get(key) if isinstance(spec, dict) and spec.get('workspace') is True else None
    return own | (set(inherited.get('features', [])) if isinstance(inherited, dict) else set())


def _holds(holders: tuple[str, ...], crate: str) -> bool:
    return ALL in holders or crate_key(crate) in {crate_key(h) for h in holders}


def _allowed(grant: Grant, crate: str) -> bool:
    return _holds(grant.holders, crate)


def _only(grant: Grant) -> str:
    return ', '.join(grant.holders) or 'nowhere'


def _external(crate: Crate, kind: str, real: str, have: set[str], decl: Declared) -> str | None:
    row = next((k for k in decl.external if crate_key(k) == real), None)  # Cargo: '-' and '_' name one package
    head = f'{crate.manifest_path}: crate {crate.name} depends on {real} ({kind})'
    if row is None:
        return f'{head}, which no [rust.external] row names'
    grant = decl.external[row]
    extra = {'dev': grant.dev_holders, 'build': grant.build_holders}.get(kind, ())
    if not _holds(extra, crate.name):
        if kind == 'build' and grant.build_holders:
            return f'{head}, but [rust.external] {row} build_crates allows it only in {", ".join(grant.build_holders)}'
        if kind not in _GRANTS[grant.kind]:
            return f'{head}, but [rust.external] {row} is kind {grant.kind}'
        if not _allowed(grant, crate.name):
            return f'{head}, but [rust.external] {row} allows it only in {_only(grant)}'
    if missing := sorted(set(grant.features) - have):
        return f'{head} without the required feature(s) {missing} ({grant.reason})'
    return None


def _under(path: str, key: str) -> bool:
    if path.endswith('::*'):
        return key.startswith(path[:-1]) or path[:-3] == key or path[:-3].startswith(key + '::')
    return path == key or path.startswith(key + '::')


def _std_problems(root: Path, decl: Declared, crate: Crate, files: Iterable[str]) -> list[str]:
    """``src/`` against the normal ``[rust.std]`` rows, ``build.rs`` against the build rows."""
    files = tuple(files)
    base = f'{crate.directory}/' if crate.directory else ''
    source = sorted(f for f in files if f.startswith(f'{base}src/') and f.endswith('.rs'))
    build = [f for f in files if f == f'{base}build.rs']
    return _std_hits(root, decl, crate, source, 'normal') + _std_hits(root, decl, crate, build, 'build')


def _std_hits(root: Path, decl: Declared, crate: Crate, files: Iterable[str], kind: str) -> list[str]:
    rows = {k: g for k, g in decl.std.items() if g.kind == kind}
    paths = [k for k in rows if '::' in k]
    tokens = [k for k in rows if '::' not in k]
    out: list[str] = []
    for rel in files:
        code = rustsource.code_of((root / rel).read_text(encoding='utf-8'))
        hits: dict[str, set[str]] = {}
        for used in rustsource.paths_used(code):
            keys = [k for k in paths if _under(used, k)]
            for key in keys if used.endswith('::*') else sorted(keys, key=len)[-1:]:
                hits.setdefault(key, set()).add(used)
        hits.update({k: {k} for k in tokens if rustsource.has_token(code, k)})
        out += [
            f'{rel}: crate {crate.name} uses {", ".join(sorted(used))}, but [rust.std] {key} allows it only in '
            f'{_only(rows[key])}'
            for key, used in sorted(hits.items())
            if not _allowed(rows[key], crate.name)
        ]
    return out


def _holder_problems(
    decl: Declared, found: Mapping[str, Crate], layout: Layout | None, files: Iterable[str]
) -> list[str]:
    """Holders naming a crate neither in the tree nor declared by a layout.toml ``<crate dir>/Cargo.toml`` row.

    A ``build_crates`` entry is a holder too, and one naming a crate in the tree must name one holding a ``build.rs``.
    """
    planned = _planned(layout)
    nowhere = 'which is no crate in the tree and which no layout.toml <crate dir>/Cargo.toml row declares'
    named = [
        (t, k, h)
        for t, rows in (('external', decl.external), ('std', decl.std))
        for k, g in rows.items()
        for h in g.holders
    ]
    named += [('external', f'{k} build_crates', h) for k, g in decl.external.items() for h in g.build_holders]
    out = [
        f'dependencies.toml [rust.{table}] {key} names crate {name}, {nowhere}'
        for table, key, name in named
        if name != ALL and crate_key(name) not in found and crate_key(name) not in planned
    ]
    scripts = set(files)
    for key, grant in decl.external.items():
        for name in grant.build_holders:
            crate = found.get(crate_key(name))
            script = f'{crate.directory}/build.rs' if crate is not None and crate.directory else 'build.rs'
            if crate is not None and script not in scripts:
                out.append(
                    f'dependencies.toml [rust.external] {key} build_crates names crate {name}, which has no build.rs '
                    f'({script}) -- add the build.rs or drop the crate from build_crates'
                )
    return out


def _placement(crate: Crate, decl: Declared) -> str | None:
    """A stage crate named other than its path, or under no owner; an exit is placed anywhere outside CRATES."""
    if (stage := crate.stage) is None:
        return None
    if (wanted := '_'.join(stage)) != crate.name:
        return f'{crate.manifest_path}: crate {crate.name} lies at {crate.directory}, so it is named {wanted}'
    if stage[0] not in decl.owners:
        return (
            f'{crate.manifest_path}: crate {crate.name} lies under {CRATES}/{stage[0]}, which no [python.owners] row '
            'names'
        )
    return None


def _workspace_edge(crate: Crate, other: Crate, decl: Declared) -> str | None:
    """A crate edge the one owner graph does not permit (an exit depends on anything; nothing depends on an exit)."""
    head = f'{crate.manifest_path}: crate {crate.name} depends on {other.name}'
    if crate.stage is None:
        return None
    if other.stage is None:
        return f'{head}, an exit to Python ({other.directory}); no crate depends on an exit'
    found = hop(decl, crate.stage, other.stage)
    if found is None or found.permitted:
        return None
    if found.table == 'child':
        return (
            f'{head}: stage {found.origin} depends on its own child {found.target}; a parent never depends on its '
            'children'
        )
    return f'{head}, but [{found.table}] {found.origin} does not list {found.target}'


def problems(root: Path, decl: Declared, files: Iterable[str], *, layout: Layout | None = None) -> list[str]:
    """Every Rust refusal over the repo-relative *files*; nothing when the tree holds no crate and no ``[rust.*]`` row.

    A holder may name a crate not created yet when *layout* (the repo's layout.toml) declares its ``Cargo.toml``.
    """
    files = sorted(files)
    found = crates(root, files)
    if not (found or decl.external or decl.std):
        return []
    out = [m for _, m in _manifests(root, files) if isinstance(m, str)]
    workspace: dict[str, Any] = {}
    for _, data in _manifests(root, files):
        if isinstance(data, dict):
            workspace.update(data.get('workspace', {}).get('dependencies', {}))
    out += [why for c in found.values() if (why := _placement(c, decl))]
    out += _holder_problems(decl, found, layout, files)
    for crate in sorted(found.values(), key=lambda c: c.name):
        for kind, key, spec in _dependencies(crate.manifest):
            real = _real_name(key, spec, workspace)
            if real not in found:
                out += [why] if (why := _external(crate, kind, real, _features(key, spec, workspace), decl)) else []
            elif kind != 'dev' and (why := _workspace_edge(crate, found[real], decl)):
                out.append(why)
        if decl.std:
            out += _std_problems(root, decl, crate, files)
    return list(dict.fromkeys(out))
