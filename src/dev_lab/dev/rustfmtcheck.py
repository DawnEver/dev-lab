"""CARGO-FMT at the hooks (user ruling D218): the forge's ``cargo fmt --check`` on the files a commit or push changes.

The forge's cargo part (:mod:`dev_lab.dev.cargostep`) runs ``cargo fmt --all -- --check`` per workspace; a red it
gives that a local hook could have caught is a hook gap. So the base hook table runs this module at pre-commit (the
staged ``.rs`` files) and at pre-push (the pushed range's ``.rs`` files): each file is grouped under its Cargo tree --
the nearest ancestor ``Cargo.toml`` holding ``[workspace]``, else the nearest package -- and ``rustfmt --check`` runs
from that tree (so its ``rust-toolchain.toml`` picks the toolchain) with the tree's edition. A file in no Cargo tree,
or deleted, is not judged.

THE STYLE IS THE EDITION PLUS THE PINNED TOOLCHAIN (user ruling D219): the tree's ``rust-toolchain.toml`` (at the
tree or an ancestor within the repo) must pin an exact channel (``1.100.0``, ``nightly-2026-01-01``), so a toolchain
bump never re-flows the tree unasked. A ``rustfmt.toml`` is optional; when present, its ``style_edition`` and
``edition`` must equal the Cargo edition. Either disagreement refuses, naming the file and the value to write.

Exit: ``0`` clean, ``1`` refused (printed with its door).
"""

from __future__ import annotations

import re
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

__all__ = ['RULE_ID', 'check', 'main']

RULE_ID: Final = 'CARGO-FMT'
_CONFIG_NAMES: Final = ('rustfmt.toml', '.rustfmt.toml')
_TOOLCHAIN_NAMES: Final = ('rust-toolchain.toml', 'rust-toolchain')
#: An exact channel: a full release version, or a dated nightly/beta -- never ``stable`` or a ``1.x`` minor.
_EXACT_CHANNEL: Final = re.compile(r'\d+\.\d+\.\d+|(?:nightly|beta)-\d{4}-\d{2}-\d{2}')
_DEFAULT_EDITION: Final = '2015'  # cargo's own default when a manifest names none


def _at(table: dict[str, Any], *keys: str) -> object:
    """The value at the dotted *keys* of a parsed TOML *table*; ``None`` when a step is absent or no table."""
    here: Any = table
    for key in keys:
        if not isinstance(here, dict):
            return None
        here = cast(dict[str, Any], here).get(key)
    return here


def _table(path: Path) -> dict[str, Any]:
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
    for edition in (_at(table, 'workspace', 'package', 'edition'), _at(table, 'package', 'edition')):
        if isinstance(edition, str):
            return edition
    return _DEFAULT_EDITION


def _nearest(root: Path, tree: Path, names: tuple[str, ...]) -> Path | None:
    """The first of *names* at *tree* or an ancestor within *root* -- where cargo and rustfmt look for it."""
    here = tree
    while here == root or root in here.parents:
        for name in names:
            if (here / name).is_file():
                return here / name
        if here == root:
            return None
        here = here.parent
    return None


def _channel(toolchain: Path) -> str | None:
    """The channel *toolchain* names: ``[toolchain] channel``, or a legacy ``rust-toolchain`` file's one line."""
    try:
        text = toolchain.read_text(encoding='utf-8')
    except OSError:
        return None
    try:
        channel = _at(tomllib.loads(text), 'toolchain', 'channel')
    except tomllib.TOMLDecodeError:
        return text.strip() or None
    return channel if isinstance(channel, str) else None


def _style_refusal(root: Path, tree: Path, edition: str) -> str | None:
    """Why *tree*'s formatting is not pinned by its edition and toolchain (D219), with the door; ``None`` when it is."""
    toolchain = _nearest(root, tree, _TOOLCHAIN_NAMES)
    channel = _channel(toolchain) if toolchain else None
    if channel is None or not _EXACT_CHANNEL.fullmatch(channel):
        where = _relative(root, toolchain or tree / 'rust-toolchain.toml')
        return (
            f'{RULE_ID}: {where} pins no exact toolchain channel (found {channel!r}), so a toolchain bump would '
            f're-flow the tree.\nDoor: set [toolchain] channel = "<exact version, e.g. 1.100.0>" in {where}'
        )
    config = _nearest(root, tree, _CONFIG_NAMES)
    table = _table(config) if config else {}
    for key in ('style_edition', 'edition'):
        if key in table and table[key] != edition:
            where = _relative(root, config) if config else ''
            return (
                f'{RULE_ID}: {where} sets {key} = {table[key]!r}, but the Cargo edition of '
                f'{_relative(root, tree / "Cargo.toml")} is "{edition}".\nDoor: set {key} = "{edition}" in {where} '
                f'(or remove it: the edition is the style)'
            )
    return None


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _judge(root: Path, tree: Path, files: list[Path]) -> bool:
    """Whether *files* of *tree* pass; a refusal is printed with its cause and door."""
    edition = _edition(tree)
    if refusal := _style_refusal(root, tree, edition):
        emit(refusal)
        return False
    rustfmt = shutil.which('rustfmt')
    if rustfmt is None:
        emit(
            f'{RULE_ID}: rustfmt is not on PATH, so the .rs files cannot be judged.\nDoor: rustup component add rustfmt'
        )
        return False
    argv = [rustfmt, '--check', '--edition', edition, *map(str, files)]  # rustfmt finds its own rustfmt.toml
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

# ORIGINAL: written for this family (user rulings D218, D219).
__provenance__ = ('original',)
