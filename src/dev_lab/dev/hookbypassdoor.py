"""THE HOOK-BYPASS DOOR: ``python -m dev_lab.dev.hookbypassdoor preflight <RULE-ID>:<target> --hours N`` | ``--admit``.

The grant (:mod:`dev_lab.dev.hookbypass` states its subject and scope) is the consent store's ordinary two steps:

1. ``preflight <RULE-ID>:<target> --hours N`` writes the request to
   ``output/logs/<yy>/<mm>/<dd>/consent/hook-bypass-<rule>.json`` and runs the consent preflight on it, with no code
   (a never-bypassable rule is refused HERE, naming why);
2. ``python -m dev_lab.ops.consent grant <that file>`` -- it says READY, and only then does the agent ask the USER for
   their TOTP code and write it to its code file; the issuer signs the credential and the client holds
   it in the consent state directory.

``--admit`` is the engine's question (``deny-commands.cjs``, for a row rendered ``bypass``, only after it refuses):
the payload ``{"rule", "command", "session", "cwd"}`` on stdin. Exit 0 admits -- a held ``hook-bypass`` credential
verified offline and unexpired NOW covers the rule and names the command's target -- and appends the audit line to the
walls ledger (:func:`dev_lab.dev.walls.bypassed`: session, time, rule, subject, credential, the command); anything
else is exit 1 and the row refuses as before.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Final, cast

from lab_commons.log import emit

from dev_lab.dev import walls
from dev_lab.dev.consentguard import state_dir
from dev_lab.dev.datedlog import date_parts
from dev_lab.dev.hookbypass import ACTION, covers, request_of
from dev_lab.dev.storage import output_path
from dev_lab.ops.consent.client import preflight, public_key
from dev_lab.ops.consent.credential import ConsentRefused, Credential, verify

__all__ = ['admitting_grant', 'held', 'main', 'write_request']

_REFUSED: Final = 2
_NOT_ADMITTED: Final = 1

#: ``(when) -> credentials``: every held ``hook-bypass`` credential that verifies and is unexpired then.
Held = Callable[[float], Iterable[Credential]]


def held(now: float) -> list[Credential]:
    """Every held :data:`ACTION` credential in the consent state that verifies offline and is unexpired at *now*."""
    try:
        paths = sorted(state_dir().glob('*.json'))
        key = public_key()
    except OSError, ConsentRefused:
        return []
    found: list[Credential] = []
    for path in paths:
        try:
            credential = verify(json.loads(path.read_text(encoding='utf-8')), key, now=now)
        except ConsentRefused, OSError, ValueError:
            continue
        if credential.action == ACTION and now <= credential.expires:
            found.append(credential)
    return found


def admitting_grant(
    rule_id: str, command: str, *, root: Path, session: str | None, now: float, grants: Held = held
) -> Credential | None:  # fmt: skip
    """The live grant admitting *command* refused by *rule_id*, its audit line written at *root*; else ``None``."""
    for credential in grants(now):
        if now <= credential.expires and covers(credential.subject, rule_id, command):
            walls.bypassed(root, rule=rule_id, subject=credential.subject, credential=credential.id, command=command,
                           session=session)  # fmt: skip
            return credential
    return None


def write_request(root: Path, subject: str, hours: float) -> Path:
    """The consent request for *subject* over *hours*, written under *root*'s dated consent logs; its path."""
    request = request_of(subject, hours)
    rule = subject.partition(':')[0]
    target = output_path(root, 'logs', *date_parts(), 'consent', f'hook-bypass-{rule.lower()}.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(request, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    return target


def _admit_stdin() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        return _NOT_ADMITTED
    if not isinstance(payload, dict):
        return _NOT_ADMITTED
    payload = cast('dict[str, Any]', payload)
    found = admitting_grant(
        str(payload.get('rule') or ''), str(payload.get('command') or ''), root=Path(payload.get('cwd') or Path.cwd()),
        session=str(payload.get('session') or '') or None, now=time.time(),
    )  # fmt: skip
    if found is None:
        return _NOT_ADMITTED
    emit(f'[hook-bypass] admitted by the user grant {found.id} ({found.subject}, until '
         f'{time.strftime("%H:%M", time.localtime(found.expires))}); logged to the walls ledger')  # fmt: skip
    return 0


def main(argv: list[str] | None = None) -> int:
    """``preflight <RULE-ID>:<target> --hours N`` or ``--admit``; see the module docstring."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.hookbypassdoor', description=(__doc__ or '').splitlines()[0]
    )
    parser.add_argument('--admit', action='store_true', help="the engine's question: the payload on stdin")
    verbs = parser.add_subparsers(dest='verb')
    asking = verbs.add_parser('preflight', help='write the request and prove it can be granted, with no code')
    asking.add_argument('subject', help='<RULE-ID>:<host-or-target>')
    asking.add_argument('--hours', type=float, required=True, help='the window, at most 8 (no renewal: re-grant)')
    args = parser.parse_args(argv)
    if args.admit:
        return _admit_stdin()
    if args.verb != 'preflight':
        parser.error('name preflight <RULE-ID>:<target> --hours N, or --admit')
    try:
        path = write_request(Path.cwd(), args.subject, args.hours)
        preflight(json.loads(path.read_text(encoding='utf-8')))
    except (ConsentRefused, OSError, ValueError) as refused:
        emit(f'[hook-bypass] refused: {refused}', err=True)
        return _REFUSED
    emit(f'[hook-bypass] preflight green for {args.subject} ({args.hours:g} h): ask the user for their TOTP code, then '
         f'{sys.executable} -m dev_lab.ops.consent grant {path.as_posix()} (it says READY: only then ask for '
         'the code)')  # fmt: skip
    return 0


if __name__ == '__main__':
    sys.exit(main())


__provenance__ = ('original',)
