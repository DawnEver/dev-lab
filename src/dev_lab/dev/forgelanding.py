"""THE LANDING GATE: the one judgment both server-side merge doors ask before a PR head lands (user ruling 2026-12-02).

Landing is the forge's server-side merge alone -- the merge decision's (:func:`dev_lab.dev.forgemerge.judged`, the
serve tick and ``forge merge ready``) and break-glass's (``forge pr breakglass N [--queue]``,
:mod:`dev_lab.dev.forgebreakglass`); no local train. Both ask :func:`landing_walls`, so a condition is stated once:

* :data:`CLAIM_ONLY` -- the head changes some path against its base: a head holding only ``task start``'s empty claim
  commit has nothing to land, and landing it would close the PR under the seat still testing its feature commits.
  Asked first and alone, and never waived by break-glass.
* :data:`ADMISSION` -- the PR passes its admission (:func:`dev_lab.dev.forgeadmission.admitted`, read live from the
  forge, the record ``forge admission`` posts): no textual conflict with the target and the evidence its diff asks
  for in the body -- a manifest gated by its own ``merge_checks`` shows its evidence through those checks, never a
  body line it cannot produce. Admission's review clause is judged by :data:`REVIEW` below, never twice.
* never ``USER-FROZEN-FILES``: frozen receipts act at promotion to the trunk, never at landing on integration (user
  ruling D82, :func:`dev_lab.dev._frozen_forum.unreceipted` read by ``integrate promote``).
* ``OWNER-DAG`` and ``DECLARED-LAYOUT`` at break-glass -- the trial-merge tree passes both static checks
  (:func:`dev_lab.dev.forgegates.static_walls`, user ruling 2026-12-02); a normal landing meets them in the tests.
* :data:`HAND_EDITED` -- the head edits no IR version file (:mod:`dev_lab.dev.irlandingwall`, D220): only a landing
  writes it. Never waived by break-glass.
* :data:`PROPOSED` -- every new rule ID or CLI verb the head adds is declared by a ``Proposed: <NAME>`` trailer and
  named by a user ruling in its task's journal (:mod:`dev_lab.dev.proposedwall`). Never waived by break-glass.
* :data:`PRODUCER` -- the repo's ``tests`` role is bound to THE producer its forge accepts (:data:`ACCEPTED`, user
  ruling 2026-12-02, a standing principle): a gitea repo lands only on the HPC verification accounts' ``tests/<part>``
  verdicts, a GitHub repo only on GitHub CI's. Every required part standing PASS at the head is the merge decision's
  own reading (:func:`dev_lab.dev.forgemergewaits.status_waits`), which :func:`~dev_lab.dev.forgemerge.judged`
  asks beside this gate; a repo bound to any other producer is refused BY NAME, its door break-glass ``--queue``.
* :data:`REVIEW` -- an admission-substantive head (``[tool.dev_lab.ready] substantive``) carries a ``success``
  :data:`~dev_lab.dev.forgecontexts.REVIEW_CONTEXT` status.
* :data:`FIRST_REVIEW` -- no seat's first-review changes verdict stands (:mod:`dev_lab.dev.forgefirstreview`):
  with no verdict nothing is asked; a standing one is answered by that seat's approval or the integrator's override.

BREAK-GLASS (user waves, D395/D396) bypasses the producer binding and the reviews -- :data:`PRODUCER`,
:data:`REVIEW`, :data:`FIRST_REVIEW` and admission's body test-evidence clause are not asked, its opt-in
:func:`~dev_lab.dev.forgegates.breakglass_walls` is -- and NEVER admission's merge-conflict clause,
:data:`HAND_EDITED`, :data:`PROPOSED`, the owner-DAG and layout checks, or :data:`NEW_FAILURES` (user ruling D107):
the forge's own incremental verdicts, each required part's failing node ids at the head minus those at the merge
base, must name nothing new; an inherited red never blocks, and a verdict absent at either end refuses by name, as
does a failing command (``cargo test <manifest>``) whose record names no test or finding cell beneath it.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

from dev_lab.dev.forgeadmission import admitted
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, REVIEW_CONTEXT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgefirstreview import FIRST_REVIEW, first_review_walls
from dev_lab.dev.forgegates import Wall, breakglass_walls, merge_base, static_walls
from dev_lab.dev.forgestatus import part_reds, status_list
from dev_lab.dev.irlandingwall import HAND_EDITED, hand_edit_walls
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.partfacts import listed_failing
from dev_lab.dev.platformparts import UndeclaredPart, required_at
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
    'FIRST_REVIEW',
    'HAND_EDITED',
    'NEW_FAILURES',
    'PRODUCER',
    'PROPOSED',
    'REVIEW',
    'SIDE_HEAD',
    'breakglass_landing',
    'landing_walls',
    'new_failure_walls',
    'side_head_walls',
]

ADMISSION: Final = 'LANDING-NEEDS-ADMISSION'
CLAIM_ONLY: Final = 'CLAIM-ONLY-HEAD'
NEW_FAILURES: Final = 'BREAKGLASS-NO-NEW-FAILURES'
PRODUCER: Final = 'LANDING-NEEDS-HPC-VERDICTS'
REVIEW: Final = 'LANDING-NEEDS-REVIEW'
SIDE_HEAD: Final = 'ONE-BRANCH-PER-SESSION'
#: The ONE tests producer each forge's repos land on (user ruling 2026-12-02): gitea -> HPC verification, GitHub -> CI.
ACCEPTED: Final = {'gitea': HPC, 'github': CI}


def landing_walls(root: Path, client: Client, pull: PullRequest, *, breakglass: bool) -> list[Wall]:
    """Why *pull*'s head may not land under *root*'s declarations; empty when nothing refuses.

    *breakglass*: the door is a user wave, which waives the tests (the producer and the body's test evidence) and the
    review, never a merge conflict, an owner-DAG or a layout violation.
    """
    head, record = admitted(root, client, pull.number, at=pull.head_sha)  # an --at pull is judged at its sha
    if record.empty:  # never waived, not even by a wave: there is nothing to land, and landing closes the PR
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
    walls += hand_edit_walls(root, pull, head)  # D220: never waived -- the version is the landing's to write
    walls += proposed_walls(root, pull, head)  # never waived: a new name waits for the user's receipt
    if breakglass:
        walls += new_failure_walls(root, client, pull)
        return [*walls, *static_walls(root, pull), *breakglass_walls(root, client, pull)]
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
    return walls + first_review_walls(client, pull)


def new_failure_walls(root: Path, client: Client, pull: PullRequest) -> list[Wall]:
    """:data:`NEW_FAILURES` when a required part at *pull*'s head fails a node its merge base does not (D107).

    Both sets are the forge's own recorded ``tests/<part>`` verdicts (:func:`~dev_lab.dev.forgestatus.part_reds`);
    the base is the forge's merge base (:func:`~dev_lab.dev.forgegates.merge_base`). A part with no read verdict at
    either end is refused by name: no verdict is never read as no failure.
    """
    head = pull.head_sha
    try:
        required = sorted(f'{CONTEXT_PREFIX}{part}' for part in required_at(root, head))
        base = merge_base(client, pull)
        at_head = _reds(client, head)
        at_base = _reds(client, base) if base else {}
    except (UndeclaredPart, ForgeCallFailed, OSError, ValueError, subprocess.SubprocessError) as failed:
        return [Wall(
            NEW_FAILURES,
            f'#{pull.number} head {head[:12]}: its new failures against the base could not be read ({failed})',
            f'fetch the head (git fetch origin refs/pull/{pull.number}/head) and rerun; the forge must answer',
        )]  # fmt: skip
    absent = [
        f'{part} at {side} {sha[:12] or "(no merge base named)"}: {why}'
        for side, sha, read in (('head', head, at_head), ('base', base, at_base))
        for part in required
        if not isinstance(why := read.get(part, 'no verdict posted'), frozenset)
    ]
    if absent:
        return [Wall(
            NEW_FAILURES,
            f'#{pull.number}: no read verdict for {"; ".join(absent)} -- new failures cannot be told from inherited',
            'let the tests producer post it, or python -m dev_lab.dev.forge request full --sha <the sha named> '
            '(VERDICTS-FROM-THE-FORGE)',
        )]  # fmt: skip
    new: list[str] = []
    for part in required:
        found, inherited = _part_delta(
            part, cast('frozenset[str]', at_head[part]), cast('frozenset[str]', at_base[part])
        )
        new += found
        for line in inherited:
            emit(f'[landing] #{pull.number} {line}')
    if not new:
        return []
    return [Wall(
        NEW_FAILURES,
        f'#{pull.number} head {head[:12]} fails {len(new)} test(s) or command(s) its base {base[:12]} passes: '
        f'{", ".join(sorted(new))}',
        f'fix those tests and push, so the forge posts a verdict naming none; python -m dev_lab.dev.forge status show '
        f'{head} --against {base} lists each NEW and inherited red',
    )]  # fmt: skip


def _reds(client: Client, sha: str) -> dict[str, frozenset[str] | str]:
    """:func:`~dev_lab.dev.forgestatus.part_reds` of *sha*, an unreadable red record read off its description.

    The ids the description lists (:func:`~dev_lab.dev.partfacts.listed_failing`) stand in, when that list is whole.
    """
    reds = part_reds(client, sha)
    for status in status_list(client, sha):
        if isinstance(why := reds.get(status.context), str) and status.state in {'failure', 'error'}:
            listed = listed_failing(status.description)
            reds[status.context] = listed if isinstance(listed, frozenset) else f'{why}, and {listed}'
    return reds


def _part_delta(part: str, head: frozenset[str], base: frozenset[str]) -> tuple[list[str], list[str]]:
    """``(new, inherited)`` lines of one part: what *head* fails that *base* does not, and what it inherits blind.

    A test or finding is judged by its own id. A failing command with no cell beneath it at the head (the producer
    records no node ids, until #2032) is inherited when the base fails that command too (D108), else new; a head
    cell whose command the base fails with no cell beneath it (the producer was upgraded) is inherited likewise.
    """
    base_bare = set(_bare_commands(base))
    base_commands = {one for one in base if _is_command(one)} | {
        one.partition('::')[0] for one in base if _is_command(one.partition('::')[0])
    }
    new: list[str] = []
    inherited: list[str] = []
    for command in sorted(_bare_commands(head)):
        if command in base_commands:
            inherited.append(
                f'{part}: {command} inherited (command-only; per-node diff unavailable until the producer records '
                f'node ids)'
            )
        else:
            new.append(f'{part}: {command}')
    for node in sorted(_leaves(head) - base):
        if (command := node.partition('::')[0]) in base_bare:
            inherited.append(f'{part}: {node} inherited (the base fails {command} with no node list)')
        else:
            new.append(f'{part}: {node}')
    return new, inherited


def _is_command(node: str) -> bool:
    """A failing cell recorded under a COMMAND (``cargo test rust/Cargo.toml``), not a test or finding id."""
    return ' ' in node and '::' not in node


def _bare_commands(nodes: frozenset[str]) -> list[str]:
    """The failing commands in *nodes* whose record names no child cell (``<command>::...``) beneath them."""
    return [one for one in nodes if _is_command(one) and not any(n.startswith(f'{one}::') for n in nodes)]


def _leaves(nodes: frozenset[str]) -> frozenset[str]:
    """*nodes* without their parent commands: each failing test or finding is judged by its own id."""
    return frozenset(one for one in nodes if not _is_command(one))


def breakglass_landing(root: Path, client: Client, pull: PullRequest) -> list[Wall]:
    """:func:`landing_walls` as break-glass asks it: no conflict, DAG or layout fault; no tests, no review.

    In a repo declaring ``pr_heads = "integration"`` (D558) a head other than its task's integration branch is
    refused first, always (user ruling D219): a side head is never what break-glass lands.
    """
    return [*side_head_walls(root, pull), *landing_walls(root, client, pull, breakglass=True)]


def side_head_walls(root: Path, pull: PullRequest) -> list[Wall]:
    """:data:`SIDE_HEAD` when *root* declares ``pr_heads = "integration"`` and *pull* heads no task integration."""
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
