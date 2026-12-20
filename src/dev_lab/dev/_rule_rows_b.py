"""The rules registry, SECOND half -- pure DATA, the same row shape as ``_rule_rows.py``.

A second file because the first is pinned at its measured size (`tests/test_arch_module_size_alarm.py`)
and a registry that only grows cannot live in one module under a band that only falls.
It is a SIZE split, the one SPLIT-BY-CONCEPT names as debt (`tests/test_arch_modules_split_by_concept.py`);
a new row with a concept of its own goes to a module named for that concept (``_rule_rows_branches.py``).
"""

from __future__ import annotations

ROWS: tuple[tuple[str, str, tuple[str | tuple[str, str], ...]], ...] = (
    (
        'REPORTS-LIVE-IN-MEMORY',
        (
            'A report a person or agent WRITES -- an audit, analysis, design, plan, findings or workflow write-up '
            '-- is a dated memory entry under `.claude/memory/<yyyy>/<mm>/<dd>/` in the MEMORY-SHAPE (or, while '
            'its work is live, the journal of a user-opened task in the global task ledger), never a file '
            'under `output/`, which holds only what a program can regenerate (run logs, run records, '
            'measurements, charts, caches), and the agent guard refuses a Write/Edit or a shell redirect creating '
            'a Markdown file under any `output/`.'
        ),
        ('tests/test_dev_reportplace.py',),
    ),
    (
        'CODE-IN-CODE-ROOTS',
        (
            'Source code lives only under a root the repo DECLARES for code -- an allow-list walked over the '
            'filesystem rather than the index, so an untracked probe in an output or data directory is refused '
            'instead of accumulating there -- with a fix in the function that owns the behavior and a one-off in '
            'scratch.'
        ),
        ('tests/test_arch_code_placement.py', 'tests/test_dev_codeplace.py'),
    ),
    (
        'SCRATCH-IS-NEVER-COMMITTED',
        (
            'Scratch is the one place an agent may leave a one-off, visible to git status but never committed '
            'beyond its README (or at all, where the repo declares scratch_anchor = false), and each one-off '
            'leaves by promotion into src with tests or by deletion, its '
            'finding recorded in memory as numbers, never by a move into scripts.'
        ),
        ('tests/test_arch_code_placement.py', 'tests/test_dev_scratch.py'),
    ),
    (
        'STRAY-FILE-REFUSED',
        (
            'An untracked, non-ignored file outside the declared stray roots (scratch, plus what the repo '
            'declares) is a defect found the moment it appears, not at review: a file somebody meant is staged, '
            'an artifact a program wrote goes to the dated output tree and the program is fixed to write there, '
            'a one-off goes to scratch, a file a known retirement declares gone is deleted through its door and '
            'never staged, and the census runs after every shell command, at the end of a turn '
            'and after every commit, naming each one with its remedy.'
        ),
        ('tests/test_arch_code_placement.py', 'tests/test_dev_strays.py'),
    ),
    (
        'WRITES-STAY-IN-THE-TREE',
        (
            'An agent never writes into a write-prone root -- the OS temp dir (Git Bash `/tmp` included), the drive '
            'root or home `tmp`, `temp`, `var` or `src`, or loose into the home -- because nothing scans, ignores or '
            'cleans a file there: an artifact goes to the dated output tree, an experiment to scratch. The roots are '
            'one declared set the machine file may extend; the write hook and the shell guard refuse, the Stop hook '
            'names what a session left, the sweep ages old temp entries out. A checkout under such a root is no '
            'exemption (2026-11-06); OneDrive, a checkout`s siblings and `$CLAUDE_JOB_DIR/tmp` are refused '
            'the same way (2026-11-23).'
        ),
        ('tests/test_dev_writeroots.py', 'tests/test_dev_tmpsweep.py'),
    ),
    (
        'FORGE-THROUGH-THE-DOOR',
        (
            'Issue and pull-request reads and writes go through `python -m dev_lab.dev.forge` (`issue '
            'list|view|create|comment|close`, `pr create|view`, the token through `auth login|status`), never '
            '`gh`, `tea` or a raw API call, so every write the forge receives says which machine and which agent '
            'wrote it, and a write the door has no verb for is reported to the integrator, not routed around.'
        ),
        ('tests/test_dev_forgework.py', 'tests/test_dev_hooks.py', 'tests/test_dev_agenthooks.py'),
    ),
    (
        'VERDICT-AS-STATUS',
        (
            'A verdict reaches the forge as a commit STATUS on the exact commit it judged, in a named context, '
            'carrying the verdict line (PASS is success, FAIL is failure, INCONCLUSIVE publishes nothing, and a '
            'commit with no status at all is read UNCLAIMED, never INCONCLUSIVE), while a verdict about a dirty or '
            'moving tree names no commit and is not posted, and a failed publish never changes the verdict or its '
            'exit code.'
        ),
        ('tests/test_dev_forgestatus.py', 'tests/test_dev_verify.py'),
    ),
    (
        'ISSUE-IS-INTENT',
        (
            'An issue records INTENT only: its state (todo, in progress, ready, done) is DERIVED from the refs on '
            'origin and the gate status of a lane tip, never kept by hand in a label or a field, a claim is a '
            'stamped comment naming a branch, conflicting claims are reported for the human, and a chat message or '
            'an @-mention is a hint, never a trigger.'
        ),
        ('tests/test_dev_forgeissue.py',),
    ),
    (
        'WORKTREES-STAY-INSIDE',
        (
            'Every checkout of a repository -- a linked worktree, a moved one, a clone made for it -- lives under '
            '`<toplevel>/.claude/worktrees/<name>`, never beside or outside the repository, where it would be '
            'outside every scan, ignore rule and search the repository runs over itself.'
        ),
        ('tests/test_dev_worktreeplace.py', 'tests/test_dev_hooks.py'),
    ),
    (
        'NO-REFLECTION',
        (
            'No tracked Python outside attic/ and archived/ calls getattr, hasattr, setattr or delattr, defines '
            '__getattr__, or routes the same probe through vars() or __dict__ -- a field is read by attribute '
            'access, a capability by isinstance against a Protocol, a dataclass by dataclasses.fields/replace, a '
            'name-keyed choice by an explicit dict -- and an irreducible boundary is a named allow-set entry '
            'carrying its reason.'
        ),
        ('tests/test_arch_production_carries_no_reflection.py',),
    ),
    (
        'PROJECT-FILES-HAVE-ONE-SOURCE',
        (
            'Every project-level file a repository tracks -- ignore and attribute files, the Makefile, hook and '
            'lint configuration, agent hook wiring, CI -- is, per one list, either rendered from a family base '
            'plus the repo`s declared delta or named as the repo`s own with the reason, and a file in neither, a '
            'hand edit to a rendered one, or a delta restating its base is refused.'
        ),
        ('tests/test_dev_famfiles.py', 'tests/test_dev_famconfig.py'),
    ),
    (
        'SPLIT-BY-CONCEPT',
        (
            'A module past the band is split along a CONCEPT, and the new module is named for it -- never into a '
            'sibling that only holds the overflow (`rows.py` + `rows_b.py`, `_2`, `_part2`, `_more`): a suffix '
            'that orders rather than names makes every reader learn which half holds what.'
        ),
        ('tests/test_arch_modules_split_by_concept.py',),
    ),
    (
        'AUTO-MODE-RUNS-THE-DOORS',
        (
            'In Claude Code and Codex auto mode the family`s checked doors run unprompted through one narrow allow '
            'row per door, rendered for both clients from one table; destructive LOCAL cleanup (merged branches, '
            'clean worktrees, an agent`s own gate run) goes through a door that re-checks its precondition; remote '
            'deletions are never automatic and stay with a human (pushes: MAIN-SESSION-PUBLISHES); and a worktree '
            'is removed, or its branch deleted, only when it is CLEAN (nothing modified, staged or untracked), '
            'its work committed or cleared by a human first, never moved aside by a door.'
        ),
        ('tests/test_dev_autodoors.py', 'tests/test_dev_branchset_apply.py', 'tests/test_dev_worktrees.py'),
    ),
    (
        'INJECTED-TEXT-IS-PROGRESSIVE',
        (
            'Text injected into an agent`s context -- a hook refusal, a door, a rule summary -- is the short '
            'essential within a declared budget of TOTAL LINES and MAX CHARACTERS PER LINE measured on the text as '
            'injected, ending in a pointer to the doc that holds the reasoning and history; a surface may declare a '
            'larger budget only WITH A REASON, and before any injected text is shortened its full wording moves '
            'into that doc.'
        ),
        ('tests/test_dev_disclosure.py',),
    ),
    (
        'VERDICTS-FROM-THE-FORGE',
        (
            'A verdict is a fact about (tree, env key, part), produced ONCE after the push by the forge serve host '
            'that claims its `tests/<part>` part, and read from the forge. No pre-push hook runs a test, a full '
            'tier refuses outside the producer naming the remedy (push, then read the part), a targeted measure '
            'needs no claim, and a producer cites a stored PASS of its key rather than re-run. ONE EXCEPTION '
            '(ruling D50-1): a box its machine file `[serve]` declares a producer of the part, not revoked, posts '
            'it after a FULL run of a clean tree at a pushed sha on a fresh lock; a sampled share of its records '
            'is re-run elsewhere, and repeated contradictions revoke the box.'
        ),
        (
            'tests/test_dev_producer.py',
            'tests/test_dev_verify.py',
            'tests/test_dev_forgeserve.py',
            'tests/test_dev_pushgate.py',
            'tests/test_dev_inflight.py',
            'tests/test_dev_runcache.py',
            'tests/test_dev_workstationverdict.py',
        ),
    ),
    (
        'MAIN-SESSION-PUBLISHES',
        (
            'A main session publishes without waiting for a user decision -- it fast-forwards and pushes its trunk '
            'branches, in its own repo or a sibling, through narrow allow rows rendered as data (`git merge '
            '--ff-only`, and the push through the repo`s retry wrapper, a raw push only where it has none) -- '
            'while a force push and a remote-branch deletion stay refused by deny rows and a subagent is refused '
            'every push by SUBAGENT-NO-PUSH.'
        ),
        ('tests/test_dev_autodoors.py', 'tests/test_dev_hooks.py'),
    ),
    (
        'SUBAGENT-NO-PUSH',
        (
            'A subagent never publishes (no push, no PR opened or readied, no skipped hook)'
            ': it commits on its lane and hands the SHA back '
            'to the main session, which merges and pushes, the forge produces the verdict '
            '(VERDICTS-FROM-THE-FORGE), and a targeted measure of the tests it touched stays its own.'
        ),
        ('tests/test_dev_hooks.py', 'tests/test_dev_agenthooks.py'),
    ),
    (
        'HEAVY-IS-THE-MAIN-SESSIONS',
        (
            'The main session alone coordinates heavy testing: requesting a full or heavy run on the producer '
            '(`forge request`, an HPC submit) and reading its verdict is its; a subagent runs only light local '
            'measures of the paths it touched (`dev_lab.dev.verify -- <paths>`), never a heavy, gate or full '
            'selection, and hands the request to the main session; no local machine runs heavy tests '
            '(VERDICTS-FROM-THE-FORGE).'
        ),
        ('tests/test_dev_hooks.py',),
    ),
    (
        'PR-REVIEW-IS-ONE-SHOT-ADVICE',
        (
            'The PR review is ONE independent acceptance check per PR with advice: the repo-declared command '
            '(`[tool.dev_lab.review] command`), run by the forge -- which holds no model client, prompt or key -- '
            'once on a ready PR and again only when its own change has grown or a session asks, its stdout read as '
            'the versioned findings JSON (an unknown `schema_version` refused by name); its `tests/review` is '
            '`success` once it ran and `failure` only on a security finding (or a continuation`s open carried '
            'finding, LANDED-BRANCH-CONTINUES), a review that could not run merges '
            'with an `Unreviewed:` line, and one session keeps one task in one PR -- a PR is never split for its '
            'review. It replaced the per-PR seat first review (D173): its security finding holds the PR at every '
            'door, and each design or correctness finding is filed once as a backlog row of the PR`s task at '
            'landing (`judgefindings`); its prompt carries the review lenses, every lens it was recorded to have '
            'missed (`forge review missed`) first (D171).'
        ),
        (
            'tests/test_dev_forgereview.py',
            'tests/test_dev_forgeserve.py',
            'tests/test_dev_judgefindings.py',
            'tests/test_dev_judgelenses.py',
        ),
    ),
    (
        'FORMATS-MIGRATE-ONCE',
        (
            'A change to a persisted format a tool writes -- a run journal, a record, a state file, a ledger, a '
            'config -- migrates the stored records ONCE and deletes the old reader in the same change, and a '
            'record still at an older schema is refused by name with the instruction that migrates it, because '
            'a reader that upgrades on read keeps every old shape a supported input forever '
            '(no-backward-compatibility).'
        ),
        ('tests/test_arch_formats_migrate_once.py',),
    ),
    (
        'ALL-EXTRAS-REFUSED',
        (
            'Every environment selects its extras for its need-set from the repo`s ONE declaration '
            '(`[tool.dev_lab.dep] extras` + `needs`, read by `lab_commons.extras`): a CI part syncs the declared '
            'extras plus those its need-set maps to (`dev_lab.dev.depneeds flags`), a cluster build and a research '
            'job likewise (user, 2026-11-20: most tasks need no torch). No step syncs every extra: a rendered '
            '`--all-extras` / `--extra all` is refused at render, `[tool.lab_commons.hpc] install` is retired, and '
            'a repo with optional dependencies and no declared extras is refused by name.'
        ),
        ('tests/test_dev_ciworkflows.py', 'tests/test_dev_depneeds.py'),
    ),
    (
        'TYPED-VALUES-ARE-SHOWN',
        (
            'Every value a person types -- a secret, a token, a one-time code -- comes through '
            '`dev_lab.dev.ask` (`value()`/`code()`), shown as typed and checked against its declared shape before '
            'anything is spent (D94); no tracked code in any family repo reads one hidden (`getpass`, a `msvcrt` '
            'key loop, a silent shell `read`, echo switched off, a PowerShell secure string or intercepted key, a '
            'JavaScript prompt hiding its echo). A kit that is not current -- its venv off its `uv.lock` pin, or '
            'its checkout past the lag window behind its integration branch -- prompts nobody: it refuses naming '
            'the pull and sync doors (`dev_lab.dev.secretkit`).'
        ),
        ('tests/test_famtests_hiddenintake.py', 'tests/test_dev_secretkit.py', 'tests/test_dev_ask.py'),
    ),
)


#: Shared required checks; the execution owner also runs them for command/data family producers.
#: Read by :mod:`dev_lab.dev.rules` into :attr:`Rule.always_on`; nothing else names them.
#: MODULE-SIZE-ALARM is opt-in: a repo enables it once it declares [tool.dev_lab.layout] and its directories fit.
ALWAYS_ON: frozenset[str] = frozenset({'SCRIPT-MATCHES-LANGUAGE', 'REM-RETIRED', 'TYPED-VALUES-ARE-SHOWN'})
