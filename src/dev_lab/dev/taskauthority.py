"""THE USER'S AUTHORITY TO OPEN OR CLOSE A TASK: granted only by the user's own prompt, spent once (ruling 2026-11-23).

Opening or closing a task is REFUSED BY DEFAULT and DETECTABLE WHEN BYPASSED -- not preventable: this hook and the
agent's shell run as one OS user, so the agent could write the store too (prevention needs a privilege boundary).

ONE append-only JSONL store per task ledger, in machine-home state (:func:`store`, keyed by the ledger's resolved
path), holding four events:

* ``requested`` -- an agent's ``python -m dev_lab.dev.task request ...`` (:func:`request`): a short code the user may
  approve, listing its ``items`` (each a ``verb``, ``slug`` and optional ``goal`` and ``seat``; several items are a
  BATCH, :mod:`dev_lab.dev.taskbatch`). It grants nothing by itself;
* ``granted`` -- written ONLY by the ``UserPromptSubmit`` hook row (``python -m dev_lab.dev.taskauthority hook``,
  :func:`main`) when the WHOLE prompt is ``/task open|close <slug> ...`` or ``approve <code>`` naming a live request
  (:func:`grant_from_prompt`): ONE grant per item of the request. A grant lives :data:`TTL_S` and names exactly one
  verb (``open``, ``close`` or ``seat``) and slug;
* ``consumed`` -- :func:`consume`, by the task door's open/close: the newest live unspent PROVEN grant for exactly
  that verb and slug, under a lock; its id goes into ``TASK.md`` ``authority:`` and the opened/closed journal line;
* ``revoked`` -- ``python -m dev_lab.dev.taskauthority revoke <id> --reason "<why>"``, the USER's (an agent's call is
  refused by the TASK-AUTHORITY-FROM-THE-HARNESS deny row): the grant is never spent, and :func:`problem` flags it;
* ``folded`` history from the retired rem store arrives verbatim (:func:`fold`, the migration's), except that rem's
  millisecond ``at`` becomes seconds: unconverted, an unspent folded grant read as live forever (measured 2026-11-25).
  A request or grant is live only while dated no later than now and less than :data:`TTL_S` ago (:func:`_live`).

EVERY ABSENT GRANT SAYS WHY (every-wall-teaches; measured 2026-11-25: ``approve 294277`` came 36 min after its request
and its session ran a dev-lab older than this row, so nothing was written and nothing said). An ``approve`` that grants
nothing is answered at the prompt (:func:`_unapproved`); a refusal names the request it found and whether it expired
or no approval reached the row -- which is live only where the session repo's own ``.venv`` dev-lab carries it
(:data:`_NOT_LIVE`).

THE DECIDER SEAT (TASK-DECIDER-DECLARED, workflow design section 1): a task whose ``TASK.md`` declares
``deciders: <machine or login@machine>, ...`` takes a decision only from such a seat (:func:`refuse_undeclared_decider`,
:func:`seat`); a task declaring none takes it from any session on its branch.

:func:`problem` is the detection: an id the history does not hold as granted and consumed is an error; no history at
all (another machine) is only a warning.

A GRANT PROVES THE HARNESS (measured 2026-12-03: a synthetic ``UserPromptSubmit`` payload piped into the hook from an
agent's shell recorded grant ``6197eca2e022``). The payload on stdin is the agent's to write, and a pipe from the hook
runner cannot be told from a pipe from an agent's shell (both are children of the harness, same user, same env), so
the payload alone proves nothing. The proof is the harness's own TRANSCRIPT: a grant is recorded only when the
payload's ``transcript_path`` is ``<harness config>/projects/<project>/<session_id>.jsonl`` (:func:`harness_projects`),
and it is SPENT only when that transcript holds the prompt as a message the user typed (:func:`unproven`): ``type:
user``, same ``sessionId``, no sidechain, meta or tool result, ``origin.kind: human`` where the harness writes one, the
same text, dated within :data:`_TYPED_SLACK_S` of the grant. The check runs at spend time because the harness writes
the prompt to its transcript around the hook, not provably before it. An agent cannot write that transcript through its
tools (WRITES-STAY-IN-THE-TREE refuses a Write/Edit and a shell redirect, ``cp``, ``tee``, ``Out-File`` there); an
interpreter it starts can, as it can write this store -- the residual, closed only by a privilege boundary.

THE USER-RUN APPROVE DOOR (user ruling D127): a session whose hooks are off has no prompt row, so the user grants a
request from a ``!`` prompt instead: ``! python -m dev_lab.dev.taskauthority approve <code>`` (:func:`approve`). The
session is this process's (:func:`~dev_lab.dev.native_session.session_of`, ``CLAUDE_CODE_SESSION_ID``) and its
transcript is ``<harness config>/projects/*/<session>.jsonl``; the grant is recorded only when that transcript holds
the user's bash input of exactly this command (``<bash-input>python -m dev_lab.dev.taskauthority approve
<code></bash-input>``, the harness's shape, measured 2026-12-04) as a human, main-thread, non-tool line dated within
:data:`_TYPED_SLACK_S`. Its ``prompt`` is that line, so :func:`consume` proves it the same way. An agent's own Bash
call is refused by the deny row; were it not, its line in the transcript is a tool call and result, never bash input.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import json
import re
import secrets
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final, cast

from lab_commons.home import part
from lab_commons.log import emit

__all__ = [
    'TTL_S',
    'AuthorityRefused',
    'approve',
    'asks',
    'consume',
    'events',
    'fold',
    'grant_from_prompt',
    'harness_projects',
    'key_of',
    'main',
    'problem',
    'refuse_undeclared_decider',
    'request',
    'requested',
    'revoke',
    'seat',
    'store',
    'transcript_of',
    'unproven',
]

#: How long a grant or request lives, in seconds.
TTL_S: Final = 30 * 60
_COMMAND: Final = re.compile(r'^\s*/task\s+(open|close|seat)\s+([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s|$)')
_APPROVE: Final = re.compile(
    r'^\s*(?:/task\s+)?(?:approve|\u6279\u51c6|\u540c\u610f)\s+([0-9a-f]{6})\s*$',
    re.IGNORECASE,
)
_LOCK_WAIT_S: Final = 30.0
#: How far a typed message's transcript timestamp may lie from its grant's ``at``, in seconds (measured 2026-11-26:
#: the hook recorded its grant 0.8 s after the message's timestamp).
_TYPED_SLACK_S: Final = 120.0
_SESSION: Final = re.compile(r'^[0-9A-Za-z][0-9A-Za-z_-]*$')
#: rem dated its events in epoch MILLISECONDS: an ``at`` above this is one (epoch seconds reach it in the year 5138).
_MS_FLOOR: Final = 1e11
_ROW: Final = 'python -m dev_lab.dev.taskauthority hook'
_APPROVE_DOOR: Final = 'python -m dev_lab.dev.taskauthority approve'
_BASH_INPUT: Final = re.compile(r'\s*<bash-input>\s*(.*?)\s*</bash-input>\s*', re.DOTALL)
#: Why a prompt the user typed wrote no grant: the row that writes grants did not run in the session it was typed in.
_NOT_LIVE: Final = (
    f"the UserPromptSubmit row `{_ROW}` is not live in that session: the session repo's .claude/settings.json runs "
    "`hookdispatch UserPromptSubmit` from that repo's own .venv, and a dev-lab older than the task door lacks the row. "
    'Door: relock that repo onto a dev-lab holding dev_lab.dev.taskauthority (`<venv python> -m dev_lab.dev.dep '
    "--lock-upgrade <repo>` in a lane, or take the forge's relock PR with `python -m dev_lab.dev.forge sync`), "
    're-sync its .venv (`python -m dev_lab.dev.dep --bootstrap <repo>`), and the user types the prompt again'
)


class AuthorityRefused(PermissionError):
    """No live, unspent grant of the user's for this verb and slug."""


def harness_projects() -> Path:
    """Where the Claude Code harness keeps its session transcripts: ``<CLAUDE_CONFIG_DIR or ~/.claude>/projects``."""
    from dev_lab.dev.harness import context  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    config = context().claude_config_dir
    return (Path(config).expanduser() if config else Path.home() / '.claude') / 'projects'


def _off_harness(transcript: str, session: str) -> str | None:
    """Why *transcript* is not the harness's transcript of *session*, or ``None`` when it is."""
    if not _SESSION.match(session):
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
        and abs(stamp - float(cast('float', grant.get('at', 0)))) <= _TYPED_SLACK_S
    )


def unproven(grant: Mapping[str, object]) -> str | None:
    """Why *grant* is not proven typed by the user to the harness, or ``None`` when its transcript proves it."""
    transcript, session = str(grant.get('transcript', '')), str(grant.get('session', ''))
    if 'prompt' not in grant:
        return 'it records no prompt and no transcript (written before grants carried proof, or by hand)'
    if why := _off_harness(transcript, session):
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


def seat() -> tuple[str, str]:
    """Session seat: its machine (:func:`~dev_lab.dev.native_session.machine_name`) and ``login@machine``."""
    from dev_lab.dev.native_session import machine_name  # noqa: PLC0415 -- the machine file, only for a decider check

    machine = machine_name()
    return machine, f'{getpass.getuser()}@{machine}'


def refuse_undeclared_decider(slug: str, fields: dict[str, str], here: tuple[str, str]) -> None:
    """Refuse a decision of *slug* from the seat *here* (machine, login@machine) its ``deciders`` field omits.

    Seats compare case-insensitively; a task declaring no ``deciders`` refuses nobody.
    """
    declared = [d.strip() for d in fields.get('deciders', '').split(',') if d.strip()]
    if not declared or {d.lower() for d in declared} & {h.lower() for h in here}:
        return
    queue = fields.get('queue', '')
    where = (
        f'#{queue} with python -m dev_lab.dev.forge issue comment {queue} "<question>"'
        if queue
        else 'the task\'s queue issue with python -m dev_lab.dev.forge issue comment <number> "<question>"'
    )
    msg = (
        f'task decide refused: {slug} decisions are recorded by the declared decider seat ({", ".join(declared)}); '
        f'you are {here[0]} (TASK-DECIDER-DECLARED). Door: post the question on {where} and continue with '
        'PROPOSED (D266, D267)'
    )
    raise AuthorityRefused(msg)


def key_of(ledger: Path) -> str:
    """The store's key for *ledger*: the first 16 hex of the SHA-256 of its resolved path."""
    return hashlib.sha256(str(ledger.resolve()).encode('utf-8')).hexdigest()[:16]


def store(ledger: Path) -> Path:
    """The one authority history of *ledger*: ``<machine home>/state/task-authority/<key>.jsonl``."""
    return part('state') / 'task-authority' / f'{key_of(ledger)}.jsonl'


@contextlib.contextmanager
def _locked(file: Path) -> Iterator[None]:
    from dev_lab.dev.servelock import held  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    deadline = time.monotonic() + _LOCK_WAIT_S
    while True:
        with held(file.with_suffix('.lock')) as mine:
            if mine:
                yield
                return
        if time.monotonic() > deadline:
            msg = f'the authority store {file.as_posix()} stayed locked {_LOCK_WAIT_S:g} s; retry'
            raise TimeoutError(msg)
        time.sleep(0.02)


def events(ledger: Path) -> list[dict[str, object]]:
    """Every event of *ledger*'s history, in order; an unreadable line is skipped."""
    try:
        text = store(ledger).read_text(encoding='utf-8')
    except OSError:
        return []
    out: list[dict[str, object]] = []
    for line in text.splitlines():
        with contextlib.suppress(ValueError):
            if isinstance(event := json.loads(line), dict):
                out.append(event)
    return out


def _append(file: Path, event: dict[str, object]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open('a', encoding='utf-8', newline='\n') as out:
        out.write(json.dumps(event, ensure_ascii=False) + '\n')


def _live(event: dict[str, object], at: float) -> bool:
    """Whether *event* (a request or a grant) is alive at *at*: dated no later than then, and less than TTL_S before."""
    return 0 <= at - float(event.get('at', 0)) < TTL_S


def _age(event: dict[str, object], at: float) -> str:
    return f'{(at - float(event.get("at", 0))) / 60:.0f} min old'


def asks(event: dict[str, object]) -> list[dict[str, str]]:
    """The items a ``requested`` event lists (a history line written before batches names one at its top level)."""
    items = event.get('items')
    if isinstance(items, list):
        rows = [cast('dict[str, object]', i) for i in cast('list[object]', items) if isinstance(i, dict)]
        return [{k: str(v) for k, v in row.items()} for row in rows]
    return [
        {'verb': str(event.get('verb', '')), 'slug': str(event.get('slug', '')), 'goal': str(event.get('goal', ''))}
    ]


def _of(history: list[dict[str, object]], event: str, **fields: object) -> list[dict[str, object]]:
    return [e for e in history if e.get('event') == event and all(e.get(k) == v for k, v in fields.items())]


def _unapproved(history: list[dict[str, object]], code: str, at: float) -> tuple[str, str]:
    """``(why, asked)``: why ``approve <code>`` grants nothing at *at*, and the ``<verb> <slug>`` it asked for."""
    if granted := _of(history, 'granted', code=code):
        asked = ', '.join(f'{g["verb"]} {g["slug"]}' for g in granted)
        return f'the code {code} already granted {asked}', asked
    if not (requests := _of(history, 'requested', code=code)):
        return f'no request holds the code {code}', '<open|close> <slug>'
    asked = ', '.join(f'{i["verb"]} {i["slug"]}' for i in asks(requests[-1]))
    return f'request {code} ({asked}) is {_age(requests[-1], at)}, past its {TTL_S // 60}-min life', asked


def _why_absent(history: list[dict[str, object]], verb: str, slug: str, at: float) -> str:
    """Why no live grant to *verb* task *slug* exists at *at*, read off the requests and grants the store holds."""
    asked = [e for e in _of(history, 'requested') if any((i['verb'], i['slug']) == (verb, slug) for i in asks(e))]
    if not asked:
        return f'no request and no grant is recorded: if the user typed `/task {verb} {slug}`, {_NOT_LIVE}'
    last, code = asked[-1], asked[-1].get('code')
    if _of(history, 'granted', code=code):
        return f'request {code} was approved, and its grant is spent or past its {TTL_S // 60}-min life'
    if not _live(last, at):
        return f'request {code} is {_age(last, at)}, past its {TTL_S // 60}-min life: `approve {code}` grants nothing'
    return f'request {code} ({_age(last, at)}) has no grant: the user has not replied `approve {code}`, or {_NOT_LIVE}'


def request(ledger: Path, items: Sequence[dict[str, str]], *, now: float | None = None) -> str:
    """Record an agent's request for *items* (each ``verb``, ``slug``, optional ``goal``, ``seat``); its code.

    The user approves every item at once with ``approve <code>``.
    """
    file, code = store(ledger), secrets.token_hex(3)
    with _locked(file):
        _append(file, {'event': 'requested', 'code': code, 'items': [dict(i) for i in items],
                       'at': time.time() if now is None else now})  # fmt: skip
    return code


def requested(ledger: Path, code: str) -> list[dict[str, str]]:
    """The items of the request holding *code*; :class:`AuthorityRefused` naming the door when none does."""
    if found := _of(events(ledger), 'requested', code=code):
        return asks(found[-1])
    msg = f'no request holds the code {code}.\nDoor: python -m dev_lab.dev.task request ... records one'
    raise AuthorityRefused(msg)


def grant_from_prompt(
    ledger: Path, prompt: str, session: str = '', *, transcript: str = '', now: float | None = None
) -> list[dict[str, object]] | None:
    """The grants the user's *prompt* makes (written to the store, one per item), or ``None`` for any other prompt.

    :class:`AuthorityRefused` when *transcript* is not the harness's transcript of *session*: a payload naming none
    was not handed over by the harness. The grant records both, and :func:`consume` spends it only once proven.
    """
    at = time.time() if now is None else now
    if (_COMMAND.match(prompt) or _APPROVE.match(prompt)) and (why := _off_harness(transcript, session)):
        msg = f"no grant recorded: {why}; a grant is recorded only from the harness's own prompt (its transcript)"
        raise AuthorityRefused(msg)
    if command := _COMMAND.match(prompt):
        wanted, code = [(command[1], command[2])], None
    elif approval := _APPROVE.match(prompt):
        code = approval[1].lower()
        if not (wanted := _asked(ledger, code, at)):
            return None
    else:
        return None
    return _record(ledger, wanted, code=code, prompt=prompt, session=session, transcript=transcript, at=at)


def _asked(ledger: Path, code: str, at: float) -> list[tuple[str, str]]:
    """The ``(verb, slug)`` items of live, ungranted request *code*; ``[]`` when there is none."""
    history = events(ledger)
    used = {e.get('code') for e in history if e.get('event') == 'granted'}
    asked = [e for e in _of(history, 'requested', code=code) if code not in used and _live(e, at)]
    return [(i['verb'], i['slug']) for i in asks(asked[-1])] if asked else []


def _record(
    ledger: Path,
    wanted: Sequence[tuple[str, str]],
    *,
    code: str | None,
    prompt: str,
    session: str,
    transcript: str,
    at: float,
) -> list[dict[str, object]]:
    """Append one grant per *wanted* item, each carrying its proof (*prompt*, *session*, *transcript*)."""
    digest = hashlib.sha256(prompt.encode('utf-8')).hexdigest()[:16]
    grants: list[dict[str, object]] = [
        {'event': 'granted', 'id': secrets.token_hex(6), 'verb': verb, 'slug': slug, 'session': session,
         'promptHash': digest, 'prompt': prompt, 'transcript': transcript, 'at': at,
         **({'code': code} if code else {})}
        for verb, slug in wanted
    ]  # fmt: skip
    file = store(ledger)
    with _locked(file):
        for grant in grants:
            _append(file, grant)
    return grants


def transcript_of(session: str) -> Path | None:
    """The harness transcript of *session*: ``<harness projects>/*/<session>.jsonl`` (newest), or ``None``."""
    if not _SESSION.match(session):
        return None
    found = sorted(harness_projects().glob(f'*/{session}.jsonl'), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def approve(
    ledger: Path, code: str, session: str | None = None, *, now: float | None = None
) -> list[dict[str, object]]:
    """The user-run door (D127): grant request *code* when *session*'s transcript shows the user's ``!`` input of it.

    *session* defaults to this process's harness session (:func:`_spender`). :class:`AuthorityRefused` names why
    nothing was granted: no session, no transcript, no such bash input of the user's within :data:`_TYPED_SLACK_S`, or
    no live request *code*.
    """
    at = time.time() if now is None else now
    here = _spender() if session is None else session
    code = code.lower()
    if not re.fullmatch(r'[0-9a-f]{6}', code):
        msg = f'{code!r} is no request code (six hex digits)'
        raise AuthorityRefused(msg)
    if not here:
        msg = 'this process runs in no harness session (CLAUDE_CODE_SESSION_ID is unset)'
        raise AuthorityRefused(msg)
    transcript = transcript_of(here)
    if transcript is None:
        msg = f'no transcript {harness_projects().as_posix()}/*/{here}.jsonl of session {here!r}'
        raise AuthorityRefused(msg)
    prompt = f'<bash-input>{_APPROVE_DOOR} {code}</bash-input>'
    proof = {'prompt': prompt, 'session': here, 'transcript': str(transcript), 'at': at}
    if why := unproven(proof):
        msg = f'{why}: only the user typing `! {_APPROVE_DOOR} {code}` in session {here!r} grants it'
        raise AuthorityRefused(msg)
    if not (wanted := _asked(ledger, code, at)):
        why, _ = _unapproved(events(ledger), code, at)
        msg = f'approve {code} granted nothing: {why}'
        raise AuthorityRefused(msg)
    return _record(ledger, wanted, code=code, prompt=prompt, session=here, transcript=str(transcript), at=at)


def _spender() -> str:
    """The native harness session spending a grant (:func:`~dev_lab.dev.native_session.session_of`); ``''`` outside."""
    from dev_lab.dev.native_session import session_of  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    try:
        return session_of()
    except ValueError:
        return ''


def _other_session(grant: Mapping[str, object], here: str) -> str | None:
    """Why *grant* may not be spent by session *here*: it was granted to another session, or *here* is none."""
    granted = str(grant.get('session', ''))
    if here == granted:
        return None
    if not here:
        return f'it was granted to session {granted!r} and this process runs in no harness session'
    return f'it was granted to session {granted!r}, and session {here!r} spends it: only the granting session may'


def consume(
    ledger: Path, verb: str, slug: str, *, now: float | None = None, dry_run: bool = False, session: str | None = None
) -> str:
    """Spend the newest live unspent grant for exactly *verb* and *slug*; its id. :class:`AuthorityRefused` else.

    The grant must be the spending *session*'s (default: this process's harness session, :func:`_spender`) and
    proven typed by the user (:func:`unproven`). *dry_run* finds the grant and refuses the same way, but spends nothing.
    """
    at, file = time.time() if now is None else now, store(ledger)
    with _locked(file):
        history = events(ledger)
        spent = {e.get('id') for e in history if e.get('event') in {'consumed', 'revoked'}}
        live = [e for e in _of(history, 'granted', verb=verb, slug=slug) if e.get('id') not in spent and _live(e, at)]
        here = _spender() if session is None else session
        why = {str(e.get('id')): _other_session(e, here) or unproven(e) for e in live}
        if live and all(why.values()):
            last = str(max(live, key=lambda e: float(cast('float', e.get('at', 0)))).get('id'))
            msg = (
                f'no user authority to {verb} task {slug}: grant {last} cannot be spent here -- {why[last]}.\n'
                f'Door: the user types `/task {verb} {slug}` in the spending session, or that session runs '
                f'`python -m dev_lab.dev.task request {verb} {slug} "<goal>"` and the user replies `approve <code>`'
            )
            raise AuthorityRefused(msg)
        live = [e for e in live if why[str(e.get('id'))] is None]
        if not live:
            msg = (
                f"no user authority to {verb} task {slug}: a grant comes only from the user's own prompt, live "
                f'{TTL_S // 60} min; {_why_absent(history, verb, slug, at)}.\nDoor: the user types `/task {verb} '
                f'{slug}`, or run `python -m dev_lab.dev.task request {verb} {slug} "<goal>"` and the user replies '
                f'`approve <code>`'
            )
            raise AuthorityRefused(msg)
        hit = max(live, key=lambda e: float(e.get('at', 0)))
        if dry_run:
            return str(hit['id'])
        _append(file, {'event': 'consumed', 'id': hit['id'], 'verb': verb, 'slug': slug, 'at': at})
    return str(hit['id'])


def problem(ledger: Path, slug: str, authority: str) -> tuple[str, str] | None:
    """``(level, why)`` when *authority* does not hold up for opening *slug*; ``None`` when it does."""
    history = events(ledger)
    if not history:
        return 'warning', 'no local authority history for this ledger -- cannot be checked on this machine'
    mine = [e for e in history if e.get('id') == authority]
    if not any(e.get('event') == 'granted' for e in mine):
        return 'error', f'authority {authority} is not in the authority history'
    if revoked := [e for e in mine if e.get('event') == 'revoked']:
        return 'error', f'authority {authority} was revoked: {revoked[-1].get("reason", "")}'
    if not any(e.get('event') == 'consumed' and e.get('verb') == 'open' and e.get('slug') == slug for e in mine):
        return 'error', f'authority {authority} was not consumed by opening {slug}'
    return None


def fold(ledger: Path, lines: Sequence[str]) -> int:
    """Append each JSON event line of a retired history not already in the store; how many were added."""
    file = store(ledger)
    with _locked(file):
        have = {json.dumps(e, sort_keys=True) for e in events(ledger)}
        added = 0
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if isinstance(stamp := event.get('at'), int | float) and stamp > _MS_FLOOR:
                event['at'] = stamp / 1000  # rem's milliseconds, migrated once here
            if (canon := json.dumps(event, sort_keys=True)) not in have:
                _append(file, event)
                have.add(canon)
                added += 1
    return added


def revoke(ledger: Path, authority: str, reason: str, *, now: float | None = None) -> None:
    """Record that grant *authority* is revoked for *reason*: it is never spent. ``LookupError`` for an unknown id."""
    file = store(ledger)
    with _locked(file):
        if not _of(events(ledger), 'granted', id=authority):
            msg = f'no grant {authority} in {file.as_posix()}: nothing to revoke'
            raise LookupError(msg)
        _append(file, {'event': 'revoked', 'id': authority, 'reason': reason, 'by': getpass.getuser(),
                       'at': time.time() if now is None else now})  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.taskauthority',
        description="The user's authority to open, seat or close a task. Its verbs belong to the harness and the "
        'user; an agent running any is refused (TASK-AUTHORITY-FROM-THE-HARNESS).',
    )
    verbs = parser.add_subparsers(dest='verb', required=True)
    verbs.add_parser('hook', help="the UserPromptSubmit row: reads the harness's payload on stdin")
    door = verbs.add_parser('approve', help='grant a request: the user, from a `!` prompt, when hooks are off (D127)')
    door.add_argument('code', help='the request code, e.g. 2c4bd7')
    gone = verbs.add_parser('revoke', help='revoke a recorded grant: the user, from a `!` prompt')
    gone.add_argument('authority', help='the grant id, e.g. 6197eca2e022')
    gone.add_argument('--reason', required=True, help='why, recorded with the revocation')
    return parser


def _approve_door(code: str) -> int:
    """``approve <code>``, the user's `!` door (D127): 0 with the grants named, 1 with why none was recorded."""
    from dev_lab.dev.taskledger import LedgerUnresolvedError, ledger  # noqa: PLC0415

    try:
        grants = approve(ledger(), code)
    except (AuthorityRefused, ValueError, OSError, LedgerUnresolvedError, TimeoutError) as failed:
        emit(f'[task] approve refused: {failed}')
        return 1
    for grant in grants:
        verb, slug = grant['verb'], grant['slug']
        emit(f'[task] the user granted {verb} {slug} (authority {grant["id"]}, {TTL_S // 60} min)')
    emit(f'[task] apply them in order: python -m dev_lab.dev.task apply {code.lower()}')
    return 0


def main(argv: Sequence[str] | None = None, *, stdin: object = None) -> int:
    """``hook``: the ``UserPromptSubmit`` row, exit 0; ``approve <code>``; ``revoke <id>``. Usage never reads stdin."""
    try:
        args = _parser().parse_args(sys.argv[1:] if argv is None else list(argv))
    except SystemExit as done:  # --help or a usage error: argparse has said it, and stdin stays unread
        return int(done.code or 0)
    from dev_lab.dev.taskledger import LedgerUnresolvedError, ledger  # noqa: PLC0415

    if args.verb == 'approve':
        return _approve_door(args.code)
    if args.verb == 'revoke':
        try:
            revoke(ledger(), args.authority, args.reason)
        except (LookupError, OSError, LedgerUnresolvedError, TimeoutError) as failed:
            emit(f'[task] revoke refused: {failed}')
            return 1
        emit(f'[task] grant {args.authority} revoked: it is never spent')
        return 0
    try:
        raw: object = json.load(stdin or sys.stdin)  # type: ignore[arg-type]
        payload = cast('dict[str, object]', raw) if isinstance(raw, dict) else {}
        prompt = payload.get('prompt')
        if isinstance(prompt, str) and (_COMMAND.match(prompt) or _APPROVE.match(prompt)):
            grants = grant_from_prompt(ledger(), prompt, str(payload.get('session_id', '')),
                                       transcript=str(payload.get('transcript_path', '')))  # fmt: skip
            for grant in grants or ():
                verb, slug = grant['verb'], grant['slug']
                emit(f'[task] the user granted {verb} {slug} (authority {grant["id"]}, {TTL_S // 60} min): '
                     f'python -m dev_lab.dev.task {verb} {slug} ...')  # fmt: skip
            if grants and 'code' in grants[0]:
                emit(f'[task] or apply them in order: python -m dev_lab.dev.task apply {grants[0]["code"]}')
            if grants is None and (approval := _APPROVE.match(prompt)):
                code = approval[1].lower()
                why, asked = _unapproved(events(ledger()), code, time.time())
                emit(f'[task] approve {code} granted nothing: {why}.\nDoor: python -m dev_lab.dev.task request '
                     f'{asked} "<goal>", and the user approves the new code')  # fmt: skip
    except (ValueError, OSError, LedgerUnresolvedError, TimeoutError) as failed:
        emit(f'[task] the task command was not granted: {failed}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
