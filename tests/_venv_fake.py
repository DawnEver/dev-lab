"""A published checkout environment as the one rule reads it: ``<root>/.venv`` linked to ``<root>/.venvs/<name>``."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from dev_lab.dev import venvcurrent
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import HOME


def built_env(env: Path) -> Path:
    """Create *env* as a build leaves it, holding its interpreter: publish refuses a directory with none (#1252)."""
    python = Path(env).joinpath(*VENV_LAYOUTS[os.name][1:])
    python.parent.mkdir(parents=True, exist_ok=True)
    python.touch()
    return Path(env)


def linked_env(root: Path, name: str = 'x') -> Path:
    """Create ``<root>/.venvs/<name>`` and publish it (``.venv`` links to it); the environment directory."""
    env = built_env(Path(root) / HOME / name)
    venvcurrent.publish(root, env, census=list)
    return env


def own_snapshot(python: str | None) -> tuple[str, str]:
    """``dep._snapshot`` read off a :func:`built_env`: its interpreter runs in its own environment.

    The built interpreter is an empty file -- executing it is ``PermissionError`` on POSIX and ``WinError 193`` on
    Windows -- so a test driving ``dep`` with a fake uv reads the target's prefix from the path, as a real one reports.
    """
    return str(Path(python or '').parent.parent), 'fake-env-key'


def uv_child(argv: Sequence[str], kwargs: Mapping[str, object]) -> SimpleNamespace:
    """A uv child that succeeds as uv does: a ``sync`` creates the environment it is pointed at.

    The door publishes ``.venv`` onto that environment, and :func:`dev_lab.dev.venvcurrent.publish` refuses one that
    does not exist or holds no interpreter -- so a fake sync that leaves none is no sync (2026-11-27: on Windows it
    was a bare junction error, on POSIX a dangling link).
    """
    if 'sync' in argv:
        built_env(Path(cast('Mapping[str, str]', kwargs['env'])['UV_PROJECT_ENVIRONMENT']))
    return SimpleNamespace(returncode=0, stdout='', stderr='')
