"""THE USER'S AUTHORITY TO OPEN OR CLOSE A TASK: granted only by the user's own prompt, spent once (ruling 2026-11-23).

Opening or closing a task is REFUSED BY DEFAULT and DETECTABLE WHEN BYPASSED -- not preventable: this hook and the
agent's shell run as one OS user, so the agent could write the store too (prevention needs a privilege boundary).

ONE append-only JSONL store per task ledger (:mod:`dev_lab.dev.taskgrantstore`), holding four events:

* ``requested`` -- an agent's ``python -m dev_lab.dev.task request ...`` (:func:`request`): a short code the user may
  approve, listing its ``items`` (each a ``verb``, ``slug`` and optional ``goal`` and ``seat``; several items are a
  BATCH, :mod:`dev_lab.dev.taskbatch`). It grants nothing by itself;
* ``granted`` -- written ONLY by the ``UserPromptSubmit`` hook row (``python -m dev_lab.dev.taskauthority hook``,
  :func:`main`) when the WHOLE prompt is ``/task open|close <slug> ...``, or for every ``approve <code>`` the user
  TYPED in it naming a live request (:func:`grant_from_prompt`, D145: several codes in one prompt, on one line or
  many, beside other words): ONE grant per item of each request, each code at most once. A code in a block the user
  pasted into the prompt grants too (D147): the prompt is the user's, whatever they pasted. A tool result, a peer
  message or a notification never arrives as the prompt, so it never grants. A grant lives
  :data:`GRANT_S` and names exactly one verb (``open``, ``close``, ``seat`` or ``modules``) and slug;
* ``consumed`` -- :func:`consume`, by the task door's open/close: the newest live unspent PROVEN grant for exactly
  that verb and slug, under a lock; its id goes into ``TASK.md`` ``authority:`` and the opened/closed journal line;
* ``revoked`` -- ``python -m dev_lab.dev.taskauthority revoke <id> --reason "<why>"``, the USER's (an agent's call is
  refused by the TASK-AUTHORITY-FROM-THE-HARNESS deny row): the grant is never spent, and :func:`problem` flags it;
* ``folded`` history from the retired rem store arrives verbatim (:func:`~dev_lab.dev.taskgrantstore.fold`, the
  migration's), except that rem's millisecond ``at`` becomes seconds: unconverted, an unspent folded grant read as
  live forever (measured 2026-11-25).
  A request is live for :data:`REQUEST_S`, a grant for :data:`GRANT_S`, and only while dated no later than now
  (:func:`_live`).

EVERY ABSENT GRANT SAYS WHY (every-wall-teaches; measured 2026-11-25: ``approve 294277`` came 36 min after its request
and its session ran a dev-lab older than this row, so nothing was written and nothing said). An ``approve`` that grants
nothing is answered at the prompt (:func:`_unapproved`); a refusal names the request it found and whether it expired
or no approval reached the row -- which is live only where the session repo's own ``.venv`` dev-lab carries it
(:data:`_NOT_LIVE`).

THE DECIDER SEAT (TASK-DECIDER-DECLARED) is :mod:`dev_lab.dev.taskdecider`'s.

:func:`problem` is the detection: an id neither this machine's history nor the SHARED ledger record
(:func:`~dev_lab.dev.taskgrantstore.share`, user ruling D163) holds as granted and consumed is an error -- a grant
issued on another seat verifies through the ledger it published, and a forged id is refused by name everywhere.

A GRANT PROVES THE HARNESS (measured 2026-12-03: a synthetic ``UserPromptSubmit`` payload piped into the hook from an
agent's shell recorded grant ``6197eca2e022``). The payload on stdin is the agent's to write, and a pipe from the hook
runner cannot be told from a pipe from an agent's shell (both are children of the harness, same user, same env), so
the payload alone proves nothing. The proof is the harness's own TRANSCRIPT (:mod:`dev_lab.dev.taskproof`): a grant
is recorded only when the payload names it, and SPENT only when it holds the prompt as a message the user typed.
The check runs at spend time because the harness writes the prompt to its transcript around the hook, not provably
before it. An agent cannot write that transcript through its
tools (WRITES-STAY-IN-THE-TREE refuses a Write/Edit and a shell redirect, ``cp``, ``tee``, ``Out-File`` there); an
interpreter it starts can, as it can write this store -- the residual, closed only by a privilege boundary.

THE USER-RUN APPROVE DOOR (user ruling D127): a session whose hooks are off has no prompt row, so the user grants a
request from a ``!`` prompt instead: ``! python -m dev_lab.dev.taskauthority approve <code>`` (:func:`approve`). The
session is this process's (:func:`~dev_lab.dev.native_session.session_of`, ``CLAUDE_CODE_SESSION_ID``) and its
transcript is ``<harness config>/projects/*/<session>.jsonl``; the grant is recorded only when that transcript holds
the user's bash input of exactly this command (``<bash-input>python -m dev_lab.dev.taskauthority approve
<code></bash-input>``, the harness's shape, measured 2026-12-04) as a human, main-thread, non-tool line dated within
the typed slack. Its ``prompt`` is that line, so :func:`consume` proves it the same way. An agent's own Bash
call is refused by the deny row; were it not, its line in the transcript is a tool call and result, never bash input.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import re
import secrets
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

from lab_commons.log import emit

from dev_lab.dev import _task_transcriptgrant
from dev_lab.dev.taskgrantstore import append, events, heal, locked, share, share_all, shared, store
from dev_lab.dev.taskproof import (
    belongs,
    harness_projects,
    off_harness,
    session_here,
    transcript_of,
    typed_shell,
    unproven,
)

__all__ = [
    'APPROVE_DOOR',
    'GRANT_S',
    'REQUEST_S',
    'AuthorityRefused',
    'approvals',
    'approve',
    'asks',
    'consume',
    'dies',
    'grant_from_prompt',
    'main',
    'problem',
    'proof_missing',
    'request',
    'requested',
    'revoke',
]

#: How long a grant lives, in seconds: from the user's approval to the act it allows.
GRANT_S: Final = 30 * 60
#: How long a request waits for that approval, in seconds (user ruling, toolchain D278): the user answers within a day.
REQUEST_S: Final = 24 * 3600
_COMMAND: Final = re.compile(r'^\s*/task\s+(open|close|seat|modules|allocate)\s+([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s|$)')
_APPROVE: Final = re.compile(
    r'(?<![\w/])(?:/task\s+)?(?:approve|\u6279\u51c6|\u540c\u610f)\s+([0-9a-f]{6})(?![0-9a-z])',
    re.IGNORECASE,
)
_ROW: Final = 'python -m dev_lab.dev.taskauthority hook'
_APPROVE_DOOR: Final = 'python -m dev_lab.dev.taskauthority approve'


def _approve_line(code: str) -> re.Pattern[str]:
    """The approve door for *code* as the user may type it: ANY python interpreter path, or ``uv run python``.

    The proof is that the user typed the line (D127), not which interpreter it names: a box with hooks off has no
    bare ``python`` (the Windows Store stub), so the user types the venv's.
    """
    return re.compile(
        r'(?:uv\s+run\s+)?\S*python(?:3(?:\.\d+)?)?(?:\.exe)?\s+-m\s+dev_lab\.dev\.taskauthority\s+approve\s+'
        + re.escape(code)
    )


#: Why a prompt the user typed wrote no grant: the row that writes grants did not run in the session it was typed in.
_NOT_LIVE: Final = (
    f"the UserPromptSubmit row `{_ROW}` is not live in that session: the session repo's .claude/settings.json runs "
    "`hookdispatch UserPromptSubmit` from that repo's own .venv, and a dev-lab older than the task door lacks the row. "
    'Door: relock that repo onto a dev-lab holding dev_lab.dev.taskauthority (`<venv python> -m dev_lab.dev.dep '
    "--lock-upgrade <repo>` in a lane, or take the forge's relock PR with `python -m dev_lab.dev.forge sync`), "
    're-sync its .venv (`python -m dev_lab.dev.dep --bootstrap <repo>`), and the user types the prompt again'
)


#: Why an ``approve`` typed while the agent works records nothing: the harness hands a message queued mid-turn to the
#: running turn, and no ``UserPromptSubmit`` hook fires for it (only a prompt that starts a turn does), so the row
#: never sees it and no grant is written. The door is a fresh prompt.
_MID_TURN: Final = 'an approve sent while a turn runs is not seen -- send it as a fresh prompt after the turn ends'


#: A prompt the harness hands over that another agent worded: a peer session's message, a task notification. The
#: ``UserPromptSubmit`` row fires for it too (measured: a peer quoting ``approve <code>`` recorded a grant).
_NOT_THE_USER: Final = re.compile(r'<(cross-session-message|task-notification)\b[^>]*>.*?(?:</\1>|\Z)', re.DOTALL)


def approvals(prompt: str) -> list[str]:
    """Every request code the user typed as ``approve <code>`` in *prompt*, once each; an agent's envelope skipped."""
    return list(dict.fromkeys(m[1].lower() for m in _APPROVE.finditer(_NOT_THE_USER.sub('', prompt))))


class AuthorityRefused(PermissionError):
    """No live, unspent grant of the user's for this verb and slug."""


def _live(event: dict[str, object], at: float) -> bool:
    """Whether *event* (a request or a grant) is alive at *at*: dated no later than then, and within its own life."""
    return 0 <= at - float(event.get('at', 0)) < (REQUEST_S if event.get('event') == 'requested' else GRANT_S)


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


def _used(history: list[dict[str, object]]) -> set[tuple[object, object, object]]:
    """The ``(code, verb, slug)`` items whose grant was spent or revoked: no later approval of the code revives one."""
    ended = {e.get('id') for e in history if e.get('event') in {'consumed', 'revoked'}}
    return {(e['code'], e['verb'], e['slug']) for e in _of(history, 'granted') if 'code' in e and e['id'] in ended}


def _unapproved(history: list[dict[str, object]], code: str, at: float) -> tuple[str, str]:
    """``(why, asked)``: why ``approve <code>`` grants nothing at *at*, and the ``<verb> <slug>`` it asked for."""
    if asked := ', '.join(sorted(f'{verb} {slug}' for one, verb, slug in _used(history) if one == code)):
        return f'the code {code} already granted {asked}, and that grant is spent', asked
    if not (requests := _of(history, 'requested', code=code)):
        return f'no request holds the code {code}', '<open|close> <slug>'
    asked = ', '.join(f'{i["verb"]} {i["slug"]}' for i in asks(requests[-1]))
    return f'request {code} ({asked}) is {_age(requests[-1], at)}, past its {REQUEST_S // 3600}-hour life', asked


def _why_absent(history: list[dict[str, object]], verb: str, slug: str, at: float) -> str:
    """Why no live grant to *verb* task *slug* exists at *at*, read off the requests and grants the store holds."""
    asked = [e for e in _of(history, 'requested') if any((i['verb'], i['slug']) == (verb, slug) for i in asks(e))]
    if not asked:
        return f'no request and no grant is recorded: if the user typed `/task {verb} {slug}`, {_NOT_LIVE}'
    last, code = asked[-1], asked[-1].get('code')
    if _of(history, 'granted', code=code):
        return f'request {code} was approved, and its grant is spent or past its {GRANT_S // 60}-min life'
    if not _live(last, at):
        why = f'past its {REQUEST_S // 3600}-hour life: `approve {code}` grants nothing'
        return f'request {code} is {_age(last, at)}, {why}'
    return (
        f'request {code} ({_age(last, at)}) has no grant: the user has not replied `approve {code}` as a prompt '
        f'({_MID_TURN}), or {_NOT_LIVE}'
    )


def request(ledger: Path, items: Sequence[dict[str, str]], *, now: float | None = None) -> str:
    """Record an agent's request for *items* (each ``verb``, ``slug``, optional ``goal``, ``seat``); its code.

    The user approves every item at once with ``approve <code>``.
    """
    file, code = store(ledger), secrets.token_hex(3)
    with locked(file):
        append(file, {'event': 'requested', 'code': code, 'items': [dict(i) for i in items],
                       'at': time.time() if now is None else now})  # fmt: skip
    return code


def dies(now: float | None = None) -> str:
    """The day and hour a request recorded at *now* stops counting (:data:`REQUEST_S`), in this machine's time."""
    end = datetime.fromtimestamp((time.time() if now is None else now) + REQUEST_S, UTC).astimezone()
    return f'{end:%Y-%m-%d %H:%M (UTC%z)}'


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
    codes = [] if _COMMAND.match(prompt) else approvals(prompt)
    if (_COMMAND.match(prompt) or codes) and (why := off_harness(transcript, session, prompting=True)):
        msg = f"no grant recorded: {why}; a grant is recorded only from the harness's own prompt (its transcript)"
        raise AuthorityRefused(msg)
    if command := _COMMAND.match(prompt):
        return _record(ledger, [(command[1], command[2], None)], prompt=prompt, session=session,
                       transcript=transcript, at=at)  # fmt: skip
    wanted = [(verb, slug, code) for code in codes for verb, slug in _asked(ledger, code, at)]  # every code, B162
    return _record(ledger, wanted, prompt=prompt, session=session, transcript=transcript, at=at) or None


def _asked(ledger: Path, code: str, at: float) -> list[tuple[str, str]]:
    """The unspent ``(verb, slug)`` items of live request *code*; ``[]`` when there is none.

    An item granted but not spent is asked again: its first grant may be unprovable or past its life (measured
    2026-12-27: a garbled prompt's grant), and the user's new approval replaces it (:func:`consume`).
    """
    history = events(ledger)
    asked, used = [e for e in _of(history, 'requested', code=code) if _live(e, at)], _used(history)
    return [(i['verb'], i['slug']) for e in asked[-1:] for i in asks(e) if (code, i['verb'], i['slug']) not in used]


def _record(
    ledger: Path,
    wanted: Sequence[tuple[str, str, str | None]],
    *,
    prompt: str,
    session: str,
    transcript: str,
    at: float,
    door: str = '',
) -> list[dict[str, object]]:
    """Append one grant per *wanted* ``(verb, slug, code)``, each with its proof (*prompt*, *session*, *transcript*).

    Every grant is written to this machine's store first, then all are shared in ONE ledger commit
    (:func:`~dev_lab.dev.taskgrantstore.share_all`): a failed or slow commit never drops a later code of the prompt.
    """
    digest = hashlib.sha256(prompt.encode('utf-8', 'surrogatepass')).hexdigest()[:16]  # B108
    grants: list[dict[str, object]] = [
        {'event': 'granted', 'id': secrets.token_hex(6), 'verb': verb, 'slug': slug, 'session': session,
         'promptHash': digest, 'prompt': prompt, 'transcript': transcript, 'at': at,
         **({'code': code} if code else {}), **({'door': door} if door else {})}
        for verb, slug, code in wanted
    ]  # fmt: skip
    file = store(ledger)
    with locked(file):
        for grant in grants:
            append(file, grant)
    share_all(ledger, grants)  # every seat verifies it from the ledger (D163)
    return grants


def approve(
    ledger: Path, code: str, session: str | None = None, *, now: float | None = None
) -> list[dict[str, object]]:
    """The user-run door (D127): grant request *code* when *session*'s transcript shows the user's ``!`` input of it.

    *session* defaults to this process's harness session (:func:`session_here`). :class:`AuthorityRefused` names why
    nothing was granted: no session, no transcript, no such bash input of the user's within the typed slack, or
    no live request *code*.
    """
    at = time.time() if now is None else now
    here = session_here() if session is None else session
    code = code.lower()
    if not re.fullmatch(r'[0-9a-f]{6}', code):
        msg = f'{code!r} is no request code (six hex digits)'
        raise AuthorityRefused(msg)
    if not here:
        msg = 'this process runs in no harness session (CLAUDE_CODE_SESSION_ID is unset)'
        raise AuthorityRefused(msg)
    transcript = transcript_of(here)
    if transcript is None:
        msg = f"no transcript {harness_projects().as_posix()}/*/{here}.jsonl of {here!r} (nor Codex's or Antigravity's)"
        raise AuthorityRefused(msg)
    if not (wanted := _asked(ledger, code, at)):
        why, _ = _unapproved(events(ledger), code, at)
        msg = f'approve {code} granted nothing: {why}'
        raise AuthorityRefused(msg)
    # The harness writes a `!` input to the transcript only AFTER its command exits (measured 2026-12-04), so the
    # line this run was started by is not there yet: the grant is recorded PENDING its proof, which every spend
    # re-checks (:func:`proof_missing`) -- a grant no typed line ever backs is never spent.
    prompt = (
        typed_shell(transcript, here, at, _approve_line(code)) or f'<bash-input>{_APPROVE_DOOR} {code}</bash-input>'
    )
    asked = [(verb, slug, code) for verb, slug in wanted]
    return _record(ledger, asked, prompt=prompt, session=here, transcript=str(transcript), at=at, door=APPROVE_DOOR)


#: The ``door`` field of a grant :func:`approve` recorded: proven at spend time by the user's typed approve line.
APPROVE_DOOR: Final = 'approve'


def proof_missing(grant: Mapping[str, object]) -> str | None:
    """Why *grant* is not proven typed by the user, ``None`` when it is.

    A grant of the approve door (:data:`APPROVE_DOOR`) is proven by the user's ``!`` input of the door for its code
    -- any interpreter path, matched whole (:func:`_approve_line`) -- within the typed slack of its time; every other
    grant by its recorded prompt (:func:`~dev_lab.dev.taskproof.unproven`).
    """
    if grant.get('door') != APPROVE_DOOR:
        return unproven(grant)
    transcript, session, code = str(grant.get('transcript', '')), str(grant.get('session', '')), str(grant.get('code'))
    if why := off_harness(transcript, session):
        return why
    if typed_shell(Path(transcript), session, float(cast('float', grant.get('at', 0))), _approve_line(code)):
        return None
    door = f'{Path(sys.executable).as_posix()} -m dev_lab.dev.taskauthority approve {code}'
    return (
        f'its transcript {Path(transcript).as_posix()} holds no `!` input the user typed reading the approve door for '
        f'{code}: only the user typing `! {door}` in session {session!r} grants it (any python of this box that '
        'imports dev_lab; a bare `python` may be the Store stub)'
    )


def _reads(here: str) -> str:
    """Which transcript session *here* reads, for a refusal to name (every-wall-teaches)."""
    if not here:
        return 'this process runs in no harness session, so no transcript was read'
    found = transcript_of(here)
    where = found.as_posix() if found else f'none (no {harness_projects().as_posix()}/*/{here}.jsonl, Codex or agy)'
    return f'the live session {here!r} reads the transcript {where}'


def _other_session(grant: Mapping[str, object], here: str) -> str | None:
    """Why *grant* may not be spent by session *here*: it was granted to another session, or *here* is none.

    A session resumed under a new id writes its first transcript on (:mod:`dev_lab.dev.taskproof`): a grant whose
    transcript the live session also writes (:func:`~dev_lab.dev.taskproof.belongs`) is that session's own.
    """
    granted = str(grant.get('session', ''))
    if here == granted:
        return None
    if not here:
        return f'it was granted to session {granted!r} and this process runs in no harness session'
    transcript = str(grant.get('transcript', ''))
    if transcript and belongs(Path(transcript), here):
        return None
    return (
        f'it was granted to session {granted!r} (transcript {Path(transcript).as_posix()}), and session {here!r} '
        f'spends it: only the granting session may; {_reads(here)}'
    )


def consume(
    ledger: Path, verb: str, slug: str, *, now: float | None = None, dry_run: bool = False, session: str | None = None,
    grant: str | None = None,
) -> str:  # fmt: skip
    """Spend the newest live unspent grant for exactly *verb* and *slug*; its id. :class:`AuthorityRefused` else.

    One code spends each of its items once, however often the user approved it.

    The grant must be the spending *session*'s (default: this process's harness session, :func:`session_here`) and
    proven typed by the user (:func:`proof_missing`). *dry_run* finds the grant and refuses the same way, but spends
    nothing. *grant*: spend exactly that one (found by a dry run before its field write landed, B162).
    """
    at, file, here = time.time() if now is None else now, store(ledger), session_here() if session is None else session
    _task_transcriptgrant.record(ledger, verb, slug, session=here, at=at)
    with locked(file):
        history = events(ledger)
        spent = {e.get('id') for e in history if e.get('event') in {'consumed', 'revoked'}}
        live = [e for e in _of(history, 'granted', verb=verb, slug=slug)
                if e.get('id') not in spent and (e.get('code'), verb, slug) not in _used(history)
                and _live(e, at) and grant in {None, e.get('id')}]  # fmt: skip
        why = {str(e.get('id')): _other_session(e, here) or proof_missing(e) for e in live}
        if live and all(why.values()):
            last = str(max(live, key=lambda e: float(cast('float', e.get('at', 0)))).get('id'))
            msg = (
                f'no user authority to {verb} task {slug}: grant {last} cannot be spent here -- {why[last]}.\n'
                f'Door: the user types `/task {verb} {slug}` in the spending session, or that session runs '
                f'`python -m dev_lab.dev.task request {verb} {slug} "<goal>"` and the user replies `approve <code>`'
            )
            raise AuthorityRefused(msg)
        if not (live := [e for e in live if why[str(e.get('id'))] is None]):
            msg = (
                f"no user authority to {verb} task {slug}: a grant comes only from the user's own prompt, live "
                f'{GRANT_S // 60} min; {_why_absent(history, verb, slug, at)}; {_reads(here)}.'
                f'\nDoor: the user types `/task {verb} {slug}`, or run `python -m dev_lab.dev.task request {verb} '
                f'{slug} "<goal>"` and the user replies `approve <code>`'
            )
            raise AuthorityRefused(msg)
        hit = max(live, key=lambda e: float(e.get('at', 0)))
        if dry_run:
            return str(hit['id'])
        record: dict[str, object] = {'event': 'consumed', 'id': hit['id'], 'verb': verb, 'slug': slug, 'at': at}
        append(file, record)
    share(ledger, record)
    return str(hit['id'])


def problem(ledger: Path, slug: str, authority: str) -> tuple[str, str] | None:
    """``(level, why)`` when *authority* does not hold up for opening *slug*; ``None`` when it does."""
    mine = [e for e in events(ledger) if e.get('id') == authority]
    if authority.isalnum() and any(e.get('event') == 'granted' for e in mine):
        heal(ledger, authority)  # a grant older than the shared record reaches every seat (D163)
    mine += shared(ledger, authority)
    if not any(e.get('event') == 'granted' for e in mine):
        return 'error', f'authority {authority} is in neither the authority history nor the shared ledger'
    if revoked := [e for e in mine if e.get('event') == 'revoked']:
        return 'error', f'authority {authority} was revoked: {revoked[-1].get("reason", "")}'
    if not any(e.get('event') == 'consumed' and e.get('verb') == 'open' and e.get('slug') == slug for e in mine):
        return 'error', f'authority {authority} was not consumed by opening {slug}'
    return None


def revoke(ledger: Path, authority: str, reason: str, *, now: float | None = None) -> None:
    """Record that grant *authority* is revoked for *reason*: it is never spent. ``LookupError`` for an unknown id."""
    file = store(ledger)
    with locked(file):
        if not _of(events(ledger), 'granted', id=authority):
            msg = f'no grant {authority} in {file.as_posix()}: nothing to revoke'
            raise LookupError(msg)
        revoked: dict[str, object] = {'event': 'revoked', 'id': authority, 'reason': reason, 'by': getpass.getuser(),
                                      'at': time.time() if now is None else now}  # fmt: skip
        append(file, revoked)
    share(ledger, revoked)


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
        emit(f'[task] the user granted {verb} {slug} (authority {grant["id"]}, {GRANT_S // 60} min)')
    emit(f'[task] apply them in order: python -m dev_lab.dev.task apply {code.lower()}')
    return 0


def _hook(ledger: Callable[[], Path], stdin: object) -> None:
    """The ``UserPromptSubmit`` row: grant the prompt on *stdin* when it is a task command; every outcome said."""
    from dev_lab.dev.taskledger import LedgerUnresolvedError  # noqa: PLC0415

    try:
        raw: object = json.load(stdin or sys.stdin)  # type: ignore[arg-type]
        payload = cast('dict[str, object]', raw) if isinstance(raw, dict) else {}
        prompt = payload.get('prompt')
        if isinstance(prompt, str) and (_COMMAND.match(prompt) or approvals(prompt)):
            grants = grant_from_prompt(ledger(), prompt, str(payload.get('session_id', '')),
                                       transcript=str(payload.get('transcript_path', '')))  # fmt: skip
            for grant in grants or ():
                verb, slug = grant['verb'], grant['slug']
                emit(f'[task] the user granted {verb} {slug} (authority {grant["id"]}, {GRANT_S // 60} min): '
                     f'python -m dev_lab.dev.task {verb} {slug} ...')  # fmt: skip
            granted = list(dict.fromkeys(str(g['code']) for g in grants or () if 'code' in g))
            for code in granted:
                emit(f'[task] or apply them in order: python -m dev_lab.dev.task apply {code}')
            for code in [] if _COMMAND.match(prompt) else [c for c in approvals(prompt) if c not in granted]:
                why, asked = _unapproved(events(ledger()), code, time.time())
                emit(f'[task] approve {code} granted nothing: {why}.\nDoor: python -m dev_lab.dev.task request '
                     f'{asked} "<goal>", and the user approves the new code')  # fmt: skip
    except TimeoutError as failed:
        emit(f'[task] the task command was not granted: {failed}; nothing was recorded or spent, so its request is '
             'still pending.\nDoor: the user types the same prompt again')  # fmt: skip
    except (ValueError, OSError, LedgerUnresolvedError) as failed:
        emit(f'[task] the task command was not granted: {failed}')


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
    _hook(ledger, stdin)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
