"""NO-SIBLING-PRIVATES: a family repo reaches another family repo only through its PUBLIC names.

User ruling D429 (2026-12-02): a consumer repo computed a domain quantity by calling a sibling lab's
leading-underscore functions. A ``_name`` is its owner's internals -- renamed or removed without
notice, so every borrow is a break the owner cannot see coming. A private of the checkout's OWN packages is
fine; one of a SIBLING family package is refused, and the door is the owner's: expose a public API there.

WHAT IS A SIBLING, from the members' own declarations (single source, :mod:`dev_lab.dev.family`): an
installed distribution that IS the kit (:data:`KIT`) or requires it is a family member, and its top-level
packages are siblings -- minus the checkout's own (:func:`own_packages`, read from its manifest's python
source). :func:`checkout_owners` reads the same fact from checkouts on disk, for :func:`audit`.

WHAT IS READ, statically (:func:`borrows`): ``from pkg.mod import _x``, ``import pkg._mod``, ``from pkg._mod
import y``, and an attribute ``_x`` on a name an import bound to a sibling module. Dunders are public;
relative imports are the checkout's own. A borrow built at run time (``importlib``, ``getattr``) is invisible.

Run as a :mod:`~dev_lab.dev.famtests.treechecks` row; the debt is ``[tool.dev_lab.siblingprivates] declared``,
keyed ``<path>::<dotted private>``, two-sided so it only shrinks. ``python -m
dev_lab.dev.famtests.siblingprivates <checkout>...`` prints the audit across checkouts (read-only).
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from dataclasses import dataclass
from functools import cache
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.family import is_member
from dev_lab.dev.rules import tracked_files

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

__all__ = [
    'KIT',
    'REMEDY',
    'Borrow',
    'audit',
    'borrows',
    'checkout_owners',
    'family_owners',
    'findings',
    'main',
    'own_packages',
    'public_name',
]

#: The kit's distributions: a distribution that is one, or requires one, is a family member.
KIT: Final = frozenset({'dev-lab', 'lab-commons'})
#: ``<pkg>/__init__.py``: a top-level package is one directory under the python source.
_PACKAGE_DEPTH: Final = 2
REMEDY: Final = (
    "a sibling family package's _private is its owner's internals: ask the owner repo to expose a public API "
    'and file an audit/wall issue there; never import past the underscore (dev_lab.dev.famtests.siblingprivates)'
)


@dataclass(frozen=True)
class Borrow:
    """One reach into a sibling's internals: the line, the owner repo, the dotted private name."""

    line: int
    owner: str
    name: str


def _private(segment: str) -> bool:
    return segment.startswith('_') and not (segment.startswith('__') and segment.endswith('__'))


def _first_private(dotted: str) -> str | None:
    """*dotted* cut after its first private segment, else None."""
    parts = dotted.split('.')
    cut = next((index for index, part in enumerate(parts) if _private(part)), None)
    return None if cut is None else '.'.join(parts[: cut + 1])


def _imports(tree: ast.AST, owners: Mapping[str, str]) -> Iterator[tuple[int, str, str, str]]:
    """``(line, dotted target, bound local name, owner)`` per sibling import; ``''`` binds nothing."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split('.')[0]
                if top in owners:
                    bound = alias.asname or top
                    yield node.lineno, alias.name, bound, owners[top]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            top = node.module.split('.')[0]
            for alias in node.names if top in owners else ():
                target = node.module if alias.name == '*' else f'{node.module}.{alias.name}'
                yield node.lineno, target, '' if alias.name == '*' else alias.asname or alias.name, owners[top]


def _chain(node: ast.Attribute) -> tuple[str, list[str]] | None:
    attrs: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        attrs.insert(0, current.attr)
        current = current.value
    return (current.id, attrs) if isinstance(current, ast.Name) else None


def borrows(source: str, owners: Mapping[str, str]) -> tuple[Borrow, ...]:
    """Every private of a package in *owners* (package -> owner repo) that *source* imports or reads, by line."""
    tree = ast.parse(source)
    found: set[Borrow] = set()
    bound: dict[str, tuple[str, str]] = {}
    for line, target, name, owner in _imports(tree, owners):
        if _first_private(target):
            found.add(Borrow(line, owner, target))
        if name:
            bound[name] = (target if name != target.split('.')[0] else name, owner)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        chain = _chain(node)
        if chain and chain[0] in bound:
            target, owner = bound[chain[0]]
            private = _first_private('.'.join([target, *chain[1]]))
            if private and not _first_private(target):
                found.add(Borrow(node.lineno, owner, private))
    return tuple(sorted(found, key=lambda borrow: (borrow.line, borrow.name)))


def public_name(private: str) -> str:
    """The public spelling an owner would expose for *private*: each private segment's underscores dropped."""
    return '.'.join(part.lstrip('_') if _private(part) else part for part in private.split('.'))


def _norm(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


@cache
def family_owners() -> dict[str, str]:
    """Top-level package -> owner distribution, for every installed family member (the kit or requiring it)."""
    tops = metadata.packages_distributions()
    owners: dict[str, str] = {}
    for dist in metadata.distributions():
        name = _norm(dist.metadata['Name'])
        needs = {_norm(re.split(r'[\s\[<>=!~;@(]', req, maxsplit=1)[0]) for req in dist.requires or ()}
        if name in KIT or needs & KIT:
            packages = [top for top, dists in tops.items() if name in {_norm(d) for d in dists}]
            for top in packages or [name.replace('-', '_')]:  # an editable install maps no top-level package
                owners[top] = name
    return owners


@cache
def own_packages(root: Path) -> frozenset[str]:
    """The top-level packages *root* ships: tracked ``<source>/<pkg>/__init__.py``, source per its manifest."""
    manifest = root / 'pyproject.toml'
    data = tomllib.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    source = data.get('tool', {}).get('maturin', {}).get('python-source') or ('src' if (root / 'src').is_dir() else '')
    prefix = f'{source.strip("/")}/' if source else ''
    return frozenset(
        parts[0]
        for name in tracked_files(root)
        if name.startswith(prefix)
        and len(parts := name[len(prefix) :].split('/')) == _PACKAGE_DEPTH
        and parts[1] == '__init__.py'
    )


def checkout_owners(checkouts: Mapping[str, Path]) -> dict[str, str]:
    """Top-level package -> repo name, for every checkout in *checkouts* (name -> root) that is a member."""
    return {package: name for name, root in checkouts.items() if is_member(root) for package in own_packages(root)}


def _python(root: Path) -> list[str]:
    return sorted(name for name in tracked_files(root) if name.endswith('.py'))


def findings(root: Path, source: str) -> dict[str, str]:
    """The treechecks reading: ``::<private>`` -> its lines and owner, for one source of the checkout at *root*."""
    own = own_packages(root)
    owners = {package: owner for package, owner in family_owners().items() if package not in own}
    if not any(package in source for package in owners):
        return {}
    lines: dict[tuple[str, str], list[int]] = {}
    for borrow in borrows(source, owners):
        lines.setdefault((borrow.name, borrow.owner), []).append(borrow.line)
    return {
        f'::{name}': f'{", ".join(f"line {line}" for line in at)}: private {name} of {owner}'
        for (name, owner), at in sorted(lines.items())
    }


def audit(checkouts: Mapping[str, Path]) -> list[str]:
    """One line per borrow across *checkouts* (name -> root), the owner and the public name it should expose."""
    owners = checkout_owners(checkouts)
    out: list[str] = []
    for repo, root in sorted(checkouts.items()):
        siblings = {package: owner for package, owner in owners.items() if owner != repo}
        for name in _python(root):
            source = (root / name).read_text(encoding='utf-8', errors='replace')
            if not any(package in source for package in siblings):
                continue
            try:
                found = borrows(source, siblings)
            except SyntaxError:
                continue
            out += [
                f'{repo}:{name}:{b.line} imports {b.name} -- proposed owner: {b.owner} (expose {public_name(b.name)})'
                for b in found
            ]
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """Print the audit over the checkout roots in *argv* (each named by its directory); 1 when any borrow."""
    roots = {Path(arg).resolve().name: Path(arg).resolve() for arg in (sys.argv[1:] if argv is None else argv)}
    lines = audit({name: root for name, root in roots.items() if (root / '.git').exists()})
    for line in lines:
        emit(line)
    return 1 if lines else 0


if __name__ == '__main__':
    raise SystemExit(main())
