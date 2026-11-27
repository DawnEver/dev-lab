"""THE ISSUER'S INBOX: a granted credential its HOST carries out later, delivered with no session to that host.

User ruling 2026-11-27 ("we should support triggering a manual reinstall" of a forge host's role files from a
workstation, without ssh). An action whose registry row says ``inbox`` (:mod:`.actions`; today ``ops.install``) is
not run by the client that granted it: the client grants it with the user's code, then hands it to the issuer's
``deliver`` verb (:mod:`.serve`), which files it here as a TICKET (:func:`deliver`). A root timer on the issuer's
host drains the tickets (:mod:`dev_lab.ops.reinstall`): it redeems each -- verified offline, its ONE use registered
in the ledger -- carries it out, and writes the outcome beside it (:func:`settle`), which ``delivered`` reads back
(:func:`delivered`). The channel is the issuer's existing ForceCommand: no new listener.

REPLAY IS REFUSED TWICE: ``deliver`` refuses a credential the ledger records a use of, or one already filed (the
ticket is created exclusively); and the drain registers the use before it acts, so a ticket planted back after its
run is refused by the ledger and never runs again.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Final

from dev_lab.ops.consent.actions import ACTIONS
from dev_lab.ops.consent.credential import ConsentRefused, verify
from dev_lab.ops.consent.issuer import Issuer

__all__ = ['INBOX', 'deliver', 'delivered', 'folder', 'pending', 'settle']

#: The inbox directory, under the issuer's ``state``.
INBOX: Final = 'inbox'
_RESULT: Final = '.result.json'


def folder(state: Path) -> Path:
    """The inbox of the issuer whose state directory is *state*."""
    return state / INBOX


def _ident(value: object) -> str:
    """*value* as a credential id: a UUID, so no request names a path outside the inbox."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as bad:
        msg = f'{value!r} is not a credential id'
        raise ConsentRefused(msg) from bad


def deliver(issuer: Issuer, credential: object) -> str:
    """File *credential* as a ticket its host runs later; its id.

    Raises:
        ConsentRefused: it does not verify under this issuer's key, its action is not an inbox action, the ledger
            records its use, or it was already delivered.

    """
    found = verify(credential, issuer.public(), now=issuer.now())
    row = ACTIONS.get(found.action)
    if row is None or not row.inbox:
        inboxed = sorted(name for name, action in ACTIONS.items() if action.inbox)
        msg = f'{found.action} is not delivered to its host; only {inboxed} are'
        raise ConsentRefused(msg)
    if issuer.spent([found.id]):
        msg = f'credential {found.id} was already used: a replay is refused; grant a new one'
        raise ConsentRefused(msg)
    target = folder(issuer.state) / f'{_ident(found.id)}.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open('x', encoding='utf-8') as out:
            out.write(json.dumps(credential, sort_keys=True) + '\n')
    except FileExistsError as twice:
        msg = f'credential {found.id} was already delivered: see python -m dev_lab.dev.forgehost reinstall --status'
        raise ConsentRefused(msg) from twice
    return found.id


def pending(inbox: Path) -> list[Path]:
    """The tickets in *inbox* not yet settled, oldest first."""
    if not inbox.is_dir():
        return []
    tickets = [path for path in inbox.glob('*.json') if not path.name.endswith(_RESULT)]
    unsettled = [path for path in tickets if not path.with_name(path.stem + _RESULT).exists()]
    return sorted(unsettled, key=lambda path: (path.stat().st_mtime, path.name))


def settle(ticket: Path, outcome: dict[str, Any]) -> Path:
    """Write *ticket*'s outcome beside it; the result file."""
    result = ticket.with_name(ticket.stem + _RESULT)
    result.write_text(json.dumps(outcome, sort_keys=True) + '\n', encoding='utf-8')
    return result


def delivered(issuer: Issuer, ident: object) -> dict[str, Any]:
    """Where the ticket *ident* stands: ``{"id", "state": "queued"}`` or ``{"id", "state": "settled", **outcome}``.

    Raises:
        ConsentRefused: *ident* is not a credential id, or no such ticket was delivered.

    """
    name = _ident(ident)
    ticket = folder(issuer.state) / f'{name}.json'
    if not ticket.is_file():
        msg = f'no ticket {name} was delivered to this issuer'
        raise ConsentRefused(msg)
    result = ticket.with_name(ticket.stem + _RESULT)
    if not result.is_file():
        return {'id': name, 'state': 'queued'}
    return {'id': name, 'state': 'settled', **json.loads(result.read_text(encoding='utf-8'))}
