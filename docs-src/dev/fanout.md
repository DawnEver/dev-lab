# Fan-out

Parallel work happens in worktrees, one LOCAL branch each, each with its own `.venv`. Create the worktree under
`.claude/worktrees/`, bootstrap its environment, split work by file-disjointness, measure only what you touched,
commit, and merge the lane into the task's one `pr/<task>/integration`, which is the only branch pushed (user
ruling D103; a subagent hands its SHA back instead). Proving the combination is the forge's job, not yours.

## Environments: each worktree owns its venv

- Each worktree owns its `.venv`, with an editable install of its own source. Never borrow the primary
  checkout's interpreter for a worktree, and never change the primary's environment from a lane.
- Bootstrap or repair a worktree's environment from the repository root, with any interpreter that has
  `lab-commons[dev]`:

  ```text
  <available python> -m dev_lab.dev.dep --bootstrap <worktree> [--extra <name> ...]
  <worktree>/.venv/Scripts/python.exe -m dev_lab.dev.dep --root <worktree> --sync
  ```

  The target is always `<worktree>/.venv`, never an inherited `VIRTUAL_ENV`. Failures exit non-zero.
- `--sync` installs exactly the committed `uv.lock` and never writes it (`uv sync --locked`); a lock that no longer
  matches `pyproject.toml` is refused naming the relock. Moving the lock -- a family kit included -- is
  `dep --lock-upgrade <tree> [--upgrade-package <kit>]`, which moves lab-commons with any `*-lab` kit and then
  builds the new lock; commit the `uv.lock` it writes. For a relock to be measured on the forge rather than built
  on the workstation, add `--lock-only`: it writes the lock without updating the worktree environment. The lock-lag
  check names the relock door when a kit falls behind.
- Extras are installed ON DEMAND. With no `--extra` and nothing declared, a sync installs the base
  dependencies and NO extra -- never every available one. A consumer declares the extras every worktree needs, and
  maps each test need (a resource marker, the need-set a part is named for) to the extra that serves it; explicit
  `--extra` flags replace the declared list. `--dry-run` checks without mutating.

  ```toml
  [tool.dev_lab.dep]
  extras = ["dev"]
  needs = { simba = "simba" }   # need -> declared extra
  ```

  `verify --part <part>` refuses a part whose need maps to an extra this environment lacks, naming the exact sync
  that adds it (the declared extras plus the missing one,
  `python -m dev_lab.dev.dep --root <tree> --sync --extra ...`). Add an extra when a task needs it; never bootstrap
  a lane with every extra.

- An environment is the lock. To run against a family sibling's LOCAL checkout instead of its locked version,
  declare it: per machine in the machine file, or for one run with `--local <name>` (repeatable). The sync
  then installs it over the lock, editable and with `--no-deps`, and prints `LOCAL OVERLAY: <name> -> <path>@<tree>`
  every time. Remove the declaration and sync again to return to the lock. The path is `[repos] <name>` when set,
  else the checkout beside this one; a name the lock does not hold, a missing checkout, or one naming another
  project is refused (`dev_lab.dev._dep_local`).

  ```toml
  # ~/.config/lab-commons/config.toml -- per machine, never committed
  [dep]
  local = ["lab-commons"]
  ```

- A run in worktree A blocks mutation of A's environment only, not bootstrap or sync of B's; CPU contention is
  the box seat's job ([box resources](box-resources.md)).
- A log name is a NAME, not a path: the runner places it under its own dated directory and refuses a separator.

## Setting up a lane

- A lane is LOCAL: it is never pushed and never a PR head. Only the task's `pr/<task>/integration` lives on
  origin (user ruling D103); the pre-push `session-branch` row refuses an agent's push of any other `pr/*` head,
  a `train/*` head or a `pr/<number>` head, naming the merge door.
- `python -m dev_lab.dev.task start <task>/<feature>` cuts the lane `lane/<task>/<feature>` from origin's
  `pr/<task>/integration` in its own worktree, pushes nothing and opens no PR; it names the fold door. A lane
  names its task, so a repo requiring a task branch commits on it. `task start <task>/integration` is the claim
  of the task's one branch (a new ref and its draft PR).
- Or by hand: branch from the task's integration tip, never from `main`, and **create the worktree at an explicit
  commit, inside the repo**: `git worktree add --detach .claude/worktrees/<name> <sha>`
  ([worktrees stay inside](worktrees.md)).
- **Split by file-disjointness.** Shared hotspots (an entry-point module, the central chain, the registries
  every feature touches) go to ONE lane, or are serialized.
- There is no lane ledger: `python -m dev_lab.dev.worktrees` lists the trees, `--prune` reclaims clean,
  landed, unoccupied ones holding nothing unlanded, and `--remove <name>` removes one named clean tree
  ([worktrees](worktrees.md), [auto mode runs the doors](auto-doors.md)).

## Subagents: give them a sha, not your HEAD

- An agent spawned with automatic worktree isolation gets a tree based on the PRIMARY checkout's HEAD, not on
  your lane, so every commit your lane has not merged is absent from it. It then either reports the premise
  false or, worse, reasons about code nobody runs.
- **Spawn it without automatic isolation and make its first step**
  `git worktree add --detach .claude/worktrees/<name> <sha>`, with the sha, never a branch name.
- Then have it check where it landed before anything else: `git rev-parse HEAD` against the sha, plus a count of
  a symbol the task needs that must be non-zero. A zero count is a STOP.
- A subagent measures what it touched, commits and hands back its SHA; it never pushes (`SUBAGENT-NO-PUSH`).
- Heavy testing is the main session's: a subagent runs only `verify -- <touched paths>`, never a heavy, gate or full selection, and hands any `forge request` or HPC submit to the main session (`HEAVY-IS-THE-MAIN-SESSIONS`).
- Its hand-back carries a **Walls hit** section: each refusal it met, whether it named a door, and what closed
  or recorded the gap ([feedback.md](feedback.md#a-subagents-hand-back)).
- Tell it not to kill processes or delete lock files it does not own.

## No barrier: land each item when it is done

- `no-barrier-fan-out` (the family section of `AGENTS.md`): split the work into items that
  stand alone, and land each one (commit, hand back, push) the moment it is green. A barrier makes every item
  wait for the slowest sibling, so the fan-out runs at the speed of its worst agent.
- Do not use barrier-style orchestration -- a dynamic workflow, or any driver that spawns agents and joins on
  all of them before acting. Spawn them in the background and act on each notification as it arrives.
- A join is legitimate only when one step truly needs every result (a combined verdict, a merge of all lanes);
  make that step its own item and keep everything before it unjoined.

## Measuring under fan-out

- A targeted measure is the tests you wrote or touched, not a subset of the suite. Many lanes measuring at once
  share the box's one CPU seat; a measure waits briefly, attaches to an identical run in flight, or cites a
  cached key, and otherwise refuses naming the holder.
- The process table answers "is it alive", never "where is it": dump the stack of the real worker pid.
- A number you cannot reproduce is an anecdote: count what else is running before quoting a duration.

## Landing

- Each lane: implement, measure, commit on its branch (a subagent hands the SHA back), report SHAs, the
  measurement and every file touched.
- Fold it: in the worktree of `pr/<task>/integration`, `git merge <lane>`, then
  `python -m dev_lab.dev.netverb -- git push origin pr/<task>/integration`. The lane itself is never pushed.
- The task's ONE PR is its integration branch's, into the integration branch; there is no PR per lane or
  feature. The forge merges it once its parts stand PASS ([the integration branch](integration.md)).
- Once merged into `pr/<task>/integration`, delete the worktree, its output directory and the lane, tree clean
  first ([one branch per session](branch-set.md)).
