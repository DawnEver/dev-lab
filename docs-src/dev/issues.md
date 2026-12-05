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
request_max_age = "14 d"     # retired by D525: every `forge:request` issue is drained (below); still read
work_max_idle = "14 d"       # close a WORK issue not updated for longer than this
```

- A REQUEST issue (`forge:request`) is drained: a request is now its PR head's `request/<producer>` status (D525), so
  each open one is closed once, its comment naming the migration.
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

## Closing by cause (PROPOSED)

Age (above) is the backstop. A family forge that opens hundreds of issues a day needs each artifact to close
when its CAUSE is settled, not 14 days later. The user's ruling is that nothing is capped or refused at the open:
the defect is the missing cleanup. These rules join `forge tidy` on the same tick, the same one listing, the same
one summary comment, and `--dry-run`. Each close comments its cause on the issue, and a closed issue reopens to
undo. A rule that closes another seat's item is listed by `forge tidy --dry-run` for one review round before it is
switched on (`[tool.dev_lab.forge.issue_hygiene]` keys, default off until ratified).

| # | closes | when | cites |
|---|---|---|---|
| 1 | a request (`forge:request`) | retired by D525: a request is a status on its PR head, and every request issue is drained | `migrated D525` |
| 2 | a `decision`/`question` issue | a task-ledger decision `D<n>` cites `#N` | the `D<n>` and its task |
| 3 | any issue | a commit carrying `Fixes #N` / `Closes #N` reaches the INTEGRATION branch (today: only the default branch) | the commit and its PR |
| 4 | a PR | its head is already in its base (`forge pr close-landed`, now run on the tick) | the base commit holding it |
| 5 | a PR | another PR carries its content (`forge pr close-superseded N --by M`) and fold evidence holds: every commit of `N` is reachable from `M`'s head, or a patch-id match | `M` and the evidence |
| 6 | a duplicate `wall` issue | a newer one with the same signature (check id plus message, values stripped); the newer one becomes a +1 comment on the oldest | the surviving issue |

### Ownership follows the ledger (PROPOSED)

Each open PR and issue maps to the task owning the module it touches (the ledger's `modules:`, D505), and so to
that task's seat. When the authoring session shows no activity for `orphan_after` (default 6 h), the item joins the
seat's queue: `task next` surfaces it first, and the seat syncs it, answers its comments and lands or closes it. A
PR touching modules of several tasks goes to the task owning most of its changed lines.

### A digest per seat (PROPOSED)

The feed renders, per seat, ONE digest upserted in place on the seat's task issue: new comments on its items, its
open questions (`Q<n>`, #1521), its reds, and its orphaned items. A seat reads one page per tick instead of every
raw comment, so an order addressed to a seat reaches it.

## Labels the machinery reads

| label | read by | effect |
|---|---|---|
| `priority:user` | the scheduler | adds the declared boost to a PR or issue |
| `priority:<n>` | the scheduler | adds `n` |
| `forge:request` | `forge tidy` | drained: a request is a `request/<producer>` status on its PR head (D525), never an issue |
| `keep` | the artifact store | pins its sha's artifacts past retention ([artifacts](artifacts.md)) |

No other label carries state.
