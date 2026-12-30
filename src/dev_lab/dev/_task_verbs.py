"""THE TASK VERBS: every verb of :mod:`dev_lab.dev.task`, who may call it, its arguments and what it does."""

from __future__ import annotations

from typing import Final

__all__ = ['VERBS']

#: Every verb: ``(verb, who, arguments, what it does)``; ``help`` prints it.
VERBS: Final = (
    (
        'open',
        'user',
        '<slug> "<goal>" [--seat <seat>]',
        "open a task and its task:<slug> issue (spends the user's /task open grant)",
    ),
    ('seat', 'user', '<slug> <seat>', "change the task's seat (spends the user's /task seat grant)"),
    ('roles', 'user', '<slug> <role>...', "set the task's standing session roles (D207) under the user's grant"),
    (
        'close',
        'user',
        '<slug> ["<reason>"] [--journal-only D<n>,...]',
        'refused while a pr/<slug>/* head is unmerged; close its issue, archive, commit, prune its merged heads',
    ),
    (
        'start',
        'agent',
        '[--take | --source-only] <slug>/<feature>',
        '<slug>/integration: claim it (ref, worktree, draft PR); <slug>/<feature>: a local lane; no slug: refused',
    ),
    (
        'request',
        'agent',
        (
            'open <slug> "<goal>" [--seat <seat>] | close <slug>... | seat <slug> <seat> | modules <slug> <module>... '
            '| allocate|release <slug> <host> <what> | batch <file.toml>'
        ),
        (
            'ask the user: ONE `approve <code>` grants every item '
            '(hooks off: `! python -m dev_lab.dev.taskauthority approve <code>`)'
        ),
    ),
    (
        'modules',
        'agent',
        '<slug> <module path>...',
        "set the task's TASK.md modules (D506) under the user's `modules` grant; a module another task claims refuses",
    ),
    (
        'own',
        'agent',
        '<slug> <file>...',
        'add files no open task owns to its modules, with no grant: they are taken from nobody (one owned: `modules`)',
    ),
    (
        'allocate',
        'agent',
        '<slug> <host> <account|software> [--ruling <task>:D<n>]',
        (
            "add host:what to the task's TASK.md allocations under the user's `allocate` grant, or their journaled "
            'ruling that names it (--ruling); hosts-config must record the reach (CONFIG-IS-ACCESS-TASK-IS-ALLOCATION)'
        ),
    ),
    (
        'release',
        'agent',
        '<slug> <host> <account|software> [--ruling <task>:D<n>]',
        (
            "drop host:what from the task's TASK.md allocations under the user's `release` grant, or their journaled "
            'ruling that names the task (--ruling); an entry the task does not hold refuses. Moving to another '
            'account: allocate the new, release the old'
        ),
    ),
    ('apply', 'agent', '<code>', 'apply an approved request: every item checked first, then each in order'),
    ('log', 'branch', '"<progress>"', 'a progress line'),
    (
        'decide',
        'branch',
        (
            '"<decision>" [--reason "<the user words>"] [--supersedes D<n>[:<item>|:<slug>:Q<n>]]... [--standing] '
            '[--broadcast [--replace-hand-edit]] [--answers <slug>:Q<n>]... [--blocks B<n>]...'
        ),
        (
            "a decision, numbered D<n>; --reason marks it the user's ruling when the session transcript shows the "
            'user typed those words; --broadcast also regenerates the broadcast issue body and comments there; '
            '--answers closes those open questions as ruled by it; --blocks keeps items from `task next` while it lives'
        ),
    ),
    (
        'ratify',
        'branch',
        'D<n> [--reason "<the user words>"] [--session <id>]',
        "mark D<n> the user's ruling when that session's transcript (default this one) shows the user typed its words",
    ),
    (
        'rulings',
        'agent',
        '[<topic words>...] [--live-only] [--broadcast]',
        'the decisions on a topic, live first, superseded marked; --broadcast regenerates the body from the journal',
    ),
    (
        'ask',
        'agent',
        (
            '"<question>" --kind <kind> --option "<a>" [--option "<b>"]... --recommend <letter> '
            '[--blocks <#pr|#issue|row>]... [--frozen <path>]... [--why "<one line>"]'
        ),
        (
            'a question awaiting a ruling, numbered Q<n> (state asked); one tap answers it; its kind routes it: '
            'proposed-row, method-option forum-first; capability-drop, frozen-receipt, account, budget to the user '
            '(PROPOSED)'
        ),
    ),
    (
        'asks',
        'agent',
        '[--older <age>] [<slug>]',
        'every open question of the ledger, oldest first: age, state, recommendation, what it blocks (PROPOSED)',
    ),
    ('present', 'agent', '', 'every asked user-route question as ONE numbered batch, each marked presented (PROPOSED)'),
    (
        'escalate',
        'agent',
        '<slug>:Q<n> "<why>"',
        'send a forum-first question on to the user, naming why the forum cannot settle it (PROPOSED)',
    ),
    (
        'withdraw',
        'agent',
        '<slug>:Q<n> "<why>"',
        'withdraw a question: a duplicate, moot, or answered by the D<n> it names (PROPOSED)',
    ),
    ('open-item', 'branch', '"<text>"', 'an open item, numbered O<n>'),
    ('close-item', 'branch', 'O<n> ["<how>"]', 'close an open item'),
    ('handoff', 'branch', '"<text>"', 'what the next session picks up'),
    ('amend', 'branch', '--line <n> "<line>" --reason "<why>"', 'correct a wrong line; renumber a repeated id'),
    (
        'backlog',
        'agent',
        (
            '[add "<title>" --source <#issue|D<n>> --estimate <n>d | done B<n> | reopen B<n> --reason "<why>" '
            '| retitle B<n> "<title>" --reason "<why>" | claim B<n> --seat <seat> '
            '| assign B<n> --seat <seat> | move B<n> --to <task> | --check '
            '| --migrate-claims [--dry-run]] [--module <path>]'
        ),
        (
            "the task's work queue; retitle (PROPOSED): correct what an unfinished row states; "
            'claim: the integrator re-keys one claimed row to a known seat (D164); '
            'assign, move (PROPOSED): the integrator gives an open row to a seat, or a row to another open task; '
            "--check: every task under a week; --migrate-claims (D164); --module: the task carrying a row's owner"
        ),
    ),
    (
        'next',
        'agent',
        '[--module <path>] [--seat <seat>] [--defer B<n>]... [--reason "<why>"]',
        (
            "this seat's claimed item (any of its sessions'), else the first open one it may take, claimed; "
            '--task X serves only X, in its own order (PROPOSED); '
            '--defer skips items '
            'this session cannot take, journaled with --reason, while the item is unchanged (PROPOSED)'
        ),
    ),
    ('status', 'agent', '[<slug>]', 'the task in <= 2 KB'),
    ('list', 'agent', '', 'every open task: slug, open items, decisions, goal'),
    ('show', 'agent', '[<slug>]', 'TASK.md and the whole journal (an archived task too)'),
    ('index', 'agent', '[<slug>] [--out <toml>]', 'every decision and the clauses its citations name, as TOML'),
    ('migrate', 'owner', '<checkout>... [--dry-run]', 'the one-time move of retired stores; open tasks get issues'),
)
