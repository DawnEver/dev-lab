"""The TREE-HAS-A-LIVE-RUN deny row -- pure DATA, judged only while the target checkout has a live run.

``when: 'live-run'``: the engine matches the pattern as for any row, and only then asks
``python -m dev_lab.dev.liverun --tree <target>`` whether a run executes from the checkout the command
targets -- the segment the pattern fired on, in its ``cd X &&`` dir or the one it names (``git -C X``,
``uv --directory X``, ``dep --lock-upgrade X``), the cwd only when it names none. No live run, no refusal: the same
command is free in an idle tree.
The Edit/Write half renders its refusal from this same row (:mod:`dev_lab.dev.liverun`).
"""

from __future__ import annotations

from dev_lab.dev.venvpath import PYTHON_SLOT, venv_interpreter

_NT, _POSIX = venv_interpreter(os_name='nt'), venv_interpreter(os_name='posix')

#: git verbs that rewrite the working tree or the index a run's checkout executes from.
_GIT_MUTATORS = (
    'merge|pull|checkout|switch|reset|apply|am|cherry-pick|rebase|mv|clean'
    # The read-only spellings are not mutations: `stash list|show`, `restore --staged`, `rm --cached`.
    r'|stash(?!\s+(?:list|show)\b)|restore(?![^\n]*\s--staged\b)|rm(?![^\n]*\s--cached\b)'
)
#: git's global options before the verb: ``-C X``, ``-c k=v``, ``--no-pager``, ``--git-dir=X``.
_GIT_GLOBAL = r'(?:\s+(?:-[Cc]\s+\S+|--[\w-]+(?:=\S+)?))*'
#: uv verbs that change the venv or the lock: ``uv run`` syncs first unless told ``--no-sync``, and
#: ``uv lock --check`` only reads; ``uv run --no-project`` runs in an ephemeral env and never syncs the tree's.
_UV_MUTATORS = (
    r'sync|add|remove|lock(?![^\n]*--check)|run(?![^\n]*--no-(?:sync|project))|pip\s+(?:install|uninstall|sync)'
)

LIVE_RUN: dict[str, object] = {
    'id': 'TREE-HAS-A-LIVE-RUN',
    'pattern': (
        rf'(?:git{_GIT_GLOBAL}\s+(?:{_GIT_MUTATORS})'
        r'|\S*python[\w.]*\s+-m\s+dev_lab\.dev\.dep\b[^\n]*\s--(?:sync|lock-upgrade|upgrade-package)'
        # `dep --bootstrap` is admitted: it builds a new env beside, repoints .venv and reclaims only an env no
        # process executes from (venvcurrent.reclaim), so it is THE recovery for a live tree's broken venv.
        # The network door runs its git verb after `--`: pull and submodule update rewrite the tree (2026-11-25).
        rf'|\S*python[\w.]*\s+-m\s+dev_lab\.dev\.netverb\b[^\n]*\s--\s+git{_GIT_GLOBAL}\s+(?:pull|submodule\s+update)'
        r'|(?:\S*python[\w.]*\s+-m\s+)?pip3?\s+(?:install|uninstall)'
        rf'|uv(?:\s+--?[\w-]+(?:[=\s][^\s-]\S*)?)*?\s+(?:{_UV_MUTATORS}))(?![\w-])'
    ),
    'matches': 'command',
    'when': 'live-run',
    'hazard': 'a run in progress executes this checkout and its .venv; changing either mid-run makes its '
    'result describe a tree that never existed.',
    'remedy': 'If the thing in use is the .venv (a lost package), rebuild it beside the live one, which the guard '
    f'admits: {PYTHON_SLOT} -m dev_lab.dev.dep --bootstrap <root> (or under uv run --no-project --with dev-lab). '
    'Otherwise work in another worktree (git worktree add --detach .claude/worktrees/<name> <sha>), wait for '
    f'the run, or stop it yourself: {PYTHON_SLOT} -m dev_lab.dev.stoprun --pid <pid>.',
    'needs': None,
    'refuses': (
        'git merge origin/integrate/main',
        'git -C .claude/worktrees/x merge --no-ff lane/x',
        'git checkout -- src/a.py',
        'git switch main',
        'git cherry-pick 4a4e8b13f',
        'git restore src/a.py',
        f'{_NT} -m dev_lab.dev.dep --sync',
        f'{_POSIX} -m dev_lab.dev.dep --lock-upgrade',
        # PLANTED control: the in-place sync of the same tree the bootstrap below is admitted for.
        'uv sync',
        'uv sync --frozen',
        'uv pip install requests',
        'uv run pytest tests/a',
        'uv --directory .claude/worktrees/x sync',
        'uv lock --upgrade',
        'pip install requests',
        f'{_NT} -m pip install requests',
        'git -c core.autocrlf=false -C .claude/worktrees/x merge lane/x',
        'git --no-pager checkout main',
        'python -m dev_lab.dev.netverb --cwd ../x -- git pull --ff-only',
    ),
    'permits': (
        'git status',
        'git log --oneline -5',
        'git diff --stat',
        'git show HEAD:src/a.py',
        'git merge-base --is-ancestor a b',
        f'{_NT} -m dev_lab.dev.dep --dry-run',
        'uv pip list',
        'uv lock --check',
        'pip list',
        'git -c core.pager=cat log -3',
        # Read-only spellings of mutating verbs (2026-11-16): the index or the stash list, never the tree.
        'git stash list',
        'git stash show -p stash@{0}',
        'git restore --staged src/a.py',
        'git rm --cached src/a.py',
        'python -m dev_lab.dev.netverb --cwd ../x -- git fetch origin',
        # The recovery door for a live tree's broken venv (2026-11-29).
        f'{_POSIX} -m dev_lab.dev.dep --bootstrap .claude/worktrees/x',
        (
            'uv run --no-project --with "dev-lab @ git+https://example.invalid/dev-lab@integrate/main" python -m '
            'dev_lab.dev.dep --bootstrap .claude/worktrees/x'
        ),
    ),
}
