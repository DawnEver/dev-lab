"""THE TAP GRANT, client side: a lone request approved by the user's Telegram press instead of a typed code.

PROPOSED (:mod:`.tap` is the issuer's half and states the safety model). :func:`tap_grant` runs the same no-code
preflight a code grant runs (:func:`.client.preflight`), then :func:`tapped` sends ``tap-ask`` and ``tap-wait`` until
the issuer answers the credential (verified and written as a code grant's, :func:`.client.written`) or a named
refusal. The doors that take ``--via telegram`` (``consent grant``, ``forge breakglass open``, ``forge pr ready``)
call :func:`tap_grant`; a code grant stays :func:`.client.grant`.
"""

from __future__ import annotations

import getpass
import json
import socket
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, cast

from lab_commons.log import emit

from dev_lab.dev.native_session import session_of
from dev_lab.ops.consent.client import SUBJECTS, endpoint_of, preflight, written
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import Send, endpoint_send
from dev_lab.ops.consent.tap import WAIT_MAX_S

__all__ = ['TELEGRAM', 'tap_grant', 'tapped']

#: The ``--via`` word of every door that takes a Telegram press instead of a code.
TELEGRAM: Final = 'telegram'
#: The pause between two ``tap-wait`` calls (each is bounded by :data:`.tap.WAIT_MAX_S` on the issuer).
_TAP_POLL_S: Final = 1.0


def tap_grant(
    request: Mapping[str, Any], *, table: Mapping[str, Any] | None = None, send: Send = endpoint_send,
    home: Path | None = None, now: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
    subjects: Mapping[str, Callable[[str], str]] = SUBJECTS,
) -> tuple[Path, str]:  # fmt: skip
    """``(credential file, approver)`` of *request*: preflighted green with no code, then approved by a press.

    Raises:
        ConsentRefused: anything :func:`preflight` or :func:`tapped` refuses.

    """
    found = endpoint_of(table)
    preflight(request, table=found, send=send, home=home, now=now(), subjects=subjects)
    return tapped(request, found, send=send, home=home, now=now, sleep=sleep)


def tapped(
    request: Mapping[str, Any], found: Mapping[str, Any], *, send: Send, home: Path | None = None,
    now: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
) -> tuple[Path, str]:  # fmt: skip
    """``(credential file, approver)`` of *request* approved by a Telegram press (:mod:`.tap`); the caller preflighted.

    Sends ``tap-ask``, then ``tap-wait`` until the issuer answers a credential or a refusal; it never waits past the
    nonce's expiry the issuer named (plus one wait).

    Raises:
        ConsentRefused: the issuer declares no tap door, the press was a Deny, it expired undecided, or the answer is
            not one credential.

    """
    asked = _one_answer(found, send, {'verb': 'tap-ask', 'request': dict(request), 'who': _who()})
    nonce, expires = asked.get('nonce'), float(asked.get('expires', 0))
    emit(f'[consent] Approve/Deny posted to Telegram for {request["action"]}: waiting for the press', err=True)
    while True:
        status, said = send(found, {'verb': 'tap-wait', 'nonce': nonce})
        if status != 0:
            raise ConsentRefused(said)
        answer = _objects(said)
        if len(answer) == 1 and 'credential' in answer[0]:
            kept = written(found, json.dumps(answer[0]['credential']), home=home, now=now())
            return kept[0], str(answer[0].get('approver', ''))
        if now() > expires + WAIT_MAX_S:
            msg = 'no press arrived before the tap request expired: ask again, or grant with a TOTP code'
            raise ConsentRefused(msg)
        sleep(_TAP_POLL_S)


def _one_answer(found: Mapping[str, Any], send: Send, payload: dict[str, Any]) -> dict[str, Any]:
    status, said = send(found, payload)
    answers = _objects(said)
    if status != 0 or len(answers) != 1:
        raise ConsentRefused(said if status else f'the issuer answered no one JSON object: {said[:300]!r}')
    return answers[0]


def _objects(said: str) -> list[dict[str, Any]]:
    """The lines of *said* that parse as one JSON object each (notices around them are skipped)."""
    return [
        cast('dict[str, Any]', parsed) for line in said.splitlines() if isinstance(parsed := _json_line(line), dict)
    ]


def _who() -> str:
    """Who asks, as the Telegram message names it: this session, else this user at this host."""
    return session_of() or f'{getpass.getuser()}@{socket.gethostname()}'


def _json_line(line: str) -> object:
    try:
        return json.loads(line)
    except ValueError:
        return None
