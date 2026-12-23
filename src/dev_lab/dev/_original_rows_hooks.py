"""THE ORIGINAL `dev_lab.dev` MODULES OF THE AGENT HOOKS -- DATA, one name per module.

The agent-hook half of the `original` registry: the guard, its wiring, the dispatcher, the hand-off and the resident
service (`_original_rows.py` holds the rest; split by responsibility at the module-size band, 2026-12-16). READ AS
SOURCE by `dev_lab.dev._provenance.provenance_rows`, never imported.
"""

from __future__ import annotations

from typing import Final

__all__ = ['ORIGINAL_MODULES']

ORIGINAL_MODULES: Final[tuple[str, ...]] = (
    'agent_guard',
    'launcherplan',  # ORIGINAL: split from agent_guard: keep, keep-own or rewrite the agent launcher (2026-11-19)
    'agent_wiring',  # the hook wiring table split from agent_guard (module-size band)
    'kitretired',  # ORIGINAL: the kit's earlier-layout hook files, removed by the follow (v1 #1829, 2026-12-03)
    'backgroundrun',  # the background hooks' detach and per-repo lock, split from reclaimrun (dev-lab #640)
    'hookdispatch',  # one interpreter per hook event, reading WIRING from its own install (dev-lab #640)
    'gitdirs',  # a checkout's git and common dir read off .git without starting git (ruling D24)
    'hookhandoff',  # the background runner a hook hands slow work to (HOOK-UNDER-FIVE-SECONDS, ruling D24)
    'hookserve',  # the resident per-user hook service behind HOOK_TRANSPORT http (native speed, stage 3)
    'hooktransport',  # the hook transport switch and the resident service's address (native speed, stage 3)
    'guardrows',  # the guard's owned settings rows, their rendering and drift, split from agent_guard
)
