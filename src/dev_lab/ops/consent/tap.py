"""TAP APPROVAL: the user grants one consent request by tapping Approve in Telegram, instead of typing a TOTP code.

PROPOSED (user ruling, restated 2026-12-04: "approving a consent request (a TOTP code or a PR ready-mark) by tapping
in Telegram"; the vocabulary below -- the ``tap-ask`` / ``tap-wait`` serve verbs, ``--via telegram``, the
``pr.ready`` action -- is new and goes to the user's review). TOTP stays the alternative (keep-valuable-options).

THE FLOW. A client preflights a lone request green (:func:`dev_lab.ops.consent.client.preflight`), then sends
``tap-ask`` with the request and who asks (a session or seat label). The issuer checks the request exactly as
:meth:`~dev_lab.ops.consent.issuer.Issuer.issue` does, mints a one-time NONCE bound to the request's DIGEST and an
EXPIRY (``[ops.consent] telegram_window``), and posts ``<action> <subject> requested by <who> -- Approve / Deny``
to the declared chat with two inline buttons whose callback data carry only the nonce. The client then sends
``tap-wait`` (each bounded below the ssh transport's 180 s) until the answer is a credential or a named refusal.

WHERE THE PRESS IS RECEIVED: the issuer host itself polls ``getUpdates`` of its own bot (:meth:`TapDoor.wait`,
under the tap state lock). Whichever waiting process polls arbitrates EVERY pending nonce, so concurrent waits
never steal each other's press. The bot must be one no other process polls or webhooks (the alert sender only
SENDS, so the alerts bot may serve; the workstation session bridge's bot may not).

THE SAFETY MODEL (mirrors the session bridge's Approvals): a press is honored only when it comes from the declared
numeric user id (``telegram_user``), on the very message posted for that nonce in the declared chat, before the
expiry, and only the FIRST decision stands -- a replay, a late press, another user's press, a press on another
message and an unknown nonce are each refused with a named cause (answered to the presser and, except the unknown
nonce, recorded). On Approve the request is re-read from the nonce's record and its digest compared before the
issuer signs it (:meth:`~dev_lab.ops.consent.issuer.Issuer.issue_tapped`), so the credential is exactly the one
asked for, granted once, and audited in the ledger like a TOTP grant plus ``via`` and ``approver``.

RESIDUAL RISK relative to TOTP: whoever holds an unlocked Telegram session of the declared account (an unlocked
phone, a logged-in desktop client) can approve; TOTP needs the authenticator device too. The bot token is a
host secret (``telegram_token_file``, root 600), never in a repo.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.issuer import Issuer, requested
from dev_lab.ops.statelock import exclusive
from dev_lab.ops.totp import write_private
from dev_lab.supervise.transport import BODY_CAP, Transport, https_only

__all__ = ['WAIT_MAX_S', 'Bot', 'TapDoor', 'bot_api', 'digest']

#: One Telegram Bot API call: ``(method, payload)`` -> its ``result``; raises :class:`ConsentRefused` on failure.
type Bot = Callable[[str, Mapping[str, Any]], object]

#: The longest one ``tap-wait`` holds its ssh call (the transport cuts at 180 s).
WAIT_MAX_S: Final = 60.0
_POLL_S: Final = 2.0
_API_HOST: Final = 'api.telegram.org'
_TIMEOUT_S: Final = 15.0
_WHO_MAX: Final = 120
_APPROVE: Final = 'a'
_DENY: Final = 'd'
_NONCE: Final = re.compile(r'[A-Za-z0-9_-]{16,64}')


def digest(request: Mapping[str, Any]) -> str:
    """The SHA-256 of *request*'s canonical JSON: what a nonce is bound to."""
    return hashlib.sha256(json.dumps(dict(request), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def bot_api(token_file: Path, transport: Transport = https_only) -> Bot:
    """A :data:`Bot` over HTTPS for the token held in *token_file* (read per call, never logged)."""

    def call(method: str, payload: Mapping[str, Any]) -> object:
        token = token_file.read_text(encoding='utf-8').strip()
        connection = transport('https', _API_HOST, _TIMEOUT_S)
        try:
            connection.request('POST', f'/bot{token}/{method}', body=json.dumps(payload).encode(),
                               headers={'Content-Type': 'application/json'})  # fmt: skip
            answer = json.loads(connection.getresponse().read(BODY_CAP) or b'{}')
        except (OSError, ValueError, http.client.HTTPException) as failed:
            msg = f'telegram {method} failed ({type(failed).__name__})'
            raise ConsentRefused(msg) from failed
        finally:
            connection.close()
        if not answer.get('ok'):
            msg = f'telegram {method} refused: {answer.get("description", "no description")}'
            raise ConsentRefused(msg)
        return answer.get('result')

    return call


@dataclass
class TapDoor:
    """The issuer's tap door: *bot* posts to *chat*; only *user* may decide; a nonce lives *window* seconds."""

    issuer: Issuer
    bot: Bot
    chat: str
    user: int
    window: float = 300.0
    sleep: Callable[[float], None] = field(default=time.sleep)

    @property
    def state(self) -> Path:
        """The tap state: one record per nonce and the ``getUpdates`` offset."""
        return self.issuer.state / 'tap'

    def _path(self, nonce: str) -> Path:
        return self.state / f'{nonce}.json'

    def _load(self, nonce: str) -> dict[str, Any] | None:
        if not _NONCE.fullmatch(nonce):
            return None
        path = self._path(nonce)
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None

    def _save(self, nonce: str, record: Mapping[str, Any]) -> None:
        write_private(self._path(nonce), json.dumps(record, sort_keys=True) + '\n')

    def ask(self, request: object, who: object) -> dict[str, Any]:
        """Post the Approve/Deny message for *request* asked by *who*; ``{"nonce", "expires"}``.

        Raises:
            ConsentRefused: the request is one the issuer would refuse (checked first), or Telegram refused the post.

        """
        row, subject, _params, _cap, _ttl = requested(request)
        label = ' '.join(str(who or 'an unnamed session').split())[:_WHO_MAX]
        nonce = secrets.token_urlsafe(16)
        expires = self.issuer.now() + self.window
        text = (f'{row.name} {subject[:80]} requested by {label} -- Approve / Deny '
                f'(expires in {self.window / 60:.0f} min)')  # fmt: skip
        buttons = [[{'text': 'Approve', 'callback_data': f'{_APPROVE}:{nonce}'},
                    {'text': 'Deny', 'callback_data': f'{_DENY}:{nonce}'}]]  # fmt: skip
        with exclusive(self.state, what='consent tap ask'):
            posted = cast('dict[str, Any]', self.bot('sendMessage', {'chat_id': self.chat, 'text': text,
                                              'reply_markup': {'inline_keyboard': buttons}}))  # fmt: skip
            asked = cast('dict[str, Any]', request)  # requested() admitted it: a JSON object
            self._save(nonce, {'request': asked, 'digest': digest(asked),
                               'who': label, 'expires': expires, 'message': int(posted['message_id']),
                               'decision': None})  # fmt: skip
        return {'nonce': nonce, 'expires': expires}

    def wait(self, nonce: object, seconds: float = WAIT_MAX_S) -> dict[str, Any]:
        """Poll for the decision on *nonce* up to *seconds* (at most :data:`WAIT_MAX_S`).

        Returns ``{"credential", "approver"}`` once approved, ``{"pending": nonce, "expires"}`` when undecided yet.

        Raises:
            ConsentRefused: the nonce is unknown, was denied, or expired undecided.

        """
        if not isinstance(nonce, str) or (record := self._load(nonce)) is None:
            msg = 'no such tap request: ask again (`--via telegram` posts a new one)'
            raise ConsentRefused(msg)
        deadline = self.issuer.now() + min(max(seconds, 0.0), WAIT_MAX_S)
        while True:
            with exclusive(self.state, what='consent tap wait'):
                self._poll()
                record = self._load(nonce) or record
                if record['decision'] is None and self.issuer.now() > record['expires']:
                    record['decision'] = 'expired'
                    self._save(nonce, record)
            if (answer := _answer(nonce, record)) is not None:
                return answer
            if self.issuer.now() >= deadline:
                return {'pending': nonce, 'expires': record['expires']}
            self.sleep(_POLL_S)

    def _poll(self) -> None:
        """Read the bot's pending updates once and arbitrate every press among them (the caller holds the lock)."""
        offset_file = self.state / 'offset'
        offset = int(offset_file.read_text(encoding='utf-8')) if offset_file.is_file() else 0
        asked = {'offset': offset, 'timeout': 0, 'allowed_updates': ['callback_query']}
        for update in cast('list[dict[str, Any]]', self.bot('getUpdates', asked) or []):
            offset = max(offset, int(update['update_id']) + 1)
            if press := _object(update, 'callback_query'):
                said = self._arbitrate(press)
                self.bot('answerCallbackQuery', {'callback_query_id': press.get('id'), 'text': said})
        offset_file.write_text(str(offset), encoding='utf-8')

    def _arbitrate(self, press: Mapping[str, Any]) -> str:
        """Decide one press; what the presser is told. Only the first honored decision of a nonce stands."""
        choice, _, nonce = str(press.get('data', '')).partition(':')
        record = self._load(nonce) if choice in {_APPROVE, _DENY} else None
        if record is None:
            return 'refused: unknown request'
        presser = _object(press, 'from').get('id')
        message = _object(press, 'message')
        cause = ''
        if presser != self.user:
            cause = f'refused: user {presser} is not the declared approver'
        elif message.get('message_id') != record['message'] or str(_object(message, 'chat').get('id')) != str(
            self.chat
        ):
            cause = 'refused: the press is not on the message posted for this request'
        elif record['decision'] is not None:
            cause = f'refused: already {record["decision"]} (the first decision stands)'
        elif self.issuer.now() > record['expires']:
            record['decision'] = 'expired'
            cause = 'refused: the request expired before the press'
        elif digest(record['request']) != record['digest']:
            cause = 'refused: the request no longer matches its digest'
        if cause:
            self.issuer.note('tap-refused', record['request'], cause=cause, presser=presser)
            self._save(nonce, record)
            return cause
        approver = f'telegram:{presser}'
        if choice == _DENY:
            record['decision'] = 'denied'
            self.issuer.note('tap-denied', record['request'], approver=approver)
        else:
            record |= {'decision': 'approved', 'approver': approver,
                       'credential': self.issuer.issue_tapped(record['request'], approver=approver)}  # fmt: skip
        self._save(nonce, record)
        verdict = 'Approved' if choice == _APPROVE else 'Denied'
        self.bot('editMessageText', {'chat_id': self.chat, 'message_id': record['message'],
                                     'text': f'{verdict} by {approver}: {record["request"]["action"]} '
                                             f'{str(record["request"]["subject"])[:80]}'})  # fmt: skip
        return verdict


def _object(found: Mapping[str, Any], key: str) -> dict[str, Any]:
    """*found*'s *key* when it is a JSON object, else empty: a press is foreign input, read defensively."""
    value = found.get(key)
    return cast('dict[str, Any]', value) if isinstance(value, dict) else {}


def _answer(nonce: str, record: Mapping[str, Any]) -> dict[str, Any] | None:
    """The decided answer of *record*: the credential, or a named refusal; ``None`` while undecided."""
    decision = record['decision']
    if decision == 'approved':
        return {'credential': record['credential'], 'approver': record['approver']}
    if decision == 'denied':
        msg = f'tap request {nonce[:8]} was DENIED in Telegram: nothing granted'
        raise ConsentRefused(msg)
    if decision == 'expired':
        msg = f'tap request {nonce[:8]} expired undecided: ask again, or grant with a TOTP code'
        raise ConsentRefused(msg)
    return None
