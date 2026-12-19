"""The gates a PR head meets before ``forge pr ready`` and ``forge pr breakglass`` (v1 #442, D320, D322, D323, D335).

Each refusal is a :class:`Wall`: its rule, its cause and its door, printed with its ``details:`` section of
``docs-src/dev/refusals.md`` and recorded through :func:`dev_lab.dev.walls.refused_text` by the door that refused.

THE READY GATES, each turned on by a repo in ``[tool.dev_lab.ready]`` (the table D299's ``approval_at_head`` lives
in, :mod:`dev_lab.dev._ready_approval`); an undeclared repo is never asked:

* ``one_pr_per_task = true`` -- ``ONE-PR-PER-TASK`` (D322): the task is the issue the PR body references
  (``Refs #N``, or a closing verb, :data:`dev_lab.dev.issueref.REF_VERBS`); a ready is refused while another open PR
  references the same issue. A body referencing none names no task and is not judged here.
* ``evidence_at_head = true`` -- ``EVIDENCE-AT-HEAD`` (D320): a ready is refused unless the head carries a
  ``success`` commit status under :data:`~dev_lab.dev.forgecontexts.EVIDENCE_PREFIX` -- the author's own run,
  posted on the head sha.
* ``reviewer_at_head = true`` -- ``D323-REVIEWER``, CONTRACTS TIER ONLY (D335 (2)): a head changing a path the
  repo declares guarded (:func:`dev_lab.dev.forgereview_independent.guarded`: a frozen path, a declared IR schema,
  a contracts tree -- derived from the declarations, never listed here) is refused unless a forge review APPROVED
  that exact head (the review's ``commit_id``). The merge decision reads the same gate
  (:func:`dev_lab.dev.forgemerge.judged`), so a ready PR whose head moved past its review waits.

THE BREAK-GLASS GATE, OPT-IN (``breakglass_evidence = true``, ``BREAK-GLASS-NEEDS-EVIDENCE``): break-glass is the
door that bypasses tests (user ruling 2026-11-30), so by default it asks for nothing. A repo that declares the key
refuses ``forge pr breakglass N`` unless the head carries a ``success`` verdict -- an evidence status or a test part
(``tests/<part>``; the review is no verdict) -- and, when it changes a guarded path, a forge review approving it.

ADMISSION (v1 ruling D394, :func:`admission`): what a PR needs, computed from its diff rather than decided by each
seat. Evidence is the forge's verdict (VERDICTS-FROM-THE-FORGE, :func:`parts_gap`): the ``tests/<part>`` statuses at
the exact head standing PASS -- full, or incremental on a standing base (:func:`dev_lab.dev.increment.stands`) -- or
DECIDED FAIL, every required part posted and settled with no other problem (user rulings D166, D167: integrate/main only
needs its tests run, red or green; promote to main still demands PASS); it is the verdict and the cargo evidence
alike, so a box that cannot build natively is never asked for a line it cannot produce. A body ``VERDICT`` line (the
targeted verify's stamp, :data:`dev_lab.dev.logref.MARKER`, plus a cargo test or clippy summary line when the diff
touches Rust) is optional corroboration, never required; a missing part is named with its head, its producer (the
``tests`` role) and its door. A review is required only where the diff touches a path matching
``[tool.dev_lab.ready] substantive`` (globs the repo declares; dev-lab hard-codes none).
Behind never blocks; only a textual conflict with the target sends a PR back.
``EVIDENCE-AT-HEAD`` accepts that evidence beside an ``evidence/*`` status, and a repo declaring ``substantive``
has ``D323-REVIEWER`` fire on those globs instead of the derived guarded set. ``forge admission`` posts the record.

The changed paths and the reviews are read from the forge (``pulls/N/files``, ``pulls/N/reviews``), never the
checkout, so both doors work from any checkout of the repo.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, cast

from lab_commons.outcomes import Conclusion

from dev_lab.dev import breakglassstatic
from dev_lab.dev._review_waiver import waived
from dev_lab.dev.disclosure import details_for
from dev_lab.dev.family import declared_table
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, EVIDENCE_PREFIX, NOT_PARTS
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import pages, pr_list
from dev_lab.dev.forgereview_independent import guarded
from dev_lab.dev.forgestatus import known_reds, status_list
from dev_lab.dev.increment import Verdict, stands
from dev_lab.dev.issueref import REF_VERBS
from dev_lab.dev.lockcheck import FRESHENED
from dev_lab.dev.logref import MARKER
from dev_lab.dev.partdoor import WAIT_DOOR, by_ci, tests_kind, tests_producer, verdict_door
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.relock import TITLE as RELOCK_TITLE

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'ADMISSIBLE',
    'BREAKGLASS',
    'CONFLICT',
    'EVIDENCE',
    'NEEDS_EVIDENCE',
    'NEEDS_REVIEW',
    'ONE_PR',
    'REVIEWER',
    'Admission',
    'Wall',
    'admission',
    'breakglass_walls',
    'changed_paths',
    'counts_as_verdict',
    'declares',
    'merge_walls',
    'ready_walls',
    'reviewed_at',
    'rolling_relock',
    'static_walls',
    'substantive',
]

ONE_PR: Final = 'ONE-PR-PER-TASK'
EVIDENCE: Final = 'EVIDENCE-AT-HEAD'
REVIEWER: Final = 'D323-REVIEWER'
BREAKGLASS: Final = 'BREAK-GLASS-NEEDS-EVIDENCE'

#: ``[tool.dev_lab.<TABLE>]`` holds the keys turning each ready gate on.
TABLE: Final = 'ready'
_KEYS: Final = {
    ONE_PR: 'one_pr_per_task',
    EVIDENCE: 'evidence_at_head',
    REVIEWER: 'reviewer_at_head',
    BREAKGLASS: 'breakglass_evidence',
}

_TASK_REF: Final = re.compile(rf'\b(?:{"|".join(REF_VERBS)})\s+#(\d+)\b', re.IGNORECASE)
_APPROVED: Final = 'APPROVED'

#: The four admission verdicts, in the order one shadows the next: a conflict first, then evidence, then review.
ADMISSIBLE: Final = 'admissible'
NEEDS_REVIEW: Final = 'needs-review'
NEEDS_EVIDENCE: Final = 'needs-evidence'
CONFLICT: Final = 'conflict'
_SUBSTANTIVE: Final = 'substantive'
#: A passing verify stamp: ``VERDICT result=PASS tree=... selector=...`` (:func:`dev_lab.dev.logref.stamp_line`).
_VERDICT_LINE: Final = re.compile(
    '^' + re.escape(MARKER) + r'result=pass\b.*\btree=\S+.*\bselector=', re.IGNORECASE | re.MULTILINE
)
#: A cargo summary: libtest's ``test result: ok.`` or a clippy run that finished.
_CARGO_LINE: Final = re.compile(
    r'^.*(?:test result: ok\.|clippy.*Finished|Finished.*clippy).*$', re.IGNORECASE | re.MULTILINE
)
#: A verify stamp of any result, its selector captured: a failing one is present, never missing.
_ANY_VERDICT: Final = re.compile(
    '^' + re.escape(MARKER) + r'result=\S+.*\bselector=(.*)$', re.IGNORECASE | re.MULTILINE
)
_NO_VERDICT: Final = 'missing a VERDICT line (the targeted verify output) in the PR body'
_FAILING_VERDICT: Final = (
    'a VERDICT line is present and failing (selector={selector}): fix and re-measure it with '
    'python -m dev_lab.dev.verify -- <paths>, then replace the line; or take the break-glass door '
    '(python -m dev_lab.dev.forge pr breakglass)'
)
#: A failing id the verify output names (``failed: <id> -- its output: ...``): what is judged against the base (D141).
_FAILED_ID: Final = re.compile(r'^\s*failed:\s*(?P<id>\S+)', re.MULTILINE)
_NEW_AND_INHERITED: Final = (
    'a VERDICT line is present and failing (selector={selector}) with failures NEW to this tree: {new}{inherited} -- '
    'fix and re-measure them with python -m dev_lab.dev.verify -- <paths>, then replace the line; or take the '
    'break-glass door (python -m dev_lab.dev.forge pr breakglass)'
)
_NO_CARGO: Final = 'missing a cargo test or clippy summary line in the PR body (the diff touches Rust)'


def _verdict_gap(body: str, inherited: Callable[[], frozenset[str]] | None = None) -> list[str]:
    """Nothing for a passing VERDICT line; else a failing line's selector and doors, or that none is present.

    Judged against the base (user ruling D141): with *inherited* (the ids failing on the base tree, the merge base
    with the integration branch), a failing line whose every named ``failed:`` id fails on the base too is no new
    failure and admits; otherwise the refusal lists the NEW failures apart from the inherited ones.
    """
    if _VERDICT_LINE.search(body):
        return []
    failing = _ANY_VERDICT.search(body)
    if not failing:
        return [_NO_VERDICT]
    selector = failing.group(1).strip()
    named = frozenset(found.group('id') for found in _FAILED_ID.finditer(body))
    if inherited is None or not named:
        return [_FAILING_VERDICT.format(selector=selector)]
    base = inherited()
    new, old = sorted(named - base), sorted(named & base)
    if not new:
        return []
    said = f'; inherited from the base (red there too, not blocking): {", ".join(old)}' if old else ''
    return [_NEW_AND_INHERITED.format(selector=selector, new=', '.join(new), inherited=said)]


def base_reds(client: Client, pull: PullRequest) -> frozenset[str]:
    """Every id failing on PR *pull*'s base tree -- its merge base with the target -- read from that commit's parts.

    Gitea names the merge base on the pull (``merge_base``), GitHub through its compare. Nothing is read when the forge
    does not answer: every failure then reads NEW, never a false inherited.
    """
    try:
        raw = cast('dict[str, object]', client.call('GET', f'{client.repo}/pulls/{pull.number}'))
        base = str(raw.get('merge_base') or '')
        if not base:
            compare = f'{client.repo}/compare/{pull.base}...{pull.head_sha}'
            compared = cast('dict[str, object]', client.call('GET', compare))
            base = str(cast('dict[str, object]', compared.get('merge_base_commit') or {}).get('sha') or '')
        reds = known_reds(client, base) if base else {}
    except ForgeCallFailed, OSError, ValueError, KeyError, TypeError:
        return frozenset()
    return frozenset(node for nodes in reds.values() for node in nodes)


def parts_gap(
    root: Path,
    client: Client,
    pull: PullRequest,
    *,
    judge: Callable[[str], Verdict] | None = None,
    producer: Callable[[], str] | None = None,
    ci: Callable[[str], bool] | None = None,
) -> str:
    """``''`` when the forge's ``tests/<part>`` statuses at *pull*'s exact head stand as its verdict; else why not.

    They stand when :func:`dev_lab.dev.increment.stands` (*judge*) says PASS -- every required part full, or
    incremental on a standing base (D141) -- or a DECIDED FAIL: a FAIL with no problem, every required part posted
    and settled (user rulings D166, D167: integrate/main lands once its tests ran, red or green; only promote to main,
    :func:`dev_lab.dev.integrate.promote`, demands PASS). Otherwise the gap names the missing parts at the head, who
    produces them (*producer*: the ``tests`` role binding) and the door (:func:`dev_lab.dev.partdoor.verdict_door`: a
    part forge Actions -- *ci*, by context -- ran and left unsettled is re-run by ``forge request full --pr <N>``).
    """
    head = pull.head_sha
    try:
        verdict = judge(head) if judge else stands(root, client, head)
        if verdict.result is Conclusion.PASS or (verdict.result is Conclusion.FAIL and not verdict.problems):
            return ''  # PASS, or a decided FAIL (D166)
        problems, why = verdict.problems, '; '.join(verdict.problems) or verdict.result.name
    except subprocess.CalledProcessError as failed:  # this checkout's git read (HeadAbsent), never the forge's verdict
        return f'head {head[:12]} is unreadable in this checkout: {failed}'
    except (ForgeCallFailed, ValueError, OSError, subprocess.SubprocessError) as failed:
        problems, why = (), f'the verdict is unreadable ({failed})'
    ci = ci or by_ci(root, head, tests_kind(root))
    door = verdict_door(problems, ci, head, pull.number) if problems else WAIT_DOOR
    return (
        f'VERDICTS-FROM-THE-FORGE: the tests/<part> verdict at head {head[:12]} does not stand: {why}; produced by '
        f'{(producer or (lambda: tests_producer(root)))()} -- door: {door}'
    )


@dataclass(frozen=True)
class Admission:
    """What one PR head needs before it may merge, from its diff, its body and its conflict flag (D394)."""

    review_paths: tuple[str, ...]
    reviewed: bool
    evidence_missing: tuple[str, ...]
    conflict: bool
    #: What git's own merge of the exact shas said when the forge flagged a conflict: its files, or a stale flag.
    conflict_note: str = ''
    #: The head changes no path against its base: only claim commits (``task start``'s empty one) or a net-empty diff.
    empty: bool = False

    @property
    def conflict_line(self) -> str:
        """The conflict as said: the files git found conflicted when it checked, else the forge's bare flag."""
        return self.conflict_note or 'a textual merge conflict with the target: sync it'

    @property
    def review_required(self) -> bool:
        """Whether the diff touches a declared substantive path."""
        return bool(self.review_paths)

    @property
    def evidence_present(self) -> bool:
        """Whether the body carries every evidence line the diff asks for."""
        return not self.evidence_missing

    @property
    def verdict(self) -> str:
        """One of :data:`CONFLICT`, :data:`NEEDS_EVIDENCE`, :data:`NEEDS_REVIEW`, :data:`ADMISSIBLE`."""
        if self.conflict:
            return CONFLICT
        if self.evidence_missing:
            return NEEDS_EVIDENCE
        return NEEDS_REVIEW if self.review_required and not self.reviewed else ADMISSIBLE

    def describe(self) -> str:
        """One line naming exactly what is missing, or that nothing is."""
        missing = [self.conflict_line] if self.conflict else []
        missing += list(self.evidence_missing)
        if self.review_required and not self.reviewed:
            missing.append(f'a review approving this head (substantive: {", ".join(self.review_paths)})')
        stale = f' ({self.conflict_note})' if self.conflict_note and not self.conflict else ''
        return f'{self.verdict}: ' + ('; '.join(missing) if missing else 'nothing missing') + stale


def _rust(path: str) -> bool:
    return path.endswith('.rs') or PurePosixPath(path).name in {'Cargo.toml', 'Cargo.lock'}


def admission(
    paths: Sequence[str],
    body: str,
    *,
    conflict: bool,
    substantive: Sequence[str],
    reviewed: bool = False,
    conflict_note: str = '',
    inherited: Callable[[], frozenset[str]] | None = None,
    parts: Callable[[], str] | None = None,
    relock: bool = False,
) -> Admission:
    """The :class:`Admission` of a head changing *paths* with PR *body*; *reviewed*: approved at this head.

    *inherited* reads the ids failing on the base tree (:func:`base_reds`): a failure there too blocks nothing.
    *parts* reads the forge's ``tests/<part>`` verdict of the head (:func:`parts_gap`): ``''`` when it stands, which
    IS the verdict and the cargo evidence (VERDICTS-FROM-THE-FORGE); the body's lines are then only corroboration,
    and a head they do not cover needs only the parts -- its gap names the missing part, its producer and its door.
    *relock* (:func:`rolling_relock`): a head changing only the pinned inputs (:data:`~dev_lab.dev.lockcheck.FRESHENED`)
    is evidenced by its producer's frozen resolution itself, so it needs no verdict: integration's full parts judge
    the lock before the trunk moves (TRUNK-MOVES-BY-FAST-FORWARD), and a relock waiting on parts never lands (D79).
    """
    review = tuple(p for p in paths if any(PurePosixPath(p).full_match(glob) for glob in substantive))
    missing = _verdict_gap(body, inherited)
    if any(_rust(p) for p in paths) and not _CARGO_LINE.search(body):
        missing.append(_NO_CARGO)
    if relock and paths and set(paths) <= set(FRESHENED):
        missing = []
    if missing and parts is not None:
        missing = [gap] if (gap := parts()) else []
    return Admission(review, reviewed, tuple(missing), conflict, conflict_note, empty=not paths)


def rolling_relock(pull: PullRequest) -> bool:
    """Whether *pull* is the one rolling relock its producer opened (:mod:`dev_lab.dev.relock`'s branch and title)."""
    return pull.head == RELOCK_BRANCH and pull.title == RELOCK_TITLE


def _table(root: Path) -> dict[str, object]:
    path = root / 'pyproject.toml'
    if not path.is_file():
        return {}
    return declared_table(tomllib.loads(path.read_text(encoding='utf-8')), TABLE) or {}


def substantive(root: Path) -> tuple[str, ...]:
    """``[tool.dev_lab.ready] substantive``: the globs whose change needs a review; empty when undeclared.

    Raises:
        ValueError: the key holds anything but a list of strings.

    """
    value = _table(root).get(_SUBSTANTIVE, [])
    globs = (
        tuple(one for one in cast('list[object]', value) if isinstance(one, str)) if isinstance(value, list) else None
    )
    if globs is not None and len(globs) == len(cast('list[object]', value)):
        return globs
    msg = f'[tool.dev_lab.{TABLE}] {_SUBSTANTIVE} = {value!r}: declare a list of path globs'
    raise ValueError(msg)


@dataclass(frozen=True)
class Wall:
    """One refusal: the *rule* it is, its *cause* and its *door* (what to run or do instead)."""

    rule: str
    cause: str
    door: str

    def __str__(self) -> str:
        """One line: rule, cause and door (what a ``NotReady`` and the merge decision say)."""
        return f'{self.rule}: {self.cause} -- door: {self.door}'

    def text(self) -> str:
        """The refusal as shown and recorded: cause, door, and the ``details:`` section."""
        return f'{self.rule}: {self.cause}\n{self.door}\n{details_for(self.rule)}'


def declares(root: Path, rule: str) -> bool:
    """Whether *root*'s ``pyproject.toml`` turns ready gate *rule* on; a missing file declares nothing.

    Raises:
        ValueError: the key holds anything but a boolean (a planted ``"yes"`` is refused, never read as true).

    """
    value = _table(root).get(_KEYS[rule], False)
    if value is True or value is False:
        return value
    msg = f'[tool.dev_lab.{TABLE}] {_KEYS[rule]} = {value!r}: declare true or false'
    raise ValueError(msg)


def _tasks(body: str) -> frozenset[int]:
    return frozenset(int(found) for found in _TASK_REF.findall(body))


def changed_paths(client: Client, number: int) -> tuple[str, ...]:
    """The paths PR *number* changes, as the forge lists them (every page)."""
    return tuple(one['filename'] for one in pages(client, f'{client.repo}/pulls/{number}/files', {}))


def reviewed_at(client: Client, pull: PullRequest) -> bool:
    """Whether a forge review APPROVED *pull*'s current head (its ``commit_id``); one at an older head counts not."""
    listed = pages(client, f'{client.repo}/pulls/{pull.number}/reviews', {})
    return any(one.get('state') == _APPROVED and one.get('commit_id') == pull.head_sha for one in listed)


def _one_pr(client: Client, pull: PullRequest) -> list[Wall]:
    if not (mine := _tasks(pull.body)):
        return []
    walls: list[Wall] = []
    for other in pr_list(client):
        if other.number != pull.number and (shared := sorted(mine & _tasks(other.body))):
            task = ', '.join(f'#{n}' for n in shared)
            walls.append(Wall(
                ONE_PR,
                f'{task} already has PR #{other.number} open ({other.head}); one PR per task (D322)',
                f'push this work to {other.head}, the branch of #{other.number}, and close #{pull.number}',
            ))  # fmt: skip
    return walls


def _evidence(root: Path, client: Client, pull: PullRequest) -> list[Wall]:
    statuses = status_list(client, pull.head_sha)
    if any(one.context.startswith(EVIDENCE_PREFIX) and one.state == 'success' for one in statuses):
        return []
    inherited = lambda: base_reds(client, pull)  # noqa: E731 -- read only for a red
    parts = lambda: parts_gap(root, client, pull)  # noqa: E731 -- the forge's verdict
    paths = changed_paths(client, pull.number)
    found = admission(
        paths, pull.body, conflict=False, substantive=(), inherited=inherited, parts=parts, relock=rolling_relock(pull)
    )
    if found.evidence_present:
        return []  # the forge's tests/<part> at the head, or the body's lines as corroboration (D394)
    held = [f'{one.context}={one.state}' for one in statuses if one.context.startswith(EVIDENCE_PREFIX)]
    seen = f' (it carries {", ".join(held)})' if held else ''
    return [Wall(
        EVIDENCE,
        f'head {pull.head_sha[:12]} carries no success {EVIDENCE_PREFIX}* status{seen}: '
        f'{"; ".join(found.evidence_missing)} (D320)',
        f'wait for the producer of the missing tests/<part>, or python -m dev_lab.dev.forge request full, then rerun '
        f'python -m dev_lab.dev.forge pr ready {pull.number}',
    )]  # fmt: skip


def _reviewer(root: Path, client: Client, pull: PullRequest, rule: str) -> list[Wall]:
    paths = changed_paths(client, pull.number)
    globs = substantive(root)
    touched = admission(paths, '', conflict=False, substantive=globs).review_paths if globs else guarded(root, paths)
    if not touched or reviewed_at(client, pull):
        return []
    return [Wall(
        rule,
        f'head {pull.head_sha[:12]} changes contracts-tier {", ".join(touched)} and no forge review approved it at '
        'this head (D323)',
        f'request a review from the contracts reviewer; it approves #{pull.number} on the forge at '
        f'{pull.head_sha[:12]}, then rerun',
    )]  # fmt: skip


def ready_walls(root: Path, client: Client, pull: PullRequest) -> list[Wall]:
    """Why *pull* may not be marked ready under the gates *root* declares; empty when none refuses."""
    walls: list[Wall] = []
    if declares(root, ONE_PR):
        walls += _one_pr(client, pull)
    if declares(root, EVIDENCE):
        walls += _evidence(root, client, pull)
    walls += merge_walls(root, client, pull)
    return walls


def merge_walls(root: Path, client: Client, pull: PullRequest) -> list[Wall]:
    """Why *pull*'s head may not merge under D323, when *root* declares it: a contracts-tier head with no review."""
    return _reviewer(root, client, pull, REVIEWER) if declares(root, REVIEWER) else []


def counts_as_verdict(status: CommitStatus) -> bool:
    """Whether *status* is a success verdict break-glass reads: an evidence record or a ``tests/<part>``."""
    context = status.context
    judged = context.startswith(EVIDENCE_PREFIX) or (context.startswith(CONTEXT_PREFIX) and context not in NOT_PARTS)
    return judged and status.state == 'success'


def _verdict(client: Client, pull: PullRequest) -> list[Wall]:
    """No wall when a success verdict stands at the head itself.

    A caught-up head stands only on a verdict carried onto it: a queued catch-up posts its old head's verdict on the
    new head when :func:`dev_lab.dev.forgecarry.equivalent` judges it carries
    (:func:`dev_lab.dev.forgebreakglass.carry_catch_up`).
    """
    if any(counts_as_verdict(one) for one in status_list(client, pull.head_sha)):
        return []
    return [Wall(
        BREAKGLASS,
        f'head {pull.head_sha[:12]} carries no success verdict ({EVIDENCE_PREFIX}* or a {CONTEXT_PREFIX}<part>): '
        'break-glass skips the merge flow, never the evidence',
        f'post the evidence on this head (verify --post) or let a part pass at it, then rerun python -m '
        f'dev_lab.dev.forge pr breakglass {pull.number} --reason "..."',
    )]  # fmt: skip


def static_walls(root: Path, pull: PullRequest) -> list[Wall]:
    """OWNER-DAG and DECLARED-LAYOUT of *pull*'s head merged into its base (ruling 2026-12-02); empty when clean."""
    found = breakglassstatic.problems(root, pull.base, pull.head_sha)
    return [
        Wall(rule, f'#{pull.number} head {pull.head_sha[:12]} into {pull.base}: {"; ".join(lines)}',
             breakglassstatic.DOORS[rule])
        for rule, lines in found.items()
    ]  # fmt: skip


def breakglass_walls(root: Path, client: Client, pull: PullRequest) -> Sequence[Wall]:
    """Why *pull* may not merge by break-glass, when *root* opts in: no verdict, or no contracts review.

    The review is waived for a landing of tests and formatter output alone
    (:data:`~dev_lab.dev._review_waiver.RULE`, user ruling D219). Admission is the landing gate's, asked of
    break-glass too
    (:func:`dev_lab.dev.forgelanding.landing_walls`).
    """
    if not declares(root, BREAKGLASS):
        return []  # break-glass bypasses tests unless the repo opts in (user ruling 2026-11-30)
    return [*_verdict(client, pull), *[w for w in _reviewer(root, client, pull, BREAKGLASS) if not waived(root, pull)]]


# ORIGINAL: 2026-11-30, the ready and break-glass gates (v1 #442: D320, D322, D323)
__provenance__ = ('original',)
