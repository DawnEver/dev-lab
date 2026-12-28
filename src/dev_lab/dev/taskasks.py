"""THE RULING-REQUESTS REGISTER (PROPOSED, dev-lab #1521 phase 1): a question awaiting a ruling is ONE record.

A question that needs the user's ruling or receipt had no home: posted as prose in a thread, a PR body or a review,
nothing collected it and work parked on a ruling the user was never shown. It is now ONE journal record ``Q<n>`` of
the task ledger, beside the ``D<n>`` that answers it, cited across tasks as ``<slug>:Q<n>`` (the grammar is
:class:`dev_lab.dev.taskjournal.Ask`). Its states are ``asked -> presented -> ruled (D<n>) | withdrawn``, each an
appended line of the task's journal; there is deliberately no review stage between the agent and the user.

EVERY QUESTION CARRIES A KIND AND ITS KIND ROUTES IT (user rulings, integrator D105 (1) and D106 (2)): a PROPOSED
row or a method option goes FORUM-FIRST, a capability drop, a frozen receipt, an account or a budget to the USER;
the routing table and the route rule are :mod:`dev_lab.dev.taskroute`.

* :func:`ask` -- ``task ask``: file ``Q<n>``, stamped with the UTC time, the session and its ``--kind``, its options
  and the recommended one (so one letter answers it), what it blocks and the frozen paths it needs a receipt for;
* :func:`listed` -- ``task asks``: every open question of the ledger, oldest first, with its kind and route;
* :func:`present` -- ``task present``: every ``asked`` user-route question as ONE numbered batch for the user, each
  then marked ``presented`` (its age kept);
* :func:`escalate` -- ``task escalate``: a seat sends a forum question on to the user, naming why the forum cannot
  settle it;
* :func:`withdraw` -- ``task withdraw``: a duplicate, a moot question or one an existing ``D<n>`` answers;
* :func:`answered`, :func:`forum_refusal` and :func:`rule` -- ``task decide --answers <slug>:Q<n>``: a user ruling
  closes any question, a ``(forum) ...`` decision a forum-route one (:func:`dev_lab.dev._task_journal.decide`);
* :func:`alarms` and :func:`tick` -- the forge-feed tick (:mod:`dev_lab.dev.forgefeed`) sounds ONE ``asks`` alarm
  (:mod:`dev_lab.dev.forgealarm`) for the user-route questions once the oldest still ``asked`` passes ``[asks]
  alarm`` (default 2 h) -- a burst is one batch -- and one per ``[asks] stale`` (default 24 h) for the ``presented``.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final

from dev_lab.dev import licenseclaim, taskjournal, taskproof
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev._task_record import append_line, one_line, open_record, slug_of
from dev_lab.dev.forgealarm import ASKS, Alarm
from dev_lab.dev.forgethreads import declared_seconds
from dev_lab.dev.taskledger import LEDGER_DIR, ledger
from dev_lab.dev.taskroute import (
    ESCALATE_DOOR,
    FORUM,
    FORUM_MARK,
    KINDS,
    LETTERS,
    ROUTES,
    TABLE,
    USER,
    age,
    forum_bound,
    kind_of,
    open_questions,
    recommended,
    route_of,
    since,
    utc,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from pathlib import Path

    from dev_lab.dev.taskjournal import Ask

__all__ = [
    'ALARM_DEFAULT',
    'DOOR',
    'STALE_DEFAULT',
    'alarms',
    'answered',
    'ask',
    'closes_by_forum',
    'escalate',
    'forum_refusal',
    'listed',
    'present',
    'rule',
    'tick',
    'withdraw',
]

#: How a question is filed: what a wall that needs the user's ruling or receipt names (every-wall-teaches).
DOOR: Final = (
    'python -m dev_lab.dev.task ask "<question>" --kind <kind> --option "<a>" [--option "<b>"]... '
    '--recommend <letter> [--blocks <#pr|#issue|row>]... [--frozen <path>]... [--why "<one line>"]'
)

#: ``[asks] alarm``: how long a question may stay ``asked`` before the tick alarms.
ALARM_DEFAULT: Final = timedelta(hours=2)
#: ``[asks] stale``: how often a ``presented`` question re-alarms.
STALE_DEFAULT: Final = timedelta(hours=24)
_REF: Final = re.compile(r'(?:([a-z0-9]+(?:-[a-z0-9]+)*):)?Q(\d+)')
#: What a bracket value may not hold: its own separators.
_BRACKET: Final = re.compile(r'[;,\]\[\r\n]')
_ANSWER: Final = 'python -m dev_lab.dev.task decide "<ruling>" --reason "<the user\'s words>" --answers <slug>:Q<n>'


def _iso(at: datetime) -> str:
    return at.strftime('%Y-%m-%dT%H:%M:%SZ')


def _part(text: str, what: str) -> str:
    """*text* as one part of a question's line: one English line without the part separator."""
    if ' -- ' in one_line(text, what):
        msg = f'{what} holds " -- ", the separator of a question\'s parts: reword it'
        raise TaskRefused(msg)
    return text


def _listed(values: Iterable[str], what: str) -> tuple[str, ...]:
    for value in values:
        if not value.strip() or _BRACKET.search(value):
            msg = f'--{what} {value!r} is one reference without ";", ",", "[" or "]": pass one --{what} per item'
            raise TaskRefused(msg)
    return tuple(values)


def ask(
    slug: str, question: str, *, kind: str, options: Sequence[str], recommend: str, blocks: Sequence[str] = (),
    frozen: Sequence[str] = (), why: str = '', session: str | None = None, now: datetime | None = None,
    dry_run: bool = False,
) -> str:  # fmt: skip
    """File question ``Q<n>`` in *slug*'s journal (state ``asked``) and commit it; the line written.

    At least one option, and the recommendation required, so the user can answer with one letter. *session*
    defaults to this process's harness session; *dry_run* validates and returns the line, writing nothing.
    """
    _part(question, 'the question')
    licenseclaim.refuse(question, 'the question')
    if kind not in KINDS:
        named = f'--kind {kind}' if kind else 'no --kind'
        msg = f'{named}: a question names its kind, which routes it ({ROUTES}). Door: {DOOR}'
        raise TaskRefused(msg)
    if not options:
        msg = f'a question offers at least one --option, so the user answers with one letter. Door: {DOOR}'
        raise TaskRefused(msg)
    if len(options) > len(LETTERS):
        msg = f'a question offers at most {len(LETTERS)} options'
        raise TaskRefused(msg)
    letters = LETTERS[: len(options)]
    if not recommend:
        msg = f'a question names its --recommend <letter> ({", ".join(letters)}), so one tap answers it'
        raise TaskRefused(msg)
    if recommend not in letters:
        msg = f'--recommend {recommend}: the question has no option {recommend} (its options: {", ".join(letters)})'
        raise TaskRefused(msg)
    shown = [f'({letter}) {_part(option, f"option {letter}")}' for letter, option in zip(letters, options, strict=True)]
    reason = [f'why: {_part(why, "the why")}'] if why else []
    at, here = utc(now), taskproof.session_here() if session is None else session
    marks = [f'at {_iso(at)}', *([f'session {here}'] if here else []), f'kind {kind}', f'recommend {recommend}']
    marks += [f'blocks {", ".join(_listed(blocks, "blocks"))}'] if blocks else []
    marks += [f'frozen {", ".join(_listed(frozen, "frozen"))}'] if frozen else []
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        minted = found.journal.next_free('Q')
        label = f'{minted} asked [{"; ".join(marks)}]'
        line = append_line(found, label, ' -- '.join([question, *reason, *shown]), at.date().isoformat(),
                           dry_run=dry_run)  # fmt: skip
        if not dry_run:
            commit(root, f'chore(tasks): {slug} ask {minted}', f'{slug}/JOURNAL.md')
    return line


def listed(
    root: Path, *, now: datetime | None = None, older: timedelta | None = None, slug: str | None = None,
    table: Mapping[str, object] | None = None,
) -> str:  # fmt: skip
    """``task asks``: one line per open question, oldest first, with its route; ``''`` when none is open."""
    at, bound = utc(now), forum_bound(table)
    lines: list[str] = []
    for where, one in open_questions(root, slug):
        waited = at - since(one)
        if older is not None and waited < older:
            continue
        state = f'asked {age(waited)} ago' if one.state == 'asked' else f'presented (asked {age(waited)} ago)'
        route = f'route {route_of(one, at, bound)[0]} ({kind_of(one)})'
        blocks = f'  blocks {", ".join(one.blocks)}' if one.blocks else ''
        frozen = f'  frozen {", ".join(one.frozen)}' if one.frozen else ''
        lines.append(
            f'{where}:Q{one.n}  {state}  {route}  recommend {recommended(one)}{blocks}{frozen} -- {one.question}'
        )
    return '\n'.join(lines)


def _rendered(batch: Sequence[tuple[str, Ask]], at: datetime, bound: timedelta) -> str:
    lines = [f"[task] {len(batch)} question(s) await the user's ruling; answer each by its number and letter:"]
    for number, (where, one) in enumerate(batch, 1):
        about = [f'asked {age(at - since(one))} ago', route_of(one, at, bound)[1]]
        about += [f'blocks {", ".join(one.blocks)}'] if one.blocks else []
        about += [f'frozen {", ".join(one.frozen)}'] if one.frozen else []
        lines.append(f'{number}. {where}:Q{one.n} ({"; ".join(about)}) {one.question}')
        lines += [f'   why: {one.why}'] if one.why else []
        for letter, option in zip(LETTERS, one.options, strict=False):
            advised = letter == one.recommend and not one.named
            lines.append(f'   ({letter}) {option}' + ('  <- recommended' if advised else ''))
        lines += [f'   recommended: {recommended(one)}'] if one.named else []
    lines.append(f'Each ruling lands as: {_ANSWER}')
    return '\n'.join(lines)


def _user_asked(root: Path, at: datetime, bound: timedelta) -> list[tuple[str, Ask]]:
    return [(w, one) for w, one in open_questions(root) if one.state == 'asked' and route_of(one, at, bound)[0] == USER]


def present(
    root: Path, *, now: datetime | None = None, dry_run: bool = False, table: Mapping[str, object] | None = None
) -> str:
    """``task present``: every ``asked`` user-route question as ONE numbered batch, each then marked ``presented``.

    A forum-route question is not the user's: the batch names how many the forum holds and where.
    """
    at, bound = utc(now), forum_bound(table)
    with locked(root):
        batch = _user_asked(root, at, bound)
        forum = sum(1 for _, one in open_questions(root) if route_of(one, at, bound)[0] == FORUM)
        held = (
            f'; {forum} forum-first question(s) stay with the seats (the queue index lists them; {ESCALATE_DOOR})'
            if forum else ''
        )  # fmt: skip
        if not batch:
            return f'[task] no asked user-route question awaits presenting; task asks lists the rest{held}'
        said = _rendered(batch, at, bound) + (f'\n[task] {held.removeprefix("; ")}' if held else '')
        if dry_run:
            return said
        slugs = sorted({where for where, _ in batch})
        for where, one in batch:
            found = open_record(root, where, strict=False)
            append_line(found, f'Q{one.n} presented [at {_iso(at)}]', f'in a batch of {len(batch)}',
                        at.date().isoformat())  # fmt: skip
        commit(root, f'chore(tasks): present {len(batch)} question(s)', *(f'{s}/JOURNAL.md' for s in slugs))
    return said


def _resolve(root: Path, ref: str, here: str | None) -> tuple[taskjournal.Record, Ask]:
    """The open question *ref* (``<slug>:Q<n>``, or ``Q<n>`` of the task *here*) and its task; refused naming why."""
    if (m := _REF.fullmatch(ref.strip())) is None or not (m[1] or here):
        msg = f'{ref!r} is no question id. Door: cite <slug>:Q<n> (python -m dev_lab.dev.task asks lists them)'
        raise TaskRefused(msg)
    slug = slug_of(m[1] or here or '')
    found = open_record(root, slug, strict=False)
    one = next((a for a in found.journal.asks if a.n == int(m[2])), None)
    if one is None:
        msg = f'{slug} holds no question Q{m[2]}. Door: python -m dev_lab.dev.task asks {slug}'
        raise TaskRefused(msg)
    if not one.open:
        msg = f'{slug}:Q{one.n} is {one.state} ({one.closed_by}); only an open question moves'
        raise TaskRefused(msg)
    return found, one


def escalate(
    ref: str, why: str, *, here: str | None = None, now: datetime | None = None, dry_run: bool = False,
    table: Mapping[str, object] | None = None,
) -> str:  # fmt: skip
    """``task escalate``: send forum question *ref* on to the user for *why*; refused for a user-route one."""
    one_line(why, 'why the forum cannot settle the question')
    _part(why, 'the why')
    at = utc(now)
    root = ledger()
    with locked(root):
        found, one = _resolve(root, ref, here)
        route, because = route_of(one, at, forum_bound(table))
        if route == USER:
            msg = (
                f'{found.slug}:Q{one.n} already routes to the user ({because}); nothing to escalate. '
                'Door: python -m dev_lab.dev.task present'
            )
            raise TaskRefused(msg)
        line = append_line(found, f'Q{one.n} escalated [at {_iso(at)}]', why, at.date().isoformat(), dry_run=dry_run)
        if not dry_run:
            commit(root, f'chore(tasks): {found.slug} escalate Q{one.n}', f'{found.slug}/JOURNAL.md')
    return line


def forum_refusal(
    refs: Sequence[str], *, now: datetime | None = None, table: Mapping[str, object] | None = None
) -> str:
    """Why a ``(forum)`` decision may not close *refs* (``<slug>:Q<n>``): the first user-route one; ``''`` if none."""
    root, at, bound = ledger(), utc(now), forum_bound(table)
    for ref in refs:
        found, one = _resolve(root, ref, None)
        route, because = route_of(one, at, bound)
        if route == USER:
            return (
                f'{found.slug}:Q{one.n} routes to the user ({because}): only a user ruling closes it. '
                f'Door: python -m dev_lab.dev.task present, then {_ANSWER}'
            )
    return ''


def closes_by_forum(refs: Sequence[str], text: str, *, reason: str) -> bool:
    """Whether decision *text* closes *refs* as the forum's (it opens ``(forum)``); refused naming why it may not.

    A user-route question needs the user's words (*reason*, proven by the caller); a ``(forum)`` decision closes only
    forum-route ones (:func:`forum_refusal`).
    """
    if text.startswith(FORUM_MARK):
        if why := forum_refusal(refs):
            msg = f'decide refused, nothing written: {why}'
            raise TaskRefused(msg)
        return True
    if not reason:
        msg = (
            'decide refused: --answers needs --reason "<the user words>": a user-route question is closed only by a '
            f'user ruling; a forum-first one by a decision opening "{FORUM_MARK}"'
        )
        raise TaskRefused(msg)
    return False


def answered(refs: Sequence[str], here: str | None = None) -> tuple[str, ...]:
    """*refs* as ``<slug>:Q<n>``, each an open question of the ledger; refused naming the first that is not."""
    root = ledger()
    return tuple(f'{found.slug}:Q{one.n}' for found, one in (_resolve(root, ref, here) for ref in refs))


def rule(refs: Sequence[str], ruling: str, text: str, *, date: str | None = None) -> list[str]:
    """Close each question of *refs* as ``ruled`` by *ruling* (``<slug>:D<n>``) and commit; the lines written."""
    root = ledger()
    lines: list[str] = []
    paths: set[str] = set()
    with locked(root):
        for ref in refs:
            found, one = _resolve(root, ref, None)
            lines.append(append_line(found, f'Q{one.n} ruled [{ruling}]', text, date))
            paths.add(f'{found.slug}/JOURNAL.md')
        commit(root, f'chore(tasks): {ruling} answers {", ".join(refs)}', *sorted(paths))
    return lines


def withdraw(ref: str, why: str, *, here: str | None = None, date: str | None = None, dry_run: bool = False) -> str:
    """``task withdraw``: close question *ref* as ``withdrawn`` for *why* (a duplicate, moot, or answered by a D<n>)."""
    one_line(why, 'the reason a question is withdrawn')
    root = ledger()
    with locked(root):
        found, one = _resolve(root, ref, here)
        line = append_line(found, f'Q{one.n} withdrawn', why, date, dry_run=dry_run)
        if not dry_run:
            commit(root, f'chore(tasks): {found.slug} withdraw Q{one.n}', f'{found.slug}/JOURNAL.md')
    return line


def _alarm(batch: Sequence[tuple[str, Ask]], about: str, subject: str) -> Alarm:
    body: list[str] = []
    for where, one in batch:
        body += [f'{where}:Q{one.n} ({kind_of(one)}) {one.question}', *([f'  why: {one.why}'] if one.why else [])]
        body += [f'  recommended: {recommended(one)}']
    body.append('Present the batch to the user: python -m dev_lab.dev.task present')
    return Alarm(ASKS, LEDGER_DIR, subject, '\n'.join(body), about=about)


def alarms(root: Path, *, now: datetime | None = None, table: Mapping[str, object] | None = None) -> list[Alarm]:
    """The ``asks`` alarms due now, each ONE batch of user-route questions (a burst is one message).

    The ``asked`` batch alarms once its oldest passes ``[asks] alarm``, carrying every user-route question still
    asked; its *about* is that oldest one, so later questions of the burst ride the same alarm. The ``presented``
    batch re-alarms once per ``[asks] stale`` period of its oldest. Forum-route questions raise none: they are the
    seats' (:func:`forum_rows`).
    """
    held = dict(table) if table is not None else None
    alarm_after = timedelta(seconds=declared_seconds(TABLE, 'alarm', ALARM_DEFAULT.total_seconds(), held))
    stale = timedelta(seconds=declared_seconds(TABLE, 'stale', STALE_DEFAULT.total_seconds(), held))
    at, bound, raised = utc(now), forum_bound(table), list[Alarm]()
    users = [(w, one) for w, one in open_questions(root) if route_of(one, at, bound)[0] == USER]
    asked = [(w, one) for w, one in users if one.state == 'asked']
    if asked and (waited := at - since(asked[0][1])) >= alarm_after:
        where, oldest = asked[0]
        subject = f'{len(asked)} question(s) await the user, the oldest {where}:Q{oldest.n} asked {age(waited)} ago'
        raised.append(_alarm(asked, f'asked:{where}:Q{oldest.n}', subject))
    shown = sorted(((w, one) for w, one in users if one.state == 'presented'), key=lambda p: p[1].presented_at or at)
    if shown and (periods := int((at - (shown[0][1].presented_at or at)) / stale)) >= 1:
        where, oldest = shown[0]
        waited = age(at - (oldest.presented_at or at))
        subject = f'{len(shown)} presented question(s) still unruled, the oldest {where}:Q{oldest.n} for {waited}'
        raised.append(_alarm(shown, f'presented:{where}:Q{oldest.n}:{periods}', subject))
    return raised


def tick(
    sound: Callable[[Alarm], object], *, now: datetime | None = None, table: Mapping[str, object] | None = None
) -> None:
    """The forge-feed tick's pass: sound every due ``asks`` alarm of this machine's ledger; silent without a ledger."""
    try:
        root = ledger()
    except LookupError:
        return
    for one in alarms(root, now=now, table=table):
        sound(one)


__provenance__ = ('original',)
