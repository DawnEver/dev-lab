"""The agent deny registry, SESSION-WORKTREE-CAP row -- pure DATA, its pattern a prefilter and its judge a module.

The SHELL half of :mod:`dev_lab.dev.sessionworktreeguard`. How many worktrees a session holds, and whose a tree is,
live in each tree's git admin directory, which no regex reads; so the pattern matches any ``git worktree add`` or
``git worktree remove`` and ``asks`` hands the line to ``dev_lab.dev.sessionworktreeguard --admit``, which refuses
an add past ``[dev] session_worktrees`` and a removal of a tree another live session marked. Any other line spawns
nothing.
"""

from __future__ import annotations

__all__ = ['SESSION_WORKTREE_CAP']

#: A shell word: a quoted string or a bare word stopping at a separator.
_WORD = r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s;&|()]+)"""

SESSION_WORKTREE_CAP: dict[str, object] = {
    'id': 'SESSION-WORKTREE-CAP',
    'pattern': r'\bgit(?:\.exe)?(?:\s+-[Cc]\s+' + _WORD + r')*\s+worktree\s+(?:add|remove)\b',
    'matches': 'command',
    'asks': 'dev_lab.dev.sessionworktreeguard',
    'hazard': (
        "a session holding worktrees past its cap fills the disk and the box; removing another live session's "
        'worktree destroys its work in progress.'
    ),
    'remedy': (
        'Land one of your worktrees and remove it: {python} -m dev_lab.dev.worktrees --remove <name>; a tree another '
        "live session holds is that session's to remove -- ask it, or wait until it ends."
    ),
    'needs': None,
    # Each is refused by the judge only where the session is at its cap or the tree is another live session's.
    'refuses': (
        'git worktree add --detach .claude/worktrees/probe 4ad12b6',
        'git -C C:/work/repo worktree add -b pr/t/x .claude/worktrees/x origin/main',
        'git worktree remove --force .claude/worktrees/lane',
    ),
    'permits': (
        'git worktree list --porcelain',
        'git worktree prune',
        'git status',
    ),
}
