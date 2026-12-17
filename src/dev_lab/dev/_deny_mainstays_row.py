"""The MAIN-CHECKOUT-STAYS-ON-INTEGRATION deny row -- pure DATA, its pattern a prefilter, its judge a module.

User ruling D344: a family repo's main checkout stays on its declared integration branch. Whether a tree is a main
checkout, what it declares and which branch it is on are questions of the filesystem, which no regex reads: the
pattern names a judged git verb -- typed, behind ``-C``/``-c``, or forwarded by the netverb door -- and ``asks``
hands the payload to ``python -m dev_lab.dev.mainstays --admit`` (:mod:`dev_lab.dev.mainstays`).
"""

from __future__ import annotations

from typing import Final

from dev_lab.dev._deny_push_rows import PUSH_FORWARDERS
from dev_lab.dev.worktreeplace import WORKTREES_REL

__all__ = ['COMMITTING_VERBS', 'JUDGED_VERBS', 'MAIN_CHECKOUT_STAYS_ON_INTEGRATION', 'RULE_ID']

RULE_ID: Final = 'MAIN-CHECKOUT-STAYS-ON-INTEGRATION'
#: Verbs that commit on the current branch whenever they run on it.
COMMITTING_VERBS: Final = ('commit', 'cherry-pick', 'revert', 'am', 'rebase')
#: Every verb the judge reads; the pattern prefilters exactly these.
JUDGED_VERBS: Final = ('switch', 'checkout', 'merge', 'pull', 'reset', *COMMITTING_VERBS)

_WORD = r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s"';&|()]+)"""

MAIN_CHECKOUT_STAYS_ON_INTEGRATION: dict[str, object] = {
    'id': RULE_ID,
    'pattern': (
        PUSH_FORWARDERS + r'?(?:(?:"[^"]*[/\\])?"?\S*?\bgit(?:\.exe)?"?(?:\s+-[Cc]\s*' + _WORD + r')*)'
        r'\s+(?:' + '|'.join(JUDGED_VERBS) + r')(?=\s|$|[;&|)])'
    ),
    'matches': 'command',
    'asks': 'dev_lab.dev.mainstays',
    'hazard': 'leaving or committing on the main checkout moves the integration tree under every session and '
    'forks it from origin.',
    'remedy': f'Work in a task worktree: git worktree add -b pr/<task>/<feature> {WORKTREES_REL}/<feature> '
    'origin/<integration>; the main checkout moves only by git pull --ff-only.',
    'needs': None,
    'refuses': (
        'git switch pr/t/feature',
        'git checkout -b pr/t/feature',
        'git commit -m x',
        'git merge --no-ff lane/a',
        'git rebase origin/main',
        'git -C ../repo pull',
        'python -m dev_lab.dev.netverb -- git pull origin integrate/main',
    ),
    'permits': (
        'git status',
        'git log -n 3',
        'git fetch origin',
        'echo "git switch x"',
        'git switch-branch',
    ),
}


# ORIGINAL: 2026-11-30, MAIN-CHECKOUT-STAYS-ON-INTEGRATION (user ruling D344), re-landed under D213
__provenance__ = ('original',)
