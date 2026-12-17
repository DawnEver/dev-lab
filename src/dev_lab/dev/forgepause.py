"""THE LANDING PAUSE: one switch on the forge that stops every landing path (user ruling D132, 2026-12-06).

The pause IS an open issue carrying the :data:`PAUSE_LABEL` label in the repository's own forge -- a fact every
landing path already reaches through the forge client it holds, on GitHub and Gitea alike, with no new file or
config key. Its body records who paused, since when and why (:func:`pause`); closing it resumes (:func:`resume`).

Every landing path asks :func:`paused` and refuses with :func:`refusal` -- who, why, since when, and the resume door:

* the merge decision (:func:`dev_lab.dev.forgemergeready.ready`, the CI merge tick and the serve tick) posts
  ``tests/merge-ready`` ``pending`` and merges nothing;
* break-glass (:mod:`dev_lab.ops.breakglass`, a manual merge, a wave's sweep and a trunk promotion) is refused
  server side; the client (:func:`dev_lab.dev.forgebreakglass.merge_main`) refuses before it sends;
* ``integrate promote`` (:func:`dev_lab.dev.integrate.promote`) moves no trunk.

``python -m dev_lab.dev.forge landing pause --reason R`` / ``landing resume`` / ``landing status`` (:func:`main`).
"""

from __future__ import annotations

import argparse
import getpass
import re
import socket
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import add_label, ensure_labels
from dev_lab.dev.mergetick import rejudge

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = [
    'ISSUES_UNREADABLE', 'PAUSE_DOOR', 'PAUSE_LABEL', 'RESUME_DOOR', 'VERBS', 'Pause', 'main', 'pause', 'paused',
    'refusal', 'resume',
]  # fmt: skip

#: The label whose open issue pauses every landing of the repository.
PAUSE_LABEL: Final = 'landing-paused'
#: The doors that pause and resume landing.
PAUSE_DOOR: Final = 'python -m dev_lab.dev.forge landing pause --reason "<why>"'
RESUME_DOOR: Final = 'python -m dev_lab.dev.forge landing resume'
#: The ``forge landing`` verbs this module answers (``board`` is :mod:`dev_lab.dev.forgelandingboard`'s).
VERBS: Final = ('pause', 'resume', 'status')
#: Why a 404 on the pause read is a token scope, not an absent pause, and the door. Gitea answers an issue list 404
#: when the token lacks read on the repository's Issues unit (an unknown label filter is answered 200, every issue:
#: :func:`dev_lab.dev.forgepages.issues` filters it again). Fail closed: an unreadable pause is never "not paused".
ISSUES_UNREADABLE: Final = (
    "LANDING-PAUSE-UNREADABLE: the token cannot read this repository's issues, where the landing pause lives "
    '(Gitea answers 404 when the token lacks read on the Issues unit) -- grant the token Issues: read (a Gitea '
    "Actions token: the repository's or owner's Actions token permissions; a personal token: its issue scope)"
)
_NOT_FOUND: Final = 404
_TITLE: Final = 'Landing paused'
_FIELD: Final = re.compile(r'^(by|since|reason): (.*)$', re.MULTILINE)


@dataclass(frozen=True)
class Pause:
    """A standing pause: its issue, who paused, since when (UTC, ISO) and why."""

    number: int
    by: str
    since: str
    reason: str


def paused(client: Client) -> Pause | None:
    """The standing pause of *client*'s repository (the oldest open labeled issue), else ``None``.

    Raises:
        ForgeCallFailed: the pause could not be read; a 404 adds :data:`ISSUES_UNREADABLE`.

    """
    try:
        found = client.issue_list(state='open', labels=(PAUSE_LABEL,))
    except ForgeCallFailed as failed:
        attempts = failed.report.attempts
        if attempts and attempts[-1].returncode == _NOT_FOUND:
            failed.args = (f'{ISSUES_UNREADABLE}; {failed}',)
        raise
    if not found:
        return None
    issue = min(found, key=lambda one: one.number)
    fields = dict(_FIELD.findall(issue.body))
    return Pause(issue.number, fields.get('by', issue.author), fields.get('since', '?'), fields.get('reason', '?'))


def refusal(held: Pause) -> str:
    """What every landing path says while *held* stands: who, why, since when, and the resume door."""
    return (
        f'LANDING-PAUSED: landing is paused by {held.by} since {held.since} (#{held.number}): {held.reason} '
        f'-- nothing lands until `{RESUME_DOOR}`'
    )


def pause(client: Client, reason: str, *, by: str) -> Pause:
    """Pause landing for *reason*, recorded as *by*; a standing pause is kept and returned (idempotent)."""
    if (held := paused(client)) is not None:
        return held
    since = datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
    body = f'Every landing of this repository is refused while this issue is open.\n\nby: {by}\nsince: {since}\n'
    body += f'reason: {" ".join(reason.split())}\n\nResume: `{RESUME_DOOR}`'
    issue = client.issue_create(_TITLE, body)
    ensure_labels(client, [PAUSE_LABEL])
    add_label(client, issue.number, PAUSE_LABEL)
    return Pause(issue.number, by, since, ' '.join(reason.split()))


def resume(client: Client) -> list[int]:
    """Close every open pause issue; the numbers closed (none: nothing was paused)."""
    closed = [one.number for one in client.issue_list(state='open', labels=(PAUSE_LABEL,))]
    for number in closed:
        client.issue_close(number)
    return closed


def main(argv: Sequence[str], *, cwd: Path | None = None, client: Client | None = None) -> int:
    """``forge landing pause --reason R | resume | status``: exit 0 said, 1 the forge refused, 2 no reason given."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge landing', description=(__doc__ or '').splitlines()[0])
    parser.add_argument('verb', choices=VERBS)
    parser.add_argument('--reason', default='', help='pause: why every landing stops (recorded on the issue)')
    args = parser.parse_args(list(argv))
    if args.verb == 'pause' and not args.reason.strip():
        emit(f'landing pause REFUSED: name why with --reason: {PAUSE_DOOR}')
        return 2
    try:
        client = client or client_for(Path.cwd() if cwd is None else cwd)
        if args.verb == 'pause':
            emit(refusal(pause(client, args.reason, by=f'{getpass.getuser()}@{socket.gethostname()}')))
        elif args.verb == 'resume':
            closed = resume(client)
            numbers = ', '.join(f'#{n}' for n in closed)
            emit(f'landing resumed (closed {numbers})' if closed else 'landing was not paused')
            asked, said = rejudge(client)  # a closed issue posts no status: the tick is asked (ruling 2026-12-14)
            emit(f'landing resume: {said}')
            if not asked:
                return 1
        else:
            held = paused(client)
            emit(refusal(held) if held else f'landing is not paused; pause it with `{PAUSE_DOOR}`')
    except (ForgeCallFailed, LookupError, ValueError, OSError, subprocess.SubprocessError) as refused:
        emit(f'landing {args.verb} refused by the forge: {" ".join(str(refused).split())} -- fix the cause and rerun')
        return 1
    return 0


# one forge issue that pauses every landing path, new here
__provenance__ = ('original',)
