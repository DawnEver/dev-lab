# One branch per session

The integration branch is the only long-lived branch declared in `pyproject.toml`; each open task keeps ONE
branch, `pr/<task>/integration`, that every seat on the task commits to and that lands as one PR (`ONE-BRANCH-PER-SESSION`, `PUSHED-HEAD-CARRIES-ITS-TASK`). Every other branch is merged and then deleted (`MERGE-OR-DELETE`): there is no
third state, and a parked tag or renamed branch is the same debt. Run `python -m dev_lab.dev.branchset` to see
what to merge and what to delete, and `--apply` to delete the merged local ones.

## The declaration

```toml
[tool.dev_lab.branchset]
trunk = 'main'                 # required
sessions = ['integrate/main']  # one per session or lane owner; [] when there are none
ephemeral = ['pr/*']           # default []: glob namespaces of short-lived PR heads, pushable with no row
prune_merged = true            # default false: the prune role's executor deletes merged idle origin branches
max_idle = "24 h"              # default "24 h": idle time before a branch is pruned (merged) or STALE (unmerged)
max_ahead = 10                 # default unjudged: unlanded commits a branch may hold
untouched_tasks = []           # tasks whose branches no sweep deletes and no policy judges, landed or not
```

`grace_hours` is retired: renamed `max_idle`, refused by name; so is `max_idle_hours` (a value carries its unit), refused with its replacement line.

Read by `dev_lab.dev.branchset.declared_branchset(root)`; a missing or malformed table, or an unknown key,
raises `BranchSetNotDeclared`. Adding a long-lived branch is a reviewed edit of `sessions`.

A branch in an `ephemeral` namespace is the head of ONE pull request: the push hook and the census accept it
without a row, and the forge deletes it once it is MERGED, no open PR has it as head and it has sat idle
`max_idle` (`branchprune`'s `ephemeral-done` rule, no `prune_merged` needed). A forge merge deletes it at once.
An UNMERGED one is never deleted by the survey: it is listed and alarmed with its two doors -- MERGE it
through a PR, or show the user what dropping it discards and, only on their words, `branchprune discard <branch> --approved "<their words>"`; else leave it -- never `git merge -s ours`, which keeps the commits as ancestors and loses their content.
Registering a branch in `sessions` to get it pushed is never the remedy; push it under `pr/` instead.

## The branch policy

The `prune` role's executor (`dev_lab.dev.roles`: an hpc tick, or the forge feed of the host it is bound to,
`[roles.<forge>] prune = { host = "<name>" }`) observes every unlanded origin branch (`dev_lab.dev.branchpolicy`):

| row | when | doors |
|---|---|---|
| `over-ahead` | the branch holds more than `max_ahead` commits integration lacks | land it now, and record why it ran past the limit (no test producer, nobody integrating, lane withheld finished work) -- never split it |
| `stale` | idle `max_idle` since its last push or PR activity (`branchactivity`; UNKNOWN when the forge records neither, and then no row) | land it through a PR, or retire it |

Each row is an `integration` ALARM on the host card and the session feed, never an issue (issues neither record events nor fan out), keyed `<kind> <branch>` -- no sha, so a moved branch repeats as the same
alarm; a cleared row simply stops being raised, since nothing is stored. Retiring is the user's call: the row lists what
dropping the branch discards; show the user what dropping it discards and, only on their words, `branchprune discard <branch> --approved "<their words>"`; else leave it -- never `git merge -s ours`, which keeps the commits as ancestors and loses their content. A LANDED branch -- an ancestor whose landing merge kept its content
(`deletejudge.landed`) -- is never a row; the prune owns it, and
re-checks at DELETE time, after a fresh fetch, that integration or the trunk still holds the judged sha.

## The census and the candidates

Every read is of local refs, so `git fetch --prune` first: the remote is the authority.

| call | answers |
|---|---|
| `branchcensus.census(root, branchset)` | `undeclared_origin` (debt), `local_debt`, `unpushed` (undeclared, holding commits no origin ref has) |
| `merge_candidates(root, branchset)` | every undeclared branch and parked tag, `deletable` when its tip is in the trunk's authority or a session branch; anything else is merged first |
| `python -m dev_lab.dev.branchset [--root R]` | prints the candidates as `delete` / `merge` rows; deletes nothing |
| `python -m dev_lab.dev.branchset --apply` | deletes merged LOCAL branches and tags, re-checking ancestry at the moment of deletion; lists landed origin ones with the `branchprune delete` door |

- **Merged means merged into the REMOTE authority.** A local `main` that is ahead and unpushed answers "merged"
  about work whose only published copy is the branch you are about to delete.
- The question is whether the CHANGE is there, so the instrument is `git cherry` against the remote, which sees
  through cherry-picks and rebases; the ancestor test does not.
- An origin branch is never deleted BY HAND: the door prints `python -m dev_lab.dev.branchprune delete <b>`
  (LOSSLESS-DELETE) on each landed one; the forge's automatic prune, below, is the other deleter.

## The assertion consumers run

`dev_lab.dev.famtests.branchset.assert_the_pr_flow_is_declared(root=)` judges the DECLARATION only: the repo
declares `pr_merges_since`, the `pr/*` ephemeral namespace and its integration branch in `sessions`. No test
reads origin's refs or a host's local branches: such a test judges the environment, not the code under test,
and reds every unrelated PR.

## Judged at push, and again on the forge

ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES: the base pre-push row `session-branch` (`dev_lab.dev.sessionbranch`)
refuses a push that creates or updates `refs/heads/X` unless `BranchSet.admits(X)` -- the trunk, a `sessions`
branch, or a branch in an `ephemeral` namespace -- by the set the PUSHED tip declares. The refusal names `X`,
the declared branches, the ephemeral globs and the remedy: publish the work on its task's `pr/<task>/integration`, or keep
the branch local. PUSHED-HEAD-CARRIES-ITS-TASK, in the same row: an agent session's head in the task namespace
(`[tool.dev_lab.branchset] task_heads`, default `pr/<task>/integration`; `''` judges none) is its task's ONE
integration branch, `pr/<task>/integration` (or `-<n>` after a closed PR), of a task open in the machine's one task
ledger (`dev_lab.dev.taskledger`; the branch IS the task). User ruling D103: a `pr/<task>/<feature>`, a flat
`pr/<feature>`, a bare `pr/<task>`, a `pr/<number>` and a `train/*` head are refused citing D103 with the door that
merges it into `pr/<task>/integration` and pushes that; a head naming a task the ledger does not hold open is
refused naming the door. A human push and the forge's own status are not judged; `pr/*` admits the head (fnmatch's `*` crosses `/`), and a task never publishes a bare
`pr/<task>`, which git cannot hold beside `pr/<task>/integration`. Agent fan-out (`lane/` `feat/` `fix/`) is local by construction. Deletions are judged by
SESSION-HISTORY-ONLY-GROWS alone, and tags are not branches, so an existing undeclared origin branch takes no new
push and is deleted by a human. The machine pushers all land: relock (`pr/relock`), forge autosync (`pr/*`
heads only), and the declared trunk and integration branch.

Unfinished work of a task lives on origin too: its local side branch `pr/<task>/<name>` is kept there as
`refs/lanes/<task>/<name>`, which is no branch -- no pull request, no round, nothing in the branch list. Another
clone reads it with `git fetch origin refs/lanes/<task>/<name>`.

One side branch a task may be pushed by hand as a branch, `pr/<task>/<topic>` (`dev_lab.dev.sidebranch`): named for its
topic (no number, no batch, no stage), one at a time, for 48 hours, proposed by no pull request. The push hook refuses
the rest with the door that folds it. The sweep deletes a side branch, and a lane, once `pr/<task>/integration` holds
its every commit.
The machine pushes every commit on `pr/<task>/...` by itself (`dev_lab.dev.pushnow`, `EVERY-COMMIT-IS-PUSHED`);
`python -m dev_lab.dev.pushnow list` names every local branch whose commits no remote holds. Once a side branch has
joined `pr/<task>/integration` and landed, `branchprune` deletes it; one left idle is alarmed with its age.

The forge judges the same set after the push: every open PR head into integration carries a `branchset` status
(`dev_lab.dev.forgeheadgate`), `failure` when its branch is not admitted by the set its own commit declares, and
the pruner below alarms or deletes an undeclared origin branch.

## Pruning origin

Finished branches still pile up on origin, so the `prune` role's executor prunes them (`dev_lab.dev.branchprune`),
after its `git fetch --prune`; a deletion is pinned to the judged sha, so a raced second delete is a no-op. Undeclared branches whose tip has been idle for at least `max_idle` are judged:

| origin branch | rule | what happens |
|---|---|---|
| declared (`trunk`, `sessions`, the integration branch) | none | never touched |
| idle less than `max_idle` | none | never touched |
| head of an open pull request | none | never touched |
| tip is an ancestor of `origin/<integration>` or `origin/<trunk>` | `merged-idle` | DELETED through the forge API when `prune_merged = true`; otherwise listed as `deletable` |
| anything else | `unmerged-stale` | ALARMED (`stale-branch`) with its age, never deleted |

- **Remote deletion is a human decision, expressed as data.** `prune_merged` defaults to `false`. Until a repo
  opts in, `forge integration` and `forge queue` print each merged branch as `deletable`, and nothing is deleted.
  An agent never deletes a remote ref by a raw push (`PUSH-REMOTE-DELETE`); it deletes one through LOSSLESS-DELETE,
  `python -m dev_lab.dev.branchprune delete <branch>...`, which refuses unless every commit lives elsewhere
  or, by content, every non-generated file its own commits wrote is identical on integration (fails closed).
  The deny row reads text only; the guarantee is the base pre-push row `lossless-delete` (`dev_lab.dev.pushdelete`),
  which judges EVERY branch a push deletes, however spelled, with that same judgment -- the door's push included.
- **Each deletion is pinned to the sha the survey judged.** The live tip is read from the forge first. A branch
  that moved is kept, because its new tip is somebody's new work.
- **Each deletion is logged** as one line, `{"event": "lab_commons.forge.prune", "ref", "sha", "rule"}`. The
  tick then raises one `pruned` alarm naming every deleted branch and its sha, so a deletion can be undone by
  pushing that sha back.
- **Idle means the tip's committer date.** A branch nobody has committed to for `max_idle` is idle, whenever
  it was pushed.

### Landed pull requests close

An open PR holds its head branch against every delete, so a PR whose head reached its base some other way (a
break-glass or containment merge) would hold it forever. Each `forge serve` tick, before the prune, closes every
OPEN PR whose head sha is an ancestor of `origin/<base>` (`merge-base --is-ancestor`, the only criterion): one
comment `landed: head <sha12> is on <base> (merged by <sha12>)`, close. The head branch is NOT deleted here:
remote ref deletion is a human decision expressed as data (`prune_merged`), and the prune that follows on the
same tick is the one deleter. A PR not contained is never touched; a closed PR is not listed again. Each close is one
`{"event": "lab_commons.forge.pr-close-landed", "pr", "head", "sha", "base", "merged_by"}` line. A person or
agent runs the same: `python -m dev_lab.dev.forge pr close-landed [<n>...]` (no number: every open PR),
which refuses a named PR whose head is not contained (`dev_lab.dev.prlanded`).

### Mirrors

There are none. Each repository has ONE home: the toolchain (dev-lab, ai-lab, numerics-lab) on GitHub, the
product repositories on gitea. The gitea copies of the toolchain repositories are archived and frozen by design: a push mirror between two homes would overwrite one with the other, so a deletion on one forge
is final there and carried nowhere. Never read a toolchain head from a gitea remote; it is a frozen copy.
