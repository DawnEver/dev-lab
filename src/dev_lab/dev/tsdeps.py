"""OWNER-DAG over a TypeScript workspace: each package.json's dependencies against ``[typescript.*]``.

A workspace package is every tracked ``package.json`` below the repo root (the root one is the workspace itself),
named by its directory (``packages/app``); its ``name`` is how other packages depend on it. ``dependencies`` and
``devDependencies`` are read; a dependency naming a workspace package is an EDGE, any other an npm package.
Refused, by manifest and name:

* a workspace package no ``[typescript.packages]`` row names, and a row naming no workspace package;
* an edge its row does not list (``[typescript.packages]`` is acyclic, so a cycle never stands);
* an npm package no ``[typescript.npm]`` row names, or one whose row does not grant this package.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev.deptable import ALL, Declared, edge_to

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

__all__ = ['MANIFEST', 'SECTIONS', 'Package', 'packages', 'problems']

MANIFEST: Final = 'package.json'
#: The package.json sections whose entries are judged.
SECTIONS: Final = ('dependencies', 'devDependencies')


@dataclass(frozen=True, slots=True)
class Package:
    """One workspace package: its directory, its declared ``name``, and its judged dependency names."""

    directory: str
    name: str
    dependencies: tuple[str, ...]

    @property
    def manifest_path(self) -> str:
        """The repo-relative path of its package.json."""
        return f'{self.directory}/{MANIFEST}'


def _read(root: Path, rel: str) -> Mapping[str, Any] | str:
    try:
        data: object = json.loads((root / rel).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return f'{rel}: does not parse ({exc}), so its dependencies cannot be judged'
    return cast('dict[str, Any]', data) if isinstance(data, dict) else f'{rel}: is not a JSON object'


def packages(root: Path, files: Iterable[str]) -> tuple[dict[str, Package], list[str]]:
    """The workspace packages among the repo-relative *files*, by directory, and each manifest that does not read."""
    found: dict[str, Package] = {}
    unread: list[str] = []
    for rel in sorted(files):
        path = PurePosixPath(rel)
        if path.name != MANIFEST or len(path.parts) == 1 or 'node_modules' in path.parts:
            continue
        data = _read(root, rel)
        if isinstance(data, str):
            unread.append(data)
            continue
        names = [str(n) for s in SECTIONS if isinstance(sec := data.get(s), dict) for n in cast('dict[str, Any]', sec)]
        found[str(path.parent)] = Package(str(path.parent), str(data.get('name', '')), tuple(dict.fromkeys(names)))
    return found, unread


def problems(root: Path, decl: Declared, files: Iterable[str]) -> list[str]:
    """Every TypeScript refusal over *files*; nothing when the tree holds no workspace package and no row."""
    found, out = packages(root, files)
    if not (found or decl.workspace or decl.npm):
        return out
    by_name = {p.name: p.directory for p in found.values() if p.name}
    out += [
        f'dependencies.toml [typescript.packages] "{row}" names no workspace package (no {row}/{MANIFEST})'
        for row in sorted(decl.workspace)
        if row not in found
    ]
    for package in sorted(found.values(), key=lambda p: p.directory):
        head = f'{package.manifest_path}: {package.directory}'
        if package.directory not in decl.workspace:
            out.append(f'{head} is a workspace package no [typescript.packages] row names')
            continue
        for name in package.dependencies:
            if (target := by_name.get(name)) is not None:
                if target != package.directory and edge_to(decl.workspace[package.directory], target) is None:
                    out.append(f'{head} depends on {target} ({name}), but [typescript.packages] does not list it')
            elif (grant := decl.npm.get(name)) is None:
                out.append(f'{head} depends on {name}, which no [typescript.npm] row names')
            elif ALL not in grant.holders and package.directory not in grant.holders:
                out.append(f'{head} depends on {name}, but [typescript.npm] {name} does not grant {package.directory}')
    return out


# a new capability, superseding nothing
__provenance__ = ('original',)
