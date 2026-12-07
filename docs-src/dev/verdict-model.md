# The verdict model

A verdict says whether one tree, in one environment, passes one selection of tests. It starts INCONCLUSIVE and
is promoted only when the run proves it covered what it selected. A full-suite verdict is produced once per sha
by the forge's producer and posted as a part ([the forge](forge.md)); what you run yourself is a targeted
measurement of the tests you touched. Run it through the repo's entry point, never a hand-written test line.

## The tiers

| tier | selection | who runs it |
|---|---|---|
| measure | the paths you name, else the working tree's diff; lightweight only | you, after each edit |
| gate | the increment's reach; lightweight only; 30-minute wall | the forge's producer only |
| heavy | everything, including the local live engines the repo declares | the forge's producer only |

- The family entry is `python -m dev_lab.dev.verify -- <paths>`; a repo may add its own driver (consumer-a:
  `python scripts/gate/runner.py measure <paths>`). Exit codes: `0` pass, `1` fail, `2` refused argv,
  `3` inconclusive.
- **A full tier refuses outside the producer** (`VERDICTS-FROM-THE-FORGE`) and names the remedy: push. Its one
  exception -- a declared workstation posting its full part, deduped by (tree, env key, part) -- is stated in
  that rule's row and built in `dev_lab.dev.workstationverdict`.
- **A measurement runs on a dirty tree** and answers "where am I"; it never decides whether anything may land.
- **Only the producer posts.** A `verify` that `forge serve` spawned for a part -- or a declared workstation's
  `verify --part <part>` (the exception above) -- posts that part on a clean, unmoved HEAD; any other `verify`
  is a local measure and posts nothing. A dirty tree posts nothing.
- **An unproduced part is absent, not red**: `jobparts absent` posts it `pending`, saying since when;
  `main` still needs it PASS.
- **An engine is enabled by the tier, never by the shell**: the heavy tier sets the live-engine environment
  itself. A skip says which fact stopped it: not installed on this box, or installed but not enabled.
- A resource on another host is never part of a verdict about this tree.
- **The 30-minute wall is a budget on the wait, not on the work.** A run over it is INCONCLUSIVE; split,
  parallelise or move the work, never raise the ceiling.
- **What the partition removed is reported**: the run counts what it was asked to collect before deselection.
  A run with no census is INCONCLUSIVE, and one that executed nothing is an error.

## A focused measurement on GitHub Actions

The generated `ci.yml` also accepts an explicit **MEASUREMENT**, on its existing Ubuntu runner:

```sh
gh workflow run ci.yml --ref pr/my-feature \
  -f measurement_sha="$SHA" \
  -f 'measurement_paths=["tests/test_feature.py"]'
```

`SHA` is the full 40-hex commit at that branch. The checked-out HEAD and Actions event SHA must both match it.
Selectors are a nonempty JSON array of repository-relative files or Python `file.py::node` IDs, including
parameter IDs. A Rust `.rs` file selects its owning Cargo package, not an individual test. The file and the
manifests used to find that package must match the pinned commit; an extra nearer manifest is refused.
Selectors are then passed as argv to the canonical
`python -m dev_lab.dev.verify -- <selectors>` door, never interpolated into shell source. Empty, half-filled,
outside-root, modified or escaping-symlink requests are named refusals. Do not combine these fields with `pr` or
`smoke`. Supplying either measurement field disables **every normal job**, including consumer-added jobs.

This job retains the repository's frozen setup, installs the normal measurement hooks, and changes no worker,
memory, waiting or wall default. Its checkout persists no credential; its permissions are only `contents: read`.
A setup carrying a forge token, family secret or write permission is refused rather than inherited. No part is
posted, no review or merge runs, and no `tests/base` or promotion qualification is implied by a green measurement.

When the wrapper produced a directory output, the always-on-failure upload names exactly three files in that
directory, never the directory recursively: `receipt.json`, raw child `stdout.log`, and, when proved, `verify.log`.
Other files placed there by tested code are not uploaded. With no directory output, upload is skipped.
The wrapper retains its runner output channel; the child receives none of the Actions control-file variables
(`GITHUB_OUTPUT`, `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_STATE`, `GITHUB_STEP_SUMMARY`). Ordinary commit metadata remains available. This is an environment authority
boundary, not an operating-system sandbox for hostile same-user code. The receipt labels itself `MEASUREMENT` and
indexes the actual canonical tree/environment/selector proof and exit code. No environment dump, credential,
workspace, Git directory or cache is uploaded. Missing, corrupt, ambiguous or identity-mismatched evidence stays
inconclusive, including an exit-zero child with no usable log. A stopped child leaves its initial incomplete
receipt and whatever stdout was written; artifact upload itself cannot be guaranteed after a whole job is killed.
Nested verify logs cannot replace this selection's proof. This is a focused diagnostic, not a replacement for a
complete part or the forge's acceptance gates.

## What each destination needs

| destination | the bar |
|---|---|
| a child branch | none: push; the forge produces its parts afterwards |
| the integration branch | none: the forge merges on the children's parts |
| `main` | every `tests/<part>` part of HEAD a PASS at scope `full`, read from the forge |

- **The bar is the increment, not the tree** (`VERDICT-BAR-IS-THE-INCREMENT`): a red your change did not cause
  is inventory, routed to its `area:*` issue, never your blocker.
- No push hook runs a test. The merge audit runs at commit time on every destination
  ([the integration branch](integration.md#the-merge-audit)).
- The one implementation of these bars is `dev_lab.dev.pushgate`; a consumer copy is refused
  (`famtests.localadmission`).

## A duplicate request never runs twice

- A request with the same `(tree, env, selector)` as a run in flight attaches to it and receives its answer
  (`dev_lab.dev.inflight`).
- A key the run cache already holds is cited without running (`dev_lab.dev.runcache`); `--rerun` overrides.
- A measure waits at most `verifybox.MEASURE_WAIT_S` for the box and then refuses naming the holder.
- Before pytest, the lint steps run unboxed (`verifysteps.LINT_STEPS`): ruff check, ruff format, and typos in
  locale en-us (`dev_lab.dev.spelling`, US-SPELLING-IS-CHECKED, user ruling 2026-11-24) over every checked file,
  configured by the one family file `dev_lab/dev/typos.toml`; dated memory before `memoryentry.MEMORY_CUTOFF` is
  history and unchecked, and `python -m dev_lab.dev.spelling --write` fixes what is unambiguous.
- A measure's pytest step runs in the box at its declared claim (`verifybox.selection_demand`: one core per
  worker its `-n` runs, from `verifybox.selection_workers` -- one when serial, else
  `verifybox.selection_width`: one worker a file, at most the box's free cores, narrowed by its free memory, unless the caller names a width -- the memory its files measured, `verifybox.selection_mem_gb`, and the wall `[tool.dev_lab.verify] wall_s` declares, else `SELECTION_WALL_S`) beside whatever else fits; a producer runs
  at the demand serve admitted it at ([box resources](box-resources.md)).
- Where nothing was learned (a hosted runner: the table lives beside the machine config, not in the checkout) a
  worker is priced at `[tool.dev_lab.verify] worker_mem` (a size), the peak the repo's last run measured, times the box
  headroom (`verifybox.declared_worker_gb`); a learned price above it still wins.
- A test marked `serial` (`dev_lab.dev.serialpass`, the family's one marker for a bar that cannot shrink) is
  deselected from that step and runs after it in a second boxed step at `-n 0`, alone; the two halves of the log
  are read separately and judged as one pytest report (`reports.read_stages`).
- A heavy part is offered only for the refs `[tool.dev_lab.parts.refs.<resource>] <scope>` admits, for every
  resource its need-set holds (`partrefs.part_refs`), and every producer runs below normal OS priority (`producerpriority.below_normal`).

## The verdict itself

- A verdict is a tree, an environment, a selector, a result and a log. A different tree or a different
  environment means the verdict does not exist (`dev_lab.dev.verdict`, `content`, and `lab_commons.envkey`).
- **It starts INCONCLUSIVE** and is promoted only when every proof holds: a clean tree, inside the wall, no
  truncation, a non-empty selection, at least one test executed, a census that reconciles with the summary, a
  real runner exit, and collection arithmetic that accounts for every collected test. A new way of running
  incompletely therefore degrades to "we do not know", never to "it passed".
- The verdict line is written at the end of the run's own log; the full log is the evidence.
- The tree stamp carries its dirty bit on a measurement too; it records which tree the counts are about.
- Numerical regression uses tolerances, never hashes.
- **Every pytest step writes a coverage REPORT, never a gate** (`_verify_coverage.coverage_args`): pytest-cov
  writes `<output>/<yy>/<mm>/<dd>/coverage/<log stem>.coverage.md` (`datedlog.output_dir`), its data file beside
  it, and verify prints the TOTAL line. A serial stage appends to the parallel stage's data, so the report covers the whole run.
  There is no `--cov-fail-under`: a coverage number never moves a verdict. `--cov` names no source, so a
  repo's own `[tool.coverage.run]` decides what is measured. The tool comes with `dev-lab`, like pytest-xdist.

## Reading a result

- Trust the log over an exit code: a pipe or chain reports the last command's status, so append nothing.
- A missing log means not finished, never not started. A present log need not be yours: check its tree.
- INCONCLUSIVE names the missing proof, and each reason calls for a different next action.
- **When a run reds in code you never touched**: set your diff aside with a scratch commit (never a stash),
  check whether the base moved, and run the suspect file alone.
- A timing from a busy box is not a property of the file: count what else is running before quoting it.
