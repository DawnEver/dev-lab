"""THE ISSUER'S SSH FORCECOMMAND: one JSON line in, the answer out (``python -m dev_lab.ops --config X consent serve``).

A line is ``{"verb": "issue", "request": {...}, "code": "..."}``, ``{"verb": "issue-plan", "plan": {...}, "code":
"..."}``, ``{"verb": "register", "credential": {...}, "amount": n}``, ``{"verb": "spent", "ids": [...]}`` or
``{"verb": "fetch-unspent", "plan": "<digest>"}``, ``{"verb": "ssh-cert", "credential": {...}, "public_key":
"<key line>", "principals": [...]}``, ``{"verb": "hello"}`` or ``{"verb": "subject", "action": A,
"argv": [...]}``.
``subject`` is a READ, no code: this host derives *A*'s subject by running its ops verb with ``--subject``
(:func:`~dev_lab.ops.consent.door.read_argv` admits only the registry's read form; an acting flag is refused) and
answers the digest -- after a line naming what the host would refuse the request with as it stands, when it would
(:data:`~dev_lab.ops.consent.actions.STANDING`), so a preflight shows that refusal before any code.
``hello`` answers the field set and registry actions this issuer speaks (:func:`~dev_lab.ops.consent.door.hello`):
the version handshake a client runs before it asks the user for a code.
``issue`` answers the credential's JSON, ``issue-plan`` the JSON list of one credential per grant; ``register`` the
campaign's remaining cap (empty for a single credential); ``spent`` the JSON list of those ids whose use the ledger
records; ``fetch-unspent`` the JSON list of the plan's granted, never-used, live credentials, as issued
(:meth:`~dev_lab.ops.consent.issuer.Issuer.unspent`: no code, never a new grant).
``{"verb": "tap-ask", "request": {...}, "who": "<session or seat>"}`` posts the request's Approve/Deny message to the
declared Telegram chat and answers ``{"nonce", "expires"}``; ``{"verb": "tap-wait", "nonce": N}`` waits, bounded,
for the press and answers ``{"credential", "approver"}`` or ``{"pending", "expires"}`` (:mod:`.tap`, PROPOSED). A
refusal raises
:class:`~dev_lab.ops.consent.credential.ConsentRefused`; its message never carries the code.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any, cast

from dev_lab.ops.consent.actions import STANDING, read_answer
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import hello, read_argv
from dev_lab.ops.consent.issuer import Issuer
from dev_lab.ops.consent.tap import TapDoor

__all__ = ['Derive', 'handle']

#: Runs this host's ``dev_lab.ops`` with argv words, read-only (the ``subject`` verb's); ``(exit status, output)``.
type Derive = Callable[[Sequence[str]], tuple[int, str]]


def _subject(data: dict, derive: Derive | None) -> str:
    argv = read_argv(str(data.get('action')), data.get('argv'))
    if derive is None:
        msg = 'this issuer derives no subjects'
        raise ConsentRefused(msg)
    status, said = derive(argv)
    subject, refusal = read_answer(said)
    if status or not subject:
        msg = f'the subject could not be derived here ({status}): {subject or "no output"}'
        raise ConsentRefused(msg)
    return subject if refusal is None else f'{STANDING}{refusal}\n{subject}'


def _issued(issuer: Issuer, verb: str, data: dict[str, Any]) -> str:
    code = data.get('code')
    if not isinstance(code, str):
        msg = f'{verb} carries the code as a string'
        raise ConsentRefused(msg)
    if verb == 'issue-plan':
        return json.dumps(issuer.issue_plan(data.get('plan'), code), sort_keys=True)
    return json.dumps(issuer.issue(data.get('request'), code), sort_keys=True)


def _tapped(tap: TapDoor | None, verb: str, data: dict[str, Any]) -> str:
    if tap is None:
        msg = ('this issuer declares no Telegram tap door ([ops.consent] telegram_token_file, telegram_chat, '
               'telegram_user): grant with a TOTP code instead')  # fmt: skip
        raise ConsentRefused(msg)
    found = tap.ask(data.get('request'), data.get('who')) if verb == 'tap-ask' else tap.wait(data.get('nonce'))
    return json.dumps(found, sort_keys=True)


def handle(issuer: Issuer, line: str, *, derive: Derive | None = None, tap: TapDoor | None = None) -> str:
    """Answer one request *line* (see the module docstring); *derive* runs a ``subject`` read on this host.

    *tap* is the declared Telegram tap door (``None``: this issuer declares none, and the tap verbs are refused).
    """
    try:
        data = json.loads(line)
    except ValueError as bad:
        msg = 'not one JSON line'
        raise ConsentRefused(msg) from bad
    verb = data.get('verb') if isinstance(data, dict) else None
    if verb in {'hello', 'subject'}:  # the two reads: no code, no state changed
        return json.dumps(hello(), sort_keys=True) if verb == 'hello' else _subject(data, derive)
    if verb in {'issue', 'issue-plan'}:
        return _issued(issuer, str(verb), cast('dict[str, Any]', data))
    if verb == 'register':
        amount = data.get('amount', 1)
        left = issuer.register(data.get('credential'), amount)
        return '' if left is None else str(left)
    if verb in {'fetch-unspent', 'spent'}:  # the two ledger reads
        found = issuer.unspent(data.get('plan')) if verb == 'fetch-unspent' else issuer.spent(data.get('ids'))
        return json.dumps(found, sort_keys=True)
    if verb == 'ssh-cert':  # the certificate line (:meth:`Issuer.certify`): no code, the credential is the proof
        return issuer.certify(data.get('credential'), data.get('public_key'), data.get('principals'))
    if verb in {'tap-ask', 'tap-wait'}:
        return _tapped(tap, str(verb), cast('dict[str, Any]', data))
    msg = (
        'verb must be hello, subject, issue, issue-plan, register, spent, fetch-unspent, ssh-cert, tap-ask or tap-wait'
    )
    raise ConsentRefused(msg)
