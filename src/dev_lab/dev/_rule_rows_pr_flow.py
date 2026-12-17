"""The rules registry, PR-FLOW part -- pure DATA, the same row shape as ``_rule_rows.py``.

The rows of the PR flow (who may open a PR, and onto what). A module named for its concept, not a size split.
"""

from __future__ import annotations

ROWS: tuple[tuple[str, str, tuple[str | tuple[str, str], ...]], ...] = (
    (
        'ONE-BRANCH-ONE-OWNER',
        (
            # Why: user design 2026-11-29 (multi-session part C): ownership is per branch, never per session.
            'One task, one branch, one PR: THE CLAIM IS THE BRANCH, the task`s `pr/<slug>/integration` (D558), which '
            'every seat on the task shares. `python -m dev_lab.dev.task start <slug>/integration` pushes '
            '`pr/<slug>/integration` as a NEW ref (the forge refusing an existing ref is the atomic claim), then makes'
            ' its worktree and draft PR; `start <slug>/<feature>` claims nothing (D103): it cuts the LOCAL lane '
            '`lane/<slug>/<feature>` from origin`s `pr/<slug>/integration` in its own worktree, pushes nothing, opens '
            'no PR, and names the door that merges it into `pr/<slug>/integration`. The owner is the tip`s '
            '`Lab-Session: <agent>:<native id>` trailer, the lease '
            'its time; `start --take` takes over a branch with no push for `[tasks] takeover_after` (default 2 h) in '
            'its worktree when held here, else after `[tasks] remote_takeover_after` (default twice that), by '
            'fast-forward. A session may hold several tasks; the Stop row asks an unpushed task branch to push.'
        ),
        ('tests/test_dev_taskclaim.py', 'tests/test_dev_labsession.py', 'tests/test_dev_pradmit.py'),
    ),
    (
        'NO-STACKED-PRS',
        (
            'Every task PR is cut from and targets integration: `forge pr create` tells a task branch holding '
            "another open task PR's unmerged commits that it is stacked and lands only after that PR, and opens it "
            'anyway (D558).'
        ),
        ('tests/test_dev_pradmit.py',),
    ),
    (
        'STACKED-ON-DECLARED',
        (
            # Why: user ruling D505 (2026-12-04); the --stacked-on flag is #1506's.
            'A task PR built on another task`s open PR (its `pr/<other>/integration` watched through '
            '`labSyncFrom`) declares it with `forge pr create --stacked-on N`. It still targets '
            'integration and lands only after N; `forge pr create` names a head holding another open PR`s unmerged '
            'commits as stacked (`pradmit`, NO-STACKED-PRS). An undeclared stack is NOT ENFORCED until #1506 '
            'refuses it (D505, D558).'
        ),
        ('tests/test_dev_pradmit.py',),
    ),
    (
        'DRAFT-UNTIL-READY',
        (
            'A PR is opened as a draft (`forge pr create`; `--ready` only for finished work) and its author marks it '
            'ready with `forge pr ready <N>` when its own work is done; only a ready PR is reviewed or merged, a draft '
            'runs nothing on either forge -- no part, review or merge-ready (user ruling 2026-11-05) -- and a '
            'push after ready keeps it ready (D53, user ruling 2026-11-01; `forgedraft`); `pr ready` is refused, '
            'naming the failed condition and with no override, unless the checkout is clean and the head is '
            'current (PR-HEAD-IS-CURRENT, user ruling 2026-11-07).'
        ),
        (
            'tests/test_dev_forgedraft.py',
            'tests/test_dev_forgework.py',
            'tests/test_dev_ciworkflows.py',
            'tests/test_dev_forgetick.py',
        ),
    ),
    (
        'ONE-PR-PER-TASK',
        (
            # Why: v1 ruling D322 (#442): one task, one PR; a second PR splits its review and its evidence.
            'A task has ONE open PR: on a repo declaring `[tool.dev_lab.ready] one_pr_per_task = true`, `forge pr '
            'ready <N>` is refused while another open PR references the same issue (`Refs #N` or a closing verb), '
            'naming that PR and its branch to push to instead (`forgegates`).'
        ),
        ('tests/test_dev_forgegates.py',),
    ),
    (
        'EVIDENCE-AT-HEAD',
        (
            # Why: v1 ruling D320 (#442): the author's own run is the merge evidence, bound to the sha it ran on.
            'A PR is marked ready only with its evidence at its head: on a repo declaring `[tool.dev_lab.ready] '
            'evidence_at_head = true`, `forge pr ready <N>` is refused unless the head sha carries a `success` '
            "commit status under `evidence/` or its body carries the author's passing `VERDICT` line, plus a cargo "
            'test or clippy summary line when the diff touches Rust (D394) (`forgegates`). Its producer: '
            '`verify --post` posts `evidence/verify` on the commit a clean run measured (`evidencestatus`).'
        ),
        ('tests/test_dev_forgegates.py', 'tests/test_dev_forgeadmission.py', 'tests/test_dev_evidencestatus.py'),
    ),
    (
        'D323-REVIEWER',
        (
            # Why: v1 rulings D323 and D335 (2) (#442): a contracts-tier change is reviewed BEFORE merge, only it.
            'A contracts-tier head is reviewed before it merges: on a repo declaring `[tool.dev_lab.ready] '
            'reviewer_at_head = true`, a head changing a guarded path (a frozen path, a declared IR schema, a '
            'contracts tree: `forgereview_independent.guarded`, read from the declarations -- or exactly the globs '
            'of `[tool.dev_lab.ready] substantive` where a repo declares them, D394) is refused at `forge pr '
            'ready` and waits in the merge decision until a forge review APPROVED that exact head; any other head is '
            'free of it (`forgegates`).'
        ),
        ('tests/test_dev_forgegates.py', 'tests/test_dev_forgeadmission.py'),
    ),
    (
        'BREAK-GLASS-NEEDS-EVIDENCE',
        (
            # Why: audit 2026-11-30 (v1 #442); OPT-IN because break-glass bypasses tests (user ruling 2026-11-30).
            'Break-glass bypasses tests unless a repo opts in: declaring `breakglass_evidence = true` in '
            '`[tool.dev_lab.ready]` refuses `forge pr breakglass <N>`, sending nothing, unless the head carries a '
            '`success` verdict (an `evidence/` status or a `tests/<part>`; '
            'the review is none) and, when it changes a guarded path, a forge review approving that head '
            '(`forgegates`).'
        ),
        ('tests/test_dev_forgegates.py', 'tests/test_dev_forgebreakglass.py'),
    ),
    (
        'FORGE-DOORS-ARE-CONSENT',
        (
            'The forge PR lifecycle verbs (`forge pr create|ready|draft|close-landed|close-superseded`) are checked '
            'doors rendered as allow rows from `agentpolicy.POLICY`; that policy IS the consent, so a main '
            'session runs them itself and never hands one to the user, and the forge refuses the bad case; '
            'every `forge pr` verb the docs tell an agent to run is a door, and a subagent opens or readies no PR '
            '(SUBAGENT-NO-PUSH).'
        ),
        ('tests/test_dev_autodoors.py', 'tests/test_dev_hooks.py'),
    ),
    (
        'DOCS-ONLY-CARRIES',
        (
            'A head whose diff from its nearest tested ancestor reaches no test footprint runs nothing: its parts and '
            'review are carried from that ancestor (`forgecarry.docs_only`); a data-only head (memory, docs) never '
            'cancels the run in flight, it waits and carries every outcome its diff cannot reach.'
        ),
        (
            'tests/test_dev_forgecarry.py',
            'tests/test_dev_forgetick.py',
            'tests/test_dev_forgerun.py',
            'tests/test_dev_forgereview.py',
        ),
    ),
    (
        'PUSHED-HEAD-IS-WATCHED',
        (
            'A pushed head is heard to its verdict, the same on both forges, by ONE hearer: the machine forge hearer '
            '(TASK-HEARS-ITS-FORGE-EVENTS). `forge pr create` and a successful push through the family door print one '
            'line naming the pushed head, that hearer and the idempotent `forgefeed start` door; no Monitor is '
            'armed and no hook journals the push (dev-lab #640). `forge watch <sha>... --stream` still reads a head '
            'on request: one line per status change, exiting on the first listed sha to settle, 0 green, 1 red, 3 '
            'at its deadline.'
        ),
        ('tests/test_dev_pushwatch.py',),
    ),
    (
        'TASK-HEARS-ITS-FORGE-EVENTS',
        (
            'A task hears what it subscribes to without the user relaying it (D79, D81): an issue or PR labeled '
            '`task:<slug>`, and every PR a session of the task opened or pushed. ONE machine hearer (`forgefeed`) '
            'reads each declared repository`s issues and PRs updated since a saved cursor ONCE per tick -- never a '
            'request per thread -- and routes each change to its task`s queue, which each session whose checkout is on '
            'the task`s branch (`pr/<task>/integration`) reads once through its own cursor; open PRs` commit '
            'statuses are still read per PR. Each is said at the next prompt. '
            'Detail: docs-src/dev/forgefeed.md.'
        ),
        ('tests/test_dev_sessionwatch.py',),
    ),
    (
        'RED-INTEGRATION-MERGES',
        (
            # Why: user rulings 2026-11-06/11-12/11-17 (D18) -- integration may be red; only the trunk must be green.
            'Integration MAY be red and the trunk may not. The forge merges a PR into integration once every hosted '
            'part it needs RAN and each FAIL is ON RECORD: a `Red-On-Record: <part> -- <residual>` line in the PR '
            'names it (absent or pending waits; a red off the record waits naming that line; `forgemerge`). A '
            'break-glass merge records its reds in its comment, audit line and wave summary (`ops.breakglass`). '
            '`integrate promote` is the one gate to the trunk: a part not posted or not PASS refuses it.'
        ),
        ('tests/test_dev_forgemerge.py', 'tests/test_ops_breakglass.py', 'tests/test_dev_integrate.py'),
    ),
    (
        'TIP-RED-STOPS-MERGES',
        (
            # Why: user rulings D125 (a) and D163 -- two PRs green at their own heads broke integration together.
            'A red integration tip stops the merge queue: while the integration tip tracks a Cargo workspace and its '
            '`tests/cargo` is failing or not yet run, the forge merges NO PR; the wall names the last merged PR (the '
            "tip's `Forge-Pull:`) and two doors -- revert it through the forge, or a fix PR -- either admitted by one "
            'PR body line `Fixes-Red: <tip sha>`, which expires when the tip moves (`forgetipred`, `forgemerge`).'
        ),
        ('tests/test_dev_forgetipred.py',),
    ),
    (
        'MEASURE-BEFORE-PORTING',
        (
            # Why: a port priced at 10x measured 2x -- numpy/scipy hot paths are already compiled code.
            'A port is priced on a MEASUREMENT, never an assumed speedup: a head that adds a crate (a `Cargo.toml`) '
            'carries, in one of its commits, a `Port-Measured:` trailer naming the measured numbers (both paths on '
            'one input, or the other measured grounds the port stands on); the merge decision refuses it otherwise '
            '(`portmeasure`, `forgemerge`). A head declaring `[tool.dev_lab.native]` is out of scope (D151): it writes '
            'a native stage in Rust from its first line, so no Python twin exists to measure against.'
        ),
        ('tests/test_dev_portmeasure.py', 'tests/test_dev_forgemerge.py'),
    ),
)
