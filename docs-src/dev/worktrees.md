# Worktrees stay inside

Every checkout of a repository (a linked worktree, a moved one, a clone made for it) lives at
`<toplevel>/.claude/worktrees/<name>` (`WORKTREES-STAY-INSIDE`). Create one with
`git worktree add --detach .claude/worktrees/<name> <sha>` from the repo root. A tree outside its repository is
outside every scan, ignore rule and search the repository runs, and outside where the next agent looks.

## One fact, three mechanisms

The location is spelled once: `dev_lab.dev.worktreeplace.WORKTREES_REL`.

| mechanism | where | what it refuses |
|---|---|---|
| PREVENT | deny row `WORKTREES-STAY-INSIDE` in `dev_lab.dev._deny_rows`, rendered into every repo's `.claude/hooks/deny-rules.json` | `git [-C <dir>] worktree add` / `worktree move` / `git clone` whose target is not `.../.claude/worktrees/<name>`; any `..`; a clone with no explicit target. Admitted (`admits: family-sibling-clone`, judged on the filesystem by `deny-commands.cjs`): ONE clone of a family repo into the siblings root |
| DETECT | `dev_lab.dev.famtests.worktreeplace.assert_every_worktree_stays_inside(root=...)` | any `git worktree list --porcelain` entry (main checkout excepted) not inside `<main>/.claude/worktrees/`; the red names the `git worktree move` that fixes it |
| IGNORE | the family `.gitignore` base's Claude section: `**/.claude/**` with only the shared directories re-included | a worktree showing up as untracked content of its own repository |

- The NAME is its own rule, `WORKTREE-NAMES-ITS-TASK`: `<name>` says what the tree does under
  its task, never a hash (`dev_lab.dev.worktreename`). The deny row of that ID refuses `worktree add|move` to a
  hash-like name; `assert_every_worktree_names_its_task(root=...)` detects one made any other way.
- A tree never NESTS (`WORKTREES-DO-NOT-NEST`): an agent spawned with worktree isolation already has its tree and
  adds no second one. `assert_no_worktree_nests(root=...)` reads git's list and names a tree lying inside another
  linked tree with the move that puts it in the home.
- A deny pattern reads text: it cannot tell whether a `.claude` in the target belongs to this repository. The
  detector reads git's own list, so the two halves are not duplicates.

## Adopting it in a repo

1. Upgrade `lab-commons` and re-render `.claude/hooks/deny-rules.json` (`dev_lab.dev.hook_adoption.render`).
2. Add one test:

   ```python
   from pathlib import Path
   from dev_lab.dev.famtests.worktreeplace import assert_every_worktree_stays_inside


   def test_every_worktree_stays_inside() -> None:
       assert_every_worktree_stays_inside(root=Path(__file__).resolve().parents[N])
   ```

3. Re-render `.gitignore` from the family base ([project files](project-files.md)).
4. Move any misplaced tree with the command the red names.

## Reclaiming a finished tree

A worktree is a lease on a branch for one task. It ends when the branch's content is landed (on the trunk or a
declared session) and it holds nothing unlanded: no TRACKED change and no untracked, not-ignored file (a worktree's work is MERGED or the tree CLEANED, never parked aside). What git IGNORES -- `.venv`,
caches, builds -- is regenerable and goes with the tree. A tree holding unlanded work is kept and listed with its
doors: commit it on its branch and land it through a PR, or the user discards it with
`python -m dev_lab.dev.branchset --discard <branch> --approved "<the user words>"`. Its run output goes WITH it (NO-BACKUP-COPIES): `output/` holds regenerable logs and cache, results of record live in the run store, so nothing is moved into the main checkout. Each run ends with a summary line counting every kept tree by reason. An orphan directory under the worktree
home is judged the same way. What blocks reclaim: a tracked change (staged or not), an untracked not-ignored file, commits not landed (`git cherry`), a
live process, a `git worktree lock`. `dev_lab.dev.reclaim.reclaimable` is the
one decision; `python -m dev_lab.dev.worktrees --prune` and `python -m dev_lab.dev.branchset --apply` act on it,
and the session debris hook runs the former; a session start, and every merge (`githooks/base.toml`
`post-merge`, `reclaimrun --background`), detach a background run of the latter, so a finished tree no
longer pins its branch forever. `--prune` removes at most `--limit N` trees per run (default
`reclaimrun.BATCH`, `0` for no bound) and ends with a `next` line naming the run that takes the deferred rest:
each removal deletes a tree's `.venv` (~12.8k files, ~12 s measured 2026-11-17), so an unbounded prune over ~90
trees outran an agent's 50-minute shell. The exact
criteria are in [auto mode runs the doors](auto-doors.md).

A file whose one copy lies in a tree keeps that tree. A repository that has such files (an imported original a lock
names and nobody has sent) declares the command that lists them, `[tool.dev_lab.worktrees] sole_holding = { ask = [...],
names = "..." }`: `--remove` and the sweep run it in the tree, and keep the tree while a line of its answer carries
*names* or while it does not answer. The line shown carries the file's own door (`dev_lab.dev.soleholding`).

The machine reclaims ON A CLOCK too: every `Stop` of every family session
(`dev_lab.dev.machinehooks`) detaches `python -m dev_lab.dev.machinereclaim`, at most once per 6 h unless a
volume is under its `[storage]` floor. One pass walks every `[repos]` checkout -- merged, clean, idle lanes lose their
`.venvs` first, then `venvprune`, then the reclaim and landed-branch delete above -- stops at its time budget or once
free space holds the floor plus 20 GiB, never touches unlanded work, a live tree or origin, and ends with one census
line (freed, held and why, why it stopped) in `output/logs/<yy>/<mm>/<dd>/reclaim-machine/` of the dev-lab checkout.


## A lane tree, wired

`git worktree add` alone leaves a tree with no hook stages of its own (under `extensions.worktreeConfig`), and
every commit, merge or push from it is refused by HOOKS-ARE-WIRED ([refusals](refusals.md#hooks-are-wired)). The
door makes the tree, bootstraps its venv and installs its hooks in one act:

```text
<venv python> -m dev_lab.dev.worktrees --add <name> <branch> <base>   # e.g. fam-14 pr/<task>/fam-14 origin/integrate/main
```

A tree it made but could not bootstrap or wire is reported `FAILED`, naming the two commands that finish it.
`--scratch` below wires its tree too.


## A throwaway comparison tree

A tree made only to compare against (a base sha to diff tests on) is never landed, so reclaim would keep it as
`not landed` forever. Declare it disposable when you make it, and remove it yourself when done:

```text
<venv python> -m dev_lab.dev.worktrees --scratch <name> <sha>   # detached at <home>/<name>, declared disposable
<venv python> -m dev_lab.dev.worktrees --discard <name>         # removes it now, submodule checkouts included
```

The declaration is a file in the tree's own git admin directory (`dev_lab.dev.reclaim.DISPOSABLE`, holding the
sha it was made at), so it goes with git's registration. Disposable means its untracked and ignored content is
scratch and it waits for no landing; `--prune` and `branchset --apply` also take it once quiet. `--discard`
still refuses an undeclared tree, a main checkout, a lock, a tracked change, a HEAD no ref holds, a live process
(the asker's own included) and run outputs inside it.

## Removing one named tree

`python -m dev_lab.dev.worktrees --remove <name>` (`dev_lab.dev._worktree_remove.remove`) is the one door for a named
tree on a branch or detached -- never the raw git removal, which `RECURSIVE-DELETE` refuses. It refuses a tree
holding unlanded work (a tracked change or an untracked, not-ignored file, named with its doors), a detached
commit no ref contains, a holding process, a live session and the main checkout; otherwise it removes it, its
run outputs with it. With `--approved "<the user words>"` it discards the unlanded work too (the door for a
DETACHED tree, which has no branch for `branchset --discard`); a process and an unheld commit still
refuse. A live session is a HEAD moved within the hour, never an index a read refreshed. A branch the tree held
stays for `branchset --apply`. The flag that saved a tree's work aside is retired and refused by name.
A submodule the tree never checked out (its directory absent or empty, its gitlink unchanged in HEAD and the
index: `git status` shows ` D <path>`) holds nothing of the tree's own, so it never keeps a tree (`dev_lab.dev.checkout.never_checked_out`); a submodule checked out at ANOTHER commit still names its checkout door.
