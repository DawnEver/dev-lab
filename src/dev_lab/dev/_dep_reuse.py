"""A VENV WHOSE LOCK IS IDENTICAL IS REUSED, NEVER REBUILT (v1 #442 item 4).

``dep`` builds each environment beside the live one (:mod:`dev_lab.dev.venvcurrent`), so a sync of an unchanged
lock rebuilt a whole venv -- its native extension included -- under the box's memory claim. A built environment
records what it was built FROM (:func:`remember`: the key of the env inputs, ``pyproject.toml`` and ``uv.lock``,
and the extras); a later run whose inputs, extras and native build inputs
(:func:`dev_lab.dev.buildidentity.declared` against the stamps the live environment carries) are all the same
reuses the live environment (:func:`reused`) and builds nothing. A relock, a dry run and a local overlay (its
sibling's tree moves under it) never reuse. A build whose natives' inputs moved since the live environment's stamps
reinstalls them (:func:`reinstall`), so uv's wheel cache never hands back a binary of the old inputs.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final

from dev_lab.dev import _dep_local, buildidentity
from dev_lab.dev.venvfollow import ENV_STAMP, env_key

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

__all__ = ['RECORD', 'reinstall', 'remember', 'reused']

#: The file in a built environment naming the inputs it was built from.
RECORD: Final = 'dev-lab-built.json'


def _built(root: Path, extras: Sequence[str]) -> dict[str, object]:
    return {'inputs': env_key(root), 'extras': sorted(extras)}


def remember(prefix: Path, root: Path, extras: Sequence[str], natives: dict[str, str]) -> None:
    """Record in the environment at *prefix* that it was built from *root*'s inputs with *extras* and *natives*."""
    buildidentity.stamp(prefix, natives)
    (prefix / ENV_STAMP).write_text(env_key(root), encoding='utf-8')  # venvfollow: this env IS current for the key
    (prefix / RECORD).write_text(json.dumps(_built(root, extras), sort_keys=True), encoding='utf-8')


def reinstall(live: Path, natives: dict[str, str]) -> list[str]:
    """The ``uv sync`` flags rebuilding each of *natives* whose identity is not the one *live* carries."""
    carried = buildidentity.installed(live)
    return [f'--reinstall-package={name}' for name, built in natives.items() if carried.get(name) != built]


def reused(root: Path, live: Path, extras: Sequence[str], *, local: Sequence[str], rebuild: bool) -> str | None:
    """The line saying *live* is reused, when it was built from *root*'s inputs and *extras* as they are now.

    Never when *rebuild* (a relock, a dry run, a bootstrap: it builds THAT commit's environment), when *live*
    carries an overlay (dropping it is the revert), or when one is declared (*local*, or the machine file's).
    """
    try:
        if rebuild or (live / _dep_local.STAMP_FILE).exists() or _dep_local.overlays_for(root, local):
            return None
    except _dep_local.OverlayRefused:
        return None  # the build path refuses it by name
    try:
        recorded = json.loads((live / RECORD).read_text(encoding='utf-8'))
    except OSError, ValueError:
        return None
    if recorded != _built(root, extras) or buildidentity.installed(live) != buildidentity.declared(root):
        return None
    return f'REUSED: {live} was built from this lock, these extras and these native inputs; nothing to build.'
