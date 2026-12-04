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
            'The integrator assigns work only through the task ledger: a task`s TASK.md `seat:` names ONE seat. '
            'Splitting a task by row-id parity, a row range or any other non-module key is forbidden; a '
            'cross-module move of the whole task needs a user ruling and `task seat <slug> <seat>` (D488). `task '
            'open --seat`, `task request seat` and `task seat` refuse a seat naming a second seat or a split key '
            '(`_task_record.check_seat`); a split made outside the ledger is NOT ENFORCED.'
        ),
        ('tests/test_dev_taskbatch.py',),
    ),
    (
        'CLOSE-ON-VERIFIED-ORIGIN',
        (
            'A tracked issue closes only on the integrator`s verification: the head on origin and the acceptance '
            'result. A relay or forum post never closes it. `forge issue close N` on an `integrator-tracked` issue '
            'needs `--verified "Verified: <sha> on origin/<integration>; acceptance: <result>"` whose sha '
            '`merge-base --is-ancestor` finds there; the line is posted, then the issue closes (`issuetracked`).'
        ),
        ('tests/test_dev_issuetracked.py',),
    ),
)
