"""FAMILY-KEY-DECLARED, the retiring side: a family file keeps every key the locked lab-commons reads.

The landing side -- a change reading a key lands only once hosts-config main declares it -- is
:mod:`dev_lab.dev.famtests.familykeys`; both read the one schema, :data:`lab_commons.storage.FAMILY_KEYS`.
:mod:`dev_lab.ops.configcheck` runs this check over the config-source repository's family file.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

from lab_commons import storage

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['required_key_defects']


def required_key_defects(path: Path) -> list[str]:
    """Each required key the family file at *path* lacks; a file that is not TOML is configcheck's refusal."""
    try:
        parsed = tomllib.loads(path.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError:
        return []
    return [
        f'{path.name}: {key} is required by the locked lab-commons (lab_commons.storage.FAMILY_KEYS): keep it '
        'declared until a lab-commons change that no longer reads it has landed (FAMILY-KEY-DECLARED)'
        for key in storage.undeclared_family_keys(parsed)
    ]
