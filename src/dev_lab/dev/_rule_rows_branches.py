"""The rules registry's BRANCH-FLOW rows -- pure DATA, the same row shape as ``_rule_rows.py``.

Every rule about how a branch is created, published, synced, merged into integration and retired.
"""

from __future__ import annotations

ROWS: tuple[tuple[str, str, tuple[str | tuple[str, str], ...]], ...] = (
    (
        'ONE-BRANCH-PER-SESSION',
        (
            # Why: user ruling D558 (2026-12-05) replaces one PR per feature and train/<module>.
            'Each task keeps ONE integration branch, `pr/<task>/integration`, and every session on the task works '
            'into it: seats commit there directly and push it normally (non-force, every local hook), with no '
            'per-feature head, no lane write-back and no `train/<module>` (D558); it keeps iterating whether or not '
            'its last land has reached integrate/main, and a missing verdict never blocks a commit or push to it '
            '(D554). A repo`s long-lived branches are DECLARED (the trunk plus the integration branch) beside the '
            'open tasks` `pr/<task>/integration` branches, so anything else on origin or on this box is debt, '
            'merged and then deleted, and unpushed work is reported, never deleted silently.'
        ),
        ('tests/test_dev_branchset.py',),
    ),
    (
        'MERGE-OR-DELETE',
        (
            'A merged branch is DELETED and an unmerged one MERGED into its task`s `pr/<task>/integration` (D558), '
            'else integration: no third state (an `archive/*` tag or untracked rename hides work). `branchset` lists '
            'it, deletes it when a declared branch or a task`s integration branch holds its tip, else names it to '
            'merge. A worktree is a lease for one task: `branchset --apply` (also run at session '
            'start) reclaims a landed clean tree, and gives every other local branch or tree one of two fates -- kept '
            'for a NAMED live owner, else cleaned when merged with nothing unlanded, else listed with its doors, never'
            ' parked (D31) (`dev_lab.dev.reclaim`, `dev_lab.dev.branchfate`).'
        ),
        ('tests/test_dev_branchset_apply.py', 'tests/test_dev_reclaim.py', 'tests/test_dev_branchfate.py'),
    ),
    (
        'RECURSIVE-DELETE',
        (
            'A recursive delete outside regenerable scratch (system temp, an `output/` tree) goes through its '
            'door -- `branchset --apply`, whose reclaim refuses a main checkout and keeps real work, for a '
            'worktree or branch, else the user -- and the agent guard refuses the raw verb in both shells '
            '(`rm -r`, `Remove-Item -Recurse`, `rmdir /s`, `git worktree remove`, `git clean -x/-d`, '
            '`shutil.rmtree`); earned 2026-10-27, when a hand-built list deleted a main checkout.'
        ),
        ('tests/test_dev_delete_row.py',),
    ),
    (
        'BASELINE-REWRITE-QUOTED',
        (
            'A recorded baseline lives in the run store and its repo keeps one `tests/baselines.lock`; a commit '
            'that REWRITES a locked baseline (its hash moves) quotes its old and new numbers in the message, one '
            '`baseline <name>: old <number> new <number>` line per name, refused at commit-msg and by '
            '`python -m dev_lab.dev.baselines verify --commit <sha>` (user ruling 2026-11-24, H2). The commit-msg row '
            'reaches every lock a repo declares in `[tool.dev_lab.baselines] locks` (globs; default the one lock). '
            'The run store is private, so tracked test data under `tests/` is refused only in a PRIVATE repo; a '
            'public one keeps its fixtures in git, scanned for private markers (user ruling 2026-11-30).'
        ),
        ('tests/test_dev_baselines.py',),
    ),
    (
        'MERGE-DEVIATIONS-NAMED',
        (
            'A merge may not lose or rewrite a test in silence: every test whose body in the merge differs from '
            'what a clean three-way merge would hold (LOST, ALTERED, or CONFLICTED) is named in the merge commit '
            'with a one-line reason, the commit-msg hook refuses COMMITTING a merge with an unnamed one (checked '
            'once, on the one merge being committed; a push does no audit work), and the tests are the feature '
            'inventory, with no second list kept. A Rust `#[test]` is audited by its presence. The merge decision '
            'asks again for every merge a PR adds (`mergeloss`): a test the trunk has and the result lacks, dropped '
            'by a merge that no commit names, holds it, and holds break-glass too (user ruling D269).'
        ),
        ('tests/test_dev_mergeaudit.py', 'tests/test_dev_mergeloss.py'),
    ),
    (
        'MERGE-RESOLUTION-DECLARED',
        (
            'A conflicted merge commit lists every conflicted file once as `<path>: <class> -- <why>`, the class '
            'one of newer-structure, simpler-side, one-source, deleted-as-baggage, renamed-to-reality, '
            'both-needed or kept-capability, each grounded in a principle, every principle placed '
            '(`mergeresolution.GROUNDS`), every class with its why; the conflicted set is recomputed '
            'from the parents` trees, never trusted from the message; the FORGE enforces it, refusing to merge a PR '
            'whose head adds a merge commit that leaves one undeclared or declares one the parents do not '
            'conflict on (remedy: redo that merge, a message cannot be amended), and the commit-msg '
            'hook makes the same judgment early on the merge being committed.'
        ),
        ('tests/test_dev_mergeresolution.py',),
    ),
    (
        'DOWNSTREAM-SYNCS-INTEGRATION',
        (
            # The first sentence is what AGENTS.md renders (2026-12-07: shortened to pay for a new rule's line).
            'A task`s integration branch `pr/<task>/integration` (and any local fan-out branch below it) merges '
            'ONLY the integration branch, unless its owner opts in to watch named refs. So another task`s work '
            'reaches it once, through integration; a watched ref (another task`s integration branch it depends on) '
            'is recorded in the checkout`s own git config (`branch.<child>.labSyncFrom`), never in a file, and '
            '`forge sync` merges '
            'integration first, then the watched refs, refusing any other ref by name; a seat syncs with its task '
            'by pulling `pr/<task>/integration`, which needs no PR to have landed (D558).'
        ),
        ('tests/test_dev_branchflow.py',),
    ),
    (
        'TRUNK-MOVES-BY-FAST-FORWARD',
        (
            'The trunk moves only by fast-forward to an integration commit whose every required '
            '`tests/<part>` part stands PASS at scope full, through `integrate promote`; it refuses with the '
            'missing parts named and the emergency door, and refuses a trunk that cannot fast-forward rather than '
            'merging into it. The ONE exception is the user emergency: inside an open break-glass wave, '
            '`integrate promote <sha> --breakglass --reason` has the wave server fast-forward it past the parts, '
            'counted and audited, no status posted (user ruling D105).'
        ),
        ('tests/test_dev_integrate.py', 'tests/test_dev_pushgate.py', 'tests/test_ops_breakglass.py'),
    ),
    (
        'PRS-TARGET-INTEGRATION',
        (
            'Every pull request targets the integration branch, and a task lands as ONE PR whose head is its '
            '`pr/<task>/integration` (D558), never one PR per feature: the integrator lands it and closes each PR '
            'folded into it with a comment naming the cause (folded into #<N>); one opened against the trunk is '
            'retargeted with a comment saying why. Its ONE integration comment is updated in place; a missing '
            'verdict gates only the land (D554). Under `[tool.dev_lab.integrator] pr_heads = "integration"` '
            '(D97; the family default, D103, left only by declaring `"any"`) `forge pr create`/`ready` refuse any '
            'other head (`derived`, `pr/relock` excepted); frozen rows ride that PR.'
        ),
        ('tests/test_dev_branchflow.py', 'tests/test_dev_prheads.py'),
    ),
    (
        'ONE-WRITER-PER-SESSION-BRANCH',
        (
            'Every declared session branch (the integration branch included) has one writer at a time, and that '
            'is git`s own, never a host, directory or lease of ours: locally a branch is checked out in at most '
            'one worktree, so the seats of one host on a task share its `pr/<task>/integration` worktree '
            '(SHARED-CHECKOUT, D558) or commit on a local fan-out branch merged into it; remotely a plain push is '
            'compare-and-swap, so a writer on a stale tip is refused as a non-fast-forward and must merge first, '
            'and SESSION-HISTORY-ONLY-GROWS refuses the force that would bypass it.'
        ),
        ('tests/test_dev_sessionbranch.py',),
    ),
    (
        'PUBLISH-IS-THE-LOCAL-REF',
        (
            'A push to `refs/heads/<X>` of a declared session branch or the trunk carries exactly the local branch '
            '`<X>` (its local ref, with `HEAD` resolved, is `refs/heads/<X>`), so `HEAD:<X>` from another branch, '
            '`<Y>:<X>`, a bare sha and a detached HEAD are refused at pre-push, any checkout may publish it '
            'without having it checked out, every other local branch `<Y>` is published only as `<Y>`, and a '
            'bare sha or a detached HEAD lands on no branch but the forge`s own pushers` (`MACHINE_BRANCHES`).'
        ),
        ('tests/test_dev_sessionbranch.py',),
    ),
    (
        'PR-HEAD-IS-CURRENT',
        (
            'A `pr/*` head is STALE when its tip lacks a first-parent landing of `origin/<integration>` older than '
            '`locklag.LAG_WINDOW`, or its `uv.lock` is not the blob `origin/<integration>` holds unless the branch '
            'declares its own dependency change: lock lag is the integration branch`s, fixed there by ONE relock PR, '
            'never per PR. Staleness alone never refuses (D452): `forge pr ready` refuses only a head origin cannot '
            'serve, and the landing catches a stale head up itself (`prcatchup`). A `pr/*` push is WARNED at pre-push '
            'on the judgment and on a stale pushing kit: the forge status `pr-current` is an alarm, never a merge '
            'gate. Each names `forge sync`.'
        ),
        (
            'tests/test_dev_prcurrent.py',
            'tests/test_dev_forgesync_relocks_only_the_relock_branch.py',
            'tests/test_dev_branchflow.py',
            'tests/test_dev_forgedraft.py',
        ),
    ),
    (
        'BASE-HOLDS-THE-MILESTONE',
        (
            'A push that creates or updates `refs/heads/<X>` is refused at pre-push unless its tip contains the '
            'newest milestone on the line: the highest `v<major>.<minor>.<patch>[.devN]` tag contained in '
            '`origin/<integration>` or `origin/<trunk>` (a local-only stray tag is no milestone), a release above its '
            'dev tags, dev tags such as `v0.2.13.dev1` on the integration branch included and a legacy `-unverified` '
            'suffix read as its base (user ruling 2026-11-13: every agent iterates on a base holding the newest '
            'milestone); no version tag holds nothing, '
            'and the remedy is `python -m dev_lab.dev.forge sync`.'
        ),
        ('tests/test_dev_milestonebase.py',),
    ),
    (
        'VERSION-TAG-NEEDS-APPROVAL',
        (
            'A `v*` tag is added only on promotion to the trunk or at the user`s request: from an '
            'agent session, a push creating one on origin is refused at pre-push unless `DEV_LAB_TAG_APPROVED` '
            'holds the user`s own words (the `--approved` pattern of `branchset --discard`). A dev tag not ending in '
            '`.dev0` is refused even approved: hatch-vcs chooses the `.devN` distance itself and refuses a custom '
            'one, so a milestone is `vX.Y.Z.dev0` and the next one bumps the patch or minor.'
        ),
        ('tests/test_dev_milestonebase.py',),
    ),
    (
        'ONLY-VERSION-TAGS',
        (
            'Origin holds only family version tags -- releases `vX.Y.Z` and `vX.Y.Z.dev0` milestones (user ruling '
            '2026-11-23); a push creating any other tag (`archive/*`, `hold/*`, `pin/*`, ...) is refused at pre-push '
            'for every pusher. Unlanded work is merged or discarded (MERGE-OR-DELETE), never parked in a tag, a '
            'bundle or an `output/` copy; `git bundle create` is refused by the agent guard (ARCHIVE-IS-NO-STORE).'
        ),
        ('tests/test_dev_milestonebase.py',),
    ),
    (
        'NO-PUSH-ONTO-A-CLOSED-PR',
        (
            'A push that creates or updates `refs/heads/<X>` (the integration branch and the trunk aside) is refused '
            'at pre-push when the forge`s newest PR with head `<X>` into the integration branch was closed UNMERGED: '
            'no PR would ever carry the push. The refusal names the remedy: for a task`s `pr/<task>/integration` a '
            'new PR on that SAME head or a reopen, never a new name (D103), and the push passes once an open PR heads '
            'it; for another head a new branch name. A forge that cannot be read refuses, never passes unchecked. A '
            'merged PR`s branch passes: '
            'the forge continues it (LANDED-BRANCH-CONTINUES).'
        ),
        ('tests/test_dev_closedpush.py',),
    ),
    (
        'LANDED-BRANCH-CONTINUES',
        (
            'A merged PR is an immutable record of what was reviewed and tested at its head, never reused: a push '
            'onto its branch is carried by a CONTINUATION PR the forge opens from the same branch (Gitea: the serve '
            'tick; GitHub: the `continue.yml` push job), titled and bodied `continues #<N>`. Its review reads only '
            'the increment since the last landed head, its predecessors` findings are carried in ONE per-branch '
            'review record, and a carried finding neither resolved nor deferred with a reason holds `tests/review` '
            'at failure.'
        ),
        ('tests/test_dev_prcontinue.py', 'tests/test_dev_branchreview.py'),
    ),
    (
        'SESSION-HISTORY-ONLY-GROWS',
        (
            'A push to a declared session branch or the trunk is refused at pre-push unless origin`s tip is an '
            'ancestor of the pushed one: a forced non-fast-forward and a deletion never land.'
        ),
        ('tests/test_dev_sessionbranch.py',),
    ),
    (
        'INTEGRATION-IS-MERGES-ONLY',
        (
            'Every new first-parent commit of the integration branch, from the declared `merges_only_since` '
            '(a sha, or `declaration`: after the first first-parent commit declaring it, a new repo`s start) '
            'forward, is a two-parent merge naming its branch in a `Merged-Branch:` trailer whose merge audit '
            'passes (the same judgment the commit-msg hook makes), refused at pre-push, until `pr_merges_since` '
            'stands and INTEGRATION-TAKES-ONLY-FORGE-MERGES replaces this with the forge`s own merge.'
        ),
        ('tests/test_dev_sessionbranch.py', 'tests/test_dev_integrate.py', 'tests/test_dev_hooks.py'),
    ),
    (
        'INTEGRATION-TAKES-ONLY-FORGE-MERGES',
        (
            'Where `[tool.dev_lab.integrator] pr_merges_since` is declared, the integration branch moves only '
            'by the forge merging a PR server-side once review and security stand, the head merges cleanly and '
            'the merge audit passes (`tests/<part>` parts gate only promotion to the trunk; a PR missing one '
            'stays open, its one integration comment naming what is missing). A client push adding a commit is '
            'refused at pre-push; the ONE bypass is a direct push whose EVERY new first-parent commit carries a '
            'non-empty `Break-Glass: <reason>` trailer (empty refused at commit-msg), each such commit past the '
            'declared start staying an open `integration` issue naming it and its reason until `pr_merges_since` '
            'moves past it.'
        ),
        ('tests/test_dev_sessionbranch.py', 'tests/test_dev_forgemerge.py', 'tests/test_dev_mergeaudit.py'),
    ),
    (
        'ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES',
        (
            'A push that creates or updates `refs/heads/<X>` on origin is refused at pre-push unless the branch '
            'set its pushed tip declares admits `<X>` (the trunk, a `sessions` branch, or a branch in an '
            '`ephemeral` namespace, default `pr/*`, whose `*` crosses `/`): a session proposes its work ONLY on its '
            'task`s one `pr/<task>/integration` (PUSHED-HEAD-CARRIES-ITS-TASK, D558, D103), keeps unfinished work on '
            '`pr/<task>/<name>` (EVERY-COMMIT-IS-PUSHED), and its `lane/` `feat/` `fix/` branches stay local, folded. '
            'Deletions and tags are not judged, so an '
            'existing undeclared origin branch takes no new push and is deleted by a human.'
        ),
        ('tests/test_dev_sessionbranch.py',),
    ),
    (
        'EVERY-COMMIT-IS-PUSHED',
        (
            # Why: user ruling 2026-12-31 (integrator): a commit on no remote is a defect.
            'A commit on a branch `pr/<task>/...` is pushed by the machine: the post-commit row starts one background '
            'push per branch (`dev_lab.dev.pushnow`: normal, every hook, the newest tip), at once for a side branch, '
            'and for an integration branch once its head has stood still for ten minutes, so a round starts on a '
            'settled head. What a push was refused for is said at the stop with its door, and the stop counts the '
            'local branches whose commits no remote holds. A side branch has no pull request and no round, and goes '
            'once it has joined.'
        ),
        ('tests/test_dev_pushnow.py',),
    ),
    (
        'PUSHED-HEAD-CARRIES-ITS-TASK',
        (
            'Branch names follow the task and only its ONE branch is pushed (user rulings D25, D103; D558): an agent '
            'session creates or updates a head in the task namespace (`[tool.dev_lab.branchset] task_heads`, default '
            '`pr/<task>/integration`) only as `<task>/integration` (or `-<n>` after a closed PR), or as a side branch '
            '`<task>/<name>` that is no pull request`s head, of a task open in the machine`s ledger. '
            'A `pr/<feature>`, bare `pr/<task>`, `pr/<number>` or `train/*` '
            'head is refused at pre-push (`session-branch`) citing D103 with the door: merge it into '
            '`pr/<task>/integration` and push that; so is, naming the door, a head of a task not open in the ledger. '
            'Not judged: a human push, the forge, a machine branch (`MACHINE_BRANCHES`, the rolling `pr/relock`).'
        ),
        ('tests/test_dev_sessionbranch.py',),
    ),
)
