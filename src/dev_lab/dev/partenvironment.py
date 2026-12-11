"""AN ENVIRONMENT FAULT IS NO VERDICT: a run whose reds are the host's missing native build is never posted FAIL.

Measured 2026-12-11 (a consumer PR, ``tests/base`` on an HPC serve host): 1367 ids failed -- 440 rejected with
``Refused: <pkg>_native: missing BUILD_IDENTITY stamp`` or a native ImportError, 927 pending -- because the host's
environment carried no native build stamped by ``dep`` (:mod:`dev_lab.dev.buildidentity`); the same ids passed on
a synced native. The red was the HOST's, yet it was charged to the PR's tree.

:func:`fault` reads a run record's red cells: when at least :data:`SHARE` of them name an environment cause
(:data:`SIGNATURES`), the record is no verdict on the tree. :func:`dev_lab.dev.platformparts.part_of` refuses it as
a part refusal opening with :data:`CAUSE`, which the serve releases ``class=environment``
(:mod:`dev_lab.dev.forgerunpost`), requeued by :mod:`dev_lab.dev.requeue` once the host rebuilds.
A minority of such reds beside real ones stays a FAIL: the real reds are the author's.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from lab_commons.hpc.records import cells_of

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Any

__all__ = ['CAUSE', 'DOOR', 'SHARE', 'SIGNATURES', 'elided', 'fault']

#: What a red's reason says when the HOST lacks a built, stamped native -- never what the tree's code did.
SIGNATURES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r'missing BUILD_IDENTITY stamp'),
    re.compile(r"No module named '?[\w.]*_native\b"),
    re.compile(r'\w+_native\b.*(?:DLL load failed|undefined symbol|cannot open shared object)'),
)

#: The share of red cells an environment cause must hold for the record to be the environment's.
SHARE: Final = 0.5

#: How an environment-refused part is run again.
DOOR: Final = 'requeued, else forge request full --sha <sha>'

#: The words a refusal of :func:`fault` opens with: how :mod:`dev_lab.dev.forgerunpost` releases it as the host's.
CAUSE: Final = 'environment: native not built on this host'

#: How many ids a refusal names before eliding; the count is always given.
_NAMED: Final = 5


def elided(ids: Sequence[str]) -> str:
    """*ids* named up to :data:`_NAMED`, an ellipsis after."""
    return ', '.join(ids[:_NAMED]) + (', ...' if len(ids) > _NAMED else '')


def fault(record: Mapping[str, Any]) -> str | None:
    """Why *record*'s reds are its host environment's, with the door; ``None`` when they are the tree's to own."""
    reds = {node: one.why for node, one in cells_of({'cells': record.get('cells', {})}).items() if one.red}
    caused = sorted(node for node, why in reds.items() if any(sig.search(why) for sig in SIGNATURES))
    if not caused or len(caused) < SHARE * len(reds):
        return None
    first = next(m.group(0) for sig in SIGNATURES for node in caused if (m := sig.search(reds[node])))
    return (
        f'{CAUSE} -- {len(caused)} of {len(reds)} red test(s) of '
        f'{record["platform"]} at {str(record["sha"])[:12]} refused by it ({first}: {elided(caused)})'
        f'; not posted against the tree. Door: {DOOR}'
    )
