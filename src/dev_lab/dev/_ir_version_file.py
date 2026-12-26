"""THE IR VERSION FILE: ``[tool.dev_lab.ir_schema] version_file``, the one line a landing stamps (D220, D221).

The version is no declaration a branch edits: it is DERIVED at landing (:func:`dev_lab.dev.irstamp.stamp`) and
written into the merge commit as this file. A reader takes it from here, never from ``pyproject.toml``; an undeclared
key is ``IR-NO-VERSION-FILE`` and an absent or malformed file ``IR-VERSION-FILE-MISSING`` (both PROPOSED, D220),
each naming its door (:mod:`dev_lab.dev._ir_errors`).
"""

from __future__ import annotations

import re
import tomllib
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev._ir_errors import refuse

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ['KEY', 'parse_version', 'read_version', 'without_stamp']

#: The declaration key naming the file (PROPOSED in D220, accepted D221).
KEY: Final = 'version_file'
_WHERE: Final = 'pyproject.toml [tool.dev_lab.ir_schema]'
_SEMVER: Final = re.compile(r'(\d+)\.(\d+)\.(\d+)')


def parse_version(text: str) -> tuple[int, int, int] | None:
    """``MAJOR.MINOR.PATCH`` of the file's text (surrounding whitespace ignored); ``None`` when it is not one."""
    found = _SEMVER.fullmatch(text.strip())
    return None if found is None else (int(found[1]), int(found[2]), int(found[3]))


def read_version(table: Mapping[str, Any], read: Callable[[str], str]) -> dict[str, Any]:
    """``version_file`` (the declared path) and ``version`` (what it holds), read through *read*; refused by name."""
    path = table.get(KEY)
    if not isinstance(path, str) or not path:
        refuse('IR-NO-VERSION-FILE', _WHERE, f'no `{KEY}` is declared')
    try:
        text = read(path)
    except FileNotFoundError:
        refuse('IR-VERSION-FILE-MISSING', path, 'the declared version file is absent')
    version = parse_version(text)
    if version is None:
        refuse('IR-VERSION-FILE-MISSING', path, f'holds {text.strip()[:40]!r}, not one MAJOR.MINOR.PATCH line')
    return {'version_file': path, 'version': version}


def without_stamp(
    changed: tuple[str, ...] | None, show: Callable[[str], str], old: str, new: str
) -> tuple[str, ...] | None:
    """*changed* less the version file when all it did is move from one version to another.

    *show* gives the text at ``<commit>:<path>``, empty when git holds none; *changed* is between *old* and *new*.

    THE STAMP CHANGES NO CODE: the landing derives it from the declarations and writes it into the merge commit, and
    ``integrate promote`` derives it again (:mod:`dev_lab.dev.irstamp`), so no test need judge it. Counted as a change
    it cost every landing its own finished round: twice on 2026-12-26 some 25,000 outcomes of a head were run again on
    the merge that differed by this one line. A repo that declares no file, and a file that is not one version line on
    both sides, leave *changed* as it is.
    """
    try:
        path = tomllib.loads(show(f'{new}:pyproject.toml'))['tool']['dev_lab']['ir_schema'][KEY]
    except KeyError, TypeError, tomllib.TOMLDecodeError:
        return changed
    if changed is None or path not in changed or None in {parse_version(show(f'{at}:{path}')) for at in (old, new)}:
        return changed
    return tuple(one for one in changed if one != path)


# ORIGINAL: 2026-12-13, D220/D221: the IR version read from the file a landing stamps, not from pyproject
__provenance__ = ('original',)
