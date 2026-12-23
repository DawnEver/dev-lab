---
name: toolchain-unfolded-branches-triage
description: MERGE-OR-DELETE triage of the 13 pr/toolchain/* branches the #2090 landing named "not folded" (read-only, 2026-12-19)
created: 2026-12-19
---

The landing of dev-lab #2090 (e3ff99b08) listed 13 task-toolchain branches as named but not folded. Two read-only
passes (git read verbs, merge-tree) judged each against origin/integrate/main e3ff99b08. Full evidence for the first
seven: output/logs/26/12/19/branch-triage/branches-A.md in this worktree (gitignored).

| Branch | Verdict | Why / door |
|---|---|---|
| landing-tick-auto-merge (#1662) | DELETE | superseded by b453df6b2 (D637 (2): auto-land in the wave sweep); b09525922 says "Rework of #1662" |
| land-tick-auto-lands (#1719) | DELETE, user words | b453df6b2 + `forge landing board` (D452) cover it; drops the always-on tick, landing-state.json, merge-rule check, owed-ack/idle alarms -> `branchprune discard --approved` |
| issue-routing | DELETE, user words | hearer-drop half re-done in 02fef6731; label routing/SLA half deferred (D216) -> file it as a backlog row naming 1a6afaf6e first |
| journal-layers, journal-subject-gate | DELETE, user words | trunk took another way (supersede bracket, verified user-ruling marker, rulings --live-only, SessionStart digest); not on trunk: closed subject gate, "agent row never supersedes a user row", rendered views |
| breakglass-new-failures | MERGE | BREAKGLASS-NO-NEW-FAILURES is absent on trunk (break-glass still bypasses tests, forgelanding.py:31-34); two small conflicts (forgegates.base_reds: branch side; test_dev_forgelanding.py:293-302: keep pr/t/integration + branch helpers); PROPOSED receipt unverified. Bears on B110 (the open wave) |
| pedantic-table | MERGE | clean (D243 / #2040: 33 deny, 25 warn, 11 allow); then `cargolints --write` re-renders dev-lab's Cargo.toml; dev-lab crates must pass the new denies (unmeasured); consumers re-render |
| devlab-host-stage0/1 | DELETE after stage2 | contained in stage2 |
| devlab-host-stage2 (575cbe4b3) | MERGE with a port commit, PROPOSED review + receipt first | Rust host (supervise, policy, forge long-poll); 8 conflicts from the hookserve split (e28cfa872 -> _hookservice.py, hooktransport.py); doc name collision with trunk's mail doc devlab-host.md (f8510eb6b) needs a user decision; stage2's dual path is "trial only" -- else take stage1 cccaf64a4 |
| host-class (7394501f5) | MERGE with hosts-config pr/toolchain/seats-to-vendors (52b0603); PROPOSED review of 4 config keys | replaces hoststrength; 3 import-line conflicts (taskroles, hook_install); refuses [capabilities.*] seats, which hosts-config main still declares |
| kernel-attribute-p1 | DELETE after p2 | contained in p2 |
| kernel-attribute-p2 (a3a64f92e) | MERGE after a port onto the root Cargo workspace; receipt + PROPOSED verb first | merge-tree is "clean" but broken: duplicate layout.toml keys (parse error, verified), a second nested workspace rust/Cargo.toml, flat rust/crates/kernel_* against the owner tree; needed by a consuming repo's Lean kernel proofs (B66/D569, D595 pending) |
