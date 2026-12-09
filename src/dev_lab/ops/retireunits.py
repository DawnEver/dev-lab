"""``install`` retires the units ``[ops] retired_units`` names: disabled, stopped, their file and drop-ins removed.

The counterpart of :mod:`dev_lab.ops.enableunits`: install could add a unit but never take one away, so a renamed
unit lived on beside its successor (an old supervisor unit, 2026-12-07). The list comes
from a config only a consented ``config apply`` changes, so removing exactly those units grants nothing the consent
did not. A unit already gone is ``absent`` and runs nothing; the next install is a no-op.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from lab_commons import launch

__all__ = ['UNIT_NAME', 'retire', 'steps']

#: A systemd unit file name: no path, a known suffix.
UNIT_NAME: Final = re.compile(r'[A-Za-z0-9@_.:-]+\.(service|timer|socket|path|mount|target|slice)')
#: Where the units live, relative to the root.
_UNITS: Final = 'etc/systemd/system'

Runner = Callable[[list[str]], int]


def _run(argv: list[str]) -> int:
    return launch.run(argv, check=False).returncode


def steps(units: Sequence[str]) -> tuple[str, ...]:
    """What retiring *units* runs, as operator steps (an install not on the live host as root)."""
    return tuple(f'systemctl disable --now {unit}; rm -rf /{_UNITS}/{unit} /{_UNITS}/{unit}.d' for unit in units) + (
        ('systemctl daemon-reload',) if units else ()
    )


def retire(units: Sequence[str], root: Path, *, run: Runner = _run) -> dict[str, str]:
    """Disable and stop each present unit under *root*, remove its file and drop-ins, reload once; each one's state.

    ``retired``, ``absent`` (no file, no drop-ins: nothing run), or ``FAILED`` (disable failed; files kept).
    """
    done: dict[str, str] = {}
    for unit in units:
        file, drop_ins = root / _UNITS / unit, root / _UNITS / f'{unit}.d'
        if not file.exists() and not drop_ins.exists():
            done[unit] = 'absent'
            continue
        if run(['systemctl', 'disable', '--now', unit]) != 0:
            done[unit] = 'FAILED'
            continue
        file.unlink(missing_ok=True)
        shutil.rmtree(drop_ins, ignore_errors=True)
        done[unit] = 'retired'
    if 'retired' in done.values():
        run(['systemctl', 'daemon-reload'])
    return done
