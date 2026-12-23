# Auto mode runs the doors

In Claude Code, Codex and Antigravity auto mode, the family's checked doors run without a prompt or a classifier refusal
(`AUTO-MODE-RUNS-THE-DOORS`). Use the door instead of the raw verb: each re-checks its precondition at the
moment it acts. The forge PR lifecycle is a door the agent runs itself, never hands to the user
(`FORGE-DOORS-ARE-CONSENT`). Local cleanup is a door; an origin branch is deleted only through LOSSLESS-DELETE (`branchprune delete`), and
a subagent never pushes.

## The doors

| door | does |
|---|---|
| `python -m dev_lab.dev.branchset --apply` | Reclaims every reclaimable worktree FIRST (`dev_lab.dev.reclaim.reclaim`, next row), then deletes every merged LOCAL branch: never a declared branch, never one with commits origin lacks, never one still checked out in a worktree. Re-runs `merge-base --is-ancestor` right before each delete and pins it to that sha. Landed origin candidates are listed with their agent door, `python -m dev_lab.dev.branchprune delete <b>` (LOSSLESS-DELETE); unlanded ones with `(merge first)`. |
| `python -m dev_lab.dev.worktrees [--prune]` | Lists every linked worktree and orphan directory with its verdict. `--prune` reclaims a linked tree only when ALL hold: not `git worktree lock`-ed; nothing unlanded (`dev_lab.dev.reclaim.unlanded_work`: no change to a TRACKED file, staged or not, and no untracked NOT-IGNORED file -- such a tree is listed with its doors, never parked; ignored files never block); its content landed on the trunk or a declared session (`git cherry` empty, or its origin ref gone after a squash merge); no process works in, executes from or reads it (LIVE-RUN `occupants`). It is deleted with its run outputs -- nothing moves into the main checkout (NO-BACKUP-COPIES) -- then its branch via `branchset --apply` where a branch set is declared. A summary line counts every kept tree by reason. An orphan directory is judged the same way. Every kept tree is listed with its reason. The session debris hook runs it. |
| `python -m dev_lab.dev.worktrees --fold NAME [--record]` | Run from the lane that RECEIVES the work: applies side tree NAME's full tracked diff against its HEAD (`git apply -3 --index`) and commits it with the trailer `Folds: <side branch> <sha256 of that diff>`; a conflict is left to resolve, the line naming the trailer its commit must carry. A side tree whose current diff hashes to a `Folds:` trailer on a holder since its base is spent: `branchset --discard` and `worktrees --remove` take it without words; an edit after the fold changes the hash. `--record` (work folded by hand) keeps the side's edits as a commit of their own and takes it into the lane by a merge that changes no file (`-s ours`), with the trailer, so nothing is lost when a changed path was only touched, not folded; a path no holder commit touched since the base is refused by name. Refuses a detached tree, a lane lacking the side base, a lane with tracked changes (fold only). |
| `python -m dev_lab.dev.stoprun --pid PID [--repo PATH] [--dry-run]` | Stops one identified run and its subtree, children first, never an ancestor or a sibling. A run is identified by its command line: the built-in signatures (verify, a gate runner, pytest) plus regexes in `[tool.dev_lab.stoprun] signatures`. Any other pid is refused (exit 3), naming what it is (its command line), its parent, whether it descends from this session, and the exit: ask the user, or declare a signature. |

| `python -m dev_lab.dev.forge pr create --head H --base B --title T [--ready]` | Opens a draft PR (DRAFT-UNTIL-READY); advises, on stderr and in the body, a stacked head or a second PR of one session. |
| `python -m dev_lab.dev.forge pr ready N` / `pr draft N` | Marks PR `N` ready for review, or back to draft; one stdout line names the outcome, exit 1 on refusal. |
| `python -m dev_lab.dev.forge pr retarget N --base B --reason <why>` | Moves PR `N` onto `B`, commenting the reason first; refuses any `B` but the integration branch or a declared branch (PRS-TARGET-INTEGRATION). A landing that deletes its head moves the PRs stacked on it itself. |
| `python -m dev_lab.dev.forge pr close-landed [N...]` | Closes an open PR whose head is already on its base, with an evidence comment. Never deletes its branch: the forge's prune of merged branches (`prune_merged`) is the one deleter. |
| `python -m dev_lab.dev.forge pr close-superseded N... --by <M\|sha\|ref> [--why <line>]` | Closes each open PR salvaged into open, unmerged PR `M` or into a commit, and comments `superseded by #M: <line>` (or `superseded by <sha12>: <line>`). Never deletes its branch. Refuses a closed target, a closed or merged `M`, a commit that does not resolve, or `M` itself. |
| `python -m dev_lab.dev.branchprune delete <branch>...` | LOSSLESS-DELETE: a remote branch only when every commit on it is on integration or another live branch or open PR head, or, by content, when every file its own commits wrote, generated ones aside, is identical (mode and blob) on integration; it fails closed. Refusals name the files carrying unlanded content and the two doors MERGE-OR-DELETE leaves (no tags): merge it, or show the user what dropping it discards and, only on their words, `branchprune discard <branch> --approved "<their words>"`; else leave it -- never `git merge -s ours`, which keeps the commits as ancestors and loses their content. |
| `python -m dev_lab.dev.branchprune task <slug>` | A closed task prunes its branches: every `pr/<slug>/*` head on origin through LOSSLESS-DELETE; a head with an open PR or unlanded content is kept and named. The task ledger's close runs it (`python -m dev_lab.dev.task`); its refusals never block the close. |
| `python -m dev_lab.dev.forge cancel-stuck <sha> [--factor N] [--bound-minutes M]` | Scancels only `run-<sha12>-<part>` tasks of the full 40-hex `<sha>` that run at 90 % CPU or more with no new test line in their stream for longer than N (default 3) x the longest MEASURED duration of the shard's tests (the forge's learned `durations`); a shard with an unmeasured test is floored at M (default 60), and the line says so. Every other task of the sha is listed as healthy; other jobs are never touched. |
| `python -m dev_lab.dev.forge watch <sha>... [--deadline-minutes M]` | Read-only: prints each `tests/<part>` status change until the first listed sha is final (exit 0 green, 1 red) or the deadline (exit 3). |
| `python -m dev_lab.dev.forge ci logs\|artifact <sha\|pr:N\|run:ID> [--failed] [--job G] [--name G] [--tail N] [--grep RE]` | Read-only: lists a CI run's jobs (or artifacts) and prints the bounded tail of the selected job logs (or of the `.log` files in the selected artifacts); the whole of each is written under the checkout's output directory. Never re-runs or cancels a job. |
| `python -m dev_lab.dev.hpcaccount deploy-fleet [--account U]... [--dry-run]` | For each `[[hpc.grant]]` account, reads that account's own `[deploy]` host and root through any of its login hosts, then starts, detached over `ssh -o BatchMode=yes`, its own `hpcaccount deploy` on THAT host, one log per account under `~/.cache/dev-lab/<yy>/<mm>/<dd>/deploy-fleet/`. An account outside the grants refuses the whole run; one with no `[deploy]` host, or a host outside its grant, is refused by name while the rest deploy. |
| `python -m dev_lab.dev.hpcaccount forget --repo URL --row KEY (--fleet \| --account U...) [--dry-run]` | Runs lab-commons' `learned forget` of one row on each named `[[hpc.grant]]` account (or all), through the grant's own login hosts, in its declared checkout; prints forgotten (with the backup) / absent / refused per account, and the rest still run. `--dry-run` only reads each row. An account outside the grants refuses the whole run. |
| `python -m dev_lab.dev.hpcaccount retention (--fleet \| --account U...) [--apply]` | Prints each named `[[hpc.grant]]` account's quota (files and blocks), how many serve tick lines its crontab carries (judged by the role: 0 is a fault for a serving account and the design for a research one), and that account's OWN `dev_lab.dev.retention --cluster` report from its declared checkout, through the grant's own login hosts; `--apply` runs the deletion, which only that in-flight-aware code decides. An unreachable cluster is one line naming the door (its site network or VPN). |
| `python -m dev_lab.dev.hpcaccount archive-clean --account U PATH [--regenerable WHY] [--apply]` | Deletes `~/PATH` through `lab_commons.hpc clean` only once every file under it hashes to a sha256 a declared lock of the family's checkouts names, or the rest is declared regenerable (`--regenerable`, logged); else refused, naming the unpublished files and both doors. Without `--apply`, the clean door's dry run. |
| `python -m dev_lab.dev.hpcaccount credential U@HOST --login L --host-config FILE [--url REPO] < token`; `... credential U@HOST --login L --drop-host H` | Places one minted forge token of a declared login (`[hpc.roles.*] reader` or `config_reader`, or `[ops.forge.accounts]` of FILE, the forge host's reviewed config read by the loader `config apply` uses; the account's role reader when it names one) on a `[[hpc.grant]]` account, through the grant's own key-only connection; the token on stdin, never argv. The forge is FILE's (`[ops.caddy] sites`): `--url` must be on it, default the login's first declared repo; any other host is refused before connecting. The line is staged alone, the forge's `auth role` must answer as `L` with git reading only the staged file, and only then is `~/.git-credentials` rewritten -- backup `~/.git-credentials.bak-<ts>` (0600) first, only that forge's line FOR `L` replaced (another login's line stays), umask 077, atomic `mv`; a refusal discards the stage and leaves the store untouched. A role's named `config_reader` (one that is not the login the store's unnamed request is for) is placed in its OWN file `~/.git-credentials.reader` instead, read get-only by exactly the reader's git calls, and any line the shared store still holds for it is removed: git moves an approved line to the top of the store, so a reader beside the writer took the unnamed request after every deploy. `--login L --drop-host H` removes exactly L's line for H from both files, same backup. Output names the token only by a sha256 prefix. |
| `python -m dev_lab.dev.hpcaccount keys U@HOST --hosts DIR [--dry-run]` | Places on a `[[hpc.grant]]` account's `~/.ssh/authorized_keys` the `[dev] client_keys` of every workstation host file in DIR (a checkout of the hosts config's `hosts/`) whose `[dev] hpc` lists the account's grant role, as a marked managed block; foreign lines kept, backup `~/.ssh/authorized_keys.bak-<ts>`, umask 077, 0600, atomic `mv`, an unchanged file not rewritten, read back before `verified`. `--dry-run` connects to nothing and prints sha256 prefixes only. |

The raw verbs (`git branch -D`, `git worktree remove --force`, `rm -rf`, `taskkill`, a raw `scancel`) stay unallowed.
A bounded verb's row names the verb, so the module's other verbs stay prompted.

## One table: `dev_lab.dev.agentpolicy.POLICY`

Every door is ONE row: its argv prefix, its actor, ONE string that is both the allow
row's provenance and the classifier's intent, and the deny row it is the exit from. Actors:

- `subagent`: any agent (the verdict, stoprun, netverb, the censuses, the forge's read side, issue writes).
- `main`: the main session alone -- a PR's lifecycle, `forge sync`, `integrate promote`, `forge pr breakglass`
  (inside a wave the user opened), `forge review takeover|again`, `forge security release`, `cancel-stuck`,
  `git merge --ff-only`, `branchprune delete`, `branchprune task`. `SUBAGENT-NO-PUSH`'s pattern is derived from the publishing ones, `MAIN-ONLY-DOOR`'s from the rest.
- `user`: no agent -- opening a Break-Glass wave. It renders no allow row and no intent.

A deny row's remedy that lists doors is derived from the rows linked to it (`exits_of`):
`FORGE-WRITE-VIA-CLI` names every `forge issue|pr` write door the table holds. A repo-specific row lives in
that repo's `[tool.dev_lab.policy]`, never in a hand-written module.

## Two clients

`dev_lab.dev.autodoors` renders `POLICY`; `script_doors(root)` adds the repo's tracked `scripts/**.py`
with a `__main__` guard and the shell doors it names (`shell_doors=`, `--shell-door`), and `cli_doors(root)` adds
the repo's own CLI verbs, declared as data (decisions 2026-11-15; never hand rows in its settings):

```toml
[project.scripts]
consumer = "consumer.__main__:main"  # THE module: the one source, never retyped below

[tool.dev_lab.cli_doors]
acts = ["press"]  # this CLI's verbs that stay prompted, refused as doors
doors = [
    {verb = ["vendor", "windows"], why = "Read-only: the vendor tool's windows, listed."},
    {verb = ["case", "run"], why = "Runs one case; writes only its output tree.", act = true},
]
```

Each row renders the door `python -m <module> <verb...>`. The module is the repo's `[project.scripts]` target
`<package>.__main__:main` (`cli_modules`): any other target is refused (a `python -m` door runs a package's
`__main__`), and with several modules a row names its `script = "<name>"`. A row holds verbs only; the retired
`argv` key is refused with its migration. Refused by name: no verb (a bare module admits every verb), an element
with a space, glob or leading dash, an unknown key, and a prefix ending in an act (`ActDeclaredAsDoor`): the repo's
`acts`, or always one of `REFUSED_ACTS` (press, set-value, close, kill, delete, push).

A row is READ-ONLY unless it says `act = true`. An act row is a writing verb the repo admits explicitly
(DECLARATION-LIES): its one intent is `Acts (writes): <why>` in the allow row, the Codex rule and the classifier
intent alike, and a `why` claiming read-only is refused. Every declared row is a `subagent` door; a main-only row
cannot be declared here, since `SUBAGENT-NO-PUSH` and `MAIN-ONLY-DOOR` derive only from `POLICY`. Verbs are declared, not enumerated
from the CLI's parser: the render never imports a consumer's code. `[tool.dev_lab.doors]` is a different table: it maps a
deny rule's ID to the command that repo offers as its exit. Both clients are rendered from these:

- **Claude Code**: one NARROW `Bash(...)` row per door and interpreter layout, e.g.
  `Bash(.venv/Scripts/python.exe -m dev_lab.dev.worktrees *)` and its `.venv/bin/python` twin. Never the
  `.venv/*/python*` glob: its trailing `*` admits `python.exe -c <code>` ahead of the door, and the blanket
  `Bash(.venv/*/python* *)` row is gone. A door run through another checkout's interpreter is prompted once;
  run it from the repository root.
- **Codex**: one `prefix_rule(pattern = [...], decision = "allow")` per door in `.codex/rules/family-doors.rules`;
  `codex execpolicy check --rules <file> <cmd>` probes it.
- **Antigravity (agy)**: no rendering of its own. It consumes the Claude rows: cc-config's hook bridge judges every
  agy shell call by Claude's permission layers (user, project, project-local), and cc-config's setup projects the
  user layer's shell allow and deny rows into agy's `settings.json` `permissions` as `command(...)` rules. agy applies
  those outside its terminal sandbox too, so a door, or git, runs there without a prompt exactly when it would under
  Claude (cc-config `docs/agy.md`).

No rendering may promise a raw verb (`promises_raw`).

Every `main` door the classifier is told about also renders its narrow `permissions.allow` row: the classifier may refuse prose even after the user's words, the row does not. A door keeps its own bounds
in code -- `forge pr breakglass` still needs the integrator role, an open wave and `--at` the current head.

## Auto-mode prose: `<repo>/.claude/automode.json` (machine-local, never committed)

Claude Code reads `autoMode` only from user, managed or `--settings` files, so the user's launcher passes a trusted
repo's `<repo>/.claude/automode.json` through `--settings`. The file is LOCAL AND DERIVED: the family `.gitignore`
ignores it in every consumer, and it is never committed, because fleet facts (account names, login hosts,
workstation names, internal addresses) are shared only through their two sources and a committed copy would put
them in git history. `dev_lab.dev.automode` renders
`{"autoMode": {"environment": ["$defaults", ...], "allow": ["$defaults", ...]}}` from:

1. **The repo's declaration** (committed, host-free): `INTENTS`, every agent door's one string of
   `POLICY`, the repo's own standing intents as prose in `[tool.dev_lab.policy] intents` and its CLI doors' intents
   (`[tool.dev_lab.cli_doors]`, the same row as their allow rows) (the retired
   `[tool.dev_lab.automode] declares` is refused by name), and the repo's `origin` and branch set.
2. **The machine's fleet sources**: the synced workstation registry `hosts.json` (found under the OneDrive sync root,
   `dev_lab.dev.workstationregistry.located`), each workstation with its computer, address and roles; and the machine file's
   `[[hpc.grant]]` accounts with their login hosts.

It is rendered by the dependency door's bootstrap and sync, and by
`python -m dev_lab.dev.automode {write [--repo R] | session-start}`; the kit renders no `SessionStart` hook of
its own for automode (its one `SessionStart` row is the background reclaim, `dev_lab.dev.reclaimrun`), so a repo that wants a refresh per session wires `session-start` there (it reads the payload's `cwd`).
When either source is unreadable (a cluster login node holds no registry) nothing is written and the reason is
printed by name; it always exits 0.

Entries are intent, never a command or module spelling (`spelled_commands`); the exact commands are the narrow
rows above. `leaks` scans every committed kit text for a host shape and for each fleet fact this machine holds.

## Stopping an explicitly approved controller

For an otherwise unrecognized orchestration process, use the same stop door with all three identity inputs:
`python -m dev_lab.dev.stoprun --pid PID --approved-created STAMP --approved-command-sha256 HASH --approved-user-words "ACTUAL USER WORDS" [--dry-run]`.
Capture `STAMP` through `lab_commons.liveness.creation_stamp` and SHA256 the complete UTF-8 command line
from `lab_commons.census.processes`, without normalization. The words attest actual prior user authorization;
a matching hash does not prove ownership. Select the actual Python controller, not its waiting venv launcher.
Never reuse stale identity values or widen a project regex to get this one process through.

Explicit identity is not a lifecycle override. A recognized run or orphan-role root must use its ordinary
`--pid` door, with no approved arguments. A serve or special orphan role inside the proved bounded subtree
also refuses before any stop, preserving its producer notes, parent checks and claim-release policy. An
ordinary queued gate child remains allowed; an excluded older-PPID foreign branch never enters this scope.

The mode refuses incomplete inputs, self/ancestors, unreadable identities and any preflight mismatch before
stopping anything. It excludes impossible old-PPID edges, stops and confirms the controller first, then
rechecks only the original proved members. An unchanged child may legitimately reparent after its original
parent was proved stopped by this call; its new parent never expands the scope. Observed growth or another
uncertainty returns exit 3 with partial progress and no further kill. Inspect the remaining processes and use
their recognized run door or obtain a new exact approval. This is a bounded, non-atomic stop of the original
snapshot, not a guarantee against every process another process might spawn between observations. The normal
signature/orphan mode retains its existing children-first behavior and serve-release grace.

## Adopting

1. Construct `AllowAdoption(..., scripts=script_doors(root, shell_doors=(...)), cli=cli_doors(root))` -- the same
   call in every repo; what differs is only that repo's pyproject, re-render
   `.claude/settings.json` with `permissions_block`, and drop any declared row that now duplicates a door row.
2. Run `python -m dev_lab.dev.autodoors --repo . [--shell-door <path>] --write` and commit
   `.codex/rules/family-doors.rules`; without `--write` it exits 1 when the file is stale.
3. Delete local copies of the doors.
