"""The reaper's declared signatures: which command lines are the family's, and how long each may live orphaned.

ONE TABLE (:mod:`dev_lab.dev.reap` reads it; ``stoprun`` names the door). A row is a regex searched in a process's
own command line and a budget in seconds: an ORPHAN row matches a process whose parent is dead or recycled and that
is older than its budget; the IDLE-SESSION row matches an agent session root whose transcript has not moved for the
budget. Every budget sits far past the bound its process is meant to keep, so a row reaps only what has leaked.

MEASURED 2026-12-01 on a workstation: 236 of 742 processes had a dead parent, up to 26 h old -- the hook rows below
(abandoned by the harness at its timeout and never exiting) and monitor loops (``timeout 31m bash <script>``: the
harness's timeout killed only ``timeout`` and left the shell and its ``sleep``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from dev_lab.dev.agent_wiring import BACKGROUND_BOUND_S
from dev_lab.dev.backgroundrun import STALE_LOCK_S

__all__ = ['BOX_HOLDER', 'DETACHED_VERB_S', 'HOOK_ROWS', 'IDLE_SESSION', 'ORPHANS', 'Signature']


@dataclass(frozen=True, slots=True)
class Signature:
    """One family command line: its name, the regex searched in the command line, its budget in seconds."""

    name: str
    pattern: re.Pattern[str]
    budget_s: float


def _row(name: str, pattern: str, budget_s: float) -> Signature:
    return Signature(name, re.compile(pattern), budget_s)


#: A hook, once its harness has gone, has nothing left to answer: a minute is twelve hook ceilings.
_HOOK_S: Final = 60.0
#: The ceiling of a detached family verb's orphaned life: a merge wave or promotion runs its whole queue and the
#: forge's checks (MEASURED 2026-12-05: a wave under ``timeout 1500``), so twice the longest measured wave and more.
DETACHED_VERB_S: Final = 2 * 3600.0

ORPHANS: Final = (
    _row('hook-dispatch', r'-m dev_lab\.dev\.hookdispatch (?!--background)', _HOOK_S),
    _row('hook-runner', r'-m dev_lab\.dev\.hookdispatch --background', 2 * BACKGROUND_BOUND_S),
    _row('walls', r'-m dev_lab\.dev\.walls ', _HOOK_S),
    _row('usage-record', r'-m ai_lab\.usage record ', 5 * _HOOK_S),
    _row('node-hook', r'[\\/](?:py|deny-commands|hud-hook|claude-hook|codex-hook|agy-hook)\.[cm]?js\b', _HOOK_S),
    # git's credential helper answers one git at once; one whose git is gone waits for ever (4 days, 2026-12-31).
    _row('credential-helper', r'\bgit(?:\.exe)?"?\s+credential-store\b', 60 * _HOOK_S),
    # A reclaim run is detached on purpose and judges every worktree of its repo: MEASURED 2026-12-04, ~250 trees on
    # a consumer kept one running past 18 min, and the catch-all's 600 s killed it at the next session start before
    # it wrote its log. Its own lock calls it crashed only at STALE_LOCK_S; the reaper agrees.
    _row('reclaim-run', r'-m dev_lab\.dev\.reclaimrun\b', STALE_LOCK_S),
    # A fleet deploy is run detached on purpose (its shell gone at once) and its tree holds each account's ssh: it
    # waits for a live serve tick (up to 45 min), then up to DEPLOY_S (dev_lab.dev.hpcaccount.transport, 3600 s; not
    # imported -- it would load the box ledger and the forge into every live-run guard) for its remotes. MEASURED
    # 2026-12-04: a deploy ran 45 min still waiting on two accounts' ticks; the catch-all's 600 s cuts it mid-deploy.
    _row('deploy-fleet', r'-m dev_lab\.dev\.hpcaccount deploy-fleet\b', 2 * 3600.0),
    # A family verb DESIGNED to outlive its launcher: an integrator's merge wave (``forge [pr] breakglass``), a trunk
    # promotion, a consent watcher. 2026-12-05: four landings under ``timeout 1500`` were cut by the catch-all's
    # 600 s once their per-call shell exited. Orphaned, it is a leak only past DETACHED_VERB_S.
    _row(
        'detached-verb',
        r'-m dev_lab\.(?:dev\.forge (?:pr )?breakglass|dev\.integrate promote|(?:dev|ops)\.consent grant)\b',
        DETACHED_VERB_S,
    ),
    # A follow fast-forwards the MAIN checkout and builds its environment, detached on purpose; so does the build it
    # starts. 2026-12-31: the catch-all's 600 s stopped one in its fast-forward, and 1029 files of the shared checkout
    # stood changed on the old head.
    _row('checkout-follow', r'-m dev_lab\.dev\.(?:venvfollow|dep)\b', DETACHED_VERB_S),
    # Any family module run by a family venv's interpreter, a RETIRED ``.venvs/<name>`` included (2026-12-01: one
    # hung hook from an old checkout's retired venv was read as a live run and blocked every git change). A forge
    # watch is detached on purpose and holds its venv open: its orphan is live work, never a leak. The machine
    # hearer (``forgefeed run``) is spared by its lock's mark, not here (reap.long_lived; v1 #705 c170248): a stray
    # second hearer no lock names is reaped as this row's orphan.
    _row(
        'family-module',
        r'[\\/]\.venvs?[\\/]\S*python[\w.]*"?\s+-m (?:dev_lab|lab_commons|ai_lab)\.'
        r'(?!dev\.forge watch\b)',
        10 * _HOOK_S,
    ),
    _row('scratch-monitor', r'[\\/]scratch[\\/]\S*\.(?:sh|py)\b', _HOOK_S),
)

#: The rows whose orphan is never live work: a hook or ledger writer has no one left to answer once its parent is
#: gone. The rows below are excluded, and the live-run guard keeps protecting their tree while the reaper still lists
#: them past their budget: a scratch script (an orphan may be a run detached on purpose, ``nohup``), the catch-all
#: family module (a ``dep --bootstrap`` whose launcher exited still builds and holds the worktree's build lock, #1002),
#: and the reclaim run, fleet deploy, checkout follow and detached verbs, each detached on purpose.
HOOK_ROWS: Final = tuple(
    row
    for row in ORPHANS
    if row.name
    not in {'scratch-monitor', 'family-module', 'reclaim-run', 'deploy-fleet', 'checkout-follow', 'detached-verb'}
)

#: An agent session root resumed by a handoff (``claude --resume <id>``): idle when its transcript is this old.
IDLE_SESSION: Final = _row('idle-session', r'\bclaude(?:\.exe)?"?\s(?:.*\s)?--resume[ =](\S+)', 6 * 3600.0)

#: A box claim holder whose parent is dead or recycled (dev-lab #1222): judged by the ledger, not a command line, so
#: its pattern matches anything; listed at once, stopped only on ``--apply`` -- the ledger stops one past its bound.
BOX_HOLDER: Final = _row('box-holder', r'', 0.0)
