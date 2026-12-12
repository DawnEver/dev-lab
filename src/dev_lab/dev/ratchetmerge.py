"""RATCHET-MERGES-BY-MINIMUM: a conflict confined to the TYPES-RATCHET record resolves to the per-owner minimum.

THE DEFECT. The record (``[tool.dev_lab.typecheck.errors]`` in ``pyproject.toml``, :mod:`dev_lab.dev.typecheck`)
is one line per platform, so every two lanes that lower it conflict on that line, and the resolution is always
mechanical: per owner, the lower count (the ratchet only ever falls), then the ratchet re-measures.

THE MECHANISM IS A GIT MERGE DRIVER, so every merge path -- ``git merge``, ``forge sync``, rebase, cherry-pick and
the forge's ``git merge-tree`` recomputation (:mod:`dev_lab.dev.mergeresolution`) -- meets it alike:
``.gitattributes`` names it for ``pyproject.toml`` (:data:`ATTRIBUTE_LINE`, a family base row) and
:mod:`dev_lab.dev.hook_install` registers ``merge.ratchet-min.driver`` in the repository's config. The driver runs
git's own three-way text merge (``git merge-file``) and then resolves ONLY the conflict hunks whose every line on
both sides is a platform record under ``[tool.dev_lab.typecheck.errors]``; any other hunk stays a conflict for a
person, exactly as without the driver. A clone that never installed it (or a forge UI) knows no such driver and
falls back to git's built-in merge: nothing breaks, the line just conflicts as before.

THE RESOLUTION: per platform, per owner, the minimum of the counts both sides hold; a count only one side holds
stays as it is (a new owner, or one the other side dropped at zero -- the next measure settles it).
"""

from __future__ import annotations

import re
import shutil
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ['ATTRIBUTE_LINE', 'DRIVER', 'TABLE_HEADER', 'driver_command', 'main', 'resolve']

#: The merge driver's name in ``.gitattributes`` and in ``merge.<name>.driver``.
DRIVER: Final = 'ratchet-min'
#: The ``.gitattributes`` line that routes the record's file through the driver.
ATTRIBUTE_LINE: Final = f'pyproject.toml merge={DRIVER}'
#: The table whose platform records the driver may resolve.
TABLE_HEADER: Final = '[tool.dev_lab.typecheck.errors]'

_RECORD: Final = re.compile(r'^\s*[A-Za-z_][\w-]*\s*=\s*\{[^{}]*\}\s*$')
_HEADER: Final = re.compile(r'^\s*\[')
_THEIRS: Final = 2


def driver_command(script: Path) -> str:
    """The ``merge.ratchet-min.driver`` value: *script* (an interpreter-finding shim) on git's three files."""
    return f"'{script.as_posix()}' %O %A %B"


def _records(lines: Sequence[str]) -> dict[str, dict[str, int]] | None:
    """Each line parsed as ``platform = {owner = count}``; None when any line is not such a record."""
    out: dict[str, dict[str, int]] = {}
    for line in lines:
        if not _RECORD.match(line):
            return None
        try:
            parsed = tomllib.loads(line)
        except tomllib.TOMLDecodeError:
            return None
        ((platform, counts),) = parsed.items()
        if not all(isinstance(c, int) and not isinstance(c, bool) for c in counts.values()):
            return None
        out[platform] = {str(owner): int(count) for owner, count in counts.items()}
    return out


def _minimum(ours: dict[str, dict[str, int]], theirs: dict[str, dict[str, int]]) -> list[str]:
    merged: list[str] = []
    for platform in [*ours, *(p for p in theirs if p not in ours)]:
        a, b = ours.get(platform, {}), theirs.get(platform, {})
        owners = [*a, *(o for o in b if o not in a)]
        counts = {o: min(a[o], b[o]) if o in a and o in b else a.get(o, b.get(o, 0)) for o in owners}
        merged.append(f'{platform} = {{{", ".join(f"{o} = {c}" for o, c in counts.items())}}}\n')
    return merged


def resolve(text: str) -> str | None:
    """*text* with every ratchet-record conflict hunk resolved by minimum; None while any other hunk remains."""
    done, clean = _resolve(text)
    return done if clean else None


def _resolve(text: str) -> tuple[str, bool]:
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    header = ''
    clean = True
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.startswith('<<<<<<<'):
            if _HEADER.match(line):
                header = line.strip()
            out.append(line)
            i += 1
            continue
        sides: list[list[str]] = [[], [], []]
        part, j = 0, i + 1
        while j < len(lines) and not lines[j].startswith('>>>>>>>'):
            if lines[j].startswith('|||||||'):
                part = 1
            elif lines[j].startswith('=======') and part != _THEIRS:
                part = _THEIRS
            else:
                sides[part].append(lines[j])
            j += 1
        hunk = lines[i : j + 1]
        ours, theirs = _records(sides[0]), _records(sides[2])
        if header == TABLE_HEADER and ours is not None and theirs is not None:
            out.extend(_minimum(ours, theirs))
        else:
            out.extend(hunk)
            clean = False
        i = j + 1
    return ''.join(out), clean


def main(argv: Sequence[str] | None = None) -> int:
    """Git's driver call ``%O %A %B``: merge into %A; 0 when clean, 1 while a conflict stays for a person."""
    base, ours, theirs = (Path(p) for p in (sys.argv[1:] if argv is None else argv))
    git = shutil.which('git') or 'git'
    _door.run(
        [git, 'merge-file', '-L', 'ours', '-L', 'base', '-L', 'theirs', str(ours), str(base), str(theirs)],
        check=False,
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    text, clean = _resolve(ours.read_text(encoding='utf-8'))
    ours.write_text(text, encoding='utf-8', newline='')
    return 0 if clean else 1


if __name__ == '__main__':
    raise SystemExit(main())
