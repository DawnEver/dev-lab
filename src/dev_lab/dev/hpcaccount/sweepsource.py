"""THE PROGRAM THE STREAMED RETENTION RULES ARE: the caller's two modules as one text for a stdin."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from dev_lab.dev import _accountruns, accountsweep

__all__ = ['SWEEP_SOURCE']


def _sweep_source() -> str:
    """:mod:`dev_lab.dev.accountsweep` and the half of it in :mod:`dev_lab.dev._accountruns`, as one program.

    The account holds neither: the first is put where the second's import looks, then the second runs as the program.
    """
    name, runs = _accountruns.__name__, Path(_accountruns.__file__).read_text(encoding='utf-8')
    sweep = Path(accountsweep.__file__).read_text(encoding='utf-8')
    return (
        f'import sys, types\nhalf = types.ModuleType({name!r})\nsys.modules[{name!r}] = half\n'
        f"exec(compile({runs!r}, '<{name}>', 'exec'), half.__dict__)\n"
        f"exec(compile({sweep!r}, '<{accountsweep.__name__}>', 'exec'), globals())\n"
    )


#: The source the streamed rules are: this workstation's own, whole.
SWEEP_SOURCE: Final = _sweep_source()


# ORIGINAL: 2026-11-22, the caller's rules streamed to an account; the two halves as one program 2027-01-01
__provenance__ = ('original',)
