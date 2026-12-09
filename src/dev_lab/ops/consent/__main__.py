"""``python -m dev_lab.ops.consent preflight|grant <request.json>`` | ``receipts|plan|recover|certify``: consent.

``preflight <request.json>`` proves, with no code, that the request's grant can succeed and writes its receipt
(:func:`dev_lab.ops.consent.client.preflight`); exit 0 green -- only then is the user asked for the code -- 2 naming
the blocker. ``grant`` without a fresh receipt of the same request is refused before any
network call; with one it sends the code FIRST, re-running the preflight only to report a refusal (the receipt
stands :data:`dev_lab.ops.consent.door.RECEIPT_FRESH_S`).
``receipts`` lists the fresh receipts -- a lone request's and a plan's green preflight, with the seconds it still
stands: exit 0 when one exists, 1 naming the preflight door when none, and the newest STALE plan preflight with its
re-run (the read a Stop hook takes before an assistant may ask the user for a code).

``recover <plan.json> --digest D`` fetches again the plan's credentials the issuer granted and never registered (a
lost or deleted one), with no code: re-delivery, never a new grant (:meth:`.issuer.Issuer.unspent`).

``certify <credential.json> --principal P --public-key K`` exchanges a held, live credential for a short-lived ssh
user certificate over the public key *K* (no code: the credential is the proof; :mod:`dev_lab.ops.sshca`), kept beside
it; the next ssh call to an account it names presents it (``-o CertificateFile=``).

``grant`` grants one credential; ``grant --via telegram`` asks no code -- the user taps Approve on the message the
issuer posts to the declared chat, and the grant waits for it, bounded (:mod:`dev_lab.ops.consent.tap`, PROPOSED).

``relay`` prints the session bridge's relay directory: a grant waiting at READY is announced there and a six-digit
reply from the machine's declared Telegram user lands there as its code (:mod:`dev_lab.ops.consent.relay`).

``plan`` prints what a plan's ONE code would open and consent to, and the digest to
name, and OFFERS it for a code only when :func:`dev_lab.ops.consent.door.offer` passes (a green ``planrun
preflight`` of this plan, an issuer this client agrees with); else it exits 2 naming the blocker, and no code is
asked. It needs no code, so it is the check to run right BEFORE asking: it says the seconds the preflight still
stands, and a stale one exits 2 naming ``re-run preflight``. The code itself is given to
``python -m dev_lab.dev.sshhold open --plan <plan.json> --digest <D>``, which opens every plan host not already held.

The code is the USER's (user ruling 2026-11-08). With no terminal, ``grant`` checks everything local, says READY,
and waits for the agent to write the user's code to ``--code-from FILE`` (default
:func:`dev_lab.ops.consent.client.code_file` ``("consent")``): the agent asks the user only then, so the 30 s step is
not spent in a chat (``--code`` was removed 2026-12-08). At a terminal it is typed at a prompt that shows it as
typed. Never invented, logged or reused. Writes the credential under
``<machine home>/state/consent/``. Exit 0 granted, 2 refused.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from lab_commons.config import section
from lab_commons.log import emit

from dev_lab.ops.consent.certificate import certify
from dev_lab.ops.consent.client import TABLE, await_code, code_file, grant, interactive_stdin, preflight, recover
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import (
    PLAN_PREFLIGHT_DOOR,
    PREFLIGHT_DOOR,
    PREFLIGHT_FRESH_S,
    RECEIPT_FRESH_S,
    Send,
    endpoint_send,
    fresh_receipts,
    offer,
    plan_preflights,
)
from dev_lab.ops.consent.plan import parsed, show
from dev_lab.ops.consent.relay import relay_dir
from dev_lab.ops.consent.tapgrant import TELEGRAM, tap_grant

__all__ = ['main']


def main(
    argv: Sequence[str] | None = None, *, table: Mapping[str, Any] | None = None, send: Send = endpoint_send
) -> int:
    """Route ``grant``, ``plan`` and ``recover``; see the module docstring."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.ops.consent', description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    granting = verbs.add_parser('grant', allow_abbrev=False)
    granting.add_argument('request', type=Path, help='the request JSON an agent prepared')
    granting.add_argument(
        '--code-from', type=Path, default=None, metavar='FILE', help='without a terminal: say READY, then send the '
        f'code the moment the agent writes it to FILE (default: {code_file("consent")}); a terminal is asked instead'
    )  # fmt: skip
    granting.add_argument('--via', choices=(TELEGRAM,), default=None,
                          help='telegram: no code; the user taps Approve on the message the issuer posts')  # fmt: skip
    verbs.add_parser('preflight', help='prove a request can be granted, with no code; writes its receipt').add_argument(
        'request', type=Path, help='the request JSON an agent prepared'
    )
    verbs.add_parser('receipts', help='the fresh preflight receipts: exit 0 when one exists, 1 when none')
    verbs.add_parser('relay', help="print the session bridge's relay directory (a waiting grant, a declared code)")
    verbs.add_parser('plan', help='show a plan and the digest its one code consents to').add_argument('plan', type=Path)
    fetching = verbs.add_parser('recover', help="fetch again a plan's granted, never-used credentials; no code")
    fetching.add_argument('plan', type=Path)
    fetching.add_argument('--digest', required=True, help="the plan's digest, as shown to the user")
    certifying = verbs.add_parser('certify', help='exchange a held credential for a short-lived ssh certificate')
    certifying.add_argument('credential', type=Path, help='the credential JSON a grant wrote')
    certifying.add_argument('--principal', action='append', required=True, help='an account the certificate names')
    certifying.add_argument('--public-key', type=Path, required=True, help='the ssh public key file it certifies')
    args = parser.parse_args(argv)
    if args.verb == 'receipts':
        return _receipts()
    try:
        if args.verb == 'preflight':
            request = json.loads(args.request.read_text(encoding='utf-8'))
            written = preflight(request, table=table, send=send)
            emit(f'[consent] preflight green ({written}): now run `grant {args.request.as_posix()}`: it '
                 f'says READY, and only then ask the user for the code and write it to {code_file("consent")}; it is '
                 f'sent first, with no round trip before it; this receipt admits {request["action"]} for '
                 f'{RECEIPT_FRESH_S:.0f} s')  # fmt: skip
            return 0
        if args.verb == 'plan':
            emit(show(args.plan))
            plan = parsed(json.loads(args.plan.read_text(encoding='utf-8')))
            left = offer(plan, section(TABLE) if table is None else table, send=send)
            emit(f'[consent] offered: now run `sshhold open --plan {args.plan.as_posix()} --digest <digest> --hours H`'
                 ' -- it re-runs this preflight, says READY, and only then ask the user for the one code and write it '
                 f'to {code_file("sshhold")}; this recorded green is valid {left:.0f} s more')  # fmt: skip
            return 0
        if args.verb == 'recover':
            written = recover(args.plan, args.digest)
            said = '\n'.join(f'[consent] recovered: {path}' for path in written)
            emit(said or '[consent] nothing unspent to recover')
            return 0
        if args.verb == 'relay':
            said = str(relay_dir())
        elif args.verb == 'certify':
            kept = certify(args.credential, args.principal, public_key_file=args.public_key, table=table, send=send)
            said = f'[consent] certified: {kept}'
        elif args.via:
            said = f'[consent] granted: {_tapped(args, table, send)}'
        else:
            said = f'[consent] granted: {grant(args.request, code=_awaited(args))}'
    except (ConsentRefused, OSError, ValueError) as refused:
        emit(f'[consent] refused: {refused}', err=True)
        return 2
    emit(said)
    return 0


def _awaited(args: argparse.Namespace) -> Callable[[], str] | None:
    """The read of the code an agent relays: READY, then the file (``None`` at an interactive console: asked).

    The only agent path (2026-12-08): a code given in advance on argv reached the issuer past its 30 s step. An
    explicit ``--code-from`` always wins: a Windows background shell's stdin claims a tty (measured 2026-12-08).
    """
    if args.code_from is None and interactive_stdin():
        return None
    path = args.code_from or code_file('consent')
    request = json.loads(args.request.read_text(encoding='utf-8'))
    about = f'{request.get("action", "?")} {str(request.get("subject", ""))[:60]}'.strip()
    return lambda: await_code(path, who='consent grant', relay=relay_dir(), about=about)


def _tapped(args: argparse.Namespace, table: Mapping[str, Any] | None, send: Send) -> Path:
    """``grant --via telegram``: the credential the user's press approved; a code beside it is refused."""
    if args.code_from is not None:
        msg = 'a code file and --via telegram are two ways to approve: give one'
        raise ConsentRefused(msg)
    request = json.loads(args.request.read_text(encoding='utf-8'))
    return tap_grant(request, table=table, send=send)[0]


def _receipts() -> int:
    plans = plan_preflights()
    fresh = [f'[consent] fresh: {stamp["action"]} {str(stamp["subject"])[:40]}' for stamp in fresh_receipts()]
    fresh += [f'[consent] fresh: plan {digest[:12]} valid {left:.0f} s more' for digest, left in plans if left >= 0]
    if fresh:
        emit('\n'.join(fresh))
        return 0
    said = f'[consent] no fresh preflight receipt: run `{PREFLIGHT_DOOR}` before asking the user for a code'
    if plans:  # the newest stale one: the plan a code is most likely about to be asked for
        digest, left = plans[0]
        said += (f'\n[consent] plan {digest[:12]}: its green preflight is {PREFLIGHT_FRESH_S - left:.0f} s old (valid '
                 f'{PREFLIGHT_FRESH_S:.0f} s) -- re-run preflight before asking: `{PLAN_PREFLIGHT_DOOR}`')  # fmt: skip
    emit(said, err=True)
    return 1


if __name__ == '__main__':
    sys.exit(main())
