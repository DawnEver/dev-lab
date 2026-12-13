"""CARGO-FMT at the hooks (user ruling D218): the forge's ``cargo fmt --check`` on the files a commit or push changes.

The forge's cargo part (:mod:`dev_lab.dev.cargostep`) runs ``cargo fmt --all -- --check`` per workspace; a red it
gives that a local hook could have caught is a hook gap. So the base hook table runs this module at pre-commit (the
staged ``.rs`` files) and at pre-push (the pushed range's ``.rs`` files): each file is grouped under its Cargo tree --
the nearest ancestor ``Cargo.toml`` holding ``[workspace]``, else the nearest package -- and ``rustfmt --check`` runs
from that tree (so its ``rust-toolchain.toml`` picks the toolchain) with the tree's edition. A file in no Cargo tree,
or deleted, is not judged.

THE STYLE IS PINNED (RUSTFMT-STYLE-PINNED): the tree's ``rustfmt.toml`` (or ``.rustfmt.toml``, at the tree or an
ancestor below the repo root) must carry ``style_edition``, so a toolchain bump never re-flows the tree; without one
the check refuses, naming the file and the line to add.

Exit: ``0`` clean, ``1`` refused (printed with its door).
"""

from __future__ import annotations

import shutil
import sys
import tomllib
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

__all__ = ['RULE_ID', 'STYLE_RULE_ID', 'check', 'main']

RULE_ID: Final = 'CARGO-FMT'
STYLE_RULE_ID: Final = 'RUSTFMT-STYLE-PINNED'
_CONFIG_NAMES: Final = ('rustfmt.toml', '.rustfmt.toml')
_DEFAULT_EDITION: Final = '2015'  # cargo's own default when a manifest names none


def _table(path: Path) -> dict[str, object]:
    try:
        return tomllib.loads(path.read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return {}


def _tree(root: Path, file: Path) -> Path | None:
    """The Cargo tree of *file*: the nearest ``[workspace]`` manifest's directory, else the nearest package's."""
    package: Path | None = None
    here = file.parent
    while here == root or root in here.parents:
        manifest = here / 'Cargo.toml'
        if manifest.is_file():
            table = _table(manifest)
            if 'workspace' in table:
                return here
            if package is None and 'package' in table:
                package = here
        if here == root:
            break
        here = here.parent
    return package


def _edition(tree: Path) -> str:
    table = _table(tree / 'Cargo.toml')
    workspace = table.get('workspace')
    for holder in (workspace.get('package') if isinstance(workspace, dict) else None, table.get('package')):
        if isinstance(holder, dict) and isinstance(edition := holder.get('edition'), str):
            return edition
    return _DEFAULT_EDITION


def _config(root: Path, tree: Path) -> Path | None:
    """The rustfmt config rustfmt would read for *tree*: the nearest ``rustfmt.toml`` at or above it, within *root*."""
    here = tree
    while here == root or root in here.parents:
        for name in _CONFIG_NAMES:
            if (here / name).is_file():
                return here / name
        if here == root:
            return None
        here = here.parent
    return None


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _judge(root: Path, tree: Path, files: list[Path]) -> bool:
    """Whether *files* of *tree* pass; a refusal is printed with its cause and door."""
    edition = _edition(tree)
    config = _config(root, tree)
    if config is None or 'style_edition' not in _table(config):
        where = _relative(root, config) if config else _relative(root, tree / 'rustfmt.toml')
        emit(
            f'{STYLE_RULE_ID}: the Cargo tree {_relative(root, tree) or "."} has no pinned rustfmt style '
            f'({where} carries no `style_edition`), so a toolchain bump would re-flow it.\n'
            f'Door: add to {where}: style_edition = "{edition}"'
        )
        return False
    rustfmt = shutil.which('rustfmt')
    if rustfmt is None:
        emit(
            f'{RULE_ID}: rustfmt is not on PATH, so the .rs files cannot be judged.\nDoor: rustup component add rustfmt'
        )
        return False
    argv = [rustfmt, '--check', '--edition', edition, '--config-path', str(config), *map(str, files)]
    done = _door.run(argv, cwd=tree, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False)
    if done.returncode == 0:
        return True
    manifest = _relative(root, tree / 'Cargo.toml')
    emit(
        f'{done.stdout}{done.stderr}{RULE_ID}: {len(files)} .rs file(s) of {manifest} are not rustfmt-clean '
        f'(the forge cargo part runs cargo fmt --check).\nDoor: cargo fmt --manifest-path {manifest}'
    )
    return False


def check(root: Path, paths: list[str]) -> int:
    """Judge the ``.rs`` files among *paths* (relative to *root*), grouped by Cargo tree; ``0`` clean, ``1`` refused."""
    top = root.resolve()
    trees: dict[Path, list[Path]] = {}
    for path in paths:
        file = (top / path).resolve()
        if file.suffix == '.rs' and file.is_file() and (tree := _tree(top, file)) is not None:
            trees.setdefault(tree, []).append(file)
    passed = [_judge(top, tree, files) for tree, files in sorted(trees.items())]
    return 0 if all(passed) else 1


def main(argv: list[str] | None = None) -> int:
    """Judge the paths given (a hook's selected paths) from the working directory."""
    return check(Path.cwd(), list(sys.argv[1:] if argv is None else argv))


if __name__ == '__main__':
    raise SystemExit(main())
