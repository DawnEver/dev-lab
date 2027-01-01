"""THE TYPES OF A CHANGE: pyright over the Python files a change touches, judged on the lines it wrote.

A targeted ``verify`` ran TYPES-RATCHET over the whole tree on three platforms: minutes and gigabytes for a verdict
about everybody's debt (ruling D653, v1; measured 2027-01-01 on a small host: 25 minutes before the first of seven named
tests). This asks what the change alone can answer: no type error on a line it added or rewrote, on the running
platform. Errors elsewhere in the same files are counted and never refused; the whole tree's count stays the full
run's (:mod:`dev_lab.dev.typecheck`).

``python -m dev_lab.dev.typechanged <base>``: the change is the working tree against where it left *base*. Exit codes
follow :func:`dev_lab.dev.reports.read_types`: 0 clean, 1 refused, 2 the checker failed.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Final, cast

from lab_commons.log import emit

from dev_lab.dev import typecheck
from dev_lab.dev.changeselect import work_since
from dev_lab.dev.checkout import git_out

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['check', 'main', 'on_lines', 'written_lines']

_HUNK: Final = re.compile(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', re.MULTILINE)


def written_lines(root: Path, base: str, path: str) -> range | frozenset[int]:
    """The lines of *path* the working tree holds and *base* does not: every line of a file git has no diff for."""
    told = git_out(root, 'diff', '-U0', '--no-color', '--no-ext-diff', base, '--', path)
    if not told:
        return range(1, sys.maxsize)
    found: set[int] = set()
    for start, count in _HUNK.findall(told):
        found.update(range(int(start), int(start) + int(count or 1)))
    return frozenset(found)


def on_lines(
    report: Mapping[str, object], root: Path, lines: Mapping[str, range | frozenset[int]]
) -> tuple[list[str], int]:
    """``(each error on a line of *lines*, as path:line: message, the errors elsewhere)`` of pyright's *report*."""
    refused: list[str] = []
    elsewhere = 0
    for item in cast('list[dict[str, Any]]', report.get('generalDiagnostics') or []):
        if item.get('severity') != 'error':
            continue
        rel = Path(str(item['file'])).resolve().relative_to(root.resolve()).as_posix()
        line = int(item['range']['start']['line']) + 1
        if line in lines.get(rel, ()):
            refused.append(f'{rel}:{line}: {str(item["message"]).splitlines()[0]}')
        else:
            elsewhere += 1
    return refused, elsewhere


def check(root: Path, base: str, *, handle: IO[str]) -> int:
    """Judge the working tree of *root* against *base*; what is said goes to *handle*."""
    base = (git_out(root, 'merge-base', base, 'HEAD') or base).strip()  # what the base got meanwhile is no change here
    files = [path for path in work_since(root, base) if path.endswith(('.py', '.pyi')) and (root / path).is_file()]
    if not files:
        handle.write('types of the change: it touches no Python file\n')
        return typecheck.CLEAN
    pyright = typecheck.command()
    if pyright is None:
        handle.write(f'pyright is not installed in {sys.prefix}: {typecheck.INSTALL_DOOR}\n')
        return typecheck.ERRORED
    try:
        report = typecheck.measure(root, pyright, typecheck.platform_key(), paths=files)
    except (typecheck.PyrightCrashedError, ValueError, TypeError) as exc:
        handle.write(f'{exc}\n')
        return typecheck.ERRORED
    refused, elsewhere = on_lines(report, root, {path: written_lines(root, base, path) for path in files})
    handle.write(''.join(f'{line}\n' for line in refused))
    handle.write(
        f'types of the change ({typecheck.platform_key()}): {len(refused)} error(s) on the lines it wrote in '
        f'{len(files)} file(s), {elsewhere} elsewhere in them (the full run judges those)\n'
    )
    if refused:
        handle.write(f'door: fix each line above; {typecheck.DETAILS}\n')
    return typecheck.FOUND if refused else typecheck.CLEAN


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.typechanged <base>``."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.typechanged', description='The types of a change.')
    parser.add_argument('base', help='the commit the change is measured against')
    parsed = parser.parse_args(argv)
    try:
        return check(Path.cwd(), parsed.base, handle=sys.stdout)
    except ValueError as why:  # git could not list the change
        emit(f'types of the change: {why}', err=True)
        return typecheck.ERRORED


if __name__ == '__main__':
    raise SystemExit(main())


# ORIGINAL: 2027-01-01, a targeted verify judges the types of its change (ruling D653)
__provenance__ = ('original',)
