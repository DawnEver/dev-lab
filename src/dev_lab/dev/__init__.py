"""``dev_lab.dev`` — dev-time guarantees, OPT-IN and never imported by the top level.

Tier 3, and the tier boundary is a real one. ``lab_commons``'s own pyproject states its tier-1
posture in its own words -- "*Tier 1 core deps only … a consumer that wants only logging installs
nothing heavier than this*" -- so a runtime consumer must not acquire a development system by
importing the package it already had. ``lab_commons/__init__.py`` does not import this subpackage,
in the same way and for the same reason that it does not import ``lab_commons.viz``: importing
``lab_commons`` never pulls this in, and a consumer opts in explicitly, by the full path:
``from dev_lab.dev.verdict import Verdict``.

THE OPT-IN IS GATED BY THE ``dev`` EXTRA, which already exists and is the right one: it names ``pytest`` and
``ruff``, and those two ARE this subpackage's dependencies -- as executables rather than as imports. Nothing
here needs a new install, because the layer is stdlib plus tier 1: :mod:`lab_commons.resources` (the box
lock), :mod:`lab_commons.paths` (the repo root), and ``hashlib``/``importlib.metadata``. That is a
measurement, not an aspiration -- ``pip install lab-commons`` pulls nothing new, and a consumer that wants
only logging still installs nothing heavier than it did yesterday.

WHAT IS HERE, and the order is the order of dependency rather than of importance. A bullet reading
NOT RE-EXPORTED says one thing, stated once here instead of at each site: that module's own names
are too unqualified to survive being flattened into a namespace this wide.

* :mod:`dev_lab.dev.callorigins` -- the shared lexical callable-origin reader used by the reflection
  and tolerance guards; each supplies its own builtin vocabulary and policy. NOT RE-EXPORTED.

* :mod:`dev_lab.dev.content` — a CONTENT address over the measured paths, the half of a verdict
  that a ``HEAD``-shaped stamp cannot supply; :mod:`lab_commons.envkey` keys the environment, the other half.
* :mod:`dev_lab.dev.logref` — the log a verdict carries, and the reader that re-derives it.
* :mod:`dev_lab.dev.verdict` — the algebra: ``(tree, env, selector, result, log)``.
* :mod:`dev_lab.dev.pytestout` — READING one test runner's stdout and nothing more: the escape
  strip, the anchored summary line, the collected count and the truncation vocabulary. Every reader
  answers ``None`` for a line never printed, never ``0``. NOT RE-EXPORTED.
* :mod:`dev_lab.dev.reports` — what those readings MEAN for a verify step: the exit-code table,
  the shortfalls, and the skip ratchet applied to each step's evidence.
* :mod:`dev_lab.dev.skipallowance` — the skips a project may live with: ``allowed_skips`` read as node-id
  prefixes, refused on both sides (undeclared, stale or vanished) and capped by a share ceiling.
* :mod:`dev_lab.dev.verify` — the family's ONE entry point that PRODUCES one:
  ``python -m dev_lab.dev.verify`` runs ruff, ruff format and pytest, tees them into a log under
  ``<output>/<yy>/<mm>/<dd>/verify/`` (:func:`dev_lab.dev.datedlog.output_dir`), and prints a stamped
  verdict -- the portable half of consumer-a's 1770-line
  gate runner, the half needing no case library, no solver and no vendor engine, so the three repos
  with no verdict-producing invocation at all now have the same one. NOT RE-EXPORTED for its own
  reason: it runs as ``__main__``, and importing it here makes ``runpy`` warn it was already loaded.
* :mod:`dev_lab.dev.verifysteps` — the steps verify runs under one root into one log, and the verdict they fold into.
* :mod:`dev_lab.dev.changeselect` — which test files a change reaches, read off the working tree's footprints
  (:mod:`dev_lab.dev.footprint`); ``verify --changed [RANGE]`` runs them.
* :mod:`dev_lab.dev.judges` — the structural tests that judge a change by path, added to a targeted verify.
* :mod:`dev_lab.dev.stallwatch` — ends a pytest step silent AND idle for twice its declared per-test timeout.
* :mod:`dev_lab.dev.worktreeseeds` — ``[tool.dev_lab.worktree] seeds``: gitignored inputs ``dep --bootstrap``
  copies from the main checkout into a worktree that lacks them.
* :mod:`dev_lab.dev.worktreeunbare` — a linked worktree of a repo whose shared config sets ``core.bare = true``
  gets its own ``core.bare = false`` (``config.worktree``), written by every worktree creation.
* :mod:`dev_lab.dev.docrules` — the ``PreToolUse`` row re-injecting the family's doc rules, quoted from their one home,
  before a document edit.
* :mod:`dev_lab.dev.notices` — the third-party license notice from the installed environment; the product is
  ``[tool.dev_lab.notices]`` data, and an unidentified license is refused by name.
* :mod:`dev_lab.dev.irmodel` — an IR schema, read: a repo's ``[tool.dev_lab.ir_schema]``, its schema modules and
  its quantities catalogue as frozen values (``docs-src/dev/ir-schema.md``).
* :mod:`dev_lab.dev.ircheck` — the IR checked across modules (references, quantities, keys, cycles); ``load``.
* :mod:`dev_lab.dev.irpython` — the IR's generated Python: frozen dataclasses over a copied runtime and codec.
* :mod:`dev_lab.dev.irhatch` — the IR build hook (hatch entry point ``ir-schema``): a wheel build generates and
  ships the IR modules. Imports hatchling; loaded only by a build.
* :mod:`dev_lab.dev.irrust` — the IR's generated Rust: one ``ir.rs`` a ``build.rs`` writes into ``OUT_DIR``.
* :mod:`dev_lab.dev.irrustpy` — the generated Rust's pyo3 conversion: field by field, arrays zero-copy on read.
* :mod:`dev_lab.dev.irversion` — the class of an IR change (PATCH/MINOR/MAJOR) against a git revision; the
  ``ir-change-class`` pre-push row reports it (D220).
* :mod:`dev_lab.dev.irstamp` — the IR version derived at landing: the 0.x step rule, the merge commit's stamp and
  trailer, the promote replay (``IR-VERSION-UNSTAMPED``; D220, D221) and the catch-up settling an unstamped landing.
* :mod:`dev_lab.dev.stampedland` — a landing built by git plumbing with its IR version stamped, pushed non-forced
  and rebuilt on a moved tip (both landing doors).
* :mod:`dev_lab.dev.proposedwall` -- ``PROPOSED-BEFORE-COMMIT`` at landing: a new rule ID or verb waits for a receipt.
* :mod:`dev_lab.dev.irlandingwall` — ``IR-VERSION-HAND-EDITED``: a head editing the version file does not land.
* :mod:`dev_lab.dev.irmigrate` — the one migrate door: stored records rewritten once through the repo's steps.
* :mod:`dev_lab.dev.irschema` — the IR door (``generate``, ``check``, ``rust``, ``migrate``, ``affected``, ``settle``)
  and what ``verify`` runs of it.
* :mod:`dev_lab.dev.cratefresh` — the Rust side of dependency freshness: a crate whose declared spec cannot reach
  crates.io's newest release.
* :mod:`dev_lab.dev.toolchain` — what a checkout needs on this host before its environment builds (git, uv, a
  Python fitting its ``requires-python``, cargo, a linker), each gap with its remedy; ``dep --bootstrap`` prints it,
  and ``dep`` refuses a native build whose rustup can choose no toolchain (none declared, no default).
* :mod:`dev_lab.dev.docrows` — a repo's documentation site as ``[tool.dev_lab.docsite]`` rows (pdoc, cargo, markdown,
  notices) built through :mod:`dev_lab.dev.docsite`; no per-repo Python.
* :mod:`dev_lab.dev.importedges` — the family's one static import-edge reader for architecture tests (every depth,
  both spellings, never executing the module).
* :mod:`dev_lab.dev.rustsource` — the family's static Rust source reader: literals and test items blanked, use trees
  expanded, top-level ``pub fn`` items read.
* :mod:`dev_lab.dev.pyfacts` — per-file Python facts (dotted uses, forwards) read in one pass, cached by stat in the
  checkout's git dir.
* :mod:`dev_lab.dev.profile` — ``RepoProfile``, so attaching a repo is a substitution -- with
  one measured caveat recorded in its docstring: ``resolve_home``'s auto-detection anchors on its
  own file, so a profile carries an ``anchor`` for the checkout it describes.
* :mod:`dev_lab.dev.rules` — the shared registry: one row per UNIVERSAL rule, carrying its
  stable ID, its statement in the words the shared source owns, and the mechanism that refuses a
  violation. A rule with no resolvable mechanism is a REFUSAL in three places -- at construction, so
  prose cannot enter the registry; at adoption, so a repo cannot claim a rule it does not enforce;
  and at check time, so a deleted mechanism reds. ``Adoption`` is what makes the registry SHARED
  rather than merely central: a rule's statement is universal, its mechanism lives in one tree.
* :mod:`dev_lab.dev.hooks` and :mod:`dev_lab.dev.hook_adoption` — the same split one level
  down, for the machinery that REFUSES a command rather than a design: one row per universal denied
  shape, each NAMING ITS REMEDY, and a per-repo adoption that supplies the exit. A rule whose remedy
  does not exist in the adopting repo is not shipped there: a sealed road is routed around, not
  obeyed. :mod:`dev_lab.dev.allow_adoption` is that registry's ALLOW half and closes the seam
  that left those exits unreachable -- ``permissions.allow`` is DERIVED from the remedies a repo
  supplies (three of nine live rows, 2026-09-18), and only a road answering no rule is DECLARED.
* :mod:`dev_lab.dev.units` — the naming half of the units rule: a scan that refuses an
  identifier whose trailing segment spells a unit, because the unit belongs in the VALUE (see
  :func:`lab_commons.quantity.parse_si`). It reports the token set it searched for, so finding
  nothing is distinguishable from searching for nothing.
* :mod:`dev_lab.dev.unit_tokens` -- the unit-token registry: name segments that spell a unit, and the exclusions.
* :mod:`dev_lab.dev.unit_slices` -- the unit-in-name gap that scan does NOT see, measured as
  named slices (locals, attributes, output keys, Rust identifiers, comment units, absolute
  tolerances) and reported, never a verdict; ``python -m dev_lab.dev.units report <root>``.
* :mod:`dev_lab.dev.translations` — the family's ONE script guard, SCRIPT-MATCHES-LANGUAGE (user directive,
  2026-09-16): the scan, the five CJK ranges, the ``attic/``/``archived/`` exemptions (memory
  and tasks are English only since D26, 2026-11-17), translations in every declared language
  (``<stem>.<tag>.{md,toml,json}``, ``<root>/<tag>/<rel>``) judged by their own script, and the floor are
  shared; each adopting repo declares its languages, roots and files still carrying foreign text in
  ``[tool.dev_lab.translations]``, the shape the suppression ratchet already uses, so a population
  too large for one commit can be migrated as a ratchet instead of a flat assertion.
* :mod:`dev_lab.dev.docwidth` — the family's ONE per-line WIDTH ceiling for every document
  injected into an agent's context (user directive, 2026-09-16): a line-COUNT ratchet is blind to
  how long each line is, so this caps columns too, at 120 -- the ceiling every repo already uses for
  code. The injected-document corpus (``AGENTS.md``/``CLAUDE.md`` by basename,
  ``.claude/memory/`` excluded) is DATA a consumer may override, and the ratchet shape is the same
  named-set declaration as :mod:`dev_lab.dev.translations`.
* :mod:`dev_lab.dev.principles` — the family's engineering PRINCIPLES, one tuple (user ruling 2026-10-27):
  rendered into the family section of every repo's ``AGENTS.md`` by :mod:`dev_lab.dev.agentsection` (pinned by
  :mod:`dev_lab.dev.famtests.agentsection`), and handed to the review method as ``--principles <json>``.
* :mod:`dev_lab.dev.reviewpolicy` — the family REVIEW POLICY resolved for one repo (``--json [--repo]``),
  read from the values the forge review runs on and exported for both triggers (user ruling D83).
* :mod:`dev_lab.dev.mainstays` — MAIN-CHECKOUT-STAYS-ON-INTEGRATION (D344): a main checkout never leaves, nor
  commits on, its declared integration branch; the agent guard's judge (``--admit``).
* :mod:`dev_lab.dev.hook_install` — HOOKS-ARE-WIRED, and the half a hook table cannot answer
  for itself: the TOML DECLARES hooks, installing their shims is a separate act on a separate
  machine, and nothing links the two. Measured 2026-09-16: ``consumer-b`` and
  ``consumer-c`` each declared a full configuration and had ZERO hooks installed. It reports and
  never repairs itself -- a hooks directory is shared by every worktree of a checkout -- and its
  refusal names a remedy DERIVED from the configuration rather than restated beside it.
* :mod:`dev_lab.dev.bounded` — REFUSAL-NAMES-THE-REMEDY, all three halves of it: a wall that
  terminates the process TREE (``subprocess.run``'s timeout kills only the direct child and then
  reaps unbounded, which is a hang detector that hangs), the WIDTH a refusal must consult before it
  may call a run a tier boundary rather than a narrowed box, and the sentence itself -- three
  states, three DIFFERENT remedies, two of which are wrong in the other's case.
* :mod:`dev_lab.dev.netverb` - NETWORK-RETRY-THEN-REPORT, the family half of it: a BOUNDED
  retry around a network verb, a classification table saying which failures can clear on another
  attempt (a 401 cleared on a retry; a rejected ref, a 403 and a pre-push hook's refusal repeat
  identically), and a ``Report`` the caller BRANCHES on instead of a printed word "blocked". It
  composes with ``bounded`` for the wall rather than restating it. Reached BY NAME -- as an API,
  and as ``python -m dev_lab.dev.netverb -- git fetch origin`` for a shell caller -- so it is
  not re-exported below, exactly as ``verify`` is not: a package that imports its own entry point
  makes ``runpy`` warn the module was already in ``sys.modules``.
* :mod:`dev_lab.dev.nativescope` - a TARGETED verify over a stale native build runs when none of the selected
  tests' import closure reaches it, saying why; anything it cannot read keeps the refusal.
* :mod:`dev_lab.dev.nativelane` - PYTHON FIRST, NATIVE QUEUED: a bootstrap publishes the env without its native
  extension, then builds it boxed and republishes; a source-only lane (``lab.nativeBuild=false``) stops there.
* :mod:`dev_lab.dev.processkinds` - what a live process IS (a session, a hook, a forge reader, an ssh holder),
  read from its command line: the labels every holder-facing message uses.
* :mod:`dev_lab.dev.liverun` - TREE-HAS-A-LIVE-RUN: a checkout a live process READS (a Python interpreter
  working in it, or an argument naming a path in it, read off :mod:`lab_commons.census`) refuses
  Edit/Write (its ``hook``) and, through the deny engine's ``when: 'live-run'`` row, merges, checkouts and
  environment syncs; ``dep`` refuses a venv any live process executes from. ``output/``, ``.claude/`` and
  ``.venv/`` are not the tree.
* :mod:`dev_lab.dev.codexdeny` - the deny registry rendered for Codex as ``prefix_rule`` forbids: a row
  renders where its refused shapes share an argv prefix no near-miss or door starts with; every other
  refusing row is a declared GAP with its reason. Written by ``autodoors --write``.
* :mod:`dev_lab.dev.checkout` — SHARED-CHECKOUT, which both siblings declared absent on the
  grounds that the push obligation "is a fact about origin, not about any file in this checkout".
  The premise is true and the conclusion was wrong: git answers "what is here that origin does not
  have" exactly and without a network call. Measured against the REMOTE and never a local pointer,
  and with ``git cherry`` rather than ancestry, because those are the two ways this audit has
  actually been observed to lie.
* :mod:`dev_lab.dev.checkoutfollow` -- CHECKOUT-FOLLOWS-INTEGRATION: a clean primary checkout left behind
  ``origin/<integration>`` fast-forwards onto it when that loses no commit; anything else is reported.
* :mod:`dev_lab.dev.filechecks` -- the base pre-commit rows' per-file checks (stdlib, report and
  never rewrite).
* :mod:`dev_lab.dev.ciworkflows` -- GitHub workflows declared in TOML (``ci_base.toml`` plus
  ``[tool.dev_lab.ci]``) and rendered to ``.github/workflows``; ``check`` refuses a hand edit.
* :mod:`dev_lab.dev.ciworkflowshape` -- a rendered workflow's pure transforms: layers merged, jobs placed by role.
* :mod:`dev_lab.dev.ciworkflowrefusals` -- what a rendered CI workflow may not do, refused at render.
* :mod:`dev_lab.dev.vscodesettings` -- the editor excludes a checkout carries, derived from the storage kinds.
* :mod:`dev_lab.dev.nightlycron` -- a workflow's ``nightly`` declaration read as the cron it schedules.
* :mod:`dev_lab.dev.githooks` -- the TOML hook table, its one runner (``python -m
* :mod:`dev_lab.dev.keepignored` -- a path a merge or checkout stopped tracking and the repo ignores is kept.
  dev_lab.dev.githooks run <stage>``), and the hook SCRIPTS shipped as a package payload and
  reached by NAME (``... githooks script bump-version``). They are not all hooks: ``with-venv`` is a
  WRAPPER that takes the
  command to run as arguments, and ``git-env-repair`` is a FRAGMENT that is SOURCED -- running one
  exits 0 having done nothing, which reads exactly like a hook that passed, so ``KINDS`` declares
  what each is and ``run_hook`` refuses the fragment. A repo fact a script cannot derive arrives as
  an environment variable with NO DEFAULT (``LAB_CZ_BASE_REF``, passed by a hook row`s ``env``), the
  shape :mod:`~dev_lab.dev.dep` already uses. Not re-exported below: it is run, not imported.
* :mod:`dev_lab.dev.agenthooks` -- the agent-guard ENGINE itself, shipped as a package payload
  the way ``githooks`` ships its scripts, and JavaScript because a ``PreToolUse`` hook is a command
  whose stdout is a JSON decision. It MOVES verbatim: two answers to "what will this shell line
  execute" is the fork these modules exist to remove. Unlike a git hook it is INSTALLED into the
  consumer, its command line in a committed ``.claude/settings.json``.
* :mod:`dev_lab.dev.launcherplan` -- keep, keep the repo's own, or rewrite a repo's agent launcher.
* :mod:`dev_lab.dev.heavyguard` -- NO-LOCAL-HEAVY, the agent's half: a repo's declared heavy entry is refused on a
  workstation.
* :mod:`dev_lab.dev.agent_guard` -- AGENT-GUARD-IS-LIVE, the hook-install question one layer up:
  a rendered ``deny-rules.json`` is a DECLARATION, and installing the engine plus its ``PreToolUse``
  wiring is a separate act. MEASURED 2026-09-17: the registry and its wiring recipe existed while the
  engine lived in ONE repo of four, so rendering rules anywhere else would have produced an inert
  declaration that reads as a guard. Three parts reported BY NAME -- engine, rules, wiring -- because
  each fails differently, and installing is an EXPLICIT request that never clobbers an unrelated
  setting, matcher, or an engine lab-commons did not ship. A TRACKED file moves only as
  :mod:`~dev_lab.dev.trackedrender` decides. Not re-exported below.
* :mod:`dev_lab.dev.guardrows` -- the guard's settings rows: which hook rows the renderer owns, the wiring it
  renders (``wire_settings``), the transport a checkout's settings carry, and where a file drifts.
* :mod:`dev_lab.dev.trackedrender` -- a render moves a TRACKED file only under the checkout's own kit (its
  ``src/dev_lab``, or the dev-lab commit its ``uv.lock`` pins) in a linked worktree, never a main checkout;
  a refusal names the files, the kit and pin, and the door (toolchain O14). Not re-exported below.
* :mod:`dev_lab.dev.agent_wiring` -- the hook wiring, as data: the engine's paths and command, the one ``WIRING``
  table of handlers per event, a repo's own ``[[tool.dev_lab.agent_hooks]]`` rows, and the rows
  :mod:`~dev_lab.dev.agent_guard` renders. Not re-exported below.
* :mod:`dev_lab.dev.harnessoutput` -- HARNESS-OUTPUT-IS-NO-RECORD: a read of a harness task's output file is
  hinted the in-tree door (tee into ``output/logs/<yy>/<mm>/<dd>/<action>/``).
* :mod:`dev_lab.dev.hookdispatch` -- one interpreter per hook event: every family and repo-declared row of it, its
  ``may_block``/``once``/``timeout`` and five-second budget enforced, the answers merged into one.
* :mod:`dev_lab.dev.hookhandoff` -- what a hook cannot finish in its budget: one queue and one runner per repo that
  run it to completion, and the session's deferred answers.
* :mod:`dev_lab.dev.hookserve` -- the resident per-user hook service (PROPOSED, opt-in ``HOOK_TRANSPORT = 'http'``):
  one loopback process answering every hook call with the same engine and dispatcher the command rows run.
* :mod:`dev_lab.dev.hooktransport` -- how a settings row reaches its judge: the ``HOOK_TRANSPORT`` switch, the
  service's loopback address and bearer variable, and the shape of an HTTP row.
* :mod:`dev_lab.dev.gitdirs` -- a checkout's git dir and common dir, read off ``.git`` without starting git.
* :mod:`dev_lab.dev.docsite` -- the documentation-site driver: a TABLE of sub-sites, every
  subprocess checked and bounded, and a missing toolchain that SKIPS and SAYS SO on the portal page
  rather than failing the build or vanishing from it. Not re-exported below.
* :mod:`dev_lab.dev.quantity_values` -- the VALUE half of the units rule, and the reason it is a
  second module rather than a wider ``units``: a scan that refuses a unit-spelling NAME rewards the
  LOSSY repair -- deleting the suffix silences it and records the unit nowhere. This proves the unit
  reached the VALUE instead, and ``migration_conflicts`` refuses a key in both waiver and registry.
* :mod:`dev_lab.dev.verifybox` -- the verify door's box claim: a selection's pytest step runs in the
  box at a declared, enforced demand; a producer serve spawned is not boxed twice.
* :mod:`dev_lab.dev.serialpass` -- the family's ``serial`` marker: a marked test runs alone in verify's
  single-worker stage after the parallel one.
* :mod:`dev_lab.dev.testtemp` -- pytest's base temp and a script suite's temp are prefixed system-temp entries
  ``tmpsweep`` ages out, in every family repo (D104); a ``--basetemp`` under an output tree is refused.
* :mod:`dev_lab.dev.inflight` -- one run per ``(tree, env, selector)`` on the box: a duplicate
  request ATTACHES to the run in flight and receives its answer instead of running the suite again.
* :mod:`dev_lab.dev.lockwait` -- verify's ``--lock-wait``: a duration quantity, a bare number refused.
* :mod:`dev_lab.dev.lockpins` -- a git-installed package whose commit differs from the checkout's
  ``uv.lock`` makes an env STALE; verify refuses it naming the sync door. Never judged against a remote tip.
* :mod:`dev_lab.dev.selection` -- what a verify argv selects: targeted or the whole suite, and
  whether it may claim the skip census.
* :mod:`dev_lab.dev.forgeserve` -- ``forge serve``: the one harness entry (tick, produce,
  publish, route); a producer refusing its argv is a broken contract, never a skip.
* :mod:`dev_lab.dev.forgeservedeclared` -- the machine-file tables a serve reads; a refused one is a named release.
* :mod:`dev_lab.dev.forgeserveunread` -- a repo declaration a serve host cannot read is told on its heads.
* :mod:`dev_lab.dev.forgeservesteps` -- the contained steps after a serve tick: issue alarms, hygiene, retention.
* :mod:`dev_lab.dev.forgeproduce` -- one local part produced inline: streamed, claim held, released if left pending.
* :mod:`dev_lab.dev.producerpriority` -- a producer starts at below-normal priority, inherited by its descendants.
* :mod:`dev_lab.dev.forgeintent` -- a local run's claim journaled before it runs; a restart re-attaches to it.
* :mod:`dev_lab.dev.forgerounds` -- serve's rounds: claim while producing, each live producer running.
* :mod:`dev_lab.dev.forgecarry` -- REACH-CARRY: an outcome stands at a descendant whose diff misses its
  test's footprint; per outcome on a cluster run, per part when every test carries.
* :mod:`dev_lab.dev.footprint` -- the repo paths a test file's outcome can depend on, derived statically.
* :mod:`dev_lab.dev.fixturescope` -- which fixtures of its conftest chain a test file gets, read off the AST.
* :mod:`dev_lab.dev.lockreach` -- the import names a ``uv.lock`` change reaches, so a relock re-runs only importers.
* :mod:`dev_lab.dev.localpart` -- a local run as a ``tests/<part>`` part, in the cluster
  record's shape.
* :mod:`dev_lab.dev.jobparts` -- the same parts produced by workflow jobs: the matrix of parts and runners,
  one producer per part, and ``absent`` (pending, since when) for every part no job settled.
* :mod:`dev_lab.dev.hostedjobs` -- a declared hosted part's own workflow job: setup, key bundles, produce, forget.
* :mod:`dev_lab.dev.ostiers` -- the OS tiers of a run: the platform paths that widen a pull request past Linux
  (D178) and each OS's shard count (D179), declared data a repo overrides in ``[tool.dev_lab.parts]``.
* :mod:`dev_lab.dev.partshards` -- a part split across runners: each shard's slice and record, and the one part
  their union composes to (a missing or uncovered shard is never a PASS).
* :mod:`dev_lab.dev.promotiontests` -- the slow tests only a promotion of the trunk asks for (PROPOSED).
* :mod:`dev_lab.dev.nightlyred` -- a full run's red row opened as one ``kind:defect`` FIX issue and an alarm.
* :mod:`dev_lab.dev.hostedparts` -- ``[tool.dev_lab.parts] hosted``: the parts run in a hosted job of their own,
  read and refused by shape.
* :mod:`dev_lab.dev.hostedsetup` -- a hosted part's setup, run by its job; a failure posts the part ``error`` under
  its own class (``network`` or ``setup``), naming the exit and the last line.
* :mod:`dev_lab.dev.native_session` -- the native harness's session identity, validated against one catalog and
  independent of worktree provenance and authorization.
* :mod:`dev_lab.dev.forgepages` -- a forge listing read page by page up to the caller's limit.
* :mod:`dev_lab.dev.jobmeasure` -- a pinned Actions MEASUREMENT of selected tests through verify: a receipt
  indexing the verify log's proof, never a part, never posted.
* :mod:`dev_lab.dev.workstationverdict` -- the one exception to VERDICTS-FROM-THE-FORGE: a declared
  workstation posts its full part; a producer dedupes by content key and spot-checks workstation records.
* :mod:`dev_lab.dev.verdictstore` -- the run-records store read by content key (tree, env key, part): a PASS
  of no revoked box, cited on a sha through the status door.
* :mod:`dev_lab.dev.nativespec` -- NATIVE SPEC: the cluster's derived native (inputs, build, stamp, check), D196 A.
* :mod:`dev_lab.dev.buildidentity` -- NATIVE BUILD IDENTITY: an editable path dependency keyed by a hash of its
  build inputs, stamped at build; ``verify`` refuses a native built from other inputs than the tree's.
* :mod:`dev_lab.dev.verdictenv` -- the env key a verdict cites: every installed distribution but the project
  under test, whose VCS version moves with every commit while its tree already names the code.
* :mod:`dev_lab.dev.workstationrevoke` -- strikes a contradicted spot check leaves against a box; enough revoke it.
* :mod:`dev_lab.dev.commandpart` -- a repo whose tests are not pytest (``npm test``) posts its part as ONE
  cell, the command, judged by its exit code.
* :mod:`dev_lab.dev.commandtests` -- the declared producer command, read once and cut to a selection of
  script test paths, so verify measures a JS test through the same command its part runs.
* :mod:`dev_lab.dev.storage` -- the storage kinds through one resolver: `where`, `render` and `migrate` doors.
* :mod:`dev_lab.dev.runcache` -- this box's cache of judged verify runs, keyed by tree, env and
  selector: a judged key is cited, not re-run. It decides no push.
* :mod:`dev_lab.dev.test_outcomes` -- the pytest plugin writing a Record of per-test cells
  (:mod:`lab_commons.outcomes`) per process, so a local run posts the same kind of part a cluster run does.
* :mod:`dev_lab.dev.lockcheck` -- the PIN reading (half of PIN + FRESHNESS): a commit commits ``uv.lock`` and
  every hold below the newest declares its reason; judged on the forge by ``famtests.lockpin``, relocked by ``relock``.
* :mod:`dev_lab.dev.relock` -- the bound executor relocks a stale integration lock through ONE pull request.
* :mod:`dev_lab.dev.throwawaytree` -- a throwaway checkout at a commit, removed after, whatever its use ended in.
* :mod:`dev_lab.dev.locklag` -- how far a lock's floated siblings lag their line, in TIME: one window for every door
* :mod:`dev_lab.dev.drift` -- the serve tick alarms a lock pin left behind its dependency, or a host off its lock.
* :mod:`dev_lab.dev.forgeheadgate` -- ``session-branch``, ``pr-current``, ``lock/lag`` and ``hooks-wired``
  statuses on every open PR head, each naming its fix; the merge requires ``session-branch``, the rest alarm.
* :mod:`dev_lab.dev.lanepolicy` -- the branch names a repo declares in
  ``[tool.dev_lab.integrator]``, read by the queue, admission, the tick and the record attacher.
* :mod:`dev_lab.dev.prheads` -- ``[tool.dev_lab.integrator] pr_heads``: ``integration`` (the family default,
  D103) opens and readies a PR only from an open task's ``pr/<task>/integration``; a repo declaring ``any`` any head.
* :mod:`dev_lab.dev.platformparts` -- a result COMPOSED of one part per need-set the suite derives
  (``base``, ``jmag``, ``femm+windows``...), each a ``tests/<part>`` status on the forge.
* :mod:`dev_lab.dev.partdoor` -- who produces a part (forge Actions when ``tests`` is bound to ``ci``, else a
  serve host), the door a missing one names, and ci.yml's re-run for one Actions ran and left unsettled.
* :mod:`dev_lab.dev.partenvironment` -- a record whose reds are the host's missing native build is no verdict:
  released ``class=environment`` and requeued, never posted FAIL against the tree.
* :mod:`dev_lab.dev.partfacts` -- one ``tests/<part>`` status read as a (part, env, policy) fact; a later post
  replaces only its own fact.
* :mod:`dev_lab.dev.partrows` -- the name of an OS-qualified part row (``base@windows``): its part, its
  system, and this machine's platform.
* :mod:`dev_lab.dev.partrefs` -- the refs a part is produced under, per resource and scope
  (``[tool.dev_lab.parts.refs.<resource>]``), read by the schedule.
* :mod:`dev_lab.dev.requeue` -- one retry policy per owner class: whether a released part is claimed again.
* :mod:`dev_lab.dev.producer` -- the producer exit contract: what a part producer's exit code
  means to ``forge serve`` (PASS, FAIL, refused argv, INCONCLUSIVE, UNREACHABLE, PART_REFUSED), one source.
* :mod:`dev_lab.dev.dep` -- the family's ONE door for mutating a Python environment, decided by
* :mod:`dev_lab.dev.depneeds` -- on-demand extras: a part's needs map to extras; a missing one is refused with its door.
* :mod:`dev_lab.dev.needs` -- ONE need registry: ``@needs('jmag', 'os:windows', 'extra:x', 'data:s')`` on a test;
  an unregistered need is refused at collection, a need missing on the host FAILS the test by name.
  STATE rather than by command TEXT: no verdict may cite an environment it did not run in, so a
  mutation DURING a run is PREVENTED against the box lock and a mutation BETWEEN runs RETIRES the
  stored anchors. It reads ``sys.prefix`` of the invoking interpreter, which is what makes the
  sibling-repo false positive structurally impossible rather than merely fixed.
* :mod:`dev_lab.dev.installdoor` -- the OTHER half of ``dep``'s invariant: ``dep`` decides WHEN
  an environment may move, this whether a path that moves one delivers the DECLARED build of a
  requirement carrying no ref -- MEASURED per tool, not read off a flag name, which is why the
  reverting door found here was a git hook and not a Makefile target.
* :mod:`dev_lab.dev.doorcensus` -- the question above it, which no per-repo guard can answer
  about itself: **was this repo's door set ever looked at, and is it still what was measured?** One
  row per repo per door by EQUALITY, not a floor; plus DECLINED rows, so a door left out is
  distinguishable from one nobody looked at, and SHARED rows, stored in one repo and RUN in others.
* :mod:`dev_lab.dev.syncscope` -- the OTHER half of what a sync does, which the two above are
  blind to by construction: they judge the BUILD one distribution arrives at, this the POPULATION
  left behind, after ``uv sync`` with no ``--extra`` took a box from 113 to 30 distributions while
  delivering the declared build. A tree with no pytest reads as BROKEN, not as UNEQUIPPED, and the
  answer is a JOIN never a property of the command: ``--extra all`` means whatever that repo's own
  manifest says, which in consumer-a is six extras and neither ``dev`` nor ``img-to-cad``.
* :mod:`dev_lab.dev.collectscope` -- the half ``syncscope`` names as UNMEASURABLE in its own
  docstring, which needs a second text to answer: the TEST TREE. A scope that scored COMPLETE still
  leaves a repo with NO VERDICT when a module-scope import is gone, because pytest IMPORTS what it
  collects and a collection error judges nothing. The join is IMPORT name to DISTRIBUTION name and
  they differ; reading that from installed metadata was measured and REFUSED, since an already-pruned
  environment answers that a distribution does not exist. A guard DEGRADES and a skip mark does not.
* :mod:`dev_lab.dev.synccensus` -- that reader pointed at the selections the family makes, which
  are mostly in a different repo from the command that syncs: one shared CI workflow builds its
  extras from each caller's ``extras:`` line. EQUALITY on scope and on the stranded set, plus a
  DERIVED scan refusing a pruning command no row accounts for. Not re-exported below.
* :mod:`dev_lab.dev.collectcensus` -- ``collectscope`` pointed at the selections a repo makes:
  one row per (repo, selection) recording what its test tree would strand, degrade or leave
  unresolved, by EQUALITY both ways, plus the audit refusing a residue name the manifest already
  answers. The kit holds only its own row; each consumer declares its rows and calls
  ``assert_reaches`` over its own checkout. Not re-exported below.
* :mod:`dev_lab.dev.ruffwaivers` -- the two ruff waivers WIDER than an ignore, ``exclude`` and
  ``per-file-ignores``, read across every spelling ruff honors from the config ruff RESOLVES, and
  ``assert_waivers_declared``, which refuses an undeclared waiver and a stale row alike. A repo
  declares its own rows; the kit ships the reader and the refusal. Not re-exported below.
* :mod:`dev_lab.dev.privatemarkers` -- the scan a PUBLISHED repo runs over every tracked file:
  generic patterns (home paths, non-reserved e-mails, chat ids, cloud folder names) plus an optional
  machine-local denylist reported by kind only. Each consumer calls ``scan_tree`` over its own
  checkout from one test. Not re-exported below.
* :mod:`dev_lab.dev.reword` -- a new message for an UNPUSHED commit, re-committed onto a fresh ``-reworded`` branch.
* :mod:`dev_lab.dev.security` -- the three scans a head passes before a merge: ruff ``S`` under the
  family's declared ignores, a tracked-credential scan reported by digest only, and the ``uv.lock`` pins
  against OSV. Not re-exported below.
* :mod:`dev_lab.dev.ephemeralrefs` -- TRACKED-CITES-NO-EPHEMERAL: no tracked file cites what git
  ignores, nothing untracked under a stray root (``scratch/``), and no machine-local path. Not re-exported below.
* :mod:`dev_lab.dev.evidencestatus` -- the evidence record's producer: ``verify --post`` (PROPOSED) posts
  ``evidence/verify`` on the head a clean run measured (D320). Not re-exported below.
* :mod:`dev_lab.dev.evidencerefs` -- EVIDENCE-OUTLIVES-OUTPUT: no tracked Python literal or TOML/YAML/JSON
  value records output-tree content as its evidence. Not re-exported below.
* :mod:`dev_lab.dev.guardcollection` -- the zero-collection control: a rule's test mechanism that collects
  nothing or is skipped or xfailed whole is named. Not re-exported below.
* :mod:`dev_lab.dev.uvpin` -- the session-start line for an inherited ``UV_PYTHON`` the checkout's requires-python
  refuses, naming its two doors. Not re-exported below.
* :mod:`dev_lab.dev.volumefloor` -- the session-start line for a checkout volume under its ``[storage]`` free-space
  floor, naming the reclaim door. Not re-exported below.
* :mod:`dev_lab.dev.devdocs` -- the family's MECHANISM DOCS as DATA: one row per page under this
  repo's ``docs-src/dev/``, with the pointer table a consuming repo RENDERS instead of copying. The
  prose itself is deliberately NOT here -- ``tests/test_arch_rules_pages.py`` refuses markdown under
  ``src/`` -- so what ships is the table of contents, which is the half that rots when four repos
  hand-maintain it. Not re-exported below.
* :mod:`dev_lab.dev.envseat` -- one canonical environment seat shared by verdicts and mutations,
  independent of the box CPU seat. Not re-exported below.
* :mod:`dev_lab.dev.shadow_build` -- measuring a rebuilt native extension WITHOUT installing it.
  Each worktree owns its venv; ``maturin develop`` still mutates the interpreter a verdict may be
  running in -- the :mod:`~dev_lab.dev.dep` hazard arriving through a build tool, which takes no
  lock and asks nobody. So it BUILDS a wheel, UNPACKS it (a wheel is a zip) and SHADOWS the
  installed copy via ``PYTHONPATH``, refusing any output path inside ``sys.prefix``; and it times
  the two arms A/B/A/B, because a block design charges a shared box's drift to whichever arm ran
  during it. It reports a KERNEL ratio and deliberately carries no end-to-end figure: the weight
  that would produce one is a property of the consuming repo's cases. Not re-exported below.
* :mod:`dev_lab.dev.ab_bench` -- the other half of that measurement: an IN-PROCESS seam, where
  its sibling times CHILD PROCESSES. The difference is the failure modes, not the scale. There may
  be more than two arms; an arm may legitimately REFUSE an input its rivals accept, which is an
  ANSWER and is recorded rather than aborted on; and an arm may pay a one-time setup, which is
  amortized over a recurrence count the CALLER measured, never over 1 and never over 0. A refused
  arm reports no median at all, because a candidate timed only on the inputs it accepted has
  selected its own sample. Whether a seam can be DISPATCHED on at all is asked rather than assumed,
  and the pairs that forbid it are named. NOT RE-EXPORTED.
* :mod:`dev_lab.dev.testfacts` -- what a test FILE declares about itself, and one assertion
  SHAPE (a test whose assertions are ALL ``is not None``, which cannot fail behaviorally), read from
  the AST and never by collecting: collection IMPORTS, and a census that collects starts MATLAB to
  find out whether a test starts MATLAB. Marks, ``timeout`` literals, ``test_``-prefixed functions
  and that shape are facts about PYTEST and are shared; which marks name a vendor, which paths a tier
  claims and what its wall is arrive as PREDICATES the consumer supplies. The partition is
  first-match-wins with a REQUIRED residual bucket, because the population that matched nothing -- in
  a slow tier for no reason any code can read -- is the reading the whole instrument exists for. Not
  re-exported below: ``collect`` and ``census`` say nothing about their subject once flattened.
* :mod:`dev_lab.dev.selfbuild` -- the one environment mutation that is NOT a dependency change:
  installing a wheel this workspace built from the checkout you are standing in. It composes with
  :mod:`~dev_lab.dev.dep` rather than repeating it -- that door decides WHEN an environment may
  move, this one decides WHOSE wheel may go through it in :attr:`~dev_lab.dev._dep_pip.Mode.PINNED`.
  Without the ownership half, ``--no-index`` is a safety catch on a loaded gun: it stops an index
  being read and says nothing at all about ``pip install ./somebody-elses.whl``. The set of
  distributions a workspace builds is READ from the manifests the caller hands in, never spelled in a
  guard, and an empty set refuses everything rather than comparing vacuously. Not re-exported below.
* :mod:`dev_lab.dev.famconfig` -- the family's CONFIG artifacts as one BASE plus a named DELTA,
  rendered, with a guard that reds on a hand edit rather than letting it drift. A consumer therefore
  has two states and no third: it reads the family artifact, or it declares its delta. The measured
  counts, why a DROP is a mapping-to-its-reason and never a set, why an addition may be ANCHORED
  inside a rendered block, why ``REQUIRED`` exists beside ``RENDERED``, and why `[tool.ruff]` is
  deliberately absent are all in that module's own docstring. Not re-exported below.

R4 PHASE 1, THE ``scripts/gate/`` AND ``scripts/repo/`` MECHANISMS (2026-09-17) -- eight modules,
family half only, no consumer re-pointed, none re-exported. ONE LINE EACH AND THE BREVITY IS FORCED: this file entered
the tranche at 387 lines against a 400-line band, so the reasoning stays in each module's own
docstring rather than being copied here -- and the NEXT module to arrive must split this inventory.

* :mod:`dev_lab.dev.codeplace` -- the placement map; code under DECLARED roots.
* :mod:`dev_lab.dev.kitretired` -- the hook files the kit's earlier layouts wrote, and the follow that removes them.
* :mod:`dev_lab.dev.strayleaks` -- trees the suites left outside every temp root, named and removed only by proof.
* :mod:`dev_lab.dev.strays` -- no untracked, unclaimed file in a checkout.
* :mod:`dev_lab.dev.retiredfiles` -- files a retirement declared gone: each checkout's own rows, never the leaf's.
* :mod:`dev_lab.dev.retired` -- the one layered retired-name registry (D625): classified rows, one refusal, Rust table.
* :mod:`dev_lab.dev.scratch` -- scratch is visible to git, never committed; each entry is promoted or discarded.
* :mod:`dev_lab.dev.scratchorphans` -- ownerless scratch entries, reported to their task's seat, else the integrator.
* :mod:`dev_lab.dev.scratchtree` -- `worktrees --scratch` makes a throwaway tree, `--discard` removes it now.
* :mod:`dev_lab.dev.reportplace` -- no agent-written Markdown under ``output/``; a written report is a memory entry.
* :mod:`dev_lab.dev.datedlog` -- one dated log layout; the base has NO DEFAULT (four repos, four answers).
* :mod:`dev_lab.dev.shards` -- a partition, the AND over a shard set, and a required population FLOOR.
* :mod:`dev_lab.dev.bypath` -- a by-path load as a CALL: one object per FILE, nothing to suppress.
* :mod:`dev_lab.dev.seams` -- rebinding for measurement WITH the undo; an unresolved seam is reported.
* :mod:`dev_lab.dev.gatebase` -- the NARROWEST admitted ancestor of HEAD; refs arrive with NO DEFAULT.
* :mod:`dev_lab.dev.treedirt` -- did the tree MOVE while judged; identity stays with ``content``.
* :mod:`dev_lab.dev.symcov` -- public symbols of one tree found in another; the floor is REQUIRED.
* :mod:`dev_lab.dev.forge` -- the forge a checkout lives on, from its remote; the HTTPS transport and one API call.
* :mod:`dev_lab.dev.forgerule` -- branch protection against a DECLARATION; INERT is its own standing.
* :mod:`dev_lab.dev.forgeprotect` -- ``forge protect plan|check|apply``: ``[tool.dev_lab.protection]`` rendered as a
  GitHub ruleset or a Gitea branch protection per branch role, contexts derived from the rendered workflows.
* :mod:`dev_lab.dev.forgefailure` -- how a forge answer reads: an answer, transient, a refused call or credential.
* :mod:`dev_lab.dev.forgepr` -- ``forge pr close|edit|retarget``: one PR's state, body or base written, a reason or
  text required; a landing moves the PRs stacked on a head it deletes (#1003).
* :mod:`dev_lab.dev.forgework` -- issue/PR verbs over Gitea/GitHub REST, no ``gh``/``tea``.
* :mod:`dev_lab.dev.forgeclient` -- the one place a forge ``Client`` is built (``client_for``, ``stored_client``).
* :mod:`dev_lab.dev.forgestamp` -- the ``HARNESS_*`` provenance line a created body opens with.
* :mod:`dev_lab.dev.forgememo` -- one poller pass's forge reads, answered once (a write empties it).
* :mod:`dev_lab.dev.forgelabels` -- labels by NAME on both forges: resolved to ids, created, put on an issue.
* :mod:`dev_lab.dev.forgepublish` -- ``forge request``: publish a request only when a host could reproduce it.
* :mod:`dev_lab.dev.forgerepo` -- ``forge repo bootstrap --at <sha>`` (PROPOSED): an empty origin's first branches.
* :mod:`dev_lab.dev.forgestatus` -- a verdict PUBLISHED as a commit status (INCONCLUSIVE: ``error``).
* :mod:`dev_lab.dev.statuscontinuation` -- a status description past its forge's limit continues, never cut.
* :mod:`dev_lab.dev.forgewatch` -- ``forge watch <sha>...``: read-only, verdicts until one sha settles or a deadline.
* :mod:`dev_lab.dev.forgeci` -- ``forge ci logs|artifact <ref>``: read-only, a CI run's job logs and artifacts.
* :mod:`dev_lab.dev.forgecirefusal` -- what a failed CI read says, and the door its cause names.
* :mod:`dev_lab.dev.forgestuck` -- STUCK-RUN-CANCEL: ``forge cancel-stuck <sha>`` scancels only its stuck forge tasks.
* :mod:`dev_lab.dev.forgeoutbox` -- a status KEPT until its commit is on origin, then posted with its record.
* :mod:`dev_lab.dev.forgerecords` -- run records as cleanable forge attachments; ``records prune``.
* :mod:`dev_lab.dev.forgerecordkeep` -- what a records prune keeps: record names, live shas, the selection.
* :mod:`dev_lab.dev.forgerecordpurge` -- generation-less unit results deleted once: ``--dry-run`` or ``--apply``.
* :mod:`dev_lab.dev.forgerecordfailures` -- a failed part's red ids read from its run record: ``records failures``.
* :mod:`dev_lab.dev.forgeunit` -- compute units on the forge: shared results (first wins), a unit offered as a Job.
* :mod:`dev_lab.dev.toolrelease` -- a pinned tool release (rclone): sha256-checked, installed user-space.
* :mod:`dev_lab.dev.familyroot` -- the MAIN checkout and the family root, from git alone (no lab-commons subpackage).
* :mod:`dev_lab.dev.commonsfloor` -- COMMONS-BELOW-FLOOR: a kit missing a lab_commons module names its heal.
* :mod:`dev_lab.dev.uvrelease` -- the lock writer is the pinned uv release, sha256-checked, installed beside any other.
* :mod:`dev_lab.dev.fetchedrefs` -- origin's refs as last fetched: tips, commit times, a ref's recent core-hours.
* :mod:`dev_lab.dev.forgeorigin` -- the commit-msg ``Forge-Host:`` stamp a ``[priority] hosts`` entry matches.
* :mod:`dev_lab.dev.forgetake` -- the claim pass of a tick: each ranked candidate claimed while it admits.
* :mod:`dev_lab.dev.partproducer` -- what produces a part off a cluster: cargo its own, every other the declared.
* :mod:`dev_lab.dev.forgerequest` -- a request: a head's status-declared job ranked, admitted and run on the part path.
* :mod:`dev_lab.dev.forgerequestfull` -- ``forge request full --sha|--pr``: re-queue a served head's stalled parts.
* :mod:`dev_lab.dev.forgeseatrequest` -- a verification cluster seat runs a claimed request as a bounded Slurm job.
* :mod:`dev_lab.dev.casestep` -- a case request on its pinned research seat: the repo's declared case entry as one
  array item (PROPOSED, consumer system-level D9).
* :mod:`dev_lab.dev.forgerequestline` -- the asker line a request status carries: who asked, paths, deadline, pins.
* :mod:`dev_lab.dev.forgerequesthost` -- how a serve host treats a request: trust, the unadmitted reminder, its verdict.
* :mod:`dev_lab.dev.forgerequestreap` -- a request carried to a moved head, expired at its deadline; issues drained.
* :mod:`dev_lab.dev.typedrefusal` -- a reader's declaration refusal as a type: one named line and door at every door.
* :mod:`dev_lab.dev.forgerequestpaths` -- a tests request's files read at its sha: roots, blobs, refusals, placement.
* :mod:`dev_lab.dev.forgetick` -- requests derived from origin; the best feasible one claimed each tick.
* :mod:`dev_lab.dev.forgecred` -- how a stored secret (:mod:`lab_commons.credentials`) meets a forge.
* :mod:`dev_lab.dev.forgedemand` -- SHARED DEMAND: the forge's run records folded into the learned cache.
* :mod:`dev_lab.dev.forgeclaim` -- a claim is a pending status with a lease; the earliest wins the race.
* :mod:`dev_lab.dev.forgecoalesce` -- one run per coalesced ref and part in flight; the tip waits behind it.
* :mod:`dev_lab.dev.roles` -- who performs each forge role (tests, review, merge, promote, prune) of a repo: an
  executor KIND (``ci``, ``hpc``, ``host``) the family layer binds in ``[roles.<forge>]``, never the repo; and its
  ``optional_needs`` parts, never a merge condition; every consumer derives from it.
* :mod:`dev_lab.dev.rolecheck` -- refuses what contradicts the binding: a retired placement, a workflow nothing
  renders, a CI-tested repo without its ``ci.yml``, a host ``[serve]`` off an HPC account, a required part nothing
  produces.
* :mod:`dev_lab.dev.forgeschedule` -- ONE derived work queue: value per cost, aging, budgets, starvation.
* :mod:`dev_lab.dev.forgequeue` -- ``forge queue``: queue, runs in flight, hosts and starvation, from the forge.
* :mod:`dev_lab.dev.forgequeueshow` -- the `forge queue` view rendered as the lines a human reads.
* :mod:`dev_lab.dev.forgephases` -- where a forge read's time went: forge HTTP, git fetch, local git, compute.
* :mod:`dev_lab.dev.forgehosts` -- one host card per serving host, edited in place on the forge.
* :mod:`dev_lab.dev.hostsissue` -- the one ``forge hosts`` issue the cards hang on: found oldest-first, or refused.
* :mod:`dev_lab.dev.forgepoller` -- ONE POLLER PER REPO: a lease on the hosts issue picks the host that polls.
* :mod:`dev_lab.dev.forgesettled` -- a commit whose every part is settled is read once, its history kept.
* :mod:`dev_lab.dev.forgeprovides` -- what a host provides (machine-file ``[capabilities]``); no live host
  having a part's need-set is named.
* :mod:`dev_lab.dev.issuekind` -- an issue is a need, defect or decision; routine notices live on the host card.
* :mod:`dev_lab.dev.issuetracked` -- an integrator-tracked issue opens on a plan and closes on a sha on origin.
* :mod:`dev_lab.dev.taskissue` -- one task, one issue: ``state:`` and ``owner:`` labels, ``forge task state``, and
  the landing that closes the issues a PR names.
* :mod:`dev_lab.dev.taskindex` -- the declared queue issue's one generated index comment (``forge queue --render``).
* :mod:`dev_lab.dev.queuecomment` -- QUEUE-IS-GENERATED: a hand comment on the queue issue names the task-issue door.
* :mod:`dev_lab.dev.rulingcomment` -- BROADCAST-FROM-JOURNAL and RELAY-IS-NOT-DONE (PROPOSED): a hand comment on
  the standing-orders issue, or one stating an unjournaled ruling, names ``task decide --broadcast``.
* :mod:`dev_lab.dev.forgetidy` -- ``forge tidy``: issues never rot: finished, idle and retired-marker leftovers go.
* :mod:`dev_lab.dev.forgerun` -- a cluster part as a resumable tick: on-disk run state advanced per serve call.
* :mod:`dev_lab.dev.forgesupersede` -- NEWEST-HEAD-ONLY: a superseded or landed run drained, settled ``superseded by``.
* :mod:`dev_lab.dev.forgescope` -- what a head runs: the full suite on the integration tip, else what its diff reaches.
* :mod:`dev_lab.dev.forgerunpost` -- a cluster run's forge posts (progress, release), saved steps and alarms.
* :mod:`dev_lab.dev.forgerunstate` -- a cluster run's state file, its schema upgrades, and the Slurm protocol.
* :mod:`dev_lab.dev.shatree` -- a local part judged in a tree AT the claimed sha, its own env, removed after.
* :mod:`dev_lab.dev.forgeoom` -- an OOM-killed task floors every file it ran at its ask, in the folded record.
* :mod:`dev_lab.dev.forgeslurm` -- the Slurm side of a cluster run, and the account's standing read locally.
* :mod:`dev_lab.dev.forgesubmit` -- a cluster submit (build, collection) in its own process and lock, off the tick.
* :mod:`dev_lab.dev.slurmkilled` -- the jobs ``sacct`` says Slurm killed for memory or time, and what each used.
* :mod:`dev_lab.dev.slurmstall` -- which RUNNING forge tasks stopped progressing past their walls (the stall watch).
* :mod:`dev_lab.dev.hpcusage` -- an account's last day from its one ``sacct`` read: run budget and card table;
  ``report --json``, every declared grant's day, quota and budget for a reader outside dev-lab.
* :mod:`dev_lab.dev.forgeship` -- a cluster run's declared outputs stored on the serve path, and the
  store cleanup its host owns.
* :mod:`dev_lab.dev.quotawatch` -- an account's quota against the declared warn and refuse lines, files and bytes.
* :mod:`dev_lab.dev.accountsweep` -- the caller's retention rules streamed to an account too full to update its kit.
* :mod:`dev_lab.dev.oldcopies` -- the copies an account's old layout left behind, and the retention rule removing them.
* :mod:`dev_lab.dev.retention` -- the storage retention pass serve runs every tick, and its quota alarm.
* :mod:`dev_lab.dev.retentionplan` -- what retention deletes: a tree or env once nothing in flight needs it.
* :mod:`dev_lab.dev.retentionrust` -- the rust rules of retention: unpinned toolchains and stale extracted crates.
* :mod:`dev_lab.dev.retentionheld` -- who holds a cluster account's files, named beside a ``lacking files`` refusal.
* :mod:`dev_lab.dev.retentionfailed` -- which failed runs keep their tree and state: the ruled 30-day window.
* :mod:`dev_lab.dev.retentionqueue` -- which runs the Slurm queue occupies, and what an unreadable queue keeps.
* :mod:`dev_lab.dev.diskusage` -- an account's quota (`mmlsquota`) or a disk's usage, and what one path holds.
* :mod:`dev_lab.dev.artifacts` -- the artifact store: declared outputs packed once, the backend
  chosen by size, one shared library whose every writer cleans only its own runs.
* :mod:`dev_lab.dev.artifactstores` -- the run-id and key rules, the ``Ref``, and the forge and
  rclone backends.
* :mod:`dev_lab.dev.artifactfolder` -- the folder backend: archive before manifest, idempotent, no aliases.
* :mod:`dev_lab.dev.artifactpack` -- declared outputs collected under a footprint budget and packed indexed.
* :mod:`dev_lab.dev.artifactindex` -- an archive's member facts in the record, its catalogue and selection.
* :mod:`dev_lab.dev.artifactscan` -- a packed archive verified against its complete index, read-only.
* :mod:`dev_lab.dev.artifactrestore` -- a selection materialized into a fresh owned root, its receipt last.
* :mod:`dev_lab.dev.forgeaffinity` -- HPC account affinity: verify accounts claim a verify part first.
* :mod:`dev_lab.dev.forgeapp` -- a GitHub App as a forge identity: its JWT, installation token and client.
* :mod:`dev_lab.dev.forgealarm` -- silent failures of an unattended host as one routed line and alerts.
* :mod:`dev_lab.dev.forgefleet` -- a platform with no live host, or a tick serving nothing, alarms once per episode.
* :mod:`dev_lab.dev.hostalarm` -- D54: a host pressed for disk/memory/CPU tells its agents (hook) and humans.
* :mod:`dev_lab.dev.pushgate` -- PUSH ADMISSION: lanes and integration free, the trunk every forge part green.
* :mod:`dev_lab.dev.forgeissue` -- issue state DERIVED from origin refs and the lane parts; the ``issue`` reads.
* :mod:`dev_lab.dev.issueclaim` -- leased issue claims (CLAIM-UNIQUE) and the queue body rendered from them.
* :mod:`dev_lab.dev.issuecomments` -- an issue's comments, one comment, the repo-wide listing.
* :mod:`dev_lab.dev.forgeasks` -- ``forge asks``: every unanswered ``Ask:`` line on an open thread.
* :mod:`dev_lab.dev.forgetaskplan` -- a tracked task's plan, scope at ready and closure derived from origin.
* :mod:`dev_lab.dev.forgeroute` -- a run record's reds grouped by ``[tool.dev_lab.areas]``, one issue per area.
* :mod:`dev_lab.dev.integrator` -- the merge queue DERIVED from origin refs and the tests/<part> parts.
* :mod:`dev_lab.dev.trialmerge` -- what a merge WOULD do (behind, conflicts) from objects alone, no checkout.
* :mod:`dev_lab.dev.ratchetmerge` -- the ``ratchet-min`` git merge driver: a TYPES-RATCHET record conflict resolves
  to the per-owner minimum; any other hunk stays a conflict.
* :mod:`dev_lab.dev.toolcensus` -- the tool census: what third-party tools this seat really has, measured, beside
  what its machine file declares (``--post`` publishes the host card).
* :mod:`dev_lab.dev.forgepulls` -- PR list/retarget, ONE marker-found comment per subject, the incremental issue
  read, both forges.
* :mod:`dev_lab.dev.integrate` -- ``promote <sha>``: ORIGIN's trunk fast-forwards, by a non-forced push, to a
  full-PASS integration commit; no checkout or local branch is touched.
* :mod:`dev_lab.dev.forgesync` -- ``forge sync``: a child merges integration, plus only the refs it watches.
* :mod:`dev_lab.dev.syncsettle` -- the merge a failed sync step left: aborted when only its own, else named.
* :mod:`dev_lab.dev.forgeintegration` -- ``forge integration``: per child branch, one comment or status.
* :mod:`dev_lab.dev.forgelanes` -- the origin branches tracked, a PR head fetched, the PR a pushed lane lands by.
* :mod:`dev_lab.dev.forgeabsorbed` -- a task head inside an open one leaves its run to that one.
* :mod:`dev_lab.dev.forgebatch` -- the integrator's current merge batch goes before the heads it folds.
* :mod:`dev_lab.dev.forgekeep` -- a cluster serve's landing, tidy and sweep in a process beside its turn.
* :mod:`dev_lab.dev.forgelandfirst` -- a serve turn merges the decided pull requests before anything long.
* :mod:`dev_lab.dev.forgemerge` -- the merge decision: may a reviewed, clean PR merge into integration now.
* :mod:`dev_lab.dev.failprint` -- a failure fingerprint: a test id plus the subjects its failure names.
* :mod:`dev_lab.dev.forgemergewaits` -- what a PR head's posted statuses lack before it merges.
* :mod:`dev_lab.dev.forgemergecall` -- the forge's merge calls: merge a judged head (its head deleted losslessly).
* :mod:`dev_lab.dev.forgemergeready` -- ``forge merge ready``: post the decision and merge a ready head.
* :mod:`dev_lab.dev.forgemessages` -- the merge decision's message condition, judged by the repo's own hook row.
* :mod:`dev_lab.dev.forgeautosync` -- the serve tick merges integration into a ``pr/*`` head whose lock alone conflicts.
* :mod:`dev_lab.dev.syncpins` -- a sync never rolls a lane back: each git pin carried to the side containing the other.
* :mod:`dev_lab.dev.forgenotice` -- ``forge notices``: a red, conflicting or stalled PR head, told to its sessions.
* :mod:`dev_lab.dev.forgetry` -- ``forge try <paths>``: named tests on a host with room now, or ``no room`` at once.
* :mod:`dev_lab.dev.forgetrain` -- ``forge train build/show/land``: N member PRs merged into one train, landed as one.
* :mod:`dev_lab.dev.forgeyield` -- a seat whose preferred run (the user's, then integration) waits holds the others.
* :mod:`dev_lab.dev.forgewait` -- a part's wait answered, bounded and seen: why a box does not admit it, until when.
* :mod:`dev_lab.dev.forgecontexts` -- the status contexts under ``tests/``: the part prefix, and those never a part.
* :mod:`dev_lab.dev.forgesecurity` -- ``tests/security``, one status per head from a serve step; a merge condition.
* :mod:`dev_lab.dev.taskkeys` -- an ai-lab task's ONE key-bundle secret: its derived name and stdin loader.
* :mod:`dev_lab.dev.forgesecrets` -- ``forge secrets store|sync --task``: a task's bundle kept once in the credential
  store, set on every family member.
* :mod:`dev_lab.dev.forgereview` -- ONE review per PR by the declared command: advice; only security blocks.
* :mod:`dev_lab.dev.forgereview_claim` -- a head's review claim: who may take it, a retry, a review that did not run.
* :mod:`dev_lab.dev.forgereview_declared` -- the review a repo declares, read from the integration branch a PR trusts.
* :mod:`dev_lab.dev.forgereview_command` -- whether this host can start the review command, and running it.
* :mod:`dev_lab.dev.forgereview_batch` -- the review's model batch: its state on the PR, one wait per review, resumed.
* :mod:`dev_lab.dev.forgereview_findings` -- the findings JSON that command prints, read at a known version only.
* :mod:`dev_lab.dev.forgereview_advice` -- the one-shot review's comment and status: advice; a security finding holds.
* :mod:`dev_lab.dev.forgereview_identity` -- who reviews: only the forge posts a status; no author reviews its head.
* :mod:`dev_lab.dev.forgereview_independent` -- review by another session: an author session never approves its head.
* :mod:`dev_lab.dev.forgereview_summary` -- a review's opening: what the PR does, and what changed and why.
* :mod:`dev_lab.dev.reviewbudget` -- a PR's review capped in USD inside the family's month, fitted.
* :mod:`dev_lab.dev.reviewcap` -- a review that did not run is waived at the merge, warned and recorded, never passed.
* :mod:`dev_lab.dev.reviewbundle` -- a PR head's review bundle: the changed files both sides, checked against the forge.
* :mod:`dev_lab.dev.reviewforgediff` -- the forge's own diff of a PR, parsed: a review bundle is held to its paths.
* :mod:`dev_lab.dev.forgereview_gate` -- the one review gate merge, merge-ready and Break-Glass read.
* :mod:`dev_lab.dev.forgereview_bundle` -- ``forge review judge``: the judge host fetches, prepares and judges a bundle.
* :mod:`dev_lab.dev.reviewgate` -- the ONE predicate of a reviewed head, for the merge and Break-Glass.
* :mod:`dev_lab.dev.reviewturn` -- the review runs last and is advisory: the merge decision says a head waits or is due.
* :mod:`dev_lab.dev.reviewgitauth` -- the review door's forge tokens, read from files, never from an environment.
* :mod:`dev_lab.dev.forgerunshow` -- ``forge run show`` (what a cluster run published), ``run supersede|withdraw``.
* :mod:`dev_lab.dev.forgewithdraw` -- ``forge run withdraw``: a PR tip's claims released retryable, its tasks cancelled.
* :mod:`dev_lab.dev.memoryadds` -- MEMORY-SHAPE's change half: memory is added to, never edited, deleted or moved
  but by the shapes it names (an approved redacting rename among them).
* :mod:`dev_lab.dev.memoryentry` -- one memory entry's text: its shape, a merge's citations, non-narrative edits.
* :mod:`dev_lab.dev.memory` -- memory written (add, amend, redact, rename) and searched, at each repo root, no index.
* :mod:`dev_lab.dev.remretired` -- REM-RETIRED: rem's leftovers refused; the repo migration, the machine uninstall.
* :mod:`dev_lab.dev.ledgerguard` -- LEDGER-WRITES-THROUGH-ITS-DOOR: a task file is written by the ledger CLI alone.
* :mod:`dev_lab.dev.nativewheeljobs` -- the jobs of the native ``wheels.yml``: build, test, sdist test, publish.
* :mod:`dev_lab.dev.nativewheels` -- ``[tool.dev_lab.native] wheels``: the opt-in native wheels and their options.
* :mod:`dev_lab.dev.sitedeploy` -- ``[tool.dev_lab.deploy]``: the opt-in site deploy on the trunk's advance.
* :mod:`dev_lab.dev.rendergoldens` -- every family render of the declaration fixtures, pinned byte for byte as goldens.
* :mod:`dev_lab.dev.forgetakeover` -- ``forge review again|takeover|cap|run``: the review's doors (takeover is advice).
* :mod:`dev_lab.dev.forgereview_job` -- the forge's review job: ``review run --pr N`` on its one PR, and its exit.
* :mod:`dev_lab.dev.forgereview_scope` -- what a review reads: the own change, minus generated files, in lens slices.
* :mod:`dev_lab.dev.forgereview_stands` -- a review that stands, or is asked again: a later head reuses the verdict.
* :mod:`dev_lab.dev.seatreview` -- another seat's security review stands in until the judge's first verdict.
* :mod:`dev_lab.dev.judgefindings` -- the judge's findings at landing: security holds, the rest become backlog rows.
* :mod:`dev_lab.dev.trunkred` -- a red base verdict on the integration tip is filed, per failing test, to its owner.
* :mod:`dev_lab.dev.ownedfiles` -- every source file and data/cases/<dir> has one owning task: refused when added.
* :mod:`dev_lab.dev.judgelenses` -- ``forge review missed|lenses``: the judge learns from the lenses it missed.
* :mod:`dev_lab.dev.reviewlenses` -- the family review lens table the judge's prompt carries.
* :mod:`dev_lab.dev.reviewcode` -- what a review reads as code; the review job's first step settles a PR with none.
* :mod:`dev_lab.dev.forgereview_runtimes` -- where this host keeps a review command's interpreters (``[runtimes]``).
* :mod:`dev_lab.dev.reviewruntime` -- the host's ai-lab review runtime, built from the commit dev-lab's lock pins.
* :mod:`dev_lab.dev.metrics` -- the toolchain's baseline: refusals and hand actions, one JSONL per kind (record).
* :mod:`dev_lab.dev.metrics_compute` -- the plan's figures from the recorded lines, forge pulls and git landings.
* :mod:`dev_lab.dev.metrics_report` -- the family's metrics over one window, and the metrics CLI.
* :mod:`dev_lab.dev.walls` -- the wall ledger: every refusal is a session's wall; one naming no door holds the stop.
* :mod:`dev_lab.dev.standby` -- the family standby marker; a fresh posted standby is a resting state (D218).
* :mod:`dev_lab.dev.blobfetch` -- fetch what a partial clone lacks in one request per chunk, before git reads it.
* :mod:`dev_lab.dev.mergetick` -- GitHub's merge tick asked by event (no cron); a disabled declared workflow a wall.
* :mod:`dev_lab.dev.mergeaudit` -- a merge may not lose or rewrite a test in silence: the three-way audit at commit.
* :mod:`dev_lab.dev.cargoargv` -- how each command of the cargo part is spelled, for the box and the cluster alike.
* :mod:`dev_lab.dev.cargoshared` -- a cluster run's crates are unpacked once, before its cargo tasks start.
* :mod:`dev_lab.dev.msystree` -- the parent Git Bash knows of a process whose Windows parent is gone.
* :mod:`dev_lab.dev.mergecompiles` -- break-glass lands no PR whose merge into its base does not compile.
* :mod:`dev_lab.dev.compileinputs` -- what a Rust build can read of a git tree, as one digest.
* :mod:`dev_lab.dev.compilereceipt` -- what compiled once, on any host, no landing compiles again.
* :mod:`dev_lab.dev.mergedimports` -- the names a tree imports from its own Python that nothing there binds.
* :mod:`dev_lab.dev.nativenames` -- the names a tree's own pyo3 crates register, read from their Rust.
* :mod:`dev_lab.dev.mergeloss` -- the landing asks it again: a test the trunk loses to a merge that names it nowhere.
* :mod:`dev_lab.dev.mergesuspects` -- which merges of a branch can have lost a test: the few the landing audits.
* :mod:`dev_lab.dev.testsource` -- the tests a Python or Rust file defines, by name and fingerprint.
* :mod:`dev_lab.dev.rangebase` -- the family's one answer to where *head*'s range starts, for every range-reading check.
* :mod:`dev_lab.dev.mergeresolution` -- a conflicted merge names, per conflicted file, how it was resolved and why.
* :mod:`dev_lab.dev.labsession` -- the native session stamped as ``Lab-Session: <agent>:<native id>`` at commit-msg.
* :mod:`dev_lab.dev.pradmit` -- PR advice: NO-STACKED-PRS told at ``pr create``, never a refusal.
* :mod:`dev_lab.dev.forgedraft` -- DRAFT-UNTIL-READY: ``pr create`` opens a draft; ``pr ready|draft <N>``; idle alarm.
* :mod:`dev_lab.dev.forgegates` -- the ready and break-glass gates: one PR per task, evidence and D323 review at head.
* :mod:`dev_lab.dev.breakglassstatic` -- OWNER-DAG and DECLARED-LAYOUT checked on a break-glass trial-merge tree.
* :mod:`dev_lab.dev.forgeadmission` -- ``forge admission <PR>``: its gates from the live diff, one ``admission`` status.
* :mod:`dev_lab.dev.forgelanding` -- the landing gate both merge doors ask: admission, frozen, HPC verdicts, review.
* :mod:`dev_lab.dev.forgelandingboard` -- ``forge landing board``: each ready PR's age and gate; past 24 h named (D452).
* :mod:`dev_lab.dev.forgeland` -- ``forge land N...`` (PROPOSED): each PR gated, checked, merged, re-checked; one line.
* :mod:`dev_lab.dev.forgehome` -- the home of a family repo: the family catalogue names it, never a checkout's origin.
* :mod:`dev_lab.dev.forgelandverdict` -- the verdict-line grammar (no landing door requires a line, D177).
* :mod:`dev_lab.dev.forgedeadline` -- one deadline over a whole forge verb: stopped past it, naming its phase.
* :mod:`dev_lab.dev.forgegittimeout` -- a git timeout under a forge verb: retried, then a named diagnosis.
* :mod:`dev_lab.dev.forgepause` -- ``forge landing pause|resume``: one labeled issue stops every landing (D132).
* :mod:`dev_lab.dev.forgehold` -- HOLD: ``pr hold|release <N>``, a label the merge tick honors (draft refused).
* :mod:`dev_lab.dev.forgeorphan` -- an open PR still 24 h with no live owner is labeled ``owner:integrator``.
* :mod:`dev_lab.dev.forgebacklog` -- REVIEW-BACKLOG: a ready head unreviewed past ``backlog`` pages once.
* :mod:`dev_lab.dev.escapes` -- the tick's census of writes that escaped every allowed root, alarmed once.
* :mod:`dev_lab.dev.writeroots` -- WRITES-STAY-IN-THE-TREE: the write-prone roots outside every checkout, refused.
* :mod:`dev_lab.dev.shellplace` -- where a shell line's write target lands: variables expanded, loop variables bound.
* :mod:`dev_lab.dev.writeallow` -- the `[writeroots] allow` spelling judge: entries no machine may allow, and its door.
* :mod:`dev_lab.dev.taskledger` -- the ONE reader of the global task ledger and of the task a branch pr/<task>/ names.
* :mod:`dev_lab.dev.task` -- the task door: ``python -m dev_lab.dev.task``, the one writer of the task ledger.
* :mod:`dev_lab.dev.taskclaim` -- ``task start``: the claim IS the pushed branch; and its takeover.
* :mod:`dev_lab.dev.taskhead` -- a task's integration head: the head of its ONE open integration PR (PROPOSED).
* :mod:`dev_lab.dev.taskmodules` -- new work lands on a module task named explicitly; the umbrella marks itself.
* :mod:`dev_lab.dev.taskremind` -- the Stop row reminding a task branch with unpushed work to push.
* :mod:`dev_lab.dev.machinehooks` -- the session checks run from the machine's dev-lab environment, not a checkout's.
* :mod:`dev_lab.dev.ephemeralbox` -- an ephemeral box ([dev] persist) rebuilds what a reboot lost at session start.
* :mod:`dev_lab.dev.sessioncheck` -- session start: the main checkout on its integration branch, the env fitting.
* :mod:`dev_lab.dev.sidebranch` -- one side branch a task on origin, named for its topic, gone once it joined.
* :mod:`dev_lab.dev.pushnow` -- a commit on ``pr/<task>/...`` is pushed by the machine; the branches on no remote.
* :mod:`dev_lab.dev.sessionlanes` -- session stop: the lanes it touched left uncommitted or unpushed.
* :mod:`dev_lab.dev.taskjournal` -- TASK.md fields, journal and citation grammars, union repeats named.
* :mod:`dev_lab.dev.taskauthority` -- the user's grant to open or close a task, from their own prompt, spent once.
* :mod:`dev_lab.dev.taskproof` -- a task grant's or user ruling's proof: the transcript shows the user typed it.
* :mod:`dev_lab.dev.codextranscript` -- what the user typed in a Codex session, read off Codex's own transcript.
* :mod:`dev_lab.dev.agytranscript` -- what the user typed in an Antigravity session, read off its own transcript.
* :mod:`dev_lab.dev.taskreprove` -- every journaled user ruling proven again on the machine holding its transcript.
* :mod:`dev_lab.dev.taskgrantstore` -- the task authority store: one append-only JSONL history per ledger, locked.
* :mod:`dev_lab.dev.taskasks` -- the ruling-requests register: a question awaiting a ruling is ONE Q<n>.
* :mod:`dev_lab.dev.taskroute` -- each ask kind's route: PROPOSED rows, method options forum-first; the rest, user.
* :mod:`dev_lab.dev.taskdecider` -- the decider seat: a task's decision only from a seat its ``deciders`` names.
* :mod:`dev_lab.dev.taskbatch` -- several task opens and closes under ONE user approval, and a task's seat.
* :mod:`dev_lab.dev.taskroles` -- a task's standing session roles (``TASK.md`` ``roles:``, D207) under the user's grant.
* :mod:`dev_lab.dev.taskmigrate` -- the one-time move of a retired task store into the ledger; open tasks get issues.
* :mod:`dev_lab.dev.taskpublish` -- the task ledger publishes its own write: each ledger commit pushed to its origin.
* :mod:`dev_lab.dev.taskgate` -- an opt-in repo refuses an agent push from a branch naming no open task.
* :mod:`dev_lab.dev.tickholder` -- the holder record beside a cluster tick's lock: its pid, wall and phase.
* :mod:`dev_lab.dev.tmpsweep` -- the census, Stop report and age sweep over those write-prone roots.
* :mod:`dev_lab.dev.priorart` -- PRIOR-ART-FIRST: a new product module named like an existing one cites it.
* :mod:`dev_lab.dev.portmeasure` -- MEASURE-BEFORE-PORTING: a head adding a native crate carries its measured reason.
* :mod:`dev_lab.dev.purge` -- one door deletes one git-ignored, untracked named path, refusing work and stores.
* :mod:`dev_lab.dev.uvfollow` -- uv follows the version its pin needs, through WinGet or `uv self update`.
* :mod:`dev_lab.dev.commitmsg` -- the commit-msg and push-range check: `type(scope)!: subject`, owned once.
* :mod:`dev_lab.dev.issueref` -- the commit-msg check: WARNS on a malformed ``Refs #N``, never blocks.
* :mod:`dev_lab.dev.forgetask` -- what a forge write tells the bound rem task: head advice, the journal record.
* :mod:`dev_lab.dev.forgecli` -- the ``python -m dev_lab.dev.forge`` noun dispatch over the ``forge*`` doors.
* :mod:`dev_lab.dev.forgeissuepr` -- the issue/PR door ``forge issue|pr <verb>`` falls back to.
* :mod:`dev_lab.dev.forgeauth` -- ``auth login|status``: a token VERIFIED, then stored by ``git credential``.
* :mod:`dev_lab.dev.forgeauthnotice` -- at session start, one bounded ``GET /user`` per forge: a refused token named.
* :mod:`dev_lab.dev.floors` -- a scan that read NOTHING is not a clean scan; both sides, no default.
* :mod:`dev_lab.dev.foreign` -- the leaf's own tier-1 rule, made refusable: which string
  constants here name a SIBLING or a path this checkout cannot resolve. Three kinds, because they
  are not equally wrong -- executable DATA, a consumer TREE PATH, and PROSE -- and the waiver is a
  NAMED SET of evicted-by-design rows rather than a count, so a deletion lands mechanically. NOT
  RE-EXPORTED -- ``scan`` and ``kinds`` say nothing once flattened.
* :mod:`dev_lab.dev.disclosure` -- INJECTED-TEXT-IS-PROGRESSIVE: the injected-text budgets and the details pointer.
* :mod:`dev_lab.dev.family` -- who is in the family: a checkout whose own ``pyproject.toml`` declares
  ``[tool.dev_lab]`` or ``[tool.lab_commons]``; :func:`~dev_lab.dev.family.declared_table` reads dev-lab's own tables.
* :mod:`dev_lab.dev.breakglass` -- the one emergency bypass of INTEGRATION-TAKES-ONLY-FORGE-MERGES: a
  ``Break-Glass: <reason>`` trailer on every new commit, kept visible as an ``integration`` issue.
* :mod:`dev_lab.dev.forgebreakglass` -- ``breakglass open|close|ack|status`` and ``pr breakglass N``: the client of
  the forge host's break-glass WAVES (:mod:`dev_lab.ops.breakglass`); a consent credential the user granted opens one.
* :mod:`dev_lab.dev.breakglassaudit` -- ``breakglass audit``, read-only: every break-glass ``merged`` comment whose
  head its target branch does not hold (``merge-base --is-ancestor``).
* :mod:`dev_lab.dev.prcatchup` -- a queued PR head (``pr breakglass N1 N2 ... --queue``) catches up with
  integration before its merge: merged in when clean, locks taken from integration; a code conflict stops it.
* :mod:`dev_lab.dev.forgehost` -- ``forgehost reinstall``: a consented ``ops install`` of the forge host, delivered to
  the consent issuer's inbox and run by the host's ``config tick`` (:mod:`dev_lab.ops.reinstall`); no ssh.
* :mod:`dev_lab.dev.frozen` -- USER-FROZEN-FILES: the frozen files and closed tracked inventory a repo declares.
* :mod:`dev_lab.dev.corechange` -- ZERO-CORE-CHANGE: a change set touching an application and the core needs a
  recorded architecture decision; the core never imports an application, and the applications are acyclic.
* :mod:`dev_lab.dev.nativefirst` -- NATIVE-FIRST: no numeric loop or stage twin under a declared orchestration
  path, and no test comparing a native stage against its Python twin.
* :mod:`dev_lab.dev.deptable` -- a repo's root ``dependencies.toml`` (owner graph, packages, crates) read by its shape.
* :mod:`dev_lab.dev.ownerdag` -- OWNER-DAG: actual Python imports against the declared owner graph;
  :mod:`dev_lab.dev.rustdeps` is its Rust half (Cargo dependencies, std uses), :mod:`dev_lab.dev.tsdeps` its
  TypeScript workspace half (package.json dependencies).
* :mod:`dev_lab.dev.passthrough` -- NO-DETOUR: a module or crate file that only forwards names what the hop adds.
* :mod:`dev_lab.dev.ownercov` -- OWNER-COVERAGE: each declared owner meets the family line/branch bar (a repo may
  only raise it) and a floor that ratchets up; :mod:`dev_lab.dev.covreports` reads coverage.py's and
  ``cargo llvm-cov``'s JSON reports per file.
* :mod:`dev_lab.dev.depcites` -- OWNER-DAG over ``dependencies.toml`` itself: a name a row's reason cites has a row
  granting it.
* :mod:`dev_lab.dev.typecheck` -- TYPES-RATCHET: pyright's error counts per owner, a ratchet that only falls.
* :mod:`dev_lab.dev.typechanged` -- the type errors on the lines a change wrote: a targeted verify's pyright step.
* :mod:`dev_lab.dev.cargolints` -- RUST-LINTS: every Rust workspace holds the family ``[workspace.lints]`` base and
  every member inherits it.
* :mod:`dev_lab.dev.sectionrender` -- renders a family section base into a TOML file, other keys left alone.
* :mod:`dev_lab.dev.configkeys` -- CONFIG-VALUES-CARRY-UNITS: a config key never spells its unit; its value carries it.
* :mod:`dev_lab.dev.tablequantity` -- a table schema's quantity fields, parsed by one reader.
* :mod:`dev_lab.dev.oraclegc` -- the object-store objects no lock on any family branch names (ruling D86).
* :mod:`dev_lab.dev.oraclegcstore` -- the object store as oraclegc reads it, and the members a reference manifest
  root names.
* :mod:`dev_lab.dev.envreads` -- ENV-IS-READ-ONCE: the environment is read only in a repo's declared entry modules;
  the pending ledger of existing reads only shrinks; a test switch is refused in every mode.
* :mod:`dev_lab.dev.harness` -- dev-lab's ENV-IS-READ-ONCE entry: the harness context as a typed record, and the
  environment a child process inherits.
* :mod:`dev_lab.dev.complexity` -- the per-owner complexity report (fan-out, call path, public surface): a dated
  JSONL record per run and its trend view; a report, not a gate.
* :mod:`dev_lab.dev.importtime` -- the import-time report: each package's cold import cost, heaviest first; a part
  of the complexity report.
* :mod:`dev_lab.dev.consentguard` -- CONSENT-CODE-FROM-THE-USER: where granted consent credentials live, and the
  refusal of an agent writing there (:mod:`dev_lab.ops.consent`).
* :mod:`dev_lab.dev.hookbypass` -- a hook row bypassed only by the user's TOTP grant: one rule, one target, time-boxed.
* :mod:`dev_lab.dev.hookbypassdoor` -- the hook-bypass door: ``preflight`` a grant request; the engine's ``--admit``.
* :mod:`dev_lab.dev.branchset` -- ONE-BRANCH-PER-SESSION: the DECLARED branch set, and what to merge or delete.
* :mod:`dev_lab.dev.branchsetmigrate` -- a retired branchset key rewritten once (FORMATS-MIGRATE-ONCE); the merge judge.
* :mod:`dev_lab.dev.branchcensus` -- the census of a checkout beyond its branch set: undeclared origin and local
  branches, and the local ones holding unpushed work.
* :mod:`dev_lab.dev.branchfate` -- TWO-FATES: every local branch and worktree is kept for a named live owner,
  cleaned when merged with nothing unlanded, or listed with its doors by ``branchset --apply``; never parked.
* :mod:`dev_lab.dev.refspec` -- git's pre-push refspec lines, parsed once for every pre-push row that reads them.
* :mod:`dev_lab.dev.branchnotices` -- FORGE NOTICES where a session acts on its PR (pre-push,
  ``pr create``): that PR's open notices for the session, cached, read-only, bounded; never fails the verb.
* :mod:`dev_lab.dev.sessionbranch` -- the pre-push guard of every declared session branch, local reads
  only: publish = the local ref, history only grows, integration takes merges only.
* :mod:`dev_lab.dev.milestonebase` -- BASE-HOLDS-THE-MILESTONE: a pushed branch contains the highest ``v*``
  tag in the family grammar on ``origin/<integration>`` or ``origin/<trunk>``; VERSION-TAG-NEEDS-APPROVAL: an
  agent session creates a ``v*`` tag only approved.
* :mod:`dev_lab.dev.closedpush` -- NO-PUSH-ONTO-A-CLOSED-PR: a push onto a branch whose PR the forge closed
  unmerged, with no open PR for it, is refused at pre-push; an unreadable forge refuses.
* :mod:`dev_lab.dev.prcontinue` -- LANDED-BRANCH-CONTINUES: a push onto a merged PR's branch gets a continuation PR
  (``continues #N``) the forge opens: Gitea's serve tick, GitHub's ``continue.yml``, and ``forge pr continue``.
* :mod:`dev_lab.dev.branchreview` -- the ONE review record per branch: its PRs, oldest first, and every carried
  finding's disposition; what a continuation's review is scoped by and carries (``forge review carry``).
* :mod:`dev_lab.dev.prcurrent` -- PR-HEAD-IS-CURRENT: a ``pr/*`` push is warned, and the forge alarms, never refuses
  (D452: ``pr ready`` admits a stale head; the landing catches it up), when the head lacks an
  ``origin/<integration>`` landing older than the TIME lag window or its lock is not integration's
  (remedy ``forge sync``); the push is also warned when the pushing venv does not hold what that lock pins.
* :mod:`dev_lab.dev.branchpolicy` -- BRANCH-POLICY-OBSERVED: an unlanded origin branch past ``max_ahead`` or
  ``max_idle`` keeps one stable-keyed integration issue, closed when it clears; ``prune_duty`` is the ``prune``
  role's one pass, run by its executor (an hpc tick, or the forge feed of the bound host).
* :mod:`dev_lab.dev.branchactivity` -- IDLE-IS-ACTIVITY: an origin branch's idle age is its last push or PR
  activity, UNKNOWN when the forge records neither -- never its committer date (#611).
* :mod:`dev_lab.dev.branchprune` -- MERGED-BRANCHES-PRUNED: the prune role's executor deletes merged idle origin
  branches when the repo opts in, lists them when it does not, and alarms unmerged stale ones; it is the
  command line of ``delete`` and ``sweep``.
* :mod:`dev_lab.dev.branchdelete` -- LOSSLESS-DELETE and LANDED-BRANCHES-SWEPT: a branch is deleted only when
  its content is held elsewhere; ``sweep`` deletes every branch integration now contains (ancestry or content),
  after each integration move: the serve pass and GitHub's push job; a workstation's local half is reclaimrun.
* :mod:`dev_lab.dev.branchlocal` -- the LOCAL branch delete door (``branchdelete --local``): a local branch goes
  only when origin integration, a ``pr/*`` head or a declared ref contains it, never a checked-out or kept one.
* :mod:`dev_lab.dev.deletejudge` -- LOSSLESS-DELETE's one judgment: whether deleting an origin branch at a sha
  loses nothing (held by integration, another live branch or an open PR head, by content, or declared derived).
* :mod:`dev_lab.dev.pushdelete` -- LOSSLESS-DELETE at pre-push: every branch a push deletes, however spelled, is
  judged on git's ref lines; refused naming ``branchprune delete``; an unreadable forge or origin refuses.
* :mod:`dev_lab.dev.cloneremove` -- CLONE-REMOVE: ``cloneremove <path> --approved "<words>"`` removes a whole
  redundant clone, refused while a commit is on no remote, work is uncommitted or stashed, a process or a
  ``[repos]`` row holds it.
* :mod:`dev_lab.dev.doorverbs` -- DOORS-NAME-LIVE-VERBS: a door spelling ``dev_lab.dev.<module> <verb>`` names a verb
  that module's source declares (``add_parser`` or ``_VERBS``); famtests arm ``assert_doors_name_live_verbs``.
* :mod:`dev_lab.dev.prlanded` -- LANDED-PRS-CLOSE: an open PR whose head is on its base is commented and closed,
  its branch left to the prune; every serve tick, and ``forge pr close-landed``.
* :mod:`dev_lab.dev.prsuperseded` -- SUPERSEDED-PRS-CLOSE: ``forge pr close-superseded <n>... --by <pr|sha>``
  closes salvaged PRs with an evidence comment; it never deletes a branch.
* :mod:`dev_lab.dev.claudelayout` -- the CLOSED ``.claude/`` inventory: every entry declared by name in one
  constant, ``.claude/`` at the repo root only (user ruling 2026-11-24).
* :mod:`dev_lab.dev.pythontoolchain` -- the FAMILY PYTHON, one interpreter declared once: rendered into every repo's
  ``requires-python`` and ruff target, every CI sync, every bootstrap (user ruling 2026-11-27).
* :mod:`dev_lab.dev.rusttoolchain` -- the FAMILY RUST TOOLCHAIN, one exact channel rendered into every repo
  that commits Rust, plus its ``[tool.dev_lab.rust]`` delta (user ruling 2026-11-24).
* :mod:`dev_lab.dev.secretkit` -- TYPED-VALUES-ARE-SHOWN: a stale kit never prompts a person for a secret or code.
* :mod:`dev_lab.dev.secretlog` -- NEVER-LOG-SECRETS: an output sink never interpolates a credential value.
* :mod:`dev_lab.dev.claudesettings` -- the RENDERED ``.claude/settings.json``: hooks, the door allow rows and
  ``MPLBACKEND=Agg``, plus the repo's ``[tool.dev_lab.claude]`` delta (user ruling 2026-11-24).
* :mod:`dev_lab.dev.forgescarce` -- SCARCE-PARTS-BY-REACH: a scarce part runs on a PR only where its diff reaches it.
* :mod:`dev_lab.dev.unproduced` -- a resource a repo declares no part for: every reading waives it.
* :mod:`dev_lab.dev.autodoors` -- AUTO-MODE-RUNS-THE-DOORS: one door table, rendered for Claude and Codex.
* :mod:`dev_lab.dev.automode` -- REPO-AUTOMODE: the machine-local, gitignored auto-mode prose, derived per machine.
* :mod:`dev_lab.dev.worktrees` -- the local worktree door: reclaim clean, landed, unoccupied trees; list the rest.
* :mod:`dev_lab.dev.detachedtree` -- a detached tree at a commit no ref holds: its keeping door, and
  ``worktrees --discard NAME --approved`` dropping it on the user's words, recorded under ``prune/``.
* :mod:`dev_lab.dev.salvage` --``worktrees --salvage`` and ``--reap-orphans``: a tree's unreachable work is
  recorded on a salvage commit before anything is reclaimed.
* :mod:`dev_lab.dev.disposable` -- the DISPOSABLE declaration of a throwaway worktree, in its git admin directory.
* :mod:`dev_lab.dev.livesession` -- LIVE SESSION: a tree is live while its HEAD moves; a read never makes it so.
* :mod:`dev_lab.dev.reclaim` -- WORKTREE LEASES: a tree goes once its content is landed and it holds nothing else.
* :mod:`dev_lab.dev.soleholding` -- what only one tree holds: the repository`s own reader is asked before it goes.
* :mod:`dev_lab.dev.boxmigrate` -- LEDGER-MIGRATES-ON-INSTALL: each lab-commons install door migrates the box ledger.
* :mod:`dev_lab.dev.backgroundrun` -- the shared detached-run and per-repo lock helpers every background hook uses.
* :mod:`dev_lab.dev.boardroll` -- the D410 board rolls over past its comment limit: successor opened, label moved;
  a retired board is closed, locked and refuses posts (BOARD-IS-RETIRED); ``board`` names the live one (D656).
* :mod:`dev_lab.dev.repomaint` -- repository maintenance: pack and loose counts measured, git maintenance on --apply.
* :mod:`dev_lab.dev.reclaimrun` -- reclaim as a SessionStart step: detached, locked, a bounded batch, never blocks.
* :mod:`dev_lab.dev.machinereclaim` -- the machine reclaim CLOCK: on Stop, a bounded pass over all ``[repos]``.
* :mod:`dev_lab.dev.venvprune` -- superseded ``.venvs/`` across checkouts: listed with bytes, removed on ``--apply``.
* :mod:`dev_lab.dev.venvshare` -- a worktree BORROWS a built env of its key: an overlay over the donor, lent-kept.
* :mod:`dev_lab.dev.diskfull` -- DISK-FULL: a write a full volume failed names the volume, its holders, the door.
* :mod:`dev_lab.dev.sshhold` -- ONE authenticated ssh connection per work session, held by a detached holder.
* :mod:`dev_lab.dev.sshholdstate` -- a held session's state file and the append-only audit of every verb.
* :mod:`dev_lab.dev.sshholdwire` -- the client's half of the holder's protocol: the request and the marker frame.
* :mod:`dev_lab.dev.sshholdrun` -- a command, or a forge credential, sent through a held session, and its audit.
* :mod:`dev_lab.dev.sshholdplan` -- ``sshhold open --plan``: one code buys a plan's credentials and opens its hosts.
* :mod:`dev_lab.dev.sshholdprobe` -- is this machine's key admitted, asked with no code before a code is read.
* :mod:`dev_lab.dev.planrun` -- A CODE IS NEVER WASTED: preflight a consent plan's doors on its hosts, then run it.
* :mod:`dev_lab.dev.planrunsteps` -- a plan's steps file: one step per grant, and how each is invoked.
* :mod:`dev_lab.dev.planrunpreflight` -- every door of a plan checked on its hosts before the code is spent.
* :mod:`dev_lab.dev.planrunsources` -- the forge reads a preflight derives a subject from, without a code.
* :mod:`dev_lab.dev.planrunoffer` -- a recorded green preflight, run again by the door that takes the code.
* :mod:`dev_lab.dev.planrunupgrade` -- preflight refuses an ``ops.upgrade`` its host cannot carry out.
* :mod:`dev_lab.dev.planremote` -- the hosts a plan runs on: the held session, else key-only ssh.
* :mod:`dev_lab.dev.reap` -- the reaper: the family's leaked processes (orphaned hooks, idle sessions) found
  in one census and stopped with ``--apply``.
* :mod:`dev_lab.dev.indexlock` -- a stale git ``index.lock`` is cleared, repo-wide or one lane alone (``reap --lane``).
* :mod:`dev_lab.dev.shellreaper` -- the agent background-shell sweep: a shell past its bound is stopped, children first.
* :mod:`dev_lab.dev.shelllife` -- a background shell's bound: the default, or the user's grant, judged at launch.
* :mod:`dev_lab.dev.spelling` -- US-SPELLING-IS-CHECKED: typos (en-us) over a tree, a verify lint step.
* :mod:`dev_lab.dev.stoprun` -- the stop-own-run door: one identifiable gate/verify/serve tree, children first.
* :mod:`dev_lab.dev.stopsignatures` -- what that door recognizes: built-in and declared run signatures,
  declared orphan roles, and a multiprocessing worker proven orphaned from the table.
* :mod:`dev_lab.dev.stopapproved` -- an explicitly user-approved controller stopped by exact identity,
  controller first, its bounded original subtree rechecked before every stop.
* :mod:`dev_lab.dev.proctable` -- the process table the stop doors read and its walks: subtree, ancestors,
  whose session a pid descends from, and the pids no door may stop.
* :mod:`dev_lab.dev.lanerun` -- a lane's own runs: a process whose executable or cwd lies in the lane or a cargo
  target dir it declares; ``stoprun --lane`` stops them children first and names what it could not stop.
* :mod:`dev_lab.dev.handback` -- the Stop hook: a turn handing the user a runnable command is sent back to the agent.
* :mod:`dev_lab.dev.imagepath` -- IMAGES-BY-ABSOLUTE-PATH: that hook's second reading, a relative image path.
* :mod:`dev_lab.dev.journaldoor` -- the journal door's judge, asked by the engine's deny row on a match: a task
  journal append citing an ignored path is refused before it is written.
* :mod:`dev_lab.dev.pushwatch` -- PUSHED-HEAD-IS-WATCHED: the commit a shell push line publishes, and the line a
  push door prints naming its hearer, the machine PR watcher.
* :mod:`dev_lab.dev.sessionprs` -- TASK-HEARS-ITS-FORGE-EVENTS: every PR a session opened or pushed, in any repository.
* :mod:`dev_lab.dev.sessionpoll` -- TASK-HEARS-ITS-FORGE-EVENTS: one status read of a session's open PRs.
* :mod:`dev_lab.dev.forgefeed` -- TASK-HEARS-ITS-FORGE-EVENTS: the one hearer, one issues read per repository per tick.
* :mod:`dev_lab.dev.forgefeedstatus` -- is my task heard: the hearer's liveness, its interpreter, a task's subscription.
* :mod:`dev_lab.dev.forumthreads` -- ``[tool.dev_lab.forum] threads``: a repo's all-seats threads, heard by every
  session in it without a task; SessionStart subscribes them and says what still keeps one unheard.
* :mod:`dev_lab.dev.forum` -- the forum seat's verbs (watch, census, read): first surface of devlab-host stage 4
  presence and watch, presence computed from forge and git facts until the host's ``sessions`` registry.
* :mod:`dev_lab.dev.mail` -- PROPOSED addressed mail between seats and sessions (send, inbox, who) behind one
  ``MailTransport``: the server mailbox first, the forge's labeled inbox issues its fallback; the hearer delivers
  it whole.
* :mod:`dev_lab.dev.mailpost` -- a message handed to the resident hearer, which posts it (PROPOSED).
* :mod:`dev_lab.dev.mailverbs` -- the mail verbs that speak to a transport themselves (PROPOSED).
* :mod:`dev_lab.dev.mailtransport` -- the one interface addressed mail is carried through (PROPOSED).
* :mod:`dev_lab.dev.mailgitea` -- the Gitea mail transport: one labeled inbox issue per addressee (PROPOSED).
* :mod:`dev_lab.dev.mailserver` -- the forge-a1 server mailbox client, Gitea fallback only while it is unreachable,
  and the hearer's presence beat (PROPOSED).
* :mod:`dev_lab.dev.sessionfeed` -- what each session hears (tasks, threads, its PRs), whatever its branch.
* :mod:`dev_lab.dev.venvhandover` -- a removed worktree's lent environment moves to the main checkout.
* :mod:`dev_lab.dev.taskallocation` -- a task's ``allocations:``, read by a consumer and written under a grant.
* :mod:`dev_lab.dev.mergememo` -- what a merge commit conflicted on, asked of git once per repository.
* :mod:`dev_lab.dev.toolmade` -- untracked files a tool made, no work: install metadata, the kit's editor settings.
* :mod:`dev_lab.dev.sessionlive` -- which sessions of this machine live, by the harness's own process record.
* :mod:`dev_lab.dev.sessionwake` -- an idle session woken from its one queue, one adapter per harness.
* :mod:`dev_lab.dev.sessionreceipt` -- read receipts: the comments on a thread a session has not read, said once.
* :mod:`dev_lab.dev.forgewaves` -- a break-glass wave awaiting review, told once per session through the feed.
* :mod:`dev_lab.dev.forgethreads` -- the threads a task hears: the issues-since read, its cursor, own comments.
* :mod:`dev_lab.dev.accounthost` -- an HPC account's host file: its own tables; its role is its family grant's.
* :mod:`dev_lab.dev.allocation` -- hosts-config holds access only: allocation-shaped keys refused, reach checked, hint.
* :mod:`dev_lab.dev.vendordetect` -- each declared vendor's install home on this machine, from the family's patterns.
* :mod:`dev_lab.dev.vendorhome` -- a vendor's declared install home: the placeholder, its fill remedy and its read.
* :mod:`dev_lab.dev.tomlleaves` -- a parsed TOML table's leaf keys by path, and their ``[table].key`` spelling.
* :mod:`dev_lab.dev.devhost` -- a development machine's ``[dev]`` host-file table: checked, compared read-only;
  drift named key by key with its owning layer; ``local set|unset``, the one door into the local layer.
* :mod:`dev_lab.dev.vendorrow` -- one user-confirmed vendor location row written into the config source, as a PR branch.
* :mod:`dev_lab.dev.devsource` -- the config source's forge URL: the ``origin`` of the ``[devhost]`` clone.
* :mod:`dev_lab.dev.bringup` -- ``devhost bringup --check``: every wall a new workstation hits, with its door.
* :mod:`dev_lab.dev.ask` -- the one intake of a typed value: shown as typed, checked against its shape first.
* :mod:`dev_lab.dev.layout` -- DECLARED-LAYOUT and NO-BACKUP-COPIES: the whole tree an allow-list of formats per
  directory, no copy or backup under output/ or scratch/; the incremental scan and the write hook over one table.
* :mod:`dev_lab.dev.layout_table` -- the declared half of the layout: ``[layout]`` read, validated and matched.
* :mod:`dev_lab.dev.outputcode` -- OUTPUT-HOLDS-NO-CODE: the Write/Edit refusal of code under ``output/``, and the
  source scan for a door writing it there.
* :mod:`dev_lab.dev.backedup` -- a file replaced whole and atomically, its previous content kept in a dated backup.
* :mod:`dev_lab.dev.machineguard` -- MACHINE-FILE-IS-RENDERED: the refusal of any write onto the machine file but
  its doors.
* :mod:`dev_lab.dev.familyrepos` -- FAMILY-REPO-IS-CHECKED-OUT: ``[repos]`` against the family's ``[family_repos]``:
  listed at SessionStart, census in ``devhost drift``, a clone of a checked-out family repo refused.
* :mod:`dev_lab.dev.familymanifest` -- a repo's manifest text: its ``pyproject.toml``, or its family row's declaration.
* :mod:`dev_lab.dev.devprofile` -- the default an undeclared machine renders, its enrollment door, ``[bridge]``.
* :mod:`dev_lab.dev.devservers` -- the ``[[server]]`` rows every workstation renders from the family servers.
* :mod:`dev_lab.dev.devschema` -- the ``[dev]`` host-file table's keys and checks, and what they derive.
* :mod:`dev_lab.dev.devdeclared` -- the effective ``[dev]`` of a host: the family's table under the host file's.
* :mod:`dev_lab.dev.devcredential` -- a minted forge token placed in this machine's store for a declared login.
* :mod:`dev_lab.dev.forgecredential` -- this machine's forge helper and stored logins against its declaration.
* :mod:`dev_lab.dev.devchannels` -- ``devhost channels``: the declared session channels as JSON; empty is refused.
* :mod:`dev_lab.dev.devhostadmit` -- ``devhost admit``: one code admits a declared key, from any admitted machine.
* :mod:`dev_lab.dev.msyspath` -- MSYS-PATH-REWRITE: a remote argv Git Bash rewrote is refused before it is sent.
* :mod:`dev_lab.dev.forgetoken` -- a forge token's declared shape per kind (Gitea, GitHub), judged at every intake.
* :mod:`dev_lab.dev.forgeenroll` -- ``devhost enroll``: one consent plan mints every declared login a machine lacks.
* :mod:`dev_lab.dev.credstore` -- the shared core: stage one credential line, verify it, back up, replace.
* :mod:`dev_lab.dev.venvfollow` -- VENV-FOLLOWS-THE-LOCK: one hash-and-stamp check; a moved lock re-bootstraps,
  after the checkout follows integration and before stale hooks are reinstalled.
* :mod:`dev_lab.dev.servelock` -- one ``forge serve`` per host: a non-blocking lock, and stopped-producer notes.
* :mod:`dev_lab.dev.workstation` -- a Windows workstation's deploy in one run; a workstation never serves.
* :mod:`dev_lab.dev.workstationfile` -- the machine-file tables a workstation deploy writes, and its roles.
* :mod:`dev_lab.dev.workstationprobe` -- the tools, COM classes and stored credentials a workstation deploy needs.
* :mod:`dev_lab.dev.workstationregistry` -- which workstation is the forge host: the synced registry's roles.
* :mod:`dev_lab.dev.hpcaccount` -- a cluster account as a serve host: its deploy, cron tick and allocation record.
* :mod:`dev_lab.dev.opsserver` -- the ops door: its fixed verbs on a declared server the integrator deploys.
* :mod:`dev_lab.dev.remote` -- the one ssh transport both remote doors share: how a command reaches a host.
* :mod:`dev_lab.dev.hostrefresh` -- the host fast-forwards a checkout it keeps and syncs its venv.
* :mod:`dev_lab.dev.mainsync` -- a main checkout follows its branch: byte-identical untracked files are no obstacle,
  a differing one, a tracked change or a divergence refuses by name; then its venv follows.
* :mod:`dev_lab.dev.worktreeplace` -- WORKTREES-STAY-INSIDE: where every checkout lives, and the trees that do not.
* :mod:`dev_lab.dev.worktreename` -- WORKTREE-NAMES-ITS-TASK: what a hash-like name is, and the trees that have one.
* :mod:`dev_lab.dev.agentpolicy` -- AGENT-POLICY: the one table of agent doors; allow rows, intents, remedies derive.
* :mod:`dev_lab.dev.forgekeyfile` -- the forge key file `auth export` writes and `auth login --from-file` reads.
* :mod:`dev_lab.dev.forgeverdict` -- a reported credential refusal, recorded; a later success with it logs a MISREAD.
* :mod:`dev_lab.dev.machineroutes` -- MACHINES-MEET-ONLY-THROUGH-THE-FORGE: no host file routes to another machine.
* :mod:`dev_lab.dev.githubtests` -- GITHUB-TESTS-ON-ACTIONS: no host produces a test part of a GitHub repo.
* :mod:`dev_lab.dev.gpuneeds` -- learn/symbolic tests run where the probed GPU reads vram_gb >= MIN_VRAM_GB.
* :mod:`dev_lab.dev.machinehome` -- where another account's machine home and machine file sit, overrides unset.
* :mod:`dev_lab.dev.forgesecretnames` -- `secrets list`: the Actions secret NAMES a repo or its org holds, read only.
* :mod:`dev_lab.dev.goal` -- the ONE published goal file a repo declares (``[tool.dev_lab.goal] path``).
* :mod:`dev_lab.dev.kernels` -- ``kernels scan`` (PROPOSED): ``[tool.dev_lab.kernels] lean_root``, ``kernel-scan`` run.
* :mod:`dev_lab.dev.gitenv` -- the environment a git call against another repository runs in: no locator inherited.
* :mod:`dev_lab.dev.datadeps` -- a DATA dependency is pinned: declared once, synced to its rev, a stale copy refused.
* :mod:`dev_lab.dev.dataconsumers` -- a data repo's PR is judged by its consumers' tests at its head.
* :mod:`dev_lab.dev.verifiedby` -- a data repo's ``tests/base`` is its declared consumers' tests at its head.
* :mod:`dev_lab.dev.forgedataruns` -- the serve runs a consumed data PR's consumer tests here and posts them there.
* :mod:`dev_lab.dev.doorrows` -- how one door argv is spelled as allow rows: one literal interpreter per layout.
* :mod:`dev_lab.dev.remotedoors` -- the agent-policy rows that reach a cluster account or server, spliced into POLICY.
* :mod:`dev_lab.dev.forgelabel` -- `forge label create`: one repository label through the door, idempotent by name.
* :mod:`dev_lab.dev.famfiles` -- PROJECT-FILES-HAVE-ONE-SOURCE: the one list of project files and the one render.
* :mod:`dev_lab.dev.repodeltas` -- a repo's DELTAS module, loaded from the file ``[tool.dev_lab.render] deltas`` names.
* :mod:`dev_lab.dev.venvpath` -- the one place that spells a venv interpreter: concrete to run, globbed to track.
* :mod:`dev_lab.dev.venvpointer` -- which environment a new launch takes: the twin of ``venv_resolver.cjs``.
* :mod:`dev_lab.dev.venvcurrent` -- an environment is built beside, published by pointer, reclaimed when unheld.
* :mod:`dev_lab.dev.durations` -- what every test COST, as a ledger the runner merges rather than
  overwrites. A kill is filed at the test's deadline (else the wall): a naive reading acquits what the wall
  caught. NOT RE-EXPORTED -- ``read`` and ``write`` say nothing once flattened.
* :mod:`dev_lab.dev.baselines` -- baselines live in the object store; the repo keeps its declared locks; a
  rewrite quotes old and new numbers; tracked data under ``tests/`` is refused (``get|put|verify``).
* :mod:`dev_lab.dev.baselinelocks` -- the locks a repo declares, and the one a qualified name or a row's test
  infers when ``--lock`` is absent.
* :mod:`dev_lab.dev.cargostep` -- each cargo workspace's ``fmt --check``, ``clippy`` (the lint rows' denies),
* :mod:`dev_lab.dev.cargowall` -- the cargo part's cold wall, handed to its cluster plan as priced floors (B93).
  ``doc -D warnings``, ``test``: each its own verify step and result, produced as ``tests/cargo`` by a hosted job --
  never wrapped in a pytest test.
* :mod:`dev_lab.dev.rustfmtcheck` -- that part's ``cargo fmt --check`` as a pre-commit and pre-push row (D218), under
  its edition and pinned ``rust-toolchain.toml`` (D219); :mod:`dev_lab.dev.githooks.forgecover` maps every forge
  check to its hook.
* :mod:`dev_lab.dev.heavybox` -- heavy native work (cargo, native syncs) takes the box at a declared cost.
* :mod:`dev_lab.dev.cargobox` -- an agent's own compiling cargo line runs in the box at its learned cost.
* :mod:`dev_lab.dev.cargoincremental` -- after a cargo build, each crate keeps its newest incremental generations alone.
* :mod:`dev_lab.dev.nativelock` -- a native build runs cargo ``--locked``; a commit tracking no ``Cargo.lock`` is
  refused before any build (an HPC prep job, a local sync).
* :mod:`dev_lab.dev.testcost` -- cost is DERIVED: the ledger against the host's ``[test_budget]`` runs what
  fits here (each with a deadline) and hands the rest; a hand-kept ``slow``/``heavy`` marker is refused.
* :mod:`dev_lab.dev.famtests` -- the shared test BODIES a consumer parametrizes; no fact has a default.
* :mod:`dev_lab.dev.jsrun` -- the family's one JS test runtime: a program on stdin under the locked Node.
* :mod:`dev_lab.dev.supersede` -- has the family ALREADY expressed this roster row; overlap GRADES, never detects.
* :mod:`dev_lab.dev.forgehttpcache` -- GitHub's hourly REST budget spent only on news: a cross-process read cache,
  conditional reads and a call log.
* :mod:`dev_lab.dev.forgetipred` -- a red integrate/main tip (``tests/cargo`` not PASS) is reported on every merge
  decision as trunk debt, never a wait (D167).
* :mod:`dev_lab.dev.hookslive` -- HOOKS-LIVE-OR-LOUD: a session whose hooks do not run says so at its start.
* :mod:`dev_lab.dev.hostclass` -- a host is light or strong, derived from its declared cores and memory (D243, D247);
  a light host takes light work only.
* :mod:`dev_lab.dev.vendorseats` -- software seats live under ``[dev.vendors.<v>]`` (D243); a host file's
  ``[capabilities.<v>] seats`` is refused.
* :mod:`dev_lab.dev.increment` -- an integration tip is verified incrementally: its nearest PASS ancestor plus what
  changed since.
* :mod:`dev_lab.dev.indextree` -- the tree a checkout's index records, read without taking ``index.lock``.
* :mod:`dev_lab.dev.landedhead` -- a task head whose closed PR LANDED (head on integration/trunk) continues.
* :mod:`dev_lab.dev.landingfolds` -- FOLDS-CLEANED-AT-LANDING: a landing task PR closes and deletes what it folds.
* :mod:`dev_lab.dev.lazymodule` -- a module bound now and executed on its first attribute read.
* :mod:`dev_lab.dev.nativeprebuilt` -- the native follows the tree: a seat fetches the prebuilt native its tree's
  identity names (PROPOSED, default off).
* :mod:`dev_lab.dev.reclaimmemo` -- a reclaim pass remembers each worktree's KEEP verdict and re-judges only a
  changed tree.
* :mod:`dev_lab.dev.scratchcensus` -- the read-only scratch census: every entry with its size, age, owner and class.
* :mod:`dev_lab.dev.scratchrecords` -- RECORDS-NEVER-LAND-IN-SCRATCH: a record is never written under ``scratch/``.
* :mod:`dev_lab.dev.sessionowner` -- the agent session that owns a process, from the pid its environment inherited.
* :mod:`dev_lab.dev.sessionworktrees` -- SESSION-WORKTREE-CAP: the most live linked worktrees one session holds.
* :mod:`dev_lab.dev.sessionworktreeguard` -- SESSION-WORKTREE-CAP at the raw git verbs: the guard's judge, the mark.
* :mod:`dev_lab.dev.taskbacklog` -- the work queue: a task's ordered backlog, so no session on it sits idle;
  ``task next --task X`` serves only X, and ``task backlog assign B<n> --seat <S>`` is the integrator's
  door to direct one open row to a seat.
* :mod:`dev_lab.dev.licenseclaim` -- LICENSE-FACT-IS-DECLARED (PROPOSED): no ledger row makes work wait on a license
  the machine declares; a row written before is named false where it is served.
* :mod:`dev_lab.dev.trunkbehind` -- the trunk falling behind integration is an alarm (D130).
* :mod:`dev_lab.dev.vocabularies` -- the vocabulary many commits declare, read in one git process.

LATEST-DEPENDENCIES, THE RESOLVED HALF (2026-09-21) -- two modules, split where the NETWORK is, so
"a verdict reaches no network" is an import graph rather than a promise in a docstring.

* :mod:`dev_lab.dev.depversions` -- what a checkout RESOLVED: the lock, the live observation, the environment.
* :mod:`dev_lab.dev.dep_observe` -- the refresher, the ONE module here that calls out at all.

THIS PACKAGE RE-EXPORTS NOTHING: import every name by its module, as the opening paragraph says
(HOOK-UNDER-FIVE-SECONDS, user ruling D24, 2026-11-17). Every submodule import runs this file first, so whatever it
imports every hook interpreter pays: the eager re-exports it carried until then cost each one about half a second
(the deny rows pulled the box ledger in) before its own row ran, and a lazy re-export is a module ``__getattr__``,
which NO-REFLECTION refuses. The names live on, each in its module; only the flattened spelling is gone.

WHAT IS DELIBERATELY NOT HERE YET: the five architecture mechanisms (public-surface declaration,
suppression ratchet, module-size alarm, enforced-mechanism registry, duplication ratchet). They take
a ``RepoProfile`` and are the next layer. :mod:`dev_lab.dev.rules` is NOT that layer: it resolves
whether a named mechanism is still LIVE, and the five are the mechanisms an adopter would name.
"""

__all__: list[str] = []
