# Issues

An issue records intent: what should change and why. Its state (todo, in progress, ready, done) is derived from
origin's refs and the forge's parts, never kept by hand. Reference it from commits (`Refs #N`, `Closes #N`),
claim it with `forge issue claim N`, and use labels only for what the scheduler and the store read. Write
issues only through `python -m dev_lab.dev.forge issue ...` ([the forge](forge.md#issues-and-pull-requests-the-door)).

## Linking a branch to an issue

- **`feat/<slug>` covers many issues, by commit**: each commit that works on one says `Refs #N` in its body.
- **`fix/<N>-<slug>` is one issue, by name.**
- **`Closes #N` goes on the commit that lands the change**; the forge closes the issue when that commit
  reaches the default branch.
- The reference lives in the body, never in the conventional-commit subject. A malformed reference (`Refs#12`,
  `closes 12`, `#12abc`) is warned about by the `issue-ref` commit-msg hook (`dev_lab.dev.issueref`), never
  refused.

## Claims

- A claim is a comment `claim <branch>`, written by `python -m dev_lab.dev.forge issue claim N [--branch B]`.
  Its provenance line `[<machine> · <agent> · <branch>]` says who claimed it, since every agent on a box shares
  one forge account.
- A later claim by the same claimant replaces its earlier one. Two claims naming different branches are a
  CONFLICT, reported and decided by the human.
- `@<user>` in a comment is a hint for a human, never a trigger for an agent.

## The derived state

`python -m dev_lab.dev.forge issue status N [--json]` computes it every time:

| state | derived from |
|---|---|
| `done` | the issue is closed, or a `Closes #N` (`Fixes`, `Resolves`) commit is on the default branch |
| `ready` | a branch referencing it has a tip whose `tests/<part>` parts stand PASS |
| `in-progress` | an origin branch carries a commit referencing `#N` not yet on the default branch, or is named `fix/<N>-...` |
| `todo` | open, and nothing on origin references it |

- It reads local remote-tracking refs, so run `git fetch --prune origin` first; each branch's tip is printed, so
  a stale answer is visible. It also lists every current claim and flags a conflict.

## Reds are area issues

- `python -m dev_lab.dev.forge route <run-record>` groups a record's reds by AREA and keeps each area in one
  open issue titled `area:<name>`. The repo declares its areas once, in `pyproject.toml`:

  ```toml
  [tool.dev_lab.areas]
  default = "triage"                       # where a red no glob claims goes
  jmag = ["src/pkg/adapters/jmag/**", "tests/**/jmag/**"]
  ```

- A row `- [ ] `<id>` (<part>) <outcome>` means: the latest record of the part that NOW selects `<id>`
  reported it red. Routing a record of part P replaces P's rows with its reds, and drops every other row
  whose part the record says no longer selects that id -- a retired part name, an id moved to another
  part, an id no longer collected. A green id has no row; nothing is ever ticked.
- An INCONCLUSIVE record is routed too: its reported reds are rows, and the ids it never reported are one
  `<part>: never reported` row per area. A record covering no test routes nothing.
- Every open `area:*` issue is re-rendered on each record. Routing never closes one: with no `- [ ]` left,
  `forge tidy` (`green_areas`) closes it ([issues never rot](#issues-never-rot)).
- Routing the same record twice writes nothing. This list replaces every hand-kept list of open reds.

## Issues never rot

`forge serve` runs `forge tidy` on every host, every tick, for every repo it serves (user ruling 2026-10-15;
`python -m dev_lab.dev.forge tidy --dry-run` shows the plan). Every rule is ON; a repo only tunes it in
`[tool.dev_lab.forge.issue_hygiene]` -- these are the defaults:

```toml
[tool.dev_lab.forge.issue_hygiene]
host_duplicates = true       # DELETE every machine-made `forge hosts` issue but the oldest (the one home)
green_areas = true           # close an `area:*` issue with no `- [ ]` row
request_max_age = "14 d"     # close a `forge:request` issue older than this
work_max_idle = "14 d"       # close a WORK issue not updated for longer than this
```

- A WORK issue is one no machinery keeps: not the hosts issue, not `area:*`, not a request, and with no hidden marker in
  its body. Alarms (`integration`, `starved`, ...) are never issues: they ride the host card (`forge queue`). A comment, a claim or an edit counts as an update.
- A comment carrying a hidden `<!-- lab-commons:<kind>... -->` marker whose kind is no `forgepulls.Marker`
  member is DELETED, always: its writer is retired and nothing else will touch it. The writers take their
  kind from that enum, so the set of live kinds is the writers' own.
- An integration row (a READY lane, a PROMOTE-able tip, a BLOCKED red) is an alarm on the host card, never an
  issue; `python -m dev_lab.dev.issuekind retire-notices [--apply]` closes the issues older kits wrote, and the
  open requests a host already settled.
- Everything is said in ONE summary comment on the hosts issue; a closed issue reopens to undo.
- lab-commons declares no table: it runs on the defaults. A downstream repo declares the table only to tune
  a value; the keys are refused by name when unknown.

## An issue gets an answer

`dev_lab.dev.issuesla`, declared once per repo (every key optional; the defaults shown):

```toml
[tool.dev_lab.issues]
routes = { wall = "toolchain", question = "integrator" }   # label -> the role (task slug) that answers it
sla = "2 h"           # unanswered this long: the owner is named again, once
user_after = "24 h"   # unanswered this long: labeled owner:integrator for the user, once
```

- **Routed on open.** The hearer delivers a routed issue to the sessions subscribed to `task:<role>`
  ([forgefeed](forgefeed.md)); an `owner: <role>` body line (an audit) wins over a label.
- **Listed.** `python -m dev_lab.dev.forge issue unanswered [--older 30m] [--label wall,question] [--json]`: open
  issues no comment answers but the filer's (login and provenance stamp), oldest first, with age and owner.
- **Escalated** by the repo's poller each serve tick: past `sla` one comment names the owner (its change wakes the
  owner's sessions); past `user_after` the label `owner:integrator` and one comment. Hidden markers make each step
  once; each issue past its SLA is an `integration` alarm on the host card (`forge queue`).

## Labels the machinery reads

| label | read by | effect |
|---|---|---|
| `priority:user` | the scheduler | adds the declared boost to a PR or issue |
| `priority:<n>` | the scheduler | adds `n` |
| `forge:request` | the scheduler | makes the issue a queued request (`producer = "<declared name>"` and `sha = "<40-hex>"` in its body) |
| `request:done` | serve | a request whose producer exited 0; the host closes it as it labels it |
| `wall`, `question` (declared routes) | the hearer, `issuesla` | routes the issue to its answering role |
| `keep` | the artifact store | pins its sha's artifacts past retention ([artifacts](artifacts.md)) |

No other label carries state.
