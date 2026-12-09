"""The rules registry's HOST rows -- pure DATA, the same row shape as ``_rule_rows.py``.

Every rule about what a deploy may place on a host, decided by the host's declared role.
"""

from __future__ import annotations

ROWS: tuple[tuple[str, str, tuple[str | tuple[str, str], ...]], ...] = (
    (
        'ONE-LOGIN-POLLER',
        (
            # Why: user ruling 2026-11-27 (Gitea collaboration architecture v2) -- an HPC login node is shared, and
            # one tick per repo per account, each building venvs there, was the load the cluster refused.
            'An HPC login node runs exactly ONE cron poller per account and nothing else unapproved. Its one tick '
            'does only git fetch, the forge, claims, sbatch/squeue/sacct/scancel, reading what jobs wrote and '
            'deciding merges; every build (venv, native, needs probes) runs in a Slurm prep job. `deploy`, '
            '`ci-resume` and `look crontab` refuse a crontab holding more than one marked line or any unmarked family '
            'line, naming each. The door: `hpcaccount deploy` writes the one line; an unmarked family line is '
            "deleted by the account's holder."
        ),
        ('tests/test_hpc_one_login_poller.py',),
    ),
    (
        'SCHEDULER-ONLY-FOR-SERVING',
        (
            # Why: user, 2026-11-20 -- "why would a research host need cron?"; a crontab call on a research deploy
            # refused it on a cluster that forbids crontab, though it wanted zero lines.
            'A scheduler (cron line, timer, scheduled task) exists only to tick a SERVING role queue. A role '
            'deploy steps are DERIVED from its role declaration (serves); a role that does not serve has no '
            'scheduler step, no tick and no serving gate of any kind, and nothing reads or writes its scheduler. '
            'Our marked lines left on such an account are dropped through the explicit door (`deploy --remove`).'
        ),
        ('tests/test_hpc_scheduler_only_for_serving.py', 'tests/test_ops_configcheck.py'),
    ),
    (
        'SSH-HOST-KEY-DECLARED',
        (
            # Why: 2026-11-20, a new workstation's break-glass and consent doors died on a bare "Host key
            # verification failed" -- no host key was declared anywhere and the refusal named no door.
            "A declared ssh endpoint's host key is declared once (the family's [ssh.host_keys], from a trusted "
            'source, never a keyscan from the machine asking) and every door to it checks that key strictly. '
            'A missing or placeholder key refuses before ssh runs and a mismatch is named, each with the '
            'declaration and how to fill it.'
        ),
        ('tests/test_dev_remote_host_keys.py', 'tests/test_ops_configcheck.py'),
    ),
    (
        'MACHINES-MEET-ONLY-THROUGH-THE-FORGE',
        (
            # Why: a user ruling after a session probed other development machines over ssh to hand them work.
            'Development machines meet only through origin and the forge (push; a producer verifies; the forge '
            'merges); no machine is a channel to another. A development machine`s host file declaring a route to '
            'another -- an `[ssh] jump` destination or bastion, an `[ssh] host_keys` endpoint, a table`s '
            '`endpoint` -- is refused by `configcheck` (`machineroutes`), naming both machines.'
        ),
        ('tests/test_dev_machineroutes.py',),
    ),
    (
        'GITHUB-TESTS-ON-ACTIONS',
        (
            # Why: user ruling 2026-11-27, repeated many times before it became a mechanism -- "A GitHub repo is
            # ALWAYS tested only by GitHub Actions".
            'A repo hosted on github.com is tested by GitHub Actions alone: no host -- HPC account, ops host or '
            'workstation -- produces a test part of it. `configcheck` refuses a family `tests` binding off "ci" '
            'for one and an account`s `[deploy] repos` row that would serve one (`githubtests`); `rolecheck` '
            'refuses such a repo whose tests are off "ci" or whose required part GitHub Actions does not post. '
            'The door: its parts come from GitHub Actions -- declare them in [tool.dev_lab.parts] hosted.'
        ),
        ('tests/test_dev_githubtests.py', 'tests/test_dev_roles.py'),
    ),
    (
        'CONFIG-IS-ACCESS-TASK-IS-ALLOCATION',
        (
            # Why: user ruling 2026-12-07 (the allocation rule, approved verbatim) -- a task allocation put into
            # hosts-config, many times over, before it became a mechanism.
            'hosts-config holds access only; who uses what for what is a TASK.md allocation. A host '
            'file records which accounts a host reaches, what software it has and whether it builds; which host '
            'USES which account or software for which task is that task`s `allocations:`, written by `task '
            'allocate <task> <host> <account|software>` under the user`s grant, which first checks that hosts-config '
            'records the reach and otherwise refuses naming the reach row to add. `configcheck` and `devschema` '
            'refuse an allocation-shaped key (use, uses, for, allocate, allocation, scenario, assigned, task ...) or '
            'a value naming an open task in a host or family file, naming the door (`allocation.key_refusals`, '
            '`allocation.slug_refusals`); an edit of a host file is reminded by the `allocation` PreToolUse hint.'
        ),
        ('tests/test_dev_allocation.py',),
    ),
)
