# The forge

The forge (a self-hosted Gitea, or GitHub) is where every verdict lives. A pushed sha that lacks a
`tests/<part>` status is work; a `forge serve` host claims it, runs the suite once and posts the result.
You push, then read `python -m dev_lab.dev.forge queue` or `forge status list <sha>`; a red a CI job produced is
read with `forge ci logs <sha> --failed` ([reading a CI run](#reading-a-ci-runs-logs-forge-ci)). You never run a
full suite to learn whether a sha is green, and you never wait for one to push.

## Parts

- **A part** is one NEED-SET's result for one sha, posted as the commit status `tests/<part>`:
  its state is `forgestatus.state_for` of the part's `lab_commons.outcomes.Conclusion` -- `success` is
  PASS, `failure` is FAIL, `error` (INCONCLUSIVE) is never a settled part -- and `pending` is a claim. The
  record each status is read into is `forgestatus.CommitStatus`. The description is
  `scope=<full|incremental> ran=<n> hands=<part>:<n>,...`; `target_url` links the run record.
- **Parts are derived, never declared** ([parts by need-set](hpc.md#parts-by-need-set)). A test marks the
  resources it needs; its part is that set, named sorted and `+`-joined (`tests/femm+windows`), or
  `tests/base` for none. `base` is always wanted; every part a posted part hands ids to is wanted too
  (`platformparts.derived`). A new tool is a new marker and nothing else.
- **A run** is one execution of one part's tests at one sha; its record is `run-<sha>-<part>-<req>.json.gz`
  (its `platform` key holds the part). An incremental part is its base part plus the re-run ids.
- **A tested tree is never tested again.** Before a producer runs a full part it asks the run-records store for
  a PASS of the same (tree, env key, part) (`dev_lab.dev.verdictstore.lookup`) and, on a hit, posts it on the new
  sha ending `cited from <sha12>: same tree`, the record as its `target_url` -- so a merge smoke, the push to
  integrate/main and a no-op merge cite the PR head's run instead of repeating it (a fifth of hits are re-run as a
  spot check, `workstationverdict.SPOT_CHECK_FRACTION`). Any other tree, env key or part runs. The env key leaves
  out the project under test (`dev_lab.dev.verdictenv`): its VCS version moves with every commit, the tree already
  names its code. On GitHub a new push cancels the superseded run of its own PR (`ci-pr-<number>`); a push to
  integrate/main, the nightly run and a merge smoke are each their own group and never cancelled.
- **Admission** is computed from parts and never stored (`dev_lab.dev.pushgate`): a lane and the
  integration branch need no part; the trunk needs `tests/base` and every part a part hands to, each a PASS
  at scope `full` -- every derived part green. An unreadable forge makes the trunk wait.
- **One reader.** The integration tick, issue readiness and admission all read parts through
  `dev_lab.dev.platformparts.standing`, which concludes PASS, FAIL or INCONCLUSIVE (unsettled).
- An INCONCLUSIVE run is no part and posts nothing. Which ids a part runs is its need-set over the repo's
  `[tool.lab_commons.tests] resources` ([HPC clusters](hpc.md#parts-by-need-set)).

## Producing parts: `forge serve`

`python -m dev_lab.dev.forge serve` is the one call a crontab or harness makes on a producer host. It
takes no mode: EVERY HOST SERVES EVERY CANDIDATE CLASS from one queue ([scheduling](#scheduling)). The rank
decides ORDER and the admission decides FIT; nothing is reserved, lent or preempted.
Each tick it:

1. flushes the status outbox;
2. fetches origin and builds the queue of every derived part ([scheduling](#scheduling));
3. claims in rank order WHILE JOBS ADMIT ([admission](#admission)), posting `pending` for each;
4. runs every claimed local part at once, one thread each (streamed, each claim renewed every third of the
   lease), or advances a cluster run one step ([HPC clusters](hpc.md#runs-on-the-cluster));
5. posts the part with its record attached, and edits its host card;
6. ON THE ONE POLLER of the repo ([one poller per repo](#one-poller-per-repo)): closes landed PRs, prunes
   merged branches and old records, tidies the issues, raises starved parts, keeps one forge issue per
   integration row (prompting the session whose row it is when it writes one, [integration alarm](#alarms));
   it never relocks -- the bound ops host's `[ops.relock]` duty does, on every forge (D139, 2026-12-09);
7. ON EVERY HOST, poller or not, runs the PR review where its declared command can run (a host whose
   `[runtimes]` cannot fill or start it says so once and reads no PR; the head's claim keeps one review
   per head across hosts; a head held over its cap is the integrator's takeover,
   [the review](integration.md#the-pr-review-is-one-shot-advice)).

### One poller per repo

Measured on a 2-core forge host: 9425 API requests in ten minutes, 97% from two cluster login
nodes, the forge at 135% CPU -- five accounts each ran `hpcaccount tick` for seven repos every five minutes, and every
tick re-derived the same repo-wide answers. So the repo-wide poll (step 6) runs on ONE host per repo:

- **The lease is a comment on the hosts issue** (`forgepoller`, marker `poller`): `holder: <card host>` and
  `until: <forge time>`, judged on the FORGE's clock. Accounts on a cluster share no writable file, so the
  forge is the one place every host can read.
- A live lease held by another host: this host claims, produces, advances its runs, reviews (step 7) and
  publishes its card, and polls nothing. Its own live lease: renewed, no read-back. None or expired: written, read back, and the
  host polls only if the read-back names it; racing creators keep the OLDEST lease comment and each deletes
  its own younger one. A lease lives three tick periods (`POLL_LEASE_TICKS`), so a dead holder is replaced
  within fifteen minutes at the default `tick = "5 min"`.
- A race both hosts win costs one duplicate poll, never a wrong answer: every polled step was already idempotent.
- `[serve] poller: <host>` in the serve log names the holder each tick.

What every host still reads, kept small:

- **Issues incrementally**: a `client_for` client keeps every issue in `issues-<owner>-<repo>.json` in the
  outbox and asks only `since=` the forge's clock at its last read (less two minutes); a cold cache reads in
  full once, and an issue the tidy deletes is forgotten by it (`forgepulls.issues`).
- **Statuses of unsettled heads only**: a commit whose every derived part has a settled latest status never
  changes, so its history is kept in `settled-<owner>-<repo>.json` and never asked again
  (`forgesettled`); a claim still reads afresh, so the cache can cost a refused claim, never a duplicate.
- **Every request names its sender**: `User-Agent: dev-lab (<login>@<machine>; <owner>/<repo>)`.

- `forge tick` is the same claim step without producing (`--dry-run` to preview).
- **`--lock [PATH]`: one serve per host.** A second serve on a held lock exits 0 and says so. A bare
  `--lock` is `<forge home>/serve.lock`. The FORGE HOME (`dev_lab.dev.servelock.forge_home`, the one place it is
  named) is `%LOCALAPPDATA%/lab-forge` on Windows, `${XDG_DATA_HOME:-~/.local/share}/lab-forge` elsewhere.
- **A workstation never serves**: only the executors the family binds -- the forge's CI and the HPC
  accounts (the roles the family binds to them, `dev_lab.dev.roles`) produce. the workstation's retired serve verb is
  refused by name with that ruling, and [the workstation deploy](#deploy-a-windows-workstation) deletes the
  retired `lab-forge-serve` Task where an older deploy registered it.
- **The producer argv is declared ONCE**, never typed: `[tool.lab_commons.tests] produce`, the argv after the
  tree's interpreter, carrying `{part}` (`["-m", "dev_lab.dev.verify", "--part", "{part}"]`), read AT THE
  CLAIMED SHA by `platformparts.producer_argv` with the claimed part filled in. It runs exactly that part's
  tests (`verify --part` selects them with one `-m`, `needsets.selecting`) and posts that part. A sha that
  declares no producer, or one never told its part, is not claimed, and the refusal names the key.
- **A local part is judged in a tree at the claimed sha** (`dev_lab.dev.shatree`), as a cluster run is:
  `<main checkout>/.claude/worktrees/forge-<sha12>`, detached at the sha, with its submodules and its own
  `.venv` (`-m dev_lab.dev.dep --bootstrap <tree>`). The declared argv runs there with that tree's
  interpreter, and the tree is removed once the run ends. The serving checkout's HEAD decides nothing about
  what is judged. A tree that cannot be built spawns nothing; the claim is released naming the step.
- **Serve cleans its own storage every tick** (`dev_lab.dev.retention` runs what `dev_lab.dev.retentionplan`
  decides; no cron line of its own). Files are the binding HPC resource, so the rules follow what each thing is
  FOR. One function says what is IN FLIGHT (`retentionplan.in_flight`): a sha a live run file names, a tree a
  queued or running Slurm job of the account works in (`squeue --me -o %Z` at or under `trees/<sha>`), or a sha
  whose run state, tree or `.lab-ci` round stream was touched within `min_age` (being built, or a round
  ended and not yet gathered). "No record yet" is NOT in flight: a superseded or released run is never gathered.
  A round's items all append to ONE file `.lab-ci/<tag>.jsonl` (lines tagged `item`). A tree is kept only while
  its sha is in flight (`tree-not-in-flight`); an unrecorded run's round stream is kept as ONE file
  `runs/<sha>/streams.jsonl` first, where the carry reads it (`hpc.records.stream_sources`), and a re-run re-adds
  the tree from the bare cache. A run kept in the retired many-file shape is upgraded into it (`streams-upgraded`).
  An env, native build or cargo target is kept while an in-flight run or its repo's newest recorded run names it
  in `builds`; an unreadable reference keeps them all, an unreadable queue keeps every tree. A finished run's
  STATE goes when no origin branch tip can carry from it; finished `~/slurm-*.out` and oversized
  `<home>/.cache/lab-forge-<n>.log` (rotated) go too. On a workstation it removes the stale `forge-*` trees of the
  serving checkout. `git worktree prune` and `uv cache prune` follow a pass that deleted something; envs hardlink
  from the shared uv cache (`UV_LINK_MODE=hardlink`). Every deletion is one JSON line (path, bytes, files, rule).
  The file budget is the account's quota, the same reading admission uses as the `files` supply: at `pressure`
  of the block or file quota the kept carry-source runs also go, oldest first (most files first when files
  bind), down to `target`, and a `storage` alarm is raised if still over. The policy is the kit defaults,
  overridden per key by the machine file's `[retention]` table (an unknown or retired key is refused). Preview:
  `python -m dev_lab.dev.retention [--cluster]` is a DRY RUN: one line per path, then per rule paths, MB and
  files, and usage now -> after for bytes and FILES; `--apply` deletes.
- **An outdated kit refuses, never reads empty.** Every `[tool.lab_commons.<table>]` a judged commit declares
  must be one this lab-commons knows (`lab_commons.hpc.declared.KNOWN_TABLES`); an unknown table is refused
  with the remedy -- update the serving checkout -- instead of being read as an absent, empty table. The
  other way round, a RETIRED table (`lab_commons.hpc.retired`) is refused naming its replacement: the
  declaration is older than the kit ([parts by need-set](hpc.md#parts-by-need-set)).
- **PIN + FRESHNESS.** Every repo commits `uv.lock`, and every install -- `dep
  --bootstrap`, a cluster's served venv, a workstation refresh -- is `uv sync --frozen` from the commit's lock:
  a commit's code and its exact dependencies are tested together and identical on every host, and the lock's
  hash keys the served venv. So a RUN judges its environment against the checkout's own lock and nothing
  else: `verify` refuses as STALE only when a git-installed package's commit differs from the one `uv.lock` at
  HEAD pins (`dev_lab.dev.lockpins`) -- never against a dependency's remote tip, which would leave every
  commit locked before its dependency moved without a producible part. The forge refuses (`dev_lab.dev.famtests.lockpin`, in the repo's own suite at the
  checked-out sha; no pre-push row reads the lock) a commit
  that commits no lock, or that holds a requirement below the newest (an upper bound, an exact
  pin, a git rev) with no reason on its line or the comment line above. A reasoned range is the only way to
  stay below latest. Every commit is judged on its pin alone (user ruling 2026-10-22): freshness is ONE party's job, the
  family-bound `relock` executor -- for every repo, GitHub and Gitea alike, the hourly `[ops.relock]` duty of the
  ops host `[roles.<forge>] relock = { host = "<name>" }` names (user rulings D139, 2026-12-09: the ONE relock
  producer, `dev_lab.ops.relock`; GitHub's `relock.yml` is retired), never a serve tick, HPC account or workstation -- relocks `origin/<integration>` LOCK-ONLY
  (`dep --lock-upgrade --lock-only`: no environment of the repo is built; a due render runs under a dev-lab-only kit
  of the new pin) through THE one rolling `pr/relock` pull request (`dev_lab.dev.relock`; user ruling 2026-11-05),
  pushed with the ops host's forge identity (on GitHub its App's installation token, minted per pass). A relock that did not happen
  -- an in-house sibling ahead past `[tool.dev_lab.drift] max_behind` and no relock commit inside it -- is the drift
  census's `relock` finding (`dev_lab.dev.drift.relock_finding`), naming a run of the relock as its door: a run that finds the lock stale again rebuilds it on the current
  integration tip and force-pushes it with a lease, so at most one relock PR exists and it carries the newest
  resolution. In-house siblings (a git source following a line) move at the next tick; third-party moves (index
  packages, the Rust toolchain, the uv pin) wait for `[tool.dev_lab.relock] third_party_every` (default `1 day`),
  and an in-house relock before then moves only the sibling names. It merges like any other, and its parts run only
  the tests whose footprint imports a moved distribution (`dev_lab.dev.lockreach`); a lane takes it with `forge sync`. Every open PR head into integration
  carries ONE lock status, `lock/lag` (`dev_lab.dev.forgeheadgate`): `failure` when its `uv.lock` does
  not render from its own `pyproject.toml` (`dev_lab.dev.lockcheck.unrendered`, `uv lock --check`, once per head
  sha), or pins a floated sibling past the lag window (`dev_lab.dev.locklag`). It is an alarm, never a gate. A PR
  never chases the lock: a lock behind its siblings' heads but within the window is the
  relock pull request's to carry. By hand, one
  upgrades through the door `<venv python> -m dev_lab.dev.dep --lock-upgrade
  [ROOT]` (`uv lock --upgrade` under the same reasoned-hold rules, then a frozen sync of that checkout), then
  fixes, tests and commits. A
  resolution that cannot run (the network is down) refuses with its diagnosis; a deletion is never judged.
  The same relock keeps every other pinned input at the newest (`dev_lab.dev.lockcheck.FRESHENED`): a
  `rust-toolchain.toml` below the newest stable, and dev-lab's uv pin (`src/dev_lab/dev/uv.toml`, THE uv that writes
  every family lock and that host deploys install) below the newest uv release tag (user directive 2026-11-05).
  A relock raising the uv pin is written BY the new uv, and every lock by the pinned one: a host whose uv is
  another FOLLOWS first (`dev_lab.dev.uvfollow`) -- `winget install --id astral-sh.uv
  --exact --version <version>` for a WinGet install, `uv self update <version>` otherwise, retried as a network
  verb -- and only when that cannot land is the lock refused naming why, never written by the old uv.
- **The HOST refreshes a served repo before its forge runs; a repo never updates itself** (incident 2026-10-13:
  a repo venv whose old `forge serve` exited 2 every tick could never run the code that would update it). A
  cluster account's one cron line runs `python -m dev_lab.dev.hpcaccount tick <repo>...` from the dev-lab checkout,
  which checks out each at its deployed ref and serves it only from an environment built for its inputs -- a Slurm
  prep job builds one whose inputs moved, never the login node (`dev_lab.dev.hpcaccount.tick`, ONE-LOGIN-POLLER). A
  repo whose refresh fails -- dirty, diverged, its environment not yet built -- is released for that tick with its reason, and the other repos are still served. The
  ref is the integration branch, not the trunk: a kit following the trunk would refuse the integration commit
  that adds a table, and that commit could then never reach the trunk.
- **The producer exit contract** (`dev_lab.dev.producer.ProducerExit`): `0` PASS, `1` FAIL, `2` refused
  argv, `3` INCONCLUSIVE (claim released `error`, not re-claimed), `4` UNREACHABLE (released, open again next
  tick); anything else is a crash. A consumer runner maps its own verdicts onto these codes.
  A box with no room for the producer is capacity, never a verdict: it exits `4`, so the claim goes back to
  claimable naming the holder; an exit-3 release already posted stays settled (it cannot tell no room from
  a run that wrote nothing), so such a head waits for its ref's next push or a human re-run.
- **A full tier runs only inside this producer.** Anywhere else it refuses and names the remedy: push.

### Deploy a Windows workstation

The counterpart of the cluster's `python -m dev_lab.dev.hpcaccount deploy`, and the complete runbook for a JMAG
workstation: run once per box, in PowerShell, as the user who works there. It declares the box and keeps its
checkouts current; it never serves a merge's parts. A workstation that never runs
heavy compute deploys the `light` role instead: [adding a forge workstation](adding-a-workstation.md). A person's
heavy JMAG work is declared on the box's ledger (step 8), and a local run takes only what lies outside it.

**1. Prerequisites.**

- Logged on as the user who works there: JMAG's COM classes and license are theirs.
- `git` (`winget install --id Git.Git -e`) and `uv`
  (`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`) on `PATH`; with
  `workstation` declared also `node` and `codex`; with `jmag`, JMAG-Designer installed (its installer registers
  `designer.Application` and `scheduler.JobApplication`). The deploy probes each and refuses everything missing
  together, each with its remedy.
- Disk: the deploy checks none. Each repo is a SERVE checkout plus its own `.venv` at
  `%LOCALAPPDATA%\lab-forge\repos\<repo>`, beside the serve lock and log; it is derived, never configured, and
  never one of your dev checkouts. Check the drive first (`Get-PSDrive C`), leaving
  room for JMAG's own scratch.
- The registry role: this machine's entry in the synced `hosts.json` carries role `"forge"`, and
  it is synced under this user's OneDrive sync root (`Sync/workstation/jmag-job-system/hosts.json`, found from `OneDriveCommercial`, `OneDrive` or `OneDriveConsumer`, never declared); see the rule below.

**2. dev-lab serve checkout and bootstrap**, cloned straight to where the deploy keeps it:

```
$D = "$env:LOCALAPPDATA\lab-forge\repos\dev-lab"
git clone -b integrate/main <forge>/dev-lab.git $D   # sign in once; Git Credential Manager stores it
cd $D
uv sync --frozen                                     # the venv from the commit's lock
```

**3. The forge credential**, from that checkout (its `origin` is on the forge):
`.venv\Scripts\python.exe -m dev_lab.dev.forge auth login`, then `... forge auth status` ([credentials](#credentials)).
The deploy only asks `git ls-remote` with prompting off, so it never reads or prints the credential, and with
none stored it refuses naming this step.

**4. Deploy, dry run first.**

```
.venv\Scripts\python.exe -m dev_lab.dev.workstation deploy --forge <forge> --repos <repo>,... `
    --capabilities workstation,jmag:4 --dry-run
```

Read every action and the machine-file diff, then run it again without `--dry-run`. A second run changes
nothing. In order, it:

1. probes the prerequisites above;
2. clones each repo, and always the dev-lab kit, into `<forge home>/repos/<repo>` at `--ref` (default
   `integrate/main`), or
   fast-forwards an existing clean checkout. A dirty checkout is refused;
3. bootstraps each `.venv` (`-m dev_lab.dev.dep --bootstrap`) where it is missing or the checkout moved, and
   installs each repo's hooks where they are not live;
4. merges into `~/.config/lab-commons/config.toml`: `[capabilities.<name>]` (`jmag:4` is `seats = 4`; a `jmag`
   row also gets `in_use = { process = [...] }`, step 7); a present `[serve]` is removed, never written (a
   workstation never serves a merge's parts). It writes no `[reserve]`:
   nothing is reserved for the person at the box (step 8). Every other table, key and comment is kept;
5. deletes the retired `lab-forge-serve` Task where an older deploy registered it; nothing on the box ticks.

A workstation declares no `[deploy]`: nothing moves its checkouts between deploys except the user.

**5. Which capabilities to declare.**

- `workstation` alone: a developer box with the live checkout and the agent kit; it owes no JMAG seat.
- `workstation,jmag:<N>`: a JMAG box. `N` is the JMAG seats it may run at once -- concurrent SOLVES (`jam.exe`
  / Scheduler jobs), never open Designers (user correction 2026-10-16); a `jmag` part needs one.

**6. The machine file a JMAG workstation ends with** (four seats):

```toml
[capabilities.workstation]

[capabilities.jmag]
seats = 4
in_use = { process = ["jam.exe", "jam_c.exe", "jam_intel_mpi_b.exe", "jam_intel_mpi_c.exe"] }
```

**7. A seat is measured like a core** ([box resources](box-resources.md), rule 2). `in_use` names the JMAG
solver images (`workstationfile.JMAG_SOLVER_IMAGES`, the `jam` kernel family; not `execsolver.exe`, which launches
`jam.exe`, nor `scheduler.exe` or `designer.exe`), so a solve a person starts from Designer or the Scheduler is
a seat taken though no ledger claim holds it. Free JMAG seats are
`seats - max(held by ledger claims, jam processes running)`: with the file above a local run takes up to four
JMAG seats, one while the person runs three solves, none while they run four or more. An unreadable process table, or
a `supply` probe that cannot say, lends no seat and the refusal names why. `[reserve] cpu_margin` (default 1
core) and `mem_margin` (default 0.10 of memory) are OS HEADROOM, kept free above what the OS shows in use so the
machine stays responsive; they are not a reservation for people and deploy leaves them at their defaults.

**8. People and sessions declare their use**. Nothing on the box is reserved for a
person by configuration. Before heavy work -- a JMAG study, a long Designer session, a sweep -- the person (or an
agent session) declares what it will use, for how long, as an ordinary claim on the box's ONE ledger:

```
python -m lab_commons.box claim --cpu 8 --mem-gb 32 --seat jmag=2 --wall 4h --why "motor study, Designer"
python -m lab_commons.box claims          # every claim on this box: id, owner: why, cpu, memory, seats, time left
python -m lab_commons.box release <id>    # done early: give it back now
```

No process runs under the claim. It is owned by the person (`<user>: <why>`), lives until its `--wall`
(`<n>[s|m|h|d]`, at most 7 days) or `release`, and is reaped at its deadline like any dead holder. Every other
run then uses only what lies OUTSIDE all declared claims: one that would not fit beside the claim waits
`not admitted`, and the refusal names the person's claim and its deadline. Use nobody declared still counts as
a safety net -- running solver processes are seats taken, measured cores and memory are busy -- via
`max(held, observed)`, so forgetting to declare never hurts the person; declaring is the primary path because it
also covers the work the person is ABOUT to start.

**9. Verify.** Re-run the deploy: a second run changes nothing, and its `[task]` step reads `none installed`.
Where a sha stands is read from the forge, from any machine: `python -m dev_lab.dev.forge queue`.

**Which workstation may deploy is declared in ONE place**: the synced workstation registry `hosts.json`
(`{"hosts": [{"name", "computer", "roles": [...], ...}]}`), found per machine under this user's OneDrive sync root (`Sync/workstation/jmag-job-system/hosts.json`, found from `OneDriveCommercial`, `OneDrive` or `OneDriveConsumer`, never declared). Its entry is the one whose `computer`
equals `COMPUTERNAME` (case-insensitive), else the one whose `name` does. `workstation deploy` refuses with no
registry found (naming where it looked and the OneDrive sync to do), and on a host whose entry lacks role `"forge"`, naming the registry and the role to add.
The cluster serve (`lab_commons.hpc`) does not read the registry.

## Claims

- A claim is a `pending` status: `claim machine=<m> login=<forge login> until=<UTC> hpc=<cluster>/<account>|-`.
  The owner is machine + login + hpc, so two login hosts of one account are two claimants.
- A status post is not compare-and-swap: after posting, the claimant re-reads and the earliest live claim
  (lowest status id) holds; every other claimant stands down.
- `until` is the forge's clock plus the lease. Only the owner renews; a lapsed claim is retaken by any host
  that admits the part.
- **Progress travels on the claim**: the owner re-posts ` -- building`, ` -- queued 3/93`,
  ` -- running 40/93 done 12/93`, ` -- publishing`, cut to the forge's 140 characters.
- **NEWEST-HEAD-ONLY: a coalesced ref's run loses its pending tasks the tick its ref moves on, never a started one**
  (`dev_lab.dev.forgerun`). For a class in `Schedule.coalesce`, a run whose sha is no
  longer its ref's tip has every not-yet-started task withdrawn (`scancel --state=PENDING`); its started tasks run
  to the end under a ` -- draining` claim, the tip waits behind it, and the tip's run carries what they finished.
  Then it is released as superseded naming the tip, with one alarm. Only a deliberate stop (`hpc.run.cancel_run`)
  kills a started task. Only a run already
  `publishing` its gathered record finishes. A ref of any other class is tested at every pushed sha: its run
  finishes and posts on its own sha, and the newer pushes are tested after it.
- **Carry what no change can reach** (`dev_lab.dev.forgecarry`, `dev_lab.dev.footprint`). Each test
  file's FOOTPRINT is derived at the judged sha: itself, its conftest/`__init__` chain, its transitive in-repo
  imports (candidates, so an added shadow counts), `pyproject.toml`/`uv.lock`, the declared `everywhere`
  globs -- and EVERYTHING when a module in it reads the repo by path (`__file__`, a repo-path literal,
  `subprocess`, `import_module`, ...) without a declared `reads` entry:
  `[tool.dev_lab.carry] everywhere = ["rust/**"]`, `[tool.dev_lab.carry.reads] "tests/x.py" = ["docs/**"]`.
  A test's outcome at A stands at a descendant B when no path in `git diff --no-renames A B` is in its footprint.
  - PER OUTCOME on a cluster run: B's run takes every such outcome its 3 nearest ancestor runs OF THE SAME PART AND ENV
    hold -- records, folded rounds, and the streams a superseded run's last round left -- and submits only the
    rest. The record's `carried` maps each id to the sha it RAN at; the part reads
    `scope=full ran=<run here> ... kept=<sha12>:<n>`, never counting a carried outcome as run.
  - PER PART (a class tested at every sha): every test file at A carries and no test file is added -- the run
    finishes and its part is also posted on the tip as `... carried from <sha12>: docs-only`.
    No ancestry, a malformed declaration, or a tip already settled: no carry.
  - DOCS-ONLY-CARRIES (`forgecarry.docs_only`): a head PER PART-equivalent to the nearest
    tested or running head of its first-parent history -- memory written after the code commit -- is never claimed.
    Settled there: the verdict is posted on it `carried from <sha12>: docs-only`, no job. Running there: it waits
    `waiting behind <sha12> (docs-only: ...)`, that run is never superseded for it, and its result carries when it
    lands. An untested code head in between makes the diff reach a test, so the head runs. The PR review of such a
    head is carried the same way: the earlier head's review stands and no command runs.
  - DATA-ONLY WAITS (`forgecarry.data_only`): a head whose diff holds no source (Python, Rust), no `ALWAYS` path and
    no `everywhere` glob but that a whole-tree read (`reads = ["*"]`) still reaches is not equivalent -- it WAITS
    while its source runs, then runs carrying every outcome its diff cannot reach, instead of running beside it
    and carrying nothing. Measured: consumer-a `a3b326d0a829` (docs(memory)) ran beside its running
    parent with `carried 0`; 427 of 5124 test files there reach a memory path through declared `"*"` reads.

## Scheduling

One work queue, derived from git and the forge every tick and never stored. Each candidate is a part a ref's
newest commit lacks, or a request status on a served head.

- **Candidates** (`forgeschedule.candidates`), the same on every host: the integration branch
  (`integration`), every open PR into it (`pr`), every other origin branch the ONE CLASS RULE names
  (`classes_by_ref`, ordered, first match: `feat/*` and `fix/*` are `feature`, `lane/*` is `branch` by
  default; a branch no pattern matches is not served), and every request those heads carry (`request`: ONE
  `pending` commit status in context `request/<producer>` on the head, its description the asker line
  `asked by <user>; paths a,b; until <iso>`, continued past the forge's limit; the producer is declared at that
  sha under `[tool.dev_lab.requests.<name>]` with `argv`, its need-set `needs` and its size `cpu`, `mem`,
  `wall` (an unsized row is refused), admitted like a part, claimed and settled in the same context --
  `dev_lab.dev.forgerequest`). Publish one with `forge request <producer> --sha <sha>` or `forge try <paths>`.
  PROPOSED (consumer system-level D9): `forge request case --sha <sha> --case <id> [--select <a,b>] --seat
  <account> [--run]` runs the repository's own case entry, declared as `[tool.dev_lab.requests.case]` (its `argv`
  ending where the case id goes, plus the `outputs` it writes), on the research seat it is pinned to, as one
  lab-commons array item (`dev_lab.dev.casestep`); its record and packed outputs read back with `forge records`.
  Each publisher refuses a sha origin does not serve, that commits no `uv.lock`, or that no served ref heads;
  asking again overwrites the record in place. A host runs a request off origin's integration branch and trunk only for a
  login its machine file lists in `[requests] authors` (the login the forge recorded posting the request); it
  waits, named, while a git source of its lock or submodules is unreachable here, and its PR is told once after
  `request_unadmitted`. Its verdict (`success`, `failure`) overwrites the request status, naming the host and
  its record. When a PR head moves on, the poller carries each request still waiting unclaimed or failed onto
  the new head, and settles an unclaimed one past its deadline -- or, undated, past its class's `starve_after` --
  `error` (`dev_lab.dev.forgerequestreap`). A seat's request run whose head moved on, landed or is gone is cancelled
  and settled refused at its commit, naming the tip; `forge run supersede --ref <ref>` settles the requests on a
  ref's earlier heads too (`dev_lab.dev.forgesupersede`). A
  ref's tip is one candidate per
  part it needs (`base`, and every part its posted parts hand to). The same rule names those
  children ([the integration branch](integration.md)).
- **Value** is `base[class] + boost + aging_rate * wait_hours`; a claimer takes the highest
  `weight[repo] * value / expected_cost` (weighted shortest job first). Aging grows without bound, so no
  class starves forever.
- **Order on a scarce host** (`compute.model.rank`): a host's `[priority]` first, then
  a candidate the user boosted, then the `served_first` classes strictly in their order (`integration`, then
  `pr`), then every other class by score. Within an `oldest_first` class (`pr`) the OLDEST sha goes first, not
  the cheapest -- G is the only Windows forge host, so a PR never waits behind a lane or a newer PR. A `pr` head
  is coalesced (`Schedule.coalesce`): one PR session holds at most one run per part in flight, and a child's
  coalescing reads only ITS OWN commits, never the integration run it branched from.
- **Cost** is the repo's last measured run (`lab_commons.compute.learned`), in core-hours on a cluster and
  wall-hours on a box; unmeasured work costs `prior_cost`.
- **Priority is a forge label** on the PR or issue: `priority:user` adds the declared boost, `priority:<n>`
  adds `n`.
- **The current merge batch goes first.** The integrator's own pull request is the integration branch's next tip
  (`dev_lab.dev.forgebatch`; the oldest where two are open): it is claimed before every other PR, and while it waits
  for cores on a seat
  the other branches give back their tasks that have not started. No label is put on it; `priority:user` goes first.
- **Budgets.** A cluster charges each run's core-hours to its ref; a ref at its class's `daily_budget` (core time)
  is not claimed. A box meters no core-hours.
- **Admission** decides FIT; rank only decides ORDER ([admission](#admission)).
- **Starvation.** A candidate waiting past its class's `starve_after` raises a `starved` alarm naming
  it, its wait and its blocking reason -- for a job that does not fit, the resources it lacks.

The numbers are data, `[tool.lab_commons.schedule]` over the family default
(`lab_commons.compute.model.Schedule`), overridden key by key -- except `classes_by_ref`, an ordered rule a
declaration replaces whole. Every class the rule names must be valued in `classes`:

```toml
[tool.lab_commons.schedule]
classes = {integration = 100, pr = 60, feature = 45, branch = 30, request = 20}
aging_rate = 10                                    # value per hour waited
starve_after = {integration = "6 h", pr = "12 h", feature = "18 h", branch = "24 h", request = "48 h"}
daily_budget = {}                                  # class -> core time one ref may use per 24 h ("200 h")
boosts = {"priority:user" = 1000}                  # label -> value; `priority:<n>` adds n
classes_by_ref = {"feat/*" = "feature", "fix/*" = "feature", "lane/*" = "branch"}  # ordered, first match
coalesce = ["integration", "feature", "pr"]       # one run per (ref, part) in flight; the tip waits behind it
served_first = ["integration", "pr"]              # served strictly before every other class, in this order
oldest_first = ["pr"]                             # ordered by age, not score
request_label = "forge:request"                   # read only to refuse and drain a request issue
prior_cost = "4 h"
request_unadmitted = "6 h"
```

Every duration carries its unit and is read once by `lab_commons.quantity`; a retired key (`prior_cost_h`,
`starve_after_hours`, `daily_budget_core_h`, `request_unadmitted_hours`) is refused with its new line.

### HPC account affinity

`dev_lab.dev.forgeaffinity`. A few cluster accounts are the DEFAULT producers of a repo's
verify parts: they hold the warmest venv and caches for it. Each says so ONCE, on its own deploy table -- the
`[deploy] repos` row of that repo in its machine file:

```toml
[deploy]
repos = [
  { name = "<repo>", url = "https://<forge>/<owner>/<repo>.git", ref = "integrate/main", verify = ["tests/*"] },
]
```

To hold the verify accounts to some branches for a while, say so in the allocation record, never in the account file:
`python -m dev_lab.dev.hpcaccount allocate --until <utc> --claims <word> ...`. Until that time they start tests of
these branches only; runs under way finish, every other part waits and names the key that holds it and the end, and the
narrowing lapses by itself. The shares and assignments of the record stay. The words replace every claim before them;
`--claims` with no word ends them now, and `allocate --show` prints those in force with their end.

| Word | Record key | Holds |
|---|---|---|
| `<account>/<repo>=<branch>` | `<account>/<repo>` | that account, in that repo |
| `<account>=<branch>` | `<account>` | that account, in every repo |
| `/<repo>=<branch>` or `*/<repo>=<branch>` | `*/<repo>` | every verify account, in that repo |
| `<branch>` | `*` | every verify account, in every repo |

The first row that names an account and repo decides alone. Repeat a key to give it several branches. For `<branch>`
write `#<PR>` to name a pull request's branch (read in `<repo>`, else in the checkout the command runs in, which it
says), or `none` to start no test at all. `<repo>` is a `[family_repos]` name. Git Bash rewrites a leading `/` into a
Windows path: write `'*/<repo>=<branch>'` there.

Its tick reads the row and publishes `verify` on its host card (`verify first: tests/*`), so every other seat learns
the affined accounts from the cards it already reads. No account name is written in dev-lab.

On a cluster seat only (a workstation and a request are never gated):

- An affined seat orders a covered part before every other candidate and claims it at once. This is OR'd into its
  `[priority]`, which stays as each machine file declares it.
- Any other seat (the research accounts) never claims a `tests/<part>`: it waits as
  `deferred to the verify accounts`, and when no live affined card covers the part as `deferred to the verify
  accounts: no verification seat live for tests/<part>`. That is the claim side of the no-borrow rule; the rule
  and its one opt-in (`allocate --borrow verify->research`) are stated once in
  [hpc.md](hpc.md#grants-the-machine-file). A deferred part is not idle work, so it raises no idle alarm.

Picking it up: the code arrives with each seat's dev-lab rebuild on its cron tick. The `verify` key arrives when it
is added to the affined accounts' own `[deploy]` rows. Until then no card declares an affinity, and a research seat
claims no part: every part waits for a live verification seat.

### Admission

A tick walks the ranked queue and claims each candidate that ADMITS (`compute.admission.admit`): its needs are
present here and its demand fits `supply - running`. A job that does not fit is skipped and a smaller,
lower-ranked one is still claimed, so several parts run on one host at once.

- **Demand** is what the part's last run measured (`compute.learned`, keyed by part). A box part is admitted at
  exactly what it then DECLARES to the box (`compute.learned.box_demand`: the cores it kept busy and its peak
  memory with headroom; unmeasured, its SELECTION `compute.learned.selection_gb` -- the arithmetic a verify
  selection reads too: one worker per id the commit's parts hand it, up to `PART_WIDTH`, each at the worst
  learned peak of the files its need-set's latest forge record ran (`part_files`) with headroom, never under
  the per-task floor, never the whole box; the width is `compute.learned.fit_width` -- narrowed to the box's
  FREE cores and the workers its FREE memory holds at that price, never under one; one seat of
  each tool it needs), and
  its producer runs in the box at that claim -- its pytest `-n` IS the declared cores (the box's
  `LAB_COMMONS_BOX_CPU`, `dev.verifybox.claimed_width`) -- holding against the
  capacity it was sized by (`box run --capacity`; [box resources](box-resources.md)). A cluster part asks what its last Slurm run measured.
- **Supply**: a cluster account's standing (every grant, cpu and memory, QOS submissions); on a box, what its
  ONE ledger can still admit (`compute.probe.box`): its capacity after the `[reserve]` OS headroom (`cpu_margin`,
  default 1 core; `mem_margin`, default 0.10 of its memory) less every claim on it -- each producer serve runs,
  each interactive `verify` and each claim a person declared (`box claim`) alike.
- **Running**: each cluster run in flight here at its learned demand, and each part this tick already claimed.
- **Two parts of one sha** are never claimed by one box in one tick: each is judged in its sha's tree.
- A job that does not fit waits `not admitted: lacking <resource>`; when every live host serving it says so,
  `forge queue` shows `no host admits it -- <host> lacking <resource>; ...`.

A host serving several repos weighs them in its machine file: `[schedule] weights = {"owner/name" = 2.0}`
(absent = 1); `[schedule] tick` (default `"5 min"`) is what its card is judged stale against.
`[capabilities.<name>]` declares a resource it has beyond its OS (`seats` = its concurrency, the one number
no probe reads); a checked tool is present only where its check passes, and the card shows each verdict with
its evidence ([HPC clusters](hpc.md#parts-by-need-set)).

## The queue

```
python -m dev_lab.dev.forge queue [--json]
```

The one status command, from the forge alone, on any machine with a forge credential. It fetches origin and
prints the queue (class, value, cost, score, wait, blocking reason), every run in flight with its owner and
progress, every host card (stale flagged), every starved candidate, and every undeclared origin branch idle past its grace (`deletable`, `delete` or `stale`;
see [pruning origin](branch-set.md#pruning-origin)). It posts nothing.

- **Blocking reasons**: `no host serves it`, `no host provides <resource>` (no live card has every resource
  the part needs), `over budget: <ref> used X of Y core-h in 24 h`,
  `not admitted: lacking <resource>`, `no host admits it -- <host> lacking <resource>; ...`,
  `the tree of <sha12> is producing another part here`, `no host can produce it: <undeclared key>`.
- **Host cards** (`forgehosts`): each serving host edits one comment on the ONE `forge hosts` issue: who it
  is, its OS, its `supply` (what the tick admitted against), cluster facts (partitions, quota, QOS), its
  last tick, what it holds, what else `running` on it (each box ledger claim), and why each candidate it saw
  waits. A card key this version does not declare is not read. A card older than three of its own ticks is stale.
  A cluster seat's card (`<cluster>/<account>`) is read only where the family's roles binding binds a role of the
  repo to that account's grant (`forgehosts.serving_cards`): any other seat -- a research account -- is no supply,
  no fleet alarm and no admission, and the queue lists it under `unbound seats` with `forge hosts retire <host>`.
  A box's card is judged by its tick alone. The issue is the OLDEST carrying
  the hidden `forge-hosts` marker (or the title), read off the issue cache in every state; a failed lookup, or a
  listing showing fewer open issues than the repository counts, refuses with an ALARM line and opens nothing.
- **Issue hygiene** (`forge tidy [--dry-run]`, run by `forge serve` on the repo's poller every tick): the rules and
  their defaults are in [issues](issues.md#issues-never-rot). It says so in ONE comment on the hosts issue.
- `compute.model.rank` is the one pure ordering rule; an optimizer replaces it without touching I/O.

### Watching a sha, and cancelling its stuck tasks

`python -m dev_lab.dev.forge watch <sha>... [--deadline-minutes M] [--stream]` only reads: it prints each
`tests/<part>` change until the first listed sha has every part final (exit 0 green, 1 red) or the deadline
passes (exit 3). It is a read on request: a session hears its pushed PRs through the machine PR watcher
(`dev_lab.dev.forgefeed`, [how a task hears the forge](forgefeed.md)), which the push doors name, and no `Stop` hook waits on a pushed head.

`python -m dev_lab.dev.forge cancel-stuck <sha> [--factor N] [--bound-minutes M]`, run in the repo's checkout,
scancels only the full sha's `run-<sha12>-<part>` tasks that are busy (90 % CPU or more) with no new test line in
their stream for longer than `N x` the longest measured duration of the shard's tests (the learned `durations`
every host prices from). A shard holding an unmeasured test is floored at `M` minutes, named `unmeasured` in the
output. Every other task of the sha is listed as healthy; no other job is cancelled.

### Reading a CI run's logs: `forge ci`

A part a CI job produced (GitHub Actions, or Gitea Actions where the forge serves its Actions run API) says only
why it is red in one line; the cause is in the job's log and in the verify log the job uploaded. Both are read
through the forge door, READ-ONLY (never a re-run, a cancel, or a token taken from git's
store by hand):

```
python -m dev_lab.dev.forge ci logs <sha|branch|pr:N|run:ID> [--failed] [--job <name|glob>]... [--tail N] [--grep RE] [--out DIR]
python -m dev_lab.dev.forge ci artifact <sha|branch|pr:N|run:ID> [--name <name|glob>]... [--tail N] [--grep RE] [--out DIR]
```

- `logs` lists every job of the ref's runs with its conclusion; with `--failed` (failure, cancelled, timed out) or
  `--job`, each selected job's WHOLE log is written under the checkout's output directory
  (`<output>/<yy>/<mm>/<dd>/ci/`, or `--out` inside it) and only its last `--tail` lines (default 40, after
  `--grep`) up to the failed step's first `##[error]` are printed (`--until end`: the log's end, which on GitHub is
  post-job cleanup), timestamps and colors dropped. With no selection it lists the jobs and the run's artifacts.
- `artifact --name verify-log-*` downloads the part's uploaded verify log, unpacks it there and prints the tail of
  each `.log` in it -- the real pytest failure.
- `forge status show <sha>` names this door under a red part whose target is a CI job. No credential refuses naming
  `forge auth login`; a token the forge refuses names the Actions read permission it lacks.

## Alarms

`forgealarm` writes one JSON line `{"event": "lab_commons.forge.alarm", "kind", "repo", "subject", "body",
"delivered", "repeat"}` to stderr for: `auth` (a credential `GET /user` still refuses after a verified provider refresh, or none stored -- a 401/403 whose credential authenticates or refreshes is never an `auth` alarm; [why](#a-refused-credential-is-preserved-unless-provider-refresh-is-verified)), `lease` (a lease lost or not
renewable, orphaned jobs), `run` (a cluster run that cannot advance), `idle` (an account idle with work
pending), `starved`, and `integration` -- not a failure but a PROMPT: on EVERY host each tick derives the
integration queue and raises one alarm per row that asks for action (a READY lane, a PROMOTE-able tip, a
BLOCKED red to route), keyed by state, branch and tip, so a new row is delivered at once
([the integration branch](integration.md#waking-the-integrator)). The same host raises origin's branch hygiene:
`pruned` (the merged branches it deleted, or a prune that failed) and `stale-branch` (unmerged branches idle
past the grace, never deleted; see [pruning origin](branch-set.md#pruning-origin)). The machine file's
`[alerts]` table (telegram, email, webhook) delivers them; one `(kind, repo[, about])` is delivered at most
once per `[alerts] repeat` (a duration such as `"6 h"`) (absent: 6) -- the receiver's decision, so it lives in the receiver's machine file.
Every alarm is one structured notice (`dev_lab.supervise.notice`) written once as Markdown: its first line is
the severity in words, the host, and what is wrong (a metric's value against its threshold); then the action,
the context (repository, PR, branch, commit, run, service, since/last) and the remedy. The agent hook and the
email's plain part carry that Markdown; Telegram and the email's HTML part render it. The host is
`[notify] host_label` in the machine file (absent: the hostname).

## A review judged on its own host: `forge review judge`

A repo whose review the family binds to a host (`dev_lab.dev.roles`) is reviewed by an isolated judge
host and never by `forge serve` (one mode per repo). Nothing runs on the forge's CI for it: the judge host
runs `python -m dev_lab.dev.forge review judge --url <repo web url> [--token-file <path>]`
on a timer. For each head called due it fetches the head itself into a bare, blobless repository (no checkout,
no hook, no submodule: nothing the head carries runs), builds the bundle, verifies it against the forge's own diff
and merge base, reads the declaration fresh from the integration branch, and posts one verdict per head as its own
identity. The mechanism is the module docstring of
`dev_lab.dev.forgereview_bundle`.

## Records and the outbox

- **Statuses wait in an outbox** (`forge/outbox/` under the main checkout's `output` storage kind -- `output/` unless
  the machine binds it, [storage](storage.md)) until the commit is on origin.
  `python -m dev_lab.dev.forge publish` posts what is reachable; `verify` and every tick flush it too.
- **Run records are attachments** of one closed issue titled `run records`, never refs.
  `python -m dev_lab.dev.forge records list|prune [--keep-trunk N] [--dry-run]`; prune keeps every origin
  tip and the newest N trunk commits.
- `python -m dev_lab.dev.platformparts post <run-record>` turns a record into its part.
- `python -m dev_lab.dev.forge route <record>` files the record's reds as `area:<name>` issues
  ([issues](issues.md#reds-are-area-issues)). `[tool.dev_lab.forge.owners]` maps an area name or a
  branch glob to gitea usernames (`jmag = ["alice"]`, `"lane/*" = ["bob"]`); each matching owner is
  @-mentioned in a `cc` line closing the issue body. No table, no mentions; a malformed name is refused.
- A run's declared outputs travel separately, through [the artifact store](artifacts.md).

## The native follows the tree (PROPOSED)

A shared venv's native extension was built from whatever the trunk was at its last bootstrap, so after every Rust
land it is stale: verify refuses it (`buildidentity.refusal`), a production verb crashes on a symbol the old binary
lacks, and a seat that never builds native (a source-only lane) has no door. What exists already: the build
identity (`dev_lab.dev.buildidentity`, a hash of the native's tracked inputs and of each file outside its workspace
that the binary holds, stamped into its `.dist-info`) names which binary a tree needs; `nativelane` publishes a
Python-only env when a seat does not build; `nativescope` admits a targeted run that imports no native.
`nativewheels` is for EXTERNAL users -- GitHub runners, trunk-keyed rolling releases, one version per name -- so it
cannot key a binary by tree and a Gitea repo cannot render it.

The smallest complete path, keyed by the identity that already exists:

- **Switch.** `[tool.dev_lab.native] prebuilt = true` in the repo's `pyproject.toml`; absent, nothing changes.
- **Publish.** After the native part (`tests/rust`) passes at an integration tip, the forge serve host that produced
  it runs `python -m dev_lab.dev.nativeprebuilt publish`: it builds each declared native's wheel from the clean tree
  (cargo `--locked`) and attaches it to the records home as `native-<identity>-<sha256[:16]>-<wheel>.zip` (a wheel
  is a zip; Gitea refuses a `.whl` attachment). The identity is the key, the digest is checked on fetch. One host per platform the seats run on publishes (today Windows).
- **Fetch.** `dep --sync` / `--bootstrap` (and so `venvfollow`, which runs it) asks for a fitting wheel of each
  declared native whose stamp is not the tree's. With all of them it syncs the Python env without the natives,
  installs the wheels into that env and stamps them; each carries a `BUILD_SOURCE` marker so the env key and verify
  judge it as that tree's build. Wheels are cached under `.venvs/prebuilt/<identity>/`.
- **No wheel yet.** A native-capable seat builds locally, as today. A no-build seat publishes the Python env and
  hears `NATIVE-PREBUILT-ABSENT`, naming the door: push and read `tests/rust`, or ask the CC to publish.

Built: the fetch side (`dev_lab.dev.nativeprebuilt`, `_dep_bootstrap.in_phases`), the publish verb, and its
automatic run: the serve host's producer, after a `tests/rust` PASS at the integration tip, publishes from that clean
tree before removing it (`nativeprebuilt.after_pass`), only an identity not yet held for its platform -- so a Rust
tree change publishes once and any other land rebuilds nothing; a failed publication is said, never a changed verdict.
Open for the receipt: (2) a retention row for `native-*` assets (they are not run records, so `forge records prune` keeps them -- keep the
newest N identities); (3) `venvfollow` keying its staleness by the native identity too, so a Rust land alone (no
`uv.lock` move) starts a follow -- today a seat follows at its next `dep --sync`.

## Issues and pull requests: the door

Agents read and write the forge only through `python -m dev_lab.dev.forge` (`FORGE-THROUGH-THE-DOOR`);
no `gh` or `tea` binary is needed.

- Verbs: `issue list|view|create|comment|close|label|lock|claim|status|comments`, `issue comments-since ISO8601`,
  `issue view N --comments [--since ISO8601|--last K]` (the thread, oldest first, every page), `issue comment-view ID`,
  `pr list [--state open|closed|all] [--head B] [--limit N]` (`#N [state] head -> base  title  url`, every page read), `pr create|view|close N --reason R` (the reason is commented first; no branch is deleted), `status post|list`. Every verb takes `--json` and returns the same shape on either forge.
- The board (D410) is named, never numbered (forum PASS 2026-12-17, D656): `board` stands for the issue number in
  `issue comment|view|lock` and `issue view board --comments`, resolved to the ONE open issue labeled `board`; post
  with `forge issue comment board --body "<text>"`. Zero or two such issues refuse naming the label door, and a post
  on a retired board is refused naming the live one (`BOARD-IS-RETIRED`). `issue lock <N|board>` locks an issue
  through the same call the rollover uses (`dev_lab.dev.boardroll.lock`); a refused lock exits 1 with its
  `NOT LOCKED` line. There is no unlock verb.
- A raw `client.call` path is absolute (`f'{client.repo}/issues/1/comments?page=2'`); a relative one is refused.
- The backend is read off `origin`: `github.com` is GitHub REST, any other host is Gitea (`<host>/api/v1`).
- When `HARNESS_MACHINE` and `HARNESS_AGENT` are set, every created body opens with
  `[<machine> · <agent> · <branch>]`, so a write says which agent made it.
- Every call retries three times and then reports. A create whose answer was lost is read back before a retry,
  so a retry never makes a twin.

## Credentials

One command per forge host, run from a checkout whose `origin` is on it (or pass `--host`):

```
python -m dev_lab.dev.forge auth login      # prompts for the token, input hidden
python -m dev_lab.dev.forge auth status     # where the token comes from, and who it is
python -m dev_lab.dev.forge auth check      # can it do what a forge serve tick does (--url <repo url>)
```

- `login` checks the token against the forge and stores it with `git credential approve` only if accepted.
  The same credential then serves `git push`/`fetch` over https and the forge verbs. No environment variable
  is read, nothing is written into a repo, and only a hash prefix is ever printed.
- **Gitea**: User Settings -> Applications -> Generate Token, scopes `write:issue`, `write:repository`,
  `read:user`. **GitHub**: a fine-grained token with Issues, Pull requests and Contents read/write and Actions read
  (`forge ci`), or let Git Credential Manager's OAuth store it on the first push.
- Rotate by running `auth login` again; a revoked token shows as a failing `auth status`.
- **A new machine takes every forge credential in one pipe** (run from a family checkout on the old one):

  ```
  python -m dev_lab.dev.forge auth export |
      ssh <box> "cd <checkout> && <venv python> -m dev_lab.dev.forge auth login --from-file -"
  ```

  `export` writes one `<username>@<host> <token>` line per credential git holds for every host a family
  checkout's remote lives on, plus `github.com` (`--host` narrows it), and refuses a terminal stdout; stderr
  names hosts and sha256 prefixes, never a token. `login --from-file <path|->` verifies EVERY token before
  storing ANY. A username such as `OAUTH_USER` alone proves neither token expiry nor safe refresh capability.

### Model keys: one bundle per ai-lab task

- Each ai-lab task (`pr-review`, `live`, ...) has ONE secret, `AI_LAB_KEYS_<TASK>` (`-` as `_`), holding its TOML
  key bundle; which providers it holds is ai-lab's `routes.toml`, never dev-lab's. The name and the loader are
  `dev_lab.dev.taskkeys`'s; the review jobs pass `--keys-env AI_LAB_KEYS_PR_REVIEW`, a hosted part declares
  `tasks = [...]` (`dev_lab.dev.jobparts`), the ops judge reads `[ops.judge] keys_file`.
- Store a task's bundle ONCE in the credential store, from stdin or from a file you placed outside every git
  checkout; `--from` deletes the file after a successful store and keeps it (named) on any failure:

  ```
  python -m dev_lab.dev.forge secrets store --task pr-review --from <path outside any checkout>/keys.toml
  <bundle source> | python -m dev_lab.dev.forge secrets store --task pr-review
  ```

- Set a task's bundle on every serve checkout (`<forge home>/repos/<repo>`; one missing is skipped, named) from stdin, never argv or a file:

  ```
  python -m dev_lab.dev.forge secrets sync --task pr-review --dry-run      # the targets only
  <bundle source> | python -m dev_lab.dev.forge secrets sync --task pr-review
  ```

  GitHub through `gh secret set` (stdin), Gitea through the forge door unjournaled -- a journaled write keeps its
  body on disk. Each line names the repo, the secret and the bundle's sha256 prefix only.
- A Gitea Actions secret is writable ONLY by an owner of the organization that owns the repo (or a site admin): a
  push-only credential is refused, and the settings pages (`/<owner>/<repo>/settings/actions/secrets`,
  `/org/<org>/settings/actions/secrets`) answer `404 Not Found`, not 403, to anyone else (measured 2026-11-05 on
  `org-x`). So on Gitea the bundle is set by the user in the web UI with the admin account, once at the
  organization level, where every repo of the organization reads it; `secrets sync` sets the GitHub repos.

### A refused credential is preserved unless provider refresh is verified

THE ONE EXPLANATION; every refusal remedy, alarm and rule that mentions a forge 401 points here.

- The 2026-10-21 observation was a refused first attempt followed by success and an `OAUTH_USER` username.
- Its cause, measured 2026-11-12: Git Credential Manager's generic provider stores a Gitea OAuth ACCESS token
  (username `OAUTH_USER`, plus a `refresh_token.<host>` entry). Gitea expires it after `[oauth2]
  ACCESS_TOKEN_EXPIRATION_TIME` (default 1 h); git presents it, gets 401, rejects it, and GCM mints a new one
  from the refresh token for the retry. The cure is one non-expiring personal access token per Gitea host
  (`auth login`); `auth status` exits 1 while a Gitea host holds an `OAUTH_USER` credential.
  Its former explanation as proven expiry/refresh was an inference, not evidence of the credential store's
  capabilities. A 401 or that username cannot authorize erasing a secret.
- The API client never issues `git credential reject`. Generic, unknown, opaque or ambiguous helper/provider
  configurations KEEP the refused pair and perform no additional credential lookup. The typed outcome tells the
  caller what actually happened; diagnostic selection is not based on a username.
- Only explicitly selected GCM GitLab with the `oauth2` account is currently verified for native noninteractive
  `fill`: its provider checks expiry and uses its own refresh token. Missing/unchanged results keep the original
  pair; no automatic erasure or re-login is requested. Other providers need evidence before adding a capability.
  See [GCM GitLab 2.9.1](https://github.com/git-ecosystem/git-credential-manager/blob/v2.9.1/src/shared/GitLab/GitLabHostProvider.cs)
  and [3.0.2](https://github.com/git-ecosystem/git-credential-manager/blob/v3.0.2/src/GitLab/GitLabHostProvider.cs).
- GitLab's explicit erase also deletes its refresh token; GitHub and generic erase remove their stored
  credential. Provider-owned native refresh is not permission for the API caller to reject it first.
- A confirmed request refusal is reported without a re-login instruction. Further credential changes require
  explicit user authorization. This preservation fix does not restore an empty store or explain an initial 401;
  upgrading GCM is not evidence that a lost secret will return.

## Protecting `main` on the server

Configuration applied through the forge's API or web UI; enabling it is the human's decision.

- **Push whitelist**: only the integrator's account may update `main` (the client side: SESSION-HISTORY-ONLY-GROWS). A consumer's protection script applies
  it from a declared constant, so a new machine's account is added in code, not in the UI.
- **Required status check**: `tests/base` at least; parts are derived, so a required context per need-set
  goes stale when a marker changes. Enable it only once real parts exist on `main`'s tip; a required context
  nothing publishes blocks `main` for everyone. `integrate promote` already requires every derived part.
- The client side of the same rule is `integrate promote`, which moves `main` only by fast-forward to a fully green
  integration tip ([the integration branch](integration.md#promoting-the-trunk)).

## Changing a forge host's configuration

A host's `/etc/dev-lab/supervise.toml` changes only through `python -m dev_lab.ops --config <file> config apply
--from <candidate> [--credential <file>]`, which the `ops` account runs through its fixed sudo line
(:mod:`dev_lab.ops.configdoor`). Keys named in `configbounds.ROUTINE` (repo lists, schedules, thresholds, retention)
apply on the operator's word; every other key is the security boundary (the sudo list, accounts, keys, interpreters,
probe commands) and needs an `ops.config` consent credential whose subject is the candidate's SHA-256 -- the user's
code, about once a year. The candidate is loaded by the current code first, the live file is backed up beside itself,
replaced atomically, self-checked, and restored on a failed check. Grant the line in `[ops.access] commands`:
`<python> -m dev_lab.ops --config /etc/dev-lab/supervise.toml config apply *`.

A host that is NOT the consent issuer verifies through `[ops.consent_client]`, itself a boundary key: on first
contact it could verify nothing, so the table could never land. A bare `config apply` (no `--from`, no
`--credential`) on a host whose live file has neither `[ops.consent]` nor `[ops.consent_client]` first takes exactly
that one table from the reviewed `[ops.config]` file -- the merged hosts-config `main`, never a local candidate --
backs the live file up and prints the endpoint and the key's fingerprint (`configdoor.anchor`); every other boundary
change in that file still needs consent. Once the table exists, changing it is a boundary change.

PROPOSED: the issuer may also take an Approve press in Telegram instead of a typed code
(`python -m dev_lab.ops.consent grant <request.json> --via telegram`, `breakglass open --via telegram`,
`forge pr ready N --via telegram`). The issuer host declares `[ops.consent] telegram_token_file` (the bot token, root
600), `telegram_chat`, `telegram_user` (the one numeric id whose press counts) and `telegram_window` ("5 min"), all
boundary keys; the rules are `dev_lab.ops.consent.tap`.

## Making the forge's machine accounts

A machine account is declared once, `[ops.forge.accounts] <login> = {role = "read"|"write"|"review"|"breakglass", repos = [...]}`,
one role per login (a reader for every server that pulls code, a writer for the hosts that post verdicts, a reviewer
for the judge, a break-glass merger for the consent host). The forge's repository set is stated once, `[ops.forge] repos`: a login
that names no `repos` holds exactly it, a login restating it is refused, and `configcheck` refuses the set unless it
is exactly the family's `[family_repos]` rows on the host's `[ops.caddy] sites`. A development machine's login is
declared once in the family's `[dev] forges`; a host file overrides it only with a DIFFERENT login (another
person's machine) -- restating the family's value is refused (`devschema.OVERRIDABLE`). It and each of its per-host tokens are made only through
`python -m dev_lab.ops --config <file> forge account ensure --login <L>` and
`... forge token mint --login <L> --name <N> --scope <S> [--rotate]` (:mod:`dev_lab.ops.forgeaccounts`), which the
`ops` account runs through its fixed sudo line. `ensure` reads the role and repositories from the declaration, so an
undeclared login is refused before a consent is spent. Each use redeems a single-use `ops.forge.account` /
`ops.forge.token` consent credential whose subject is the request's digest (`--subject` prints it;
:mod:`dev_lab.ops.forgerequests`); an account's digest names (login, role, repos), so a role widened after consent
is refused. `ensure` makes a restricted login if absent and grants exactly the role's permission
(`ROLE_GRANTS`: read -> read; write and review -> write, because Gitea posts a commit status only for a code writer,
so a reviewer's limit is its token's scopes; breakglass -> admin, a REPOSITORY admin on exactly its declared
repos, because only an admin merges past branch protection), reporting drift; `mint` prints the token once to stdout, refuses a
non-`read:*` scope for a `read` login, any scope outside `read:repository,write:repository,read:user` for a
`breakglass` login, and an existing name without `--rotate` -- each BEFORE the consent is redeemed, so a refused
mint spends no code, and `--subject` prints that refusal (`refused as it stands: ...`) on the line before the digest,
which `planrun preflight` reads with no code and blocks on. Every use is
audited to `[ops.forge] log` without the token. A routine round of one login's per-host tokens costs one code, not
one per host: `... forge token mint-batch --login <L> --item <NAME>:<SCOPE>... [--rotate <NAME>]...` redeems ONE
single-use `ops.forge.tokens` credential whose subject is the digest of the login and every item in order (so a
changed name, scope, order or rotate is another request). At most 16 items, each validated as `mint` validates it
before the consent is spent; each token is printed as one JSON line `{"name", "token"}`; a failure mid-way is
audited and reported naming the items minted and not minted. Grant the line in `[ops.access] commands`:
`<python> -m dev_lab.ops --config /etc/dev-lab/supervise.toml forge *`.
