"""The shipped text files the agent guard copies into a repo, and the bytes each copy writes.

Split from :mod:`dev_lab.dev.agent_guard` along its seam: that module judges and plans the guard, this one
owns where the shipped files live and how one is written.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from dev_lab.dev.agent_wiring import RESOLVER_REL

LAUNCHER_SHIPPED: Final = Path(__file__).resolve().with_name('agent_launcher.cjs')
#: The one environment resolver the launcher and the engine require, installed beside each (dev-lab #641).
RESOLVER: Final = Path(RESOLVER_REL).name


def text_bytes(text: str) -> bytes:
    """The bytes :meth:`Path.write_text` writes for *text*: UTF-8, every newline the platform's."""
    return text.replace('\n', os.linesep).encode('utf-8')


def copy_plan(path: Path, shipped: Path) -> bytes | None:
    """The bytes that write the shipped TEXT file *shipped* to *path*, or ``None`` when its text is there.

    Compared as text: a checkout under ``core.autocrlf`` holds it in the ending git chose, which is no change.
    """
    text = shipped.read_text(encoding='utf-8')
    if path.exists() and path.read_text(encoding='utf-8', errors='replace') == text:
        return None
    return text_bytes(text)


def resolvers_plan(dirs: set[Path]) -> tuple[dict[Path, bytes], list[str]]:
    """The ONE environment resolver into each of *dirs*: the launcher and the engine both require it."""
    writes: dict[Path, bytes] = {}
    actions: list[str] = []
    for beside in sorted(dirs):
        resolver = beside / RESOLVER
        write = copy_plan(resolver, LAUNCHER_SHIPPED.with_name(RESOLVER))
        if write is None:
            actions.append(f'environment resolver already present: {resolver}')
        else:
            writes[resolver] = write
            actions.append(f'environment resolver installed: {resolver}')
    return writes, actions
