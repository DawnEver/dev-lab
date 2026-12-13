"""A tracked task: its plan, its scope at ready, and its closure derived from origin.

A TRACKED TASK IS PLANNED, SCOPED AND VERIFIED HERE. ``forge task plan <file>`` writes the plan (:class:`TaskPlan`)
as an :data:`~dev_lab.dev.issuetracked.TRACKED` issue's body; ``forge pr ready`` refuses a PR whose changed paths
leave the declared ``Scope`` of a task it references (:func:`scope_refusals`, TASK-SCOPE); ``forge task verify N``
derives the closure from origin (:func:`verify`, CLOSURE-IS-VERIFICATION) and ``--close`` closes through the one
close door, :func:`dev_lab.dev.issuetracked.close`, with the verification line it measured.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Final, cast

from lab_commons.log import emit

from dev_lab.dev import issuekind, issuetracked, taskissue
from dev_lab.dev.forge import Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeissue import TRACKING, git_read, lanes_for, mentions
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.forgework import Client, Issue, PullRequest
from dev_lab.dev.integrator import lane_ready
from dev_lab.dev.issueref import REF_VERBS
from dev_lab.dev.lanepolicy import load_policy

__all__ = ['TaskPlan', 'Verification', 'plan_task', 'scope_refusals', 'task_main', 'verify']


#: The plan file's keys, each rendered as one ``<Field>: <text>`` line of the issue body (list keys joined by ``, ``).
_PLAN_KEYS: Final = (
    ('goal', 'Goal'),
    ('rulings', 'Rulings'),
    ('decisions', 'Decisions'),
    ('acceptance', 'Acceptance'),
    ('owner', 'Owner'),
    ('scope', 'Scope'),
    ('reviewers', 'Reviewers'),
)


_PLAN_DOOR: Final = 'amend the plan through the integrator: `forge task plan <file> --issue {n}`'


@dataclass(frozen=True)
class TaskPlan:
    """A tracked task's plan: what ``forge task plan`` writes as the issue body and every door reads back from it.

    *scope* holds the repo-relative path globs (``**`` spans directories) a PR of the task may change.
    """

    title: str
    goal: str
    rulings: tuple[str, ...]
    decisions: str
    acceptance: tuple[str, ...]
    owner: str
    scope: tuple[str, ...]
    reviewers: tuple[str, ...] = ()

    @classmethod
    def load(cls, path: Path) -> TaskPlan:
        """The plan a TOML file declares: ``title`` plus every key of the body.

        Raises:
            ValueError: a key is missing or of the wrong shape.

        """
        raw = tomllib.loads(path.read_text(encoding='utf-8'))
        if missing := [key for key in ('title', 'goal', 'decisions', 'owner') if key not in raw]:
            keys = ', '.join(key for key, _ in _PLAN_KEYS)
            msg = f'plan refused: {path.as_posix()} has no {", ".join(missing)} (keys: title, {keys})'
            raise ValueError(msg)

        def text(key: str) -> str:
            value: object = raw[key]
            if not isinstance(value, str):
                msg = f'plan refused: {path.as_posix()}: {key} is a string'
                raise TypeError(msg)
            return value

        def listed(key: str) -> tuple[str, ...]:
            value: object = raw.get(key, [])
            if not isinstance(value, list):
                msg = f'plan refused: {path.as_posix()}: {key} is a list of strings'
                raise TypeError(msg)
            return tuple(str(one) for one in cast('list[object]', value))

        return cls(
            text('title'), text('goal'), listed('rulings'), text('decisions'), listed('acceptance'), text('owner'),
            listed('scope'), listed('reviewers'),
        )  # fmt: skip

    @classmethod
    def parse(cls, title: str, body: str) -> TaskPlan:
        """The plan an issue body states (the inverse of :meth:`body`); a missing line reads empty."""
        fields: dict[str, str] = {}
        names = {name: key for key, name in _PLAN_KEYS}
        for line in body.splitlines():
            name, colon, text = line.strip().partition(':')
            if colon and name in names:
                fields.setdefault(names[name], text.strip())

        def listed(key: str) -> tuple[str, ...]:
            return tuple(filter(None, (one.strip() for one in fields.get(key, '').split(','))))

        return cls(
            title, fields.get('goal', ''), listed('rulings'), fields.get('decisions', ''), listed('acceptance'),
            fields.get('owner', ''), listed('scope'), listed('reviewers'),
        )  # fmt: skip

    def body(self) -> str:
        """The issue body: one ``<Field>: <text>`` line per key, the shape :mod:`issuetracked` reads."""
        lines: list[str] = []
        fields = asdict(self)
        for key, name in _PLAN_KEYS:
            value: str | tuple[str, ...] = fields[key]
            lines.append(f'{name}: {value if isinstance(value, str) else ", ".join(value)}')
        return '\n'.join(lines)

    def refusal(self) -> str | None:
        """PLAN-COMPLETE: why this plan may not be tracked, or ``None``."""
        if said := issuetracked.plan_refusal(repr(self.title), self.body()):
            return said
        if not self.scope:
            return (
                f'PLAN-COMPLETE: plan refused: {self.title!r} declares no scope (field scope). '
                'Door: name the path globs its PR may change; a PR leaving them is refused at ready'
            )
        return None


def plan_task(client: Client, plan: TaskPlan, *, number: int | None = None) -> Issue:
    """Write *plan* as a tracked task issue's body: a new issue, or issue *number*'s body replaced (an amendment).

    Raises:
        TrackedRefused: the plan is incomplete (:meth:`TaskPlan.refusal`).

    """
    if said := plan.refusal():
        raise issuetracked.TrackedRefused(said)
    if number is None:
        return issuekind.create(client, plan.title, plan.body(), 'need', [issuetracked.TRACKED])
    return client.issue_edit(number, plan.body())


def _changed(root: Path, base: str, head: str) -> tuple[str, ...]:
    fork = git_read(root, 'merge-base', f'{TRACKING}{base}', head).strip()
    return tuple(git_read(root, 'diff', '--name-only', fork, head).split()) if fork else ()


def _within(path: str, scope: Sequence[str]) -> bool:
    return any(PurePosixPath(path).full_match(glob) for glob in scope)


def scope_refusals(root: Path, client: Client, pull: PullRequest) -> list[str]:
    """TASK-SCOPE: a path *pull* changes outside the declared scope of a tracked task its body references.

    The changed paths are ``git diff --name-only`` from its fork point off ``origin/<base>`` to its head, read from
    *root*'s objects (the ready door fetched the head first). An untracked or unreferenced issue declares no scope.
    """
    numbers = sorted({int(n) for n in re.findall(rf'\b(?:{"|".join(REF_VERBS)})\s+#(\d+)\b', pull.body, re.IGNORECASE)})
    found: list[str] = []
    for number in numbers:
        issue = client.issue_view(number)
        if issuetracked.TRACKED not in issue.labels:
            continue
        scope = TaskPlan.parse(issue.title, issue.body).scope
        outside = [path for path in _changed(root, pull.base, pull.head_sha or pull.head) if not _within(path, scope)]
        if outside:
            found.append(
                f"TASK-SCOPE: ready refused: #{pull.number} touches {', '.join(outside)} outside #{number}'s "
                f'declared scope ({", ".join(scope) or "none"}). Door: {_PLAN_DOOR.format(n=number)}'
            )
    return found


@dataclass(frozen=True)
class Verification:
    """What ``forge task verify`` measured on origin: the integration tip and every reason it is not verified."""

    number: int
    integration: str
    tip: str
    refusals: tuple[str, ...]
    acceptance: str = ''

    @property
    def line(self) -> str:
        """The verification line :func:`dev_lab.dev.issuetracked.close` checks and posts."""
        return f'Verified: {self.tip} on origin/{self.integration}; acceptance: {self.acceptance}'


def _ancestor(root: Path, sha: str, ref: str) -> bool:
    """Whether *sha* is on *ref*: their merge-base is *sha* itself (a lane tip is a full sha)."""
    return git_read(root, 'merge-base', sha, ref).strip() == sha


def _present(root: Path, tip: str, test: str) -> bool:
    path, _, name = test.partition('::')
    source = git_read(root, 'show', f'{tip}:{path}')
    leaf = name.rsplit('::', 1)[-1].split('[', 1)[0]
    return bool(source) and (
        not leaf or re.search(rf'^\s*(?:async\s+)?def\s+{re.escape(leaf)}\b', source, re.MULTILINE) is not None
    )


def _parts_pass(client: Client, sha: str) -> bool:
    return lane_ready(status_list(client, sha), head=sha)


def verify(
    client: Client,
    root: Path,
    number: int,
    integration: str,
    *,
    green: Callable[[Client, str], bool] = _parts_pass,
) -> Verification:
    """Derive from origin whether tracked task *number* is verified (CLOSURE-IS-VERIFICATION). Fetches nothing.

    Verified iff a commit on ``origin/<integration>`` references the issue, every origin lane referencing it has its
    tip on ``origin/<integration>`` (merge-base ancestry), every acceptance test id of the plan exists in the
    integration tip's tree, and that tip's ``tests/<part>`` parts stand PASS
    (:func:`~dev_lab.dev.integrator.lane_ready`).
    """
    issue = client.issue_view(number)
    plan = TaskPlan.parse(issue.title, issue.body)
    ref = f'{TRACKING}{integration}'
    tip = git_read(root, 'rev-parse', '--verify', '-q', ref).strip()
    door = 'Door: the owner lands it; the task stays integrated'
    if issuetracked.TRACKED not in issue.labels or not plan.acceptance:
        why = f'verify refused: #{number} is not a planned task (no {issuetracked.TRACKED} plan with acceptance ids)'
        return Verification(number, integration, tip, (f'{why}. Door: forge task plan <file> --issue {number}',))
    if not tip:
        return Verification(number, integration, tip, (f'verify refused: no {ref} here. Door: git fetch origin first',))
    refusals: list[str] = []
    if not mentions(number, closing=False).search(git_read(root, 'log', '--format=%B', ref)):
        refusals.append(f'verify refused: no commit on origin/{integration} references #{number}. {door}')
    found, _closed = lanes_for(root, number)
    refusals += [
        f'verify refused: lane {branch} ({lane[:12]}) is not on origin/{integration}. {door}'
        for branch, lane in found
        if branch != integration and not _ancestor(root, lane, ref)
    ]
    refusals += [
        f'verify refused: {test} is not on origin/{integration}. {door}'
        for test in plan.acceptance
        if not _present(root, tip, test)
    ]
    if not green(client, tip):
        refusals.append(
            f'verify refused: the tests/<part> parts of origin/{integration} at {tip[:12]} do not all stand PASS. '
            'Door: read the parts with forge status, and verify again once they are green'
        )
    said = f'{", ".join(plan.acceptance)} present; tests/<part> PASS at {tip[:12]}'
    return Verification(number, integration, tip, tuple(refusals), said)


def _task_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge task', description='plan and verify a tracked task')
    verbs = parser.add_subparsers(dest='verb', required=True)
    planning = verbs.add_parser('plan', help='write a plan file as a tracked task issue body')
    planning.add_argument('file', type=Path)
    planning.add_argument('--issue', type=int, default=None, help='amend this issue instead of opening one')
    verifying = verbs.add_parser('verify', help='derive closure from origin; --close closes only when verified')
    verifying.add_argument('number', type=int)
    verifying.add_argument('--close', action='store_true')
    stating = verbs.add_parser('state', help='set a task issue state (dev_lab.dev.taskissue)')
    stating.add_argument('number', type=int)
    stating.add_argument('state', help='queued, active, blocked or review; landed is set by the landing')
    stating.add_argument('--blocked', default='', help='what a blocked task waits on (required with blocked)')
    return parser


def task_main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
) -> int:
    """``forge task plan <file> [--issue N]`` | ``verify N [--close]`` | ``state N <state>``: 1 forge, 2 refused."""
    args = _task_parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    client = client_for(root, env=env, transport=transport)
    try:
        if args.verb == 'state':
            emit(f'#{args.number} {taskissue.set_state(client, args.number, args.state, blocked=args.blocked)}')
            return 0
        if args.verb == 'plan':
            issue = plan_task(client, TaskPlan.load(args.file), number=args.issue)
            emit(f'#{issue.number} planned: {issue.url}')
            return 0
        integration = load_policy(root).integration
        measured = verify(client, root, args.number, integration)
        if measured.refusals:
            emit('\n'.join(measured.refusals), err=True)
            return 2
        emit(measured.line)
        if args.close:
            issuetracked.close(client, root, args.number, measured.line, integration)
            emit(f'#{args.number} closed')
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        return 1
    except (ValueError, TypeError, LookupError, OSError) as exc:
        emit(f'[forge] {exc}', err=True)
        return 2
    return 0


# a tracked task's plan, scope and verified closure, split from forgeissue (2026-11-30)
__provenance__ = ('original',)
