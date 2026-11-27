"""The client of ``python -m dev_lab.dev.forgehost reinstall``: the forge host's ``ops install``, with no ssh.

User ruling 2026-11-27. The client half of :mod:`dev_lab.ops.reinstall`. Like ``forge breakglass open``, it is
consent-gated by the USER's code, spent in ONE call after a green preflight:

* ``reinstall --preflight --reason R`` -- with no code, proves the consent issuer answers and speaks ``ops.install``
  (an issuer still on an older dev-lab is named here, before any code), and writes the receipt ``--code`` needs;
* ``reinstall --code C --reason R`` -- the same reason: grants the ``ops.install`` credential (subject = R) and
  delivers it to the issuer's inbox (:mod:`dev_lab.ops.consent.inbox`); the host's root ``config tick`` timer runs
  ``ops install`` once on it, after its own routine config apply, and alerts the outcome;
* ``reinstall --status ID`` -- where the delivered ticket stands: queued, or settled with its exit and outcome.

The transport is the issuer's ForceCommand (the machine file's ``[consent]`` endpoint,
:func:`dev_lab.ops.consent.door.endpoint_send`): no new listener, and this client holds no secret.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from lab_commons import config, log

from dev_lab.dev.consentguard import state_dir
from dev_lab.ops.consent.client import TABLE, grant, preflight
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import Send, endpoint_send

__all__ = ['ACTION', 'main', 'request']

#: The consent action a reinstall is granted on.
ACTION: Final = 'ops.install'
_PROG: Final = 'python -m dev_lab.dev.forgehost reinstall'
_MIN_REASON: Final = 10


def request(reason: str) -> dict[str, Any]:
    """The grant request of one reinstall: its subject is the reason, shown to the user and kept in the ledger."""
    return {'action': ACTION, 'subject': reason.strip(), 'params': {}}


def _endpoint(table: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    found: Mapping[str, Any] = config.section(TABLE) if table is None else table
    if not found.get('endpoint'):
        log.emit(f'[forgehost] the machine file has no [{TABLE}] endpoint = "<account>@<issuer host>"', err=True)
        return None
    return found


def _reason(args: argparse.Namespace) -> str | None:
    if len(args.reason.strip()) < _MIN_REASON:
        log.emit(f'[forgehost] --reason "<why>" of at least {_MIN_REASON} characters: it is the consent\'s subject',
             err=True)  # fmt: skip
        return None
    return args.reason.strip()


def _send(send: Send, table: Mapping[str, Any], line: dict[str, Any]) -> tuple[int, str]:
    status, said = send(table, line)
    return {0: 0, 2: 2}.get(status, 1), said.strip()


def _preflight(
    reason: str, table: Mapping[str, Any], send: Send, home: Path | None, preflight_: Callable[..., Path]
) -> int:
    try:
        preflight_(request(reason), table=table, send=send, home=home)
    except (ConsentRefused, OSError, ValueError) as refused:
        log.emit(f'[forgehost] preflight refused, ask the user for no code: {refused}', err=True)
        return 2
    log.emit(f'[forgehost] preflight green: ask the user for the code now, then run {_PROG} --code <code> '
         f'--reason "{reason}" -- the same reason')  # fmt: skip
    return 0


def _deliver(
    reason: str, code: str, table: Mapping[str, Any], *, send: Send, home: Path | None, grant_: Callable[..., Path]
) -> int:
    asked = state_dir(home) / 'forgehost-reinstall-request.json'
    asked.parent.mkdir(parents=True, exist_ok=True)
    asked.write_text(json.dumps(request(reason)), encoding='utf-8')
    try:
        held = Path(grant_(asked, table=table, code=code, send=send, home=home))
    except (ConsentRefused, OSError, ValueError) as refused:
        log.emit(f'[forgehost] the {ACTION} grant was refused, nothing delivered: {refused}', err=True)
        return 2
    credential = json.loads(held.read_text(encoding='utf-8'))
    status, said = _send(send, table, {'verb': 'deliver', 'credential': credential})
    if status != 0:
        log.emit(f'[forgehost] the issuer did not take the reinstall ({status}): {said}; the credential is held at '
             f'{held}', err=True)  # fmt: skip
        return status
    log.emit(f'[forgehost] reinstall {said} delivered: the host runs ops install on its next config tick; '
         f'{_PROG} --status {said}')  # fmt: skip
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    table: Mapping[str, Any] | None = None,
    send: Send = endpoint_send,
    home: Path | None = None,
    grant_: Callable[..., Path] = grant,
    preflight_: Callable[..., Path] = preflight,
) -> int:
    """``reinstall --preflight|--code|--status``: exit 0 done, 2 refused, 1 the issuer could not be reached."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.forgehost',
        description='trigger the forge host ops install from a workstation, consent-gated',
    )
    parser.add_argument('verb', choices=('reinstall',))
    chosen = parser.add_mutually_exclusive_group(required=True)
    chosen.add_argument('--preflight', action='store_true', help='prove, with no code, that --code can succeed')
    chosen.add_argument('--code', default='', help="the USER's code (after --preflight): grants and delivers at once")
    chosen.add_argument('--status', default='', metavar='ID', help='where a delivered reinstall stands')
    parser.add_argument('--reason', default='', help='why the host must reinstall; the consent subject')
    args = parser.parse_args(argv)
    if (endpoint := _endpoint(table)) is None:
        return 2
    if args.status:
        status, said = _send(send, endpoint, {'verb': 'delivered', 'id': args.status})
        log.emit(said, err=status != 0)
        return status
    if (reason := _reason(args)) is None:
        return 2
    if args.preflight:
        return _preflight(reason, endpoint, send, home, preflight_)
    return _deliver(reason, args.code, endpoint, send=send, home=home, grant_=grant_)
