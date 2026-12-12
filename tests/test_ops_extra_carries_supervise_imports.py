"""The ``ops`` extra -- what ``ops upgrade`` installs on a host -- carries every optional module supervision loads.

2026-12-11: forge-a1's supervise reported ``process_monitor.no_psutil`` because psutil, loaded lazily by
:func:`dev_lab.supervise.reading.psutil_module`, was declared in no extra at all, so no host venv had it.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[1] / 'pyproject.toml'

#: The optional modules supervision components import lazily (dev_lab.supervise.reading); each must ride the ops extra.
SUPERVISE_OPTIONAL = ('psutil',)


def _names(requirements: list[str]) -> set[str]:
    return {re.split(r'[\s\[<>=!~;@]', req, maxsplit=1)[0].lower() for req in requirements}


def test_the_ops_extra_carries_every_optional_supervise_import() -> None:
    extras = tomllib.loads(PYPROJECT.read_text(encoding='utf-8'))['project']['optional-dependencies']
    missing = set(SUPERVISE_OPTIONAL) - _names(extras['ops'])
    assert not missing, f'the ops extra lacks {sorted(missing)}: add it to [project.optional-dependencies] ops'
