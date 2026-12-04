"""REVIEW BY ANOTHER SESSION: the merge gate refuses a head approved by a session that authored it (2026-11-29, F).

The AUTHORS are the :func:`~dev_lab.dev.labsession.signatures` of the PR's commits (``base..head``); the REVIEWER is
the signature of each comment approving the head (D299's :data:`APPROVAL` line), which must carry
``Lab-Session: <agent>:<id>`` and the reviewer's ``Forge-Host: host-<hash>`` lines (the hashed host the
commit stage stamps; never a machine name) -- an approval naming neither is refused naming the
format. A head touching a GUARDED path (:func:`guarded`: a frozen path, a declared IR schema, a contracts tree) is
also refused when its reviewer's host authored any of it. A CROSS-HARNESS review (another agent) is a bonus
(user ruling 2026-11-29): it is said as a note and never satisfies or fails the rule by itself. The forge's own
review job is the forge, never an author, so it is not judged here. Trailers are read by ONE helper,
:func:`~dev_lab.dev.labsession.signature`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgeorigin import ORIGIN_HOST
from dev_lab.dev.forgereview_declared import CONTRACTS
from dev_lab.dev.frozen import frozen_paths
from dev_lab.dev.irmodel import declaration
from dev_lab.dev.issuecomments import issue_comments
from dev_lab.dev.labsession import TRAILER, Signature, signature, signatures
from dev_lab.dev.reviewcode import matches

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from dev_lab.dev.forgework import Client

__all__ = ['APPROVAL', 'FORMAT', 'Independence', 'approvals', 'guarded', 'independence', 'judge']

#: D299's approval line, alone on its line in a PR comment, approving head ``{sha}`` (7 or more hex digits of it).
APPROVAL: Final = 'Integrator review: approved at {sha}'
#: What an approval comment carries: the line and the reviewer's signature.
FORMAT: Final = f'`{APPROVAL}` with `{TRAILER}: <agent>:<id>` and `{ORIGIN_HOST}: host-<hash>` lines'

_PREFIX: Final = APPROVAL.split('{', 1)[0]
_SHORTEST: Final = 7


def schema_paths(root: Path) -> frozenset[str]:
    """The repo-relative schema files *root* declares (its modules and its quantities catalogue); none undeclared."""
    if not (root / 'pyproject.toml').is_file():
        return frozenset()
    found = declaration(root, lambda relative: (root / relative).read_text(encoding='utf-8'))
    return frozenset() if found is None else frozenset({*found.modules.values(), found.quantities})


@dataclass(frozen=True)
class Independence:
    """What the gate says of a head's approvals: the refusals (merge conditions) and the notes (said, never judged)."""

    refusals: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


def _approves(body: str, head: str) -> bool:
    for line in body.splitlines():
        token = line.strip().removeprefix(_PREFIX).strip().strip('`').lower()
        if line.strip().startswith(_PREFIX) and len(token) >= _SHORTEST and head.startswith(token):
            return True
    return False


def approvals(bodies: Iterable[str], head: str) -> tuple[Signature, ...]:
    """The reviewer :func:`signature` of every comment in *bodies* approving *head*."""
    return tuple(signature(body) for body in bodies if _approves(body, head))


def guarded(root: Path, paths: Iterable[str]) -> tuple[str, ...]:
    """Those of *paths* a schema, contracts or frozen declaration of *root* covers: reviewed from another host.

    Derived from the declarations, never a list here: :func:`~dev_lab.dev.frozen.frozen_paths` (a file, or a
    directory and all beneath it), :func:`schema_paths` and the review's contracts lens.
    """
    frozen, schemas = frozen_paths(root), schema_paths(root)
    return tuple(
        path
        for path in paths
        if path in schemas or matches(path, (CONTRACTS,)) or any(path == f or path.startswith(f'{f}/') for f in frozen)
    )


def judge(
    approved: Iterable[Signature], authors: Iterable[Signature], touched: Iterable[str], head: str
) -> Independence:
    """The gate on *head*: each approval in *approved* against the *authors*' signatures; *touched* is guarded paths.

    A commit with no session (a human's) is no author. On a guarded head an author naming no host fails closed.
    """
    authored = [one for one in authors if one.session]
    sessions, hosts = {one.session for one in authored}, {one.host for one in authored}
    agents = {one.agent for one in authored} - {''}
    touched, refusals, notes = tuple(touched), list[str](), list[str]()
    at = f'head {head[:12]}'
    for reviewer in approved:
        if not (reviewer.session and reviewer.host):
            refusals.append(f'{at}: an approval names no reviewer -- an approval comment carries {FORMAT}')
        elif reviewer.session in sessions:
            refusals.append(
                f'{at}: session {reviewer.session} authored it and approved it -- the review is independent: '
                'approve it from another session'
            )
        elif touched and (reviewer.host in hosts or '' in hosts):
            who = 'a commit naming no host' if reviewer.host not in hosts else f'host {reviewer.host}'
            refusals.append(
                f'{at}: {who} authored it and host {reviewer.host} approved it, but it changes '
                f'{", ".join(touched)} (schema, contracts or frozen) -- approve it from another host'
            )
        elif reviewer.agent and agents and reviewer.agent not in agents:
            notes.append(f'cross-harness review (a bonus): {reviewer.agent} reviewed {", ".join(sorted(agents))}')
    return Independence(tuple(refusals), tuple(notes))


def _changed(root: Path, base: str, head: str) -> tuple[str, ...]:
    """The paths ``base...head`` changes; unreadable is refused, never read as touching nothing."""
    listed = git_out(root, '-c', 'core.quotepath=off', 'diff', '--name-only', f'{base}...{head}')
    if listed is None:
        msg = f'the paths {base}...{head} changes cannot be read, so its review independence cannot be judged'
        raise ValueError(msg)
    return tuple(listed.splitlines())


def independence(root: Path, client: Client, number: int, *, base: str, head: str) -> Independence:
    """:func:`judge` PR *number* at *head* against *base*, read from the forge's comments and *root*'s git."""
    approved = approvals((one.body for one in issue_comments(client, number)), head)
    if not approved:
        return Independence()
    touched = guarded(root, _changed(root, base, head))
    return judge(approved, signatures(root, base, head), touched, head)


# an author's own session never approves its head, new here
__provenance__ = ('original',)
