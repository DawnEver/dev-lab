# dev-lab documentation

dev-lab is the family's development tooling: the tool a repo DEVELOPS with, never a library its production code
imports. It holds the rules and the hooks that enforce them, the forge that turns a pushed sha into verdicts and
merges, the `verify` measure door, the worktree and lane mechanics, and the docs pipeline. The runtime the labs
import (logging, paths, units, `box`, `compute`, `hpc`) is lab-commons, which dev-lab depends on.

There is no build step here: `docs-src/` is the source and also what a reader reads. The full page table is
[the development mechanism](dev/index.md); start there. A map by subject:

| subject | pages |
|---|---|
| Starting out | [onboarding](dev/onboarding.md), [fan-out](dev/fanout.md), [worktrees](dev/worktrees.md) |
| The design | [architecture](dev/architecture.md), [topology](dev/topology.md), [participants](dev/the-three-participants.md) |
| Rules and hooks | [refusals](dev/refusals.md), [auto doors](dev/auto-doors.md), [walls](dev/feedback.md), [project files](dev/project-files.md) |
| Tests and verdicts | [verdict model](dev/verdict-model.md), [testing discipline](dev/testing-discipline.md), [artifacts](dev/artifacts.md) |
| The forge | [forge](dev/forge.md), [feed](dev/forgefeed.md), [issues](dev/issues.md), [workstations](dev/adding-a-workstation.md) |
| Branches | [integration](dev/integration.md), [layers](dev/branch-layers.md), [branch set](dev/branch-set.md), [alignment](dev/alignment.md) |
| Machines | [box](dev/box-resources.md), [storage](dev/storage.md), [orphans](dev/orphans.md), [shared checkout](dev/shared-checkout.md) |
| Clusters | [HPC](dev/hpc.md), [from a workstation](dev/hpc-from-a-workstation.md), [ssh certificates](dev/ssh-certificates.md) |
| Code and docs | [IR schemas](dev/ir-schema.md), [retirement](dev/retirement.md), [docs pipeline](dev/docs-pipeline.md), [translations](dev/translations.md), [notices](dev/notices.md) |
