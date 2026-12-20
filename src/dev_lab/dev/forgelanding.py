"""THE LANDING GATE: the one judgment both server-side merge doors ask before a PR head lands (user ruling 2026-12-02).

Landing is the forge's server-side merge alone -- the merge decision's (:func:`dev_lab.dev.forgemerge.judged`, the
serve tick and ``forge merge ready``) and break-glass's (``forge pr breakglass N [--queue]``,
:mod:`dev_lab.dev.forgebreakglass`); no local train. Both ask :func:`landing_walls`, so a condition is stated once:

* :data:`CLAIM_ONLY` -- the head changes some path against its base: a head holding only ``task start``'s empty claim
  commit has nothing to land, and landing it would close the PR under the seat still testing its feature commits.
  Asked first and alone; waived by break-glass (D172).
* :data:`ADMISSION` -- the PR passes its admission (:func:`dev_lab.dev.forgeadmission.admitted`, read live from the
  forge, the record ``forge admission`` posts): no textual conflict with the target and the evidence its diff asks
  for in the body -- a manifest gated by its own ``merge_checks`` shows its evidence through those checks, never a
  body line it cannot produce. Admission's review clause is judged by :data:`REVIEW` below, never twice.
* never ``USER-FROZEN-FILES``: frozen receipts act at promotion to the trunk, never at landing on integration (user
  ruling D82, :func:`dev_lab.dev._frozen_forum.unreceipted` read by ``integrate promote``).
* ``OWNER-DAG`` and ``DECLARED-LAYOUT`` at break-glass -- the trial-merge tree passes both static checks
  (:func:`dev_lab.dev.forgegates.static_walls`, user ruling 2026-12-02); a normal landing meets them in the tests.
* :data:`HAND_EDITED` -- the head edits no IR version file (:mod:`dev_lab.dev.irlandingwall`, D220): only a landing
  writes it. Waived by break-glass (D172).
* :data:`PROPOSED` -- every new rule ID or CLI verb the head adds is declared by a ``Proposed: <NAME>`` trailer and
  named by a user ruling in its task's journal (:mod:`dev_lab.dev.proposedwall`). Waived by break-glass (D172).
* :data:`PRODUCER` -- the repo's ``tests`` role is bound to THE producer its forge accepts (:data:`ACCEPTED`, user
  ruling 2026-12-02, a standing principle): a gitea repo lands only on the HPC verification accounts' ``tests/<part>``
  verdicts, a GitHub repo only on GitHub CI's. Every required part standing PASS at the head is the merge decision's
  own reading (:func:`dev_lab.dev.forgemergewaits.status_waits`), which :func:`~dev_lab.dev.forgemerge.judged`
  asks beside this gate; a repo bound to any other producer is refused BY NAME, its door break-glass ``--queue``.
* :data:`REVIEW` -- an admission-substantive head (``[tool.dev_lab.ready] substantive``) carries a ``success``
  :data:`~dev_lab.dev.forgecontexts.REVIEW_CONTEXT` status.
* :data:`JUDGE_SECURITY` -- the judge's standing verdict at the head names no security finding
  (:mod:`dev_lab.dev.judgefindings`, D173). Its design and correctness findings never hold the merge: ``forge land``
  files each as a backlog row of the PR's task.

BREAK-GLASS (user waves, D395/D396; D172 "break glass may optionally go past everything, only security issues
block", user, translated; D174) waives every landing gate but a security finding: :data:`CLAIM_ONLY`,
:data:`PRODUCER`, :data:`REVIEW`, :data:`HAND_EDITED`, :data:`PROPOSED`
and admission's body test-evidence clause are not asked. :data:`JUDGE_SECURITY` is always asked. What break-glass
still meets is no gate but a fact of the merge or of its door: admission's merge-conflict clause (git cannot merge
it), the side-head refusal (D219), the owner-DAG and layout checks and the opt-in
:func:`~dev_lab.dev.forgegates.breakglass_walls`. The frozen-file receipt is promotion's, where break-glass waives
it for every frozen file but the dependency-bearing ones (:mod:`dev_lab.dev.breakglasswaiver`, D174).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev.forgeadmission import admitted
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, REVIEW_CONTEXT
from dev_lab.dev.forgegates import Wall, breakglass_walls, static_walls
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.irlandingwall import HAND_EDITED, hand_edit_walls
from dev_lab.dev.judgefindings import JUDGE_SECURITY, security_walls
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.proposedwall import PROPOSED, proposed_walls
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.roles import CI, HPC, TESTS, roles_at
from dev_lab.dev.taskhead import task_of

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'ACCEPTED',
    'ADMISSION',
    'CLAIM_ONLY',
    'HAND_EDITED',
    'JUDGE_SECURITY',
    'PRODUCER',
    'PROPOSED',
    'REVIEW',
    'SIDE_HEAD',
    'breakglass_landing',
    'landing_walls',
    'side_head_walls',
]

ADMISSION: Final = 'LANDING-NEEDS-ADMISSION'
CLAIM_ONLY: Final = 'CLAIM-ONLY-HEAD'
PRODUCER: Final = 'LANDING-NEEDS-HPC-VERDICTS'
REVIEW: Final = 'LANDING-NEEDS-REVIEW'
SIDE_HEAD: Final = 'ONE-BRANCH-PER-SESSION'
#: The ONE tests producer each forge's repos land on (user ruling 2026-12-02): gitea -> HPC verification, GitHub -> CI.
ACCEPTED: Final = {'gitea': HPC, 'github': CI}


def landing_walls(root: Path, client: Client, pull: PullRequest, *, breakglass: bool) -> list[Wall]:
    """Why *pull*'s head may not land under *root*'s declarations; empty when nothing refuses.

    *breakglass*: the door is a user wave, which waives every gate but a security finding (D172), never a merge
    conflict, an owner-DAG or a layout violation.
    """
    head, record = admitted(root, client, pull.number, at=pull.head_sha)  # an --at pull is judged at its sha
    if record.empty and not breakglass:  # nothing to land, and landing closes the PR; a wave waives it (D172)
        return [Wall(
            CLAIM_ONLY,
            f'#{pull.number} head {head[:12]} changes nothing against {pull.base}: nothing to land yet (only the '
            f'claim commit `task start` makes, or a net-empty diff)',
            'push the feature commits to the branch; the PR lands once its head carries them',
        )]  # fmt: skip
    walls: list[Wall] = []
    # A manifest gated by its own merge_checks runs no verify: those checks ARE its evidence, which the merge
    # decision reads; a body VERDICT line it cannot produce is never asked of it.
    checked = bool(load_policy(root).merge_checks)
    if record.conflict or (not breakglass and not checked and not record.evidence_present):
        said = record.conflict_line if breakglass or checked else record.describe()
        walls.append(Wall(
            ADMISSION,
            f'#{pull.number} head {head[:12]} is not admitted -- {said}',
            f'supply what it names (sync a conflict; put the VERDICT line in the PR body), push; python -m '
            f'dev_lab.dev.forge admission {pull.number} says the record',
        ))  # fmt: skip
    walls += security_walls(client, pull)  # D172/D173: a security finding holds every door, break-glass too
    if breakglass:  # D172: the version (D220) and a new name's receipt are waived with the rest
        return [*walls, *static_walls(root, pull), *breakglass_walls(root, client, pull)]
    walls += hand_edit_walls(root, pull, head)  # D220: the version is the landing's to write
    walls += proposed_walls(root, pull, head)  # a new name waits for the user's receipt
    accepted = ACCEPTED.get(client.backend.name, HPC)
    # THE ONE DECLARED EXCEPTION (user ruling 2026-12-02): a manifest gated by its own merge_checks (the config repo,
    # rulings 2026-11-12/-16) lands on those checks, which the merge decision reads in place of the test parts.
    if not checked and (kind := roles_at(root).kind(TESTS)) != accepted:
        walls.append(Wall(
            PRODUCER,
            f'{client.forge.owner}/{client.forge.repo} on {client.backend.name} lands only on {accepted} '
            f'{CONTEXT_PREFIX}<part> verdicts (user ruling 2026-12-02), and its tests role is bound to {kind}: the '
            f'forge cannot judge #{pull.number} green',
            f'land it by break-glass inside an open wave: python -m dev_lab.dev.forge pr breakglass {pull.number} '
            f'--queue --reason "..."; the forge merges it once the family binds its tests to {accepted}',
        ))  # fmt: skip
    if record.review_required and not any(
        one.context == REVIEW_CONTEXT and one.state == 'success' for one in status_list(client, head)
    ):
        walls.append(Wall(
            REVIEW,
            f'#{pull.number} head {head[:12]} changes substantive {", ".join(record.review_paths)} and carries no '
            f'success {REVIEW_CONTEXT} status',
            f'have the review run at this head (it posts {REVIEW_CONTEXT}), then the forge merges it on its next tick',
        ))  # fmt: skip
    return walls


def breakglass_landing(root: Path, client: Client, pull: PullRequest) -> list[Wall]:
    """:func:`landing_walls` as break-glass asks it: no conflict, DAG or layout fault, no security finding (D172).

    Under ``pr_heads = "integration"`` (D558; the family default, D103) a head other than its task's integration
    branch is refused first, always (user ruling D219): a side head is never what break-glass lands.
    """
    return [*side_head_walls(root, pull), *landing_walls(root, client, pull, breakglass=True)]


def side_head_walls(root: Path, pull: PullRequest) -> list[Wall]:
    """:data:`SIDE_HEAD` when *root*'s ``pr_heads`` is ``"integration"`` and *pull* heads no task integration."""
    policy = load_policy(root)
    machine = {RELOCK_BRANCH, *(row.branch for row in policy.derived)}
    if policy.pr_heads != 'integration' or task_of(pull.head) is not None or pull.head in machine:
        return []
    return [Wall(
        SIDE_HEAD,
        f'#{pull.number} heads {pull.head}, and this repo lands a task only from pr/<task>/integration (pr_heads = '
        f'"integration", D558): break-glass lands no side head (D219)',
        f'merge {pull.head} into pr/<task>/integration of its task and land that PR; a tests-only or format-only '
        f'commit there lands without the non-author review (REVIEW-WAIVED-FOR-TEST-OR-FORMAT)',
    )]  # fmt: skip


# ORIGINAL: 2026-12-02, the one landing gate of the forge merge and break-glass
__provenance__ = ('original',)
