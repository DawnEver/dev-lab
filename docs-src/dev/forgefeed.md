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
- **A question awaiting the user alarms (PROPOSED).** Each tick reads the ledger's open questions
  (`task ask`, `Q<n>`, `dev_lab.dev.taskasks`): one still `asked` past `[asks] alarm` (a duration; default `"2 h"`)
  sounds an `asks` alarm to the declared `[alerts]` channels, and one `presented` re-alarms every `[asks] stale`
  (default `"24 h"`); `task present` hands the user the batch, `task decide --answers <slug>:Q<n>` closes one.
- **A due question reaches the integrator by hook (PROPOSED).** A question is due when `asked` 30 min and never
  presented, or `presented` 4 h and still unruled. In an integrator session only, the `UserPromptSubmit` row
  injects the due batch and the `Stop` row holds every stop until `task present` has run (it re-presents and
  re-stamps the 4-h ones): `dev_lab.dev.asksurface`, a ledger read with no subprocess. A seat's `task ask` also
  comments the question onto the ONE open issue labeled `board` (D410) through the forge retry door; a failure is
  said in its output, never fatal.
- **Delivered per session, on any branch (D319).** Each session hears its own subscription
  (`<home>/sessions/<session>.subs`): `python -m dev_lab.dev.forgefeed subscribe task:<slug> <forge>/<o>/<r>#<n>`
  names tasks and threads (e.g. a coordination issue addressed to its role); a PR it authored is heard without
  subscribing. A session on `main`, `integrate/main` or a review worktree hears as well as one on `pr/<slug>/<x>`;
  the first prompt subscribes a session to the task its branch names. Every event lands in the session's inbox.
- **Routed to its owning role.** An issue whose title names its owner -- `[integrator-tracked] ... (owner toolchain,
  ...)` -- or whose body carries an `owner: <role>` line belongs to the task of that name, so every session of the
  role hears it without a subscribe (`forgethreads.OWNER`).
- **A repo's forum, heard by every session in it.** A repo declares its all-seats threads (a queue, a coordination
  issue) in its own pyproject, `[tool.dev_lab.forum] threads = [1, 13]`; SessionStart subscribes the session to
  them by the checkout's origin, no task binding needed, and warns with the door while one is still unheard (hearer
  down, stale or not ticking; the repository under no `[repos]` entry): `dev_lab.dev.forumthreads`.
- **Heard at the next prompt.** Each change lands in its task's queue (`python -m dev_lab.dev.forgefeed
  task-pending <slug>` lists it); every session whose checkout is on the task's branch `pr/<slug>/integration` reads
  it once, through its own cursor. A cursor is per session and persisted under the machine home: an event
  read once is never replayed after the hearer or the session restarts, and one still being appended is read on
  the next take, never counted and lost (D319).
  A PR a session pushed belongs to the task its branch names. A comment this
  machine posted is not news.

- **An idle session is woken (D319).** The session's inbox is its one harness-neutral queue. `python -m
  dev_lab.dev.forgefeed await --session <id> [--timeout <duration>]` blocks until it holds an event, prints it as a
  prompt and exits (else names its re-arm line at the bound); run in the background, its exit re-enters the idle
  session. Under each changed thread it prints every comment the session has not read (author, time, first lines)
  and moves the session's read receipt past them (`dev_lab.dev.sessionreceipt`). A sleep loop over the forge is
  refused with this door (`SLEEP-POLL`). The session-start hook names the running harness's adapter and its arm line (`dev_lab.dev.sessionwake`).
  Claude Code re-invokes a session with a GOAL when such a command exits, so the Stop hook (`sessionwake stop`) holds a
  session whose transcript records an unmet goal and no live await for its own id, once, naming the exact arm line;
  a session without a goal is never held. Any live process running `forgefeed await --session <id>` counts, whoever
  launched it (a Monitor, PowerShell, Bash). `await --follow` streams each event as one line and never exits, so a
  Monitor arms it once per session instead of re-arming after every event. The Codex and agy surfaces live in the bridge (cc-config).
- **One stable hearer, and a question that answers it.** `forgefeed start` and the session-start hook run the
  hearer from the DECLARED dev-lab tool environment -- the current environment of the checkout the machine file
  names as `[repos] dev-lab` -- on every host layout: the caller's main tree may be an empty root with no
  pyproject, or on any branch (D319). Never a worktree's (republished or pruned under it); with none declared or
  bootstrapped the start is refused naming the declaration, the bootstrap and `forgefeed start`. A `task:<slug>` label
  written while no hearer runs says so with that door. `python -m dev_lab.dev.forgefeed status [<slug>]` answers
  whether the hearer runs (pid, interpreter, last tick), then EACH SESSION by name: whether it hears and since
  when, else why not and the door; and which open issues carry `task:<slug>`. The session-start hook says the same
  reasons for its own session, so no session starts silently deaf (D319).
- **A forge read is bounded.** `forge issue ...` and the forge's `pr view` read end within 45 s, naming what each attempt
  measured, instead of sitting through the retry loop's 96 s in silence.

Detail: the module doc of `dev_lab.dev.forgefeed`; the PR record is `dev_lab.dev.sessionprs`; the task of a checkout
is `dev_lab.dev.taskledger.task_of`.
