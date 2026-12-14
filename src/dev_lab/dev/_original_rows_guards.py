"""THE ORIGINAL `dev_lab.dev` GUARDS OVER TRACKED VALUES, GUARD COLLECTION AND THE SESSION VOLUME -- DATA, one per name.

A half of the `original` registry (`_original_rows.py` holds the rest; split by responsibility at the module-size
band, 2026-11-26). READ AS SOURCE by `dev_lab.dev._provenance.provenance_rows`, never imported.
"""

from __future__ import annotations

from typing import Final

__all__ = ['ORIGINAL_MODULES']

ORIGINAL_MODULES: Final[tuple[str, ...]] = (
    'evidencerefs',  # no consumer judged a recorded value's provenance in the output tree (dev-lab#843)
    'guardcollection',  # no guard judged whether a rule's test mechanism collects and runs (dev-lab#599)
    'uvpin',  # no hook said an inherited UV_PYTHON the repo refuses; uv only warned (a consumer seat, 2026-12-01)
    'volumefloor',  # no hook said a checkout volume under the [storage] floor at session start (dev-lab#46)
    'heavyguard',  # ORIGINAL: 2026-11-26, NO-LOCAL-HEAVY, a repo's declared heavy entries refused on a workstation
    'writeallow',  # ORIGINAL: 2026-11-30, the [writeroots] allow spelling judge, split from writeroots
    'sessioncheck',  # ORIGINAL: 2026-11-30, MAIN-CHECKOUT-ON-INTEGRATION and the env fit, said at session start
    'sessionlanes',  # ORIGINAL: 2026-11-30, a session's lanes left uncommitted or unpushed, reported at Stop
    'ephemeralbox',  # ORIGINAL: 2026-12-11, an ephemeral box ([dev] persist) rebuilds what a reboot lost
    'machinehooks',  # ORIGINAL: 2026-11-30, the trampoline running session checks from the machine's dev-lab env
    'ruletext',  # ORIGINAL: 2026-11-27, BARE-PYTHON in prose, a rule page's code span names its interpreter
    'reap',  # ORIGINAL: 2026-12-01, the reap door for leaked family processes
    'repomaint',  # ORIGINAL: 2026-12-02, a big checkout's object store measured and maintained (v1 #1246)
    'indexlock',  # ORIGINAL: 2026-12-01, a git index lock a killed hook left behind is cleared
    'landedhead',  # ORIGINAL: 2026-12-14, a task head whose PR a break-glass landing closed continues (D103/D558)
)
