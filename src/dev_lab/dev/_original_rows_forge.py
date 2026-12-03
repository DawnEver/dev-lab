"""THE ORIGINAL `dev_lab.dev.forge*` MODULES -- DATA, one name per module.

The forge half of the `original` registry (`_original_rows.py` holds the rest; split by responsibility at
the module-size band, 2026-11-14). READ AS SOURCE by `dev_lab.dev._provenance.provenance_rows`, never imported.
"""

from __future__ import annotations

from typing import Final

__all__ = ['ORIGINAL_MODULES']

ORIGINAL_MODULES: Final[tuple[str, ...]] = (
    'forgeserve',
    'forgeproduce',
    'forgecarry',
    # See the module docstring above: declared original against a measured 2-name overlap.
    'forge',
    # No consumer had issue/PR verbs or a token installer to fork: each box ran ``gh``/``tea`` or a
    # browser. Checked 2026-10-01 against every consumer's tracked files.
    'forgeauth',
    'forgecli',
    'forgecred',
    'forgefailure',
    'forgework',
    'forgeclient',  # the one place a forge Client is built, split from forgework (module-size band)
    'forgestatus',
    # ORIGINAL: 2026-11-27, a status description longer than its forge stores continues, never cut.
    'statuscontinuation',
    # ORIGINAL: 2026-11-28, the hosted CI job log reader (#990) and the native wheel job render; no consumer had either.
    'forgeci',
    'forgecirefusal',  # the refusal and its door, split from forgeci at the module-size band (2026-11-29)
    'nativewheeljobs',
    'forgeoutbox',
    'forgelabels',
    'forgepublish',
    'forgeintent',
    'forgenotice',
    'forgetry',
    'forgewait',
    'forgerecords',
    'forgerecordkeep',  # the prune selection split out of forgerecords (2026-11-15)
    'forgetick',
    'forgeautosync',
    'forgeintegration',
    'forgelanes',
    'forgemerge',
    'forgemessages',  # the message condition split out of forgemerge (2026-11-07)
    # ORIGINAL: split out of forgemerge inside the kit by responsibility (2026-11-13); no consumer held them.
    'forgemergecall',
    'forgemergeready',
    'forgemergewaits',
    'forgereview',
    'forgereview_declared',
    'forgereview_findings',
    # ORIGINAL: the review read the whole diff or nothing; the slice budget and lenses are new here.
    'forgereview_command',
    'forgereview_scope',
    'forgereview_runtimes',
    'forgesecrets',
    'forgepulls',
    'forgesync',
    'syncsettle',  # split from forgesync at the module-size band: a failed step's pending merge (#1861, 2026-12-03)
    'forgerun',
    'forgesupersede',
    'forgescope',
    'forgerunpost',
    'forgerunstate',
    'forgeclaim',
    'forgeschedule',
    'forgequeue',
    'forgequeueshow',  # split from forgequeue at the module-size band: the queue view as text (2026-12-03)
    'forgehosts',
    'forgepoller',
    'forgesettled',
    'forgeprovides',
    'forgetidy',
    'forgereview_claim',
    'forgeoom',
    'forgeslurm',
    # ORIGINAL: a submit detached from the tick under its own lock was never done; split from forgeserve (2026-11-08).
    'forgesubmit',
    'forgeship',
    'forgealarm',
    'forgefleet',
    # ORIGINAL: split out of forgetick/forgeserve inside the kit; no consumer held them.
    'forgetake',
    'forgerounds',
    'forgecoalesce',
    'forgeservesteps',
    'forgeservedeclared',  # the declaration a serve reads, refused by name, split from forgeserve (2026-11-22)
    'forgeunit',
    'forgeorigin',
    'forgerequest',
    'forgerequesthost',
    'forgerequestpaths',
    # ORIGINAL: shared demand derived from the forge's run records; no consumer read them (D4).
    'forgedemand',
    'forgeissue',
    'forgeroute',
    # ORIGINAL: both are forge mechanisms of 2026-10-22 with no consumer file before them.
    'forgescarce',
    # ORIGINAL: a standing verdict and 'review again' were read inline in forgereview; split out 2026-11-07.
    'forgereview_stands',
    'forgefacts',
    # ORIGINAL: lock freshness and branch set as forge statuses on a PR head (2026-10-24).
    'forgeheadgate',
    'forgestuck',
    'forgewatch',
    # ORIGINAL: the forge's review/security gate, new here; and the in-kit splits of `metrics` and
    # `forge` (a split of a kit module supersedes no CONSUMER file, so it inherits the parent's kind).
    'forgecontexts',
    'forgereview_advice',
    'forgereview_summary',
    'forgesecurity',
    'forgetakeover',
    'forgeaffinity',  # HPC account affinity of verify parts, new here
    'forgeapp',  # a GitHub App as a forge identity (the judge's), new here
    'forgereview_gate',  # the one review gate every merge door reads, split from forgereview_declared
    'forgereview_identity',  # who reviews: the forge's status, never a head's author, new here
    'forgereview_independent',  # an author's own session never approves its head, new here
    'forgerunshow',  # a cluster run's findings published on the forge, new here
    'forgedraft',  # a PR opens as a draft until its author marks it ready (D53), new here
    'forgehold',  # a PR held from the merge tick by a label where its draft is refused, new here
    'forgeorphan',  # MERGE-OR-DELETE executed: an orphaned PR is labeled to the integrator (2026-11-15)
    'forgebacklog',  # a ready head unreviewed past the bound pages once, new here
    'forgebreakglass',
    'forgeauthnotice',  # the session-start token check: a refused forge token heard before an agent complains
    'forgereview_bundle',
    'forgereview_job',  # an in-kit split of forgetakeover: the forge's review job
    'forgereview_batch',  # the Batch API resume of a pending review, new here
    'forgeprotect',  # branch protection declared, planned and applied on both forges, new here
    # ORIGINAL: split out of `forgework` inside the kit by concept; no consumer held it.
    'forgestamp',
    # ORIGINAL: the poller pass's read memo (2026-11-04); no consumer polled the forge.
    'forgememo',
    # ORIGINAL: the door's label verb (2026-11-10, a repo's needs-consent label); no consumer wrote a label.
    'forgelabel',
    # ORIGINAL: the refusal feedback of `forge auth` (2026-11-10); no consumer recorded a verdict.
    'forgeverdict',
    # ORIGINAL: split out of `forgeauth` inside the kit (2026-11-10); no consumer held it.
    'forgekeyfile',
    # ORIGINAL: the serve step that carries out a data PR's consumer runs (2026-11-11); no consumer held it.
    'forgedataruns',
    # ORIGINAL: branch protection vs a declaration, split out of `forge` by concept (2026-11-14); no consumer held it.
    'forgerule',
    # ORIGINAL: a forge read's busy seconds per phase (2026-11-13, the 170 s queue); no consumer measured it.
    'forgephases',
    # Moved from _original_rows.py at the module-size band (2026-11-25): the forge and PR rows belong here.
    'forgetask',  # the forge task verbs, split from forgecli to keep it under the module bound
    'pradmit',
    'prlanded',
    'prcontinue',
    'forgepages',  # ORIGINAL: split from forgework: a listing read page by page (2026-11-15)
    'forgefeed',  # ORIGINAL: one machine hearer reads declared repos' updated issues into task inboxes (D79, D81)
    'forgethreads',  # the threads read, cursor and own comments, split from forgefeed (module-size band)
    'forgefeedstatus',  # the hearer's liveness, stable interpreter and a task's subscription (v1 #2)
    'sessionfeed',  # ORIGINAL: what each session hears -- tasks, threads, its PRs -- whatever its branch (D319)
    'sessionwake',  # ORIGINAL: an idle session woken from its one queue, one adapter per harness (D319)
    'forgewaves',  # ORIGINAL: an unacknowledged break-glass wave reaches each session once (ruling 2026-11-19)
    'prsuperseded',
    # ORIGINAL: a stale pr/* head was caught only after the push, by the forge's alarm (2026-11-07).
    'prcurrent',
    # ORIGINAL in the kit: it absorbs consumer-local push-admission bodies, which live in other trees.
    'pushgate',
    'sessionprs',  # ORIGINAL: a session's PRs in every repo, read by `forge watch --session` (2026-11-11)
    'sessionpoll',  # ORIGINAL: split from forgewatch: one read of a session's PRs, shared by both watchers (2026-11-15)
    'forgepr',  # ORIGINAL: pr close and pr edit, split from forgecli at the module-size band (2026-11-25)
    # ORIGINAL: no door removed a whole redundant clone; RECURSIVE-DELETE refused it with no exit (2026-11-19).
    'cloneremove',
    # ORIGINAL: no door purged the pre-generation unit results a records home still held (2026-11-17).
    'forgerecordpurge',
    # ORIGINAL: the read-only secret-name list (2026-11-10); no consumer listed names.
    'forgesecretnames',
    'producerpriority',  # below-normal producer process priority, split from forgeproduce (2026-11-26)
    'hostsissue',  # the hosts issue (identity, lookup, opening), split from forgehosts (2026-11-26)
    'hostedsetup',  # ORIGINAL: 2026-11-27, a hosted part's setup posts its own failure class (dev-lab#998)
    'issuetracked',  # ORIGINAL: 2026-11-30, an integrator-tracked issue's plan and verified close (v1 #13 59279)
    'forgegates',  # ORIGINAL: 2026-11-30, the ready and break-glass gates (v1 #442: D320, D322, D323)
    'issueclaim',  # leased issue claims and the queue render, split from forgeissue (2026-11-30)
    'issuecomments',  # issue comment reads, split from forgeissue (2026-11-30)
    'forgetaskplan',  # a tracked task's plan, scope and verified closure, split from forgeissue (2026-11-30)
    'forgedeadline',  # ORIGINAL: 2026-12-01, one deadline over a forge verb after a create hung 70 minutes
    'forgegittimeout',  # ORIGINAL: 2026-11-30, a git timeout under a forge verb is retried, then named
    'retentionfailed',  # ORIGINAL: 2026-11-30, a failed run's tree kept the ruled 30 days (v1 #1 61252)
    'retentionqueue',  # ORIGINAL: 2026-12-01, the queue half of retention's in-flight rule, split from retentionplan
    'forgeadmission',  # ORIGINAL: 2026-12-01, a PR's admission gates computed from its live diff (D394)
    'forgelanding',  # ORIGINAL: 2026-12-02, the one landing gate of the forge merge and break-glass
    'forgemergetrain',  # ORIGINAL: 2026-12-03, the merge train -- one candidate, one check, ff or bisect (#1372)
    'forgetrain',  # ORIGINAL: 2026-11-30, forge train build, show and land -- N PRs composed into one branch
    'prcatchup',  # ORIGINAL: 2026-12-01, a queued break-glass head catches up with integration first (D394)
    'forumthreads',  # ORIGINAL: 2026-11-30, a repo's declared forum threads, heard at SessionStart
    'sessionreceipt',  # ORIGINAL: 2026-11-30, read receipts: the newest comment each session read (D314)
    'forgefirstreview',  # ORIGINAL: seat first review, any seat's verdict on a PR head (D441/D442, 2026-12-02)
    'forgefirstreview_cli',  # ORIGINAL: forge review verdict|override|queue|lenses (D441/D442/D445)
    'reviewlenses',  # ORIGINAL: the family review lens table, read by the verdict door (D445 (6))
    'forgewithdraw',  # ORIGINAL: forge run withdraw, a PR tip's own claims released retryable (ruling 2026-12-02)
    'forgeyield',  # ORIGINAL: 2026-12-02, dev-lab #1305 P1, a queued integration run preempts its seat's PR runs
)
