"""NO VENV OF ITS OWN: the refusal a judged stage says when the checkout cannot run its rows, with every door.

dev-lab #639: a judged stage under a borrowed interpreter refuses, naming the bootstrap door. B59 (2026-12-10): on a
volume under the ``[storage]`` floor that bootstrap is itself refused, so the refusal named a door that was shut. The
same floor reading the box admits by (:func:`lab_commons.box.disk.verdict`: the volume, its shortfall, the floor's
declarer and the largest regenerable holders ON THAT VOLUME) is then said with it, and the door that needs no
bootstrap: commit from a sibling worktree on the same base that has a venv of its own.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from lab_commons.box.disk import TREE, verdict
from lab_commons.box.ledger import box_path
from lab_commons.storage import free_floor

__provenance__ = ('original',)  # a new module: no consumer fork behind it (O54)

__all__ = ['floor_refusal', 'refusal']


def floor_refusal(root: Path) -> str | None:
    """The box's disk-floor refusal for a bootstrap writing *root*; ``None`` when the floor holds."""
    low, _near = verdict({TREE: root}, free_floor(), state=box_path())
    return low


def refusal(
    stage: str, root: Path, needing: Sequence[str], door: str, *, probe: str = '',
    floor: Callable[[Path], str | None] = floor_refusal,
) -> str:  # fmt: skip
    """What *stage* says refusing *root*, whose rows *needing* run only in its own venv; *door* bootstraps it.

    *probe* is the shim's import failure (``DEV_LAB_HOOK_IMPORT_ERROR``), the cause when given.
    """
    cause = (
        f'has an interpreter that cannot import dev_lab ({probe})'
        if probe
        else 'has no venv of its own that imports dev_lab (missing or half-built)'
    )
    said = (
        f'[githooks] {stage}: refused -- {root.as_posix()} {cause}, and {", ".join(needing)} run only there '
        f'(a kit_only row runs on any interpreter that imports dev_lab).\n'
        f'[githooks] {stage}: Door: bootstrap it: {door} -- a tree that '
        "builds native code queues there for the box's build claim, and a refusal names the holder: "
        're-issue when that holder ends.'
    )
    if (low := floor(root)) is None:
        return said
    return (
        f'{said}\n[githooks] {stage}: that bootstrap is itself refused by the disk floor: {low}\n'
        f'[githooks] {stage}: Door: free space on that volume (the largest holder above first), then bootstrap; or '
        'commit from a sibling worktree on the same base that has a venv of its own -- its hooks run there.'
    )
