"""A TASK GRANT'S PROOF: the harness transcript shows the user typed its prompt (:mod:`dev_lab.dev.taskauthority`).

A payload on stdin proves nothing (an agent's shell can pipe one), so a grant is recorded only when it names the
harness's own transcript of its session (:func:`off_harness`), and it is spent only when that transcript holds the
prompt as a message the user typed, dated within :data:`TYPED_SLACK_S` of the grant (:func:`unproven`).
:func:`transcript_of` finds a session's transcript for the user-run ``approve`` door (D127).
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Final, cast

__all__ = ['SESSION', 'TYPED_SLACK_S', 'harness_projects', 'off_harness', 'transcript_of', 'unproven']

#: How far a typed message's transcript timestamp may lie from its grant's ``at``, in seconds (measured 2026-11-26:
#: the hook recorded its grant 0.8 s after the message's timestamp).
TYPED_SLACK_S: Final = 120.0
#: A harness session id's shape.
SESSION: Final = re.compile(r'^[0-9A-Za-z][0-9A-Za-z_-]*$')
_BASH_INPUT: Final = re.compile(r'\s*<bash-input>\s*(.*?)\s*</bash-input>\s*', re.DOTALL)


def harness_projects() -> Path:
    """Where the Claude Code harness keeps its session transcripts: ``<CLAUDE_CONFIG_DIR or ~/.claude>/projects``."""
    from dev_lab.dev.harness import context  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    config = context().claude_config_dir
    return (Path(config).expanduser() if config else Path.home() / '.claude') / 'projects'


def off_harness(transcript: str, session: str) -> str | None:
    """Why *transcript* is not the harness's transcript of *session*, or ``None`` when it is."""
    if not SESSION.match(session):
        return f'the payload names no harness session id ({session!r})'
    if not transcript:
        return 'the payload names no transcript_path'
    projects, path = harness_projects().resolve(), Path(transcript).resolve()
    if path.parent.parent != projects or path.name != f'{session}.jsonl':
        return f'transcript_path {Path(transcript).as_posix()} is not {projects.as_posix()}/<project>/{session}.jsonl'
    return None


def _human(entry: dict[str, object], session: object) -> bool:
    """Whether transcript line *entry* is a main-thread user message of *session*, no meta line or tool result."""
    origin = entry.get('origin')
    return (
        entry.get('type') == 'user'
        and entry.get('sessionId') == session
        and not (entry.get('isSidechain') or entry.get('isMeta') or entry.get('toolUseResult') is not None)
        and (origin is None or (isinstance(origin, dict) and cast('dict[str, object]', origin).get('kind') == 'human'))
    )


def _text(entry: dict[str, object]) -> str | None:
    """The typed text of message line *entry*: its string content or its text blocks (a tool_result block: none)."""
    message = entry.get('message')
    content = cast('dict[str, object]', message).get('content') if isinstance(message, dict) else None
    if isinstance(content, list):
        blocks = cast('list[object]', content)
        if not all(isinstance(b, dict) and cast('dict[str, object]', b).get('type') == 'text' for b in blocks):
            return None
        return ''.join(str(cast('dict[str, object]', b).get('text', '')) for b in blocks)
    return content if isinstance(content, str) else None


def _plain(text: str) -> str:
    """*text* stripped; a ``!`` bash input with the padding the harness may put inside its tags removed too."""
    shell = _BASH_INPUT.fullmatch(text)
    return f'<bash-input>{shell[1]}</bash-input>' if shell else text.strip()


def _typed(entry: object, grant: Mapping[str, object]) -> bool:
    """Whether transcript line *entry* is the user typing *grant*'s prompt in its session, around its time."""
    if not isinstance(entry, dict):
        return False
    line = cast('dict[str, object]', entry)
    text = _text(line) if _human(line, grant.get('session')) else None
    try:
        stamp = datetime.fromisoformat(str(line.get('timestamp', ''))).timestamp()
    except ValueError:
        return False
    return (
        text is not None
        and _plain(text) == _plain(str(grant.get('prompt', '')))
        and abs(stamp - float(cast('float', grant.get('at', 0)))) <= TYPED_SLACK_S
    )


def unproven(grant: Mapping[str, object]) -> str | None:
    """Why *grant* is not proven typed by the user to the harness, or ``None`` when its transcript proves it."""
    transcript, session = str(grant.get('transcript', '')), str(grant.get('session', ''))
    if 'prompt' not in grant:
        return 'it records no prompt and no transcript (written before grants carried proof, or by hand)'
    if why := off_harness(transcript, session):
        return why
    try:
        lines = Path(transcript).read_text(encoding='utf-8').splitlines()
    except OSError as failed:
        return f'its transcript {Path(transcript).as_posix()} is unreadable ({failed.strerror})'
    for line in reversed(lines):
        with contextlib.suppress(ValueError):
            if _typed(json.loads(line), grant):
                return None
    return f'its transcript {Path(transcript).as_posix()} holds no message the user typed reading {grant["prompt"]!r}'


def transcript_of(session: str) -> Path | None:
    """The harness transcript of *session*: ``<harness projects>/*/<session>.jsonl`` (newest), or ``None``."""
    if not SESSION.match(session):
        return None
    found = sorted(harness_projects().glob(f'*/{session}.jsonl'), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None
