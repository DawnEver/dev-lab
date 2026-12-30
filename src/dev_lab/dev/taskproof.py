"""A TASK GRANT'S PROOF: the harness transcript shows the user typed its prompt (:mod:`dev_lab.dev.taskauthority`).

A payload on stdin proves nothing (an agent's shell can pipe one), so a grant is recorded only when it names the
harness's own transcript of its session (:func:`off_harness`), and it is spent only when that transcript holds the
prompt as a message the user typed, dated within :data:`TYPED_SLACK_S` of the grant (:func:`unproven`).
:func:`transcript_of` finds a session's transcript for the user-run ``approve`` door (D127).

A RULING'S PROOF is the same reading (the D487-D503 gap, 2026-12-04): :func:`user_said` finds words the user typed in
a session's transcript, read directly so no hook need have run (hooks may be off, D500). A tool result, a meta line
(a peer's cross-session message, a notification), a channel message from a sender the machine does not declare and
a block inside a typed prompt that the user did not word -- fenced, tagged or ``>``-quoted, i.e. pasted -- are not
the user's words; the user's own line beside such a block is (a short reason
then verifies as the whole of the prompt outside its pasted blocks).

A COMPACTION'S SUMMARY IS THE AGENT'S, NOT THE USER'S (:data:`_NOT_TYPED`, 2026-12-27): the harness writes it as a
``user`` line with no ``origin``, marked ``isCompactSummary``. Read as typed, whatever an agent wrote into a summary
proved itself.

A MID-TURN MESSAGE IS THE USER'S WORDS ONLY IN THE HARNESS'S OWN LINE (:func:`_queued`). Read off real transcripts
(2026-12-04): a message typed while a turn runs is written as its OWN top-level transcript line, ``type:
attachment`` with ``attachment: {type: queued_command, commandMode: prompt, origin: {kind: human}, humanTurn: true,
prompt: <the raw words>}``; the wrapping the model sees ("The user sent a new message while you were working: ...")
lives only in that line's ``rendered`` copy and in ``api-request-blob`` lines, neither read here. A tool's output
is a string nested inside a ``user`` line's ``tool_result`` block (and its ``toolUseResult``) and never becomes a
top-level line, so a command printing that sentence proves nothing. A peer's, a channel's, a coordinator's or a
task notification's queued line carries another ``origin`` kind and no ``humanTurn``, and is refused.

A DECLARED CHANNEL'S MESSAGE IS THE USER'S WORDS (D166, user ruling 2026-12-09; :func:`_channel`). A message through a
channel the machine declares for its user (the session bridge) IS the user. Read off real transcripts (2026-12-09):
it is a ``user`` line (``isMeta``) or a queued attachment whose ``origin`` is ``{kind: channel, server: <source>}``
and whose text is exactly one ``<channel source=.. user=.. user_id=.. declared=..>`` block; its body counts when
that source and sender id are the machine's own declaration (:func:`.devschema.declared_channels`), re-read here, so
the tag's ``declared`` attribute neither proves nor refuses anything: a bridge that read no declaration at its start
tags the user ``false`` for its whole life (user ruling 2026-12-14). Any other channel line is refused.

A RESUMED SESSION KEEPS ITS FIRST TRANSCRIPT (read off a real transcript, 2026-12-05): a session resumed after
compaction under a NEW native id (``1cbf808f``) goes on writing ``<old id>.jsonl`` (``141a77d8``), each new line
carrying ``sessionId: <old>`` beside ``session_id: <new>``, while the harness hands the new id to the env and the hook
payload. So a line is a session's when EITHER field names it (:func:`_mine`), a transcript is a session's when it is
named for it or carries a line of it (:func:`belongs`), and :func:`transcript_of` finds it either way.

A CODEX OR ANTIGRAVITY SESSION is proven by that harness's own transcript, as strictly
(:mod:`dev_lab.dev.codextranscript`, :mod:`dev_lab.dev.agytranscript`): every reader here takes its lines from
:func:`_said_by`, whichever of the three harnesses wrote them.
"""

from __future__ import annotations

import contextlib
import json
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

from dev_lab.dev import agytranscript, codextranscript, devschema

__all__ = [
    'REASON_WORDS',
    'SESSION',
    'TYPED_SLACK_S',
    'Mangled',
    'Said',
    'Unsaid',
    'any_holds',
    'belongs',
    'declared',
    'harness_projects',
    'off_harness',
    'own_words',
    'session_here',
    'transcript_of',
    'typed_texts',
    'unproven',
    'user_said',
]

#: How far a typed message's transcript timestamp may lie from its grant's ``at``, in seconds (measured 2026-11-26:
#: the hook recorded its grant 0.8 s after the message's timestamp).
TYPED_SLACK_S: Final = 120.0
#: A harness session id's shape.
SESSION: Final = re.compile(r'^[0-9A-Za-z][0-9A-Za-z_-]*$')
_BASH_INPUT: Final = re.compile(r'\s*<bash-input>\s*(.*?)\s*</bash-input>\s*', re.DOTALL)
#: Words fewer than this verify only as a WHOLE prompt: a fragment such as ``yes`` sits in any session.
REASON_WORDS: Final = 3
#: A block inside a typed prompt that the user did not word: fenced, tagged (a ``!`` bash input is the user's own) or
#: a ``>`` quote line -- pasted text.
_QUOTED: Final = re.compile(
    r'```.*?```|<(?!bash-input\b)([A-Za-z][\w-]*)\b[^>]*>.*?</\1>|^[ \t]*>[^\n]*', re.DOTALL | re.MULTILINE
)

#: A channel line's whole text as the harness writes it: one tag, attributes in the bridge's fixed order, then a body.
_CHANNEL: Final = re.compile(
    r'\s*<channel source="([^"<>]+)" user="[^"<>]*" user_id="([^"<>]+)" declared="(?:true|false)">'
    r'\n?(.*?)\n?</channel>\s*',
    re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class Said:
    """Words the user typed: the words (whitespace collapsed), the session and the UTC day of the prompt."""

    words: str
    session: str
    day: str


class Unsaid(ValueError):
    """Why words are not proven typed by the user in a session."""


class Mangled(Unsaid):
    """Words that lost characters on their way in (U+FFFD, or a ``??`` run the transcript lacks): never stored."""


def harness_projects() -> Path:
    """Where the Claude Code harness keeps its session transcripts: ``<CLAUDE_CONFIG_DIR or ~/.claude>/projects``."""
    from dev_lab.dev.harness import context  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    config = context().claude_config_dir
    return (Path(config).expanduser() if config else Path.home() / '.claude') / 'projects'


def _resumed_mark(session: str) -> str:
    """The raw text a transcript line written under a resumed *session* holds (``"session_id":"<id>"``)."""
    return f'"session_id":"{session}"'


def belongs(path: Path, session: str) -> bool:
    """Whether transcript *path* is *session*'s: named ``<session>.jsonl``, or carrying a line of resumed *session*.

    The raw mark is unforgeable by a tool's output: inside a JSON string its quotes are escaped.
    """
    if path.name == f'{session}.jsonl' or codextranscript.holds(path, session) or agytranscript.holds(path, session):
        return True
    try:
        return _resumed_mark(session) in path.read_text(encoding='utf-8')
    except OSError:
        return False


def off_harness(transcript: str, session: str, *, prompting: bool = False) -> str | None:
    """Why *transcript* is not the harness's transcript of *session*, or ``None`` when it is (:func:`belongs`).

    *prompting*: judged inside the ``UserPromptSubmit`` hook, where a RESUMED session's transcript (the old
    ``<old id>.jsonl``) may hold no line of the new id yet -- the harness writes the prompt around the hook, so the
    first prompt after a resume, often the user's ``approve <code>``, was refused and recorded no grant (2026-12-05).
    There only the place is judged; the spend re-proves the whole (:func:`unproven`, ``prompting`` false).
    """
    if not SESSION.match(session):
        return f'the payload names no harness session id ({session!r})'
    if not transcript:
        return 'the payload names no transcript_path'
    projects, path = harness_projects().resolve(), Path(transcript).resolve()
    if codextranscript.holds(path, session) or agytranscript.holds(path, session):
        return None
    if path.parent.parent != projects or not (prompting or belongs(path, session)):
        return (
            f'transcript_path {Path(transcript).as_posix()} is not {projects.as_posix()}/<project>/{session}.jsonl '
            f"and carries no line of session {session!r} resumed into it, nor Codex's own under "
            f"{codextranscript.home().as_posix()}, nor Antigravity's own under {agytranscript.home().as_posix()}"
        )
    return None


def _mine(entry: dict[str, object], session: object) -> bool:
    """Whether transcript line *entry* was written by *session*: its ``sessionId``, or ``session_id`` once resumed."""
    return session in {entry.get('sessionId'), entry.get('session_id')}


#: The marks of a ``user`` line the user did not type: a subagent's, a meta line, a compaction's summary.
_NOT_TYPED: Final = ('isSidechain', 'isMeta', 'isCompactSummary', 'isVisibleInTranscriptOnly')


def _human(entry: dict[str, object], session: object) -> bool:
    """Whether transcript line *entry* is a main-thread message the user typed in *session* (:data:`_NOT_TYPED`)."""
    origin = entry.get('origin')
    return (
        entry.get('type') == 'user'
        and _mine(entry, session)
        and not (any(entry.get(mark) for mark in _NOT_TYPED) or entry.get('toolUseResult') is not None)
        and (origin is None or (isinstance(origin, dict) and cast('dict[str, object]', origin).get('kind') == 'human'))
    )


def _queued(entry: dict[str, object], session: object) -> str | None:
    """The words of *entry* when it is the harness's line for a message the user typed MID-TURN in *session*."""
    attachment = entry.get('attachment')
    if (
        entry.get('type') != 'attachment'
        or not _mine(entry, session)
        or entry.get('isSidechain')
        or entry.get('isMeta')
        or not isinstance(attachment, dict)
    ):
        return None
    queued = cast('dict[str, object]', attachment)
    prompt = queued.get('prompt')
    human = (
        queued.get('type') == 'queued_command'
        and queued.get('commandMode') == 'prompt'
        and queued.get('origin') == {'kind': 'human'}
        and queued.get('humanTurn') is True
    )
    return prompt if human and isinstance(prompt, str) else None


def declared() -> Mapping[str, str]:
    """Return this machine's channel declaration (source -> its user's id); empty when unreadable: no authority."""
    try:
        return devschema.declared_channels()
    except ValueError:
        return {}


def _channel(entry: dict[str, object], session: object) -> str | None:
    """The body of *entry* when it is a message from a channel the machine declares for its user, in *session* (D166).

    The line is the harness's own: a top-level ``user`` line or a queued attachment, origin ``{kind: channel}``.
    """
    if entry.get('isSidechain') or not _mine(entry, session):
        return None
    attachment = entry.get('attachment')
    if entry.get('type') == 'user' and entry.get('toolUseResult') is None:
        origin, text = entry.get('origin'), _text(entry)
    elif entry.get('type') == 'attachment' and isinstance(attachment, dict):
        queued = cast('dict[str, object]', attachment)
        if queued.get('type') != 'queued_command' or queued.get('commandMode') != 'prompt':
            return None
        origin, text = queued.get('origin'), queued.get('prompt')
    else:
        return None
    if not isinstance(origin, dict) or not isinstance(text, str):
        return None
    tag = _CHANNEL.fullmatch(text)
    origin = cast('dict[str, object]', origin)
    if tag is None or origin.get('kind') != 'channel' or origin.get('server') != tag[1] or '</channel>' in tag[3]:
        return None
    return tag[3] if declared().get(tag[1]) == tag[2] else None


def _said_in(entry: object, session: object) -> str | None:
    """The words the user typed in transcript line *entry* of *session*.

    A top-level prompt, a mid-turn message or a message through a channel the machine declares for its user (D166).
    """
    if not isinstance(entry, dict):
        return None
    line = cast('dict[str, object]', entry)
    if _human(line, session):
        return _text(line)
    return _queued(line, session) or _channel(line, session)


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


def _said_by(transcript: Path, session: str) -> Iterator[tuple[str, str]]:
    """Everything the user typed in *session*, first to last, each with its line's timestamp.

    A prompt typed MID-TURN counts (:func:`_queued`): measured 2026-12-05, ``approve bf215a`` was such a line.
    """
    if codextranscript.holds(transcript, session):
        yield from codextranscript.said(transcript, session)
        return
    if agytranscript.holds(transcript, session):
        yield from agytranscript.said(transcript, session)
        return
    with transcript.open(encoding='utf-8') as lines:
        for line in lines:
            with contextlib.suppress(ValueError):
                entry: object = json.loads(line)
                if (text := _said_in(entry, session)) is not None:
                    yield text, str(cast('dict[str, object]', entry).get('timestamp', ''))


def _typed(text: str, said_at: str, grant: Mapping[str, object]) -> bool:
    """Whether *text*, typed at *said_at*, is *grant*'s prompt around its time."""
    try:
        stamp = datetime.fromisoformat(said_at).timestamp()
    except ValueError:
        return False
    return (
        _plain(text) == _plain(str(grant.get('prompt', '')))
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
        if any(_typed(text, said_at, grant) for text, said_at in _said_by(Path(transcript), session)):
            return None
    except OSError as failed:
        return f'its transcript {Path(transcript).as_posix()} is unreadable ({failed.strerror})'
    return f'its transcript {Path(transcript).as_posix()} holds no message the user typed reading {grant["prompt"]!r}'


def typed_shell(transcript: Path, session: str, at: float, line: re.Pattern[str]) -> str | None:
    """The text of the newest ``!`` bash input the user typed in *session* near *at* with a line that IS *line*.

    The input's lines are judged one by one (a leading ``!`` dropped), each by ``fullmatch``: a line that only names
    the command, or runs more after it, is not it. ``None`` when no such input is within :data:`TYPED_SLACK_S`.
    """
    try:
        lines = transcript.read_text(encoding='utf-8').splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not _human(cast('dict[str, object]', entry), session):
            continue
        text = _text(cast('dict[str, object]', entry))
        shell = _BASH_INPUT.fullmatch(text) if text is not None else None
        try:
            stamp = datetime.fromisoformat(str(cast('dict[str, object]', entry).get('timestamp', ''))).timestamp()
        except ValueError:
            continue
        if shell is None or abs(stamp - at) > TYPED_SLACK_S:
            continue
        if any(line.fullmatch(part.strip().removeprefix('!').strip()) for part in shell[1].splitlines()):
            return text
    return None


def transcript_of(session: str) -> Path | None:
    """The harness transcript of *session*, or ``None``.

    ``<harness projects>/*/<session>.jsonl`` (newest) when one exists, else Antigravity's or Codex's own of it, else
    the newest transcript a RESUMED *session* writes into (:func:`belongs`).
    """
    if not SESSION.match(session):
        return None
    found = sorted(harness_projects().glob(f'*/{session}.jsonl'), key=lambda p: p.stat().st_mtime)
    if found:
        return found[-1]
    if other := agytranscript.transcript_of(session) or codextranscript.transcript_of(session):
        return other
    every = sorted(harness_projects().glob('*/*.jsonl'), key=lambda p: p.stat().st_mtime, reverse=True)
    return next((path for path in every if belongs(path, session)), None)


def session_here() -> str:
    """The native harness session of this process (:func:`~dev_lab.dev.native_session.session_of`), ``''`` outside."""
    from dev_lab.dev.native_session import session_of  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    try:
        return session_of()
    except ValueError:
        return ''


def _spaced(text: str) -> str:
    """*text* as compared: NFKC (full-width forms read as their plain ones), whitespace collapsed to one space."""
    return ' '.join(unicodedata.normalize('NFKC', text).split())


def _wide(char: str) -> bool:
    return unicodedata.east_asian_width(char) == 'W'


def _count(words: str) -> int:
    """How many words *words* holds: a whitespace token each, a CJK character half a one (CJK has no spaces)."""
    wide = sum(map(_wide, words))
    return len(''.join(c for c in words if not _wide(c)).split()) + wide // 2


def _joined(left: str, right: str) -> bool:
    """Whether *left* and *right* sit inside one Latin word (a CJK neighbor bounds a phrase)."""
    return all(c.isalnum() and not _wide(c) for c in (left, right))


def own_words(text: str) -> str:
    """Typed *text* with its pasted blocks blanked out: what the user worded themselves.

    A pasted block is fenced, tagged (the harness's pasted-content wrapper too) or ``>``-quoted.
    """
    return _QUOTED.sub(' ', text)


def _holds(text: str, words: str) -> bool:
    """Whether typed *text* holds *words* in the user's own wording, outside its pasted blocks.

    A short reason must be all of the prompt's own words; a long one a phrase of them, not inside a Latin word.
    """
    own = _spaced(own_words(text))
    if _count(words) < REASON_WORDS:
        return own == words
    at = own.find(words)
    while at >= 0:
        end = at + len(words)
        if not (at and _joined(own[at - 1], words[0])) and not (end < len(own) and _joined(words[-1], own[end])):
            return True
        at = own.find(words, at + 1)
    return False


def _mangled(words: str) -> bool:
    return '\N{REPLACEMENT CHARACTER}' in words or '??' in words


def typed_texts(transcript: Path, session: str) -> list[str]:
    """Everything the user typed in *session*, as its *transcript* holds it, first to last."""
    return [text for text, _ in _said_by(transcript, session)]


def any_holds(said: Iterable[str], words: str) -> bool:
    """Whether one of the prompts *said* holds *words*, read as :func:`user_said` reads them."""
    plain = _spaced(words)
    return bool(plain) and any(_holds(text, plain) for text in said)


def user_said(words: str, session: str | None = None) -> Said:
    """*words* as the user typed them in *session* (default: this process's), read from its harness transcript.

    Raises:
        Unsaid: naming why -- no session, no transcript, or no main-thread prompt or mid-turn message the user
            typed holding *words*.

    """
    here, plain = session_here() if session is None else session, _spaced(words)
    if not plain:
        msg = 'no words were given'
        raise Unsaid(msg)
    if not here:
        msg = 'this process runs in no harness session (no native session id is set)'
        raise Unsaid(msg)
    transcript = transcript_of(here)
    if transcript is None:
        msg = (
            f"no transcript {harness_projects().as_posix()}/*/{here}.jsonl of session {here!r}, none of Codex's "
            f"under {codextranscript.home().as_posix()}, and none of Antigravity's under "
            f'{agytranscript.home().as_posix()}'
        )
        raise Unsaid(msg)
    try:
        typed = list(_said_by(transcript, here))
    except OSError as failed:
        msg = f'the transcript {transcript.as_posix()} is unreadable ({failed.strerror})'
        raise Unsaid(msg) from failed
    for text, said_at in reversed(typed):
        with contextlib.suppress(ValueError):
            if _holds(text, plain):
                return Said(plain, here, datetime.fromisoformat(said_at).astimezone(UTC).date().isoformat())
    if _mangled(plain):
        msg = (
            f'{plain!r} lost characters on its way in (U+FFFD or a "??" run no prompt of session {here!r} holds): '
            'argv crossed a code page. Door: pass the words as UTF-8 with --reason-file <path> (- reads stdin)'
        )
        raise Mangled(msg)
    short = _count(plain) < REASON_WORDS
    msg = (
        f'session {here!r} holds no prompt the user typed containing {plain!r}, top-level or mid-turn'
        + (f' ({REASON_WORDS - 1} words or fewer verify only as a whole prompt)' if short else '')
        + "; a tool result (even one printing the harness's mid-turn sentence), a peer message, a message through a "
        'channel this machine does not declare for its user (declared in hosts-config hosts/<machine>.toml [dev] '
        'channels, read by python -m dev_lab.dev.devhost channels --json), a '
        "notification and a pasted or quoted block are not the user's words"
    )
    raise Unsaid(msg)
