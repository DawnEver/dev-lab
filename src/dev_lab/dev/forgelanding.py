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
  (:mod:`dev_lab.dev.judgefindings`, D173). Its
  design and correctness findings never hold the merge: ``forge land`` files each as a backlog row of the
  PR's task.

BREAK-GLASS (user waves, D395/D396; D172 "break glass may optionally go past everything, only security issues
block", user, translated; D174) waives every landing gate but a security finding: :data:`CLAIM_ONLY`,
:data:`PRODUCER`, :data:`REVIEW`, :data:`HAND_EDITED`, :data:`PROPOSED`
and admission's body test-evidence clause are not asked. :data:`JUDGE_SECURITY` is always asked. What break-glass
still meets (user ruling D177) is admission's merge-conflict clause (git cannot merge it) and the owner-DAG check
(:data:`OWNER_DAG`), and the merged result compiles (:mod:`dev_lab.dev.mergecompiles`, user ruling D60 of
mesh-discretization); the side-head refusal (D219), the layout check and the opt-in
:func:`~dev_lab.dev.forgegates.breakglass_walls` are waived with the rest. The frozen-file receipt is promotion's,
where break-glass waives
it for every frozen file but the dependency-bearing ones (:mod:`dev_lab.dev.breakglasswaiver`, D174).
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import breakglassstatic, mergecompiles, seatreview
from dev_lab.dev.forgeadmission import admitted
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, REVIEW_CONTEXT
from dev_lab.dev.forgegates import Wall, static_walls
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.irlandingwall import HAND_EDITED, hand_edit_walls
from dev_lab.dev.judgefindings import JUDGE_SECURITY, NOT_REVIEWED, security_walls
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.mergeloss import landing_losses
from dev_lab.dev.ownerdag import RULE_ID as OWNER_DAG
from dev_lab.dev.proposedwall import PROPOSED, proposed_walls
from dev_lab.dev.reviewturn import ask_now
from dev_lab.dev.roles import CI, HPC, TESTS, roles_at

if TYPE_CHECKING:
    from collections.abc import Sequence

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
    'breakglass_landing',
    'landing_walls',
    'main',
    'merged_walls',
]

ADMISSION: Final = 'LANDING-NEEDS-ADMISSION'
CLAIM_ONLY: Final = 'CLAIM-ONLY-HEAD'
PRODUCER: Final = 'LANDING-NEEDS-HPC-VERDICTS'
REVIEW: Final = NOT_REVIEWED
#: A trunk test a merge of the PR dropped and no commit names (D269).
LOST_TEST: Final = 'MERGE-DEVIATIONS-NAMED'
LOST_DOOR: Final = 'restore the test, or push the commit that names it, as the line says; then land the new head'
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
    # D172/D173: the judge's state holds at every door, break-glass too, failing closed when a review is needed
    unread = record.review_required and not seatreview.stands(root, client, pull)  # D188: a seat stands in
    walls += security_walls(client, pull, needs_review=unread)
    if unread and (why := seatreview.uncounted(client, pull)):
        walls = [replace(wall, cause=f'{wall.cause} ({why})') if wall.rule == REVIEW else wall for wall in walls]
    if breakglass:  # D172: the version (D220) and a new name's receipt are waived with the rest
        # D177: of the static checks the owner-DAG alone stays; layout and the opt-in evidence walls are waived
        return [*walls, *(wall for wall in static_walls(root, pull) if wall.rule == OWNER_DAG)]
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
    if unread and not any(
        one.context == REVIEW_CONTEXT and one.state == 'success' for one in status_list(client, head)
    ):
        walls = [wall for wall in walls if wall.rule != REVIEW]  # one cause, said once
        walls.append(Wall(
            REVIEW,
            f'#{pull.number} head {head[:12]} changes substantive {", ".join(record.review_paths)} and carries no '
            f'success {REVIEW_CONTEXT} status',
            f'have the review run at this head (it posts {REVIEW_CONTEXT}), then the forge merges it on its next tick',
        ))  # fmt: skip
    return walls


def breakglass_landing(root: Path, client: Client, pull: PullRequest) -> list[Wall]:
    """:func:`landing_walls` as break-glass asks it: no conflict, owner-DAG fault or security finding (D172, D177).

    A side head (one not its task's ``pr/<task>/integration``) is no longer refused here (D219's side-head refusal is
    waived by D177); the merge decision lands task heads only through its own PR flow.

    A head held only because the judge has not reviewed it ASKS THE JUDGE NOW (:func:`~dev_lab.dev.reviewturn.ask_now`):
    the merge decision calls a review last, once the tests stand, so a wave would else wait for the very tests it
    exists to go past (measured 2026-12-22, a frozen-file PR). The hold itself stays: unread code is not clean code.

    What the merged result itself answers is :func:`merged_walls`'s.
    """
    began = time.monotonic()
    walls = landing_walls(root, client, pull, breakglass=True)
    emit(f'[landing] #{pull.number} admission, review and owner-DAG: {time.monotonic() - began:.0f} s', flush=True)
    walls = merged_walls(root, pull.base, pull.head_sha, f'#{pull.number} head {pull.head_sha[:12]}', walls)
    if any(wall.rule == REVIEW for wall in walls):
        ask_now(client, pull.number, pull.head_sha)
    return walls


def merged_walls(root: Path, base: str, head: str, named: str, held: Sequence[Wall] = ()) -> list[Wall]:
    """*held* and why *head* (said as *named*) merged into ``origin/<base>`` may not land; cheapest question first.

    1. It merges, and every Python import of the result is bound (:func:`~dev_lab.dev.mergecompiles.unimportable`).
    2. No merge it adds dropped a test unnamed (:mod:`dev_lab.dev.mergeloss`, D269); an audit that could not read is
       said and holds nothing.
    3. The result compiles (:mod:`dev_lab.dev.mergecompiles`): the dearest, asked only when nothing else holds.

    The first two are asked whatever holds: each answer costs a new head, so one refusal names them all. Each says how
    long it took.
    """
    walls, began = list(held), time.monotonic()

    def took(question: str) -> None:
        nonlocal began
        now = time.monotonic()
        emit(f'[landing] {named} {question}: {now - began:.0f} s', flush=True)
        began = now

    if why := mergecompiles.unimportable(root, base, head):
        walls.append(Wall(mergecompiles.RULE_ID, f'{named} merged into {base}: {why}', mergecompiles.DOOR))
    took('merge and imports')
    lost, unread = landing_losses(root, f'refs/remotes/origin/{base}', head)
    walls += [Wall(LOST_TEST, f'{named}: {line}', LOST_DOOR) for line in lost]
    if unread:
        emit(f'[landing] {named} {LOST_TEST} (said, not held): {unread}', err=True)
    took('merges audited for lost tests')
    if not walls:
        if why := mergecompiles.problem(root, base, head):
            walls.append(Wall(mergecompiles.RULE_ID, f'{named} merged into {base}: {why}', mergecompiles.DOOR))
        took('merged result compiled, or its record found')
    return walls


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.forgelanding [<commit>] [--base <branch>]``: a landing's own questions, with no PR.

    A lane asks them before it hands its branch back: the owner-DAG, the merge and its imports, the lost tests, the
    compile, in that order and all in one answer. Exit 0 when nothing holds, 1 when something does.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forgelanding', description=main.__doc__)
    parser.add_argument('commit', nargs='?', default='HEAD', help='the committed head to land (HEAD)')
    parser.add_argument('--base', default='', help='the branch it lands on (the declared integration branch)')
    args = parser.parse_args(argv)
    root = Path.cwd()
    base = args.base or load_policy(root).integration
    dag = breakglassstatic.problems(root, base, args.commit).get(OWNER_DAG, ())
    held = [Wall(OWNER_DAG, f'{args.commit}: {"; ".join(dag)}', breakglassstatic.DOORS[OWNER_DAG])] if dag else []
    walls = merged_walls(root, base, args.commit, args.commit, held)
    for wall in walls:
        emit(wall.text(), err=True)
    if not walls:
        emit(f'{args.commit} may land on {base}: the review and the forge are asked at the landing')
    return 1 if walls else 0


# ORIGINAL: 2026-12-02, the one landing gate of the forge merge and break-glass
__provenance__ = ('original',)

if __name__ == '__main__':
    sys.exit(main())
