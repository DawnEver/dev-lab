---
name: toolchain-seat-handoff
description: The toolchain seat's handoff (2026-12-04) to its successor seat -- the rules it works by, the doors it uses, the PRs in flight, the open items and the worktrees it owns
created: 2026-12-04
---

# Toolchain seat handoff (2026-12-04)

The toolchain seat builds and repairs the family mechanism in dev-lab (and hosts-config, lab-commons) for every
consumer repo's seats. It hands over to the next workstation's toolchain seat by user order. The consumer's
integrator lands what this seat pushes.

## How the seat works

- **Subagents commit only.** They work in a worktree named for the task, commit and hand back a SHA. The seat
  syncs (`git merge origin/integrate/main`), pushes, and opens the PR through `python -m dev_lab.dev.forge pr create`.
  SUBAGENT-NO-PUSH has no exceptions.
- **Verdicts come from the forge.** A targeted measure runs from the tree's own environment:
  `.venv/Scripts/python.exe -m dev_lab.dev.verify --lock-wait "20 min" -- <paths>`. A new worktree needs
  `<any family python> -m dev_lab.dev.dep --bootstrap <tree>`; the post-checkout hook prints it.
- **dev-lab is public.** The private-markers hook refuses a consumer repo's name, an account name or a family name in
  code, tests, commit messages and PR bodies. Say "a consumer repo".
- **A user ruling** is journaled with the user's words, proven typed:
  `python -m dev_lab.dev.task --task <slug> [--standing] decide "<ruling>" --reason "<their words>"`.
  - Words only inside a pasted block do not verify.
  - Never cite words that do not state the ruling. That happened once and was corrected by a superseding entry.
- **Mid-turn user messages verify** (#1526) through the harness's own queued-command transcript line.
- **Ledger readers refresh first** (#1526). A stale clone is the cause when a reviewer says "D<n> is not recorded".
- **Harness hooks are not git hooks.** A harness hook disable (`disableAllHooks`) leaves the git stages live. An
  unwired worktree takes `hook_install --repo <tree> --install` (#1525).
- **Bulk closes** of issues or PRs run only through close-by-cause (`forge tidy` rules, after a dry-run round).
  An ad-hoc script that took every `#N` in a body as a member closed 39 items wrongly on 2026-12-04.
  `forge issue reopen` / `pr reopen` (#1541) is the undo.

## In flight (ready, waiting on the integrator to land)

| PR | what |
|---|---|
| #1547 | integrate green: forgeserve fixture stubs two new steps; seven modules declare provenance. LAND FIRST |
| #1541 | `issue reopen` / `pr reopen` |
| #1544 | close-superseded refuses a stack base (a carrier whose head contains the named PR) |
| #1545 | a test request closes by cause (supersede, PR merged or closed, ref gone, verdict), plus the reap with `--dry-run` |
| #1548 | break-glass says "merged" only once the target ref holds the head; `forge breakglass audit` |

After #1545 lands: run the reap's `--dry-run` on the consumer repo first, then the real reap. About 126 stale requests
are expected.

## In progress (a subagent; commits to push)

The vendor-program ruling follow-ups (consumer ruling D524):
- the lab-commons tool catalogue becomes the one vendor list, gaining plecs, simba, openfoam, ngspice, freecad and gmsh;
- rolecheck refuses a vendor resource that is missing from `optional_needs`;
- configcheck refuses a vendor capability on a verification account;
- the consumer repo declares freecad and gmsh in `optional_needs`.

Worktrees: `vendor-programs-named-once` in each repo.

## Open items

1. **Test requests move off issues** (user ruling D525): one record per PR head as a commit status, updated on push.
   Not started.
2. **Close-by-cause rules 2-6** (#1528, approved D515), each a dry-run round first:
   - a decision closes on a citing D<n>;
   - `Fixes #N` closes once it reaches integration;
   - landed PRs close;
   - folded PRs close;
   - duplicate walls close by signature.

   Also: ledger ownership of orphaned items, and seat digests.
3. **`task ask` phase 2**: tap answers. Phase 1 is #1529 (D516). Also: the hook hint for PROPOSED text without a Q id,
   the needs-receipt and capability-retirement doors, and `ratify --answers`.
4. **The tap consent door is on integration only.** The issuer runs the trunk and answers "verb must be hello, ...".
   A frozen-file grant by tap needs the trunk promoted and the issuer redeployed. The refusal should say that
   (worktree `tap-names-an-old-issuer`, untouched).
5. **deploy-fleet never retires a superseded kit.** Verification homes hit their file quota (HOME-QUOTA-HARD: 1,780
   free files against about 42,700 asked).
6. **Optional extras in a checkout.** An extra cannot be on-demand while pyright runs in the base environment.
   Run the types check in a declared environment.
7. **Two refusals that should teach**:
   - lab-commons has no process start stamp, so the stamp-verified vendor reaper refuses (a consumer wall);
   - the Stop census times out on a checkout holding about 257 worktrees (#1542).
8. **#1524 remaining points**: one audit tracker per lens per repo, wall signatures, and the growth alarm (alarm only;
   the user forbids caps).

## Worktrees this seat owns (dev-lab `.claude/worktrees/`)

- **Pushed or landed:** forge-reopen, supersede-refuses-a-stack-base, requests-close-when-superseded,
  integrate-reds-forgeserve-provenance, breakglass-merged-means-on-the-ref, hooks-wired-names-git-hooks,
  rulings-read-fresh-and-mid-turn, ruling-requests-register, seat-rules-and-module-owners, tidy-closes-by-cause,
  account-declares-request-authors, disk-full-names-its-door, breakglass-first-call-retries.
  These are reclaimable once landed (`python -m dev_lab.dev.worktrees --prune`).
- **Untouched:** tap-names-an-old-issuer.
- **Older lanes with commits not on integration:** about 45 `pr/toolchain/*` worktrees, some dirty. Examples:
  - verification-seats-run-requests (6 ahead, 6 dirty)
  - carry-reads-only-new-blobs (6 ahead)
  - card-published-every-round (4 ahead)
  - merge-on-the-candidate (4 ahead)

  `python -m dev_lab.dev.branchset` lists each with its door: merge, land, or the user discards it. The successor
  triages them; none is deleted silently.
