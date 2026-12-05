"""``forge request <producer> --sha <sha>`` -- PUBLISH a request only when a serve host could reproduce it.

A request was a hand-written issue body plus a label; a producer the sha does not declare, a sha origin
cannot serve, a sha without a lock, or a label the repository lacks (Gitea drops an unknown label name
and answers 201) all published "successfully" and never ran. This verb refuses each by name BEFORE the
issue exists: it fetches origin, reads the producer at the sha (:func:`~dev_lab.dev.forgerequest.
declared_request`, its size included), checks origin serves the sha and the sha commits its lock, creates
the request labels when missing, and only then opens the issue and labels it.

A request asked at the head of the checked-out branch names that branch (``ref``), and opening it CLOSES every older
open request for the same producer on that ref, each with a comment citing the new one
(:func:`dev_lab.dev.forgerequestreap.close_superseded`): one open request per (ref, producer), never one per push.

A hand-written request (``forge issue create --label forge:request``) is judged the same way first
(:func:`body_refusal`, REQUEST-BODY-PARSES): consumer #1938 posted one from PowerShell, whose argv dropped the
TOML quotes, so the serve host read no producer and nothing refused it.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from lab_commons.hpc.allocation import RECORD as ALLOCATION
from lab_commons.log import emit

from dev_lab.dev.forge import (
    NoCredential,
    Transport,
    UnreadableRemote,
    fetch_origin,
    forge_from_remote,
    forge_transport,
)
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import add_label, ensure_labels
from dev_lab.dev.forgerecords import read_named
from dev_lab.dev.forgerequest import (
    UndeclaredRequest,
    declared_request,
    is_full_sha,
    parse_body,
    parse_paths,
    request_body,
    unreproducible,
    unserved,
)
from dev_lab.dev.forgerequesthost import DONE_LABEL
from dev_lab.dev.forgerequestreap import close_superseded
from dev_lab.dev.forgeschedule import load_schedule
from dev_lab.dev.forgestamp import checkout_branch
from dev_lab.dev.forgestatus import head_sha
from dev_lab.dev.forgework import Client, Issue
from dev_lab.dev.hpcaccount.runrequest import assigned_refusal, run_pass
from dev_lab.dev.taskledger import task_of

__all__ = ['RequestRefused', 'body_refusal', 'main', 'publish']

#: The door a refused hand-written request body names.
_BODY_DOOR = (
    'write the body to a UTF-8 file and pass --body-file F (or pipe it: --body-file -), '
    'or open it with `forge request <producer> --sha <sha>`'
)
_FULL_SHA_DOOR = 'supply the full 40-hex commit SHA to --sha (use git rev-parse <ref>)'


class RequestRefused(ValueError):
    """A request no serve host could reproduce; the message names why. Nothing was published."""


def body_refusal(root: Path, body: str, labels: Sequence[str]) -> str | None:
    """Why an issue labeled the request label with *body* would post a request no serve host can read; else ``None``.

    The body is parsed as serve parses it (:func:`~dev_lab.dev.forgerequest.parse_body`, ``parse_paths``), and the
    producer it names is read at its sha (:func:`~dev_lab.dev.forgerequest.declared_request`).
    """
    if load_schedule(root).request_label not in labels:
        return None
    producer, sha = parse_body(body)
    paths = parse_paths(body)
    why = ''
    if not producer or not sha:
        why = 'it names no `producer = "<name>"` and `sha = "<40-hex>"` the serve host can read (a shell dropped '
        why += 'the TOML quotes?)'
    elif '<an unreadable paths list>' in paths:
        why = 'its `paths = [...]` is no TOML array of strings'
    else:
        try:
            declared_request(root, sha, producer, paths)
        except UndeclaredRequest as undeclared:
            why = str(undeclared)
    return (
        f'[forge] REQUEST-BODY-PARSES: the request body is refused before the post: {why}. Door: {_BODY_DOOR}'
        if why
        else None
    )


def publish(
    root: Path,
    client: Client,
    producer: str,
    sha: str,
    *,
    label: str,
    paths: Sequence[str] = (),
    deadline: datetime | None = None,
    seat: str = '',
    run: bool = False,
) -> Issue:
    """Open the request issue for *producer* at *sha*, labeled *label*, once every check passes, until *deadline*.

    At the head of the checked-out branch it names that branch and closes older requests it supersedes there.
    Otherwise it explicitly binds no branch; the provenance stamp identifies only the caller.

    Raises:
        RequestRefused: the SHA is not complete, the producer is undeclared or unsized at the sha,
            origin serves no ref containing it, or it commits no lock.

    """
    if not is_full_sha(sha):
        raise RequestRefused(_FULL_SHA_DOOR)
    sha = sha.lower()
    try:
        declared_request(root, sha, producer, paths)
    except UndeclaredRequest as why:
        raise RequestRefused(str(why)) from None
    if why := unserved(root, sha) or unreproducible(root, sha):
        raise RequestRefused(why)
    if run and (why := assigned_refusal(_record(client), seat, task_of(root), now=datetime.now(UTC))):
        raise RequestRefused(why)  # --run starts the seat's pass: the record must assign it to this task first
    ensure_labels(client, [label, DONE_LABEL])
    ref = checkout_branch(root) if head_sha(root) == sha else ''
    asked = (task_of(root) or '') if seat else ''
    issue = client.issue_create(
        f'request {producer} at {sha[:12]}',
        request_body(producer, sha, paths, deadline=deadline, ref=ref, seat=seat, task=asked),
    )
    add_label(client, issue.number, label)
    try:
        for line in close_superseded(client, issue.number, label) if ref else ():
            emit(f'[request] {line}')
    except ForgeCallFailed as failed:  # published all the same: the next `forge tidy` closes what this did not
        emit(f'[request] #{issue.number} published; closing the requests it supersedes failed: {failed}', err=True)
    return issue


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    fetch: Callable[[Path], None] = fetch_origin,
    run: Callable[[str, str, int], int] = run_pass,
) -> int:
    """``request <producer> --sha <sha> [--seat <account> [--run]]``; 2 refused, 1 the forge failed.

    With ``--run`` the exit is the seat pass's (:func:`dev_lab.dev.hpcaccount.runrequest.run_pass`).
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge request', description=__doc__.splitlines()[0])
    parser.add_argument('producer', help='a name the sha declares under [tool.dev_lab.requests]')
    parser.add_argument('--sha', required=True, help='the 40-hex commit to run it at')
    parser.add_argument(
        '--paths', nargs='+', action='extend', help='producer `tests` only: the test files to run (repeatable)'
    )
    parser.add_argument(
        '--seat', default='', help='a research account assigned to this task: only that seat claims it (`tests` only)'
    )
    parser.add_argument(
        '--run', action='store_true', help='with --seat: then run ONE claim pass of that seat for it (D124(1))'
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.run and not args.seat:
        parser.error('--run starts a research seat pass: name the seat with --seat <account>')
    root = Path.cwd() if cwd is None else cwd
    try:
        fetch(root)
        built = client_for(root, env=dict(os.environ) if env is None else env, transport=transport)
        issue = publish(
            root,
            built,
            args.producer,
            args.sha.lower(),
            label=load_schedule(root).request_label,
            paths=tuple(args.paths or ()),
            seat=args.seat,
            run=args.run,
        )
    except RequestRefused as refused:
        emit(f'[request] refused, nothing published: {refused}', err=True)
        return 2
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as failed:
        emit(f'[request] {failed}', err=True)
        return 1
    emit(f'#{issue.number} {issue.url}')
    return run(args.seat, forge_from_remote(root).repo, issue.number) if args.run else 0


def _record(client: Client) -> str | None:
    """The allocation record's text; ``None`` when there is none."""
    raw = read_named(client, ALLOCATION)
    return None if raw is None else raw.decode('utf-8')


__provenance__ = ('original',)
