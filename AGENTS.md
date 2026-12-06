# dev-lab

The development system of the lab family: the forge, the hooks, the gate and `verify`, lane and worktree mechanics.

## How a change lands

The family flow, stated once in [the integration branch](docs-src/dev/integration.md):

- Cut `pr/<topic>` from `origin/integrate/main`, measure what you touched, commit, push, open a pull request.
- A producer claims the pushed head and posts `tests/<part>`; the FORGE merges the PR once every part
  stands PASS, the head merges cleanly and the merge passes the audit.
- `main` moves only by `integrate promote <sha>` on a full PASS.

The mechanisms are documented in `docs-src/dev/`; this repo declares its names in `pyproject.toml`.

## Four repos install this one, and none of them can see this history

`lab-commons` is the leaf: consumer-a, consumer-b and consumer-c import it, and nothing here
imports them. Every constraint below follows from that one fact.

- **A consumer inherits every runtime dependency**, including the ones it never uses. A new entry
  in `[project].dependencies` is a decision typed into the named set in
  `tests/test_arch_dependencies.py`, not a line that appears. Heavier or optional machinery ships
  behind an extra and an opt-in subpackage, as `dev_lab.dev` and `lab_commons.viz` do.
- **An upper bound here is a resolver constraint imposed on four trees.** A floor states what this
  code needs; a ceiling is somebody's bad afternoon, inherited. Fix the incompatibility, or pin it
  in the consumer that actually has the problem.
- **Importing the top level must not drag in a tier it did not ask for.** `dev_lab.dev`
  and `lab_commons.viz` are opt-in IMPORTS, each pinned against a fresh interpreter
  (`test_dev_gate.py`, `test_viz_gate.py`) — a convenience re-export would silently repeal that.
- **`__all__` is the contract, and there is no second place a consumer learns it was wrong.**
  A public module declares its surface, and every declared name resolves.
- **No `_legacy`/`_compat` alias, no deprecation shim, no dual entry point.** A caller that is not
  made to move does not move; two spellings of one idea then drift in four trees at once. The
  rename breaks, deliberately, at a point somebody chooses — and the consumers move WITH it.
- **A behavior a consumer's guard rests on is load-bearing even when it is private.**
  `_detect_repo_root` is imported by name across the family: change what it returns and four
  architecture suites change verdict, so the change is a breaking one whatever its underscore says.

Cites, from the shared registry: `LATEST-DEPENDENCIES`, `PUBLIC-SURFACE-DECLARED`, `FIX-THE-CAUSE`, `NO-LAZY-IMPORT`.

## A rule is shared; the thing that refuses one is not

This repo AUTHORS the family's development rules (`dev_lab.dev.rules`). These are the constraints that come with
owning that file. Universal rules are not restated here — they are cited by ID, and
`tests/test_the_adoption_accounts_for_every_rule.py` is what makes the citation a check.

- **A STATEMENT is universal; a MECHANISM is a path in ONE tree. Never conflate them.** A row in `_rule_rows.py` carries
  the statement plus the EXISTENCE PROOF that the rule is enforceable at all. It never grades another repo: an adopter
  supplies its own mechanisms through `Adoption`. Measured 2026-09-15 — when all 70 mechanisms were one repo's paths,
  lab-commons refused its own registry with 70 failures.
- **A row with no mechanism may not exist**, and a rule this repo cannot yet refuse goes in the
  ABSENT set BY NAME (`NAMED-SETS-NOT-COUNTS`).
- **A rule is added to `_rule_rows.py` only after the NOUN TEST**: delete every domain noun; if
  nothing constrains anything afterwards, the rule belongs to the repo that has that noun.
- **Rows are never deleted to make something pass.** A mechanism that has gone is repointed or
  restored — deleting the row is the one repair that turns a guarantee back into prose.
- **A rule ID is a handle, not a display name.** Renaming one is a breaking change to every
  adopter's rules page and its adoption test; rewording the STATEMENT is not.
- **This repo may not be the worst adopter of its own registry.** A gap closed here deletes its
  name from `_ABSENT` and lowers `_ABSENT_CEILING` in the same edit.

Cites, from the shared registry: `NAMED-SETS-NOT-COUNTS`, `ESCAPE-HATCH-CEILING`,
`DECLARATION-LIES`, `REGISTRY-OWNS-THE-DECISION`.

<!-- BEGIN dev-lab family section -->

## Family principles

_Rendered by `dev_lab.dev.agentsection` from `dev_lab.dev.principles`; a hand edit here is refused._

- **First principles** (`first-principles`): Derive from the actual system and current needs, not habit or precedent;
  state shaping assumptions.
- **Discard historical baggage** (`no-historical-baggage`): Remove obsolete structures, duplicates and dead paths no
  current need uses -- never a capability.
- **Occam's razor** (`occams-razor`): Simplest design meeting the need; nothing hypothetical; never a capability.
- **Single source of truth** (`single-source-of-truth`): Each fact lives in one place; all else derives from it.
- **Layered decoupling** (`layered-decoupling`): Depend one way through narrow interfaces; never into internals or
  upward.
- **Names match what they do** (`names-match-behavior`): A name says what the thing does now.
- **No backward compatibility** (`no-backward-compatibility`): No shims, aliases or dual paths for old callers; callers
  move with the change.
- **Progressive disclosure** (`progressive-disclosure`): An entry point states what is needed first and points to
  detail; no duplication across levels.
- **Keep every valuable parameter and option** (`keep-valuable-options`): Generality is a requirement: keep every
  parameter and option a real case uses or plausibly needs. A reference match ADDS a selectable option and never
  replaces or deletes the alternative; numerical method choices are options even with no current caller. Every
  retirement is classified (renamed, baggage, or capability-dropped) and only a user ruling drops a capability.
- **Every wall teaches** (`every-wall-teaches`): Every refusal or failure an agent hits names its cause and its door;
  one that does not is a mechanism gap, and closing it (a hook row, a remedy, a test) comes before the task. Never route
  around a wall or hand the user a command. The loop: docs-src/dev/feedback.md (dev-lab).
- **Fan out without a barrier** (`no-barrier-fan-out`): Parallel work is independent items, each landed the moment it is
  done; nothing waits for the slowest sibling -- no barrier-style orchestration (e.g. a dynamic workflow that joins all
  agents) unless a step truly needs every result. How: docs-src/dev/fanout.md (dev-lab).
- **Deliver an image by its absolute path** (`images-by-absolute-path`): An image handed to the user is named by its
  ABSOLUTE path, never a relative one (IMAGES-BY-ABSOLUTE-PATH).
- **A worktree is named for its task** (`worktree-names-its-task`): A worktree's name has a physical meaning tied to its
  task; a hash-like name (`agent-<hex>`, an appended hash) is forbidden (WORKTREE-NAMES-ITS-TASK).
- **Native first** (`native-first`): Python declares and orchestrates, Rust computes. A stage Rust owns is written in
  Rust from its first line; a Python version of it is only a scratch prototype, never a second implementation;
  acceptance is against references (analytic, the vendor ladder, the previous implementation during a migration), never
  against a Python twin.
- **Everything in its place** (`everything-in-its-place`): Each thing lives in the one owner responsible for it; a
  misplaced thing moves, never leaving a pointer or a copy.
- **No detour** (`no-detour`): Every hop must add something; a rule that forces a detour is the defect. Complexity is
  measured, not guessed.

## Family workflow

_Each rule is cited by ID; its full statement and refusing mechanism live in `dev_lab.dev.rules`._

- `SHARED-CHECKOUT`: A box holds a SHARED, possibly concurrent checkout: there is NO single-agent mode, the remote IS
  the only shared medium, pushing is the obligation rather than the last step of landing (a sync plus a normal
  (non-force) push to a seat-owned branch proceeds by default and never waits for approval, while marking a PR ready and
  merging stay separate decisions), and a verdict cannot be delegated to someone who cannot see the code.
- `NEVER-STOP`: Blocked is not a status: while one item waits, a seat takes the next one.
- `WORK-FROM-THE-QUEUE`: A seat takes its work with `task next` and sees it with `task backlog`.
- `ASSIGN-BY-MODULE`: The integrator assigns work only through the task ledger: TASK.md `modules:` and ONE `seat:`.
- `PROPOSED-BEFORE-COMMIT`: A new term, verb, schema row or frozen change waits as PROPOSED for a user receipt.
- `CHECK-RULINGS-BEFORE-ASKING`: Before asking the user, a seat reads `task rulings <term> --live-only`.
- `ONE-BRANCH-PER-SESSION`: Each task keeps ONE integration branch, `pr/<task>/integration`, and every session on the
  task works into it: seats commit there directly and push it normally (non-force, every local hook), with no
  per-feature head, no lane write-back and no `train/<module>` (D558); it keeps iterating whether or not its last land
  has reached integrate/main, and a missing verdict never blocks a commit or push to it (D554).
- `PRS-TARGET-INTEGRATION`: Every pull request targets the integration branch, and a task lands as ONE PR whose head is
  its `pr/<task>/integration` (D558), never one PR per feature: the integrator lands it and closes each PR folded into
  it with a comment naming the cause (folded into #<N>); one opened against the trunk is retargeted with a comment
  saying why.
- `STACKED-ON-DECLARED`: A task PR built on another task`s open PR (its `pr/<other>/integration` watched through
  `labSyncFrom`) declares it with `forge pr create --stacked-on N`.
- `DOWNSTREAM-SYNCS-INTEGRATION`: A task`s integration branch `pr/<task>/integration` (and any local fan-out branch
  below it) merges ONLY the integration branch, so another task`s work reaches it once, through integration, unless the
  owner opts in to watch named refs (another task`s integration branch it depends on) recorded in the checkout`s own git
  config (`branch.<child>.labSyncFrom`), never in a file, and `forge sync` merges integration first, then the watched
  refs, refusing any other ref by name; a seat syncs with its task by pulling `pr/<task>/integration`, which needs no PR
  to have landed (D558).
- `SUBAGENT-NO-PUSH`: A subagent never publishes (no push, no PR opened or readied, no skipped hook): it commits on its
  lane and hands the SHA back to the main session, which merges and pushes, the forge produces the verdict
  (VERDICTS-FROM-THE-FORGE), and a targeted measure of the tests it touched stays its own.
- `VERDICTS-FROM-THE-FORGE`: A verdict is a fact about (tree, env key, part), produced ONCE after the push by the forge
  serve host that claims its `tests/<part>` part and read from the forge: no pre-push hook runs a test, a full tier
  refuses outside the producer naming the remedy (push, then read the part), a targeted measure needs no claim, and a
  producer cites a stored PASS of its key rather than re-run.
- `TRUNK-MOVES-BY-FAST-FORWARD`: The trunk moves only by fast-forward to an integration commit whose every required
  `tests/<part>` part stands PASS at scope full, through `integrate promote`; it refuses with the missing parts named
  and the emergency door, and refuses a trunk that cannot fast-forward rather than merging into it.
- `MERGE-OR-DELETE`: A merged branch is DELETED and an unmerged one is MERGED -- into its task`s
  `pr/<task>/integration`, else into integration -- no third state: an `archive/*` tag or untracked rename hides work
  and is debt -- `branchset` lists it, deletes it when a declared branch or a task`s integration branch holds its tip,
  else names it to merge.
- `AGENT-GUARD`: The shared deny machinery, not prose, refuses a hand-written test invocation and a stash; a bare
  network verb is hinted to the retry door (adoption severities raise it), alike in every adopting repo.
- `HOOKS-LIVE-OR-LOUD`: No `[hooks] LIVE` banner at start means dead hooks: first run `-m dev_lab.dev.hookslive check`.
- `NETWORK-RETRY-THEN-REPORT`: The forge is a REMOTE service: a network verb goes through the retry wrapper rather than
  being called directly, and a write that still fails is REPORTED with its diagnosis instead of hammered.
- `PRODUCTION-ENTRY-POINT`: Reproduce a behavior through the PRODUCTION entry point, never an ad-hoc script handed out
  beside it, and treat a behavior not reachable from there as a gap to FIX, the boundary being the SUBJECT, not the tree
  the code happens to live in.

<!-- END dev-lab family section -->
