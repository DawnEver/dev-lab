"""WHAT THE USER TYPED IN A CODEX SESSION, read off Codex's own transcript (:mod:`dev_lab.dev.taskproof` asks).

Measured on 260 transcripts, Codex 0.152 to 0.180 (2026-12-29). A session is one file,
``<CODEX_HOME or ~/.codex>/sessions/<y>/<m>/<d>/rollout-<time>-<session>.jsonl``, its ``session_meta`` line naming the
session (``id``), who drives it (``thread_source``) and the program it was driven through (``originator``). A message
handed to it is a line ``event_msg`` / ``item_completed`` with an item ``UserMessage``.

ONLY THE TERMINAL'S OWN MESSAGE IS THE USER'S. Codex gives every message a session receives the same shape, whoever
sent it: a subagent's task, an agent's call of another model (``originator`` ``fabric``) and ``codex exec "<text>"``
are ``UserMessage`` items too. Two marks part them, both Codex's to write:

- the session is the user's in the terminal: ``thread_source`` ``user``, ``originator`` :data:`TERMINAL`, no parent;
- the item carries the ``client_id`` the terminal gives a message it sends: 118 of 118 typed messages, none of 77 sent
  by a program. So ``codex exec resume <session> "approve ..."`` proves nothing, though it writes into that session.

What carries neither is refused, and so is a message through the bridge (``cc-config-bridge``): its line does not say
which sender it came from, and only a declared one is the user (D166).

AN ANSWER COUNTS, ITS QUESTION DOES NOT. The user's reply to a question the agent put is one message holding both
(:data:`_REPLY`): only each ``answer`` is read, for the ``question`` beside it is the agent's text.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Final, cast

__all__ = ['TERMINAL', 'holds', 'home', 'said', 'transcript_of']

#: The ``originator`` of a session the user drives in the terminal.
TERMINAL: Final = 'codex-tui'
_NAME: Final = re.compile(r'rollout-.+-(?P<session>[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.jsonl')
#: The one message a reply to the agent's questions is: a JSON list of ``{answer, question, questionItemId}``.
_REPLY: Final = re.compile(
    r'\s*<send_user_message_question_reply>\s*(\[.*\])\s*</send_user_message_question_reply>\s*', re.DOTALL
)

type Table = dict[str, object]


def home() -> Path:
    """Where Codex keeps its transcripts: ``<CODEX_HOME or ~/.codex>/sessions``."""
    from dev_lab.dev.harness import context  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    config = context().codex_home
    return (Path(config).expanduser() if config else Path.home() / '.codex') / 'sessions'


def holds(path: Path, session: str) -> bool:
    """Whether *path* is the transcript Codex keeps of *session*, by its place and its name."""
    named = _NAME.fullmatch(path.name)
    return named is not None and named['session'] == session and path.resolve().is_relative_to(home().resolve())


def transcript_of(session: str) -> Path | None:
    """The transcript of Codex *session*, or ``None``."""
    found = [path for path in home().glob('*/*/*/rollout-*.jsonl') if holds(path, session)]
    return max(found, key=lambda path: path.stat().st_mtime, default=None)


def _table(value: object) -> Table:
    return cast('Table', value) if isinstance(value, dict) else {}


def _lines(path: Path) -> Iterator[Table]:
    with path.open(encoding='utf-8') as lines:
        for line in lines:
            with contextlib.suppress(ValueError):
                yield _table(json.loads(line))


def _driven_by_the_user(meta: Table, session: str) -> bool:
    return (
        meta.get('id') == session
        and meta.get('thread_source') == 'user'
        and meta.get('originator') == TERMINAL
        and isinstance(meta.get('source'), str)
        and not meta.get('parent_thread_id')
    )


def _words(item: Table) -> list[str]:
    """What the user worded in message *item*: its text, or the answers of a reply; nothing beside an image."""
    content = item.get('content')
    blocks = [_table(one) for one in cast('list[object]', content)] if isinstance(content, list) else []
    if not blocks or any(one.get('type') != 'text' or not isinstance(one.get('text'), str) for one in blocks):
        return []
    text = ''.join(str(one['text']) for one in blocks)
    if (reply := _REPLY.fullmatch(text)) is None:
        return [text]
    try:
        rows: object = json.loads(reply[1])
    except ValueError:
        return []
    answers = [_table(row).get('answer') for row in cast('list[object]', rows)]
    return [answer for answer in answers if isinstance(answer, str)]


def said(path: Path, session: str) -> Iterator[tuple[str, str]]:
    """Everything the user typed in *session*, first to last, each with its line's timestamp; nothing of any other."""
    mine = False
    for line in _lines(path):
        payload = _table(line.get('payload'))
        if line.get('type') == 'session_meta':
            if not (mine := _driven_by_the_user(payload, session)):
                return
            continue
        item = _table(payload.get('item'))
        typed = (
            mine
            and line.get('type') == 'event_msg'
            and payload.get('type') == 'item_completed'
            and payload.get('thread_id') == session
            and item.get('type') == 'UserMessage'
            and isinstance(item.get('client_id'), str)
            and item['client_id']
        )
        if typed:
            for words in _words(item):
                yield words, str(line.get('timestamp', ''))


# ORIGINAL: read off Codex's own transcripts, 2026-12-29 (B97, B321)
__provenance__ = ('original',)
