"""The rules registry, INTEGRATOR part -- pure DATA, the same row shape as ``_rule_rows.py``.

How the integrator plans, decides and closes, and how a dev session owns its task (user directive 2026-11-30,
v1 #13 59279, requested in v1 #1 59314). The integrator's marker is the ``integrator-tracked`` label
(:mod:`dev_lab.dev.issuetracked`).
"""

from __future__ import annotations

ROWS: tuple[tuple[str, str, tuple[str | tuple[str, str], ...]], ...] = (
    (
        'INTEGRATOR-PLANS-AND-DECIDES',
        (
            'The integrator makes the whole plan and the final decisions. A task it hands out carries its goal, the '
            'rulings it applies (the latest wins), the design decisions already made, its acceptance test and ONE '
            'owner. Design is never delegated; a seat sends a design question back. The forge refuses the '
            '`integrator-tracked` label on a body lacking a `Goal:`/`Rulings:`/`Decisions:`/`Acceptance:`/`Owner:` '
            'line (`issuetracked`). Whether the decisions are complete is NOT ENFORCED.'
        ),
        ('tests/test_dev_issuetracked.py',),
    ),
    (
        'PRIOR-DECISIONS-FIRST',
        (
            'Before a ruling or plan, read the decision journal and the later rulings. A ruling cites the journal '
            'rows it rests on and the latest ruling wins. A tracked task without a `Rulings:` line is refused '
            '(`issuetracked`). A ruling quoting a superseded row is refused in review: NOT ENFORCED by any door.'
        ),
        ('tests/test_dev_issuetracked.py',),
    ),
    (
        'ONE-TASK-ONE-OWNER-FAN-OUT',
        (
            'One coherent outcome is one task, one owner session and one issue. It is split only across repository '
            'owners or at a pending user decision. Steps, files and layers are the owner`s fan-out. A tracked task '
            'naming other than one `Owner:` is refused (`issuetracked`); the cut itself is NOT ENFORCED. Branch '
            'ownership is ONE-BRANCH-ONE-OWNER.'
        ),
        ('tests/test_dev_issuetracked.py',),
    ),
    (
        'ASSIGN-BY-MODULE',
        (
            'The integrator assigns work only through the task ledger: TASK.md `modules:` and ONE `seat:`. A locked '
            'document`s row `owner` names its module path, never a task or seat, and row -> module -> task -> seat is '
            'derived by the longest `modules:` prefix (D488, D506). Splitting a task by any non-module key is '
            'forbidden; a cross-module move needs a user ruling and `task seat` or `task modules` under the user`s '
            'grant. `task seat` refuses a second seat or a split key (`_task_record.check_seat`), `task modules` a '
            'module another open task claims, naming both (`taskmodules.check_modules`), and `famtests.moduleowners` a'
            ' row owner naming a task or seat. Every source file (src/, rust/) and every data/cases/<dir> belongs to '
            'ONE task`s `modules:` (D178): the `owned-files` pre-commit row refuses an added one no task covers, '
            'naming `task request modules`; the ones already unowned are a ratchet whose pinned count only falls '
            '(`ownedfiles`).'
        ),
        (
            'tests/test_dev_taskbatch.py',
            'tests/test_dev_taskmodules.py',
            'tests/test_dev_moduleowners.py',
            'tests/test_dev_ownedfiles.py',
        ),
    ),
    (
        'NEVER-STOP',
        (
            # Why: user ruling D505 (2026-12-04): the family-wide seat workflow is rule rows, not a goal file.
            'Blocked is not a status: while one item waits, a seat takes the next one. The Stop row '
            '(`taskbacklog stop`) holds a main session whose task still holds an open backlog item, once per turn, '
            'naming the item and `task next`; a seat idling with an empty queue is NOT ENFORCED (D505).'
        ),
        ('tests/test_dev_taskbacklog.py',),
    ),
    (
        'WORK-FROM-THE-QUEUE',
        (
            # Why: user ruling D505 (2026-12-04).
            'A seat takes its work with `task next` and sees it with `task backlog`. `task next` returns the '
            'session`s unfinished claim, else claims the first open item of its task; `--module <path>` derives the '
            'task from a consumer row`s owner module through TASK.md `modules:` (D505, D506). Work taken outside '
            'the queue is NOT ENFORCED.'
        ),
        ('tests/test_dev_taskbacklog.py', 'tests/test_dev_taskmodules.py'),
    ),
    (
        'PROPOSED-BEFORE-COMMIT',
        (
            # Why: user ruling D505 (2026-12-04), restating D267/D384; scope by user ruling D227 (2026-12-14).
            'A new user-visible term, verb, schema row or frozen change waits as PROPOSED for a receipt. It goes to '
            'the integrator as PROPOSED and is never committed without one. User-visible is a verb, flag, rule ID, '
            'trailer, config key or term; a private implementation name needs no receipt and no PROPOSED mark '
            '(D227). A frozen path, and a RULED row of a rows-mode path, changes only under a `User-Ruling: D<n>` '
            'trailer citing the user`s own words (`frozen`, `_frozen_rows`); a new rule ID or verb lands only under a '
            '`Proposed: <NAME>` trailer and a journaled receipt (`proposedwall`); a new term, flag or config key is '
            'NOT ENFORCED (D267, D384, D505, D227).'
        ),
        ('tests/test_dev_frozen.py', 'tests/test_dev_frozen_rows.py', 'tests/test_dev_proposedwall.py'),
    ),
    (
        'CHECK-RULINGS-BEFORE-ASKING',
        (
            # Why: user ruling D505 (2026-12-04).
            'Before asking the user, a seat reads `task rulings <term> --live-only`. A question the live rulings '
            'already answer is not asked, and the latest ruling wins (PRIOR-DECISIONS-FIRST); `task rulings` lists '
            'the live rows on a topic, superseded ones dropped. Asking without reading is NOT ENFORCED (D505).'
        ),
        ('tests/test_task_rulings.py',),
    ),
    (
        'CLOSE-ON-VERIFIED-ORIGIN',
        (
            'A tracked issue closes only on the integrator`s verification: the head on origin and the acceptance '
            'result. A relay or forum post never closes it, nor a typed claim: `forge issue close N` on an '
            '`integrator-tracked` issue is refused, naming `forge task verify N --close`, which derives '
            '"Verified: <sha> on origin/<integration>; acceptance: <result>" from origin; the line is posted, then '
            'the issue closes through the one close function (`issuetracked.close`).'
        ),
        ('tests/test_dev_issuetracked.py',),
    ),
)
