"""dev-lab: the family development system (forge, hooks, gate, verify).

Importing it pins this process to the environment it started in (:func:`pin_started_env`): every
``python -m dev_lab...`` -- hooks, verify, forge serve, the hearer -- imports it first. The pin lives HERE, on the
standard library alone, because the ``pytest11`` plugin (:mod:`dev_lab.pytest_family`) loads before pytest-cov
measures: a ``dev_lab.*`` module this file imported would go unmeasured in every family suite.
"""

import os
import sys
from pathlib import Path

__all__ = ['pin_started_env']


def pin_started_env() -> None:
    """Hold THIS process in the environment it started in: resolve a linked ``sys.prefix`` once, at start.

    A process launched through ``ROOT/.venv/Scripts/python.exe`` has its prefix, executable and site directories
    spelled through the link; a later :func:`dev_lab.dev.venvpointer.swap` would serve its lazy imports from the NEW
    environment (mixed versions). Rewriting every such path to the published ``.venvs/<name>`` the link names now
    pins it; children still start from the current environment
    (:func:`dev_lab.dev.venvpointer.current_interpreter`). A prefix that is no link (symlink or junction) is left
    alone.
    """
    link = Path(sys.prefix)
    if not (link.is_symlink() or os.path.isjunction(link)):
        return
    try:
        target = link.resolve(strict=True)
    except OSError:
        return
    spelled = os.path.normcase(str(link))

    def pinned(path: str) -> str:
        folded = os.path.normcase(path)
        if folded == spelled or folded.startswith((spelled + os.sep, spelled + '/')):
            return str(target) + path[len(spelled) :]
        return path

    sys.prefix, sys.exec_prefix, sys.executable = pinned(sys.prefix), pinned(sys.exec_prefix), pinned(sys.executable)
    sys.path[:] = [pinned(entry) for entry in sys.path]


pin_started_env()
