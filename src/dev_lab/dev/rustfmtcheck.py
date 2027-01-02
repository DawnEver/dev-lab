"""CARGO-FMT at the hooks (user ruling D218): the forge's ``cargo fmt --check`` on the files a commit or push changes.

The forge's cargo part (:mod:`dev_lab.dev.cargostep`) runs ``cargo fmt --all -- --check`` per workspace; a red it
gives that a local hook could have caught is a hook gap. So the base hook table runs this module at pre-commit (the
staged ``.rs`` files) and at pre-push (the pushed range's ``.rs`` files): each file is grouped under its Cargo tree --
the nearest ancestor ``Cargo.toml`` holding ``[workspace]``, else the nearest package -- and ``rustfmt --check`` runs
from that tree (so its ``rust-toolchain.toml`` picks the toolchain) with the tree's edition. A file in no Cargo tree,
or deleted, is not judged.

THE DOOR FORMATS WHAT THE CHECK JUDGES: ``python -m dev_lab.dev.rustfmtcheck --write <tree>/Cargo.toml`` runs
``rustfmt`` under the same edition over every ``.rs`` file of that tree (tracked or untracked, never ignored), so a
formatted tree passes the check by construction. Neither the check nor the door hands rustfmt more files than one
command line holds (:func:`batches`, under :data:`COMMAND_LINE_BUDGET`): ``cargo fmt`` hands every target of the
workspace to one rustfmt, which a large workspace overflows on Windows (os error 206), so it is no door.

THE STYLE IS THE EDITION PLUS THE PINNED TOOLCHAIN (user ruling D219): the tree's ``rust-toolchain.toml`` (at the
tree or an ancestor within the repo) must pin an exact channel (``1.100.0``, ``nightly-2026-01-01``), so a toolchain
bump never re-flows the tree unasked. A ``rustfmt.toml`` is optional; when present, its ``style_edition`` and
``edition`` must equal the Cargo edition. Either disagreement refuses, naming the file and the value to write.

Exit: ``0`` clean, ``1`` refused (printed with its door).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

__all__ = ['COMMAND_LINE_BUDGET', 'RULE_ID', 'batches', 'check', 'check_all', 'main', 'write']

RULE_ID: Final = 'CARGO-FMT'
_CONFIG_NAMES: Final = ('rustfmt.toml', '.rustfmt.toml')
_TOOLCHAIN_NAMES: Final = ('rust-toolchain.toml', 'rust-toolchain')
#: An exact channel: a full release version, or a dated nightly/beta -- never ``stable`` or a ``1.x`` minor.
_EXACT_CHANNEL: Final = re.compile(r'\d+\.\d+\.\d+|(?:nightly|beta)-\d{4}-\d{2}-\d{2}')
_DEFAULT_EDITION: Final = '2015'  # cargo's own default when a manifest names none
#: The longest command line one rustfmt call may take: Windows' CreateProcess caps it at 32767 characters, less a
#: margin for the rustup proxy re-spelling the binary path when it forwards the arguments.
COMMAND_LINE_BUDGET: Final = 32_000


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


def batches(head: list[str], files: list[str], budget: int = COMMAND_LINE_BUDGET) -> list[list[str]]:
    """The argvs ``head + <files>`` that hand over every one of *files* once, each command line within *budget*.

    The length is the one :func:`subprocess.list2cmdline` spells (what Windows passes); a file too long to share a
    command line still gets one of its own.
    """
    lines: list[list[str]] = []
    base = len(subprocess.list2cmdline(head))
    argv, used = list(head), base
    for file in files:
        cost = 1 + len(subprocess.list2cmdline([file]))
        if used + cost > budget and len(argv) > len(head):
            lines.append(argv)
            argv, used = list(head), base
        argv.append(file)
        used += cost
    if len(argv) > len(head):
        lines.append(argv)
    return lines


def _rustfmt(root: Path, tree: Path, files: list[Path], *flags: str) -> tuple[str, int] | None:
    """Run rustfmt *flags* over *files* of *tree* in :func:`batches`: ``(output of the failed calls, failures)``.

    ``None`` when the tree's style is unpinned or rustfmt is missing; the refusal is printed with its door.
    """
    edition = _edition(tree)
    if refusal := _style_refusal(root, tree, edition):
        emit(refusal)
        return None
    rustfmt = shutil.which('rustfmt')
    if rustfmt is None:
        emit(
            f'{RULE_ID}: rustfmt is not on PATH, so the .rs files cannot be judged.\nDoor: rustup component add rustfmt'
        )
        return None
    head = [rustfmt, *flags, '--edition', edition]  # rustfmt finds its own rustfmt.toml
    said, failed = '', 0
    for argv in batches(head, [file.relative_to(tree).as_posix() for file in files]):
        done: subprocess.CompletedProcess[str] = _door.run(
            argv, cwd=tree, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False
        )
        if done.returncode != 0:
            said, failed = f'{said}{done.stdout}{done.stderr}', failed + 1
    return said, failed


def _judge(root: Path, tree: Path, files: list[Path]) -> bool:
    """Whether *files* of *tree* pass; a refusal is printed with its cause and door."""
    ran = _rustfmt(root, tree, files, '--check')
    if ran is None:
        return False
    said, failed = ran
    if not failed:
        return True
    manifest = _relative(root, tree / 'Cargo.toml')
    emit(
        f'{said}{RULE_ID}: {len(files)} .rs file(s) of {manifest} are not rustfmt-clean (the forge cargo part runs '
        f'cargo fmt --check).\nDoor: python -m dev_lab.dev.rustfmtcheck --write {manifest}'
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


def _tree_files(root: Path, tree: Path) -> list[Path] | None:
    """Every ``.rs`` file of *tree* -- tracked or untracked, never ignored -- outside any Cargo tree nested in it.

    ``None`` when git cannot list them; the refusal is printed with its door.
    """
    listed: subprocess.CompletedProcess[str] = _door.run(
        ['git', '-c', 'core.quotepath=off', 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--',
         tree.relative_to(root).as_posix()],
        cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False,
    )  # fmt: skip
    if listed.returncode != 0:
        emit(
            f'{listed.stderr}{RULE_ID}: git cannot list the .rs files of {_relative(root, tree)}.\n'
            'Door: run python -m dev_lab.dev.rustfmtcheck --write <Cargo.toml> from the root of its git checkout'
        )
        return None
    owner: dict[Path, Path | None] = {}  # directory -> its Cargo tree, walked once per directory
    files: list[Path] = []
    for name in sorted(set(filter(None, listed.stdout.split('\0')))):
        file = root / name
        if file.suffix != '.rs' or not file.is_file():
            continue
        if file.parent not in owner:
            owner[file.parent] = _tree(root, file)
        if owner[file.parent] == tree:
            files.append(file)
    return files


def check_all(root: Path) -> int:
    """Judge every ``.rs`` file git lists in the checkout at *root*, and say how many; ``0`` clean, ``1`` refused.

    What a person who names no file means. It judged nothing and ended clean in silence (2027-01-02: two misformatted
    files went on to the forge).
    """
    listed: subprocess.CompletedProcess[str] = _door.run(
        ['git', '-c', 'core.quotepath=off', 'ls-files', '-z', '--cached', '--others', '--exclude-standard',
         '--', '*.rs'],
        cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False,
    )  # fmt: skip
    if listed.returncode != 0:
        emit(
            f'{listed.stderr}{RULE_ID}: git cannot list the .rs files of {root}, so none was judged.\n'
            'Door: run it from a git checkout, or name the files: python -m dev_lab.dev.rustfmtcheck <file.rs> ...'
        )
        return 1
    files = sorted(set(filter(None, listed.stdout.split('\0'))))
    code = check(root, files)
    if not code:
        emit(f'{RULE_ID}: {len(files)} .rs file(s) judged, clean')
    return code


def write(root: Path, manifest: str) -> int:
    """Format every ``.rs`` file of the Cargo tree *manifest* heads, as the check judges it; ``0`` done, ``1`` not."""
    top = root.resolve()
    tree = (top / manifest).resolve().parent
    if _tree(top, tree / 'Cargo.toml') != tree:
        emit(
            f'{RULE_ID}: {manifest} heads no Cargo tree (a [workspace] manifest, or a package in none).\n'
            f'Door: python -m dev_lab.dev.rustfmtcheck --write <the Cargo.toml the refusal named>'
        )
        return 1
    files = _tree_files(top, tree)
    ran = None if files is None else _rustfmt(top, tree, files)
    if ran is None:
        return 1
    said, failed = ran
    if failed:
        emit(f'{said}{RULE_ID}: rustfmt could not format every .rs file of {manifest} (its errors are above).')
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """Judge the paths given (a hook's selected paths), none: the whole checkout; ``--write <Cargo.toml>``: its tree."""
    args = list(sys.argv[1:] if argv is None else argv)
    match args:
        case ['--write', manifest]:
            return write(Path.cwd(), manifest)
        case ['--write', *_]:
            emit(
                f'{RULE_ID}: --write takes one Cargo.toml.\n'
                'Door: python -m dev_lab.dev.rustfmtcheck --write <Cargo.toml>'
            )
            return 1
        case []:
            return check_all(Path.cwd())
        case _:
            return check(Path.cwd(), args)


if __name__ == '__main__':
    raise SystemExit(main())

# ORIGINAL: written for this family (user rulings D218, D219).
__provenance__ = ('original',)
