"""AN INHERITED UV INTERPRETER PIN THE REPO REFUSES IS HEARD AT SESSION START, not as a uv warning.

A consumer seat's Windows User environment set ``UV_PYTHON=3.13`` while its repo requires ``>=3.14,<3.15``: every uv
the seat ran warned and resolved a wrong interpreter, and nothing said where the pin came from. :func:`notice` reads
the inherited ``UV_PYTHON`` (:attr:`dev_lab.dev.harness.Harness.uv_python`, read once at the harness entry) against
the checkout's ``[project] requires-python`` and says one line naming the two doors: remove it from the user
environment, or declare it intended as the host file's ``[dev] uv_python`` (rendered as the machine file's
``[devhost] uv_python``), which silences it. A pin naming no version (a path, ``python3``) is not judged; it never
blocks a session and edits no environment.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev._dep_project import release_fits, requires_python

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['DECLARED', 'notice', 'pinned_release']

#: The host file's ``[dev]`` key (and the machine file's ``[devhost]`` key) declaring the seat's pin intended.
DECLARED: Final = 'uv_python'
_RELEASE: Final = re.compile(r'(?<![\d.])(\d+)\.(\d+)(?:\.(\d+))?')


def pinned_release(pin: str) -> tuple[int, ...] | None:
    """The release a ``UV_PYTHON`` request names (``3.13``, ``cpython@3.13.1``, ``python3.13``); ``None`` when none."""
    found = _RELEASE.search(pin)
    return tuple(int(part) for part in found.groups() if part is not None) if found else None


def notice(root: Path, pin: str, *, intended: str) -> str | None:
    """The line naming an inherited ``UV_PYTHON`` *pin* that *root*'s requires-python refuses; ``None`` otherwise."""
    spec = requires_python(root) if pin and pin != intended else ''
    release = pinned_release(pin) if spec else None
    if release is None or release_fits(release, spec):
        return None
    return (
        f'[uv] the inherited UV_PYTHON={pin} contradicts {root} requires-python {spec}: every uv here warns and '
        'resolves a wrong interpreter. Remove UV_PYTHON from the user environment (on Windows: System Properties > '
        f'Environment Variables > User variables), or, if this seat intends it, declare [dev] {DECLARED} = "{pin}" in '
        "the host's hosts-config file and re-render the machine file"
    )
