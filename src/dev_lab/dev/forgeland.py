"""``forge land N [N...] [--batch] [--wave] [--dry-run]``: land PRs, each gated, checked, merged, re-checked.

PROPOSED (D267, D384): the ``forge land`` noun is new vocabulary awaiting the user's review. It is the integrator's
landing pass made a production verb (PRODUCTION-ENTRY-POINT), composing the existing doors -- it judges nothing twice.
For each PR, in order, the FIRST gate that holds it says its outcome:

* already merged -> ``LANDED <sha>`` (a rerun resumes: nothing is merged twice); closed unmerged, a draft, or held
  (:func:`dev_lab.dev.forgehold.is_held`) -> ``SKIPPED``;
* FIRST REVIEW -- the latest verdict line (``FIRST-REVIEW: <verdict>`` or ``LAND``) says :data:`LAND_WORD`, a line
  naming a head sha resolved to the OPEN PR with that head whichever PR or ``--board`` thread it sits on
  (:mod:`dev_lab.dev.forgelandverdict`, each misdirection said in one line); with no such line, a
  seat's first-review approval at the head (:func:`dev_lab.dev.forgefirstreview.approvals`);
* CONFLICT -- the merge integration would make (:func:`dev_lab.dev.prcatchup.catch_up`, its push withheld: the very
  merge break-glass ``--queue`` makes, lock files taken whole) has a real code conflict;
* DECLARED SKIP RULES -- a line the PR's diff adds matches a consumer's ``[[tool.dev_lab.land.skip]]`` row
  (``rule``, ``added`` regex, optional ``paths`` globs, ``door``): a mechanized review lens, e.g. a new
  ``#[pyfunction]`` or an invented inventory status;
* THE LANDING GATE -- :func:`dev_lab.dev.forgelanding.landing_walls` as the merge door asks it (break-glass's
  reading with ``--wave``): admission (never USER-FROZEN-FILES: promotion judges it, D82), and with no wave the
  tests and reviews too;
* PRE-MERGE CHECK -- the static judges (:mod:`dev_lab.dev._forgeland_checks`) on that merge's tree, judged by the
  findings it ADDS to the integration tip's (user ruling D13): a red the tip already carries is said as carried and
  skips nothing;
* MERGE -- inside the open break-glass wave with ``--wave`` (:func:`dev_lab.dev.forgebreakglass.merge_main`
  ``--queue``: the stale head caught up first), else the forge's merge decision
  (:func:`dev_lab.dev.forgemergeready.ready`); refused -> ``REFUSED``;
* POST-MERGE CHECK -- the same judges on integration's new tip, judged by the same rule against the tip it merged
  onto (:func:`~dev_lab.dev._forgeland_checks.landing_reds`): a carried red is said and the pass goes on; a red the
  landing ADDED stops the pass (exit 3): every later PR is ``SKIPPED`` naming the landing that broke integration.

BOUNDED: each PR has ``--deadline-s`` seconds (:data:`DEADLINE_S`); every check runs within what is left, and a PR
past it is ``REFUSED`` naming the phase. RESUMABLE: every outcome is appended as it is decided to
``<output>/<yy>/<mm>/<dd>/land/land-<stamp>.jsonl`` (:func:`dev_lab.dev.datedlog.output_dir`), and a green pre-merge
check recorded there today for the same head and integration tip is reused, not rerun. ``--dry-run`` merges nothing:
a PR every gate and check clears is ``WOULD-LAND``. Exit 0 no PR refused, 2 one was (or the declaration is
malformed), 3 a landing broke integration.

``--batch`` checks the PRs as ONE group. Every PR passes the same gates up to the check; the ones they clear are folded,
in order, into ONE combined commit on the integration tip by git plumbing alone (:func:`dev_lab.dev.prcatchup.fold`:
``git merge-tree --write-tree``, then ``git commit-tree`` -- no porcelain merge, so no hook refuses it in a detached
check tree). A PR whose fold conflicts with the batch so far is ``SKIPPED`` naming the paths, and the batch goes on
without it. The combined tree is checked ONCE (each check of a combined tree has ``--deadline-s``):

* GREEN -- every PR is merged through the merge door, in order, each recorded as it lands, and integration's tip is
  judged ONCE after the last, by what the batch adds to the tip it was folded on (an added red: ``BROKE`` naming
  the batch, exit 3);
* RED -- the batch is BISECTED: each half is folded on what is already proven green and checked again, a green half
  joins it, a red one is halved again, down to the single PR whose addition turns a green group red. That PR is
  ``SKIPPED`` with the failing check and the group it was checked with -- no PR is blamed without a red check that
  differs from a green one by it alone -- and the proven-green rest lands as above.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import prcatchup
from dev_lab.dev._forgeland_checks import Checked, DeadlineSpent, landing_reds, reds_added, run_checks, rust_touched
from dev_lab.dev.datedlog import output_dir
from dev_lab.dev.family import declared_in
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgebreakglass import merge_main
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgefirstreview import approvals
from dev_lab.dev.forgehold import HELD, is_held
from dev_lab.dev.forgelanding import breakglass_landing, landing_walls
from dev_lab.dev.forgelandverdict import LAND_WORD, sources
from dev_lab.dev.forgemergeready import NotMerged, ready
from dev_lab.dev.prcatchup import CatchUp, CatchUpError, fold
from dev_lab.dev.privatemarkers import added_lines
from dev_lab.dev.trialmerge import rev, touched

if TYPE_CHECKING:
    from dev_lab.dev.forgegates import Wall
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'DEADLINE_S',
    'LAND_WORD',
    'LOG_KIND',
    'TABLE',
    'Doors',
    'Outcome',
    'SkipRule',
    'land',
    'main',
    'real_doors',
    'skip_rules',
]

#: The whole time one PR may take, in seconds: its gates, its checks before and after, its merge.
DEADLINE_S: Final = 3600.0
#: The dated output kind the pass records under.
LOG_KIND: Final = 'land'
#: The consumer table declaring the skip rules: ``[[tool.dev_lab.land.skip]]``.
TABLE: Final = 'land'
_REASON: Final = 'forge land: first review "land", pre-merge checks green'
_RERUN: Final = 'python -m dev_lab.dev.forge land'
_GIT_EXE: Final = shutil.which('git') or 'git'
#: The bound of the one local diff read per PR, in seconds.
_DIFF_S: Final = 120

LANDED: Final = 'LANDED'
SKIPPED: Final = 'SKIPPED'
REFUSED: Final = 'REFUSED'
WOULD_LAND: Final = 'WOULD-LAND'


@dataclass(frozen=True)
class SkipRule:
    """One declared skip: a line the diff ADDS matching *added* in a path matching *paths* holds the PR at *rule*."""

    rule: str
    added: re.Pattern[str]
    paths: tuple[str, ...]
    door: str

    def finding(self, diff: str) -> str:
        """The first added line of *diff* this rule holds, as ``path:line adds `text```; empty when none."""
        for path, line, text in added_lines(diff):
            name = PurePosixPath(path).name
            if any(fnmatch.fnmatchcase(path, one) or fnmatch.fnmatchcase(name, one) for one in self.paths) and (
                self.added.search(text)
            ):
                return f'{path}:{line} adds `{text.strip()[:80]}`'
        return ''


def skip_rules(root: Path) -> tuple[SkipRule, ...]:
    """*root*'s ``[[tool.dev_lab.land.skip]]`` rows; a row lacking ``rule``, ``added`` or ``door`` raises ValueError."""
    project = root / 'pyproject.toml'
    rows = declared_in(project.read_text(encoding='utf-8') if project.is_file() else '', TABLE).get('skip', [])
    rules: list[SkipRule] = []
    for at, row in enumerate(rows, 1):
        if missing := [key for key in ('rule', 'added', 'door') if not str(row.get(key, '')).strip()]:
            msg = f'[[tool.dev_lab.{TABLE}.skip]] row {at} lacks {", ".join(missing)}: each row names rule, added, door'
            raise ValueError(msg)
        rules.append(SkipRule(row['rule'], re.compile(row['added']), tuple(row.get('paths', ['*'])), row['door']))
    return tuple(rules)


@dataclass
class Outcome:
    """One PR's outcome: its kind, the merge sha (landed), or the cause and the door (skipped or refused)."""

    number: int
    kind: str
    sha: str = ''
    cause: str = ''
    door: str = ''
    head: str = ''
    base: str = ''
    precheck: str = ''
    #: ``--batch``: the combined commit the PR was checked in.
    combined: str = ''
    at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def line(self) -> str:
        """The one line the pass says for it."""
        if self.kind in {LANDED, WOULD_LAND}:
            return f'#{self.number} {self.kind} {self.sha[:12]}'.rstrip()
        return f'#{self.number} {self.kind} {self.cause} -- door: {self.door}'


@dataclass(frozen=True)
class Doors:
    """The forge, git and check doors the pass composes; :func:`real_doors` wires the real ones."""

    client: Client
    fetch: Callable[[Path], None]
    #: The merge integration would make of the PR: its sha, or its real conflicts (:func:`prcatchup.catch_up`).
    merged: Callable[[Path, PullRequest], CatchUp]
    #: The PR's unified diff from its merge base with integration.
    diff: Callable[[Path, PullRequest], str]
    #: The paths the PR changes.
    touched: Callable[[Path, PullRequest], tuple[str, ...]]
    #: The landing gate as the merge door asks it.
    walls: Callable[[Path, Client, PullRequest], Sequence[Wall]]
    #: The checks of a commit: ``(root, sha, the paths the PR changes, until, the scratch sink or None)``.
    check: Callable[[Path, str, tuple[str, ...], float, str | None], Checked]
    #: The merge door; its exit code (0 merged).
    merge: Callable[[int], int]
    #: The commit ``origin/<branch>`` names after the fetch.
    tip: Callable[[Path, str], str]
    #: ``--batch``: a commit merged onto another by plumbing alone, or its real conflicts (:func:`prcatchup.fold`).
    fold: Callable[[Path, str, str], CatchUp]
    #: The board threads reviewers also post verdicts on (``--board``), read beside each PR's own thread.
    boards: tuple[int, ...] = ()
    now: Callable[[], float] = time.monotonic


class _Record:
    """The pass's record: one JSON line per outcome, and the green pre-merge checks recorded today."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / f'land-{datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")}.jsonl'
        self.green: set[tuple[str, str]] = set()
        for one in sorted(directory.glob('land-*.jsonl')):
            for raw in one.read_text(encoding='utf-8').splitlines():
                row: dict[str, str] = json.loads(raw) if raw.strip() else {}
                if row.get('precheck') == 'green':
                    self.green.add((row.get('head', ''), row.get('base', '')))

    def write(self, outcome: Outcome) -> None:
        with self.path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(asdict(outcome)) + '\n')
        if outcome.precheck == 'green':
            self.green.add((outcome.head, outcome.base))


#: ``--batch``: the pre-merge check outcome of a PR checked green inside a combined tree (never reused alone).
BATCH_GREEN: Final = 'batch-green'


class _Broke(Exception):
    """The post-merge check of a landing is red: integration is broken, the pass stops."""


@dataclass(frozen=True)
class _Member:
    """A PR every gate before the check cleared: the merge integration would make of it, its paths, what is said."""

    pull: PullRequest
    merge: str
    paths: tuple[str, ...]
    said: dict[str, str]


@dataclass(frozen=True)
class _Pass:
    root: Path
    doors: Doors
    rules: tuple[SkipRule, ...]
    record: _Record
    dry_run: bool
    deadline_s: float

    def one(self, number: int) -> Outcome:
        """PR *number*'s outcome; RAISES :class:`_Broke` (after recording it) when its landing broke integration."""
        until = self.doors.now() + self.deadline_s
        pull = self.doors.client.pr_view(number)
        try:
            return self._judged(pull, until)
        except DeadlineSpent as spent:
            return Outcome(number, REFUSED, cause=f'its {self.deadline_s:g} s deadline ran out {spent}',
                           door=f'rerun `{_RERUN} {number}` (a green pre-merge check is reused) or raise '
                                f'--deadline-s', head=pull.head_sha)  # fmt: skip

    def admitted(self, pull: PullRequest) -> _Member | Outcome:
        """*pull* past every gate before the check, or the outcome of the first gate that holds it."""
        if (held := self._held(pull)) is not None:
            return held
        self.doors.fetch(self.root)
        said = {'head': pull.head_sha, 'base': self.doors.tip(self.root, pull.base)}
        merge, gated = self._gated(pull, said)
        if gated is not None:
            return gated
        return _Member(pull, merge, self.doors.touched(self.root, pull), said)

    def _judged(self, pull: PullRequest, until: float) -> Outcome:
        member = self.admitted(pull)
        if isinstance(member, Outcome):
            return member
        merge, paths, said = member.merge, member.paths, member.said
        if (pull.head_sha, said['base']) not in self.record.green:
            checked = reds_added(self.judge(paths, until), merge, said['base'], moment='pre-merge')
            if not checked.green:
                return Outcome(pull.number, SKIPPED, cause=f'pre-merge check red: {"; ".join(checked.failed)}',
                               door=f'fix it on {pull.head}, push, then rerun', precheck='red', **said)  # fmt: skip
        if self.dry_run:
            return Outcome(pull.number, WOULD_LAND, sha=merge, precheck='green', **said)
        return self._merged(pull, paths, until, said)

    def _gated(self, pull: PullRequest, said: dict[str, str]) -> tuple[str, Outcome | None]:
        """The merge integration would make of *pull*, and the gate that holds it before any check (or ``None``)."""
        number = pull.number
        try:
            merge = self.doors.merged(self.root, pull)
        except CatchUpError as failed:
            return '', Outcome(number, REFUSED, cause=f'the merge with {pull.base} could not be made: {failed}',
                               door='clear the named cause, then rerun', **said)  # fmt: skip
        if merge.conflicts:
            return '', Outcome(number, SKIPPED, cause=f'conflict with {pull.base} on {", ".join(merge.conflicts)}',
                               door=f'`forge sync` on {pull.head}, push, then rerun', **said)  # fmt: skip
        diff = self.doors.diff(self.root, pull)
        for rule in self.rules:
            if found := rule.finding(diff):
                return '', Outcome(number, SKIPPED, cause=f'{rule.rule}: {found}', door=rule.door, **said)
        if walls := self.doors.walls(self.root, self.doors.client, pull):
            wall = walls[0]
            return '', Outcome(number, SKIPPED, cause=f'{wall.rule}: {wall.cause}', door=wall.door, **said)
        return merge.sha, None

    def _merged(self, pull: PullRequest, paths: tuple[str, ...], until: float, said: dict[str, str]) -> Outcome:
        """Ask the merge door to land *pull*; ``LANDED`` once the forge holds it merged and integration stays green."""
        if self.doors.now() > until:
            msg = 'before the merge'
            raise DeadlineSpent(msg)
        code = self.doors.merge(pull.number)
        landed = self.doors.client.pr_view(pull.number)
        if not landed.merged:
            return Outcome(pull.number, REFUSED, cause=f'the merge door did not merge it (exit {code}; its line above)',
                           door='a wave: `forge breakglass status`; the forge merge: `forge landing board` names its '
                                'gate', precheck='green', **said)  # fmt: skip
        outcome = Outcome(pull.number, LANDED, sha=landed.merge_sha, precheck='green', **said)
        self._post_check(outcome, pull, self.judge(paths, until), said['base'])
        return outcome

    def _held(self, pull: PullRequest) -> Outcome | None:
        number, head = pull.number, pull.head_sha
        if pull.merged:
            return Outcome(number, LANDED, sha=pull.merge_sha, head=head)
        if pull.state != 'open':
            return Outcome(number, SKIPPED, cause='closed unmerged', head=head,
                           door=f'open a new PR from {pull.head}, then land that one')  # fmt: skip
        if pull.draft:
            return Outcome(number, SKIPPED, cause='a draft', door=f'`forge pr ready {number}`', head=head)
        if is_held(pull.labels):
            return Outcome(number, SKIPPED, cause=HELD.split(':')[0], door=HELD.split(': ', 1)[1], head=head)
        if cause := self._first_review(pull):
            door = (f'answer the review, then the reviewing seat posts `FIRST-REVIEW: {LAND_WORD}` (or '
                    f'`forge review verdict {number} --approve`)')  # fmt: skip
            return Outcome(number, SKIPPED, cause=cause, door=door, head=head)
        return None

    def _first_review(self, pull: PullRequest) -> str:
        """Why *pull*'s first review does not let it land; empty when it does."""
        said = sources(self.doors.client, pull, boards=self.doors.boards)
        for note in said.notes:
            emit(f'[land] #{pull.number}: {note}', flush=True)
        if word := said.latest:
            return '' if word == LAND_WORD else f'first review: the latest verdict is `{word}`'
        if approvals(self.doors.client, pull):
            return ''
        return 'first review: no verdict'

    def judge(self, paths: tuple[str, ...], until: float) -> Callable[[str, str | None], Checked]:
        """The checks of a commit, with *paths*, before *until*, in the configuration given (``None``: its own)."""
        return lambda at, scratch: self.doors.check(self.root, at, paths, until, scratch)

    def _post_check(
        self, outcome: Outcome, pull: PullRequest, judge: Callable[[str, str | None], Checked], before: str
    ) -> None:
        """Judge integration's new tip by what it adds to *before*; added: record *outcome*, RAISE :class:`_Broke`."""
        self.doors.fetch(self.root)
        tip = self.doors.tip(self.root, pull.base)
        checked = landing_reds(judge, tip, before)
        if not checked.green:
            self.record.write(outcome)
            emit(outcome.line(), flush=True)
            msg = (f'#{pull.number} BROKE {pull.base} at {tip[:12]}: {"; ".join(checked.failed)} -- door: fix '
                   f'{pull.base} first (a fix or revert PR), then rerun the rest')  # fmt: skip
            raise _Broke(msg)


class _Batch:
    """``--batch``: the gated PRs folded into one combined tree, checked once, bisected when red (module docstring)."""

    def __init__(self, run: _Pass, members: list[_Member], tip: str) -> None:
        self.run, self.doors, self.tip, self.members = run, run.doors, tip, members
        self.said: set[int] = set()
        self.refused = False
        self.green = tip  # the last combined commit checked green

    def say(self, outcome: Outcome) -> None:
        self.said.add(outcome.number)
        self.refused = self.refused or outcome.kind == REFUSED
        self.run.record.write(outcome)
        emit(outcome.line(), flush=True)

    def combine(self, group: list[_Member]) -> tuple[str, list[_Member]]:
        """*group* folded in order onto the tip: the combined commit and the members it holds (a conflict is said)."""
        sha, kept = self.tip, list[_Member]()
        for member in group:
            number, said = member.pull.number, member.said
            try:
                done = self.doors.fold(self.run.root, sha, member.merge)
            except CatchUpError as failed:
                self.say(Outcome(number, REFUSED, cause=f'its fold into the batch could not be made: {failed}',
                                 door='clear the named cause, then rerun', **said))  # fmt: skip
                continue
            if done.conflicts:
                others = ' '.join(f'#{one.pull.number}' for one in kept) or 'the tip'
                cause = f'conflict with the batch so far ({others}) on {", ".join(done.conflicts)}'
                self.say(Outcome(number, SKIPPED, cause=cause, door=f'land it after the batch: `{_RERUN} {number}`',
                                 **said))  # fmt: skip
                continue
            sha = done.sha
            kept.append(member)
        return sha, kept

    def judge(self, group: list[_Member]) -> Callable[[str, str | None], Checked]:
        """The checks of a commit with *group*'s paths, within one ``--deadline-s`` from now."""
        paths = tuple(dict.fromkeys(path for member in group for path in member.paths))
        return self.run.judge(paths, self.doors.now() + self.run.deadline_s)

    def grow(self, accepted: list[_Member], group: list[_Member]) -> list[_Member]:
        """*accepted* (proven green) grown by every member of *group* whose addition keeps it green."""
        sha, kept = self.combine([*accepted, *group])
        group = [member for member in group if member in kept]
        if not group:
            return accepted
        checked = reds_added(self.judge([*accepted, *group]), sha, self.tip, moment='pre-merge')
        if checked.green:
            self.green = sha
            return [*accepted, *group]
        return self.narrow(accepted, group, checked)

    def narrow(self, accepted: list[_Member], group: list[_Member], red: Checked) -> list[_Member]:
        """*accepted* + *group* is *red*: halve *group* down to the PRs whose addition turns it red; the green rest."""
        if len(group) == 1:
            (culprit,) = group
            with_ = ' '.join(f'#{one.pull.number}' for one in accepted)
            self.say(Outcome(culprit.pull.number, SKIPPED, precheck='red', **culprit.said,
                             cause=f'it turns the batch red: {"; ".join(red.failed)} (on {self.tip[:12]}'
                                   f'{f" with {with_}, green without it" if with_ else " alone"})',
                             door=f'fix it on {culprit.pull.head}, push, then rerun'))  # fmt: skip
            return accepted
        half = (len(group) + 1) // 2
        first = self.grow(accepted, group[:half])
        if first == [*accepted, *group[:half]]:  # the first half is green: the second alone turns it red
            return self.narrow(first, group[half:], red)
        return self.grow(first, group[half:])

    def run_batch(self) -> int:
        """Check, bisect, land and judge the batch; exit as :func:`land` (2 when a PR is refused)."""
        try:
            green = self.grow([], self.members)
        except DeadlineSpent as spent:
            for member in self.members:
                if member.pull.number not in self.said:
                    self.say(Outcome(member.pull.number, REFUSED, **member.said,
                                     cause=f'the batch check ran out of its {self.run.deadline_s:g} s deadline {spent}',
                                     door='rerun with fewer PRs or a larger --deadline-s'))  # fmt: skip
            return 2
        landed: list[_Member] = []
        for member in green:
            outcome = self.land(member)
            landed += [member] if outcome.kind == LANDED else []
            self.say(outcome)
        if landed:
            self.post_check(landed)
        return 2 if self.refused else 0

    def land(self, member: _Member) -> Outcome:
        number, said = member.pull.number, member.said
        if self.run.dry_run:
            return Outcome(number, WOULD_LAND, sha=member.merge, precheck=BATCH_GREEN, combined=self.green, **said)
        try:
            code = self.doors.merge(number)
            merged = self.doors.client.pr_view(number)
        except ForgeCallFailed as failed:
            return Outcome(number, REFUSED, cause=f'the forge failed: {" ".join(str(failed).split())[:300]}',
                           door=f'rerun `{_RERUN} {number}` once the forge answers', **said)  # fmt: skip
        if not merged.merged:
            return Outcome(number, REFUSED, cause=f'the merge door did not merge it (exit {code}; its line above)',
                           door='a wave: `forge breakglass status`; the forge merge: `forge landing board` names its '
                                'gate', precheck=BATCH_GREEN, combined=self.green, **said)  # fmt: skip
        return Outcome(number, LANDED, sha=merged.merge_sha, precheck=BATCH_GREEN, combined=self.green, **said)

    def post_check(self, landed: list[_Member]) -> None:
        """Judge integration's tip ONCE after the batch, by what it adds; added: RAISE :class:`_Broke` naming it."""
        self.doors.fetch(self.run.root)
        base = landed[0].pull.base
        tip = self.doors.tip(self.run.root, base)
        checked = landing_reds(self.judge(landed), tip, self.tip)
        if not checked.green:
            names = ' '.join(f'#{one.pull.number}' for one in landed)
            msg = (f'the batch {names} BROKE {base} at {tip[:12]}: {"; ".join(checked.failed)} -- door: fix '
                   f'{base} first (a fix or revert PR), then rerun the rest')  # fmt: skip
            raise _Broke(msg)


def _land_batch(run: _Pass, numbers: Sequence[int]) -> int:
    """``--batch``: gate each PR, then check, bisect and land the cleared ones as one group (module docstring)."""
    members: list[_Member] = []
    refused = False
    for number in numbers:
        try:
            admitted = run.admitted(run.doors.client.pr_view(number))
        except ForgeCallFailed as failed:
            admitted = Outcome(number, REFUSED, cause=f'the forge failed: {" ".join(str(failed).split())[:300]}',
                               door=f'rerun `{_RERUN} {number}` once the forge answers')  # fmt: skip
        if isinstance(admitted, _Member) and members and admitted.pull.base != members[0].pull.base:
            cause = f'it targets {admitted.pull.base}, the batch {members[0].pull.base}'
            admitted = Outcome(number, SKIPPED, cause=cause, door='land it in a batch of its own base', **admitted.said)
        if isinstance(admitted, Outcome):
            run.record.write(admitted)
            emit(admitted.line(), flush=True)
            refused = refused or admitted.kind == REFUSED
        else:
            members.append(admitted)
    if not members:
        return 2 if refused else 0
    batch = _Batch(run, members, members[0].said['base'])
    try:
        code = batch.run_batch()
    except _Broke as broke:
        emit(str(broke), err=True, flush=True)
        return 3
    return 2 if refused or code else 0


def land(root: Path, numbers: Sequence[int], doors: Doors, *, dry_run: bool = False, batch: bool = False,
         deadline_s: float = DEADLINE_S) -> int:  # fmt: skip
    """Land *numbers* in order, one outcome line each (module docstring); exit 0, 2 a PR refused, 3 integration broke.

    *batch*: check them as one group (``--batch``). RAISES ValueError on a malformed ``[[tool.dev_lab.land.skip]]``
    row, before any PR is read.
    """
    run = _Pass(root, doors, skip_rules(root), _Record(output_dir(root, LOG_KIND)), dry_run, deadline_s)
    if batch:
        return _land_batch(run, numbers)
    refused = False
    for at, number in enumerate(numbers):
        try:
            outcome = run.one(number)
        except ForgeCallFailed as failed:
            outcome = Outcome(number, REFUSED, cause=f'the forge failed: {" ".join(str(failed).split())[:300]}',
                              door=f'rerun `{_RERUN} {number}` once the forge answers')  # fmt: skip
        except _Broke as broke:
            emit(str(broke), err=True, flush=True)
            for rest in numbers[at + 1 :]:
                stopped = Outcome(rest, SKIPPED, cause=f'the pass stopped: #{number} broke integration',
                                  door=f'fix integration, then `{_RERUN} {rest}`')  # fmt: skip
                run.record.write(stopped)
                emit(stopped.line(), flush=True)
            return 3
        run.record.write(outcome)
        emit(outcome.line(), flush=True)
        refused = refused or outcome.kind == REFUSED
    return 2 if refused else 0


def _diff(root: Path, pull: PullRequest) -> str:
    """``git diff origin/<base>...<head>``: what the PR adds from its merge base, every line unquoted."""
    argv = [_GIT_EXE, '-c', 'core.quotePath=false', 'diff', '-U0', '--no-color', '--no-ext-diff',
            f'refs/remotes/origin/{pull.base}...{pull.head_sha}']  # fmt: skip
    done = _door.run(argv, cwd=root, input='', capture_output=True, timeout=_DIFF_S, check=False)
    if done.returncode:
        msg = f'cannot diff #{pull.number} against {pull.base}: {done.stderr.decode("utf-8", "replace").strip()}'
        raise CatchUpError(msg)
    return done.stdout.decode('utf-8', 'replace')


def _unpushed(_root: Path, _branch: str, _old: str, _new: str) -> None:
    """The catch-up's push, withheld: the pass reads the merge; the merge door makes and pushes its own."""


def real_doors(root: Path, client: Client, *, wave: bool, reason: str, boards: tuple[int, ...] = ()) -> Doors:
    """The real doors; *wave*: the landing gate and the merge are break-glass's (``--queue``), else the forge's."""

    def merged(at: Path, pull: PullRequest) -> CatchUp:
        return prcatchup.catch_up(at, pull.head, pull.head_sha, pull.base, fetch=lambda _r: None, push=_unpushed)

    def merge(number: int) -> int:
        if wave:
            return merge_main([str(number), '--queue', '--reason', reason], cwd=root, client=client)
        try:
            emit(f'[land] {ready(root, client, number)}')
        except NotMerged as refused:
            emit(f'[land] {refused}', err=True)
            return 2
        return 0

    def walls(at: Path, forge: Client, pull: PullRequest) -> Sequence[Wall]:
        return breakglass_landing(at, forge, pull) if wave else landing_walls(at, forge, pull, breakglass=False)

    return Doors(
        client=client,
        fetch=fetch_origin,
        merged=merged,
        diff=_diff,
        touched=lambda at, pull: touched(at, f'refs/remotes/origin/{pull.base}', pull.head_sha),
        walls=walls,
        check=lambda at, sha, paths, until, sink: run_checks(
            at, sha, rust=rust_touched(paths), until=until, now=time.monotonic, scratch=sink
        ),
        merge=merge,
        tip=lambda at, branch: rev(at, f'refs/remotes/origin/{branch}') or '',
        fold=fold,
        boards=boards,
    )


def main(argv: Sequence[str], *, cwd: Path | None = None, doors: Doors | None = None) -> int:
    """``forge land N [N...] [--batch] [--wave [--reason R]] [--dry-run] [--deadline-s S]``: exit as :func:`land`."""
    parser = argparse.ArgumentParser(prog=_RERUN, description='land PRs: gated, checked, merged, re-checked')
    parser.add_argument('numbers', type=int, nargs='+', metavar='N')
    parser.add_argument('--batch', action='store_true', help='check them as one combined tree, bisect when red')
    parser.add_argument('--wave', action='store_true', help='merge inside the open break-glass wave (--queue)')
    parser.add_argument('--reason', default=_REASON, help='--wave: the break-glass reason kept in the history')
    parser.add_argument('--dry-run', action='store_true', help='judge and check every PR, merge none')
    parser.add_argument(
        '--board',
        type=int,
        action='append',
        default=[],
        metavar='THREAD',
        help='a board thread reviewers post LAND lines on, read beside each PR thread (repeatable)',
    )
    parser.add_argument('--deadline-s', type=float, default=DEADLINE_S, help='the whole time one PR may take')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        doors = doors or real_doors(
            root, client_for(root), wave=args.wave, reason=args.reason, boards=tuple(args.board)
        )
        return land(root, args.numbers, doors, dry_run=args.dry_run, batch=args.batch, deadline_s=args.deadline_s)
    except (ValueError, OSError) as refused:
        emit(f'[land] REFUSED: {refused} -- door: fix the named cause, then rerun `{_RERUN} ...`', err=True)
        return 2


# ORIGINAL: 2026-12-04, the integrator's ad-hoc landing script (consumer) made a forge verb (PRODUCTION-ENTRY-POINT)
__provenance__ = ('original',)
