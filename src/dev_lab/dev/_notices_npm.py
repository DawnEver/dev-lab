"""THE npm HALF OF THE THIRD-PARTY NOTICE (:mod:`dev_lab.dev.notices`): the production closure and its texts.

WHY node_modules, NOT ``pnpm licenses``. An npm source must carry each package's LICENSE and NOTICE TEXTS (Apache-2.0
section 4(d), MIT's "this permission notice shall be included"); ``pnpm licenses list`` names licenses but not the
NOTICE files, and needs the pnpm toolchain. The installed tree has both, so :func:`npm_packages` walks it by Node's own
resolution from each root's ``dependencies`` / ``optionalDependencies`` -- dev dependencies are never entered. A root
with no ``node_modules`` is skipped and named in the notice, never guessed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

__all__ = ['NpmPackage', 'npm_closure', 'npm_packages', 'texts_section']

#: A package file whose text a notice must carry: LICENSE (either spelling) / NOTICE / COPYING, any suffix.
_TEXT_FILE: Final = re.compile(r'^(?:licen[cs]e|notice|copying)(?:[.-].*)?$', re.IGNORECASE)
_PROD_KEYS: Final = ('dependencies', 'optionalDependencies')


@dataclass(frozen=True)
class NpmPackage:
    """One installed npm production package: its notice row and the license / notice texts it ships."""

    name: str
    version: str
    license: str
    texts: Mapping[str, str]

    def row(self) -> dict[str, str]:
        """The package's notice-table row."""
        url = f'https://www.npmjs.com/package/{self.name}'
        return {'name': self.name, 'version': self.version, 'license': self.license, 'url': url}


def _manifest(pkg_dir: Path) -> dict[str, Any]:
    return json.loads((pkg_dir / 'package.json').read_text(encoding='utf-8'))


def _npm_license(manifest: Mapping[str, Any]) -> str:
    raw: Any = manifest.get('license') or manifest.get('licenses') or ''
    if isinstance(raw, dict):
        return str(cast('dict[str, Any]', raw).get('type', ''))
    if isinstance(raw, list):
        items = cast('list[Any]', raw)
        types = [str(cast('dict[str, Any]', i).get('type', '')) if isinstance(i, dict) else str(i) for i in items]
        return ' OR '.join(t for t in types if t)
    return str(raw)


def _resolve(dep: str, start: Path, top: Path) -> Path | None:
    """Node's resolution of *dep* from the package at *start*, never above *top*."""
    for here in (start, *start.parents):
        candidate = here / dep if here.name == 'node_modules' else here / 'node_modules' / dep
        if (candidate / 'package.json').is_file():
            return candidate.resolve()
        if here == top:
            return None
    return None


def npm_packages(root: Path, *, normalize: Callable[[str, str], str]) -> tuple[list[NpmPackage], list[str]]:
    """The production npm closure of the package at *root*, and what was skipped, named.

    A dependency resolving outside any ``node_modules`` is a workspace member: walked, never listed.
    """
    if not (root / 'node_modules').is_dir():
        return [], [f'{root}: no node_modules -- install its production dependencies to list them']
    top = root.resolve()
    found: dict[Path, NpmPackage] = {}
    seen: set[Path] = set()
    missing: list[str] = []
    stack = [top]
    while stack:
        pkg_dir = stack.pop()
        if pkg_dir in seen:
            continue
        seen.add(pkg_dir)
        manifest = _manifest(pkg_dir)
        if 'node_modules' in pkg_dir.parts:
            name = str(manifest.get('name', pkg_dir.name))
            found[pkg_dir] = NpmPackage(
                name=name,
                version=str(manifest.get('version', '?')),
                license=normalize(name, _npm_license(manifest)),
                texts={
                    f.name: f.read_text(encoding='utf-8', errors='replace').strip()
                    for f in sorted(pkg_dir.iterdir())
                    if f.is_file() and _TEXT_FILE.match(f.name)
                },
            )
        for key in _PROD_KEYS:
            deps = cast('dict[str, Any]', manifest.get(key) or {})
            for dep in deps:
                resolved = _resolve(dep, pkg_dir, top)
                if resolved is not None:
                    stack.append(resolved)
                elif key == 'dependencies':
                    missing.append(f'{dep} (required by {manifest.get("name", pkg_dir.name)})')
    skipped = [f'{root}: not installed: {", ".join(sorted(set(missing)))}'] if missing else []
    return list(found.values()), skipped


def npm_closure(
    root: Path, roots: Sequence[str], normalize: Callable[..., str], overrides: Mapping[str, str]
) -> tuple[list[NpmPackage], list[str]]:
    """Every declared npm root's production closure under *root*, one package per (name, version), and every skip.

    *normalize* is :func:`dev_lab.dev.notices.normalize_license`, called with *overrides*.
    """
    found: dict[tuple[str, str], NpmPackage] = {}
    skipped: list[str] = []
    for npm_root in roots:
        packages, missed = npm_packages(
            root / npm_root, normalize=lambda n, raw: normalize(n, raw, overrides=overrides)
        )
        found.update({(pkg.name, pkg.version): pkg for pkg in packages})
        skipped += missed
    return list(found.values()), skipped


def texts_section(packages: Sequence[NpmPackage]) -> str:
    """The notice's npm section: each package's shipped license and notice texts, sorted."""
    parts: list[str] = []
    for pkg in sorted(packages, key=lambda p: (p.name.lower(), p.version)):
        parts.append(f'### {pkg.name} {pkg.version}')
        if not pkg.texts:
            parts.append(
                f'The package ships no license file; its license is {pkg.license} (https://spdx.org/licenses/).'
            )
        for file, text in pkg.texts.items():
            parts.extend((f'{file}:', '', '~~~~text', text, '~~~~'))
        parts.append('')
    return '\n'.join(parts).rstrip()
