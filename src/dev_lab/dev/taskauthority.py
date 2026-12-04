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
* ``consumed`` -- :func:`consume`, by the task door's open/close: the newest live unspent grant for exactly that verb
  and slug, under a lock; its id goes into ``TASK.md`` ``authority:`` and the opened/closed journal line;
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
"""

from __future__ import annotations

import contextlib
import getpass
import hashlib
import json
import re
import secrets
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final, cast

from lab_commons.home import part
from lab_commons.log import emit

__all__ = [
    'TTL_S',
    'AuthorityRefused',
    'asks',
    'consume',
    'events',
    'fold',
    'grant_from_prompt',
    'key_of',
    'main',
    'problem',
    'refuse_undeclared_decider',
    'request',
    'requested',
    'seat',
    'store',
]

#: How long a grant or request lives, in seconds.
TTL_S: Final = 30 * 60
_COMMAND: Final = re.compile(r'^\s*/task\s+(open|close|seat)\s+([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s|$)')
_APPROVE: Final = re.compile(
    r'^\s*(?:/task\s+)?(?:approve|\u6279\u51c6|\u540c\u610f)\s+([0-9a-f]{6})\s*$',
    re.IGNORECASE,
)
_LOCK_WAIT_S: Final = 30.0
#: rem dated its events in epoch MILLISECONDS: an ``at`` above this is one (epoch seconds reach it in the year 5138).
_MS_FLOOR: Final = 1e11
_ROW: Final = 'python -m dev_lab.dev.taskauthority hook'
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
    ledger: Path, prompt: str, session: str = '', *, now: float | None = None
) -> list[dict[str, object]] | None:
    """The grants the user's *prompt* makes (written to the store, one per item), or ``None`` for any other prompt."""
    at = time.time() if now is None else now
    if command := _COMMAND.match(prompt):
        wanted, code = [(command[1], command[2])], None
    elif approve := _APPROVE.match(prompt):
        code = approve[1].lower()
        history = events(ledger)
        used = {e.get('code') for e in history if e.get('event') == 'granted'}
        asked = [e for e in _of(history, 'requested', code=code) if code not in used and _live(e, at)]
        if not asked:
            return None
        wanted = [(i['verb'], i['slug']) for i in asks(asked[-1])]
    else:
        return None
    digest = hashlib.sha256(prompt.encode('utf-8')).hexdigest()[:16]
    grants: list[dict[str, object]] = [
        {'event': 'granted', 'id': secrets.token_hex(6), 'verb': verb, 'slug': slug, 'session': session,
         'promptHash': digest, 'at': at, **({'code': code} if code else {})}
        for verb, slug in wanted
    ]  # fmt: skip
    file = store(ledger)
    with _locked(file):
        for grant in grants:
            _append(file, grant)
    return grants


def consume(ledger: Path, verb: str, slug: str, *, now: float | None = None, dry_run: bool = False) -> str:
    """Spend the newest live unspent grant for exactly *verb* and *slug*; its id. :class:`AuthorityRefused` else.

    *dry_run* finds the grant and refuses the same way, but spends nothing.
    """
    at, file = time.time() if now is None else now, store(ledger)
    with _locked(file):
        history = events(ledger)
        spent = {e.get('id') for e in history if e.get('event') == 'consumed'}
        live = [e for e in _of(history, 'granted', verb=verb, slug=slug) if e.get('id') not in spent and _live(e, at)]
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
    """``(level, why)`` when *authority* does not hold up for opening *slug*; ``None`` when it does.

    The history is machine-local, so an id this machine never saw was granted on another seat (or is forged): it is
    UNVERIFIABLE here, a warning naming the opening seat as the door -- never a missing grant (#2379). Only an id this
    machine holds can be judged, and it is an error when it was not granted or not spent opening *slug*.
    """
    mine = [e for e in events(ledger) if e.get('id') == authority]
    if not mine:
        return 'warning', (
            f"authority {authority} is not in this machine's authority history (machine-local) -- granted on another "
            f'seat, so unverifiable here; the journal stays usable. Door: python -m dev_lab.dev.task status {slug} on '
            'the seat that opened it verifies the grant'
        )
    if not any(e.get('event') == 'granted' for e in mine):
        return 'error', f"authority {authority} is in this machine's history but was never granted"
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


def main(argv: Sequence[str] | None = None, *, stdin: object = None) -> int:
    """``hook``: the ``UserPromptSubmit`` row -- a prompt that IS a task command grants; always exit 0."""
    del argv
    from dev_lab.dev.taskledger import LedgerUnresolvedError, ledger  # noqa: PLC0415

    try:
        payload = json.load(stdin or sys.stdin)  # type: ignore[arg-type]
        prompt = payload.get('prompt') if isinstance(payload, dict) else None
        if isinstance(prompt, str) and (_COMMAND.match(prompt) or _APPROVE.match(prompt)):
            grants = grant_from_prompt(ledger(), prompt, str(payload.get('session_id', '')))
            for grant in grants or ():
                verb, slug = grant['verb'], grant['slug']
                emit(f'[task] the user granted {verb} {slug} (authority {grant["id"]}, {TTL_S // 60} min): '
                     f'python -m dev_lab.dev.task {verb} {slug} ...')  # fmt: skip
            if grants and 'code' in grants[0]:
                emit(f'[task] or apply them in order: python -m dev_lab.dev.task apply {grants[0]["code"]}')
            if grants is None and (approve := _APPROVE.match(prompt)):
                code = approve[1].lower()
                why, asked = _unapproved(events(ledger()), code, time.time())
                emit(f'[task] approve {code} granted nothing: {why}.\nDoor: python -m dev_lab.dev.task request '
                     f'{asked} "<goal>", and the user approves the new code')  # fmt: skip
    except (ValueError, OSError, LedgerUnresolvedError, TimeoutError) as failed:
        emit(f'[task] the task command was not granted: {failed}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
