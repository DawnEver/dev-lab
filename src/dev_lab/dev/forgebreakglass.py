"""``forge breakglass open|close|ack|status|follow|audit``, ``forge pr breakglass <N> --reason "..."``: the client.

The client half of :mod:`dev_lab.ops.breakglass`. A WAVE opens on a ``breakglass.wave`` consent credential the USER
granted. ``open --hours H --max-merges N`` grants it AND opens in ONE call (the code lives one 30-second TOTP step, so
a second command would spend its window): it warms, says READY and waits for the code in ``--code-from FILE`` (default
:func:`dev_lab.ops.consent.client.code_file` ``("breakglass")``; ``--code`` was removed 2026-12-08) -- and ONLY after
``open --preflight --hours H --max-merges N`` was green: it proves, with no code, that the consent issuer and this
server answer -- the server judging the
bounds by the very ceilings ``open`` judges (``max_merges_max``, ``wave_ceiling``) -- (a host key never enrolled is
named with its ``devhost enroll`` door) and writes the receipt the code call needs
(:func:`dev_lab.ops.consent.client.preflight`); on it the code is sent FIRST, and without one for the same
hours and max-merges it is refused unspent. Unnamed, ``--hours`` and ``--max-merges`` are a week and a thousand merges
(:data:`dev_lab.ops.config.WAVE_HOURS` / ``WAVE_MERGES``, D495). ``open --via telegram`` asks no code: the user
taps Approve on the message the consent issuer posts (PROPOSED, :mod:`dev_lab.ops.consent.tap`), then it opens.
``open --credential <id>`` opens on one already granted
(``python -m dev_lab.ops.consent grant <request.json>``) from the consent state directory. Inside the wave
``pr breakglass`` merges with no code -- the server sends ONE summary of what actually merged when the wave ends.
``pr breakglass N1 N2 ... --queue`` merges in order, each head first caught up with integration
(:mod:`dev_lab.dev.prcatchup`), stopping at the first PR that does not merge. ``pr breakglass N --at <sha>`` lands
that ancestor of the head instead (v1 #3315: integration moves every few minutes, so the commit a review judged is
rarely the head at wave time): the gates judge *sha*, the server pushes a merge of it recording ``Landed: <sha>``, and
the PR stays OPEN with the later commits on its branch (:func:`_landed_at`). ``close`` ends the wave early;
``ack [ID]`` records who acknowledged an audit report (no code; it never blocks a wave). ``audit`` asks no server:
read-only, it lists every ``merged`` comment whose head its target branch does not hold
(:mod:`dev_lab.dev.breakglassaudit`).

ONLY THE INTEGRATOR OPENS BREAK-GLASS (the seat goal, 2026-12-03): ``breakglass open`` (its preflight included) and
``pr breakglass`` refuse a session that does not hold the integrator role -- proved by a consent credential, never
self-claimed (:func:`dev_lab.dev.hpcaccount.session.roles`) -- naming the seat's door: mark the PR ready; the
integrator lands it.

The endpoint is the machine file's ``[breakglass]`` table (``endpoint = "<account>@<host>"``, optional
``identity = "<ssh key path>"``); every request is one JSON line over ``ssh -T``
(:func:`dev_lab.ops.consent.door.endpoint_send`, the consent client's one transport). The client holds no secret and
cannot authorize itself. A PR's head is pinned: one that moved after it was shown is refused server side.

A FAILED SEND IS NAMED AND RETRIED ONCE (hosts-config #149/#150, 2026-12-04: a merge sent while the wave tick held
the server's role lock crashed it, and the client said "unreachable"). Status 255 is the transport (unreachable);
any other failure is the server's, said by its traceback's last line (:func:`failure`). An IDEMPOTENT request
(``status``, the preflight, ``close``, and a ``merge`` while the forge still holds its PR unmerged -- the forge's PR
state is the merge's dedup) is sent again once after a short backoff through the family's retry door
(:func:`dev_lab.dev.netverb.run_network_verb`, NETWORK-RETRY-THEN-REPORT); ``open`` (it spends its credential),
``promote`` (it counts a wave merge) and ``ack`` are sent once. A merge the forge holds merged after a failed send
is MERGED, naming the wave audit to read.
"""

from __future__ import annotations

import argparse
import getpass
import json
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.config import section
from lab_commons.log import emit

from dev_lab.dev import prcatchup, sessionprs, walls
from dev_lab.dev.consentguard import state_dir
from dev_lab.dev.forge import forge_from_remote
from dev_lab.dev.forgecarry import DocsOnly, equivalent
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX
from dev_lab.dev.forgedraft import mark_ready
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgegates import Wall, counts_as_verdict
from dev_lab.dev.forgepause import paused, refusal
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.forgework import Client, PullRequest
from dev_lab.dev.hpcaccount.session import INTEGRATOR, roles
from dev_lab.dev.netverb import Attempt, run_network_verb
from dev_lab.dev.prcatchup import CatchUp, CatchUpError
from dev_lab.ops.breakglassfollow import parse as follow_report
from dev_lab.ops.config import WAVE_HOURS, WAVE_MERGES
from dev_lab.ops.consent.client import await_code, code_file, grant, preflight
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import RECEIPT_FRESH_S, SSH_FAILED, Send, endpoint_send, reached, receipt_path
from dev_lab.ops.consent.relay import relay_dir
from dev_lab.ops.consent.tapgrant import TELEGRAM, tap_grant
from dev_lab.ops.installunits import UPGRADE_NOW
from dev_lab.ops.request import BOUNDS_JUDGED, server_version
from dev_lab.ops.totp import STEP, write_private

__all__ = ['TABLE', 'carry_catch_up', 'failure', 'merge_main', 'promote_trunk', 'retrying', 'wave_main']

_GIT: Final = shutil.which('git') or 'git'

#: The machine-file table naming the endpoint.
TABLE: Final = 'breakglass'


def _endpoint(table: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    found = section(TABLE) if table is None else table
    if not found.get('endpoint'):
        emit(f'[breakglass] the machine file has no [{TABLE}] endpoint = "<account>@<host>"', err=True)
        return None
    return found


#: The transport status (and exit code) of a refusal.
_REFUSED: Final = 2

#: The wave verbs sent again after a failed send: nothing they do is spent or counted twice (a merge: see
#: :meth:`_Door.merge`). ``open`` spends its credential, ``ack`` records once: each is sent once.
_IDEMPOTENT: Final = frozenset({'status', 'close', 'follow'})
#: Attempts per idempotent send (one retry) and the pause before the retry: long enough for a crashed request's
#: cause to pass (a role lock a wave tick held), short enough not to stall a queue.
_ATTEMPTS: Final = 2
_BACKOFF_S: Final = 5.0
#: The first line of a Python traceback: the serve verb crashed, and its last line is the exception.
_TRACEBACK: Final = 'Traceback (most recent call last):'


def failure(status: int, said: str) -> str:
    """What a send that neither answered (0) nor was refused (2) means: the transport's, or the server's failure.

    255 is ssh's own status (and the https door's for a transport failure): the server was unreachable. Any other
    status is the serve verb's: it ran and failed; a traceback is named by its LAST line, the exception.
    """
    text = said.strip()
    if status == SSH_FAILED:
        return f'the break-glass server was unreachable (status {status}){f": {text}" if text else ""}'
    if _TRACEBACK in text:
        text = text.splitlines()[-1].strip()
    return f'the break-glass server failed (status {status}){f": {text}" if text else ""}'


def retrying(send: Send, *, again: Callable[[], bool] = lambda: True,
             sleep: Callable[[float], None] = time.sleep) -> Send:  # fmt: skip
    """*send*, sent once more after a failure that is neither an answer nor a refusal, while *again* says so.

    Through :func:`dev_lab.dev.netverb.run_network_verb` (NETWORK-RETRY-THEN-REPORT): one retry after
    :data:`_BACKOFF_S`, never on a refusal or a failure its table says no retry changes. *again* is asked right
    before the retry (a merge: whether the forge still holds the PR unmerged). A retry that fails too is REPORTED.
    """

    def wrapped(table: Mapping[str, Any], request: dict[str, Any]) -> tuple[int, str]:
        action = str(request.get('action', '?'))

        def once(argv: list[str], **_bounds: object) -> subprocess.CompletedProcess[str]:
            status, said = send(table, request)
            return subprocess.CompletedProcess(argv, status, stdout=said, stderr='')

        def before_retry(attempt: Attempt) -> bool:
            if attempt.returncode == _REFUSED or not again():
                return False
            emit(f'[breakglass] {action}: {failure(attempt.returncode, attempt.output)}; '
                 f'retrying once in {_BACKOFF_S:g} s', err=True)  # fmt: skip
            return True

        report = run_network_verb(('breakglass', action), attempts=_ATTEMPTS, backoff_s=_BACKOFF_S, sleep=sleep,
                                  before_retry=before_retry, run=once)  # fmt: skip
        last = report.attempts[-1]
        if report.attempt_count > 1 and not report.ok:
            emit(f'[breakglass] {action}: the retry failed too -- {report.remedy}', err=True)
        return last.returncode, last.output

    return wrapped


#: The consent action a wave opens on.
WAVE: Final = 'breakglass.wave'

#: Grants a request file into a credential file (:func:`dev_lab.ops.consent.client.grant`).
Grant = Callable[..., Path]
#: Grants a request on the user's Telegram press: ``(credential file, approver)`` (:func:`.tapgrant.tap_grant`).
Tap = Callable[..., tuple[Path, str]]
#: Proves a request can be granted and writes its receipt (:func:`dev_lab.ops.consent.client.preflight`).
Preflight = Callable[..., Path]


def _integrator_or_refuse(verb: str) -> bool:
    """Whether this session holds the integrator role (:func:`roles`); if not, say the refusal and the seat's door."""
    if INTEGRATOR in roles():
        return True
    emit(
        f'[breakglass] {verb} belongs to the integrator alone and this session does not hold the {INTEGRATOR} role (a '
        'consent credential: python -m dev_lab.dev.hpcaccount.session status). A seat lands by its own door: mark '
        'the PR ready (`python -m dev_lab.dev.forge pr ready <n>`); the integrator lands it',
        err=True,
    )
    return False


def _wave_request(hours: float | str, max_merges: int | str) -> dict[str, Any]:
    """The grant request of one wave; its subject is a free label (the wave redeems with ``subject=None``)."""
    subject = f'break-glass wave by {getpass.getuser()}@{socket.gethostname()}'
    return {'action': WAVE, 'subject': subject, 'params': {'max_merges': max_merges, 'hours': hours}}


def _refuse_open(held: Path) -> int:
    ready = json.dumps(_wave_request('<H>', '<N>'))
    emit(
        f"[breakglass] open needs the user's code or a granted {WAVE} credential ({held} is not one). The code lives "
        f'about {STEP} s, so spend it in ONE call after a green preflight: python -m dev_lab.dev.forge breakglass '
        'open --preflight --hours <H> --max-merges <N>, then start open --hours <H> --max-merges <N> in the '
        'background and ask for the code when it says READY (preferred: starting the client costs more than the code '
        f'lives). Or grant first -- write {ready} to <request.json>, run python -m dev_lab.ops.consent grant '
        '<request.json>, ask for the code when it says READY, then open --credential <id>',
        err=True,
    )
    return 2


#: The wave limits a server older than the bounds check enforces itself: at most a day and at most 100 merges.
CLAMPED_WAVE_HOURS: Final = 24.0
CLAMPED_WAVE_MERGES: Final = 100
#: Said by preflight, recorded in its receipt and said again by ``open --code`` when the wave is clamped.
CLAMPED: Final = (
    f'the server predates the bounds check: it judges only the old limits (<={CLAMPED_WAVE_HOURS:g} h, '
    f'<={CLAMPED_WAVE_MERGES} merges); the wave is clamped to them'
)


def _clamped(args: argparse.Namespace) -> tuple[float, int]:
    """The wave bounds within the old limits: an unnamed bound becomes its limit; a named one above it is refused."""
    above = [f'{name} {asked:g} > {limit:g}' for name, asked, limit in
             (('--hours', args.hours, CLAMPED_WAVE_HOURS), ('--max-merges', args.max_merges, CLAMPED_WAVE_MERGES))
             if asked is not None and asked > limit]  # fmt: skip
    if above:
        msg = (
            f'no code asked: {CLAMPED}, but you asked for more ({", ".join(above)}): ask within them, or upgrade '
            f'the server so it judges the newer ceilings (its upgrade timer follows the branch; now: `{UPGRADE_NOW}`)'
        )
        raise ConsentRefused(msg)
    hours = CLAMPED_WAVE_HOURS if args.hours is None else args.hours
    return hours, CLAMPED_WAVE_MERGES if args.max_merges is None else args.max_merges


def _preflight(args: argparse.Namespace, config: Mapping[str, Any], send: Send, home: Path | None,
               preflight_: Preflight) -> int:  # fmt: skip
    """``open --preflight``: the consent issuer and this server answer, with no code; the receipt the code needs.

    A server older than the bounds check judges only the old limits itself, so the wave is clamped to them
    (:func:`_clamped`) and the receipt records it. *send* is already :func:`retrying`: a status read is idempotent.
    """
    hours, merges = _bounds(args)
    try:
        said = _status_said(send, config, hours, merges)
        clamped = BOUNDS_JUDGED not in said  # an old server ignores params: it enforces only the old limits
        if clamped:
            hours, merges = _clamped(args)
            emit(f'[breakglass] {CLAMPED} (dev-lab {server_version(said)} there): {hours:g} h, {merges} merges')
        request = _wave_request(hours, merges)
        receipt = preflight_(request, checks=[], home=home)
        if clamped:
            stamp = json.loads(Path(receipt).read_text(encoding='utf-8'))
            write_private(Path(receipt), json.dumps(stamp | {'clamped': CLAMPED}) + '\n')
    except (ConsentRefused, OSError, ValueError) as refused:
        emit(f'[breakglass] preflight refused, ask the user for no code: {refused}', err=True)
        return 2
    emit(f'[breakglass] preflight green: start the warm client FIRST, in the background -- python -m dev_lab.dev.forge '
         f'breakglass open --hours {hours:g} --max-merges {merges} -- and only when it says READY ask the user for '
         f'the code and write it to {code_file("breakglass")}: it is sent the moment it lands (starting '
         f"the client costs more than the code's {STEP} s). Receipt: {RECEIPT_FRESH_S:.0f} s")  # fmt: skip
    return 0


def _bounds(args: argparse.Namespace) -> tuple[float, int]:
    """The wave bounds asked; an unnamed one is the D495 default."""
    return (WAVE_HOURS if args.hours is None else args.hours,
            WAVE_MERGES if args.max_merges is None else args.max_merges)  # fmt: skip


def _status_said(send: Send, config: Mapping[str, Any], hours: float, merges: int) -> str:
    """The server's ``status`` answer to the asked bounds; :class:`ConsentRefused` naming why when not 0."""
    status, said = reached(send, 'the break-glass server')(
        config, {'action': 'status', 'params': _wave_request(hours, merges)['params']}
    )
    if status != 0:
        cause = said if status == _REFUSED else failure(status, said)
        msg = f'no code asked: the break-glass server answered {status}: {cause}'
        raise ConsentRefused(msg)
    return said


def _code_bounds(args: argparse.Namespace, home: Path | None) -> tuple[float, int]:
    """``open`` bounds on a code: a fresh clamped receipt supplies the unnamed ones; its clamp line is said again."""
    hours, merges = _bounds(args)
    path = receipt_path(WAVE, _wave_request(0, 0)['subject'], home=home)
    try:
        stamp = json.loads(path.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return hours, merges
    if not isinstance(stamp, dict) or 'clamped' not in stamp:
        return hours, merges
    receipt = cast('dict[str, Any]', stamp)
    held = cast('dict[str, Any]', receipt.get('params') or {})
    hours = float(held.get('hours', hours)) if args.hours is None else args.hours
    merges = int(held.get('max_merges', merges)) if args.max_merges is None else args.max_merges
    emit(f'[breakglass] {receipt["clamped"]}: sending {hours:g} h, {merges} merges')
    return hours, merges


def _granted(
    args: argparse.Namespace, home: Path | None, grant_: Grant, tap_: Tap, sleep: Callable[[float], None] = time.sleep
) -> dict[str, Any] | None:
    """Grant the wave on the user's code; the credential, or ``None`` (refused, said) before anything opens."""
    request = state_dir(home) / 'breakglass-wave-request.json'
    request.parent.mkdir(parents=True, exist_ok=True)
    wave = _wave_request(*(_bounds(args) if args.via else _code_bounds(args, home)))
    request.write_text(json.dumps(wave), encoding='utf-8')
    try:
        if args.via:
            written, _approver = tap_(wave, home=home)
        else:
            code = await_code(Path(args.code_from) if args.code_from else code_file('breakglass'), who='breakglass',
                              relay=relay_dir(home), about=f"{WAVE} {wave['subject']}", sleep=sleep)  # fmt: skip
            written = grant_(request, code=code, home=home)
    except (ConsentRefused, OSError, ValueError) as refused:
        emit(f'[breakglass] the {WAVE} grant was refused, nothing opened: {refused}', err=True)
        return None
    return json.loads(Path(written).read_text(encoding='utf-8'))


def _answer(send: Send, table: Mapping[str, Any], request: dict[str, Any]) -> int:
    """Send *request*; the server's words, then -- on a refusal or a failure -- ONE outcome line, last, naming why.

    The ssh answer of a refusal is the server's stdout and stderr joined, its notices (a config-load warning) before
    the ``refused:`` line; the outcome line lifts that refusal out so it is never lost behind them. Any other status
    is named by :func:`failure` (unreachable, or the server's own exception), never as a refusal.
    """
    status, said = send(table, request)
    if status in {0, _REFUSED}:
        emit(said, err=status != 0)
    if status == _REFUSED:
        lines = said.strip().splitlines()
        cause = next((line for line in reversed(lines) if line.startswith('refused:')), lines[-1] if lines else '')
        emit(f'[breakglass] {request["action"]} REFUSED: {cause or "the server gave no cause"}', err=True)
    elif status != 0:
        emit(f'[breakglass] {request["action"]} NOT DONE: {failure(status, said)}', err=True)
    if status == 0 and request['action'] == 'status':
        _follow_wall(said)
    return {0: 0, 2: 2}.get(status, 1)


def _follow_wall(said: str) -> None:
    """Name the server's follow wall (:mod:`dev_lab.ops.breakglassfollow`), or that the server predates the report."""
    found = follow_report(said)
    if found is None:
        emit(f'[breakglass] FOLLOW-UNREPORTED: the server (dev-lab {server_version(said)}) predates the follow report, '
             f'so its lag is unknown here. Door: upgrade it once on the host (`{UPGRADE_NOW}`); every later follow '
             'is then readable and re-runnable here (`breakglass status|follow`)', err=True)  # fmt: skip
    elif found.get('wall'):
        emit(f'[breakglass] {found["wall"]}', err=True)


def wave_main(
    argv: Sequence[str] | None = None,
    *,
    table: Mapping[str, Any] | None = None,
    send: Send = endpoint_send,
    home: Path | None = None,
    grant_: Grant = grant,
    tap_: Tap = tap_grant,
    preflight_: Preflight = preflight,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """``breakglass open|close|ack|status|follow``: exit 0 done, 2 refused, 1 the server failed or could not be reached.

    ``status`` also names the server's upgrade-follow wall; ``follow`` starts the server's declared follow unit.
    ``status`` (and the preflight's), ``close`` and ``follow`` are retried once (:func:`retrying`); ``open`` and
    ``ack`` never.
    ``audit`` asks no server: it is :mod:`dev_lab.dev.breakglassaudit`, read-only.
    """
    if (asked := list(sys.argv[1:] if argv is None else argv))[:1] == ['audit']:
        from dev_lab.dev import breakglassaudit  # noqa: PLC0415 -- 5 s of imports only `audit` reads (2026-12-05)

        return breakglassaudit.main(asked[1:])
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.forge breakglass', description=__doc__.splitlines()[0], allow_abbrev=False
    )
    parser.add_argument('action', choices=('open', 'close', 'ack', 'status', 'follow', 'audit'))
    parser.add_argument('id', nargs='?', default='', help='ack: the wave (default: the oldest unacknowledged)')
    parser.add_argument('--credential', default='', help='open: the id of the breakglass.wave credential granted')
    parser.add_argument('--preflight', action='store_true', help='open: prove, with no code, that the code can succeed')
    parser.add_argument('--code-from', default='', metavar='FILE',
                        help='open: start warm, say READY, send the code once written to FILE (default: '
                             f'{code_file("breakglass")})')  # fmt: skip
    parser.add_argument('--via', choices=(TELEGRAM,), default=None,
                        help='open: no code; the user taps Approve in Telegram (PROPOSED)')  # fmt: skip
    parser.add_argument('--hours', type=float, default=None, help='open: the wave window in hours (D495: a week)')
    parser.add_argument('--max-merges', type=int, default=None, help='open: the merge cap of the wave (D495)')
    args = parser.parse_args(argv)
    if (args.action == 'open' and not _integrator_or_refuse('breakglass open')) or (config := _endpoint(table)) is None:
        return _REFUSED
    if args.action == 'open' and args.preflight:
        return _preflight(args, config, retrying(send, sleep=sleep), home, preflight_)
    request: dict[str, Any] = {'action': args.action}
    if args.action == 'open':
        if args.via or not args.credential:  # READY, then the user's code: the one call that grants and opens
            if (credential := _granted(args, home, grant_, tap_, sleep)) is None:
                return 2
            request['credential'] = credential
        else:
            held = state_dir(home) / f'{args.credential}.json'
            if not held.is_file():
                return _refuse_open(held)
            request['credential'] = json.loads(held.read_text(encoding='utf-8'))
    if args.action == 'ack':
        request |= {'id': args.id, 'by': f'{getpass.getuser()}@{socket.gethostname()}'}
    return _answer(retrying(send, sleep=sleep) if args.action in _IDEMPOTENT else send, config, request)


def promote_trunk(
    root: Path, sha: str, reason: str, *, table: Mapping[str, Any] | None = None, send: Send = endpoint_send
) -> int:
    """``integrate promote <sha> --breakglass --reason R``: the wave's server fast-forwards the trunk; exit 0/2/1.

    The server decides everything (open wave, served repo, *sha* on integration, a fast-forward) and pushes as the
    break-glass identity; this client holds no credential that could move the trunk itself.
    """
    if (config := _endpoint(table)) is None:
        return 2
    repo = forge_from_remote(root).identity
    emit(f'BREAK-GLASS PROMOTE {repo} trunk -> {sha}')
    return _answer(send, config, {'action': 'promote', 'repo': repo, 'sha': sha, 'reason': reason})


def _no_judge(_root: Path, _client: Client, _pull: PullRequest) -> Sequence[str]:
    return ()


def lift_draft(client: Client, number: int, root: Path) -> PullRequest:
    """Mark draft PR *number* ready reading no ready judge: break-glass is the door past PR-HEAD-IS-CURRENT too."""
    return mark_ready(client, number, root=root, judge=_no_judge)


def merge_main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    client: Client | None = None,
    table: Mapping[str, Any] | None = None,
    send: Send = endpoint_send,
    gates: Callable[[Path, Client, PullRequest], Sequence[Wall]] | None = None,
    catch_up: Callable[..., CatchUp] = prcatchup.catch_up,
    carry: Callable[[Path, Client, str, str], tuple[str, ...]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """``pr breakglass N [N...] --reason R [--queue]``: merge inside the open wave; exit 0 merged or was, 2 refused.

    An open PR meets *gates* first -- the landing gate as break-glass asks it (admission, never the tests
    nor frozen files, which promotion judges, D82; :func:`dev_lab.dev.forgelanding.breakglass_landing`, when *gates*
    is not given), the same for ``--queue``:
    each refusal is shown and recorded, and nothing is sent. ``--queue`` merges the PRs in order, each head first
    caught up with integration (:mod:`dev_lab.dev.prcatchup`), so a landing never makes the next one conflict; the
    queue stops at the first PR that does not merge, naming it. 1 is a server that failed or was unreachable, after
    the one retry a merge the forge still holds unmerged gets (:func:`retrying`).
    """
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.forge pr breakglass', description='merge PRs inside the open break-glass wave'
    )
    parser.add_argument('numbers', type=int, nargs='+', metavar='N')
    parser.add_argument('--reason', required=True, help='why the forge merge flow cannot be used; kept in the history')
    parser.add_argument(
        '--queue', action='store_true', help='merge in order, each head first caught up with integration'
    )
    parser.add_argument(
        '--one-source', action='append', default=[], metavar='GLOB',
        help=f'with --queue: a conflicted path also taken from integration (beside {", ".join(prcatchup.ONE_SOURCE)})',
    )  # fmt: skip
    parser.add_argument('--at', default='', metavar='SHA',
                        help="land this ancestor of the PR head (the reviewed commit); the PR stays open")  # fmt: skip
    args = parser.parse_args(argv)
    if len(args.numbers) > 1 and not args.queue:
        parser.error('several PRs merge only as a queue: add --queue')
    if args.at and (args.queue or len(args.numbers) > 1):
        parser.error('--at names one commit of one PR: drop --queue and merge that PR alone')
    if not _integrator_or_refuse('pr breakglass'):
        return _REFUSED
    if (config := _endpoint(table)) is None:
        return 2
    root = Path.cwd() if cwd is None else cwd
    client = client or client_for(root)
    if (stop := paused(client)) is not None:  # D132: the landing pause, refused before anything is sent
        emit(f'[breakglass] REFUSED: {refusal(stop)}', err=True)
        return 2
    if gates is None:
        from dev_lab.dev import forgelanding  # noqa: PLC0415 -- 4 s of imports, read only when a merge is gated

        gates = forgelanding.breakglass_landing
    door = _Door(root, client, config, send, gates, args.reason, sleep, args.at)
    for number in args.numbers:
        sources = (*prcatchup.ONE_SOURCE, *args.one_source)
        catching = _CatchUp(catch_up, sources, carry or carry_catch_up) if args.queue else None
        if code := door.merge(number, catching):
            if args.queue:
                emit(f'[breakglass] the queue stopped at #{number}; the rest are unmerged', err=True)
            return code
    return 0


@dataclass(frozen=True)
class _CatchUp:
    run: Callable[..., CatchUp]
    one_source: tuple[str, ...]
    carry: Callable[[Path, Client, str, str], tuple[str, ...]]


@dataclass(frozen=True)
class _Door:
    """One ``pr breakglass`` invocation's fixed parts: where, which forge, which wave server, which gates, why."""

    root: Path
    client: Client
    config: Mapping[str, Any]
    send: Send
    gates: Callable[[Path, Client, PullRequest], Sequence[Wall]]
    reason: str
    sleep: Callable[[float], None] = time.sleep
    #: ``--at``: the head's ancestor that lands instead of the head (``''``: the head).
    at: str = ''

    def merge(self, number: int, catching: _CatchUp | None) -> int:
        """Merge PR *number* (caught up first when *catching*); exit 0 merged or was, 2 refused, 1 unreachable."""
        root, client = self.root, self.client
        pull = client.pr_view(number)
        repo = forge_from_remote(root).identity  # host/owner/name: never typed, never ambiguous across forges
        if pull.merged:  # the wave sweep (or anyone) landed it: done, nothing to merge, never a refusal
            merged = pull.merge_sha or '(no merge sha reported)'
            emit(f'[breakglass] {repo}#{pull.number} is already merged as {merged}')
            return 0
        if pull.state != 'open':  # closed unmerged: its owner's "do not land", which nothing reopens
            emit(
                f'[breakglass] {repo}#{pull.number} was closed unmerged; a refused PR is not reopened -- open a new '
                f'one from its branch: python -m dev_lab.dev.forge pr create --head {pull.head} --base {pull.base} '
                f'--title "{pull.title}", then pr breakglass <new N>',
                err=True,
            )
            return 2
        at = _landed_at(root, pull, self.at) if self.at else ''  # None: refused, said
        refusals = () if at is None else self.gates(root, client, replace(pull, head_sha=at) if at else pull)
        if at is None or refusals:
            for wall in refusals:
                emit(wall.text(), err=True)
                walls.refused_text(root, wall.text(), reason='forge pr breakglass', rule=wall.rule)
            return 2
        if pull.draft:  # the forge cannot merge a draft, and the ready judge is a gate break-glass exists to pass
            pull = lift_draft(client, pull.number, root)
            emit(f'[breakglass] {repo}#{pull.number} was a draft: marked ready by break-glass, no ready judge read')
        head = pull.head_sha
        if catching is not None and (head := self._caught_up(repo, pull, catching)) is None:
            return 2
        emit(f'BREAK-GLASS {repo}#{pull.number} [{pull.state}] {pull.title}: {pull.head} -> {pull.base} at '
             f'{at or head}')  # fmt: skip
        request = {'action': 'merge', 'repo': repo, 'pr': pull.number, 'head': head, 'reason': self.reason}
        if at:  # the PR stays open, so the forge cannot say whether it landed: the server's re-read branch says
            status, said = self.send(self.config, request | {'at': at})
            return self._landed(repo, pull.number, at, status, said)
        send = retrying(self.send, again=lambda: self._merged(pull.number) is None, sleep=self.sleep)
        status, said = send(self.config, request)
        return self._outcome(repo, pull.number, status, said)

    def _landed(self, repo: str, number: int, at: str, status: int, said: str) -> int:
        """Say ``LANDED`` (the PR stays open) on the server's ok, else ``NOT LANDED`` with its cause; exit 0, 2 or 1.

        Never re-sent: with the PR open, nothing on the forge dedups a second merge of *at*.
        """
        if status == 0:
            emit(f'[breakglass] LANDED {repo}#{number} at {at[:12]}: {said}; the PR stays open with its later commits')
            return 0
        cause = (said or 'the server gave no cause') if status == _REFUSED else failure(status, said)
        emit(f'[breakglass] NOT LANDED {repo}#{number} at {at[:12]}: {cause}', err=True)
        return _REFUSED if status == _REFUSED else 1

    def _merged(self, number: int) -> PullRequest | None:
        """PR *number* when the forge holds it merged; ``None`` when it does not, or cannot say (never re-sent then)."""
        try:
            landed = self.client.pr_view(number)
        except ForgeCallFailed:
            return None
        return landed if landed.merged else None

    def _outcome(self, repo: str, number: int, status: int, said: str) -> int:
        """Say ``MERGED`` with the sha the forge holds, else ``NOT MERGED`` with its cause; exit 0, 2 or 1.

        G-BG-BRANCH-GONE: a send once printed its header and no outcome. The forge is the judge: a server ``ok`` the
        forge does not hold merged is refused too, so nothing downstream treats the head as landed -- and a server
        that failed after the forge merged it is MERGED, naming the wave audit that may lack it.
        """
        landed = None if status == _REFUSED else self._merged(number)
        if landed is not None:
            if status != 0:
                emit(f'[breakglass] {failure(status, said)} -- after the forge merged {repo}#{number}, so its wave '
                     'may not record this merge: read it with `python -m dev_lab.dev.forge breakglass status`',
                     err=True)  # fmt: skip
            how = said if status == 0 else 'the forge holds it merged'
            emit(f'[breakglass] MERGED {repo}#{number} as {landed.merge_sha[:12]}: {how}')
            sessionprs.ended(forge_from_remote(self.root), number)  # TASK-HEARS-ITS-FORGE-EVENTS
            return 0
        if status == 0:
            cause = f'the server answered {said or "(nothing)"!r} but the forge still holds it open'
        elif status == _REFUSED:
            cause = said or 'the server gave no cause; read its audit with `forge breakglass status`'
        else:
            cause = failure(status, said)
        emit(f'[breakglass] NOT MERGED {repo}#{number}: {cause}', err=True)
        return _REFUSED if status in {0, _REFUSED} else 1

    def _caught_up(self, repo: str, pull: PullRequest, catching: _CatchUp) -> str | None:
        """*pull*'s head caught up with its base (:func:`dev_lab.dev.prcatchup.catch_up`), or ``None``: refused."""
        try:
            done = catching.run(self.root, pull.head, pull.head_sha, pull.base, one_source=catching.one_source)
        except CatchUpError as failed:
            emit(f'[breakglass] {repo}#{pull.number} could not catch up with {pull.base}: {failed}', err=True)
            return None
        if done.conflicts:
            rule = prcatchup.STOPS_ON_A_CODE_CONFLICT
            text = (
                f'{rule}: {repo}#{pull.number} ({pull.head}) conflicts with {pull.base} on '
                f'{", ".join(done.conflicts)}\n  Door: resolve it on its head (`forge sync` in its checkout), push, '
                f'then re-queue from #{pull.number}'
            )
            emit(text, err=True)
            walls.refused_text(self.root, text, reason='forge pr breakglass --queue', rule=rule)
            return None
        if done.sha != pull.head_sha:
            taken = f' ({", ".join(done.taken)} taken from {pull.base})' if done.taken else ''
            emit(f'[breakglass] {repo}#{pull.number}: {pull.base} merged into {pull.head} as {done.sha}{taken}')
            carried = catching.carry(self.root, self.client, pull.head_sha, done.sha)
            said = f'carried {", ".join(carried)} from {pull.head_sha[:12]}' if carried else 'carried no verdict'
            emit(f'[breakglass] {repo}#{pull.number}: {said} (forgecarry.equivalent)')
        return done.sha


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                          check=False, timeout=120)  # fmt: skip


def _landed_at(root: Path, pull: PullRequest, at: str) -> str | None:
    """``--at``: *at* as a full sha when it is the head or an ancestor of it, else ``None``.

    Never collapsed to ``''`` when it IS the head: the PR's forge merge lands whatever head the forge holds by then
    (v1 #3364 landed a commit pushed after the review), so a named sha always takes the exact path (a merge commit
    of THAT sha, :func:`dev_lab.ops.breakglassforge.merge_at`).

    ``None`` is refused, and said with its door.

    The PR head is fetched (``refs/pull/<n>/head``, through the retry door) only when this checkout lacks a commit.
    """

    def full() -> str:
        return _git(root, 'rev-parse', '--verify', '--quiet', f'{at}^{{commit}}').stdout.strip()

    held = _git(root, 'cat-file', '-e', f'{pull.head_sha}^{{commit}}').returncode == 0
    if not (sha := full()) or not held:
        run_network_verb(['git', 'fetch', '--quiet', 'origin', f'refs/pull/{pull.number}/head'], cwd=root)
        sha = full()
    head = pull.head_sha[:12]
    if not sha:
        emit(f'[breakglass] --at {at} names no commit this checkout or #{pull.number} head {head} holds. Door: name a '
             f'commit of its branch (git log {head}), full or abbreviated', err=True)  # fmt: skip
        return None
    if _git(root, 'merge-base', '--is-ancestor', sha, pull.head_sha).returncode != 0:
        emit(f'[breakglass] {sha[:12]} is not an ancestor of #{pull.number} head {head}: --at lands only a commit the '
             f'PR holds. Door: name a commit of its branch (git log {head}), or push the reviewed one to it',
             err=True)  # fmt: skip
        return None
    return sha


def carry_catch_up(root: Path, client: Client, head: str, caught_up: str) -> tuple[str, ...]:
    """Post *head*'s success verdicts on its catch-up *caught_up* when they carry; the contexts posted.

    They carry when :func:`dev_lab.dev.forgecarry.equivalent` holds -- no changed path, integration's included,
    reaches a test file -- and each is re-posted naming *head* (:meth:`dev_lab.dev.forgecarry.DocsOnly.post`).
    """
    verdicts = [one for one in status_list(client, head) if counts_as_verdict(one)]
    if not verdicts or not equivalent(root, head, caught_up):
        return ()
    for one in verdicts:
        DocsOnly(head, one).post(client, caught_up, one.context.removeprefix(CONTEXT_PREFIX))
    return tuple(one.context for one in verdicts)


__provenance__ = ('original',)
