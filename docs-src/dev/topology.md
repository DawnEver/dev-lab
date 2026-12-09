# Development architecture and topology

The one map of the family's development system: which repositories exist and how they depend, how a change
travels, which forges and identities carry it, which hosts do what, and how each piece is configured. Every
section states the shape and points at the page or module that owns the detail; nothing here restates a rule. The normative design this map serves is
[the family architecture](architecture.md).

The concrete instance -- host names, addresses, account logins, App ids, cluster names -- is never written in
this public repo. A family keeps it in its PRIVATE host-configuration repo (the role below), beside the reviewed
host files, as one companion page that maps every role on this page to its value.

## 1. The repository family

Each family member is one repository with one role. The dependency arrow points one way, toward the leaf:

```
products (an application, its data libraries)
   -> engines and libraries (numerics, optimization, AI, documents, learning)
        -> the dev kit (dev-lab: dev tooling, host ops, supervision)
             -> the leaf (lab-commons: logging, paths, config, launch, units)
host configuration (private): data only, consumed by the dev kit's ops door on each host
```

| role | what it holds | depends on |
|---|---|---|
| leaf | the shared runtime every member imports (`lab_commons`) | nothing in the family |
| dev kit | `dev_lab.dev` (forge, integrator, hooks, refusals), `dev_lab.ops` (host roles), `dev_lab.supervise` | the leaf |
| engine / library | a solver engine, an optimizer, an AI layer, a document or learning toolkit | the leaf; the dev kit as a `test` extra |
| product | an application that mounts engines (as locked git dependencies: `uv.lock` is the pin, `dev_lab.dev.relock` moves it) | engines, libraries, leaf, dev kit |
| data library | a data-only repo pinned by its product as a data dependency; its PRs run the product's consumer tests (`dev_lab.dev.dataconsumers`) | -- |
| host configuration | `hosts/<server>.toml` (each host's `supervise.toml`) and `family.toml` (the shared `[family]` layer) | read by `dev_lab.ops` |

- The member list of a machine is its machine file's `[repos]` (`dev_lab.dev.family.members`); everything that
  lists repos derives from it. A new member is onboarded with one call ([onboarding](onboarding.md)).
- A member's direct family dependencies are its `pyproject.toml` git dependencies, pinned by its `uv.lock`;
  `python -m dev_lab.dev.dep` moves a pin, and a local checkout is used only when the machine file names it.

## 2. The branch flow

```
lane/* feat/* fix/*   (local only; fan-out in worktrees)
   -> pr/<task-slug>/integration   (the task's one branch: every seat commits here; one PR per task, D558)
        -> integrate/main   (the forge merges a green, reviewed PR; merges only)
             -> main        (integrate promote: fast-forward only, every part a full PASS)
```

- Fan-out branches are local; the pushed head is the task's one `pr/<task-slug>/integration`, landed as one PR
  (D558), and `integrate/main` is the only declared long-lived branch ([branch set](branch-set.md), `PUSHED-HEAD-CARRIES-ITS-TASK`).
- A PR targets the integration branch (`PRS-TARGET-INTEGRATION`); the integration branch takes only forge merges
  (`INTEGRATION-IS-MERGES-ONLY`, from `[tool.dev_lab.integrator] merges_only_since` / `pr_merges_since`).
- A child takes integration by `forge sync` (a merge, never a rebase); the forge auto-syncs a head whose lock alone
  conflicts ([integration](integration.md#auto-sync-the-forge-syncs-a-pr-head-whose-lock-alone-conflicts)).
- `integrate promote <sha>` moves the trunk by fast-forward only when every required part stands PASS at scope
  `full` ([promoting the trunk](integration.md#promoting-the-trunk)). On GitHub the rendered `ci.yml` runs it on a
  promotion event; on a self-hosted forge the forge host's `[ops.promote]` role runs it on its schedule.
- Branch names, the trunk and the integration branch are `[tool.dev_lab.integrator]` (`dev_lab.dev.lanepolicy`).
  A repo whose `integration` equals its `trunk` (a data-only host-configuration repo) merges straight to it.
- Detail: [branch layers](branch-layers.md), [the integration branch](integration.md), [verdicts](verdict-model.md).

## 3. Forges and identities

A family may span two forges: GitHub for public members and a self-hosted Gitea for private ones. The verbs are
the same on both (`python -m dev_lab.dev.forge ...`, the backend chosen by the URL's host,
`dev_lab.dev._forgebackends`). Every identity has ONE role, and each token lives in exactly one declared place.

### Gitea (self-hosted): accounts by role

| role | used for | where its token lives |
|---|---|---|
| developer (a human) | local work on a workstation only: push, PRs | the workstation's git credential store (`forge auth login`) |
| administrator (a human) | the Gitea admin; no standing token -- `dev_lab.ops.giteaadmin` mints a one-use admin token and deletes it; may be the declared break-glass login | none standing; break-glass: `[ops.breakglass.tokens]` file on the forge host |
| `read` machine account | every server that pulls code, research hosts included; ONE token per host | `[ops.config] token_file` on each host; a research account's git credential store |
| `write` machine account (CI) | posts test verdicts (`tests/<part>` statuses) from verify accounts | the verify account's git credential store |
| `review` machine account | posts reviews from the judge host only | `[ops.judge.tokens]` file on the judge host |
| `breakglass` machine account | merges break-glass waves past branch protection from the consent host only | `[ops.breakglass.tokens]` file on the consent host |

- Machine accounts are DECLARED, `[ops.forge.accounts.<login>] role = "read"|"write"|"review"|"breakglass", repos = [...]`, in the
  forge host's config, and made only by `forge account ensure` (`dev_lab.ops.forgeaccounts`). The granted permission
  is `ROLE_GRANTS` (`dev_lab.ops.giteaadmin`): `read -> read`; `write` and `review -> write`, because Gitea posts a
  commit status only for a code writer -- the reviewer's real bound is its token's scopes
  (`write:repository,write:issue,read:user`). `breakglass -> admin`: a repository admin on exactly its declared repos
  (never org or site), because only an admin merges past branch protection; its token may hold only
  `read:repository`, `write:repository`, `read:issue`, `write:issue` (its reason comment), `read:user` (`BREAKGLASS_SCOPES`).
- A `read` login is refused any scope outside `read:*`. A research host's deploy refuses a writer credential
  (`forge auth role`, `dev_lab.dev.hpcaccount`).

### GitHub: identities by role

| identity | used for | where its credential lives |
|---|---|---|
| the developer's personal account | local work only | the workstation's git credential store |
| the Actions token (`github-actions[bot]`) | CI parts, the merge tick (`merge-tick.yml`), `integrate promote` (`ci.yml`) | per job, `${{ github.token }}`; nothing stored |
| the judge App | review verdicts: the `JUDGE_CHECK` check run on integration PRs | private key on the judge host, `[ops.judge.apps]` |
| the ops App | break-glass merges and mirrors; listed as the ruleset's bypass actor | private key on the forge host, `[ops.breakglass.apps]` |

- No personal access token sits on a server: break-glass on GitHub is the ops App (`app_of_forge`,
  `dev_lab.ops.config`), and a live PAT there is refused.

### Protection is declared, then applied

- `[tool.dev_lab.protection]` in each repo's `pyproject.toml` declares, per forge host, the ONE bypass identity
  (`breakglass`: on GitHub a list of `app:<id>`/`role:<r>`/`team:<id>`, on Gitea a login) and who may push the trunk
  (`promote`, Gitea). Branches come from `[tool.dev_lab.integrator]`, required contexts from the rendered workflows
  (`required_contexts`); no approval is ever required (the judge is advisory).
- `python -m dev_lab.dev.forge protect plan|check|apply` renders it onto the forge (`dev_lab.dev.forgeprotect`).
  `plan`/`check` need no admin: a fact the credential cannot read is said unanswered, never "as declared" (Gitea
  shows a reader only a branch's protected flag, approvals and contexts). `apply` from a workstation is GitHub's
  (an admin of the repo); CI never runs it. A self-hosted Gitea's protection is applied by its forge host, never a
  human admin login: `python -m dev_lab.ops --config <supervise.toml> forge protect plan|apply --repo <owner/name>
  --ref <sha>` reads the declaration at that commit from the forge itself, renders it with this one renderer and
  writes it as the site admin, behind one single-use `ops.forge.protect` consent whose subject is the digest of the
  repo, the ref and the rendered protection (`--subject` prints it with no code, so `planrun preflight` checks it:
  derived on the workstation, then asked of a reached host). The roles it renders under are those of the family
  file `[ops.config] family` places (its `to`), whichever login runs it; a host declaring none is refused by name;
  an undeclared repo (`[ops.forge.accounts]`) is refused before the forge is asked (`dev_lab.ops.forgeprotection`).
- Who produces is the forge's data (`_forgebackends.Backend.producers`, user rulings 2026-11-11): a GitHub repo is
  gated and promoted by its Actions jobs alone -- no forge serve host, cluster or workstation; a part no
  hosted runner produces (a heavy test) is kept and off its gate (`jobparts.off_gate`). Gitea wires every producer.
- Review: the family layer's `review = { host = "<judge>" }` (`[roles.<forge>]`, `dev_lab.dev.roles`) sends every PR to the judge host, whose verdict is
  ADVISORY (`_forgebackends.ADVISORY`): posted as information, never waited on by `tests/merge-ready`
  ([review](forge.md#a-review-judged-on-its-own-host-forge-review-judge)).

## 4. Hosts and their roles

Every server runs the ONE ops door, `python -m dev_lab.ops --config /etc/dev-lab/supervise.toml <verb>`, whose
config is that host's reviewed file in the host-configuration repo. Roles are tables; a host carries the ones it
declares (`dev_lab.ops.config.load`).

| host role | tables it declares | what it runs |
|---|---|---|
| forge host | `[ops]`, `[ops.promote]`, `[ops.relock]`, `[ops.breakglass]` (+ `.tokens`, `.apps`), `[ops.consent]`, `[ops.backup]` (export), `[ops.forge]` (+ `.accounts.*`), `[ops.caddy]`, `[ops.gitea]` (+ `.app_ini.<section>`), `[ops.status]`, `[ops.access]`, `[ops.supervise]`, `[ops.upgrade]`, `[ops.config]` | the Gitea, promotion, the Gitea repos' relock, the break-glass server and its `tick`, the consent issuer, backup export, the reverse proxy allowlist, the declared Gitea app.ini keys, supervision |
| backup host | `[ops.backup]` (pull, `.offsite`), `[ops.supervise]`, `[ops.access]`, `[ops.upgrade]`, `[ops.config]` | backup pull and offsite copy, mirrors, a health probe of the forge host |
| judge host | `[ops.judge]` (+ `.tokens`, `.apps`), `[ops.access]`, `[ops.upgrade]`, `[ops.config]` | `forge review judge` per declared repo on its schedule |
| workstation | the machine file's `[capabilities.*]` | never serves (user ruling 2026-11-16): `workstation deploy` declares it and keeps its checkouts current -- [adding a workstation](adding-a-workstation.md) |
| verify account (HPC) | a `[[hpc.grant]]` in `family.toml` | `hpcaccount tick` from cron: claims parts with the `write` login ([HPC](hpc.md)) |
| research account / host | a grant or a host with the `read` login | pulls code, submits research jobs; never posts ([from a workstation](hpc-from-a-workstation.md)) |
| CI runner | the forge's Actions runners | the rendered workflows (`dev_lab.dev.ciworkflows`) |

- `[ops.access]` is the agent's troubleshooting login: ssh key AND the user's TOTP (pam_oath, a root-only secret),
  sudo narrowed to exactly the listed `commands` (`dev_lab.ops.access`).
- `ops upgrade` installs dev-lab at the tip of `[ops.upgrade] ref` with the family pins of THAT commit's lock,
  self-checks, and rolls back on failure (`dev_lab.ops.upgrade`). When `[ops] python` cannot satisfy the target's
  `requires-python`, it rebuilds that venv in place on a uv-managed Python installed into `[ops.upgrade] python_dir`
  (default `/opt/dev-lab/python`), restoring the old venv on any failure (`dev_lab.ops.upgraderebuild`).
- `[ops.upgrade] follow = "<branch>"` (boundary: set only by a consented `config apply`) makes the host follow
  that branch with no code per upgrade: a root timer (`schedule`, an `OnCalendar`, default every 15 min) runs
  `ops upgrade --follow`, which installs a moved tip by the same path, refuses one that is not a first-parent
  fast-forward from the installed sha, and audits every attempt (`dev_lab.ops.upgradefollow`). Absent: consented
  upgrades only. The timer already follows the branch; to run a tick now, the ops account starts its unit -- its
  sudo allows only `/usr/bin/systemctl restart|reload|status`: `sudo -n /usr/bin/systemctl restart --no-block
  dev-lab-ops-upgrade-follow.service` (the relock alike: `... dev-lab-ops-relock.service`), never `sudo -n <python>
  -m dev_lab.ops ...` (a password is asked) nor plain `systemctl restart` (polkit asks: "Interactive authentication
  required"). `sshhold run` names these forms when it meets either refusal (`dev_lab.ops.installunits.SUDO_DOOR`).

### 4.1 A host's status card: read without ssh

A host declaring `[ops.status]` (`file`, the card; `site`, the Caddy site; `path`, default `/dev-lab/status.json`;
boundary keys) has its supervisor rewrite one JSON card after every cycle -- each enabled component up/down, its
memory against its cgroup cap, every metric (disk free, a queue depth a probe declares), the last error, the
installed dev-lab sha, the last auto-upgrade audit line (`dev_lab.supervise.card`). Install serves that one file
read-only behind the `[ops.caddy] allow` list (`dev_lab.ops.caddy.status_routed`; it needs `[ops.caddy]` and
`[ops.supervise]`). A workstation reads it with no ssh and no cluster code: the machine file's `[[server]]`
rows are RENDERED into every registered workstation from the family `[dev] servers` (name and address) and each
server's own `[ops.access]` / `[ops.status]` (`dev_lab.dev.devservers`), and `python -m dev_lab.dev.opsserver <server|all> card` renders it --
exit 1 for a card unreachable or STALE (no rewrite for 3 intervals), 2 for a server declaring none.

## 5. Consent: one code per shown plan

- THE CLUSTER CODE is the 6-digit TOTP code the user types: every ops host of a cluster (its consent issuer
  and each `[ops.access]` login) holds the SAME TOTP secret, so one Authenticator entry answers for the whole
  cluster, never one per host. Every prompt, refusal and doc names it "the cluster code".
- The forge host's consent ISSUER alone holds the cluster's TOTP seed and an Ed25519 key (`dev_lab.ops.consent`);
  verifiers hold the public key; clients hold nothing. A credential is signed for ONE action of the registry
  (`dev_lab.ops.consent.actions`) and ONE subject (a digest), and an irreversible action registers its single use
  online.
- A plan (`{"hosts": [...], "grants": [{"host", "action", "subject", ...}]}`, each grant on one of the plan's hosts; at most `[ops.consent] max_grants` grants -- default 16, refused by the
  issuer before the code) is shown to the user with its digest (`python -m dev_lab.ops.consent plan <plan.json>`);
  one cluster code from the user buys one credential per grant AND opens every host's session (5.1). A plan changed after it was shown has another digest and is refused (`dev_lab.ops.consent.plan`).
- `sshhold` holds that session: one authentication per work session, every later command rides it
  (`python -m dev_lab.dev.sshhold open --hours H --plan <plan.json> --digest <D>`, `run`, `close`,
  `status`; a host behind a bastion that shares the TOTP secret is routed by the machine file's
  `[ssh] jump = {"<dest>" = "<bastion>"}`, per host, else `--jump <bastion>`). The code reaches ssh only
  through `SSH_ASKPASS`, never argv, disk or a log (`dev_lab.dev.sshhold`).
- A code is the user's own, typed for THIS plan; no host step needing one runs without it.
- A round needs no extra code for what the plan can carry: an `ops.forge.protect` subject and an `ops.config`
  subject (`planrun subject --config <host name>`: `hosts/<name>.toml` and its family file read from the config
  source through the forge client; a steps-file `config_host`) are derived on the workstation
  (`python -m dev_lab.dev.planrun subject`, the host's own renderer), and an upgrade is the plan step
  `ops upgrade --sha <tip> --credential` (`ops.upgrade`, subject = the declared ref's tip; idempotent).
- `consent plan` groups the grants by host and action under a `boundary:` summary of the grants that change a
  security boundary (the registry row's `boundary`).

### 5.1 One plan, several hosts, one code

The cluster shares ONE TOTP secret, each verifier (pam_oath per host, the issuer) accepts a code once, and a
credential verifies OFFLINE on any host holding the issuer's public key (its use registers online at the issuer). So:

1. The plan names `hosts: [...]` and each grant its `host`, one of them -- a grant naming another host is refused;
   the digest covers both, so the user approves where each grant runs (`dev_lab.ops.consent.plan`). The old
   `{"host", "grants"}` shape is refused by name with its one-time migration, never upgraded on read.
2. `sshhold open --plan` opens every unheld host's session first, concurrently, then grants (the issuer) with the
   same code (issue #1072: granting first spent the code before a login that then failed). A host that fails is
   reported, never retried with the code, and the code is then never sent to the issuer: the same command with a
   new code reuses the hosts that opened (`dev_lab.dev.sshholdplan.open_planned`). A plan host already held is
   reused: with every host held the code goes to the issuer alone.
3. `grant_plan` checks the session host is one of the plan's hosts; `planrun` runs each step on its grant's host,
   first asking every pending host to answer -- one that does not stops the run before any step, so no grant on
   another host is spent -- and resumes per plan digest; `recover` stays per plan digest.
4. Before any code is asked, ONE door (`dev_lab.ops.consent.door`) refuses what would waste it: every code intake
   runs the issuer `hello` handshake (credential field set and registry actions; a skewed pair names the side to
   upgrade), and a plan is offered (`consent plan`, `sshhold open --plan`, `grant_plan`) only after `planrun
   preflight` was green for its digest -- every door and every subject -- and recorded it.
   A subject only an unreached plan host derives is READ, no code, through the issuer's `subject` verb: it runs only
   the registry's declared read form (`Action.reads` + `--subject`; a credential, `--follow` or another verb is
   refused) on the issuer's own host, so a plan takes exactly ONE code (user ruling 2026-11-16).

## 6. Break-glass waves

- Break-glass merges a PR past the review AND its tests (user ruling 2026-11-11): unrun, pending or red, it merges
  inside an open wave, and its test state at merge time -- `passed`, `red: <contexts>` or `untested` -- is named in
  the PR comment, the audit line and the wave's summary (`tests_at`, `dev_lab.ops.breakglass`). The host's own
  sweep still lands only green PRs (`dev_lab.ops.wavesweep`); an untested merge is always an explicit request.
  Its merge ASKS the forge to override the branch's unmet required checks: Gitea does so only on `force_merge` from
  a login the protection admits (`dev_lab.dev.forgemergecall.merge`, `force`); GitHub's ruleset names the actor.
- It runs only inside a WAVE the user opened with a `breakglass.wave` credential whose params are the window
  (`hours`) and the cap (`max_merges`), each up to the host's `[ops.breakglass] wave_ceiling` / `max_merges_max`
  (default and ceiling both a week / 1000 merges, D495: `dev_lab.ops.config.WAVE_HOURS` / `WAVE_MERGES`) -- above a ceiling it is refused, never clamped. The merge that reaches the cap ends the wave.
- While a wave is open, the host's `tick` sweeps it: each green, non-draft PR (`pr-current` is an alarm, never a condition) in
  the family layer's `[family_repos]` lands -- a `retired` row never (it is merged only on request while it still has open PRs);
  break-glass declares no repo list of its own (user ruling 2026-12-06: a host file holding `[ops.breakglass] repos` is refused). A refused PR is skipped with its reason (`dev_lab.ops.wavesweep`).
- With or without a wave, the same `tick` first runs the LAND tick (user ruling 2026-12-06, `dev_lab.ops.landtick`):
  every PR of the family's repos -- DERIVED from `[family_repos]`, every row but a `retired` one -- that is ready (no draft), has a verdict (the merge decision's
  `status_waits`; a part carried from an ancestor's PASS counts) and is marked `FIRST-REVIEW: land` merges UNFORCED,
  never while landing is paused, the PR is held or the integration tip is red; each one waiting is said with its
  cause and door. Every 2 h it posts one landing health line per repo (open PRs, oldest age, first blocker, red past
  4 h, merge-rule findings) as a comment on THE open issue labeled `landing-health` in the toolchain's own
  `[family_repos]` row: found by its label, opened once (titled "Landing health") when none is, two refused by name.
  The line is STATE, never an `[alerts]` delivery. Every tick records the same state in the role's state directory,
  and `python -m dev_lab.ops --config <toml> breakglass landing` prints it read-only, computing nothing live, for the
  dashboard's Landing panel (claude-code-config owns Telegram and derives the `landing-red`/`landing-rule` alerts).
- Each merge carries a `Break-Glass: <reason>` trailer (at least `min_reason` characters) that opens a follow-up
  issue; the wave sends ONE summary alert when it ends. Its PR comment says `merged` only once the re-read
  integration branch holds the head, else `NOT MERGED` with its cause (`dev_lab.ops.breakglassrecord`). Client:
  `python -m dev_lab.dev.forge breakglass open|close|ack|status|audit` and `forge pr breakglass`
  (`dev_lab.dev.forgebreakglass`); `audit` is read-only and lists every `merged` comment whose head its target does
  not hold (`dev_lab.dev.breakglassaudit`).

## 7. Configuration files

| file | where | owns | reader |
|---|---|---|---|
| machine file | `lab_commons.home.config_path()`, under the machine home | `[repos]`, `[serve]` (a cluster account's only), `[capabilities.*]`, `[ssh.hold]` (`ceiling`, `idle`: durations); the session bridge's interpreter is DERIVED from `[repos] dev-lab` (its `.venv` pointer, `devprofile.bridge_python`), never set | `lab_commons.config`, `lab_commons.home` |
| family layer | `family.toml` in the host-configuration repo | `[[hpc.grant]]`, AI spend caps, the review month -- a machine file restating a key is refused | `lab_commons.config` `[family]` |
| repo declarations | each `pyproject.toml` | `[tool.dev_lab.integrator]`, `.review`, `.protection`, `.ci` | `dev_lab.dev.lanepolicy`, `forgeprotect`, `ciworkflows` |
| host file | `/etc/dev-lab/supervise.toml`, reviewed as `hosts/<server>.toml` | `[ops.*]`, `[components.*]`, `[alerts]`, `[cycle]` | `dev_lab.ops.config`, `dev_lab.supervise.config` |

- A host file changes only through `config apply` (`dev_lab.ops.configdoor`): routine keys (`configdoor.ROUTINE`)
  on the operator's word, every other key with an `ops.config` credential bound to the candidate's sha256. A host
  whose `[ops.config]` declares a `schedule` runs `config tick`: routine changes merged in the host-configuration
  repo apply by themselves; a boundary change is parked until consented ([forge](forge.md#changing-a-forge-hosts-configuration)).
- A retired `[ops]` shape is refused by name with its migration (`dev_lab.ops.configretired.RETIRED`,
  `FORMATS-MIGRATE-ONCE`), by the live loader and by `configcheck` alike: migrate the host's reviewed file once.
- No secret value enters any of these files: they name paths only. `python -m dev_lab.ops.configcheck` enforces it
  on every PR of the host-configuration repo and labels a boundary change `needs-consent`.

## 8. Setting up

### A new development workstation

**Start and end with the one preflight:** `python -m dev_lab.dev.devhost bringup --check` (`dev_lab.dev.bringup`)
lists every wall -- config-source clone, enrollment (`hosts/<machine>.toml`), the derived bridge interpreter, machine
file drift, the machine's ssh client key declared in its host file's `[dev] client_keys`, the consent issuer (host
key, key admitted, version handshake), the forge credential -- each with its door, and names last the walls whose
door spends a code. A code is asked only once every no-code wall is green.

The approval logins (`breakglass@`, `consent@`) accept the machine because its host file declares its key: a host
whose `[ops.config]` declares `clients = "<dir>"` derives `[ops.clients]` from every `<dir>/*.toml` `[dev]
client_keys` at fetch (`dev_lab.ops.clientkeys`), and `config apply` (one `ops.config` code) then `install` write
the key files. No server lists a workstation key by hand.

1. Install `git`, `uv`, `node` and `codex` -- [adding a workstation](adding-a-workstation.md#deploy-step-by-step).
2. Clone each member beside its siblings and record it in the machine file's `[repos]` (name -> absolute path).
   Further checkouts go under `<repo>/.claude/worktrees/<name>` ([worktrees](worktrees.md)).
3. Bootstrap each repo's venv through its install door (`uv sync --frozen`, or the product's bootstrap script).
   uv's cache must share a filesystem with the venvs, or every venv is a full copy instead of hardlinks. Every uv
   `dep` and `netverb` spawn, and workstation retention's `uv cache prune`, use `<parent of [repos] dev-lab>/.uv-cache`
   -- beside the checkouts -- unless the host file declares `[dev] uv_cache = "<absolute local path>"`, which wins
   (`dev_lab.dev.devdeclared.uv_cache`). A uv that still prints "Failed to hardlink files" makes `dep` name
   UV-CACHE-OFF-VOLUME: declare `[dev] uv_cache` on the venvs' volume.
4. Give the box its forge credentials with the developer's OWN account: `python -m dev_lab.dev.forge auth login`
   per forge host, or move them from an old box with `forge auth export | ssh <box> "... auth login --from-file -"`;
   verify with `auth status` ([credentials](forge.md#credentials)).
5. Install the hooks: `python -m dev_lab.dev.hook_install --install`.
6. To declare its capabilities: `python -m dev_lab.dev.workstation template --role light`, then the deploy
   ([adding a workstation](adding-a-workstation.md)). A workstation never serves a merge's parts.
7. For hosts behind a TOTP: optionally set `[ssh.hold] ceiling` / `idle` (durations, `"24 h"` / `"30 min"`) in the machine file.

### A forge host

1. Write `hosts/<server>.toml` in the host-configuration repo by PR (the tables in section 4); it is reviewed and
   checked like code.
2. On the host, as root once: create the venv at `[ops] python` and install `dev-lab[ops]`; place the file at
   `/etc/dev-lab/supervise.toml`.
3. `python -m dev_lab.ops --config /etc/dev-lab/supervise.toml install` renders every unit, sudoers line, sshd
   block and PAM include, and prints the root `next_steps` (accounts, `systemctl daemon-reload`, sshd test and
   reload). It is idempotent (`dev_lab.ops.install`).
4. Place the cluster's ONE TOTP secret: `consent enroll` on the cluster's first host only, `access adopt` on every
   other (the secret the user's Authenticator already holds); `consent keygen` makes the issuer key if absent.
5. Place each declared secret: `python -m dev_lab.ops secret place --path <declared path> --credential <cred>`
   with the content on stdin (`dev_lab.ops.secretplace`: 0600, owned by the declared role's user, only a sha256
   prefix ever printed). The break-glass forge token or App key, the promote credential, the config token.
6. Declare the machine accounts under `[ops.forge.accounts.*]`, then `forge account ensure --login <L>` for each.
7. From then on: `upgrade` moves the code, `config apply` / `config tick` move the config.

### A judge host

1. Its host file declares `[ops.judge]` (`user`, `home`, `schedule`, `repos`) with `[ops.judge.tokens]` for each
   Gitea host (the `review` login's token file) and `[ops.judge.apps]` for GitHub (`app_id`, `key_file`).
2. `install`, then `secret place` the Gitea token and the App key into the declared paths; a host reachable only
   through a bastion is reached with `sshhold open --jump`.
3. The family layer binds each repo's review to the judge (`[roles.<forge>]`); the repo names the judge's identity in `[tool.dev_lab.review]` (`judge_login` or `judge_app`) and is
   listed in `[ops.judge] repos`; then `forge protect apply` makes the judge's verdict required.

Its review model keys and the family spend cap arrive as ONE consent plan of three steps
(`python -m dev_lab.dev.planrun preflight|run`, one code):

1. `config apply` -- the host file declares `[ops.judge] keys_file` and `[ops.config] family = { file = "family.toml",
   to = "/etc/dev-lab/family.toml" }`, with `[ops.judge.family] source = "/etc/dev-lab/family.toml"`. The door takes
   `family.toml` from the same reviewed source and ref and places it (0644, no secrets); a family change is boundary.
   A declared keys_file not yet placed loads; one present but not a `[keys]` bundle refuses.
2. `secret place --path <keys_file>` with `"stdin_task": "pr-review"`: the task's bundle streams from this machine's
   `forge secrets` store into the verb's stdin -- no file anywhere, never on a command line or the audit.
3. `install` -- it refuses while the keys_file is declared but not placed, and names step 2.

A step whose OUTPUT is the secret (a `forge token mint`) declares `"stdout_local": "<relative name>"` (no `..`): the
output goes owner-only to `outputs/<name>` under this machine's private consent state (`planrunsteps.stdout_path`, never a
checkout) and the run prints only `wrote <path> (sha256 <12 hex>, <n> bytes)`; a failed step prints its exit status
and `output withheld`, and writes nothing.

### A CI verify account (HPC)

1. Add its `[[hpc.grant]]` to `family.toml` (user, login hosts, scheduler account, partitions, setup).
2. Mint its token from the `write` login (below) and store it ON that account with `forge auth login`;
   `forge auth check --url <repo>` proves a serve tick can post there.
3. `python -m dev_lab.dev.hpcaccount deploy` (or `deploy-fleet` from a workstation) installs the account's checkout,
   venv and cron line ([HPC](hpc.md#deploy-one-line-per-account)).
4. A research account gets the `read` login instead; its deploy refuses a writer.

## 9. Rotating a token

All on the forge host through the `ops` login, each step under a single-use credential bound to its request's
digest (`--subject` prints it; `dev_lab.ops.forgerequests`):

```
python -m dev_lab.ops --config /etc/dev-lab/supervise.toml forge token list   --login <L>
python -m dev_lab.ops --config /etc/dev-lab/supervise.toml forge token mint   --login <L> --name <N> --scope <S> --rotate
python -m dev_lab.ops --config /etc/dev-lab/supervise.toml forge token mint-batch --login <L> --item <N>:<S>... [--rotate <N>]...
python -m dev_lab.ops --config /etc/dev-lab/supervise.toml forge token revoke --login <L> --name <N>
```

1. Name tokens per host (one token per login per host), so one host's token is revoked without touching another.
2. `mint --rotate` deletes the old token first and prints the new one ONCE to stdout; redirect it into a git-ignored
   file, never a terminal, log or chat. `mint-batch` mints up to 16 of one login's tokens for one code.
3. Place it where its role says: `secret place` for a host file (section 3), `forge auth login --from-file -` for a
   git credential store; verify with `forge auth check` / `auth status`.
4. Revoke the replaced token by name; `revoke` of an absent name reports it absent, so it can be re-run.
5. A GitHub App key rotates in GitHub's App settings (owner only), then `secret place` into the declared `key_file`.
