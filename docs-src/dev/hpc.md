# HPC clusters

A Slurm cluster is one more `forge serve` host, shaped by one rule:

- **One login poller.** A verification account runs ONE cron tick on its one login host; the tick only polls the
  forge over HTTPS and drives Slurm. Nothing reaches it inbound.
- **Prep and tests are Slurm jobs.** The build, the test array and the gather run on compute nodes
  ([Runs on the cluster](#runs-on-the-cluster)); the login node submits and reads, never computes.
- **An account holds only what it serves**: the Gitea repos the family binds to its role
  (`[roles.gitea]` in the family file, `dev_lab.dev.roles`) plus the kit (`dev_lab.dev.hpcaccount.spec.KIT`,
  dev-lab, whose lock brings lab-commons). A GitHub-hosted repo is served by its Actions, never here.
- **Reach** (who may open a session on the cluster, for a human's debugging only) is declared per machine
  (`[dev] hpc` in `hosts/<machine>.toml`, rendered as `[hpc] reach`). A campus-network cluster is reached direct
  from the workstations on that network and through the VPN from the others; a cluster with a public login is
  reached direct from every one. Which machine is which lives in the config source, never on this page.

To serve a cluster account, store your forge token there and paste the one deploy line below. To see what a
cluster is doing, run `forge queue` from anywhere; ssh is only a human's debugging door.

## Deploy: one line per account

On the login host you chose, store your own forge token once (`git config --global credential.helper store`,
`chmod 600 ~/.git-credentials`, then `python -m dev_lab.dev.forge auth login`; or, from the workstation, an agent
places a minted token of a declared login: `python -m dev_lab.dev.hpcaccount credential <user>@<login host> --login
<forge login> --host-config <the forge host's reviewed config file>` with the token on stdin), then paste:

```
[ -x ~/.local/bin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh; F=https://<forge>/<org>; D=~/src/dev-lab; { [ -d $D/.git ] || git clone -q -b integrate/main $F/dev-lab.git $D; } && git -C $D pull -q --ff-only && cd $D && ~/.local/bin/uv run --managed-python python -m dev_lab.dev.hpcaccount deploy --host <login host> --repo dev-lab=$F/dev-lab.git@integrate/main --repo <repo>=$F/<repo>.git@integrate/main --partition <partition> ... --role <verification|research>
```

- **Every account declares its role**, once, as `[deploy] role` in its own machine
  file (`--role` on the first run): `"verification"` -- a Forge Verification account, the only kind that runs
  the forge serve cron -- or `"research"`, which gets its checkouts and venvs and NO serve line: its deploy
  removes any marked line it finds and prints each one. Undeclared, the deploy refuses naming the key, and a
  tick on a non-verification account refreshes, then refuses to serve, naming the role. The host card shows
  `role:`, and `deploy-fleet` prints each account's role (`dev_lab.dev.hpcaccount.spec`).

- **The same line is the upgrade.** The first run stores the declaration (`[deploy]` in the account's machine
  file: host, root, python, served repos, partitions, and `--slurm-account` when Slurm names several); later
  runs read it, and flags that disagree with it are refused. `[deploy] repos` lists the served repos and the kit;
  the kit (`spec.KIT`, dev-lab) is the checkout every tick runs from; it is ticked only where a role serves it.
- **The host refreshes; a repo never updates itself.** The account's one cron line runs the HOST's kit,
  `python -m dev_lab.dev.hpcaccount tick <repo>...` from the dev-lab checkout: it checks out each repo at its
  deployed ref and serves it only from an environment stamped with the key of its inputs (its committed `uv.lock`
  among them; `dev_lab.dev.hpcaccount.prep.prepared`): THE HOST KIT's `forge serve` with the repo checkout as its
  cwd. **The tick never builds** (ONE-LOGIN-POLLER): a key that moved is asked of a Slurm
  PREP JOB (`dev_lab.dev.hpcaccount.prep.submit`, lab-commons' `submit_env_prep`: venv, native build, `needs`
  probes and uv's pin all run there) and the repo is released for that tick, naming the key. The repo's venv only runs its producers, in their trees, so one host runs one scheduler. A repo whose refresh fails is
  released for that tick, its reason in its log; a kit that cannot move is reported and the repo serves with
  the kit it has. Only the crontab itself changes when you re-run the line.
- **What it does** (`dev_lab.dev.hpcaccount.deploy`): refuses off the declared host; checks the account before changing
  anything -- `credential.helper` set and `~/.git-credentials` mode 600, `git ls-remote` per repo, and
  `forge auth check` per repo (the API calls a tick makes: `GET /user`, push permission for commit statuses,
  the issue list); writes the account's own `[[hpc.grant]]` when it has none (user from `id -un`, account and
  `cpu=` limit from `sacctmgr`, this host, the declared partitions); clones or fast-forwards each checkout;
  writes one marked line (`# lab-commons-deploy:path`) putting `~/.local/bin:~/.cargo/bin` first on the PATH into
  `~/.bashrc` and the login file bash reads (`.bash_profile`, else an existing `.bash_login`/`.profile`), once, each
  backed up to `<file>.lab-deploy.bak` first, so the login shell runs what the tick runs; replaces its own marked
  crontab lines with the account's one line. **It builds nothing on the login node** (ONE-LOGIN-POLLER): each repo whose environment is not stamped with the key of its inputs gets its Slurm PREP JOB asked
  (`dev_lab.dev.hpcaccount.prep`) at the memory, CPUs and wall the repo's `[tool.lab_commons.hpc] prep`
  declares (default sized for a release Rust build: `lab_commons.hpc.builds.PrepAsk`; an ask no grant's ceiling
  holds is refused by name before `sbatch`), which runs the kit's own `hpcaccount prep-build <repo>` on a compute node --
  `uv` and the Rust toolchain from their official installers into `~/.local` and `~/.cargo`, `cmake` through
  `uv tool`, any other missing `needs` refused by name (`<tool> --version` on the node: a rustup shim with no
  toolchain is not a cargo), then the `.venv` with the repo's own `[tool.lab_commons.hpc] install` and `native`
  build on a uv-managed CPython -- exactly what the repo's committed `uv.lock` pins, with nothing installed over it,
  so a repo's producers import the lab-commons its commit was tested with (PIN + FRESHNESS). Where the machine file declares `[capabilities.femm]` and the family's one FEMM 5 release
  (`dev_lab.dev.toolrelease.FEMM_QT`) is not installed, a Slurm job (`hpcaccount femm-build`) builds it from its
  pinned source into `<tools>/femm/<version>/bin` (`dev_lab.dev.hpcaccount.femm`: a failed build is refused naming
  its log and keeps the install in place). The first install of a kit with no venv, and the fleet's kit refresh,
  sync it in a waited-for Slurm job (`sbatch --wait`, `dev_lab.dev.hpcaccount.fleet.in_job`). The one cron line
  runs the first tick.
- A grant's compute-node `setup` (e.g. `module load git`) is a cluster fact the deploy cannot read: add it to
  the written grant by hand.
- `--dry-run` prints every action; `--remove` deletes the marked crontab lines only.
- **The crontab line** -- exactly ONE per account (ONE-LOGIN-POLLER), ticking every served repo, every
  `[schedule] tick` (whole minutes dividing an
  hour or whole hours dividing a day, default `"30 min"`; the host card is judged stale against the same number) at a minute offset derived from the
  account's home, so accounts never tick in lockstep. Each tick refreshes its repo and serves its queue only
  where the family binds a role of the repo to the account's grant (`[roles.<forge>]`, `dev_lab.dev.roles`). The line:
  `<offset>-59/<minutes> * * * * PATH=...; cd <root>/repos/dev-lab && .venv/bin/python -m dev_lab.dev.hpcaccount tick <repo>... --lock <root>/serve/tick.lock --wall-minutes <wall> >> <root>/serve/tick.log 2>&1 # lab-commons-deploy:tick`.
  The tick takes the account's one lock and writes who holds it beside it (`<lock>.holder`: pid, start, phase); it runs
  within `[schedule] tick_wall` (whole minutes, default `"40 min"`) and past it ends its serve, releases the lock and prints
  `tick: ended at its wall after <s> s doing <phase>` -- the next tick resumes every run from its saved step
  (`dev_lab.dev.hpcaccount.tickwall`).
  A tick that finds the lock held names its holder (pid, start, age, phase) and marks the host card, so
  `forge queue` reads `tick held <age> in <phase>`. From the workstation: `python -m dev_lab.dev.hpcaccount
  tick-status --account <user>` reads every lock's holder; `tick-stop --account <user> [--repo R]` stops a tick
  older than its wall (verified a tick of that repo, this user's) and refuses a younger one by name;
  `look --account <user> {processes|ticks|log [<pattern>]|kit|crontab|failed|job <id|name>|stuck <path>|inventory
  [<path>]}` is the closed set of read-only looks (`look --help` lists every read); `log <pattern>` shows only the
  tick log's lines an extended regex matches (the pattern crosses as one quoted word); `kit` shows where the dev-lab
  kit stands -- branch, HEAD, commits behind its declared ref at the last fetch (it never fetches) and that fetch's
  age, the env key the tick computes, the venv in use, the last `[tick] kit dev-lab` line with its time; `failed` lists the last 24 h of Slurm jobs failed first, and `job` reads one job's
  `sacct` rows and the log its kind writes (an envprep's `prep.log`, a deploy job's `serve/<name>-<id>.log`, a run's
  `results.jsonl`); a read that prints nothing says why; `inventory` lists each entry's files, bytes and newest change and judges every git checkout under
  the path pushed or NOT PUSHED (`dev_lab.dev.hpcaccount.inventory`); with no path it reads the home root, bounded
  by a wall clock, then the account's quota.
  **A tick adds little load to the shared filesystem** (PROPOSED, after a shared-filesystem slowdown). It first takes two
  cheap readings and SKIPS ITSELF, exit 0, one `[tick] skipped ...` line in its log naming the reading and its key,
  when a `stat` of the home and root takes longer than `[schedule] slow_stat` (default `"2 s"`) or the login node's
  load per CPU exceeds `[schedule] slow_load` (default `2.0`; `0` reads none) (`dev_lab.dev.hpcaccount.tickload`).
  **A tick heals a machine file its own kit refuses.** The kit moves itself; the machine file is a render. When the
  running kit refuses it (a retired key), the tick fetches the account's config-source clone, renders the file again
  with a backup under `~/.cache/dev-lab/<yy>/<mm>/<dd>/devhost`, and goes on; a file it reads is never rendered, so
  a config change still arrives through `deploy-fleet`. Not cured, or not a render: a `fleet` alarm naming the
  refused key, and exit 2 (`dev_lab.dev.hpcaccount.tickrender`).
  Its every-tick sweep of finished run trees removes at most `[retention] sweep_files` entries (default 50000; `0`
  unbounded) and sleeps `sweep_pause` (`"1 s"`) after every `sweep_batch` (1000), never one mass delete; a tree the
  budget cut short is marked and finished by the next passes, and a tree whose build caches are gone is not walked
  again (`dev_lab.dev.accountsweep`). The environment is rebuilt only when its key moves (its lock, install, python
  and needs; `steps.env_key`), never per tick. The uv cache is `<root>/cache/uv`, envs hardlinked from it (one inode
  per file on the fileset); `[deploy] uv_cache` places it elsewhere -- a cache both verification accounts share, or a
  node-local path that costs the shared filesystem no files -- and `[deploy] uv_link_mode` (`hardlink`, `copy`,
  `clone`, `symlink`) is derived when undeclared: `hardlink` inside the root, `copy` outside it, where a hardlink
  cannot cross the fileset or another account's files (`dev_lab.dev.hpcaccount.uvplacement`).
  A failed environment prep job is reported every tick, never retried blind; one that failed under an older kit
  commit is resubmitted once by the tick itself, and `prep-retry --account <user> <repo>` resubmits one under the
  current kit once its cause is fixed (`dev_lab.dev.hpcaccount.prepretry`; the failed line names it).
  Every alarm a tick raises rides on the host's card and `forge queue` prints it; `[alerts]` in the machine
  file adds Telegram/email/webhook delivery.
- **One login host per account.** Cron is per host and `flock` on a shared filesystem does not lock across
  hosts. A second host finding a live run owned by another host of its account leaves it alone until that
  owner's lease lapses on the forge's clock. The pin is for a SERVING account only: a research account installs no
  cron line, so its `[deploy] host` may be any login host its grant declares -- an alias that round-robins over
  several nodes included.
- **Identity is read, never typed**: the claim names `<cluster>/<account>` from Slurm's `ClusterName` and
  `id -un` (`lab_commons.hpc.account`).
- The cron `PATH` is `~/.local/bin:~/.cargo/bin:/usr/local/bin:/usr/bin:/bin` plus the directories `sbatch`, `sacct` and `squeue` resolve in when the deploy runs (it refuses without them); the deploy checks every tool
  there (`--version`), and the login shell gets the same two user-install directories.

Once every account is deployed, a workstation re-deploys the whole fleet with
`python -m dev_lab.dev.hpcaccount deploy-fleet [--account <user>]... [--dry-run]`: for each `[[hpc.grant]]`
account it reads that account's own `[deploy]` host, root and role, then one detached `ssh` to that host runs its
`deploy`, one log each under
`~/.cache/dev-lab/<yy>/<mm>/<dd>/deploy-fleet/<user>.log`. An account outside the grants is refused.

**An account is a render, never a backup**. The config source -- `family.toml`
(`[hpc.clusters.*]`, `[[hpc.grant]]`) and `hosts/<cluster>-<user>.toml` -- is the one truth; an account's machine
file and this tool's crontab lines are renders of it, its checkouts are copies of origin, and its results are each
agent's own. Nothing on an account is backed up. What an account holds that the source cannot render is read with
`python -m dev_lab.dev.hpcaccount drift-fleet (--cluster <name> | --account <user>)...` (read only; secret-looking
values print as a hash): fold each item into the config source, or discard it. `ci-pause-fleet` refuses an account
while it drifts, naming each item; `--discard-drift` accepts the loss (`dev_lab.dev.hpcaccount.drift`).

**Cleaning an account completely** goes per directory: read it
(`look --account <user> inventory <path>`); a directory of caches, or of checkouts all proven pushed, goes through
`python -m lab_commons.hpc clean`. A checkout NOT PUSHED is first brought home,
`python -m dev_lab.dev.hpcaccount salvage --account <user> <path|.> [--into <repo> --reason <why> --apply]`: per
checkout the commits on no remote, `git diff HEAD --binary` and the untracked files up to 1 MiB (larger ones listed),
carried over the Runner's stdout (nothing written on the account), land as GIT OBJECTS in the repo whose remote has
the checkout's origin's repository name: each ref on a `salvage/<yyyymmdd>-<account>-<checkout>-<ref>` branch, the
diff and untracked files as one commit on its HEAD (`...-@worktree`). Then push them through the network door
(`python -m dev_lab.dev.netverb -- git -C <repo> push origin <branches>`, the line the door prints). The invoking
checkout's `output/logs/<yy>/<mm>/<dd>/salvage/` keeps one JSON record per run -- branch, sha, source checkout and
the reason -- never a bundle or diff (`dev_lab.dev.hpcaccount.salvage`). Anything holding results of record
is first published through `python -m dev_lab.dev.baselines put <file> --lock <references.lock> --kind ...` (Oracle
holds lock-named objects only); then `python -m dev_lab.dev.hpcaccount archive-clean
--account <user> <path> [--regenerable '<why>'] [--apply]` deletes it through the clean door only when every file
under it hashes to a sha256 a declared lock of the family's checkouts names, or the rest is declared regenerable
(the reason is logged); else it refuses, naming the unpublished files (`dev_lab.dev.hpcaccount.archive`).

A learned row no run can supersede (an OOM-inflated `slurm|` peak, say) is forgotten on the accounts that hold it
with `python -m dev_lab.dev.hpcaccount forget --repo <url> --row "slurm|" (--fleet | --account <user>...) [--dry-run]`:
through each grant's own login hosts it runs lab-commons' `learned forget` in the account's declared checkout
(the table is backed up beside itself), printing per account `forgotten` with the backup, `absent`, or `refused`
with its reason; `--dry-run` prints the row (its peak) each account holds and changes nothing
(`dev_lab.dev.hpcaccount.forget`).

## Grants: the machine file

The account's `[hpc]` table in `~/.config/lab-commons/config.toml` (`$LAB_COMMONS_CONFIG` overrides the path)
holds one `[[hpc.grant]]` per Slurm account it may reach. Partitions, QOS and compute-node set-up are cluster facts, so they
live on the grant.

```toml
[[hpc.grant]]
user = "me"                          # equal to the login on that cluster
hosts = ["login2.cluster", "login1.cluster"]
slurm_account = "acct-free"
partitions = ["shortq", "defq"]      # optional, in preference order
qos = { devq = "dev" }               # optional
setup = ["module load git/2.42.0"]   # optional, prepended to every array task

[hpc.paging]                         # optional; every key required when declared
page_cpus = 8                        # one page -- a SMALL task fits it
page_mem = "20 GiB"
large_pages = 4                      # more pages than this is LARGE; between is MEDIUM
movable = "30 min"                   # rerun-safe AND this short = movable
```

- A missing table, a duplicate account or an empty `hosts` is refused with the key named; a `cpus` share is retired
  and refused by name: admission fits each job against what the account has free now ([admission](forge.md#admission)).
  No secrets in the file.
- **The accounts are one pool; a session has a share, and no machine file holds it** (an allocation between sessions is temporary). Every job carries `--comment=lc:session=<$LC_HPC_SESSION>`; the
  planner sums what each tag holds (tasks, CPUs, memory; pending included, `squeue -r`) over every account.
  - *Derived default.* The pool is measured: every account's `GrpTRES` ceiling summed (e.g. `cpu=96, mem=360G`
    per account). It is divided by max-min fairness, work-conserving, among the ACTIVE streams -- the tags
    holding tasks now, plus `untagged` for jobs without one (the forge alarms on those). An idle session gets 0
    and its share lends out; two busy sessions meet at equal halves. No registry, no heartbeat: Slurm is the
    source of truth (`hpc.allocation`).
  - *Override.* One record, `hpc-allocation.json` on the forge's records home, read by every submitter:
    `python -m dev_lab.dev.hpcaccount allocate alice=64/240 bob=32/120` (`name=cpus/mem_gb`; `--until <iso, zoned>`
    optionally sets an expiry, none holds until cleared -- user ruling 2026-12-20), `allocate --show`,
    `allocate --clear`. A write keeps what it does not name. Research seats are assigned to tasks many-to-many with
    `--assign <account>=<task slug>` and `--unassign <account>=<task slug>` (one account may serve several tasks,
    one task use several accounts). While in force it fixes the named sessions' shares; the remainder (the pool less what each named session
    uses of its share, floored at 0) is divided by the same max-min among the unnamed active streams, untagged
    included -- a named session's slack lends out.
    Expired or absent, the derived default stands.
  - Past its share a session plans with room 0 and a throttle of 1 -- new submissions wait; nothing is ever
    cancelled. Only a task past a record's `task_cpus`/`task_mem_gb` is refused. Without `$LC_HPC_SESSION`
    jobs are untagged and uncapped. A leftover per-session machine table is refused by name.
- **Usage is read, never stored.** Account headroom is the quota minus what the account's jobs hold, read from
  `squeue --me`; a grant with room (group memory included, `AssocGrpMemLimit`) is chosen over one without.
- **Paged placement** (OS memory management over the pool), only with `[hpc.paging]`:
  - *Paging.* A task's size is its pages, the larger of `cpus/page_cpus` and `mem/page_mem`: small (one),
    medium, large (more than `large_pages`). Page-sized tasks keep free memory from shattering into holes.
  - *Movable.* Rerun-safe (declared: `[job] rerun_safe`, forge test parts always) AND a wall within
    `movable`. Declared, never guessed.
  - *Region.* The emptiest account (most group memory free) is the large-job region; it belongs to no session
    and rotates (`hpc.region.region`). A pending large task (`@@@ pending` in the probe) pins it where it waits.
  - *Placement.* A large job goes only to the region, and never spreads. Small and medium tasks best-fit onto
    the FULLEST account with room (the least group memory free). Only a small movable task may borrow the
    region (`hpc.region.may_place`).
  - *Drain, not kill.* While a large task waits nothing new enters the region, so it empties within one
    movable wall. Running work is never cancelled. The session caps still apply on top.
- **Research and verify accounts never borrow from each other**, in either direction,
  unless the user opts in. This is the one statement of the rule; [forge.md](forge.md#hpc-account-affinity) and
  [hpc-from-a-workstation.md](hpc-from-a-workstation.md#which-account-takes-the-work) link here.
  - *Verify accounts* are the host cards showing `verify first`, each declared once on its own `[deploy] repos`
    row ([forge.md](forge.md#hpc-account-affinity)). `plan`, `submit` and `retry` read them through the forge's
    reader (`lab_commons.hpc.affinity`, filled by `dev_lab.dev.forgeaffinity.research_affinity`).
  - *Research side.* A job-file submit goes to the other accounts only, by the rules above, even when a verify
    account is idle. Work they cannot take now waits there; nothing is cancelled or reserved.
  - *Claim side.* A research seat never claims a `tests/<part>`, however long it has waited (research and verification accounts are strictly separate). With no live verify card covering it the
    part waits, named `no verification seat live for tests/<part>`; the cure is a live verification seat, never a
    research fallback.
  - *The only opt-in* is the allocation record:
    `python -m dev_lab.dev.hpcaccount allocate --borrow research->verify` (research may land
    on a verify account) or `--borrow verify->research` (a research seat may claim a verify part). Both readers
    honor it while the record holds (until its optional `--until`); expired, cleared or absent, nothing is borrowed. `allocate --show` prints it.
  - No reader installed, an unreadable forge, or no card declaring `verify`: placement is unchanged. A public
    repository's opaque cards name no account, so they declare nothing here. `run submit` (the forge's own verify
    runs) never reads it.
- Each tick the host publishes its supply, partitions and quota on its forge host card.

## Runs on the cluster

`forge serve` drives two short calls on the login node, one step per tick. They refuse (exit 2) on a box
without `sbatch`.

1. `python -m lab_commons.hpc run submit --sha <40-hex> --scope full|incremental --repo-url <https> [--only ids.txt] [--collect "<paths>"] [--select "<marker expr>"] [--part <need-set>] [--python <x.y>]`
   checks the login node's prerequisites, fetches, builds, collects, plans and submits round 0, writes
   `<root>/runs/<sha>/<part>/state.json` and returns in minutes. `--part` (default `base`) is the need-set it runs; every
   other collected id is handed to its own part. `incremental` needs `--only`; `full` refuses it.
2. `python -m lab_commons.hpc run gather --sha <40-hex> -o <dir> [--wait]`: still running, it prints where the
   run is and exits 3; a finished round is folded and its unfinished ids re-submitted as the next round; once
   nothing is left it writes `<dir>/run-<sha>-<part>-<req>.json.gz` and exits 1 if any id is red, lost or
   missing.

To run ANY entry (not pytest) at a commit, `python -m lab_commons.hpc run build --sha <40-hex> --repo-url <https>
[--artifact tarball]` on a grant's login node builds that commit's ONE artifact file and prints the `[job]` lines
(`sha`, `repo_url`, `artifact`) a job file names; with `entry = "<module>:<function>"` it is submitted with
`submit -c <job.toml>`. A job never checks out the repository (see [Artifacts](#artifacts-one-file-per-sha)).

The cluster run state is a resumable tick (`forgerun`): `claimed -> submitted -> gathered -> published`, kept
per repo + sha + part + scope in `forge-runs/` beside the machine file. Slurm is the truth: jobs named
`run-<sha12>` with no recorded state are orphans, alarmed and never resubmitted.

### What a run reuses

- **Preparation is keyed by its inputs, never by commit** (`lab_commons.hpc.builds`), declared once:
  `[tool.lab_commons.hpc] dependency_inputs`, `source_roots`, `install`, `needs`, `collect`, `outputs`,
  `timeout = {incremental = "<duration>", full = "<duration>"}` and `native = { inputs = [...], build = "..." }`. A fresh sha
  with unchanged inputs builds nothing. Without `build` the native is derived and its cargo workspace is an input by
  itself; `inputs` then names what the binary is built from OUTSIDE it (schema tables a build script renders, included
  files), and `famtests.nativekey` holds that list to the build identity: a file missing there moves the stamp and
  not the key, and every run of that commit is refused. The committed `uv.lock` is an input, so its hash keys the venv.
- Everything lives under the account's declared root (`$LAB_ROOT`; `lab_commons.hpc.layout.account_paths`):
  `repos/<repo>`, `envs/<key>`, `native/<key>`, `jobs/<sha>`, `cache/{git,uv,packs,collect,cargo}` (one bare
  `cache/git/<owner>-<name>-<hash8>.git` per repository), and on a serving account `runs/<sha>/{tree,<part>}`,
  `leases`, `artifacts`, `serve/`. A day-to-day checkout is never touched.
- **Collection is cached per test file** (`lab_commons.hpc.collect`); only files with no entry are collected.
- **A failed build stops the run** with the tail of `<root>/runs/<sha>/tree/.lab-ci/build.log`; prerequisites
  missing from the login node's `PATH` are named before anything is fetched.

### How a run is planned and executed

- **The plan is measured.** Each record carries `durations`, `overheads` and `peaks_mb`; the next submit reads
  them back (`lab_commons.compute.learned`), packs whole files into shards inside the `[policy]` window, and sets the
  wall limit and memory from the slowest shard and worst peak times `policy.safety`.
- The array asks for every declared partition that admits its shard (`--partition=shortq,defq`). A task pending
  past `stall` while a declared partition has a free slot is reported as a STALL with its remedy.
- **Test cells are streamed**, one JSON line per test phase keyed by pytest's `nodeid` -- a plain
  `lab_commons.outcomes.Cell` (status, reason) plus the test's `Expectation` when it declares one -- so a killed
  shard keeps what it reported. Its unfinished ids are re-submitted in halves for up to two more rounds, with
  doubled memory after an out-of-memory kill; only what is still unfinished after that is `INFRA`.
- The record holds (`platform` is the part's name) `{sha, req, scope, platform, system, env, account, job_ids, cluster,
  python, prep, plan, rounds, cells, handed, durations, overheads, peaks_mb}`; `cells` holds only the ids it
  covered (`lab_commons.hpc.testcells.TestCell`), `handed` every other id with its part. A record of the retired
  word shape is refused by name (it is regenerable; the forge re-produces the sha); a run's live `state.json` of
  that shape is upgraded on read.
- **The pytest mapping** (`lab_commons.hpc.pytest_item.judged`, the one mapping for a local run and a cluster
  item): passed -> `OK`; failed call -> `REJECTED`/assertion; setup or teardown error -> `ERROR`; a
  pytest-timeout failure -> `TIMEOUT`; xfail / xpass -> `REJECTED` / `OK` under `Expectation(REJECTED)`. A SKIP is
  mapped by the marker that declares it: a declared resource marker -> `UNAVAILABLE`, `not_applicable` ->
  `NOT_APPLICABLE`; a skip with neither is refused by name, `REJECTED`/`xfail_not_skip` (XFAIL-NOT-SKIP). Killed
  alone at the memory ceiling -> `OUT_OF_MEMORY`; exited mid-test -> `ERROR`; never reported -> `PENDING`; could
  not be placed -> `UNAVAILABLE`; a file that does not collect -> `REJECTED`/collection.

## Parts by need-set

- **One vocabulary, one table**, in the tested repo's `pyproject.toml`, read at the sha
  (`lab_commons.hpc.needsets`):

  ```toml
  [tool.lab_commons.tests]
  resources = ["femm", "jmag", "windows"]                          # markers that name a resource
  produce = ["-m", "dev_lab.dev.verify", "--part", "{part}"]   # the ONE local producer, {part} filled
  ```

  Every resource is equal: a tool, an OS, a host fact. A test that needs one carries its marker (registered in
  `[tool.pytest.ini_options] markers` as usual). A test needing a tool marks the TOOL, never the OS the tool
  runs on -- the OS follows from where the tool exists. A test marks an OS only when it proves that OS's
  behavior.
- **A test's need-set is its part** (`needsets.need_sets`): the declared markers it carries, named sorted and
  `+`-joined (`femm+windows`), or `base` for none. Every id belongs to exactly one part; parts are independent
  and run in any order, in parallel. Status context `tests/<part>`; the name round-trips (`needsets.needs_of`).
- **A part selects with one `-m`** (`needsets.selecting`): its own resources, and `not` every other declared
  one -- `tests/base` of the table above is `not femm and not jmag and not windows`.
- **Parts are discovered, not listed.** Every run collects the whole suite once plus once per resource and
  records, per id it does not cover, the part it belongs to (`handed`); the posted description says
  `hands=<part>:<n>,...`. `base` is always wanted, and a part handed to is wanted next (`platformparts.derived`).
- **A host claims a part when it HAS its need-set** (`lab_commons.compute.admission.admit`). What a host has is
  measured (`lab_commons.compute.probe`): its OS (a Slurm account is `linux`), and every checked tool
  (`femm`, `jmag`, `matlab`, `simba`; `lab_commons.compute.presence`) that is FOUND, reads a version at or above
  the FLOOR the serving repo declares once in `[tool.lab_commons.tools]` (`femm = {floor = "5.0", reason =
  "<why>"}`; no pin -- an undeclared tool is present at any version, and the version read is recorded in every
  local run record's `tools`), passed its SMOKE (cached
  6 h, re-run each serve tick when due) and has not failed a real unit (exit 4) here since; any other
  `[capabilities.<name>]` is present as declared. `seats` is its concurrency, the only declaration. A part no live host has the needs of waits
  `no host provides <resource>` in `forge queue`: blocked, never red, never skipped.
- **A part is strict** (`lab_commons.hpc.testcells.conclude`): PASS only if every covered cell is DECIDED and meets
  its expectation; any decided miss is FAIL; otherwise -- a RETRYABLE cell, or a FLAKY id (decided both ways in
  one run) -- it is INCONCLUSIVE and it is not posted.
- A producer other than `verify` calls `platformparts.select(root, sha, part, collect=...)` (``(its ids, every
  other id -> its part)``), runs its ids and writes a record of the same shape. The cluster runs a part with
  `hpc run submit --part <part>`; `forge serve` passes the claimed part.
- **Demand is learned per need-set** (`lab_commons.compute.learned`): a finished run is kept under
  `(producer, need-set)`, the producer `local` for a box part and `slurm` for a cluster part.

## Job files

`python -m lab_commons.hpc {plan,submit,status,gather,retry} -c job.toml` runs a non-test workload described
by a job file (`[job]`, `[cost]`, `[policy]`) over EVERY grant that makes it finish sooner (`lab_commons.hpc.span`).
These verbs reach the login hosts over ssh and are not how a commit's suite runs.

- **The split follows throughput.** Each grant that can take the batch is planned on the whole of it -- its CPU
  headroom, free slots, QOS limits and its home's free inodes (`df -i`, the file-count quota is a resource: a plan
  writing more files than are free is refused) -- and its throughput is the batch's padded seconds over that
  makespan. The items are cut into consecutive slices in proportion, so the slices end about together. The spread
  is kept only when every slice holds at least one `shortest_shard` shard and its slowest slice beats the best
  single grant (`plan.allocate`); otherwise one grant takes it all. Nothing is reserved anywhere.
- **The artifact is ensured per grant.** `[job] sha` + `repo_url` run the batch from that commit's artifact (no
  `workdir` beside them): before submitting, each chosen grant gets `run build`'s artifact in its own home, reused
  when it exists. A grant whose build fails is dropped and the batch re-spanned without it. A `workdir` under
  `<root>/runs/<sha>/tree` is refused by name: that tree is a test run's.
- **One results file per run.** A run directory (`<root>/jobs/<sha>/<name>-<stamp>`, else `<workdir>/.lab-hpc/...`)
  holds the manifest, `job.sh` and `results.jsonl`. Each task appends one `outcome` line per item, carrying a
  `lab_commons.outcomes.Cell`: returned -> `OK` (the value rides in the line's data), raised the declared
  `lab_commons.hpc.worker.Rejected` -> `REJECTED` with its reason, any other exception -> `ERROR`; a
  pre-Cell worker's `item` lines are still read. After the worker
  exits, one `shard` line with its exit code and the tail of its output; the output itself stays in node-local
  `$TMPDIR` (`--output=/dev/null`). A shard is returned by a `shard` line with exit 0; `gather` and `retry` read
  only this file. A run an earlier worker wrote (`results/<shard>.json`) is read through a one-way upgrade.
- **A file budget.** `[policy] file_budget` (default 10) is checked at `gather`: a run directory holding more
  files fails the gather (exit 1, `OVER FILE BUDGET`). An upgraded earlier-layout run is named, not judged.
- **One record.** `<job>.submission.json` holds `placements` -- per grant its targets, item range, run directory,
  job ids, shards and plan -- and `moved`. `status` prints a line per grant, `gather` merges every slice back into
  batch order and names any grant that did not answer. A record without `placements` is refused: submit again.
  `gather -c job.toml -o out.json --wait` polls as `status` does every `[policy] poll`, prints the status
  line only when it changes (`pending: <why>` while a grant does not answer), and gathers once no shard is queued
  or running. `--wait` belongs to `gather` and `run gather` only.
- **A dead grant's slice moves.** `retry` re-submits each shard with no results file that is not active, on its own
  grant. A grant none of whose login hosts answers meets that rule for every shard, so its whole slice is spanned
  again over the grants still answering and the old placement moves to `moved`.
- **The forge's test runs do not span yet.** `run submit` still builds on one login node and plans each round on
  the grants sharing that home (`run.shares_home`); spreading a round over them is the named follow-up in
  `.claude/memory/2026/10/15/one-job-spans-every-grant.md`.

## Artifacts: one file per sha

A job ships one file, `<root>/artifacts/<sha>.<suffix>` (`lab_commons.hpc.artifact`), never a checkout; a test run
keeps its tree. The format is declared (`[job] artifact`, `run build --artifact`):

- `tarball` -- a gzip tar of `env/` (the venv), `tree/<path>` for each `source_roots` and `artifact_paths` entry
  (`[tool.lab_commons.hpc] artifact_paths = ["cases"]`), `native/` when declared, and `activate.sh`. Built in a
  scratch directory under the login node's `$TMPDIR` (`git archive`, a fresh venv with `UV_CACHE_DIR` there,
  removed on exit); only a native build stays keyed in `<root>/native/<key>`. A task unpacks it into node-local
  `$TMPDIR`, sources `activate.sh` and runs in `$ART/tree`. Needs only `tar` on the node.
- `image` -- an Apptainer/Singularity image, REFUSED by name. Phase 6 (container images) is CLOSED, not
  pending: `uv sync --frozen` from the committed lock already gives a reproducible
  env, and the cluster offers only singularity 3.8.5 as a module. No image code path exists; the refusal is kept.

Not carried: git submodules (`git archive` omits them) -- declare their data in `artifact_paths` from a
checkout that has them, or keep that job on a test layout. Retention keeps an artifact while a queued or
running job submits from `<root>/jobs/<sha>`, plus the newest; `artifact-not-live` otherwise. No build prunes the shared
uv cache: retention bounds it, in a pass that finds no job of the account queued or running.

## Debugging by hand

A human with VPN access may ssh to the login node and read `squeue --me`, `<root>/runs/<sha>/<part>/state.json`, the
`forge-runs/` state files and `~/.cache/lab-forge-<repo>.log`. No tool path does this.

## Cleaning output

`python -m lab_commons.hpc clean --root <remote abs dir> [--dry-run] [--grant <user>] <name>...` (`lab_commons.hpc.clean`)
deletes plain-named directories DIRECTLY under a remote root, through the grant: names match `^[A-Za-z0-9][A-Za-z0-9._-]*$`,
the resolved parent must equal the resolved root, a running job (`squeue -t R %Z`) under any target refuses the whole
call, and each target is verified gone; a residual (e.g. a `.lab-hpc` record dir another account owns) is reported
with its owner, exit 1. Exit 2 is usage, validation or refusal. The caller names `--root` (its Makefile); it is a
narrow door, so an agent allow row for that target needs nothing extra in settings.
