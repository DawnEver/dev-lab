---
name: toolchain-kit-follows-main-design
description: PROPOSED (integrator D170) -- one tooling kit per machine follows dev-lab main; repos declare a floor, not a pin; cadence and the flagged-fix emergency path
---

# What changes

Today every consumer repo pins dev-lab and lab-commons in its own uv.lock; its hooks, verify, forge verbs and the
cluster RUN env all run THAT pin, so every dev-lab fix needs N relocks before it acts (2026-12-19: the cargo fix
needed land -> relock -> relock; a PR went red for "dev-lab 93 landings behind").

1. ONE tooling kit per machine (workstation, HPC account, forge host): a dev-lab checkout plus its venv that follows
   dev-lab MAIN (the all-green trunk, moved only by `integrate promote`), refreshed by itself -- tick.refresh_kit
   already does this on the HPC accounts; workstations get the same tick.
2. Repos declare a FLOOR, not a pin: `[tool.dev_lab] requires = ">= <version>"`; a kit below a repo's floor refuses,
   naming the door (refresh the kit). dev-lab leaves the consumer repos' dev group and uv.lock.
3. All tooling runs from the kit: git hooks, verify, forge, task, netverb, the serve tick and the cluster item
   runners (cargostep, entry_item).
4. Reproducibility stays where it is: every verdict carries env= and policy=; add the kit's dev-lab sha to the
   verdict line so a verdict names the tooling that produced it.
5. lab-commons used as a RUNTIME library by a repo stays pinned like any runtime dependency; only its tooling role
   moves to the kit.

# What retires (classified)

- per-repo dev-lab tooling pins and the tooling relock PRs (pr/relock) -- baggage (a second path to the same tooling)
- the lock/lag gate ("uv.lock pins dev-lab N landings behind") -- baggage
- ENV-BEHIND-LOCK for tooling packages -- baggage (kept for runtime packages)
- the per-checkout .venv as the tooling interpreter -- renamed to the kit venv
- DEV_LAB_ROLES test pins of a repo's locked dev-lab -- baggage
- no capability is dropped

# Risk and guard

- Risk: one tooling defect reaches every repo and machine at once (today it reaches a repo only when it relocks).
- Guard: kits follow dev-lab MAIN, which moves only by `integrate promote` (every required part PASS);
  integrate/main never reaches a kit. A refresh that fails its own import self-check stays on the previous sha and
  says so (KIT-IMPORTS-OR-SAYS-SO, live). A bad main is reverted on main and every kit follows within one tick.
- Cost: dev-lab main must be promoted regularly; stale main means stale tooling everywhere, so the promote cadence
  becomes a duty of the toolchain task.

# Migration order

1. kit tick on workstations; 2. verdict line names the kit sha; 3. tooling entry points resolve the kit;
4. floors replace pins repo by repo; 5. retire lock/lag and tooling ENV-BEHIND-LOCK.

# Promotion cadence and the emergency path (added after review, 2026-12-20)

Measured (dev-lab, 2026-12-05..19): main received landings on every day of the window (merges on main by day:
37 48 40 48 99 17 28 9 29 36 15 13 17 1 4), so promote has run roughly daily -- but it thins out under red: on
2026-12-18/19 only 1 and 4 landings reached main, and at 2026-12-20 main (076e6520c, 2026-12-19 07:12Z) is 47 commits
behind integrate/main and carries none of that day's gate fixes (#2097, #2098, #2102, #2107). Following main alone
would have left every machine without them for a day or more.

- Cadence (toolchain duty): `integrate promote` at least once per working day; a day it refuses, its refusal (the
  missing or red parts) becomes the toolchain task's first item, with an alarm when main is > 24 h behind.
- Emergency path, named KIT-FOLLOWS-A-FLAGGED-FIX: the integrator flags ONE integrate/main commit with
  `integrate flag-kit <sha> --ruling <task>/D<n> --hours <=24` (journaled); every kit's refresh tick takes the flagged
  sha instead of main while the flag lives, records it on its verdict line (kit=<sha> flagged), and returns to main
  when the flag expires or main passes the sha. Only a commit whose own required parts are POSTED (red or green, not
  missing) can be flagged, and the kit's import self-check still guards it (a broken flagged sha leaves the kit on its
  previous sha and says so).
- Shard loss (B125) is the main reason promote stalls: fixing it is a prerequisite of this design, not a follow-up.
