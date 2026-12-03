"""The agent deny registry, LOCAL GIT rows -- pure DATA: amend, stash, bundle, reset and stage-all.

Each is a git verb that rewrites or hides state another agent in the same checkout shares.

Split from :mod:`dev_lab.dev._deny_rows` (whose docstring states what every row field means) on 2026-12-03,
when the BOXED-CARGO row took that module past the size band.
"""

from __future__ import annotations

from dev_lab.dev.worktreeplace import WORKTREES_REL

__all__ = ['GIT_LOCAL_ROWS']

GIT_LOCAL_ROWS: tuple[dict[str, object], ...] = (
    {
        'id': 'GIT-COMMIT-AMEND',
        # Spelled as PUSH-FORCE is, and deliberately: `--amend` is an OPTION, so `matches: argument`
        # reaches `git -C <tree> commit --amend` and `git commit -a --amend` alike, which a command
        # anchor on `git commit` would not. A pattern catching every `git commit` would be routed
        # around within a day, so the literal flag is the whole match.
        'pattern': r'\bcommit\b[^\n]*\s--amend\b',
        'matches': 'argument',
        'hazard': '`--amend` rewrites HEAD, and on a shared lane HEAD may be another agent`s commit.',
        'remedy': 'Land the correction FORWARD: read HEAD with git log -1 '
        '--format="%h %an %s", then commit the fix on top.',
        # `needs` is None after checking what a repo could possibly supply, and the answer is nothing:
        # `git commit` and `git log` exist in every checkout, and a follow-up convention is prose
        # rather than a file. Giving this row a `needs` would DROP it from every repo that has no
        # such artifact -- which is all four -- so a universal hazard would ship to nobody.
        'needs': None,
        # NO `allow`, and that is a decision rather than an omission. The opening would have to say
        # "this branch is reachable by nobody else", and the engine reads TEXT: whether HEAD is
        # shared is a property of the repo at that instant and is nowhere on the command line. So it
        # ships CLOSED -- a rule that fires on a real hazard and occasionally inconveniences a solo
        # lane is the better error. A rebase that rewrites history is a DIFFERENT shape and is not
        # registered here; this row reads the `--amend` spelling and claims nothing beyond it.
        'refuses': (
            'git commit --amend',
            'git commit --amend --no-edit',
            'git commit -a --amend -m "fix the digits"',
            'git -C .claude/worktrees/lane commit --amend',
        ),
        'permits': (
            'git commit -F - -- src/thing.py',
            'git commit -m "amend the ledger prose"',
            'git log -1 --format=%h',
        ),
    },
    {
        'id': 'GIT-STASH',
        # Reading the stash (`list`, `show`) pops nothing (2026-11-16).
        'pattern': r'\bgit\s+stash(?!\s+(?:list|show)\b)(?:\s|$)',
        'matches': 'command',
        'hazard': '`refs/stash` is repo-wide, so a stash is popped by whoever pops next -- possibly another agent.',
        'remedy': (
            'Commit it on your own lane branch, or take a throwaway checkout: '
            f'git worktree add --detach {WORKTREES_REL}/<name> <sha>'
        ),
        'needs': None,
        'refuses': ('git stash', 'git stash push -u', 'git stash pop'),
        'permits': ('git commit -m "wip: scratch"', 'git diff --stat', 'git stash list', 'git stash show -p'),
    },
    {
        'id': 'ARCHIVE-IS-NO-STORE',
        # Any global option before the verb (`-C <dir>` quoted or not, `-c k=v`, `--git-dir=...`) (#1118);
        # `verify`, `list-heads` and `unbundle` only read a bundle, so they pass.
        'pattern': r"""\bgit(?:\s+(?:-[Cc]\s+(?:"[^"]*"|'[^']*'|\S+)|--[\w-]+(?:=\S+)?))*\s+bundle\s+create\b""",
        'matches': 'command',
        'hazard': 'a bundle parks unlanded work where nobody reads it again (ONLY-VERSION-TAGS).',
        'remedy': (
            'Unlanded work is merged or discarded (MERGE-OR-DELETE): merge it through a PR, or show the user what '
            'dropping it discards and, only on their words, `branchprune discard <branch> --approved "<their words>"`; '
            'never `git merge -s ours`'
        ),
        'needs': None,
        'refuses': (
            'git bundle create ../x.bundle origin/pr/a',
            'git -C ../lab bundle create out.bundle --all',
            'git bundle create output/logs/x.bundle --branches --glob=refs/salvage',
            'git -c core.quotepath=off bundle create x.bundle --all',
        ),
        'permits': (
            'git bundle verify x.bundle',
            'git bundle list-heads x.bundle',
            'git bundle unbundle x.bundle',
            'git commit -m "bundle create notes"',
        ),
    },
    {
        'id': 'GIT-RESET',
        'pattern': r'\bgit(?:\s+-C\s+\S+)*\s+reset(?:\s|$)',
        'matches': 'command',
        'hazard': '`git reset` moves HEAD or the index of a checkout another agent may be committing in.',
        'remedy': (
            'Unstage one path with git restore --staged <path>; undo a commit FORWARD with git revert <sha>; '
            f'start over in a throwaway checkout: git worktree add --detach {WORKTREES_REL}/<name> <sha>'
        ),
        'needs': None,
        'refuses': (
            'git reset --hard origin/main',
            'git reset HEAD~1',
            'git reset',
            'git -C .claude/worktrees/lane reset --soft HEAD~2',
        ),
        'permits': ('git restore --staged src/a.py', 'git revert --no-edit 4ad12b6', 'git commit -m "reset the cache"'),
    },
    {
        'id': 'GIT-STAGE-EVERYTHING',
        # Before the first quote only, so a message that MENTIONS `-a` is not a flag.
        'pattern': (
            r'\bgit(?:\s+-C\s+\S+)*\s+(?:commit\b[^\n"\x27]*?\s(?:-[A-Za-z]*a[A-Za-z]*|--all)(?=\s|$)'
            r'|add\b[^\n"\x27]*?\s(?:-A|--all|-u|--update|\.|\S*/)(?=\s|$))'
        ),
        'matches': 'command',
        'hazard': 'staging everything in a shared checkout commits whatever another agent left unstaged.',
        'remedy': 'Stage the paths you mean, then check: git add <path> <path>; git diff --cached --stat',
        'needs': None,
        'refuses': (
            'git commit -a -m "wip"',
            'git commit -am "wip"',
            'git commit --all',
            'git add -A',
            'git add --all',
            'git add -u',
            'git add .',
            'git add src/',
            'git -C .claude/worktrees/lane add -A',
        ),
        'permits': (
            'git add src/a.py tests/test_a.py',
            'git commit -m "stage -a and -A mentioned in prose"',
            'git commit -F - -- src/thing.py',
            'git diff --cached --stat',
        ),
    },
)
