"""THE HEARER KEEPS ITS OWN KIT CURRENT: it follows integration by itself and restarts on the code it then holds.

A tool checkout moved only when a session STARTED in it (:mod:`dev_lab.dev.venvfollow`). The sessions of a workstation
start in the repositories they work on, so its dev-lab stood still, its hearer with it: on 2026-12-31 four of five
machines heard mail 35 s to 52 s late, a day after the bell that rings in under 1 s had landed. Two halves:

* :func:`tick` -- every :data:`EVERY_S` the hearer detaches the ordinary follow on its tool checkout: fetch,
  fast-forward when lossless, then the venv. What the follow leaves alone (a dirty checkout, a live run) stays so.
* :func:`moved` -- the kit is editable, so a moved checkout is new code under an old process: the hearer yields when
  the package's tree is not the one it started on, and its successor starts (:func:`.forgefeedstatus.succeeded`).
"""

from __future__ import annotations

import time
from typing import Final

from dev_lab.dev.backgroundrun import detach_argv
from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgefeedstatus import NoStableInterpreter, stable_python
from dev_lab.dev.venvfollow import stale

__all__ = ['EVERY_S', 'Follow']

#: How often the hearer follows integration: a fetch and a few git reads when nothing moved.
EVERY_S: Final = 1200.0
_PACKAGE: Final = 'HEAD:src/dev_lab'


def _package() -> str:
    """The tree id of the package in the tool checkout's HEAD; ``''`` when there is none to read."""
    try:
        tool = stable_python()[0]
    except NoStableInterpreter:
        return ''
    return (git_out(tool, 'rev-parse', '--verify', '--quiet', _PACKAGE) or '').strip()


class Follow:
    """One hearer's follow: the package tree it started on, and when it last looked for a newer one."""

    def __init__(self) -> None:
        self.started = _package()
        self._last = time.monotonic()  # it was just started from what is current here: the first look is a period away

    def tick(self) -> bool:
        """Detach the follow of the tool checkout when it is due; whether one was started."""
        if time.monotonic() - self._last < EVERY_S:
            return False
        self._last = time.monotonic()
        try:
            tool, python = stable_python()
        except NoStableInterpreter:
            return False
        detach_argv(tool, ['-m', 'dev_lab.dev.venvfollow', '--root', str(tool)], python=python)
        return True

    def moved(self) -> str:
        """Why this hearer yields: its tool checkout holds other code than it started on; ``''``.

        Not before the environment followed too: a hearer started between the two would run new code on old packages.
        """
        now = _package()
        if not (self.started and now) or now == self.started or stale(stable_python()[0]) is not None:
            return ''
        return f'the hearer kit moved from {self.started[:12]} to {now[:12]}: it yields to a hearer of the new code'


# ORIGINAL: 2026-12-31, four machines ran a day-old hearer because no session had started in their dev-lab
__provenance__ = ('original',)
