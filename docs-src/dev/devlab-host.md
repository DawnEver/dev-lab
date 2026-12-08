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
  child then cannot bind its port and stays in backoff while the orphan answers. Stage 1 takes the service into the
  host's own process, which removes the child.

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
