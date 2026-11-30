"""FORMATS-MIGRATE-ONCE for ``[tool.dev_lab.branchset]``: a retired key is rewritten once, never upgraded on read.

Split from :mod:`dev_lab.dev.branchset` (the module-size band). :func:`migrate_text` rewrites each retired key of the
table to its current spelling; :func:`merge_branchset` judges a merge into a base that still declares one (#1115);
``python -m dev_lab.dev.branchsetmigrate <checkout>`` is :data:`MIGRATE_DOOR`, which commits nothing.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable
from pathlib import Path
from typing import Final

from lab_commons.log import emit
from lab_commons.quantity import Renamed

from dev_lab.dev.branchset import TABLE, UNIT_RENAMED, BranchSet, BranchSetKeyRetired, branchset_from

__all__ = ['MIGRATE_DOOR', 'main', 'merge_branchset', 'migrate', 'migrate_text']

#: The door every retired-key refusal on a merge names (FORMATS-MIGRATE-ONCE, #1115).
MIGRATE_DOOR: Final = 'python -m dev_lab.dev.branchsetmigrate <checkout>'
#: Each retired key the migration rewrites: its replacement and the unit its bare number was in.
_MIGRATED: Final = {**UNIT_RENAMED, 'grace_hours': Renamed('max_idle', 'h')}
_HEADER = re.compile(r'^\s*\[')
_RETIRED_LINE = re.compile(r'^(\s*)(' + '|'.join(map(re.escape, _MIGRATED)) + r')(\s*=\s*)([0-9.]+)(.*)$')


def merge_branchset(base: str, base_label: str, head: Callable[[], str], head_label: str) -> BranchSet:
    """The branch set a merge of *head* into *base* is judged by: the base's, unless the base declares a RETIRED key.

    A base still carrying a retired key would refuse every merge into it -- including the PR whose head migrates
    it (#1115). So only a retired base reads *head*: one that reads cleanly judges the merge (it IS the
    migration), logged; a head retired too refuses naming the migration line and :data:`MIGRATE_DOOR`.
    """
    try:
        return branchset_from(base, base_label)
    except BranchSetKeyRetired as retired:
        try:
            declared = branchset_from(head(), head_label)
        except BranchSetKeyRetired as also:
            msg = f'{retired}; the head migrates nothing ({also}); migrate the base with {MIGRATE_DOOR}, then merge'
            raise BranchSetKeyRetired(msg) from also
        emit(f'{base_label} declares a retired key ({retired}); judging by {head_label}, which migrates it')
        return declared


def migrate_text(text: str) -> str:
    """*text* with every retired key of its branchset table rewritten to the current spelling; idempotent."""
    out: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        if _HEADER.match(line):
            inside = line.strip() == TABLE
        elif inside and (found := _RETIRED_LINE.match(body := line.rstrip('\r\n'))):
            indent, key, eq, number, rest = found.groups()
            ending = line[len(body) :]
            renamed = _MIGRATED[key]
            out.append(f'{indent}{renamed.key}{eq}"{number} {renamed.unit}"{rest}{ending}')
            continue
        out.append(line)
    return ''.join(out)


def migrate(checkout: Path) -> int:
    """Rewrite *checkout*'s retired branchset keys in place (:func:`migrate_text`); the integrator commits it."""
    manifest = checkout / 'pyproject.toml'
    text = manifest.read_text(encoding='utf-8')
    migrated = migrate_text(text)
    if migrated != text:
        manifest.write_bytes(migrated.encode('utf-8'))
    emit(f'{manifest}: {"migrated; review and commit it" if migrated != text else "nothing retired"}')
    return 0


def main(argv: list[str] | None = None) -> int:
    """Rewrite the retired branchset keys of a checkout's ``pyproject.toml``; commits nothing."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.branchsetmigrate', description=main.__doc__)
    parser.add_argument('checkout', type=Path, help='the checkout whose pyproject.toml to migrate')
    return migrate(parser.parse_args(argv).checkout)


if __name__ == '__main__':
    raise SystemExit(main())
