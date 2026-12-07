"""The SESSION-WORKTREE-CAP deny row -- pure DATA: its pattern a prefilter, its judge :mod:`dev_lab.dev.sessiontrees`.

User design 2026-12-07: a session holds at most ``[dev] session_worktrees`` linked worktrees. The doors that make a
tree (``worktrees --add``, ``task start``/take) check the cap themselves; this row covers a raw ``git worktree add``,
whose count only the repository can tell, so ``asks`` hands the payload to ``python -m dev_lab.dev.sessiontrees
--admit`` and the common shell call spawns no interpreter.
"""

from __future__ import annotations

from dev_lab.dev.sessiontrees import HAZARD, RULE

__all__ = ['SESSION_WORKTREE_CAP']

_WORD = r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s;&|()]+)"""

SESSION_WORKTREE_CAP: dict[str, object] = {
    'id': RULE,
    'pattern': r'git(?:\.exe)?(?:\s+-[Cc]\s+' + _WORD + r')*\s+worktree\s+add\b',
    'matches': 'command',
    'asks': 'dev_lab.dev.sessiontrees',
    'hazard': HAZARD,
    'remedy': '{python} -m dev_lab.dev.worktrees --remove <name> (a landed tree; --prune reclaims every landed one), '
    'then add the new tree.',
    'needs': None,
    'refuses': (
        'git worktree add -b pr/t/x .claude/worktrees/x HEAD',
        'git -C C:/work/repo worktree add --detach C:/work/repo/.claude/worktrees/probe 4ad12b6',
    ),
    'permits': (
        'git worktree list --porcelain',
        'git worktree prune',
        'git commit -m "git worktree add later"',
    ),
}
