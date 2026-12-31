# How a task hears the forge

A task hears what it subscribes to without anyone relaying it (`TASK-HEARS-ITS-FORGE-EVENTS`).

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
- **A question awaiting the user alarms, one batch per burst (PROPOSED).** Each tick reads the ledger's open
  questions (`task ask --kind <kind>`, `Q<n>`, `dev_lab.dev.taskasks`). Its kind routes it (integrator D105):
  `proposed-row` and `method-option` go forum-first -- listed in the queue index, settled by a `(forum)` decision,
  sent on by `task escalate`, and past `[asks] forum` (default `"48 h"`) settled alone by the session answering for its task; `capability-drop`, `frozen-receipt`,
  `account` and `budget` go to the user. Once the oldest user-route question is still `asked` past `[asks] alarm`
  (default `"2 h"`) ONE `asks` alarm carries every such question to the declared `[alerts]` channels, and the
  `presented` batch re-alarms every `[asks] stale` (default `"24 h"`); `task present` hands the user the batch,
  `task decide --answers <slug>:Q<n>` closes one.
- **Delivered per session, on any branch.** Each session hears its own subscription
  (`<home>/sessions/<session>.subs`): `python -m dev_lab.dev.forgefeed subscribe task:<slug> <forge>/<o>/<r>#<n>`
  names tasks and threads (e.g. a coordination issue addressed to its role); a PR it authored is heard without
  subscribing. A session on `main`, `integrate/main` or a review worktree hears as well as one on `pr/<slug>/<x>`;
  the first prompt subscribes a session to the task its branch names. Every event lands in the session's inbox.
- **Routed to its owning role.** An issue whose title names its owner -- `[integrator-tracked] ... (owner toolchain,
  ...)` -- or whose body carries an `owner: <role>` line belongs to the task of that name, so every session of the
  role hears it without a subscribe (`forgethreads.OWNER`).
- **A busy thread loses no event (v1 #1285).** The cursor deduplicates by thread identity at its second, never by
  time alone, so a thread changed in the cursor's second after the read is heard; and a session's own comment hides
  the thread from it only when it brought no other new comment (the comment count the listing carries).
- A SEAT NAMED ON A BOARD IS WOKEN (PROPOSED): a new comment on an issue labeled `board` whose line opens
  `**<SEAT>:**` or `**<SEAT> or <SEAT>:**` (each SEAT a seat of an open ledger task) reaches every session here
  subscribed to a task that seat holds, once per session; the forum seat's explicit door is
  `python -m dev_lab.dev.forgefeed notify <seat> <comment-url-or-id>`.
- **A repo's forum, heard by every session in it.** A repo declares its all-seats threads (a queue, a coordination
  issue) in its own pyproject, `[tool.dev_lab.forum] threads = [1, 13]`; SessionStart subscribes the session to
  them by the checkout's origin, no task binding needed, and warns with the door while one is still unheard (hearer
  down, stale or not ticking; the repository under no `[repos]` entry): `dev_lab.dev.forumthreads`.
- **Mail between seats and sessions (PROPOSED, 2026-12-10).** `python -m dev_lab.dev.mail send <seat|session>
  --body-file -` posts to the addressee's inbox; the hearer delivers each message WHOLE to every session here whose
  subscribed tasks hold that seat (or whose id it is). A harness with no hook reads `mail inbox --follow`. The
  transport and its stages: [devlab-host.md](./devlab-host.md).
- **The forum seat's verbs (PROPOSED, D656).** `python -m dev_lab.dev.forum watch [--repo R] [--self TAG]
  [--seat S]... [--follow]` streams every comment repo-wide through the one forge client and a machine-local
  cursor, marking PROPOSED, fast-review and provisional-pass posts and dropping tidy, folded, superseded and retargeted ones;
  `census [--seat S]... [--silent-min N] [--json]` gives each seat's last post (the seat an open ledger task or a
  `--seat` names, else a `**TAG:**` opener) and each `origin/pr/*/integration` push, flagging SILENT and WAIT;
  `read <id>...` prints comments whole. They are the first consumer-facing surface of the seat-presence and watch
  layer, devlab-host stage 4 (`devlab-host.md`, `sessions` and `mailbox`): census computes presence from forge and
  git facts today, and the host's `sessions` registry replaces that source in stage 4, the verbs unchanged.
- **Heard at the next prompt.** Each change lands in its task's queue (`python -m dev_lab.dev.forgefeed
  task-pending <slug>` lists it); every session whose checkout is on the task's branch `pr/<slug>/integration` reads
  it once, through its own cursor. A cursor is per session and persisted under the machine home: an event
  read once is never replayed after the hearer or the session restarts, and one still being appended is read on
  the next take, never counted and lost.
  A PR a session pushed belongs to the task its branch names. A comment this
  machine posted is not news.

- **An idle session is woken.** The session's inbox is its one harness-neutral queue. `python -m
  dev_lab.dev.forgefeed await --session <id> [--timeout <duration>]` blocks until it holds an event, prints it as a
  prompt and exits (else names its re-arm line at the bound); run in the background, its exit re-enters the idle
  session. Under each changed thread it prints every comment the session has not read (author, time, first lines)
  and moves the session's read receipt past them (`dev_lab.dev.sessionreceipt`). A sleep loop over the forge is
  refused with this door (`SLEEP-POLL`). The session-start hook names the running harness's adapter and its arm line (`dev_lab.dev.sessionwake`).
  Claude Code re-invokes a session with a GOAL when such a command exits, so the Stop hook (`sessionwake stop`) holds a
  session whose transcript records an unmet goal and no live await for its own id, once, naming the exact arm line;
  a session without a goal is never held. Any live process running `forgefeed await --session <id>` counts, whoever
  launched it (a Monitor, PowerShell, Bash). `await --follow` streams each event as one line; with `--timeout` it ends
  cleanly at its bound naming the line that continues it, so a Monitor
  re-arms once per bound, not after every event. A background shell wakes its session only when it exits, so it runs
  `await` without `--follow`; the hold names both, each bounded (`BACKGROUND-SHELL-IS-BOUNDED`). The Codex and agy surfaces live in the bridge (cc-config).
- **One stable hearer, and a question that answers it.** `forgefeed start` and the session-start hook run the
  hearer from the DECLARED dev-lab tool environment -- the current environment of the checkout the machine file
  names as `[repos] dev-lab` -- on every host layout: the caller's main tree may be an empty root with no
  pyproject, or on any branch. Never a worktree's (republished or pruned under it); with none declared or
  bootstrapped the start is refused naming the declaration, the bootstrap and `forgefeed start`. A `task:<slug>` label
  written while no hearer runs says so with that door. `python -m dev_lab.dev.forgefeed status [<slug>]` answers
  whether the hearer runs (pid, interpreter, last tick), then EACH SESSION by name: whether it hears and since
  when, else why not and the door; and which open issues carry `task:<slug>`. The session-start hook says the same
  reasons for its own session, so no session starts silently deaf.
- **A forge read is bounded.** `forge issue ...` and the forge's `pr view` read end within 45 s, naming what each attempt
  measured, instead of sitting through the retry loop's 96 s in silence.

Detail: the module doc of `dev_lab.dev.forgefeed`; the PR record is `dev_lab.dev.sessionprs`; the task of a checkout
is `dev_lab.dev.taskledger.task_of`.
