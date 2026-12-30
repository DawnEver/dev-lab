"""WHAT THE USER TYPED IN AN ANTIGRAVITY SESSION, read off Antigravity's own transcript (:mod:`dev_lab.dev.taskproof`).

Measured on 285 brain directories (2 interactive user sessions with 85 prompts, 277 subagent sessions with 0 user
prompts, plus live headless ``agy -p``, ``agy -r <session> -p`` and non-TTY ``agy -i`` probes), Antigravity CLI 1.6.4
(2026-12-30). A session's transcript is
``<ANTIGRAVITY_APP_DATA_DIR or ~/.gemini/antigravity-cli>/brain/<session>/.system_generated/logs/transcript.jsonl``,
where the directory path itself names the session.

ONLY AN EXPLICIT USER PROMPT TYPED IN THE INTERACTIVE TUI COUNTS. Subagent transcripts start with ``SYSTEM_SDK`` /
``SYSTEM_MESSAGE`` and carry no ``USER_INPUT`` line; tool output, planner responses, checkpoints and errors carry other
types and sources. Every transcript line read here must have ``type == 'USER_INPUT'`` and ``source == 'USER_EXPLICIT'``.
However, headless ``agy -p "<text>"`` (new session) and ``agy -r <session> -p "<text>"`` (injecting into an existing
TUI session) write the exact same ``USER_INPUT`` / ``USER_EXPLICIT`` ``<USER_REQUEST>`` shape into ``transcript.jsonl``.

THE INTERACTIVE TUI WITNESS IS ``history.jsonl``. Sibling ``<app_data_dir>/history.jsonl`` (:func:`_history_path`)
records every prompt typed in the interactive TUI as JSONL (``conversationId``, ``display``, ``timestamp`` in epoch ms,
with no ``type``; slash commands carry ``type: 'slash_command'`` and shell inputs ``type: 'shell'``). Measured:
``agy -p``, ``agy -r <session> -p`` (even targeting an existing TUI session), non-TTY ``agy -i`` and subagents all
write 0 lines to ``history.jsonl``. Every ``<USER_REQUEST>`` body must match an untyped ``history.jsonl`` entry for the
same ``conversationId`` -- or two or more queued entries joined by newlines -- with
``transcript_ts - history_ts`` within ``[-10.0, +900.0]`` seconds (clock jitter and queued mid-turn prompts; real
sessions measured up to 286.7 s and 499.6 s), consumed strictly one-to-one in chronological order: once history entry
*i* witnesses a transcript line, no later transcript line may match any entry ``<= i``. Missing, unreadable or
symlink-escaping ``history.jsonl`` fails closed and yields nothing.

TRUST BOUNDARY: ``history.jsonl`` excludes non-interactive invocations (``agy -p``, ``agy -r <id> -p``, non-TTY
``agy -i``) and subagents, while an interactive ``agy -i`` attached to a pseudo-terminal (PTY) writes ``history.jsonl``
just as a terminal user does (the same trust boundary as Codex's ``client_id``).

ONLY THE ``<USER_REQUEST>`` BODY IS THE USER'S WORDS. Antigravity wraps each typed prompt in opening and closing
``<USER_REQUEST>`` tags on their own lines, followed by ``<ADDITIONAL_METADATA>`` (and sometimes
``<USER_SETTINGS_CHANGE>``), or ending right after ``</USER_REQUEST>``. Only the body inside ``<USER_REQUEST>`` is
returned; metadata blocks never leak, and unwrapped or malformed content yields nothing.

TRUNCATED PROMPTS READ ``transcript_full.jsonl`` LAZILY AND FAIL CLOSED. Compact transcripts can exceed 100 MiB and
truncate the middle of long ``USER_INPUT`` lines (2 of 85 measured), marking ``'content'`` in ``truncated_fields``
while sibling ``transcript_full.jsonl`` holds the whole line at the same ``step_index``. Both files are streamed line
by line, ``transcript_full.jsonl`` is opened at most once and only when a ``USER_INPUT`` / ``USER_EXPLICIT`` line marks
``'content'`` truncated, and any unrecovered truncated line (missing, unreadable, escaping or lacking ``step_index``)
yields nothing -- never falling back to compact truncated text.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

__all__ = ['holds', 'home', 'said', 'transcript_of']

_COMPACT: Final = 'transcript.jsonl'
_FULL: Final = 'transcript_full.jsonl'
_HISTORY: Final = 'history.jsonl'
_HISTORY_EARLY_SECONDS: Final = 10.0
#: Maximum lag between ``history.jsonl`` submit time and transcript turn ``created_at`` (15 min): real queued TUI
#: prompts across both measured local sessions reached 286.7 s and 499.6 s while an active turn finished; 900 s covers
#: long local turns while bounding replay or mismatch tightly.
_HISTORY_MAX_LAG_SECONDS: Final = 900.0
_MS_PER_SECOND: Final = 1000.0
_SESSION: Final = re.compile(r'^[0-9A-Za-z][0-9A-Za-z_-]*$')
#: The user's own prompt inside an Antigravity ``USER_INPUT`` line, before any harness metadata block.
_REQUEST: Final = re.compile(
    r'\A<USER_REQUEST>\r?\n(.*?)\r?\n</USER_REQUEST>(?:\r?\n<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>|\r?\n?\Z)',
    re.DOTALL,
)

type Table = dict[str, object]


def home() -> Path:
    """Where Antigravity keeps its transcripts: ``<ANTIGRAVITY_APP_DATA_DIR or ~/.gemini/antigravity-cli>/brain``."""
    from dev_lab.dev.harness import context  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    config = context().antigravity_app_data_dir
    return (Path(config).expanduser() if config else Path.home() / '.gemini' / 'antigravity-cli') / 'brain'


def _history_path() -> Path:
    """Where Antigravity's interactive TUI records typed prompts: ``<app_data_dir>/history.jsonl``."""
    return home().parent / _HISTORY


def _holds_history(path: Path) -> bool:
    with contextlib.suppress(OSError, ValueError):
        return path.resolve().relative_to(home().parent.resolve()).parts == (_HISTORY,)
    return False


def _holds_file(path: Path, session: str, filename: str) -> bool:
    if not _SESSION.fullmatch(session):
        return False
    with contextlib.suppress(OSError, ValueError):
        return path.resolve().relative_to(home().resolve()).parts == (session, '.system_generated', 'logs', filename)
    return False


def holds(path: Path, session: str) -> bool:
    """Whether *path* is the transcript Antigravity keeps of *session*, by its exact layout under :func:`home`."""
    return _holds_file(path, session, _COMPACT)


def transcript_of(session: str) -> Path | None:
    """The transcript of Antigravity *session*, or ``None``."""
    if not _SESSION.fullmatch(session):
        return None
    candidate = home() / session / '.system_generated' / 'logs' / _COMPACT
    return candidate if candidate.is_file() and holds(candidate, session) else None


def _table(value: object) -> Table:
    return cast('Table', value) if isinstance(value, dict) else {}


def _norm(text: str) -> str:
    return text.replace('\r\n', '\n').strip()


def _parse_history(line: str, session: str) -> tuple[str, float] | None:
    with contextlib.suppress(ValueError):
        row = _table(json.loads(line))
        if row.get('conversationId') != session or row.get('type') is not None:
            return None
        display, stamp = row.get('display'), row.get('timestamp')
        if not isinstance(display, str) or not isinstance(stamp, int | float) or isinstance(stamp, bool):
            return None
        text = _norm(display)
        return (text, float(stamp) / _MS_PER_SECOND) if text and math.isfinite(stamp) else None
    return None


def _history_entries(session: str) -> list[tuple[str, float]]:
    """Untyped TUI prompts ``(normalized_display, epoch_s)`` recorded for *session* in ``history.jsonl``."""
    path = _history_path()
    if not _holds_history(path):
        return []
    with contextlib.suppress(OSError), path.open(encoding='utf-8') as handle:
        return [item for line in handle if (item := _parse_history(line, session)) is not None]
    return []


def _user_lines(lines: Iterable[str]) -> Iterator[Table]:
    """Stream only ``USER_INPUT`` / ``USER_EXPLICIT`` records, skipping other lines before JSON decoding."""
    for line in lines:
        if '"USER_INPUT"' not in line or '"USER_EXPLICIT"' not in line:
            continue
        with contextlib.suppress(ValueError):
            entry = _table(json.loads(line))
            if entry.get('type') == 'USER_INPUT' and entry.get('source') == 'USER_EXPLICIT':
                yield entry


def _request_body(content: object) -> str | None:
    """The text inside leading ``<USER_REQUEST>...</USER_REQUEST>``; ``None`` on any unwrapped or malformed content."""
    if not isinstance(content, str):
        return None
    matched = _REQUEST.match(content)
    return matched[1] if matched is not None else None


def _is_truncated(entry: Table) -> bool:
    """Whether *entry* marks its ``content`` field truncated."""
    fields = entry.get('truncated_fields')
    return isinstance(fields, list) and 'content' in cast('list[object]', fields)


def _timestamp(stamp: object) -> float | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    with contextlib.suppress(ValueError):
        parsed = datetime.fromisoformat(stamp)
        return parsed.timestamp() if parsed.tzinfo is not None else None
    return None


def _match_queued(body: str, pool: list[tuple[int, str]]) -> list[int] | None:
    """Match *body* as two or more chronological entries in *pool* joined by single or double newlines."""
    failed: set[tuple[int, int]] = set()

    def _step(pos: int, start: int) -> list[int] | None:
        if (pos, start) in failed:
            return None
        seen: set[str] = set()
        for offset in range(start, len(pool)):
            idx, text = pool[offset]
            if text in seen or not body.startswith(text, pos):
                continue
            seen.add(text)
            end = pos + len(text)
            if end == len(body):
                if pos > 0:
                    return [idx]
                continue
            for sep in ('\n\n', '\n'):
                if body.startswith(sep, end) and (tail := _step(end + len(sep), offset + 1)) is not None:
                    return [idx, *tail]
        failed.add((pos, start))
        return None

    return _step(0, 0)


def _match_witness(
    body: str, transcript_s: float, history: list[tuple[str, float]], cursor: int
) -> tuple[list[str], int]:
    """Return ``(witnessed_prompts, next_cursor)`` for *body*, advancing strictly past every consumed history entry."""
    if not (norm := _norm(body)):
        return [], cursor
    pool = [
        (idx, text)
        for idx, (text, hist_s) in enumerate(history[cursor:], start=cursor)
        if -_HISTORY_EARLY_SECONDS <= transcript_s - hist_s <= _HISTORY_MAX_LAG_SECONDS
    ]
    for idx, text in pool:
        if text == norm:
            return [body], idx + 1
    if (matched := _match_queued(norm, pool)) is not None:
        return [history[idx][0] for idx in matched], matched[-1] + 1
    return [], cursor


class _FullReader:
    """Lazily streams sibling ``transcript_full.jsonl`` at most once for truncated ``USER_INPUT`` steps."""

    def __init__(self, path: Path, session: str) -> None:
        self._path = path
        self._session = session
        self._stack = contextlib.ExitStack()
        self._stream: Iterator[Table] | None = None
        self._done = False
        self._seen: dict[int, str] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._stack.close()

    def content(self, step: int) -> str | None:
        if step in self._seen:
            return self._seen[step]
        if self._done:
            return None
        if self._stream is None:
            if not _holds_file(self._path, self._session, _FULL):
                self._done = True
                return None
            try:
                handle = self._stack.enter_context(self._path.open(encoding='utf-8'))
            except OSError:
                self._done = True
                return None
            self._stream = _user_lines(handle)
        for entry in self._stream:
            index, text = entry.get('step_index'), entry.get('content')
            if type(index) is int and isinstance(text, str) and not _is_truncated(entry):
                self._seen[index] = text
                if index == step:
                    return text
        self._done = True
        return None


def _content(entry: Table, full: _FullReader) -> object:
    """Full raw ``content`` of *entry*, or ``None`` if truncated and missing from ``transcript_full.jsonl``."""
    if not _is_truncated(entry):
        return entry.get('content')
    step = entry.get('step_index')
    return full.content(step) if type(step) is int else None


def said(path: Path, session: str) -> Iterator[tuple[str, str]]:
    """Everything the user typed in *session*, first to last, each with its line's timestamp; nothing of any other."""
    if not holds(path, session) or not (history := _history_entries(session)):
        return
    cursor = 0
    with path.open(encoding='utf-8') as lines, _FullReader(path.with_name(_FULL), session) as full:
        for entry in _user_lines(lines):
            stamp = entry.get('created_at')
            if not isinstance(stamp, str) or (transcript_s := _timestamp(stamp)) is None:
                continue
            if (body := _request_body(_content(entry, full))) is not None:
                matched, cursor = _match_witness(body, transcript_s, history, cursor)
                for text in matched:
                    yield text, stamp


# ORIGINAL: read off Antigravity's own transcripts, 2026-12-30
__provenance__ = ('original',)
