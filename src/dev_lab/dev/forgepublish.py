"""``forge request <producer> --sha <sha>`` -- PUBLISH a request only when a serve host could reproduce it.

A request is ONE commit status on a served head (user ruling D525): ``pending`` in ``request/<producer>``, its
description the asker line (:func:`~dev_lab.dev.forgerequestline.request_line`). Asking again overwrites it in place,
so one record stands per (head, producer), never one per push. A producer the sha does not declare, a sha origin
cannot serve, a sha without a lock, or a sha no served ref heads (discovery reads only served heads) would publish
"successfully" and never run: this verb refuses each by name BEFORE the status exists. It fetches origin, reads the
producer at the sha (:func:`~dev_lab.dev.forgerequest.declared_request`, its size included), checks origin serves
the sha, the sha commits its lock and a served ref heads it, and only then posts the status.

``forge request case --sha <sha> --case <id> [--select <a,b>] --seat <account> [--run]`` (PROPOSED, consumer
system-level D9) asks the repository's declared case entry over one case: ``--case``/``--select`` become the
request's paths (:func:`~dev_lab.dev.forgerequest.case_paths`), checked like any other at the sha.

``forge request full --sha <sha> | --pr <N>`` is the one built-in word (:data:`FULL_WORD`): it re-queues a served
head's parts -- an integration commit, or an open PR's head (:mod:`dev_lab.dev.forgerequestfull`) -- so no repository
may declare a producer named ``full``.

A hand-written request issue (``forge issue create --label forge:request``) is refused (:func:`issue_refusal`,
REQUEST-IS-A-STATUS): a request is no issue any more, and no host reads one.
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
from dev_lab.dev.forgerecords import read_named
from dev_lab.dev.forgerequest import (
    CASE,
    TESTS,
    UndeclaredRequest,
    case_paths,
    ci_tests_door,
    declared_request,
    is_full_sha,
    request_context,
    unreproducible,
    unserved,
)
from dev_lab.dev.forgerequestline import request_line
from dev_lab.dev.forgeschedule import load_schedule, served_refs
from dev_lab.dev.forgestatus import CommitStatus, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.hpcaccount.runrequest import assigned_refusal, run_pass
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.taskledger import task_of

__all__ = ['FULL_WORD', 'RequestRefused', 'issue_refusal', 'main', 'publish', 'served_number']

#: The built-in word of ``forge request full``: re-queue a served head's stalled parts.
FULL_WORD = 'full'
#: The door a refused hand-written request issue names.
_ISSUE_DOOR = 'open it with `forge request <producer> --sha <sha>` or `forge try <paths>`'
_FULL_SHA_DOOR = 'supply the full 40-hex commit SHA to --sha (use git rev-parse <ref>)'
_UNSERVED_DOOR = 'push it as the head of a PR into the integration branch (a request rides its PR head, D525)'

_PART_DOOR = (
    '{part} is a part, not a producer: a serve host runs it on every served head unasked (forge queue shows it '
    'waiting); a stalled one is re-queued with forge request full --pr <N> (an open PR head) or --sha <sha>'
)


class RequestRefused(ValueError):
    """A request no serve host could reproduce; the message names why. Nothing was published."""


def issue_refusal(root: Path, labels: Sequence[str]) -> str | None:
    """Why an issue labeled the request label is refused before the post (a request is a status, D525)."""
    if load_schedule(root).request_label not in labels:
        return None
    return (
        '[forge] REQUEST-IS-A-STATUS: a request is no issue any more (D525): it is the `request/<producer>` status '
        f'on its PR head, and no host reads an issue. Door: {_ISSUE_DOOR}'
    )


def served_number(root: Path, client: Client, sha: str) -> int | None:
    """The PR number whose served head is *sha* (``0``: a served head with no PR); ``None`` when no served ref heads it.

    The served refs are the scheduler's own (:func:`~dev_lab.dev.forgeschedule.served_refs`): exactly the heads
    whose statuses a serve host reads for requests.
    """
    rows = served_refs(root, client, load_schedule(root), load_policy(root), say=lambda _line: None)
    return next((number for _ref, at, _kind, _labels, number, _author in rows if at == sha), None)


def publish(
    root: Path,
    client: Client,
    producer: str,
    sha: str,
    *,
    paths: Sequence[str] = (),
    deadline: datetime | None = None,
    seat: str = '',
    run: bool = False,
    key: str = '',
    host: str = '',
) -> CommitStatus:
    """Post the request status for *producer* at *sha* (pending, the asker line), once every check passes.

    ONE ``request/<producer>`` status per head, overwritten in place by a later ask: never a second record. A *key*
    names an ask that is its own job (a compute unit, :func:`~dev_lab.dev.forgerequest.request_context`).

    Raises:
        RequestRefused: the SHA is not complete, the producer is undeclared or unsized at the sha,
            origin serves no ref containing it, it commits no lock, a path cannot be said in the line, or no served
            ref heads it.

    """
    if not is_full_sha(sha):
        raise RequestRefused(_FULL_SHA_DOOR)
    sha = sha.lower()
    if producer == TESTS and (door := ci_tests_door(root)):
        msg = f'the forge CI produces {TESTS} here, so no host request is published: {door}'
        raise RequestRefused(msg)
    if producer.startswith('tests/'):  # a part, never a producer: it is served unasked
        raise RequestRefused(_PART_DOOR.format(part=producer))
    try:
        declared_request(root, sha, producer, paths)
    except UndeclaredRequest as why:
        raise RequestRefused(str(why)) from None
    if why := unserved(root, sha) or unreproducible(root, sha):
        raise RequestRefused(why)
    if run and (why := assigned_refusal(_record(client), seat, task_of(root), now=datetime.now(UTC))):
        raise RequestRefused(why)  # --run starts the seat's pass: the record must assign it to this task first
    if served_number(root, client, sha) is None:
        msg = f'no served ref heads {sha[:12]}, so no serve host would read its request: {_UNSERVED_DOOR}'
        raise RequestRefused(msg)
    try:
        task = (task_of(root) or '') if seat else ''
        line = request_line(client.whoami(), paths, deadline=deadline, seat=seat, task=task, host=host)
    except ValueError as why:
        raise RequestRefused(str(why)) from None
    return status_post(client, sha, context=request_context(producer, key), state='pending', description=line)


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
        '--seat',
        default='',
        help='a research account assigned to this task: only that seat claims it (`tests`, `case`)',
    )
    parser.add_argument('--case', default='', help='producer `case` only: the repository case id to run (PROPOSED D9)')
    parser.add_argument('--select', default='', help='producer `case` only: its selection, comma-separated words')
    parser.add_argument('--host', default='', help='pin it to one host card your forge login publishes')
    parser.add_argument(
        '--run', action='store_true', help='with --seat: then run ONE claim pass of that seat for it (D124(1))'
    )
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == [FULL_WORD]:
        from dev_lab.dev.forgerequestfull import main as full_main  # noqa: PLC0415 -- its own door, imported on use

        return full_main(
            argv[1:], cwd=cwd, env=dict(os.environ) if env is None else env, transport=transport, fetch=fetch
        )
    args = parser.parse_args(argv)
    if args.run and not args.seat:
        parser.error('--run starts a research seat pass: name the seat with --seat <account>')
    if (args.case or args.select) and args.producer != CASE:
        parser.error(f'--case and --select belong to producer {CASE!r}')
    if args.producer == CASE and (args.paths or not args.case):
        parser.error(f'producer {CASE!r} names its case with --case <id> [--select <a,b>], never --paths')
    paths = case_paths(args.case, args.select) if args.producer == CASE else tuple(args.paths or ())
    root = Path.cwd() if cwd is None else cwd
    try:
        fetch(root)
        built = client_for(root, env=dict(os.environ) if env is None else env, transport=transport)
        posted = publish(
            root,
            built,
            args.producer,
            args.sha.lower(),
            paths=paths,
            seat=args.seat,
            run=args.run,
            host=args.host,
        )
        number = served_number(root, built, args.sha.lower()) if args.run else 0
    except RequestRefused as refused:
        emit(f'[request] refused, nothing published: {refused}', err=True)
        return 2
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as failed:
        emit(f'[request] {failed}', err=True)
        return 1
    emit(f'{posted.context} pending at {args.sha.lower()[:12]}: {posted.description}')
    return run(args.seat, forge_from_remote(root).repo, number or 0) if args.run else 0


def _record(client: Client) -> str | None:
    """The allocation record's text; ``None`` when there is none."""
    raw = read_named(client, ALLOCATION)
    return None if raw is None else raw.decode('utf-8')


__provenance__ = ('original',)
