# How a task hears the forge

A task hears what it subscribes to without anyone relaying it (`TASK-HEARS-ITS-FORGE-EVENTS`, D79, D81).

- **Subscribe with a label.** Put `task:<slug>` on an issue or PR. A PR a session of the task opened or pushed is
  subscribed already. Nothing else subscribes.
- **One read per repository.** One machine hearer, `python -m dev_lab.dev.forgefeed run` (started at session start),
  asks each repository the machine file declares under `[repos]` for its issues and PRs updated since that
  repository's saved cursor (`issues?state=all&since=`). Labels come with each row, so routing costs no further
  read; adding a label moves the thread's `updated_at`, so it is heard on the next tick. A 304 to the stored ETag
  costs nothing. Commit statuses are in no listing, so open PRs still have their statuses read.
- **The tick is a setting:** `[forgefeed] tick` in the machine file, a duration such as `"2 min"`; default 120 s.
- **The prune duty rides on its own interval.** Where the family binds `prune = { host = "<this machine>" }`, every
  `[forgefeed] prune_duty` (a duration; default `"30 min"`) the hearer fetches each declared checkout and runs the prune duty:
  close landed PRs, sweep, prune merged heads, observe the branch policy ([branch set](branch-set.md)).
- **A break-glass wave awaiting review is news, never an issue.** Where the machine file declares a `[breakglass]`
  endpoint, the hearer asks its status at most every 30 minutes and each session is told each wave in `audit`
  once, with its door (`forge breakglass status`, then `forge breakglass ack <wave>`): `dev_lab.dev.forgewaves`.
- **Delivered per session, on any branch (D319).** Each session hears its own subscription
  (`<home>/sessions/<session>.subs`): `python -m dev_lab.dev.forgefeed subscribe task:<slug> <forge>/<o>/<r>#<n>`
  names tasks and threads (e.g. a coordination issue addressed to its role); a PR it authored is heard without
  subscribing. A session on `main`, `integrate/main` or a review worktree hears as well as one on `pr/<slug>/<x>`;
  the first prompt subscribes a session to the task its branch names. Every event lands in the session's inbox.
- **Heard at the next prompt.** Each change lands in its task's queue (`python -m dev_lab.dev.forgefeed
  task-pending <slug>` lists it); every session whose checkout is on a head `pr/<slug>/<feature>` of the task reads
  it once, through its own cursor. A cursor is per session and persisted under the machine home: an event
  read once is never replayed after the hearer or the session restarts, and one still being appended is read on
  the next take, never counted and lost (D319).
  A PR a session pushed belongs to the task its branch names. A comment this
  machine posted is not news.

- **An idle session is woken (D319).** The session's inbox is its one harness-neutral queue. `python -m
  dev_lab.dev.forgefeed await --session <id> [--timeout <duration>]` blocks until it holds an event, prints it as a
  prompt and exits (else names its re-arm line at the bound); run in the background, its exit re-enters the idle
  session. The session-start hook names the running harness's adapter and its arm line (`dev_lab.dev.sessionwake`).
  Claude Code re-invokes a session with a GOAL when such a command exits, so the Stop hook (`sessionwake stop`) holds a
  session whose transcript records an unmet goal and no live await for its own id, once, naming the exact arm line;
  a session without a goal is never held. The Codex and agy surfaces live in the bridge (cc-config).
- **One stable hearer, and a question that answers it.** `forgefeed start` and the session-start hook run the
  hearer from the DECLARED dev-lab tool environment -- the current environment of the checkout the machine file
  names as `[repos] dev-lab` -- on every host layout: the caller's main tree may be an empty root with no
  pyproject, or on any branch (D319). Never a worktree's (republished or pruned under it); with none declared or
  bootstrapped the start is refused naming the declaration, the bootstrap and `forgefeed start`. A `task:<slug>` label
  written while no hearer runs says so with that door. `python -m dev_lab.dev.forgefeed status [<slug>]` answers
  whether the hearer runs (pid, interpreter, last tick), then EACH SESSION by name: whether it hears and since
  when, else why not and the door; and which open issues carry `task:<slug>`. The session-start hook says the same
  reasons for its own session, so no session starts silently deaf (D319).
- **Each seat publishes its lane census** (v1 #1 57524). Every session's hooks record its busy/idle clock and its
  running subagents (`dev_lab.dev.sessionpulse`: Claude Code's `SubagentStart`/`SubagentStop`; Codex and agy fire
  no subagent start, so their count is said unsupported by name). Every tick the hearer joins those records with
  the linked worktrees of every `[repos]` checkout, each owned by its tip's `Lab-Session`, and edits ONE card
  marked `<!-- lab-commons:seat:<machine> -->` on the private thread `[forgefeed] census = "<forge>/<o>/<r>#<n>"`
  names; the edit is the heartbeat. `python -m dev_lab.dev.forgefeed census` prints it locally with the last
  publish's outcome (`dev_lab.dev.seatcensus`).
- **A forge read is bounded.** `forge issue ...` and the forge's `pr view` read end within 45 s, naming what each attempt
  measured, instead of sitting through the retry loop's 96 s in silence.

Detail: the module doc of `dev_lab.dev.forgefeed`; the PR record is `dev_lab.dev.sessionprs`; the task of a checkout
is `dev_lab.dev.taskledger.task_of`.
