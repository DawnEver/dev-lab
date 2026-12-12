"""THE KERNEL REGISTRY OF AN ADOPTING REPO (B66 P2, D35; the verb is PROPOSED, D267).

Rust computes: the ``#[kernel(...)]`` grammar, the claim walk and every hash belong to the ``kernel_scan`` crate of
dev-lab's ``rust/`` workspace. This module only orchestrates: it reads the repo's declaration and runs the
``kernel-scan`` binary through the boxed cargo door (:mod:`dev_lab.dev.cargobox`, ``cargo run``), which builds it
when stale. An adopting repo declares its Lean root once, in its own ``pyproject.toml``::

    [tool.dev_lab.kernels]
    lean_root = "<Root>"                     # the Lean namespace every theorem name derives from
    out = "output/kernels/registry.toml"    # optional, repo-relative; this is the default

The door::

    python -m dev_lab.dev.kernels scan [--repo <path>]

Exit 0 with the scanner's count, 1 when the declaration is missing or malformed (the refusal names the lines to
add) or the scanner refuses (its refusals pass through verbatim), 2 on a usage error.
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.family import declared_table

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ['DEFAULT_OUT', 'Declaration', 'KernelsUndeclared', 'declared', 'main', 'scan_argv']

DEFAULT_OUT: Final = 'output/kernels/registry.toml'
_USAGE: Final = 'usage: python -m dev_lab.dev.kernels scan [--repo <path>]'
#: dev-lab's own checkout: the ``rust/`` workspace holding the ``kernel_scan`` crate sits at its root.
DEV_LAB: Final = Path(__file__).resolve().parents[3]
_DOOR_LINES: Final = f'[tool.dev_lab.kernels]\nlean_root = "<Root>"\nout = "{DEFAULT_OUT}"  # optional'


class KernelsUndeclared(LookupError):
    """The repo declares no usable ``[tool.dev_lab.kernels]`` table; the message names the lines to add."""


@dataclass(frozen=True)
class Declaration:
    """One repo's kernel declaration: its root, its Lean root namespace and the registry file it writes."""

    repo: Path
    lean_root: str
    out: Path


def declared(repo: Path) -> Declaration:
    """The ``[tool.dev_lab.kernels]`` declaration of *repo*'s ``pyproject.toml``; :class:`KernelsUndeclared` if none."""
    manifest = repo / 'pyproject.toml'
    if not manifest.is_file():
        msg = f'no pyproject.toml at {repo}. Door: run it at an adopting repo root, or pass --repo <path>'
        raise KernelsUndeclared(msg)
    try:
        data = tomllib.loads(manifest.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError as bad:
        msg = f'{manifest} is not valid TOML ({bad}). Door: fix it, then declare\n{_DOOR_LINES}'
        raise KernelsUndeclared(msg) from bad
    table = declared_table(data, 'kernels')
    if table is None:
        msg = f'{manifest} declares no Lean root for its kernels. Door: add to it\n{_DOOR_LINES}'
        raise KernelsUndeclared(msg)
    root = table.get('lean_root') if isinstance(table, dict) else None
    out = table.get('out', DEFAULT_OUT) if isinstance(table, dict) else None
    if not isinstance(root, str) or not root.strip() or not isinstance(out, str) or not out.strip():
        msg = (
            f'{manifest} [tool.dev_lab.kernels] is malformed: lean_root must be a non-empty string and out, when '
            f'given, a non-empty repo-relative path. Door: declare it as\n{_DOOR_LINES}'
        )
        raise KernelsUndeclared(msg)
    target = (repo / out).resolve()
    if Path(out).is_absolute() or not target.is_relative_to(repo.resolve()):
        msg = (
            f'{manifest} [tool.dev_lab.kernels] out = "{out}" writes outside the repo ({target}). Door: give a '
            f'repo-relative path under {repo}, e.g. out = "{DEFAULT_OUT}"'
        )
        raise KernelsUndeclared(msg)
    return Declaration(repo=repo, lean_root=root.strip(), out=target)


def scan_argv(declaration: Declaration) -> list[str]:
    """The cargobox argv running ``kernel-scan`` on *declaration* (cargo builds it first when stale)."""
    manifest = DEV_LAB / 'rust' / 'Cargo.toml'
    return [
        sys.executable, '-m', 'dev_lab.dev.cargobox', '--',
        'cargo', 'run', '--quiet', '--manifest-path', str(manifest), '-p', 'kernel_scan', '--bin', 'kernel-scan',
        '--',
        '--repo', str(declaration.repo), '--lean-root', declaration.lean_root, '--out', str(declaration.out),
    ]  # fmt: skip


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """``scan [--repo <path>]``: the repo's kernel registry written by ``kernel-scan``, or a refusal naming its door."""
    words = list(sys.argv[1:] if argv is None else argv)
    match words:
        case ['scan']:
            repo = cwd or Path.cwd()
        case ['scan', '--repo', path]:
            repo = Path(path)
        case _:
            emit(_USAGE, err=True)
            return 2
    repo = repo.resolve()
    try:
        declaration = declared(repo)
    except KernelsUndeclared as missing:
        emit(f'[kernels] {missing}', err=True)
        return 1
    if not (DEV_LAB / 'rust' / 'Cargo.toml').is_file():
        emit(
            f'[kernels] UNSUPPORTED: this dev-lab install carries no rust/ workspace at {DEV_LAB} (kernel-scan is '
            f'built from source). Door: run it from a dev-lab checkout',
            err=True,
        )
        return 1
    return _door.run(scan_argv(declaration), cwd=DEV_LAB, check=False).returncode


if __name__ == '__main__':
    sys.exit(main())
