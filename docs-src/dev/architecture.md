# The family architecture

The normative specification of how the family is developed: the principles, the two kinds of repository, the
branch flow, the compute pool, consent, feedback, six contracts and the constitution. This page is the single
source; every other page owns a mechanism and points here for the WHY. Each contract states the rule, the code
that implements it today, and the GAP where today's code falls short -- a gap is a work item, never a license.

The concrete instance (hosts, accounts, addresses) is never written here ([topology](topology.md), first lines).

## Principles

First principles, no historical baggage, Occam's razor, single source of truth, layered decoupling, names match
behavior -- each in its place. Their statements live once in `dev_lab.dev.principles`; a repo renders them into
the family section of its `AGENTS.md`.

No detour: what a hop may add is a translation, a policy, or one point of control -- a hop adding none of them
is the detour. A repo declaring its owner graph in a root `dependencies.toml` names what each forwarding edge
adds, and `OWNER-DAG` ([refusals](refusals.md#owner-dag)) refuses an undeclared edge, a cycle, and a pass-through
that names nothing.

## Two kinds of repository

| kind | members | merge gate | heavy tests |
|---|---|---|---|
| toolchain (GitHub) | dev-lab, lab-commons, ai-lab, numerics-lab, document-lab, learn-lab, the optimization library, the winding library | GitHub Actions ONLY: no HPC, workstation or judge dependency | stay in the tree, marked heavy, excluded from the GitHub gate; exercised by the business repos' unified tests |
| business (Gitea) | the motor product, the winding application | forge producers ([the forge](forge.md)) | run here: unified and heavy verification, cross-repo integration |

- A business repo's test statuses are posted DIRECTLY by the HPC verification accounts (the `write` machine
  account, [topology](topology.md#3-forges-and-identities)); no relay re-posts them.
- Heavy is declared data ([testing discipline](testing-discipline.md)); a test definition is never copied into
  the repo that exercises it.

## The branch flow

`pr/*` -> `integrate/main` -> `main`. `integrate/main` may be red: a PR merges once its tests have RUN and every
red is on record (tested, not green). `main` moves only by `integrate promote`, a fast-forward to an integration
commit that is green. Mechanism: [branch layers](branch-layers.md), [the integration branch](integration.md).

## Who runs what, per forge

The placement is data: `[roles.gitea]` and `[roles.github]` in the family file (`dev_lab.dev.roles`) bind each
role to a host or a grant role; which machine holds each is the [topology](topology.md)'s fact. The shape (user
ruling 2026-11-27, architecture v2):

| forge | tests | fast gates | review | merge / prune | break-glass, promote |
|---|---|---|---|---|---|
| Gitea (business) | the verification account's ONE login cron tick, preparing, testing and gathering as Slurm jobs ([HPC clusters](hpc.md)) | the light-runner forge host | the review host (advisory) | the verification account | the forge host carrying `[ops.breakglass]` / `[ops.promote]` |
| GitHub (toolchain) | Actions only | Actions | the review host (advisory) | Actions | break-glass on the forge host carrying `[ops.breakglass]`; promote is Actions |

## HPC: one pool, two uses

The clusters are the compute pool for business-repo tests AND a research platform
([HPC clusters](hpc.md), [research from a workstation](hpc-from-a-workstation.md)). Both share one set of
mechanisms; each is owned where it is linked:

- The key-only doors `python -m lab_commons.hpc plan|submit|status|gather|retry|run|clean|log` (`log --tick`
  included), and nothing else: `HPC-THROUGH-THE-DOOR` ([refusals](refusals.md#hpc-through-the-door)).
- One shared ssh connection per host, a per-host rate limit with pacing, a 60 s poll floor, and
  `clean --timeout` (`lab_commons.hpc.sshgate`, same section).
- The quota guard, leases and the stray census (`lab_commons.hpc.lease`, `lab_commons.hpc.home.strays`,
  [HPC clusters](hpc.md#grants-the-machine-file)).
- Retention with an in-flight mark, re-checked before removal (`dev_lab.dev.retentionplan`,
  [artifacts](artifacts.md)).

## Consent and break-glass

- The consent door: the user's TOTP code, shown ONE plan digest, a preflight before the code is spent, and one
  single-use signed credential per grant (`dev_lab.ops.consent`, [topology](topology.md)).
- Break-glass bypasses the review AND the tests inside an open wave, each merge audited with its test state at
  merge (`dev_lab.ops.breakglass::tests_at`) under the consent that opened the wave.
- The AI review is ADVISORY on both forges: it runs and posts, the merge decision reports it, nothing waits on it
  (contract 4 below, article 3).

## Feedback

A session hears every PR it touched through ONE hearer: the doors record each PR in the session PR record
(`dev_lab.dev.sessionprs`), and the machine forge hearer (`dev_lab.dev.forgefeed`, [how a task hears the forge](forgefeed.md)) reads it and says each change at
the session's next prompt. No Monitor is armed and no `Stop` gate waits on a PR.

## The six contracts

### 1. Test identity

- **Contract.** A result is keyed by (repo, commit, test id or part, env key, verification policy). Two results
  that differ in any field are two facts; neither may overwrite the other.
- **Today.** A part's status description carries `env=` (the run's env key) and `policy=` (the policy version:
  a digest of the commit's `[tool.lab_commons.tests]`, `[tool.lab_commons.hpc]`, `[tool.dev_lab.parts]` and
  `uv.lock`, `dev_lab.dev.verdictenv::verdict_policy`), 8 hex each, beside scope, ran, hands and carried/cited
  (`platformparts::Part.description`). A local record stamps both; a cluster record the producer did not stamp
  gets the policy of the judged commit at post. `platformparts::facts_of` keys a commit's status HISTORY by
  (part, env, policy): a later post replaces only its own key, and `integrate promote` reads the history.
- **Gap (narrowed).** The forge itself still keeps one LATEST status per (commit, `tests/<part>`): readers other
  than promotion (queue, merge gate, push admission) read `status_list` and so still see only the latest post.
  The env and policy are cut to 8 hex in the 140-char description. A status posted before this change carries
  neither, so it is no fact of any policy and promotion refuses it until re-posted.

### 2. Promotion

- **Contract.** `main` is promoted to exactly the commit that was verified: an integration commit, fast-forward,
  every REQUIRED part PASS at scope full, in a declared env and policy, with no failure inherited unseen.
- **Today.** `dev_lab.dev.integrate::decide` refuses a sha not on `origin/<integration>`, a non-fast-forward, and
  any part not PASS at scope `full` (`platformparts::standing`). The required set is the base part, every part
  posted or handed to, AND every part the commit declares in `[tool.dev_lab.parts] required`
  (`platformparts::required_at`), which no waiver (unproduced, off the gate) removes. Only facts of the policy the
  promoted commit declares are read, a FAIL of it in any env outranks a PASS in another, and each must name its env.
  A part cited from the same tree or carried from an ancestor names its origin sha and keeps its SOURCE run's env
  and policy (`dev_lab.dev.forgecarry::DocsOnly.description`), so a carried PASS judged under another declared
  env (`uv.lock`) or test declaration refuses. A break-glass merge commit is a commit like any other: it is
  promoted only on its own parts.
- **Gap (narrowed).** The "declared env" is the commit's `uv.lock`, folded into the policy: no env KEY is pinned
  per part, so a PASS from any host whose env key differs under the same lock (another OS, another interpreter)
  is accepted, and a carried PASS's env key is compared with nothing. A part no repo declares required and no
  posted part hands to is still never required (only `base` is required by default).

### 3. Producer claim

- **Contract.** Exactly one producer runs a (commit, part); a claim is atomic, leased, recovered after a timeout,
  a retry keeps the result's identity, and publishing is idempotent across several verification accounts.
- **Today.** A claim is a `pending` status naming its owner (machine, login, cluster account); the holder is a pure function of the
  status history (`dev_lab.dev.forgeclaim::holder`, `assess`): replayed in forge order, the first claim takes
  the job, another owner takes it only if the holder's lease had lapsed by the forge clock at that post's
  `created_at`, and the holder's owner renews it. A loser posts nothing further; a stale retake while the
  lease is live, or an old owner's renewal after a retake, counts for nothing. The lease is `DEFAULT_LEASE`
  (6 h) on the forge's clock (`forge_now`). A result is posted only through `forgeclaim::publish`, which
  re-reads the history first: a settled context is a no-op and a claim that no longer holds withdraws; the
  outbox keeps the first result and drops an identical second (`dev_lab.dev.forgeoutbox`). A released claim
  with `producer.RETRYABLE` is claimable again. Every write is journaled and replayed until acknowledged.
  A cluster run's file is keyed by repo + sha + platform + scope (`dev_lab.dev.forgerunstate`).
- **Gap.** Neither forge offers compare-and-swap, so `publish` is read-then-post: a retake landing between
  its read and its post (possible only once the lease lapsed) lets both results reach the forge, and the
  outbox's first-result rule then decides. A result queued in the outbox (`platformparts.post`) is checked
  for duplicates there but not re-gated on the claim. A post the forge dates no `created_at` is judged at
  the reader's `now`.

### 4. Authorization

- **Contract.** One consent grant permits one action, on one subject, within its scope and expiry, once, and is
  audited; a plan changed after approval is refused.
- **Today.** A credential is Ed25519-signed over every field: `action`, `subject`, `params` and `params_hash`,
  `scope`, `cap`, `plan`, `issued`, `expires` (`dev_lab.ops.consent.credential::verify`). The action registry is
  `dev_lab.ops.consent.actions.ACTIONS`. A plan's digest is shown before the code and a changed plan is refused
  (`dev_lab.ops.consent.plan::load`); every credential issued from a plan SIGNS that digest as `plan`
  (`issuer.Issuer.issue_plan`), so `grant_plan`/`recover` refuse an answer of another plan and `planrun` carries
  only a credential whose `plan` is the plan it runs -- no ledger needed. An irreversible use is registered
  online, failing closed (`dev_lab.ops.consent.client::redeem`). A `breakglass.wave` is the user's one-code grant
  for a window (`max_merges`, `hours`); each merge is refused outside the family layer's `[family_repos]`, pinned to the head
  shown, and audited as (repo, PR, head, reason, tests) under the id of the credential that opened the wave
  (`dev_lab.ops.breakglass.Server`). The review is advisory: `dev_lab.dev.forgemerge::decide` never lists it as
  missing, merge-ready says why a head is unreviewed and the merged PR is told (`ready`), Break-Glass pushes
  never ask it (`dev_lab.dev.sessionbranch`); no branch protection requires `tests/review`
  (`dev_lab.dev.forgeprotect::required_contexts`).
- **Gap.** A wave's merges are bound to the grant only after the fact (the audit), not to subjects the user saw:
  by design, one code for a window. `redeem` itself does not compare `plan` -- a host verb redeems a credential
  without knowing which plan it runs; the client sides (`planrun`, `grant_plan`, `recover`) check it.

### 5. Generated artifacts

- **Contract.** dev-lab generates every family file a member repeats; a hand edit is detected; a generator change
  is shown not to change unrelated repos.
- **Today.** `dev_lab.dev._famfiles_registry.PROJECT_FILES` lists every project file and its owner; `famfiles` renders
  them (`render_all`). Workflows are rendered from TOML and the drift check compares rendered bytes, refusing a
  hand-written one (`dev_lab.dev.ciworkflows`, stamp `RENDERED_BY`). The dev index table is
  `devdocs::pointer_table`. A lock left behind its dependencies alarms (`dev_lab.dev.drift`).
- **Today, cross-repo.** `dev_lab.dev.rendergoldens` renders every famconfig base, whole family file and workflow
  for the generic declaration fixtures in `tests/_render_fixtures/` and compares them byte for byte with
  `tests/_render_goldens/`: a generator change names each render it moves, and moving a golden is a reviewed
  `rendergoldens update`. Consumers read rendered lists from dev-lab -- `ciworkflows.base_names(forge)`, and
  `rules.enforced_ids(declared_absent)` for a registry adoption -- instead of copying them.
- **Gap.** The fixtures are representative, not the members' own declarations, and the agent-hook renderers
  (`agent_guard`, `hook_adoption`, `autodoors`) are not in the golden set. The motor product reads the lists only
  after it relocks onto the dev-lab commit that adds `enforced_ids`.

### 6. Failure ownership

- **Contract.** Every non-PASS names its owner class: code, environment, scheduling, vendor license, network, or
  status publishing; only a code failure is the author's red.
- **Today.** One enum, `dev_lab.dev.producer::Owner` (`code`, `environment`, `scheduling`, `vendor-license`,
  `network`, `status-publishing`, `part-refusal`, `setup` -- a hosted part's declared setup failed, `hostedsetup`). The forge keeps its four states; the owner is the `class=<owner>` field of an
  `error` description (`producer.owned`, read by `producer.owner_of`, tolerant of other `key=value` fields). A
  `failure` part is `code`. Every release names its class: `release_reason` and `box_release_reason`
  (environment, scheduling), a declared outage (`producer.unreachable` network / environment / scheduling /
  status-publishing, `producer.license_outage` vendor-license -- released `RETRYABLE`, re-claimed), a commit's own
  defect `refused at this commit:` (code), superseded and no-room releases (scheduling), a dead host's intent
  (environment). `platformparts.standing` reads the class: an `error` naming `class=code` is FAIL, any other
  class leaves the commit INCONCLUSIVE (never PASS, so it blocks promoting `main`) and its problem says
  "not the author's (class=...)"; `forgenotice` tells the author only of `code` reds.
- **Gap.** Contexts outside `tests/` (`forgeheadgate`, `forgemerge`, `forgereview`, `forgesecurity`) still post an
  unclassed `error`, read as unowned (not the author's). Both forges still render every `error` red; the class is
  readable in the description only.

## The constitution

| # | article | today |
|---|---|---|
| 1 | Humans hold final authority over high-risk actions; an agent cannot widen its own permissions. | implemented: consent door, `CONSENT-CODE-FROM-THE-USER` |
| 2 | dev-lab governs family development and carries no business or compute duty that is not its own. | implemented |
| 3 | GitHub toolchain repos' merge gate does not depend on HPC, workstations or the judge being online. | implemented: the review is advisory, never a merge condition (contract 4) |
| 4 | Gitea business repos carry heavy verification and cross-repo integration; test definitions are not needlessly copied. | implemented in dev-lab: lists read from `ciworkflows` and `rules.enforced_ids`; the motor product adopts at its next relock (contract 5) |
| 5 | Each fact has one authoritative source; derived artifacts are maintained by deterministic generation. | partly: `rendergoldens` pins every fixture render; the agent-hook renderers are outside it (contract 5) |
| 6 | `integrate/main` may fail; a normal promotion of `main` requires a green verification of the exact commit. | partly: required set, env and policy unchecked (contract 2) |
| 7 | Break-glass is an explicitly authorized, fully audited exception and does not change test facts. | implemented: a wave waives tests and review, audits each merge under its consent; merges bound after the fact (contract 4) |
| 8 | Every HPC operation follows the one door, rate limit, quota protection and cleanup rules. | implemented: `HPC-THROUGH-THE-DOOR` |
| 9 | Every CI status is traceable to a specific commit, test, environment and execution record. | target: no env in the status (contract 1) |
| 10 | Reuse existing capability first; a new service is introduced only when a real need proves it necessary. | implemented as review practice; nothing enforces it |
