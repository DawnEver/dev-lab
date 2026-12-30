"""WHAT THE USER TYPED IN AN ANTIGRAVITY SESSION, read off Antigravity's own transcript (:mod:`dev_lab.dev.taskproof`).

Measured on 279 brain directories (2 user sessions with 85 user prompts, 277 subagent sessions with 0 user prompts),
Antigravity CLI 1.6.4 (2026-12-30). A session is one file,
``<ANTIGRAVITY_APP_DATA_DIR or ~/.gemini/antigravity-cli>/brain/<session>/.system_generated/logs/transcript.jsonl``,
where the directory path itself names the session.

ONLY AN EXPLICIT USER PROMPT COUNTS. Subagent transcripts start with ``SYSTEM_SDK`` / ``SYSTEM_MESSAGE`` and carry no
``USER_INPUT`` line; tool output, planner responses, checkpoints and errors carry other types and sources. Every line
read here must have ``type == 'USER_INPUT'`` and ``source == 'USER_EXPLICIT'``; anything else is refused.

ONLY THE ``<USER_REQUEST>`` BODY IS THE USER'S WORDS. Antigravity wraps each typed prompt in opening and closing
``<USER_REQUEST>`` tags on their own lines, followed by ``<ADDITIONAL_METADATA>`` (and sometimes
``<USER_SETTINGS_CHANGE>``), or ending right after ``</USER_REQUEST>``. Only the body inside ``<USER_REQUEST>`` is
returned; metadata blocks never leak, and unwrapped or malformed content yields nothing.

TRUNCATED PROMPTS READ ``transcript_full.jsonl`` LAZILY. Compact transcripts can exceed 100 MiB and truncate the middle
of long ``USER_INPUT`` lines (2 of 85 measured), marking ``'content'`` in ``truncated_fields`` while sibling
``transcript_full.jsonl`` holds the whole line at the same ``step_index``. Both files are streamed line by line, never
read whole into memory, and ``transcript_full.jsonl`` is opened at most once and only when a ``USER_INPUT`` /
``USER_EXPLICIT`` line marks ``'content'`` truncated.
"""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

__all__ = ['holds', 'home', 'said', 'transcript_of']

_COMPACT: Final = 'transcript.jsonl'
_FULL: Final = 'transcript_full.jsonl'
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


def _holds_file(path: Path, session: str, filename: str) -> bool:
    if not _SESSION.fullmatch(session):
        return False
    try:
        rel = path.resolve().relative_to(home().resolve()).parts
    except OSError, ValueError:
        return False
    return rel == (session, '.system_generated', 'logs', filename)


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


def _truncated_step(entry: Table) -> int | None:
    """The integer ``step_index`` when *entry* marks ``content`` truncated, else ``None``."""
    fields, step = entry.get('truncated_fields'), entry.get('step_index')
    if isinstance(fields, list) and 'content' in cast('list[object]', fields) and type(step) is int:
        return step
    return None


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
            if type(index) is int and isinstance(text, str):
                self._seen[index] = text
                if index == step:
                    return text
        self._done = True
        return None


def said(path: Path, session: str) -> Iterator[tuple[str, str]]:
    """Everything the user typed in *session*, first to last, each with its line's timestamp; nothing of any other."""
    if not holds(path, session):
        return
    with path.open(encoding='utf-8') as lines, _FullReader(path.with_name(_FULL), session) as full:
        for entry in _user_lines(lines):
            step = _truncated_step(entry)
            raw = full.content(step) if step is not None else None
            body = _request_body(entry.get('content') if raw is None else raw)
            if body is not None:
                stamp = entry.get('created_at')
                yield body, stamp if isinstance(stamp, str) else ''


# ORIGINAL: read off Antigravity's own transcripts, 2026-12-30
__provenance__ = ('original',)
