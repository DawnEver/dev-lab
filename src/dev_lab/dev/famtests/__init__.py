"""The ASSERTIONS the family's repos hold in common, as a body each consumer PARAMETRIZES.

WHY A SHARED BODY AND NOT A SHARED FILE. Measured 2026-09-17 across the four repos: the same
architecture test exists three or four times under the same filename, at 83% to 97% identical CODE
with docstrings and comments blanked, and the few lines that differ are each ONE repo's answer -- its
root, its trunk name, the accounts it whitelists, the pre-commit stages it declares. A "shared" test
each repo copies is the fork it claims to remove wearing a new name, and the drift is measurable
today: one repo's copy of the hook-installation guard asserts a SUPERSET where the other two pin the
exact set, which is the count-pin failure in set form, and it has been green in that weaker shape for
as long as it has existed.

A 98% TWIN WITH A REPO NOUN WELDED INTO ITS CODE IS A SEAM, NOT A MOVE. That judgment is not this
package's invention -- it is how the consumers' own rosters judged their copies -- and it decides the
shape here: every repo-shaped fact arrives as a KEYWORD ARGUMENT WITH NO DEFAULT. ``LAB_CZ_BASE_REF``
is the worked example the family already paid for: a guessed ``origin/main`` in a repo whose trunk is
named otherwise resolves to nothing, finds no commits, and REPORTS THE LANE CLEAN. A default is not a
convenience here; it is one repo's answer handed silently to another and then reported as measured.

THE SHAPE IS THE ONE THE KIT ALREADY USES, and it is deliberately not a pytest plugin. ``assert_*``
callables live here -- :func:`~dev_lab.dev.hook_adoption.assert_shippable`,
:func:`~dev_lab.dev.rules.assert_adopted`, :func:`~dev_lab.dev.translations.assert_cjk_floor` are the
precedent -- beside PURE predicates a consumer can parametrize and assert on directly. The consumer's
file stays a real test module in its own tree, naming its own facts, which is what keeps the
declaration where the repo can see it. A plugin would move the decision out of sight and give a
repo no place to say what its answer is.

THE ONE PLUGIN, AND IT IS A USER RULING (2026-11-07): :mod:`dev_lab.dev.famtests.alwayson` is
registered under ``pytest11``, so its rows run in every repo that installs dev-lab, with no consumer
file and no opt-out. Only a rule with no repo answer left to name belongs there --
SCRIPT-MATCHES-LANGUAGE today -- and :data:`dev_lab.dev.rules.ALWAYS_ON` refuses an adoption row for it.

A SHARED FILENAME IS NOT SHARED CODE, and the counter-evidence is kept because it is what makes the
rest mean something. ``test_the_public_surface_is_declared.py`` exists under one name in two repos at
89% DIFFERENT, and it is NOT here. A census that only ever finds MOVES is measuring its own
expectation.

``test_memory_lives_under_a_date.py`` WAS THE OTHER HALF OF THAT COUNTER-EXAMPLE AND IS NOW A ROW,
and the correction is recorded rather than quietly removed. It measured 33% identical between the two
labs -- one walks five declared memory trees, the other walks one -- and was read as a repo fact. It
was not: the 67% is the TREE LIST, THE FLOOR AND THE TWO EXCLUSION SETS, four repo-shaped facts, and
the readers underneath them are the same four functions. Passed as arguments with no default they
leave a body that is identical, which is what :mod:`dev_lab.dev.famtests.datedmemory` publishes.
A PERCENTAGE IS A RULER AND NOT A VERDICT -- the same lesson ``supersede`` states about surface
overlap, arriving here through the opposite door: there it over-convicted, here it under-convicted.

WHAT IS HERE, one module per shared body:

* :mod:`dev_lab.dev.famtests.allowguard` -- an agent-hook allow entry may not name a shape the
  deny registry refuses.
* :mod:`dev_lab.dev.famtests.hookinstall` -- the hooks a repo DECLARES are the hooks git has.
* :mod:`dev_lab.dev.famtests.agentsection` -- the family section of AGENTS.md IS the render.
* :mod:`dev_lab.dev.famtests.claudelayout` -- `.claude/` holds only the closed inventory, at the root only.
* :mod:`dev_lab.dev.famtests.visibility` -- what exists only on this box exists for nobody.
* :mod:`dev_lab.dev.famtests.agentguard` -- the guard is live, and the rule that fires is the
  rule that was meant to.
* :mod:`dev_lab.dev.famtests.configrender` -- the rendered family artifacts equal base + delta.
* :mod:`dev_lab.dev.famtests.famfiles` -- every project-level file is family-managed or owned
  with a reason, and every managed one is rendered; the configrender bodies, composed.
* :mod:`dev_lab.dev.famtests.boxneeds` -- a body that judges the live checkout or runs ``node``
  declares that need once, and a consumer test calling it must carry the resource marker, so a host
  lacking it hands the test to the part that has it instead of reading on the host.
* :mod:`dev_lab.dev.famtests.platformskips` -- no test skips on the platform: an OS is a resource
  every host supplies by itself, so the OS marker is the one spelling and a platform skip runs on no host.
* :mod:`dev_lab.dev.famtests.hostnode` -- no test launches the host's ``node``: JS runs on the locked
  engine through :mod:`dev_lab.dev.jsrun`, so the lock declares it and every host has it.
* :mod:`dev_lab.dev.famtests.onboarding` -- a repo is onboarded when its manifest carries every
  declaration the family flow needs, and every missing piece is named at once.
* :mod:`dev_lab.dev.famtests.layout` -- every top-level directory is declared and holds no forbidden suffix.
* :mod:`dev_lab.dev.famtests.worktreeplace` -- no checkout of the repo lives outside
  ``<toplevel>/.claude/worktrees/``.
* :mod:`dev_lab.dev.famtests.sharefolder` -- a declared synced share folder holds data and the command that
  regenerates each figure, never a rendered image.
* :mod:`dev_lab.dev.famtests.tempprefix` -- every ``tempfile`` entry in the shared temp dir carries
  :data:`lab_commons.temp.TEMP_PREFIX`, the only entries the sweep may remove.
* :mod:`dev_lab.dev.famtests.remedypaths` -- a printed remedy names an ABSOLUTE interpreter, never a
  relative ``.venv`` one or a bare ``python -m``.
* :mod:`dev_lab.dev.famtests.rulespages` -- the always-loaded pages, pinned per page AND
  in total, because a named set and a budget are each blind to what the other sees.
* :mod:`dev_lab.dev.famtests.familykeys` -- FAMILY-KEY-DECLARED: every family key lab-commons reads with no
  fallback is declared on hosts-config main (unreachable: skipped with one warning).
* :mod:`dev_lab.dev.famtests.moduleowners` -- a locked document's row ``owner`` names its module path, never a task
  or seat (D506).
* :mod:`dev_lab.dev.famtests.siblingprivates` -- a sibling family package is reached through its public
  names only, never a ``_private`` (a treechecks row, its debt in the repo's manifest).
* :mod:`dev_lab.dev.famtests.sizesplits` -- no module is a sibling's size overflow (``rows_b.py``),
  beyond a named two-sided debt.
* :mod:`dev_lab.dev.famtests.restatedrules` -- a rules page cites a registry rule by ID and never
  restates its statement (shared word n-grams above a declared threshold red).
* :mod:`dev_lab.dev.famtests.rostercensus` -- a placement roster is re-read against the kit,
  so a row's side cannot go stale after its subject lands upstream.
* :mod:`dev_lab.dev.famtests.datedmemory` -- every memory entry sits under its own date, and
  the entry's own header agrees with it. The VERDICTS; the readers they judge are the private
  ``_datedmemory_readings`` beside it and are re-exported here, the same reading/verdict seam
  ``configrender`` runs on. READERS, not the constructor next door in
  :mod:`dev_lab.dev.datedlog`: a different layout, the opposite refusal, and a floor.
* :mod:`dev_lab.dev.famtests.citedtests` -- prose that points at a guard must point at a guard
  that EXISTS, in BOTH forms a citation takes: a ``tests/...`` PATH and a bare test NAME. The
  VERDICTS; the readers they judge are the private ``_citedtests_readings`` beside it and are
  re-exported here, the same reading/verdict seam ``configrender`` and ``datedmemory`` run on. ONE
  row for two consumer files, because the pair is the useful reading: they measure 5.45% and 0.85%
  repo density against a 3.0% bar, so read apart a roster moves one and keeps the other.

* :mod:`dev_lab.dev.famtests.untimedwaits` -- no test and no script waits on a child without a
  ceiling, read off the AST before anything runs. THE SCAN, not the WAIT in
  :mod:`dev_lab.dev.bounded`: no shared name or argument type, the opposite refusal -- a
  pinnable SET against a terminated process tree -- and a floor, because only one of them reads a
  population at all. Carries the exemption ratchet too, whose ``citedtests`` counterpart shipped
  first and left both consumers hand-writing this half.

* :mod:`dev_lab.dev.famtests.boundedremedy` -- a wall terminates the TREE, a reaper never kills
  its own lineage, and a refusal names a DIFFERENT remedy per state. The RUN to ``untimedwaits``'
  SCAN: one live wait on a real process tree against a set read off the AST, empty surface overlap,
  and a CALIBRATION where that one has a floor. The only body here that asserts on ELAPSED TIME, so
  the only one that can be flaky -- priced from this box in the same second, with a ceiling past
  which it reports INCONCLUSIVE rather than a pass it could not have failed. Also carries the one
  arm here that reads no clock at all: the pool-spawning runtimes pinned BY NAME, which two labs had
  each pinned by a count.

* :mod:`dev_lab.dev.famtests.localadmission` -- no consumer keeps its own push-admission table,
  citation body or verdict-line reader; :mod:`dev_lab.dev.pushgate` is the one source.

* :mod:`dev_lab.dev.famtests.echoedtoken` -- no assertion searches for a token its own producer
  was handed, which is the one shape that cannot fail however green it reads. Found 2026-09-18 in
  ``boundedremedy`` itself and it is why this row exists: every body in this package asserts on text
  another module builds from words the repo supplies, so the precondition is standing. Keys on DATA
  FLOW rather than on the comparison, which is what clears ``allowguard``'s planted row -- a producer
  that FILTERS convicts, one that INTERPOLATES cannot -- and on ASSERTIONS rather than expressions,
  which is what clears :func:`lab_commons.proc.kill_process_tree`. Intraprocedural, so its offender
  set is a LOWER BOUND and its floor counts function bodies READ.

* :mod:`dev_lab.dev.famtests.approxfloors` -- a tolerance states the floor it falls back to,
  under a BAR the repo names. Three consumers asking TWO different questions, so ``bar`` is a member
  of a published set rather than a default, and the call they disagree about is asserted under each.
  Reads a POSITIONAL ``rel``/``abs`` pair every consumer file is blind to today, which makes this
  stricter than the files it replaces -- said here because an adopter meets it as a first red.

* :mod:`dev_lab.dev.famtests.trackedscripts` -- no tracked, non-exempt file carries CJK, over
  :mod:`dev_lab.dev.translations`'s readings. Takes the floor on BOTH sides where every consumer takes
  only the low one, and refuses a waiver spelled in a shape the ratchet cannot key on -- the failure
  that reds loudly for the wrong reason. NOT the body the injected-width guard needs: the two
  scanners' surfaces share no name, and the declared set is keyed by FILE here and by site there.
  Its own-source arm takes the CONSUMER's file as a required argument, because the kit could only
  ever resolve its own module and both consumers were writing that other half by hand.

* :mod:`dev_lab.dev.famtests.ruletext` -- an always-loaded page spells no bare ``python``/``py`` in a code
  span: the page a turn copies verbatim never teaches the wall ``BARE-PYTHON`` hints (W8, dev-lab#646).

* :mod:`dev_lab.dev.famtests.injectedwidth` -- every document an agent is handed fits the width,
  over :mod:`dev_lab.dev.docwidth`'s readings. The PAIR to ``trackedscripts``: each refuses the
  other's ledger shape, a ``path:line`` SITE here against a FILE there, which is what stops a
  consumer copying one declaration into the other guard. Carries the ceiling on the escape hatch,
  where ``0`` is legal and strongest -- the opposite of a floor, which refuses zero. Carries the
  other half of its own floor too: what was HANDED IN came back READ, over an ``undecodable`` field
  that was declared and read by no assertion.

* :mod:`dev_lab.dev.famtests.upperbounds` -- no requirement carries a ceiling nobody wrote down,
  in TWO dialects that disagree about one spelling: a Cargo ``0.29`` refuses the next minor and
  ``1.1`` does not. Two consumers, two POLICIES -- one bans the bound, one requires it argued -- so
  both are members of published sets. The VERDICTS; the readings are the private
  ``_upperbounds_readings`` beside it and are re-exported here.

* :mod:`dev_lab.dev.famtests.depdoor` -- a dependency change goes through the door: both adapters
  answered, the gaps rendered when either goes, and the retirement two-sided. THE ASSERTIONS over
  :mod:`dev_lab.dev.dep`, which already owned the MECHANISM -- the first row here whose gap was
  found by two audit lanes that did not know of each other, converging on the same two files.

* :mod:`dev_lab.dev.famtests.reviewcommand` -- the PR review command is the family's; a repo's
  ``[tool.dev_lab.review]`` declares only where it differs, never the same command or a retired capability.
* :mod:`dev_lab.dev.famtests.secretlog` -- NEVER-LOG-SECRETS over the tracked corpus, adoptable with one test
  before a repo has any other test code.
* :mod:`dev_lab.dev.famtests.sharedsettings` -- a setting :mod:`lab_commons.config` owns in its
  ``[user]`` table is declared nowhere else: no consumer schema field, table key or own default.
* :mod:`dev_lab.dev.famtests.venvspelling` -- ONE place may spell a venv interpreter, and the
  resolver is still consulted. Both sides, because a resolver nothing calls is as wrong as the
  hardcoded path it replaced and is SILENT about it. The row whose subject is not a DOCSTRING but
  SOURCE SOMEBODY WILL PASTE: what shipped ``.venv/Scripts/python.exe`` into two consuming repos was
  a ``::`` RECIPE BLOCK in a module docstring, so recipe blocks are scanned and narrative prose --
  where this family records a retirement -- is not.
* :mod:`dev_lab.dev.famtests.renderedspelling` -- every family render passes the family spelling
  check at the path it lands on, so a render that would red a consumer reds at its source first.


* :mod:`dev_lab.dev.famtests.density` -- what fraction of a module's own lines name something
  that exists only in this checkout's world. The one half of a placement roster that is IDENTICAL in
  all four, and the bars it is judged against are arguments rather than a property closing over one
  roster's numbers.
* :mod:`dev_lab.dev.famtests.placement` -- a placement roster's walk, its completeness ratchet,
  and the arms holding each repo's two bars inside the interval its own measured rows draw. Read
  across all FOUR rosters, which is what let it refuse the obvious constant: three bound their
  ceiling at 50 and the fourth at 40, over intervals that exclude each other's value, so the bar is
  an ARGUMENT and the interval travels with it. The census next door in
  :mod:`dev_lab.dev.famtests.rostercensus` reads the same rosters and asks a different question
  -- whether a row's SIDE has gone stale against the kit -- and neither imports the other.
* :mod:`dev_lab.dev.famtests.storedreadings` -- a roster row may not STORE a number it could
  DERIVE. The THIRD question over those same four rosters, and the only body in this package that
  asserts a SENTENCE agrees with a MEASUREMENT: ``placement`` reads the manifest's keys against a
  walk and ``rostercensus`` reads a row's SIDE, while neither ever opens the ``why`` prose where the
  reading that DECIDED the row is written down. Measured 2026-09-19 across all four rosters: 210
  stored readings in 96 rows disagree with re-deriving them, in four repos that are all green. It
  refuses the blanket rule as well as the stale number -- a DATED historical reading is evidence and
  is KEPT -- and telling one from the other is the whole deliverable. The VERDICTS; the reader they
  judge is the private ``_storedreadings_readings`` beside it and is re-exported here, the same
  reading/verdict seam ``configrender``, ``datedmemory``, ``citedtests`` and ``upperbounds`` run on.

* :mod:`dev_lab.dev.famtests.latestversions` -- the resolved lock against a LIVE latest, and a
  fetch that does not answer is INCONCLUSIVE rather than a pass. Both arms and all three answers: the
  baseline is the SHARED thing two boxes compare against, the live answer is what the lock is judged
  by, and "the index was down so we passed" is refused by making it impossible rather than by asking
  nicely. The VERDICT only; the readings are :mod:`dev_lab.dev.depversions`', because reading a
  lock is what a repo CALLS and because that is the half that must not reach the network.

* :mod:`dev_lab.dev.famtests.countpins` -- a pin is a NAMED SET; a number may only be a
  THRESHOLD, and its NAME must say so. The row that arrives as a CORRECTION rather than a move:
  consumer-c claimed ``NAMED-SETS-NOT-COUNTS`` as enforced while citing three modules that merely
  USE named sets, and consumer-b cites the same rule at six and holds no such guard at all. NOT
  ``density``, which also parses constants: this reads a NAME against a declared suffix vocabulary
  where that one counts LINES against two bars, and the floor here is on CONSTANTS READ because the
  offender population is a lower bound whose clean value is the empty set -- the same answer walking
  the wrong directory gives. ``threshold_suffixes`` is the argument the kit must never guess: it IS
  the exemption mechanism, so a default would be a waiver the consumer never wrote.

* :mod:`dev_lab.dev.famtests.devdocs` -- a consumer's local dev page under a family page's name
  is a RESIDUE: it links the family page in its lead and repeats under the copy ceiling by 6-word
  shingles; and no other local page takes a ``dev_lab.dev`` module as its subject unless the
  consumer allowlists it WITH A REASON. The consumer-side half of :mod:`dev_lab.dev.devdocs`.

* :mod:`dev_lab.dev.famtests.injectedtext` -- INJECTED-TEXT-IS-PROGRESSIVE: every refusal a repo
  ships, its own doors filled in, fits :data:`dev_lab.dev.disclosure.BUDGETS`; a planted control.

* :mod:`dev_lab.dev.famtests.lockpin` -- PIN on the forge: the checked-out commit commits ``uv.lock`` and every
  hold below the newest names its reason (no pre-push row reads the lock, user ruling 2026-10-24).
* :mod:`dev_lab.dev.famtests.cratepin` -- ONE REVISION BOTH WAYS: a sibling built from ``uv.lock`` and from a
  ``Cargo.toml`` git dependency is one commit; opted into by a repo that builds one both ways.
* :mod:`dev_lab.dev.famtests.nativekey` -- THE KEY COUNTS WHAT THE STAMP COUNTS: the cluster's key of a native names
  every input its build identity reads outside the cargo workspace; opted into by a repo with a stamped native.
* :mod:`dev_lab.dev.famtests.treesteps` -- THE TREE STEPS AS TESTS: lint, format, spelling and types of the whole
  tree; opted into by a repo whose tests a cluster runs, where no ``verify`` stands beside them.
* :mod:`dev_lab.dev.famtests.branchset` -- ONE-BRANCH-PER-SESSION, the declaration only: a repo declares the
  one PR flow. The LIVE branch set is the forge's ``session-branch`` status (:mod:`dev_lab.dev.forgeheadgate`),
  never a test.

* :mod:`dev_lab.dev.famtests.publicsurface` -- PUBLIC-SURFACE-DECLARED: every public module under the consumer's
  source roots declares ``__all__`` and every entry resolves; private modules are exempt by filename. A planted control.

* :mod:`dev_lab.dev.famtests.noreflection` -- NO-REFLECTION: no tracked Python outside attic/ and
  archived/ calls ``getattr``/``hasattr``/``setattr``/``delattr`` or defines ``__getattr__``, outside a
  two-sided allow-set keyed by path whose every entry carries its reason. Replaces one hand-written
  scan per consumer, each of which banned a different subset of the four names over a different tree.

WHOSE COPY A BODY JUDGES IS SAID ONCE, HERE, because it was said twice and differently until
2026-09-17 and the two answers were opposites. A body here judges THE CONSUMER'S OWN FILES -- the
tree it is handed -- and the wheel's copy of anything is only ever the DECLARATION those files are
compared against, never the subject. Audited across all five modules that day: ``hookinstall``,
``visibility`` and ``configrender`` were already clean (each takes a ``root`` or an explicit path,
and ``configrender``'s family BASE is a declaration, which is the allowed direction); ``agentguard``
was right and ``allowguard`` was wrong, driving the engine inside the installed wheel. The subject is
named by a PATH wherever it can differ, and :func:`dev_lab.dev.agenthooks.run_engine` is the one
runner that takes one -- a shipped NAME (:func:`dev_lab.dev.agenthooks.decide`) now reads as the
family question it is. An absent consumer file REFUSES; it never falls back to the wheel's, because a
fall-back reports the family's answer as the repo's at exactly the moment the repo has none. What
made this a defect rather than a tidiness point is that the two copies DRIFT: measured that day, the
engines installed in three repos allowed a shape the shipped one had refused since 2026-08-22, and
they agreed again only because somebody re-installed them.

NOTHING HERE IS RE-EXPORTED FROM :mod:`dev_lab.dev`. Flattened, ``entries``, ``contradictions``
and ``assert_live`` stop saying what they are about, and the import in a consumer's test file is the
one place the subject should be spelled.
"""

from __future__ import annotations

__all__: list[str] = []
