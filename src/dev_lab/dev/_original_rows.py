"""THE `dev_lab.dev` MODULES WITH NO CONSUMER FORK BEHIND THEM -- DATA, one name per module.

The `original` half of the provenance registry. `_provenance_rows.py` holds the rows that make a
CLAIM about a consumer file (`supersedes`, `adopted_by`); a name here claims nothing, and is the
DECLARATION a reader may refuse -- `forge` is the one to look at first (see `_provenance_rows.py`).

READ AS SOURCE by `dev_lab.dev._provenance.provenance_rows`, never imported, so every value is a
literal. A name in both files is refused there: one module has one provenance.
"""

from __future__ import annotations

from typing import Final

__all__ = ['ORIGINAL_MODULES']

ORIGINAL_MODULES: Final[tuple[str, ...]] = (
    'vscodesettings',  # ORIGINAL: the editor excludes a checkout carries, derived from the storage kinds (2026-11-19)
    'callorigins',  # extracted in-kit lexical binding owner for reflection and tolerance scanners
    'ab_bench',
    'issuekind',  # an issue is a need: the kind door and the one notice migration (ruling 2026-11-14)
    'commitmsg',  # the in-kit message checker that replaced commitizen (ruling 2026-11-05)
    'producer',
    'forgefirstreview',  # ORIGINAL: seat first review, any seat's verdict on a PR head (D441/D442, 2026-12-02)
    'forgefirstreview_cli',  # ORIGINAL: forge review verdict|override|queue|lenses (D441/D442/D445)
    'reviewlenses',  # ORIGINAL: the family review lens table, read by the verdict door (D445 (6))
    'forgewithdraw',  # ORIGINAL: forge run withdraw, a PR tip's own claims released retryable (ruling 2026-12-02)
    'failprint',  # a failure fingerprint: test id plus the subjects its failure names (finding D13, 2026-11-16)
    'roles',  # the forge roles each repo's work is bound to, read from the family layer (D73; replaced producers)
    'disposable',  # a throwaway worktree's lease: scratch and discard without a landing (split from reclaim)
    'scratchtree',  # the scratch worktree door, --scratch and --discard (split from reclaim)
    'scratchorphans',  # scratch entries no live session owns, read for the integrator (2026-11-25)
    'tomlleaves',  # the TOML leaf reader devhost renders through, split from devhost
    'vendordetect',  # detect installed vendor tools for the machine file, split from devhost
    'devsource',  # the config source's forge URL, split from devhost at the module-size band (2026-11-21)
    'bringup',  # ORIGINAL: devhost bringup --check, a new workstation's walls with their doors (2026-11-20)
    'ask',  # ORIGINAL: the one visible intake of a typed value, checked before it is spent (D94, 2026-11-20)
    'outputcode',  # ORIGINAL: OUTPUT-HOLDS-NO-CODE's Write/Edit half and source scan (user ruling 2026-11-20)
    'rolecheck',  # the guard refusing what contradicts the family's roles binding (D73)
    'requeue',  # one retry policy per owner class, split from producer (W5, dev-lab#644)
    'envseat',
    'verifybox',
    'verifysteps',
    'agent_guard',
    'launcherplan',  # ORIGINAL: split from agent_guard: keep, keep-own or rewrite the agent launcher (2026-11-19)
    'agent_wiring',  # the hook wiring table split from agent_guard (module-size band)
    'backgroundrun',  # the background hooks' detach and per-repo lock, split from reclaimrun (dev-lab #640)
    'hookdispatch',  # one interpreter per hook event, reading WIRING from its own install (dev-lab #640)
    'gitdirs',  # a checkout's git and common dir read off .git without starting git (ruling D24)
    'hookhandoff',  # the background runner a hook hands slow work to (HOOK-UNDER-FIVE-SECONDS, ruling D24)
    # ORIGINAL rather than a supersession: the three repos' allow blocks were hand-written and
    # nothing generated them, so there is no consumer file this replaced -- only nine rows it now
    # derives or admits. The row consumer-a added by hand on 2026-09-18 is the first thing it subsumes.
    'allow_adoption',
    'inflight',
    'runcache',
    'footprint',
    'localpart',
    'workstationverdict',
    'verdictstore',
    'verdictenv',
    'workstationrevoke',
    'test_outcomes',
    'serialpass',
    'testtemp',
    'lanepolicy',
    'platformparts',
    # ORIGINAL: a part status read as a (part, env, policy) fact; split from platformparts (2026-11-12).
    'partfacts',
    'partrefs',
    'claudesettings',
    # ORIGINAL: nothing refused a credential value reaching a log line (ruling C, 2026-11-24).
    'secretlog',
    'cjk',
    'content',
    # ORIGINAL, and both halves are the reason. No consumer file is being replaced -- the mechanism
    # is new to the family -- and the two rows that LOOK like candidates are not: `netverb` is the
    # retry wrapper these transports CALL, and `installdoor` asks whether an install delivers a
    # declared build, where this asks whether the resolved build is the CURRENT one. Two subjects, no
    # shared file, so there is no fork to name.
    'dep_observe',
    'depversions',
    'devdocs',
    'docwidth',
    'famconfig',
    'branchnotices',
    'reviewturn',
    # ORIGINAL (2026-11-05): a host's ai-lab was a hand-built venv the machine file named; CI alone built it locked.
    'reviewruntime',
    # ORIGINAL (2026-11-05): a task's key bundle moved whole -- no consumer named a task's secret or set one on a
    # forge; each box stored provider keys by hand.
    'taskkeys',
    'integrate',
    'trialmerge',
    'labsession',
    'shatree',
    'branchprune',
    'branchpolicy',  # ORIGINAL: the branch policy observed and the prune role's one duty (D46, 2026-11-19)
    'branchdelete',
    'deletejudge',  # LOSSLESS-DELETE's judgment, split from branchdelete for the pre-push row (2026-11-17)
    'branchactivity',  # ORIGINAL: idle is push or PR activity, UNKNOWN when unrecorded (#611, 2026-11-26)
    'pushdelete',  # the pre-push row judging every branch delete however spelled (toolchain O22, 2026-11-17)
    'partrows',
    'slurmkilled',
    'slurmstall',  # the stall watch's read, split from forgeslurm at the module-size band (2026-11-28)
    'artifacts',
    'artifactstores',
    # ORIGINAL: the artifact member index, split out of `artifacts` inside the kit; no consumer held them.
    'artifactpack',  # writes the member-indexed archive
    'artifactindex',  # the member-index facts and their manifest record
    'artifactscan',  # verifies an archive stream against its index
    'artifactrestore',  # materializes selected members with a receipt
    'artifactfolder',  # the folder store's verified publication
    'selection',
    'breakglass',
    # ORIGINAL: break-glass met an unreceipted frozen change only after it landed, refusing every later commit.
    'breakglassfrozen',
    'retention',
    'retentionplan',
    # ORIGINAL: no rule kept a rust toolchain by its pins; 135 k files per account sat in unpinned ones.
    'retentionrust',
    'diskusage',
    'issueref',
    # ORIGINAL: the merge queue is derived from origin refs and gate statuses; no consumer held one.
    'integrator',
    # ORIGINAL: a consumer's primary-checkout hook guarded the other direction only.
    'sessionbranch',
    # ORIGINAL: a push onto a landed PR's branch was caught only by a manual ancestry check (2026-11-02); since
    # 2026-11-07 a merged PR's branch is continued (prcontinue, branchreview) and only a closed one refused.
    'closedpush',
    # ORIGINAL: no push read the milestone tags before the 2026-11-13 ruling.
    'milestonebase',
    'branchreview',
    # ORIGINAL: no consumer audited a merge's tests; the resolution rule was prose (NEWER-STRUCTURE).
    'mergeaudit',
    # ORIGINAL: how a conflict was resolved was never recorded; the rule was prose (NEWER-STRUCTURE).
    'mergeresolution',
    # ORIGINAL: the principles lived only as ai-lab reviewer data and one private CLAUDE.md; no repo rendered them.
    'principles',
    'agentsection',
    # ORIGINAL: .claude/ was an open directory; nothing refused an undeclared entry (ruling 2026-11-24).
    'claudelayout',
    # `scripts/hooks/with-retry.sh` is a REMEDY that resolves in one checkout on earth, which is why
    # `hooks` holds the statements and `hook_adoption` holds the pointer. Neither replaced it.
    'hooks',
    # ORIGINAL rather than superseding `installdoor`, and the distinction is the whole row: it
    # asks whether one COMMAND delivers the declared build, this asks whether a repo's DOOR SET was
    # ever looked at and is still what was measured. Nothing anywhere in the family answered the
    # second -- three consumers adopted `installdoor` with three differently-shaped door sets and no
    # tree could see the other two. There is no path to name because there was no prior mechanism.
    'doorcensus',
    # ORIGINAL, and the row is worth its comment because the thing it measures is THIS package. No
    # prior mechanism asked whether the LEAF carries a consumer's data: the README's tier-1 rule and
    # `<repo>/.claude/rules/statement-and-mechanism.md` both stated it, both were read on every turn, and
    # the `dev` layer absorbed 38 executable values, 153 unresolvable paths and 181 prose mentions
    # anyway. There is no path to name because prose was the only prior mechanism, and it lost.
    'foreign',
    'installdoor',
    'logref',
    # ORIGINAL: the declared-set census is new; the consumers' origin pins live in famtests.visibility.
    'branchset',
    'branchsetmigrate',  # FORMATS-MIGRATE-ONCE for the branchset table, split from branchset
    'branchfate',  # TWO-FATES: each local branch/tree is merged-and-cleaned or listed with its doors (D31)
    'family',
    # ORIGINAL: the family member list's check, its forge reading and its serve watch are new (2026-11-09).
    'members',
    'watch',
    'horizontal',
    # ORIGINAL: a member's content read from its origin integration branch, never its working tree (2026-11-10).
    'origin',
    # ORIGINAL: one parse of git's pre-push refspec lines for every pre-push row.
    'refspec',
    # ORIGINAL: the door table and its two renderings are new (AUTO-MODE-RUNS-THE-DOORS).
    'autodoors',
    # ORIGINAL: the injected-text budget and its consumer body are new (INJECTED-TEXT-IS-PROGRESSIVE).
    'disclosure',
    'injectedtext',
    # ORIGINAL in code: generalizes a consumer's --pid process-tree killer, kept there until adoption.
    'stoprun',
    # ORIGINAL: split from stoprun along its concepts (2026-11-15, module-size band); nothing else replaced.
    'stopsignatures',
    'stopapproved',
    'proctable',
    # ORIGINAL: a lane's own processes proven by place, not signature (a runaway test binary, 2026-12-03).
    'lanerun',
    # ORIGINAL: the agent background-shell sweep, a session's shell lives fifty minutes (demand 2026-11-15).
    'shellreaper',
    # ORIGINAL: the launch-time bound of a background shell and its user grant (ruling 2026-11-15).
    'shelllife',
    # ORIGINAL: the Stop hook sending a handed-over command back to the agent (2026-10-26).
    'handback',
    'servelock',
    'workstation',
    'workstationfile',
    'workstationprobe',
    'workstationregistry',
    # ORIGINAL: user ruling 2026-10-30, a resource a repo produces no part for.
    'unproduced',
    'hostrefresh',
    # ORIGINAL: no gate read a task ledger; the opt-in task-bound row (user ruling 2026-11-14) is new.
    'taskgate',
    # ORIGINAL: the one reader of the global task ledger and of the task a branch names (user ruling 2026-11-23).
    'taskledger',
    'task',  # the task door, the ledger's one writer (rem's task CLI retired, 2026-11-23), new here
    'taskclaim',  # the claim: one branch, one PR, one owner at a time (user design 2026-11-29), new here
    'taskremind',  # the claim's end-of-turn push reminder, a light Stop row (2026-11-29), new here
    'taskjournal',  # a task's record read: the journal grammar and the union-duplicate reader, new here
    'taskauthority',  # the user's grant to open/close a task, from their own prompt only, new here
    'taskbatch',  # several task decisions under one user approval, and the seat field (D426/D427, #1311), new here
    'taskmigrate',  # the one-time move of a checkout's retired task store into the ledger, new here
    'taskpublish',  # ORIGINAL: 2026-11-27, the ledger pushes its own write (v1 FAM-15), new here
    # ORIGINAL: no door brought a main checkout to its branch tip losslessly; agents did it by hand.
    'mainsync',
    # ORIGINAL: the clean-only removal door is new; it encodes a consumer's incident, not its code.
    'worktrees',
    # ORIGINAL: no consumer ever removed a finished worktree; the lease decision is new here.
    'reclaim',
    'reclaimrun',
    'livesession',  # a tree is live while its HEAD moves, never by an index a read refreshed (split from reclaim)
    'venvprune',  # ORIGINAL: no door swept superseded .venvs/ environments across checkouts
    # ORIGINAL: the scan was lab-commons' own test helper, which is in-kit and so not provenance; no
    # consumer held a copy, which is why each published one had no guard at all.
    'privatemarkers',
    'reword',  # ORIGINAL: the door between PRIVATE-MARKERS and GIT-COMMIT-AMEND (2026-11-19)
    'profile',
    'quantity_values',
    'reports',
    # ORIGINAL: the skip allowance split from reports (2026-11-15, module-size band).
    'skipallowance',
    'reportplace',
    'rules',
    'supersede',
    # ORIGINAL rather than superseding consumer-a' `scripts/gate/dep_sync.py`, and the distinction is
    # the pair's whole point. That script MUTATES an environment and reports what it removed
    # AFTERWARDS; these two never touch one and answer BEFOREHAND, from command text joined to a
    # manifest. Nothing in the family answered "which extras survive" -- `_doorcensus_rows` names it
    # as an ABSENT mechanism rather than implying coverage -- so there is no prior code to name.
    # The TEST-TREE half of the same question, and the one `syncscope`'s docstring names as
    # unmeasurable from a manifest. No prior code in any repo read a test tree for its imports:
    # `testfacts` reads marks and timeouts from the same AST and never an import.
    'collectscope',
    'synccensus',
    'syncscope',
    'unit_slices',
    'units',
    'verdict',
    'remedypaths',
    # ORIGINAL: tracked layout readings and the shared hard directory band (2026-11-15).
    'modulealarm',
    # ORIGINAL, for `dep_observe`'s reason read the other way round: this is the VERDICT half whose
    # readings are `depversions`'s, so the consumer file it would supersede is the one this lane
    # EXISTS to write next -- a per-repo copy of `test_dependencies_take_the_latest.py` that reads a
    # different question today (a ceiling in the declaration, not a frozen resolution).
    'latestversions',
    # THE OTHER HALF OF THAT PAIR, and the boundary was settled by measurement rather than by taste.
    # NOT inside `untimedwaits`, which is the SCAN: that one imports `ast`, takes a `Path`, returns a
    # pinnable SET, refuses BEFORE anything runs and needs a floor. This imports `subprocess`/`time`/
    # `os`, SPAWNS A REAL PROCESS TREE, asserts on ELAPSED TIME, refuses ONE LIVE WAIT and needs no
    # floor -- it has a calibration instead. Measured 2026-09-18: the overlap between the two
    # surfaces is EMPTY. NOT on `dev.bounded` either: 293 lines plus this body lands past the 400
    # band, and `famtests` is where a body a CONSUMER'S architecture test is judged by lives.
    # `untimedwaits`' own docstring already pointed at `bounded.wall_reason` for the sized-ceiling
    # claim; the pointer existed and the module it should have pointed at did not. The readings half,
    # `famtests/_boundedremedy_readings.py`, is private and has no row.
    'boxneeds',
    # ORIGINAL: no consumer file asserted onboarding as one statement; the five repos each failed on a
    # different missing piece (2026-10-20), so there was no local copy for this body to supersede.
    'onboarding',
    # ORIGINAL: no consumer file refused a platform skip; the need arose when an OS became a resource a host
    # supplies by itself (2026-10-21) and a skipped Windows path was found to run on no host at all.
    'platformskips',
    # ORIGINAL: no consumer file refused a host Node; the need arose when the cluster verdict host was ruled
    # Node-free (2026-10-28) and a downstream repo's review JS tests were found to call shutil.which('node').
    'hostnode',
    # ORIGINAL: no consumer file refused a test's unowned temp entry or host-root literal; the need arose when
    # one workstation held 8.9 GB of suite leftovers in %TEMP% and trees at <drive>:/var/tmp, <drive>:/results
    # (2026-11-24).
    'testleaks',
    # ORIGINAL, and it is the only kind it could honestly be: no consumer file asserts this, because
    # nobody had a word for the shape until `boundedremedy`'s own `wider_tier in text` clause was
    # driven on an absent tier word and passed in all three repos on 2026-09-18.
    # NOT inside `untimedwaits`, whose walk shape it shares: that one reads CALLS and asks whether a
    # wait declares a ceiling; this reads DATA FLOW inside one body and asks whether an assertion can
    # fail at all. Measured the same day, the two surfaces share `take_scan` and nothing else, and
    # one is entirely about `subprocess` while the other never mentions it. NOT inside `citedtests`
    # either, the nearest neighbor BY SUBJECT -- a declaration that lies -- which reads PROSE
    # against the whole tree where this cannot see across a single function boundary.
    'echoedtoken',
    # ORIGINAL in the kit: refuses consumer-local push-admission copies once `admission` exists.
    'localadmission',
    # ORIGINAL, and it is the only kind it could honestly be: no consumer file asks this question, and
    # the absence is the finding rather than a gap in the search. All four placement rosters STORE the
    # density reading that decided each row in that row's `why` prose, all four re-derive that reading
    # elsewhere, and not one compares the two -- so a number goes stale silently and the roster, which
    # is the family's migration progress meter, over-states the work left. Measured 2026-09-19 with
    # this module pointed at them: 210 stored readings across 96 rows disagree with re-deriving them,
    # in four repos that were all green. NOT `placement`, which reads the manifest's KEYS against a
    # walk and bounds two bars against readings PASSED to it -- it never opens a row's prose. NOT
    # `rostercensus` either, which reads a row's SIDE against the published kit and is blind to the
    # numbers under it. NOT `density`, which is the METER: it computes a reading and judges nothing,
    # and this judges a SENTENCE against whatever meter the consumer supplies.
    'storedreadings',
    'venvspelling',
    # ORIGINAL: no consumer holds a guard it would supersede; it refuses their re-declared settings.
    'sharedsettings',
    # ORIGINAL for the reason `venvspelling` states one row up: what it centralizes is a STRING,
    # not a forked file.
    'venvpath',
    # ORIGINAL (dev-lab #632): no consumer published an environment by pointer; the side-by-side layout is new.
    'venvpointer',
    'venvcurrent',
    # ORIGINAL: no consumer file ran JS on a declared engine; every JS test called `shutil.which('node')` until the
    # Node-free cluster verdict host (2026-10-28) made that host dependency red.
    'jsrun',
    'worktreeplace',
    'worktreename',  # ORIGINAL: no consumer refused a hash-named worktree before the ruling of 2026-11-22
    'imagepath',  # ORIGINAL: the Stop hook's second reading, an image named by a relative path (ruling 2026-11-22)
    'ephemeralrefs',
    'famfiles',
    # ORIGINAL: an audit (2026-10-21) found consumer pages restating registry rules, and no consumer
    # file refused the copy -- there is nothing to supersede.
    'restatedrules',
    # ORIGINAL: SPLIT-BY-CONCEPT was prose until this body; no consumer guard read module names.
    'sizesplits',
    # ORIGINAL: no consumer held a NO-CJK file before this plugin; it is the one always-on body (2026-11-07).
    'alwayson',
    # ORIGINAL: no repo ran these four bodies over its own tree until D42 wired them here (2026-11-17).
    'treechecks',
    # -- `dev_lab.dev.githooks`: the TOML hook table and its runner, and the per-file checks.
    'table',
    'runner',
    'inprocess',  # ORIGINAL: split from runner: a `python -m` row run in the stage's one interpreter (2026-11-16)
    'gitfailure',  # ORIGINAL: split from runner: the runner's own failed git query, named (O21, 2026-11-19)
    'filechecks',
    'ciworkflows',
    'heavybox',  # ORIGINAL: cargo builds and native syncs take the host box at a declared cost (2026-11-29)
    'ciworkflowrefusals',  # the render refusals and their placeholders, split from ciworkflows (2026-11-29)
    'ciworkflowshape',  # a rendered workflow's pure transforms, split from ciworkflows (2026-11-20)
    'backedup',  # a file replaced whole, its previous content kept: the machine-file doors' one write (2026-11-20)
    'nightlycron',  # ORIGINAL: split from ciworkflows: a workflow's nightly declaration as a cron (D63, 2026-11-19)
    'nativewheels',  # ORIGINAL: no consumer built a wheel per OS before this opt-in (#981, 2026-11-27)
    'rendergoldens',  # ORIGINAL: no consumer pinned another repo's renders (contract 5, 2026-11-12)
    # ORIGINAL: new mechanisms no consumer held a file for.
    'automode',
    'jobparts',
    'hostedjobs',  # ORIGINAL: split from jobparts: a hosted part's own workflow job render (2026-11-21)
    'hostedparts',  # ORIGINAL: split from jobparts: the hosted-part declaration reader (2026-11-17)
    # ORIGINAL: no prior mechanism measured a pinned selection on hosted runners without producing a part (2026-11-15).
    'jobmeasure',
    'native_session',  # ORIGINAL: one validated native harness identity, apart from worktree provenance (2026-11-15)
    'planrun',  # ORIGINAL: a consent plan's preflight and ordered run (2026-11-11)
    'planremote',  # ORIGINAL: split from planrun: the hosts a consent plan runs on (2026-11-11)
    'planrunpreflight',  # ORIGINAL: split from planrun: every door checked before the code is spent (2026-11-13)
    'planrunsteps',  # ORIGINAL: split from planrun: the steps file a plan runs (2026-11-13)
    'planrunupgrade',  # ORIGINAL: preflight asks a host whether its installed upgrade reaches the grant (2026-11-29)
    'sshholdrun',  # ORIGINAL: split from sshhold: a command or credential sent through a held session (2026-11-13)
    'planrunoffer',  # ORIGINAL: split from planrunpreflight: the green recorded, reproved by the code door (2026-11-22)
    'sshholdprobe',  # ORIGINAL: the key asked with no code before a key + code host reads one (2026-11-22)
    'sshholdplan',  # ORIGINAL: split from sshhold: one code opens a plan's hosts, a held one reused (2026-11-16)
    'sshholdwire',  # ORIGINAL: split from sshhold: the client half of the holder's protocol (2026-11-13)
    'walls',  # ORIGINAL: every refusal is one ledger line (2026-11-13)
    'pushwatch',  # push-line parsing and the heard line a push door prints (2026-11-16: its hook deleted)
    'venvfollow',
    'oldcopies',  # ORIGINAL: the old layout's copies, one list drift reports and retention deletes (2026-11-22)
    'quotawatch',  # ORIGINAL: an account's quota judged against the two declared lines, before it fills (2026-11-22)
    'headroom',  # ORIGINAL: a deploy refuses by name what the file quota cannot fit (2026-11-22)
    'selfclean',  # ORIGINAL: a failed deploy step removes its own half-built output (2026-11-22)
    'accountsweep',  # ORIGINAL: the caller's retention rules streamed to an account too full to update (2026-11-22)
    'checkoutfollow',  # ORIGINAL: a clean primary checkout follows its integration branch (2026-11-12)
    'liverun',
    'processkinds',  # split out of liverun (MODULE-SIZE-ALARM), 2026-12-02
    'nativelane',  # 2026-12-03, consumer v1 #1319/#1813: Python env first, native queued; a source-only lane
    'nativescope',  # 2026-12-02, consumer v1 #1634: a targeted run over a stale native it never imports
    'codexdeny',  # ORIGINAL: the deny registry rendered as Codex execpolicy rules, and its gaps (2026-11-16)
    'trackedrender',  # ORIGINAL: split from agent_guard: a tracked render needs the checkout's kit (2026-11-17)
    'retiredfiles',  # ORIGINAL: split from codeplace: a checkout's own declared retired-file rows (2026-11-17)
    'retirementclass',  # ORIGINAL: keep-valuable-options -- each retirement classified (O55, 2026-11-20)
    'strays',  # ORIGINAL: split from codeplace: the STRAY-FILE-REFUSED census and its hooks (2026-11-17)
    'metrics',
    'metrics_compute',
    'metrics_report',
    'reviewcommand',
    'reviewbudget',  # the review's dollar cap, new here
    'reviewcap',  # a review that did not run warns and merges, new here
    'commandpart',  # a non-pytest repo's one command part, new here
    'commandtests',  # the declared producer command cut to a verify selection, new here
    'reviewgate',  # the one reviewed-head predicate, new here
    'reviewgitauth',  # the review door's file-held tokens, new here
    'reviewpolicy',  # the review policy exported for every trigger, new here
    'hostalarm',  # a pressed host tells its agents and its humans (D54), new here
    'drift',  # a lock pin left behind its dependency, or a host off its lock, alarms; new here
    'escapes',  # the tick's census of writes that escaped every allowed root, new here
    'consentguard',  # CONSENT-CODE-FROM-THE-USER: the consent state dir and the planted-credential refusal, new here
    'frozen',  # USER-FROZEN-FILES: the user's frozen files and closed tracked inventory (2026-11-24), new here
    'machineguard',  # MACHINE-FILE-IS-RENDERED: the machine file is written by its doors alone, new here
    'familyrepos',  # FAMILY-REPO-IS-CHECKED-OUT: [repos] against the family's repos, listed and enforced, new here
    'familymanifest',  # a repo's manifest text or its family row's declaration (split from familyrepos)
    'writeroots',  # WRITES-STAY-IN-THE-TREE: the write-prone roots outside every checkout, new here
    'tmpsweep',  # the census, Stop report and age sweep over those roots, new here
    'purge',  # one door deletes one git-ignored, untracked named path (rulings 2026-11-23), new here
    'strayleaks',  # the leak families the suites left outside temp, removed only by proof, new here
    'hpcusage',  # an HPC account's last day read from sacct, new here
    'security',
    # ORIGINAL: the blobless-clone prefetch and the review-code classification are
    # forge mechanisms new to the family; no consumer held one.
    'blobfetch',
    'boxmigrate',  # the one box-ledger migration step every installing door runs (lab-commons #208)
    'reviewcode',
    # ORIGINAL: the bundle review splits PREPARE from JUDGE (user decision 2026-11-03); nothing held either half.
    'reviewbundle',
    'reviewforgediff',  # the forge's own diff parsed, split from reviewbundle (2026-11-20)
    # ORIGINAL: user ruling 2026-11-07, one table of agent doors; it replaces kit-internal copies, no consumer's.
    'agentpolicy',
    # ORIGINAL: split out of `agentpolicy` inside the kit (2026-11-10); no consumer held it.
    'doorrows',
    # ORIGINAL: split out of `agentpolicy` inside the kit (2026-11-16); no consumer held it.
    'remotedoors',
    # ORIGINAL: the scratch-repo git environment (2026-11-10, the core.bare flip); no consumer held it.
    'gitenv',
    # ORIGINAL: pinned data dependencies (2026-11-10); no consumer pinned a data repo before.
    'datadeps',
    # ORIGINAL: a data PR's consumer runs (2026-11-10); no consumer judged a data PR before.
    'dataconsumers',
    # ORIGINAL: user ruling 2026-11-11, a data repo's tests/base is its consumers' tests; no consumer held it.
    'verifiedby',
    # ORIGINAL: D80 (2026-11-18), an untracked-and-ignored path is kept across a tree move; no consumer held it.
    'keepignored',
    # ORIGINAL: D78 (2026-11-18), a part's needs refused by name when their extra is missing; no consumer held it.
    'depneeds',
    # ORIGINAL: D76 (2026-11-18), a pinned, sha256-checked tool installed user-space; no consumer held one.
    'toolrelease',
    # ORIGINAL: 2026-11-20, the MAIN checkout and family root read from git alone, importable against any lab-commons.
    'familyroot',
    # ORIGINAL: 2026-11-20, COMMONS-BELOW-FLOOR names the heal of a kit whose lab-commons predates its dev-lab.
    'commonsfloor',
    # ORIGINAL: 2026-11-20, the uv that writes a lock is the pinned release installed beside any other.
    'uvrelease',
    # ORIGINAL: 2026-11-23, the holder record beside a cluster tick's lock: who holds it and in which phase.
    'tickholder',
    'fitting',  # ORIGINAL: 2026-11-23, the interpreter a bootstrap door names imports dev_lab and fits requires-python
    'layout',  # ORIGINAL: 2026-11-23, DECLARED-LAYOUT and NO-BACKUP-COPIES, a checkout's tree as an allow-list
    'changeselect',  # ORIGINAL: 2026-11-24, the tests a change reaches, run by verify --changed
    'stallwatch',  # ORIGINAL: 2026-11-24, a test run ends when it is dead, not when the wall says so
    'worktreeseeds',  # ORIGINAL: 2026-11-24, the gitignored files a worktree is gated with, as data
    'cratefresh',  # ORIGINAL: 2026-11-24, the Rust side of dependency freshness
    'toolchain',  # ORIGINAL: 2026-11-24, what a checkout needs on this host before its environment can build
    'docrows',  # ORIGINAL: 2026-11-24, a repo's documentation site built from data
    'docrules',  # ORIGINAL: 2026-11-24, the family doc rules re-injected before a document is edited
    'hiddenintake',  # ORIGINAL: 2026-11-24, TYPED-VALUES-ARE-SHOWN over every family repo's tracked code
    'secretkit',  # ORIGINAL: 2026-11-24, TYPED-VALUES-ARE-SHOWN, the kit half: a stale kit never prompts
    'machineroutes',  # ORIGINAL: 2026-11-24, MACHINES-MEET-ONLY-THROUGH-THE-FORGE
    'githubtests',  # ORIGINAL: 2026-11-27, GITHUB-TESTS-ON-ACTIONS
    'notices',  # ORIGINAL: 2026-11-24, the third-party license notice generated from the environment
    'portmeasure',  # ORIGINAL: 2026-11-24, MEASURE-BEFORE-PORTING, a new native crate carries its measured reason
    'priorart',  # ORIGINAL: 2026-11-24, PRIOR-ART-FIRST, a new product module named like an existing one cites it
    'spelling',  # ORIGINAL: 2026-11-24, US-SPELLING-IS-CHECKED, typos in locale en-us
    'salvage',  # ORIGINAL: 2026-11-24, worktrees --salvage and --reap-orphans record a tree's work first
    'branchlocal',  # ORIGINAL: 2026-11-25, branchdelete --local deletes local branches their content landed
    'envreads',  # ORIGINAL: 2026-11-25, ENV-IS-READ-ONCE, the environment is read in a declared entry only
    'harness',  # ORIGINAL: 2026-11-25, dev-lab's ENV-IS-READ-ONCE entry, the harness context as a typed record
    'complexity',  # ORIGINAL: 2026-11-25, the per-owner complexity report (fan-out, call path, surface), not a gate
    'branchcensus',  # the branch census and its two ref readers, split from branchset (2026-11-26)
    'repodeltas',  # loading a repo's DELTAS module, split from famfiles (2026-11-26)
    'forgeyield',  # ORIGINAL: 2026-12-02, dev-lab #1305 P1, a queued integration run preempts its seat's PR runs
    'standby',  # ORIGINAL: 2026-11-28, v1 ruling D218, a posted standby is a resting state
)
