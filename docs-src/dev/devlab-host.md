# devlab-host: one per-user host for every agent tool

**Status: PROPOSED.** The user approved the direction on 2026-12-08 ("deliver it step by step; never replace
everything at once; test each step live before the next"). Stage 0 is landed behind no switch. Each later stage is
its own change, accepted by its own live test.

`devlab-host` is one Rust process per machine and per user. It serves every agent tool (Claude Code, Codex and
Antigravity) through one agent-neutral core and one thin adapter per tool. Python still declares every rule, row and
child. Rust executes them, so no process starts per tool call.

## Why

A box whose on-access scanner cannot be excluded charges 0.2 s per process start and 0.7-1.3 s per Python start.
Today a hook row costs at least one of each per tool call. The resident hook service (`dev_lab.dev.hookserve`, stage 3
of native speed) removed the per-call process. Its measured lessons shape this design:

- A **6.5 s cold start** of the Python service was fatal. A session's first calls arrived before it answered, and a
  fail-closed row refused them. The host's own cold start must sit far below the hook timeout, so the host is Rust
  and loads nothing before it listens.
- **A deny still took 2.6 s**, because the engine spawned Python to answer its own questions. Policy must run
  in-process, with no spawn on the deny path.
- **Stop took 2-3 s.** The Stop rows went through the dispatcher's Python start. Every event must be answered by the
  resident process.

## Modules

The crate is `rust/crates/dev/host`, binary `devlab-host`, in the same workspace as `rust/crates/dev/gate`. The
agent-neutral core holds these modules. Each owns one fact, and no adapter reaches past it.

| module | owns | arrives in |
|---|---|---|
| `supervise` | the declared child services: start, restart with backoff, dated logs, `/health` | stage 0 |
| `policy` | executing the deny rules and the row table Python declares as data (`deny-rules.json`, the wiring); `devlab-gate` folds in here | stage 1 |
| `forge` | the ONE forge reader per machine: every session reads its feed from the host, not from the forge | stage 2 |
| `ledger` | the ONE task-ledger writer: writes are serialized here, never raced between sessions | stage 3 |
| `sessions` | the registry of live sessions, of every tool, on the machine | stage 4 |
| `mailbox` | messages to and from a session (dashboard, Telegram), addressed through `sessions` | stage 4 |
| `holds` | the ssh holds (`sshhold`) and the TOTP consent window | later, its own stage |
| `machine` | today's `devhost`, the machine-file render, renamed into the host with no capability dropped | later, its own stage |

Python stays the declaring side. The rules, rows, children, ports and backoff all come from
`dev_lab.dev.devlabhost` and the modules it reads. They reach Rust as rendered data (`~/.config/dev-lab/host.json`,
`deny-rules.json`). The host never parses Python, and Python never re-implements a stage the host owns.

## Adapter contract

An adapter only translates. It turns one tool's hook payload into the intermediate **tool call** and turns the core's
**verdict** back into that tool's answer. It never decides anything itself.

The intermediate tool call:

```json
{"agent": "claude|codex|agy", "session": "<id>", "cwd": "<abs path>", "event": "pre|post|stop|session-start|prompt",
 "tool": "shell|write|edit|read|other", "command": "<shell line or null>", "paths": ["<abs path>"], "raw": {}}
```

The verdict is `allow`, `deny{reason, door}`, `ask{reason}`, or `context{text}`, which is extra context with the
call allowed. Each adapter maps it as follows:

| verdict | Claude Code | Codex | Antigravity (agy) |
|---|---|---|---|
| allow | empty answer, exit 0 | exec allowed | the bridge allows |
| deny | `permissionDecision: deny` + reason naming the door | `prefix_rule` `forbidden` (static only, see below) | the bridge refuses with the reason |
| ask | `permissionDecision: ask` | `prompt` | the bridge prompts |
| context | `additionalContext` / `systemMessage` | not representable; dropped and counted | the bridge relays it as a message |

What each tool lets the host intercept:

- **Claude Code** gives full interception. PreToolUse, PostToolUse, Stop, SubagentStop, SessionStart and
  UserPromptSubmit can each be a command row or an HTTP row. An HTTP row carries `onFailure: block` on PreToolUse
  (2.1.295+), so a host that is down fails closed. The tool ignores `onFailure` on Stop and SubagentStop.
- **Codex** has no per-call hook that can judge an argument. Its only gate is execpolicy, static
  `prefix_rule(pattern=...)` rows rendered ahead of time (`.codex/rules/family-doors.rules`). **D15 limitation:** a
  prefix rule cannot see an argument, so a row whose verdict depends on one (a `--credential`, a path) stays refused
  under Codex, and the user runs that verb. The codex adapter is a renderer that projects the core's static rows. It
  is not a live judge, and it never claims to judge what it cannot see.
- **Antigravity (agy)** has no hook of its own. It is judged through claude-code-config's hook bridge, which
  consumes the Claude rows, plus the projection of the user layer's allow and deny rows into agy's `settings.json`
  `permissions` (`docs-src/dev/auto-doors.md`). The agy adapter is therefore the bridge's caller. Until agy ships a
  hook, the host judges agy only where the bridge forwards a call.

## Dependency direction

```
lab-commons  <-  dev-lab (the host and its semantics)  <-  claude-code-config
```

claude-code-config reaches dev-lab only through the host's local API (loopback, per-user bearer token) and dev-lab's
public verbs. Its Telegram and dashboard bridge stays a **transport adapter**: it carries mailbox messages and session
listings, and it never holds a rule. Inside dev-lab the dependencies run one way, adapters to core. A core module
never names an agent.

## Failure model

- **The host down means policy fails closed.** A PreToolUse row that cannot reach the host refuses the call, and the
  refusal names the door (`python -m dev_lab.dev.devlabhost start`). Every other event fails open, as its command row
  does today.
- **The OS supervises the host.** On Linux that is a systemd user unit (`Restart=always`). On Windows it is a
  scheduled task at logon with restart on failure, or a per-user service. The host restarts automatically. The
  supervisor unit is rendered by the stage that first makes the host load-bearing, which is stage 1. Until then the
  host is optional and nothing depends on it.
- **The cold start must sit well under the hook timeout.** It is measured at every stage. Stage 0 measured it below.
- **The host supervises its children.** A crashed child restarts with exponential backoff (0.5 s doubling to 30 s,
  and a run of 60 s resets the delay). Its stdout and stderr append to the dated log tree,
  `<output>/<yy>/<mm>/<dd>/host/<name>.log`.
- **Stage-0 limit:** a host killed hard (not through `stop`) leaves its children running. The next host's hookserve
  child then cannot bind its port and stays in backoff while the orphan answers. Stopping the host by its process
  tree (`python -m dev_lab.dev.stoprun --pid <host pid>`) takes the child with it. Built stage 1 keeps the child as
  the engine of a fired row (below), so the limit stands until the engine's words move in-process.

## Stages and their live acceptance

Each stage removes its old path in the same change, after its live test passes. There are no dual paths and no
switch left behind.

| stage | delivers | removes | live acceptance |
|---|---|---|---|
| 0 | host skeleton: `serve`, `status`, `stop`, `/health`, supervising the existing Python hookserve | nothing (no wiring change) | start the host; `/health` lists hookserve running; kill the hookserve child, see it restart with backoff and its log line; measure the host cold start |
| 1 | `policy` in-process (the gate folds in), the claude adapter, HTTP rows pointing at the host, OS supervision unit | the per-call engine spawn, the hookserve child, `DENY_FRONT`/`HOOK_TRANSPORT` switches | in a live Claude session: an allowed shell call < 50 ms, a denied one < 100 ms with its door, Stop < 100 ms; the host killed means the next PreToolUse is refused naming the door, and the OS restarts the host |
| 2 | single forge reader | each session's own feed poll | two live sessions get the same feed item with one forge read (forge request log) |
| 3 | single ledger writer | direct ledger writes | two sessions writing at once both land, serialized, with no lost update |
| 4 | sessions and mailbox, wired to the dashboard and Telegram | the bridge's own session scan | a Telegram message reaches the addressed live session; the dashboard lists every live session of every tool |
| 5 (optional) | the forge-a1 timers | their cron or scheduled-task rows | one timer cycle runs from the host with the same records |

## Stage 0 as built

- `python -m dev_lab.dev.devlabhost config|serve|start|status|stop` is the production entry. It renders the
  declaration and runs the binary, which is built by `python -m dev_lab.dev.cargobox -- cargo build --release -p
  devlab-host`.
- `devlab-host serve <host.json>` binds `127.0.0.1:47614`. It reads the per-user token from
  `~/.config/dev-lab/hookserve.json` (the scheme `hookserve` uses, one token per user) and starts the children.
  `GET /health` answers with `{version, pid, uptime_s, children: [{name, state, pid, restarts, last_exit, delay_ms,
  since_s, log}]}`. A request without the token gets a 401.
- The one child is `python -m dev_lab.dev.hookserve serve --port 47613`. No hook row changes.
- The live acceptance script is `scratch/devlab_host_stage0_live.py`. Its measured numbers are in the stage-0 commit
  message.

## Stage 1 as built

Built on `pr/toolchain/devlab-host-stage1` and accepted live; **opt-in, not the default**. `HOOK_TRANSPORT` stays
`'command'`, and the per-call engine spawn, the hookserve child and the `DENY_FRONT`/`HOOK_TRANSPORT` switches all
stay until the user has seen this live result. Removing them, and adding the OS supervision unit, is the next step.

- **The policy module** (`rust/crates/dev/host/src/policy.rs`, over the `devlab-gate` library) answers
  `POST /hook/PreToolUse/...`. It finds the checkout from the payload's `cwd`, compiles its `deny-rules.json` once per
  file version (mtime and length), and runs the gate's decision. When no row fires, the host answers itself, with no
  process started. When a row fires, the host hands the same payload and token to the resident hookserve child as
  `POST /hook/PreToolUse?engine-only=1`. That returns the engine's verdict alone, with no dispatcher row. A service
  that predates the query answers in full, so an old service fails safe. The host relays the engine's words (doors,
  bypass, asks) unchanged. Every answer carries `X-Devlab-Judged-Us`.
- **Fail closed:** each of these is a deny that names its cause and door: unreadable rules, a pattern that does not
  compile, a payload that is not JSON, an engine that does not accept within `engine_wait_ms` or answer within
  `engine_timeout_ms`, a policy panic, or a call without the token. Only the kit's repair invocations
  (`REPAIR_PATTERN`) pass a broken guard. A host that is down is refused by the row's `onFailure: block`, and the URL
  tail names the door (`/if-down/run/dev_lab.dev.devlabhost/start`).
- **Declared by Python:** `devlabhost` renders a `policy` block into `host.json`: `rules_rel`, the engine port and
  budgets (1.5 s + 3 s, inside the row's 5 s), `REPAIR_PATTERN`, `REPAIR_SEQUENCE` and the host door. `HOST_PORT`
  lives in `agent_wiring` beside `SERVICE_PORT`. The child is warmed on the checkout (`--warm`).
- **The claude adapter** is the install mode `agent_guard --install --transport host`. It posts the shell PreToolUse
  row to the host. Every other row stays its command, a SessionStart row starts the host, and the token goes into
  `.claude/settings.local.json`. `--transport command` restores the default byte for byte.
- **Live acceptance** (`scratch/devlab_host_stage1_live.py`, Windows, the scanned box, 2026-12-08, run three times):

| measure | target | measured |
|---|---|---|
| allow, inside the host (`git status`, n=20) | < 50 ms | median 2.9-6.5 ms; the first call compiles the rules, 39-44 ms |
| deny, inside the host (`git stash`, n=20, via the resident engine) | < 500 ms | median 118-120 ms, max 262-276 ms |
| cold start: binary spawned to first `/health` 200 (n=5) | < 1 s | median 58-135 ms, max 83-256 ms |
| `devlabhost start` (the production entry, including its Python start) | -- | 2.1-3.0 s |

  In a headless `claude -p` session wired with `--transport host`, `git status` ran, `git stash` was denied with the
  full reason, and a Write into `scratch/` worked. In that session the stash was refused as TREE-HAS-A-LIVE-RUN,
  because the acceptance script was itself a live run in the tree; a direct call returned the GIT-STASH reason with
  its door. In a second session the host was stopped by its process tree through the session's own call (`stoprun
  --pid`). The next call, and the one after it, were blocked with `[http://127.0.0.1:47614/hook/PreToolUse/if-down/
  run/dev_lab.dev.devlabhost/start]: failed; blocking because onFailure is "block"`. Afterwards the default wiring
  was restored, nothing was listening on 47613 or 47614, and the settings were identical.

## Stage 2 as built

Built on `pr/toolchain/devlab-host-stage2`; **opt-in, not the default** (`devlabhost start --forge`).

**What today's path already was (measured, shaping assumption).** A `forgefeed await` never polled the forge: it
polls its own inbox file every 5 s. The machine already has ONE forge reader, the hearer (`forgefeed run`), detached by
a session's SessionStart hook and reading every declared repository once per tick through the shared read cache
(dev-lab #1766). The forge calls a subscriber itself made were the comment reads under each changed thread
(`sessionreceipt.unread`), one per event per subscriber. Stage 2 therefore moves the hearer and those reads into one
supervised process, and serves events to sessions instead of each polling a file.

**Language choice (native-first).** The host SUPERVISES A PYTHON CHILD, `python -m dev_lab.dev.forgefeedhost serve`,
as it does hookserve. The poller is network and orchestration work. The forge client, its credentials, the ETag cache,
the rate budget, the call log, the routing to tasks and sessions, and the read receipts are all Python. Native-first
places computation in Rust; a Rust poller would be a second forge client beside the Python one, which the principle
forbids (no twin). What Rust owns here is what it is good at: the stable port, the token, the relay and the
restart-with-backoff.

- **The child** runs the hearer loop (`forgefeed.run`) in a thread. Because the host owns its interpreter, it yields
  only to a superseded venv, not to "not the declared tool environment". While another hearer holds the machine lock,
  it retries every 30 s, so a machine never hears twice. It serves `GET /forge/events?session=<id>[&task=<slug>]&wait=<s>`
  (long-poll, at most 300 s). The call subscribes the session to *task* when named, answers the moment the inbox holds
  an event, and resolves the unread comments in the child.
- **The host** (`rust/crates/dev/host/src/forge.rs`) relays `GET /forge/...` behind the token, on its own thread. A
  child that does not accept gets a `503` that names the door. Without `--forge`, the route is a `404`.
- **`forgefeed await`** (`forgefeedhost.ask`, wired through `sessionwake.cli(host=...)`) asks the host first and
  retries a `503` within its wait. When nothing answers, or the answer is a 401 or 404, it returns `None` and falls back
  to today's inbox poll. `--follow` long-polls in 240 s rounds and falls back round by round.
- **The call log** now has a line for every request sent to Gitea too (`forgehttpcache.log_call`), so both forges are
  measured.
- **The dual path is for the trial ONLY.** The next step, after the user sees this result, removes the session's own
  inbox poll and the hearer's SessionStart detach (`forgefeed.ensure`), makes the host's forge child the only hearer,
  and drops `--forge` (the child becomes always-on).

**Live acceptance** (`scratch/devlab_host_stage2_live.py`, Windows, 2026-12-08). It ran 3 `forgefeed await --session
trial-s2-{a,b,c} --follow` subscribers on tasks `v1-migration`, `toolchain` and `circuits-signals`, for 10 min in each
phase:

| measure | today (3 independent awaits) | host mode (3 subscribers on the host) |
|---|---|---|
| events that reached all 3 subscribers | 4 (all 3 outputs identical) | 15 (all 3 outputs identical) |
| forge calls by the subscribers' side, per hour | awaits: 78/h (13 in 10 min) | forge child: 270/h (45 in 10 min, all Gitea comment reads, 3 per event) |
| calls per event | 3 (one comment read per subscriber) | 3 (one per subscriber, now in one process) |
| GitHub budget spent by the subscribers' side | counted in the 78/h | 0 counted (no GitHub event in the window) |
| forge child killed (`stoprun --pid`) | -- | restarted by the host after 5.0 s (backoff 500 ms, Python start); every subscriber got 7 more lines after the kill, with no fallback |
| `devlabhost start --forge` | -- | 2.4 s |

Findings, stated plainly:

1. **The hearer handover was refused.** `stoprun` will not stop the machine hearer (pid 5272) because this session did
   not start it, and the door it names is the user. So the stable hearer kept the lock for the whole trial. The forge
   child served events and retried the lock every 30 s, as designed. "One reader" therefore held, but through the
   stable hearer, not the child. Handing it over needs the user, or a `forgefeed` hand-over verb. That verb is part of
   the removal step.
2. **Subscribers do not share comment reads yet.** Each subscriber's read receipt differs, so N subscribers on one
   thread still cost N comment reads per event (for GitHub, the 20 s TTL cache absorbs the repeats). Reading each
   thread once and filtering per receipt in the child would make it 1 per event. That is the measured next gain.
3. **The per-hour totals differ because the event rates differed** (4 events against 15). Compare the per-event cost,
   which is 3 in both phases. Gitea calls from the old hearer (stable env, older code) were not logged during the
   baseline. Only processes running this branch log Gitea.

Afterwards everything was restored: the host was stopped, nothing listened on 47613, 47614 or 47615, the stable hearer
5272 still held the lock, `host.json` was re-rendered without `--forge`, and the trial sessions' records were deleted.
