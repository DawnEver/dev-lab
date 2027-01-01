# The integration branch

Every change is committed on its task's ONE integration branch, `pr/<task>/integration`, cut from
`integrate/main` and returned by ONE pull request per task into `integrate/main` on the forge, the single source of
truth. The FORGE is the only merger of `integrate/main`; `main` moves only by `integrate promote`. No
per-feature branch, lane write-back or `train/<module>` exists.

## The path of one change

1. Cut `pr/<task>/integration` from `origin/integrate/main` once per task (`ephemeral = ['pr/*']` lets it be
   pushed with no row); every seat on the task commits there and pushes it normally, and its one PR into
   `integrate/main` (`forge pr create`) stays open across commits. Sync with `forge sync`, never rebase. A missing
   verdict never blocks a commit or push to it; it gates only the land.
2. The forge produces its `tests/<part>` parts, and they GATE THE MERGE (RED-INTEGRATION-MERGES): every part it needs is DECIDED at the head -- PASS or a FAIL
   that ran (user rulings D166, D167); absent or pending waits; integration may be red, only `main` must be green
   (`integrate promote` asks every part PASS at scope full, or incremental on a base that stands). Each
   tick (`forge integration`, and every `forge serve`), a PR whose parts, review and `tests/security` stand, whose head merges cleanly into `integrate/main`, and whose merge passes the
   merge audit is MERGED BY THE FORGE: a merge commit carrying `Merged-Branch: <head>` and `Forge-Pull: <N>`
   (`dev_lab.dev.forgemerge`), the `pr/*` head deleted with it. Otherwise its one integration comment says
   what is missing -- on a conflict, "merge `integrate/main` into the branch".

   A red integrate/main tip never holds a landing (user ruling D167, superseding D125 (a)/D163): while its
   `tests/cargo` is failing or NOT YET RUN, every merge decision says it as trunk debt -- the tip, its state and the
   last merged PR (the tip's `Forge-Pull:`) -- and merges as on a green tip (`dev_lab.dev.forgetipred`);
   `integrate promote` keeps that commit off main until it stands PASS.

   LANDING IS THE FORGE'S SERVER-SIDE MERGE ALONE (no local train): the merge decision and
   break-glass (`forge pr breakglass N [--queue]`) ask ONE gate, `dev_lab.dev.forgelanding.landing_walls` --
   admission passed, the repo's `tests` bound to an HPC producer (its parts PASS are the
   decision's own reading), a `tests/review` success on an admission-substantive head, and no security finding in
   the judge's verdict (its design and correctness findings become backlog rows of the PR's task, D173). Break-glass
   waives every gate but the security finding and a merge conflict (D172); at promotion it waives the
   parts, never a frozen change the user must confirm (`dev_lab.dev._frozen_level`). A repo with no producer yet is refused by name, its door
   break-glass `--queue`.
   Every forge merge, either door, deletes the head branch LOSSLESSLY (`forgemergecall.delete_merged_head`): only
   when the forge holds the PR merged at that head and the branch's tip is still it, never a fork's or a declared
   long-lived branch; a refused delete is said once in the merge's line, never retried.

   SCARCE PARTS BY REACH (`dev_lab.dev.forgescarce`). A part whose need-set holds a
   resource the repo declares scarce -- ONE table, `[tool.lab_commons.tests] scarce = ["femm", "jmag", ...]`, a
   subset of `resources` -- is produced for a PR only when a path of `merge-base..head` reaches one of its test
   files (the carry's footprint rule; the files are read off the `handed` map of the record the head's
   `tests/base` links). An unreached scarce part is WAIVED: never produced for the PR, and named in its
   integration comment. A reached one is produced for the PR whatever
   `[tool.dev_lab.parts.refs]` says. Any doubt (no record, no merge-base) waives nothing. The full scarce
   parts run on `integrate/main` after the merge; a red one there keeps ONE `integration` issue naming every
   merge since its last green and the sessions (`Lab-Session`/`Claude-Session` trailers) that merge brought.
3. `integrate/main` takes nothing else: with `pr_merges_since` declared, a client push adding a commit to it is
   refused at pre-push (`INTEGRATION-TAKES-ONLY-FORGE-MERGES`). The one exception is the emergency
   BREAK-GLASS, for when the forge itself is down or its auto-merge is broken, so
   the fix cannot arrive through a PR. A direct push is admitted only when EVERY new first-parent commit
   carries a `Break-Glass: <reason>` trailer. No env var or config flag opens it, and an empty reason is
   refused at commit-msg. Every `forge serve` tick then keeps one `integration` issue per break-glass
   commit past `pr_merges_since`, naming the commit and its reason (`dev_lab.dev.breakglass`). Put only
   the emergency fix through it, follow up with a PR for anything else, and close the notice by moving
   `pr_merges_since` past the commit in that PR.

   The same door is the INTEGRATOR'S BACK DOOR: the integrator may merge a PR the
   forge cannot auto-merge. Merge its head into `integrate/main` locally (`git merge --no-ff`, never a rebase),
   write `Break-Glass: <named reason>` in the merge message beside any `Merge-Audit:` lines, and push. The
   notice records WHO (the commit author) and WHY (the reason).

   A WAVE (`forge pr breakglass N --reason ...`) merges server-side, at the forge's head of the PR, inside a
   window the user opened with their code. A wave is capped by merges as well as hours (the server's
   `max_merges_max`; by default a week and 1000 merges), an exhausted wave must be closed before a new one opens, and the user acknowledges its
   audit. Merge only after the push is verified and the head's `tests/base`, `tests/base@windows` and
   `tests/security` are green: a refused push followed by a merge lands the OLD head. Operating details
   (endpoint, ops logins) are kept in the operator's private notes, not on this page.

4. `main` moves only by `integrate promote <sha>` on a full PASS, as below.

All maintenance happens on gitea: PRs are opened, judged and merged there, and
auto-merge is gitea-only. GitHub (`DawnEver/*`) is ONLY a push mirror (`branch-set.md`); nothing reads or
writes its pull requests.

```toml
[tool.dev_lab.branchset]
ephemeral = ['pr/*']

[tool.dev_lab.integrator]
pr_merges_since = "<the integrate/main sha the rule starts after>"
```

## Auto-sync: the forge syncs a PR head whose lock alone conflicts

Integration is automatic. A head that is merely BEHIND is left alone: the merge decision
trial-merges it against the current integration tip, and a sync would only restart every `tests/<part>` (user
report 2026-11-06: syncing every behind head on every integration move kept every PR's tests from finishing).
Wherever the forge merges PRs, each `forge serve` tick (the integration step, `dev_lab.dev.forgeautosync`) takes
every open PR into integration that it did not merge and whose trial merge conflicts in `uv.lock` alone, and merges integration INTO the head in a worktree under the git directory:
a merge commit (`Merged-Branch: <integration>`, first parent the head), never a rebase or a force, pushed under
the head's own name. The conflicted lock is relocked inside the merge commit through
the dependency door. The new head gets its parts by the normal path, then merges like any other PR.

- Once per integration tip per head: each outcome is an `integration/sync` status on the head naming the tip,
  and a serving host's `pending` claim keeps N hosts to one (a claim older than 1 h is presumed dead).
- It never resolves a textual conflict outside `uv.lock`, never touches a head outside `ephemeral` or one
  committed inside `auto_sync_quiet`, and never a head holding another open PR's unmerged head: that PR is
  named as the one it waits behind, and the first tip after it merges syncs this one.
- The merge passes the merge audit before it is committed, and the commit runs the repository's hooks.
- Each refusal is said once, in the head's status and the PR's integration comment. `forge integration`
  (no host) only reports.

```toml
[tool.dev_lab.integrator]
pr_merges_since = "<sha>"   # auto-merge on; auto-sync rides it, no switch of its own
auto_sync_quiet = "10 min"  # the default
```

## Test load: what a head runs, and what supersedes it

One PR's tests finish within an hour.

- Integration verdicts are TIP-ONLY (not every first-parent commit): the serve offers only the integration branch's current tip, and an older integration
  head is superseded like any coalesced ref's head (below). A tree already judged cites its stored PASS per
  (tree, env key, part); no older head is backfilled.
- The full suite runs only on the integration tip. Any other head's cluster part runs at `incremental` scope: only
  the test files whose footprint meets `git diff <merge-base> <head>` (`forgecarry.reached_tests`); the rest
  stands on the integration tip's verdict. A PR labeled `forge:full` runs the full suite.
- A head superseded by a newer head of its ref, or already contained in the integration tip, has its pending
  tasks withdrawn and its started ones drained to their deadline; its claim settles `error` `superseded by <sha>`,
  which no host retakes (`forgesupersede`).
- `python -m dev_lab.dev.forge run supersede --ref <ref>` settles every claim on the ref's earlier heads the same
  way, from any workstation; the owning host's next tick drains the run. Never post such a status by hand.

## Roles

| role | does | never |
|---|---|---|
| human | goals, rulings, forge settings, remote deletions | accepts "done" without tests |
| author | its `pr/*` branch, push, PR, `forge sync`, fixes its own PR's reds | merges another branch |
| producer | produces the parts it claimed | produces unclaimed parts |
| forge | the ONLY merger of `integrate/main` | merges a PR lacking a part |
| integrator | keeps the pipeline flowing: producers alive, every PR judged, stuck PRs routed to their authors, `promote`, break-glass | hand merges, direct pushes to `integrate/main`, runs suites |

Who the integrator is, and where it runs, moves; nothing records it. An integrator is a session like any other: it
reads the forge and writes nothing else.

## What enforces it

| rule | mechanism |
|---|---|
| INTEGRATION-TAKES-ONLY-FORGE-MERGES | pre-push `session-branch`, from `[tool.dev_lab.integrator] pr_merges_since` |
| a `pr/*` head pushes with no row | `[tool.dev_lab.branchset] ephemeral = ['pr/*']`, judged by the forge's branch-set test |
| PRS-TARGET-INTEGRATION | the integration tick retargets a PR opened against the trunk, with a comment |
| no long-lived child | `branchset.sessions` names only the integration branch; anything else is merged and deleted |
| every repo declares the flow | `famtests.branchset.assert_the_pr_flow_is_declared` |

## The integrator's loop

Each tick, and nothing else:

1. `python -m dev_lab.dev.forge queue` -- what is waiting, what is starved, which host is idle.
2. `python -m dev_lab.dev.forge integration` -- every child's standing, the forge's merges, the branch rows.
3. A PR stuck past an hour: its reason is already its one integration comment; route it to its task's seat.
   A task carries ONE PR, its `pr/<task>/integration`: land it as one, and close every other PR of the task
   after folding its head into that branch, with a comment naming the cause (`folded into #<N>`). The landing
   itself does the closing (`dev_lab.dev.landingfolds`, the merge tick and break-glass alike): every PR the task PR
   names on a `Folds: #12, #34` body line, or whose head is `pr/<task>/*`, is closed `folded into #<N> (landed as
   <sha>)` and its head deleted once its content is on integration; one that is not is reported on the task PR as
   `named but not folded`, and a failed cleanup never undoes the merge (the serve sweep retries it).
   A RE-LAND (content re-done on today's code in a new PR) names each branch it replaces on a body line
   `Supersedes: <branch>` (exact branch name, one a line; D217): once that PR merges, the landing and the serve
   sweep prune the branch WITHOUT the user's words, recorded `superseded by #<N>`. A branch whose every own commit
   (merges excluded) has a patch-id equivalent on the trunk (`git cherry` shows only `-`) is landed the same way,
   recorded `every patch already on the trunk`. Anything else not on the trunk still needs
   `branchprune discard <branch> --approved "<user words>"` (MERGE-OR-DELETE).
4. `integrate promote <sha>` when an integration commit's every part stands PASS at scope `full`, or `incremental`
   on a base that stands.
5. Break-glass notices: read the `integration` issue each break-glass commit opened, and close it with the PR
   that moves `pr_merges_since` past the commit.
6. A PR left open after its head landed is closed by the forge's tick; to do it now:
   `python -m dev_lab.dev.forge pr close-landed <n>` ([branch-set.md](branch-set.md#landed-pull-requests-close)).
7. A PR's review is one-shot advice ([the PR review](#the-pr-review-is-one-shot-advice)): nothing in it is
   yours to clear, and a PR is never split for it. A security finding is fixed by its author, who then runs
   `python -m dev_lab.dev.forge review again <pr>`.
8. A head whose `tests/security` failure says its findings are "all covered by the head's new exemptions" changes
   `[tool.dev_lab.security]`; the table that judges a head is integration's, never its own, so the release is
   explicit and recorded (nothing checks who runs it; the record is what makes it auditable): `python -m dev_lab.dev.forge security release <pr> --why "<reason>"` re-judges the head under ITS
   table and, only when that finds nothing, records the reason and the exemption delta as one keyed PR comment and
   posts `tests/security` success. Refused without a reason, for a head that leaves the table unchanged, and while
   the head's own table still leaves findings; a raw `status post` on `tests/security` is refused
   ([STATUS-VIA-DOORS](refusals.md#status-via-doors)).

An integrator runs no test, merges no branch by hand, and pushes nothing to `integrate/main`.

## The PR review is one-shot advice

`PR-REVIEW-IS-ONE-SHOT-ADVICE` (`dev_lab.dev.forgereview`). The PR review is ONE
small-scale independent acceptance check per PR, with suggestions. One session keeps one task in one PR: a PR is
never split for its review, and acting on its advice happens in the same PR. The forge only orchestrates: each
ready PR into `integrate/main` is reviewed by the command the repo declares; its stdout is the sharp-review findings
JSON (`schema_version` 3, read by `dev_lab.dev.forgereview_findings`; any other version is refused by name). The
forge posts ONE PR comment (`dev_lab.dev.forgereview_advice`) and a `tests/review` commit status.

**Review runs last, and is advisory** ("first ready head" is the
first MERGE-READY head). The review is the one merge condition that costs a model call, so it is asked for only
once every OTHER condition stands for the head -- its test parts, `tests/security`, a clean merge with integration,
the merge audit, the messages, not a draft. The merge decision (`reviewturn.review_turn`, run by
`forge merge ready` and by the serve's integration tick) is the one that asks:

- another condition missing: `tests/review` is `pending` `waits: not reviewed until <them>` -- no review runs and
  nothing is spent;
- only the review missing: `tests/review` is `pending` `due: ...`, and the review runs. GitHub: `ci.yml`'s
  `merge-ready` job and `merge-tick.yml` read `; review due` in the decision's line and start their `review` job
  (`forge review run --pr N` / `--due`, which also resumes pending batches); the next tick merges. Gitea: the
  decision applies the PR label `review-due`, whose `pull_request_target` `labeled` event starts `review.yml` (a judge
  repo starts nothing: the judge fetches and prepares the head itself). Gitea starts no workflow for its Actions user's event, so inside `merge.yml` the decision
  only says the review is due and the serve's tick (its own login) asks;
- `forgereview.review_pull` reviews nothing whose latest `tests/review` is absent or `waits`, whoever started it (a
  push, a hand-added label, a serve tick); the judge (review bound to a host) judges only a head called due.

A push asks for nothing: a new head has no status, so it waits for the decision again, and a superseded head is
never reviewed. A head whose PR already holds its one review is never reviewed again by this trigger: once called
due it gets the standing verdict. A verdict, a claim, a batch or an unreviewed record already on the head is never
overwritten.

**Once per PR.** The review runs at the PR's first merge-ready head. A fix push or a sync with `integrate/main` is not
reviewed again: the standing review's verdict is posted on the new head, naming the head it reviewed. It is
reviewed again only when the PR's own reviewable code has grown to `forgereview.REVIEW_AGAIN_GROWTH` (2) times what
the review measured, or when a session asks: `python -m dev_lab.dev.forge review again <pr>` (on GitHub the
comment it leaves starts the `review-again.yml` workflow; on Gitea the serve's next tick honors it).

**A landed branch continues; the merged PR is never reused** (LANDED-BRANCH-CONTINUES). A merged PR stays the record of what was reviewed and tested at its head. A push onto its branch is
carried by a NEW PR the forge opens from the same branch (`dev_lab.dev.prcontinue`): Gitea's serve tick, before any
prune, over unlanded origin branches with no open PR; GitHub's `continue.yml` on the push; by hand
`python -m dev_lab.dev.forge pr continue [--head <branch> --sha <sha>]`. It is titled `<title> (continues #N)` and its
body opens `Continues #N`. Its review reads only the increment from the last landed head
(`forgereview_scope.review_base`): a change touching previously reviewed code is in scope, because scope is what the
diff touches. The branch keeps ONE review record across its PRs (`dev_lab.dev.branchreview`: a closed issue
`review record: <branch>`) chaining its PRs and every carried finding's disposition; the findings stay in each PR's
review ledger. A predecessor's finding with no disposition is carried OPEN: the reviewer reads it as context, and it
holds `tests/review` at `failure` (`carried finding(s) ...`) until a session resolves it or defers it with a reason:
`python -m dev_lab.dev.forge review carry <pr> --resolve <id>` or `--defer <id> --reason "..."`. The verdict then
moves with no model call (GitHub: the comment starts `review-again.yml`; Gitea: the next tick).

**Tagged findings, all advice but security.** Every finding carries `severity` (`HIGH`/`MEDIUM`/`LOW`), `security`
(bool) and `rule` -- the one principle id (ai-lab's `principles.json`) or registry rule id (`dev_lab.dev.rules`) it
violates. `tests/review` is `success` once the review ran, its description counting the advice by severity; it is
`failure` ONLY while a security finding stands (`forgereview_findings.BLOCKING`), and the author fixes it and asks
for the review again. A HIGH finding is advice like any other. No session reviews a head it authored, and only the
forge posts `tests/review` (`forgereview_identity`); a raw `status post` on `tests/review` is refused. A PR-less
head's review comment is its `review of commit <sha>` issue, numbered like a PR.

**A review that did not run never holds the merge** (`dev_lab.dev.reviewcap`). A failed attempt on the serve tick is `error` `review attempt failed, retried once: ...`, and the next
tick tries once more. A second failure, a failure in a review job, every reviewer unsupported, exhausted or
unauthorized, no review key (a fork PR's job), or a reached dollar cap (`dev_lab.dev.reviewbudget`, raised by the
integrator with `forge review cap <pr> --usd <n> --why`) is recorded on the PR (`review-capped`) with its cause,
and `tests/review` is `pending` `not reviewed, merges unreviewed: ...`. The merge waives the review condition alone:
the `tests/security` status, tests, conflicts, the audit, messages and draft still hold. The merge commit carries
`Unreviewed: <cause>`; `tests/merge-ready` and the integration comment say `WARNED`. The waiver is read from the
PR's trusted comments, never from a status description, and a later review record supersedes it. **Only an
internal PR auto-merges** (`forgemerge.external`): on GitHub a fork's head, or an author without write permission
(`Client.trusts`, the one trust test cap raises use), is tested and reviewed but never merged by the forge --
`tests/merge-ready` stays `pending` `external PR: a maintainer merges it`. Gitea is private and vets no author
(`Backend.vets_authors`): nor whoever posted a `tests/review` success -- the serve's login,
an Actions job's null creator, an agent -- while on GitHub only its Actions bot's counts (`reviewgate.forge_posted`).

**What is read** (`REVIEW-SCOPE`, `dev_lab.dev.forgereview_scope`). The budget is the reviewer's, so it bounds a
slice, not whether a head is read at all:

- *The branch's own change.* The range starts at the merge base with `integrate/main`, which a merge of
  `integrate/main` moves with it -- so merged-in upstream work is never re-read.
- *Minus generated files.* The family's whole-file renders (`_famfiles_registry.GENERATED`: `uv.lock`, the rendered
  ignores, hooks and workflows) and the repo's `derived` globs (goldens, rendered blocks). Their generator is
  reviewed, not its output. A head of only generated files is `success`, nothing to review.
- *In slices, one lens each.* The reviewable files are packed, a directory kept whole when it fits, into slices
  of at most `max_diff`; each runs the command once with `{paths}` and `{lens}` -- `strict` for the
  `strict` globs (hooks, rules, `tests/architecture`, contracts), `light` for the `light` ones (docs, memory,
  Markdown), `standard` for the rest. The outputs merge into one document (a finding once per id); a declared
  `synthesis` command then reads it (`{findings}`) over the whole range for what crosses slices.

**It is not a part**: `integrate promote` and push admission never wait on `tests/review`. A head is NEVER
held for its size, and NEVER reviewed without a diff: every slice
names its paths, so every call is a diff review -- the one call mode the forge's headless run allows. Past
`max_total`, slices are taken strictest lens first and the code left out is LISTED in the review comment
(`Scope.unread`). `forge review plan <sha>` prints the slices and what is left out. A HOST that cannot run the
review (a capability undeclared, the command absent or its module missing) posts `error` `not reviewed: cannot run
on host <host>: <why>` once and leaves the head claimable by a capable host, or by itself once fixed.

It runs inside the integration step of `forge serve` (`forgeservesteps.prompt`): the review host follows the
integrator, so no machine-file capability selects it. The forge holds no model client, prompt or key -- the
command reads its own (`ai_lab`, the `pr-review` task key). The command is the FAMILY's
(`forgereview_declared.FAMILY_COMMAND`: `{runtimes.ai_lab.python} -m ai_lab.review --range {range} --lens {lens}
--model {model} --rules {rules} --paths {paths}`; `{rules}` is the registry's ids, so ai-lab imports none); a repo declares only where it differs, and a redeclared family command or a
retired host field (any `{capabilities.*}`: a host value is where a runtime lives, read from the machine file's
`[runtimes.<name>]`, never a capability) is refused (`famtests.reviewcommand`). `{runtimes.ai_lab.python}` is the
one runtime no host declares: every host builds it from the ai-lab commit its installed dev-lab's `uv.lock` pins,
with ai-lab's own lock `--frozen` and `--no-deps` (CI's `method` step), under `<forge home>/runtimes/ai-lab-<sha12>`
-- rebuilt when the pin moves, a `--runtime ai_lab.python=` overriding it on a CI runner, and a machine file still
naming `[runtimes.ai_lab]` refused until `workstation deploy` drops it (`dev_lab.dev.reviewruntime`). Every key optional:

```toml
[tool.dev_lab.review]
# command = [...]          # only a genuinely different method; placeholders {range} {paths} {lens} {model} {rules}
model = "<id>"             # the default is forgereview_declared.FAMILY_MODEL
synthesis = []             # optional: ["...", "--findings", "{findings}", "--range", "{range}"]
max_diff = "400 kB"        # one slice
max_total = "800 kB"       # one review: slices past it are listed, not read
derived = []               # generated-file globs beyond _famfiles_registry.GENERATED
strict = ["**/hooks/**", "**/rules/**", "tests/architecture/**", "**/contracts/**"]  # the default
light = ["docs-src/**", "**/.claude/memory/**", "**/*.md"]                          # the default
claim_stale = "1 h"        # the default
batch = true               # the default (forgereview_batch.FAMILY_BATCH): model calls via the vendor batch endpoint
on_expiry = "sync"         # the default: a batch request expired at 24 h is answered at once ("fail": a failed reviewer)
batch_wait = "20 min"      # the default: what one review waits on its batches before it posts pending
```

Every serve host may review (usually one host acts as integrator); a CLAIM keeps it to one. Before running the
command a host checks it can start it -- a missing executable, module or capability posts `error` with its reason, like every failure --
then posts `tests/review` = `pending`, `claimed by <host> at <time>, reviewing`, and replaces it with the final
status. Any other host skips a head whose `tests/review` carries any status, pending included, unless it is a
released claim (`released by ...`) or a claim older than `claim_stale` (default `"1 h"`, above the command's
own 30 min timeout): a host that died mid-review never blocks a head for good.

Undeclared, nothing is reviewed. Exit 2 is the command's named refusal (bad method, version or range): its
stderr reason is the `error` status. Exit 75 is a model BATCH still running (`{batch}`):
no verdict -- `tests/review` is `pending` `review batch pending, merge waits: ...` naming the batch, its state
(batch ids, no reply, no key) is a `review-batch` comment on the PR, and the next run of that head (a tick, a job
re-run, a takeover, the judge's next tick) resumes it instead of resubmitting
(`forgereview_batch`).

The in-process reviewer's keys (`max_tokens`, `rules`), the round cap (`max_rounds`) and the re-judging
command (`judge`) are retired and refused by name (the registry `src/dev_lab/dev/retired.toml`, scope `[tool.dev_lab.review]`).

## Session branches: one writer, by git

Every repo declares its long-lived branches in `[tool.dev_lab.branchset] sessions` -- the integration
branch is one of them. One host's one repo may carry SEVERAL sessions at once, each on its own branch in its own
worktree (the main checkout is just one more worktree). So a branch is protected for what it IS, never for
where it is checked out or which box pushes it: both move.

ONE-WRITER-PER-SESSION-BRANCH is git's own two mechanisms, and nothing is built for it (no lease refs -- every push would read and write origin, and every fetch would carry them):

- **Locally**, a branch is checked out in at most one worktree, so the seats of one host on a task share its
  `pr/<task>/integration` worktree (SHARED-CHECKOUT) or commit on a local fan-out branch merged into it.
- **Remotely**, a plain push is compare-and-swap: origin refuses a non-fast-forward, so a writer on a stale
  tip loses and must merge first. SESSION-HISTORY-ONLY-GROWS refuses the force that would bypass it.

The rest are refused at pre-push by the base row `session-branch` (`dev_lab.dev.sessionbranch`), from
local reads only -- no network call beyond the push itself -- with no escape hatch:

| rule | refuses |
|---|---|
| PUBLISH-IS-THE-LOCAL-REF | a push to `refs/heads/X` whose local ref, `HEAD` resolved, is not `refs/heads/X`: `HEAD:X` from another branch, `Y:X`, a bare sha, a detached HEAD; onto any branch, a bare sha or detached HEAD except onto the forge pushers' `MACHINE_BRANCHES` |
| SESSION-HISTORY-ONLY-GROWS | a push whose old remote tip (as git hands it to the hook) is not an ancestor of the new one: a forced non-fast-forward, and a deletion |
| INTEGRATION-TAKES-ONLY-FORGE-MERGES | a new first-parent commit on the integration branch past `pr_merges_since` that the forge did not merge: replaces INTEGRATION-IS-MERGES-ONLY for that branch |
| ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES | a push creating or updating `refs/heads/X` where the pushed tip's branch set does not admit `X` (not the trunk, a session, or an `ephemeral` glob): fan-out stays local |

The separate base row `closed-pr` (`dev_lab.dev.closedpush`) READS THE FORGE: NO-PUSH-ONTO-A-CLOSED-PR refuses a
push updating a branch whose newest PR into the integration branch was closed UNMERGED, naming the remedy (a new PR
from the branch, or a new branch name); a forge that cannot be read refuses. A merged PR's branch passes: the forge
continues it (LANDED-BRANCH-CONTINUES, above).

The base row `lossless-delete` (`dev_lab.dev.pushdelete`) judges EVERY branch a push deletes, however the push was
spelled, with the judgment `branchprune delete` makes (`dev_lab.dev.deletejudge`), after a fresh fetch and against
the open PR heads; an unreadable forge or origin refuses (`docs-src/dev/refusals.md#lossless-delete`). A tag holds
nothing. A machine branch its producer regenerates whole is declared DERIVED and goes whatever it carries:

```toml
[tool.dev_lab.integrator]
derived = [{ branch = "pr/relock", producer = "dev_lab.dev.relock" }]
```

The base row `pr-current` (`dev_lab.dev.prcurrent`) WARNS on a `pr/*` push whose tip
lacks `origin/<integration>` (fetched afresh; a failed fetch is named) or whose `uv.lock` is not the one
`origin/<integration>` holds, naming `forge sync`, and never refuses it (`advisory = true`): on the forge `pr-current` is an
ALARM, never a merge condition (the trial merge at merge time decides). `forge pr ready` refuses on
the same judgment of the pushed head -- never on the local tree, so it works from any checkout. A head holding integration's lock is current however old its pins are: lock lag is the integration
branch's, fixed by the one relock pull request, and `forge sync` on a child merges and commits no relock
([PR-HEAD-IS-CURRENT](refusals.md#pr-head-is-current)).

Before `pr_merges_since` stands, INTEGRATION-IS-MERGES-ONLY holds instead: a new first-parent commit on the
integration branch after `merges_only_since` (a sha, or `declaration`: after the first first-parent commit declaring
that value -- a new repo's root commit, or its last scaffold commit before the first push -- since no commit names its
own sha) that is not a two-parent merge with a `Merged-Branch:` trailer
whose merge audit passes.

The CPU/box seat stays a RESOURCE lock; it decides no ownership.

## A folded PR continues on its task branch

A task keeps ONE branch, `pr/<task>/integration`, however long it runs: it lands as one PR, and after the
land the same branch continues from the landed tip. A leftover per-feature head of the task is folded into that
branch by the integrator, who closes its PR with a comment naming the cause (`folded into #<N>`); a further push
onto the folded head is refused by NO-PUSH-ONTO-A-CLOSED-PR, whose door is:

1. `git merge-base --is-ancestor <old head> origin/<integration>` -- the work landed; else merge the old head into
   `pr/<task>/integration` and push that.
2. `git branch -d <old head>` -- the folded head is spent; continue on `pr/<task>/integration`.

The refusal names both steps (`dev_lab.dev.closedpush`).

A PR closed unmerged on `pr/<task>/integration` itself never strands the branch (D103: it is the task's only one):
the refusal's door is a new PR on that SAME head (`python -m dev_lab.dev.forge pr create --head
pr/<task>/integration --base <integration>`) or a reopen, and the push passes once an open PR heads it. No merge,
landing, fold cleanup or prune deletes a task's one integration branch (`dev_lab.dev.taskhead.outlives_landing`); an `integration-<n>` head goes once it landed.

## Child branches sync from integration

`DOWNSTREAM-SYNCS-INTEGRATION`: a child merges only integration. Another child's work reaches it once, through
integration.

```
python -m dev_lab.dev.forge sync                       # merge integration (and watched refs) if clean; relocks only on pr/relock
python -m dev_lab.dev.forge sync --watch origin/<ref>  # opt in to one more upstream; --unwatch, --list
```

- It trial-merges each upstream with `git merge-tree --write-tree`, reports how far behind and which files
  conflict, and merges (never rebases) only when every merge is clean: integration first, then each watched ref.
- On a conflict it merges nothing and names the files; resolve with a plain `git merge`.
- It never pushes. The owner measures what they touched and pushes.
- A child more than `[tool.dev_lab.integrator] behind_max` commits behind integration is the forge's to say:
  `forge serve` runs the behind/conflict report every tick and raises an `integration` alarm, naming this command,
  for each child past the bound or conflicting. No push is refused for it.
- The watched set is the checkout's git config `branch.<child>.labSyncFrom`, never a committed file.

## Pull requests target integration

`PRS-TARGET-INTEGRATION`: every pull request targets integration; one opened against the trunk is retargeted
with a comment saying why. Each task carries ONE PR, from its `pr/<task>/integration`.

Every repo ENFORCES it: `[tool.dev_lab.integrator] pr_heads = "integration"` is the family default (user ruling
D103; first a consumer ruling, D97, `dev_lab.dev.prheads`): `forge pr create` and `forge pr ready` refuse any
head but `pr/<task>/integration` of an open ledger task, the door being `git merge <feature>` in that branch's
worktree, a push, and that task's one PR. The exceptions are the repo's `derived` branches and `pr/relock`; the
integrator's own openers (train, lanes, `pr continue`, the task claim) call the client and never pass the door.
Frozen rows ride that one PR -- no separate frozen-row PR -- and promotion checks their receipt. Only a repo
declaring `pr_heads = "any"` opens a PR from any head.

`ONE-BRANCH-ONE-OWNER` (user design 2026-11-29, D558): one task, one branch, one PR -- the claim IS the task's
branch (`python -m dev_lab.dev.task start [--take] <slug>/integration`, `dev_lab.dev.taskclaim`); `task start
<slug>/<feature>` claims nothing (D103): it cuts the local lane `lane/<slug>/<feature>` from that branch. The claim's
owner is the tip commit's `Lab-Session` trailer and its lease the tip's time, with no heartbeat; a takeover waits
`[tasks] takeover_after` (default 2 h) for a branch held on this machine, in that machine's worktree, and
`[tasks] remote_takeover_after` (default twice that) for one held elsewhere. A session's identity is its native
harness session with its agent, `<agent>:<native id>` (`dev_lab.dev.native_session`, declared once in
`native_session.json`), inherited by every child. The `lab-session` commit-msg row writes it as a `Lab-Session:`
trailer (the machine stays in the hashed `Forge-Host:`) (`dev_lab.dev.labsession`);
`python -m dev_lab.dev.native_session whoami` prints it with its derived display name
`<machine> · <agent> · <6-hex suffix>`. A commit without a native session is never refused: a human's shell carries no trailer and the rule does not judge it; an ambiguous or invalid native
identity is refused by name. `Claude-Session:` is prose nothing reads. A session may hold several tasks, one branch
each; at the end of a turn the Stop row reminds a task branch with uncommitted or unpushed work to
push, so another session can take it over. A PR never blocks the flow.

`NO-STACKED-PRS`: `forge pr create` tells a head holding a commit of another open PR's head that integration does
not hold (`trialmerge.shares_unmerged`) that it is stacked and lands only after that PR, and opens it anyway.

`DRAFT-UNTIL-READY`: the rule row states it; the mechanism -- each forge's draft, the `pr ready`/`pr draft`
doors, the pending `tests/merge-ready`, the idle-draft alarm and `pr create --ready-when-current` (the serve readies
the draft once its head is current) -- is `dev_lab.dev.forgedraft`'s docstring.
A draft RUNS NOTHING: every job of a PR-started workflow on either forge is guarded at
render by `forgedraft.READY_ONLY`, and the serve claims no part, syncs and gates no head of a draft; marking it
ready (`ready_for_review`, or on Gitea the serve's next tick after the title edit) starts everything. A consumer takes it by re-rendering
(`python -m dev_lab.dev.ciworkflows render`).

HOLD: where `pr draft` is refused (GitHub, a caller without convert rights), `forge pr hold <N>` puts the `hold`
label on the PR and `forge pr release <N>` takes it off; merge-ready posts `pending` naming the release door and
the merge decision never lands a held head. Break-glass honors it too: a manual
`forge pr breakglass` and a wave's sweep refuse a held PR, naming the release door. The mechanism is `dev_lab.dev.forgehold`'s docstring.

## The integration tick

```
python -m dev_lab.dev.forge integration
```

- Fetches origin and each PR head (`pull/N/head`).
- Per child, says: merged into integration at `<sha>`, or deferred and why; behind N, clean or the conflicting
  files; its upstream set; the head's `tests/<part>` states and the open `area:*` issues citing it;
  promoted once the trunk holds the merge.
- **The report is one comment per PR**, found by a hidden marker and edited in place. A child without a PR gets
  an `integration` commit status on its head, posted only when it changed.
- The tick never writes a child branch.

## The ready predicate

`python -m dev_lab.dev.integrator queue [--json]` derives the merge queue from origin every time; nothing
stores it, so a duplicate or lost wake changes nothing.

- **A child is absorbed** when `git cherry <origin/integration> <tip>` prints no `+` line; absorbed children
  are skipped, including cherry-picked or rebased ones.
- An un-absorbed child is `merge` when its tip's parts stand PASS (any scope), `blocked` on a FAIL part,
  `waiting` otherwise. `lane_ready(statuses, head=)` is the one spelling of that rule.
- Integration is `promote` when its parts stand PASS at scope `full`, `blocked` on a FAIL, `parts-needed`
  otherwise.
- Order: oldest tip commit first, ties by branch name.
- The predicate, the order and the queue are the family's and are not configurable.

## Promoting the trunk

`TRUNK-MOVES-BY-FAST-FORWARD`: `integrate promote <sha>` moves the trunk to an integration commit when every
required `tests/<part>` part stands PASS at scope `full`, or at scope `incremental` on a base that stands. It
refuses naming the missing parts or the missing link, and refuses a trunk that is not an ancestor of `<sha>`
rather than merging. No merge commit ever lands on the trunk; the push admission row checks the same standing
when the holder pushes it.

INCREMENTAL VERIFICATION: no landing pause waits for a verdict -- integration keeps landing, and
a tip is judged by what changed since the last PASS, never by a full re-run. For an integration head the cluster
producer takes as BASE the nearest first parent that stands PASS, runs only the test files whose footprint meets
`git diff base tip` (`dev_lab.dev.increment`), and posts the part at scope `incremental` naming `base=<sha12>`
beside `ran=<n>`. A change to an input in every footprint (`pyproject.toml`, the interpreter pin, a root
`conftest.py`, a declared `everywhere` glob), any doubt, or no PASS ancestor widens that run to `full`. A tip
stands when each incremental part's base is its ancestor and itself stands -- transitively, each link verified,
at most 64 links -- down to a full PASS. `forge request full` stays the explicit door to a full run. A local
(box) producer still runs its part whole.

A LONG TEST IS NOT RUN ON A PR HEAD: one the repo marks `awaits_reference` (no reference is recorded) past 5
min, one it marks `before_promotion` past 15 min, by the times the run was planned with. Its record names
each, and the part says `awaiting=<n>` beside `ran=<n>`, never counting it as run. A full run takes it, and a
part with `awaiting` never stands for a promotion.

EMERGENCY: `integrate promote <sha> --breakglass --reason "<why>"` asks the open break-glass
wave's server (`forge breakglass open` opened it) to move the trunk past the parts. The server keeps
the shape rule -- `<sha>` on integration, a fast-forward -- pushes non-forced as the break-glass identity, counts
it as one of the wave's merges and audits the parts state it read; it posts no status. `forge protect apply
--family` makes that identity the trunk's only push-past-checks actor (GitHub: `bypass_mode: always` on the trunk
ruleset, `pull_request` on integration; Gitea: the break-glass login in the trunk push whitelist).

## Deploying on the trunk's advance

A repo that publishes a built static tree declares it once; the family CI door renders `deploy.yml`, which
deploys each time the trunk advances (and on `workflow_dispatch`), never on a pull request or another branch:

```toml
[tool.dev_lab.deploy]
target = "cloudflare-assets"     # Workers static assets: `wrangler deploy` (pinned major) in the directory
build = ["<command>", "..."]     # the repo's own build, each run by `uv run --no-sync` in the repo root
directory = "<built dir>"        # the built tree, holding the target's config

[tool.dev_lab.deploy.checkouts.<path>]   # optional: another repository the build reads
repository = "https://<host>/<owner>/<repo>.git"
rev = "<40-hex commit>"          # the pin the site is built from
token = "<SECRET_NAME>"          # optional: the Actions secret reading a private repository
bootstrap = true                 # optional: its environment by `dev_lab.dev.dep --bootstrap`
```

The job sets up with the base's `setup` steps (the ones ci.yml uses), reads `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` from the repository's Actions secrets, and runs in one `deploy` concurrency group, so two
deploys never overlap. The promote job, whose token push starts no workflow, dispatches it after promoting. A
malformed declaration is refused naming the key. The mechanism is `dev_lab.dev.sitedeploy`'s docstring.

## The merge audit

`MERGE-DEVIATIONS-NAMED`: a merge may not lose or rewrite a test in silence.

- `dev_lab.dev.mergeaudit` computes, per test, what a clean three-way merge would hold. A deviation is
  `LOST`, `ALTERED` or `CONFLICTED`, and each is named in the merge commit message:
  `Merge-Audit: <KIND> <test> -- <reason>`. A clean merge needs no line; a line naming no real deviation is
  refused.
- The base only refines the parents: it tells a side's deliberate deletion or edit from a resolution that
  dropped or reverted it. A criss-cross merge (several merge bases -- every downstream integration after
  the first) is audited like any other: per test, bases that agree give it that base, bases that disagree
  give it none, and a test with no base expects a body only where both parents hold the same one.
- It runs as the family base's `merge-audit` commit-msg hook, on both `git merge` and the commit that
  concludes a conflicted one, and refuses with the unnamed list and the remedy.
- Integrate by merge only: a rebase leaves no merge commit to audit.
- A Rust `#[test]` is audited by its presence, wherever its file lives: it is `LOST` or brought back, never
  `ALTERED`.
- The merge decision asks again for every merge a PR adds (`dev_lab.dev.mergeloss`): a test the trunk has and the
  merge result lacks, dropped by a merge nobody named it in, holds the PR. The exit is to restore the test, or to
  push an ordinary commit whose message carries `Merge-Audit: LOST <test> -- <reason>`. Break-glass
  holds on it as well (D269); a history the audit cannot read is only said there.
- Ask a landing's own questions before you hand a branch back: `python -m dev_lab.dev.forgelanding [<commit>]
  [--base <branch>]`. It needs no PR and answers in one go: the owner-DAG, the merge and its Python imports, the
  lost tests, then, when none of these holds, the compile.
- Not seen: a fixture or helper changed under an unchanged test body, and a changed Rust test body.

## Resolving a conflict

- Every resolution is decided by the family principles (the family section of `AGENTS.md`), not by one rule.
  Each class applies one: `mergeresolution.GROUNDS` is the map, and `ungrounded()` refuses a principle placed
  nowhere. newer-structure is one class of seven, not the default; when upstream extracted or split a file,
  your edits go to the new home, and when the newer side is not the simpler one, `simpler-side` wins.
- `MERGE-RESOLUTION-DECLARED` (`dev_lab.dev.mergeresolution`): a merge whose parents conflict lists each
  conflicted file once, `<path>: <class> -- <why>`, the why being the first-principles derivation. The forge enforces it: a PR is not merged while a merge
  commit its head adds over integration leaves one undeclared (`forgemerge.decide`), whoever made that merge,
  client or web UI. A message cannot be amended, so the remedy is to redo that merge with the declaration. The
  `merge-resolution` commit-msg hook makes the same judgment early, on the merge being committed.
- A shared count or pin that conflicts is arithmetic to redo on the merged tree, never a side to pick
  ([alignment](alignment.md)).
- Price a batch before touching a tree: `git merge-tree --write-tree --name-only <integration> origin/<branch>`
  lists a merge's conflicts without a checkout.

## Waking the integrator

The integrator may poll (fetch, `forge integration`, act, reschedule) or be woken by the observer. A wake
carries no state: it only means "derive again now". Polling is the floor that makes a lost wake harmless.

**The observer is `forge serve`, on EVERY host.** No host owns integration. Each serve tick derives the
queue (`integrator.observe`), and every row that asks a session to act -- a PR READY to merge, the
integration tip PROMOTE-able, a child or tip BLOCKED on a red to route -- is an ALARM (the stderr JSONL line,
the host card `forge queue` prints, `[alerts]`), re-derived each tick, so a row no longer derived simply
leaves. It is never an issue, nor is a `starved` part or a
break-glass commit: a break-glass wave's audit is the wave ledger's (`forge breakglass status` / `ack`).

## Failure modes

| failure | what happens |
|---|---|
| the child moved after its part was posted | the new tip has no part and reads `waiting` until a producer posts one |
| stale refs (no fetch) | every row prints its tip, so the staleness is visible; the module never fetches |
| forge unreachable | the command exits non-zero with the remedy; nothing is merged on a guess |
| the forge's auto-merge is broken | nothing reaches `integrate/main` but a break-glass push, whose issue names it |
| a child blocked on `failure` | listed with its tip; it is the owner's to fix, through its `area:*` issue |
