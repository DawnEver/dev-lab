"""The agent deny registry, FIRST half -- pure DATA, one row per UNIVERSAL denied command shape.

A row is a mapping read by :mod:`dev_lab.dev.hooks`, which is the machinery. The seam is the one
`tests/test_arch_registry_data_is_separate.py` already argues for the rules registry, for the same
reason: a table edited through the module that checks it drifts away from what it describes, because
the same edit that adds a row can relax the check that would have refused it.

WHAT A ROW HOLDS, and every field is load-bearing:

``id``        the stable handle a consuming repo cites when it supplies a remedy.
``pattern``   the regex, in the subset JavaScript and Python spell identically (the engine that
              runs it is JS; the tests that prove it compiles are Python).
``matches``   ``'command'`` -- the pattern NAMES the command, so the engine anchors it at the start
              of a shell segment -- or ``'argument'``: the pattern names an OPTION, whose command
              varies, so it is searched anywhere in the segment. This mirrors the engine's own
              ``matches`` field exactly and is a property of the ROW, not of the parser.
``hazard``    WHY the shape is refused, as ONE clause. The full reasoning and its incidents live in
              ``docs-src/dev/refusals.md#<id>``, which the rendered refusal points at.
``remedy``    WHAT TO DO INSTEAD. **Non-optional, and this is the whole design.** A rule that seals
              a road with no exit gets routed around rather than obeyed -- measured in this family
              over several months on a `uv` rule that named no alternative. Where the exit is a file
              in the consuming repo, the text carries the ``{remedy}`` placeholder and the row also
              names ``needs``; the rule is then NOT SHIPPED to a repo that supplies no such file.
``needs``     the KIND of repo artifact the remedy requires, or ``None`` when the remedy is a plain
              command every checkout already has (git's own verbs). This is the ID-plus-mechanism
              split `dev_lab.dev.rules` already uses: the statement is universal, the thing that
              resolves it lives in one tree.
``allow``     a regex that opens the rule for a spelling that is sanctioned EVERYWHERE, independent
              of any repo (``WORKTREE-BASE-IS-EXPLICIT`` and ``FORGE-WRITE-VIA-GH-API`` have one).
              A consumer's remedy may add a second opening; the two are combined by the machinery,
              never merged here.
``refuses``   command SEGMENTS this row must fire on, and ``permits`` near-misses it must not. Both
              are proof carried by the row, so a row cannot arrive without a control -- and a
              ``permits`` entry may not lean on any repo's remedy, because this file has no repo.

WHAT IS NOT HERE, AND WHY -- the judgment this file records. A shape whose HAZARD TEXT WOULD BE
FALSE in another repo stays in the repo that has the hazard, however tempting the generalization:

* repo-specific dependency mutation rules (``uv sync``, ``pip install``). Each checkout owns its
  ``.venv``; the hazard is bypassing that repo's checked dependency door, not borrowing a shared
  environment. These rows require the adopting repo's concrete mutation door and verdict anchors.
  The family bootstrap door creates a missing owned environment; arbitrary installers stay closed.
* the worktree LEDGER rules (a lane registered in one repo's ledger). Three of the four repos have
  no ledger, so that reason is false there. The LOCATION itself is no longer in this list: the user
  ruled on 2026-10-03 that a checkout outside its repository is forbidden family-wide, for a reason
  every repo shares -- a tree outside the repo is outside every scan, ignore and search the repo runs
  -- so ``WORKTREES-STAY-INSIDE`` below is universal and derives its path from
  :data:`dev_lab.dev.worktreeplace.WORKTREES_REL`.

ROWS ARE NEVER DELETED TO MAKE SOMETHING PASS, and the repair for a row whose pattern misfires is a
sharper pattern with the near-miss added to ``permits`` -- never a narrower claim.
"""

from __future__ import annotations

from lab_commons.hpc.retired import RETIRED

from dev_lab.dev._deny_background_row import BACKGROUND_BOUNDED
from dev_lab.dev._deny_cicron_row import CI_CRON_NEEDS_CONSENT
from dev_lab.dev._deny_commithooks_row import COMMIT_HOOKS_RUN
from dev_lab.dev._deny_consent_row import CONSENT_CODE_FROM_THE_USER
from dev_lab.dev._deny_delete_row import RECURSIVE_DELETE
from dev_lab.dev._deny_familyrepo_row import FAMILY_REPO_IS_CHECKED_OUT
from dev_lab.dev._deny_forge_rows import FORGE_WRITE_ROWS, VENV_PYTHONS
from dev_lab.dev._deny_frozen_row import USER_FROZEN_FILES
from dev_lab.dev._deny_grep_row import RECURSIVE_GREP
from dev_lab.dev._deny_hookswired_row import HOOKS_ARE_WIRED
from dev_lab.dev._deny_hpc_row import HPC_THROUGH_THE_DOOR
from dev_lab.dev._deny_interpreter_row import BARE_INTERPRETER, BARE_PYTHON
from dev_lab.dev._deny_journal_row import JOURNAL_CITES
from dev_lab.dev._deny_ledger_row import LEDGER_WRITES_THROUGH_ITS_DOOR
from dev_lab.dev._deny_liverun_row import LIVE_RUN
from dev_lab.dev._deny_machinefile_row import MACHINE_FILE_IS_RENDERED
from dev_lab.dev._deny_mainstays_row import MAIN_CHECKOUT_STAYS_ON_INTEGRATION
from dev_lab.dev._deny_nobackup_row import NO_BACKUP_COPIES
from dev_lab.dev._deny_outputcode_row import OUTPUT_HOLDS_NO_CODE
from dev_lab.dev._deny_push_rows import PUSH_ROWS
from dev_lab.dev._deny_remote_row import REMOTE_WRITE
from dev_lab.dev._deny_report_row import REPORTS_LIVE_IN_MEMORY
from dev_lab.dev._deny_status_row import STATUS_VIA_DOORS
from dev_lab.dev._deny_subagent_heavy_row import HEAVY_IS_THE_MAIN_SESSIONS
from dev_lab.dev._deny_subagent_row import MAIN_ONLY_DOOR, SUBAGENT_NO_PUSH
from dev_lab.dev._deny_uvsync_row import ENVIRONMENT_THROUGH_DEP
from dev_lab.dev._deny_worktree_row import (
    BASE_IS_EXPLICIT_ALLOW,
    BASE_IS_EXPLICIT_PATTERN,
    WORKTREE_NAMES_ITS_TASK,
    WORKTREES_STAY_INSIDE,
)
from dev_lab.dev._deny_writeroots_row import WRITES_STAY_IN_THE_TREE
from dev_lab.dev._netverb_argv import GIT_NETWORK_VERBS, GIT_VERB_VALUED, LOCAL_REPOSITORY, UV_NETWORK_VERBS
from dev_lab.dev.worktreeplace import WORKTREES_REL


def retired_row(rule_id: str) -> str | None:
    """The replacement of a RETIRED deny-row ID, from the family's one retired registry; ``None`` when live or unknown.

    RETIRED-NAMES-REGISTERED: a retired ID lives only in :data:`lab_commons.hpc.retired.RETIRED`, keyed
    ``deny row <ID>``, so a consumer's adoption or ``[tool.dev_lab.doors]`` still keyed by one is refused BY NAME.
    """
    return RETIRED.get(f'{RETIRED_ROW_KEY} {rule_id}')


#: The retired registry's key prefix for a deny-row ID.
RETIRED_ROW_KEY = 'deny row'

_GIT_VERBS = '|'.join(verb for verb in GIT_NETWORK_VERBS if verb != 'submodule')
_UV_VERBS = '|'.join(verb for verb in UV_NETWORK_VERBS if verb not in {'pip', 'python'})
#: The shell spelling of :func:`dev_lab.dev._netverb_argv.is_network_verb`, derived from its verb lists.
#: A git verb whose repository operand is a local path is no remote (an option's separate value skipped), and a uv
#: command run ``--offline`` reaches only the cache (2026-11-26: `uv pip compile --offline` was hinted).
_GIT_VALUED = '|'.join(sorted(GIT_VERB_VALUED))
_OPTIONS = rf'(?:\s+(?:{_GIT_VALUED})\s+\S+|\s+-\S+)*'
NETWORK_VERB_PATTERN = (
    rf'(?:git(?:\s+-[Cc]\s+\S+)*\s+(?:(?:{_GIT_VERBS})\b(?!{_OPTIONS}\s+["\']?{LOCAL_REPOSITORY}["\']?(?:\s|$))'
    r'|submodule\s+update\b)'
    rf'|uv\b(?![^;&|\n]*\s--offline\b)\s+(?:{_UV_VERBS}|pip\s+(?:install|sync|compile)|python\s+install)\b)'
)

DENY_ROWS: tuple[dict[str, object], ...] = (
    LIVE_RUN,
    BACKGROUND_BOUNDED,
    JOURNAL_CITES,
    LEDGER_WRITES_THROUGH_ITS_DOOR,
    SUBAGENT_NO_PUSH,
    MAIN_ONLY_DOOR,
    HEAVY_IS_THE_MAIN_SESSIONS,
    CONSENT_CODE_FROM_THE_USER,
    USER_FROZEN_FILES,
    MACHINE_FILE_IS_RENDERED,
    COMMIT_HOOKS_RUN,
    {
        'id': 'BARE-TEST-INVOCATION',
        # `uv\s+run\s+pytest` used to stand here as a third alternative. It is GONE because the
        # engine now yields `uv run <command>` as a command POSITION, so `pytest\b` reaches it the
        # same way it already reached `timeout 900 pytest` -- and a rule carrying its own wrapper
        # list is answering a question the engine has already answered, which is how the two
        # hand-anchored rules drifted apart in the first place. `uv run pytest` stays in `refuses`.
        # A collection (`--collect-only` / `--co`) runs no test and claims no verdict, so it is the
        # door for LISTING tests in every repo, measure script or none: the lookahead admits it.
        # The lookahead stops at a shell separator, so a flag in a LATER segment admits no run.
        'pattern': r'(?:\S*python[\w.]*\s+-m\s+pytest\b|pytest\b)(?![^;&|\n]*\s--(?:collect-only|co)\b)',
        'matches': 'command',
        'hazard': 'a hand-written test line has no verdict: its exit code '
        'cannot tell a covered run from a dead or truncated one.',
        'remedy': 'Re-issue through the entry point that produces a verdict: {remedy}',
        'needs': 'verdict-entry-point',
        'refuses': (
            'pytest tests/',
            'pytest -k thing -x',
            'python -m pytest tests',
            *(f'{python} -m pytest -q' for python in VENV_PYTHONS),
            # `uv run pytest` USED to sit here. It is a SHELL LINE, not a segment, and this row's
            # examples are segments by contract (see tests/test_dev_hooks.py's docstring) -- it only
            # ever passed because the pattern hand-anchored `uv run`, which is the smell removed
            # above. It moved, WITH `uvx pytest -q` and the wrapped-heredoc shapes, to
            # test_dev_agenthooks.py, where the real engine judges it. That is a stronger control,
            # not a dropped one: it is now proved through the file the consuming repo runs.
        ),
        'permits': (
            'grep -n "pytest" src/a.py',
            f'{VENV_PYTHONS[0]} -m dev_lab.dev.verify',
            'git log --oneline -- tests/test_dev_verify.py',
        ),
    },
    *FORGE_WRITE_ROWS,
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
    *PUSH_ROWS,
    {
        'id': 'NETWORK-VERB',
        # Every verb `dev_lab.dev._netverb_argv.is_network_verb` recognizes, git's `-C`/`-c` options included.
        'pattern': NETWORK_VERB_PATTERN,
        'matches': 'command',
        'hazard': 'one transient forge failure on a network verb reads as '
        '"blocked"; the wrapper retries, then diagnoses.',
        'remedy': 'Re-issue through the retry wrapper: {remedy}',
        'needs': 'retry-wrapper',
        # A HINT (toolchain plan P3): a bare network verb loses only the retry, and the hooks a push runs
        # are the same either way; the force, delete and no-verify shapes are refusals of their own.
        'severity': 'hint',
        'refuses': (
            'git push origin HEAD',
            'git fetch --all',
            # #1036: the issue's own line (its chained form is the engine's: tests/test_dev_severity_override.py).
            'git fetch -q origin',
            'git pull --rebase',
            'git ls-remote origin',
            'git clone https://example.invalid/x.git',
            'git -C .claude/worktrees/x fetch origin',
            'git -c protocol.file.allow=always submodule update --init --recursive',
            'uv lock --upgrade',
            'uv sync --frozen',
            'uv pip install requests',
            'uv python install 3.14',
            # The planted controls for the offline permits: the same verbs online.
            'uv pip compile requirements.in',
            'git fetch --depth 1 origin',
            'uv lock; echo --offline',
        ),
        'permits': (
            'git status',
            'git log --oneline -5',
            'git commit -m "mention a push in prose"',
            'git submodule status',
            'git -C x log -- fetch',
            # A repository named by a local path is no remote (2026-11-16).
            'git -C . fetch . lane/x:lane/y',
            'git fetch ../sibling main',
            'git push C:/x/repo HEAD:lane/x',
            'uv pip list',
            'uv --version',
            'uv python find 3.14',
            # Offline: the cache only, or a local repository behind an option's value (2026-11-26).
            'uv lock --offline',
            'uv pip compile --offline requirements.in',
            'git fetch --depth 1 ../sibling',
            'git fetch ~/repos/sibling main',
        ),
    },
    ENVIRONMENT_THROUGH_DEP,
    {
        'id': 'RAW-PROCESS-KILL',
        'pattern': (
            r'(?:\btaskkill\b[^\n]{0,200}?[/-]{1,2}(?:PID|IM|T|F)\b'
            r'|\bStop-Process\b[^\n]{0,200}?-(?:Id|Name|InputObject)\b'
            r'|\bkill\s+(?:-(?:9|TERM|KILL)\s+)?\d+)'
        ),
        'matches': 'argument',
        'hazard': 'a raw kill stops only what you named; the orphaned subtree keeps holding the box.',
        'remedy': 'Kill the process TREE by its root pid, children first: {remedy}',
        'needs': 'process-tree-killer',
        'refuses': (
            'taskkill /PID 1234 /T /F',
            'taskkill /IM python.exe /F',
            'Stop-Process -Id 1234',
            'Stop-Process -Name python',
            'kill -9 1234',
        ),
        'permits': (
            'Get-Process -Id 1234',
            'tasklist /FI "IMAGENAME eq python.exe"',
            'git commit -m "reap the orphan shells"',
        ),
    },
    {
        'id': 'WORKTREE-BASE-IS-EXPLICIT',
        'pattern': BASE_IS_EXPLICIT_PATTERN,
        'matches': 'command',
        'allow': BASE_IS_EXPLICIT_ALLOW,
        'hazard': '`git worktree add` with no commit-ish takes the current HEAD, '
        'which on a shared checkout is rarely the tree you meant.',
        'remedy': f'Name the commit the tree starts from: git worktree add --detach {WORKTREES_REL}/<name> <sha>',
        'needs': None,
        # A HINT (toolchain plan P3): a tree cut at the wrong commit is removed and re-added; nothing is lost.
        'severity': 'hint',
        'refuses': (
            'git worktree add ../probe',
            'git worktree add --detach /tmp/probe',
            'git worktree add -b fix/x .claude/worktrees/x',
            'git worktree add .claude/worktrees/x -b fix/x',
            'git -C C:/work/lab-commons worktree add --detach C:/work/lab-commons/.claude/worktrees/x',
        ),
        'permits': (
            'git worktree add --detach .claude/worktrees/probe 4a4e8b13f',
            'git worktree add .claude/worktrees/probe origin/main',
            # MEASURED 2026-10-04: both of these were refused as "no commit-ish" -- `-b <branch>` in
            # either position, and a command that did not END at the commit-ish.
            'git worktree add -b fix/x .claude/worktrees/x origin/main',
            'git worktree add .claude/worktrees/x -b fix/x 4a4e8b13f',
            'git worktree add -b fix/x .claude/worktrees/x main',
            'git worktree add --detach .claude/worktrees/p 4a4e8b13f && git -C .claude/worktrees/p switch -c fix/p',
            'git worktree list',
            'git worktree lock .claude/worktrees/probe',
        ),
    },
    # Before WORKTREES-STAY-INSIDE: a clone of a repo this machine already has is THAT refusal, wherever it lands.
    FAMILY_REPO_IS_CHECKED_OUT,
    WORKTREES_STAY_INSIDE,
    WORKTREE_NAMES_ITS_TASK,
    BARE_INTERPRETER,
    BARE_PYTHON,
    RECURSIVE_GREP,
    RECURSIVE_DELETE,
    REPORTS_LIVE_IN_MEMORY,
    OUTPUT_HOLDS_NO_CODE,
    NO_BACKUP_COPIES,
    WRITES_STAY_IN_THE_TREE,
    STATUS_VIA_DOORS,
    CI_CRON_NEEDS_CONSENT,
    HPC_THROUGH_THE_DOOR,
    REMOTE_WRITE,
    # Before HOOKS-ARE-WIRED: leaving or committing on a main checkout's integration branch is the specific harm.
    MAIN_CHECKOUT_STAYS_ON_INTEGRATION,
    # LAST: it prefilters every history-writing git verb, so a row naming the specific harm (a force, an amend)
    # refuses first, by its own name; this one is asked only of a line no other row refused.
    HOOKS_ARE_WIRED,
)
