"""THE RULING-REQUESTS REGISTER (PROPOSED, dev-lab #1521 phase 1): a question awaiting a ruling is ONE record.

A question that needs the user's ruling or receipt had no home: posted as prose in a thread, a PR body or a review,
nothing collected it and work parked on a ruling the user was never shown. It is now ONE journal record ``Q<n>`` of
the task ledger, beside the ``D<n>`` that answers it, cited across tasks as ``<slug>:Q<n>`` (the grammar is
:class:`dev_lab.dev.taskjournal.Ask`). Its states are ``asked -> presented -> ruled (D<n>) | withdrawn``, each an
appended line of the task's journal; there is deliberately no review stage between the agent and the user.

EVERY QUESTION CARRIES A KIND AND ITS KIND ROUTES IT (user rulings, integrator D105 (1) and D106 (2)): a PROPOSED
row or a method option goes FORUM-FIRST -- the seats settle it, and it reaches the user only when a seat escalates
it with a reason or the forum leaves it unsettled past ``[asks] forum`` (default 48 h); a capability drop, a frozen
receipt, an account or a budget goes to the USER. :data:`KINDS` is the one routing table. A question filed before
kinds reads as ``frozen-receipt`` when it names frozen paths, else as ``proposed-row``, its forum bound counted from
:data:`COLLECTED` (the day the forum collected them, D106 (2)).

* :func:`ask` -- ``task ask``: file ``Q<n>``, stamped with the UTC time, the session and its ``--kind``, its options
  and the recommended one (so one letter answers it), what it blocks and the frozen paths it needs a receipt for;
* :func:`listed` -- ``task asks``: every open question of the ledger, oldest first, with its kind and route;
* :func:`forum_rows` -- the forum's batch: every open forum-route question, a section of the generated queue index
  every seat reads (:func:`dev_lab.dev.taskindex.render_index`);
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
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskjournal, taskproof
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev._task_record import ARCHIVE, append_line, one_line, open_record, slug_of
from dev_lab.dev.forgealarm import ASKS, Alarm
from dev_lab.dev.forgethreads import declared_seconds
from dev_lab.dev.taskledger import LEDGER_DIR, ledger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from pathlib import Path

    from dev_lab.dev.taskjournal import Ask

__all__ = [
    'ALARM_DEFAULT',
    'COLLECTED',
    'DOOR',
    'ESCALATE_DOOR',
    'FORUM',
    'FORUM_DEFAULT',
    'KINDS',
    'STALE_DEFAULT',
    'USER',
    'alarms',
    'answered',
    'ask',
    'closes_by_forum',
    'escalate',
    'forum_refusal',
    'forum_rows',
    'kind_of',
    'listed',
    'present',
    'route_of',
    'routed',
    'rule',
    'tick',
    'withdraw',
]

#: How a question is filed: what a wall that needs the user's ruling or receipt names (every-wall-teaches).
DOOR: Final = (
    'python -m dev_lab.dev.task ask "<question>" --kind <kind> --option "<a>" [--option "<b>"]... '
    '--recommend <letter> [--blocks <#pr|#issue|row>]... [--frozen <path>]... [--why "<one line>"]'
)
#: The two routes a question takes.
FORUM: Final = 'forum'
USER: Final = 'user'
#: THE ROUTING TABLE (integrator D105 (1)): each ask kind and where it goes first.
KINDS: Final = {
    'proposed-row': FORUM,
    'method-option': FORUM,
    'capability-drop': USER,
    'frozen-receipt': USER,
    'account': USER,
    'budget': USER,
}
#: The table as one line, said by every wall about a kind.
_ROUTES: Final = '; '.join(
    f'{", ".join(k for k, r in KINDS.items() if r == route)} -> {route}' for route in (FORUM, USER)
)
#: ``[asks] forum``: how long the forum may hold a question before it goes on to the user.
FORUM_DEFAULT: Final = timedelta(hours=48)
#: When the forum collected every question filed before kinds (integrator D106 (2)); their forum bound counts from it.
COLLECTED: Final = datetime(2026, 12, 14, tzinfo=UTC)
#: How a seat sends a forum question on to the user.
ESCALATE_DOOR: Final = 'python -m dev_lab.dev.task escalate <slug>:Q<n> "<why the forum cannot settle it>"'
#: How the forum settles a forum-route question: a decision that opens ``(forum)``.
_FORUM_MARK: Final = '(forum)'
_SETTLE: Final = 'python -m dev_lab.dev.task --task <slug> decide "(forum) <ruling>" --answers <slug>:Q<n>'

#: ``[asks] alarm``: how long a question may stay ``asked`` before the tick alarms.
ALARM_DEFAULT: Final = timedelta(hours=2)
#: ``[asks] stale``: how often a ``presented`` question re-alarms.
STALE_DEFAULT: Final = timedelta(hours=24)
#: The machine-file table holding both.
_TABLE: Final = 'asks'
_LETTERS: Final = 'abcdefghijklmnopqrstuvwxyz'
_HOUR: Final = timedelta(hours=1)
#: An age past this is said in days.
_DAYS_PAST: Final = timedelta(hours=48)
_REF: Final = re.compile(r'(?:([a-z0-9]+(?:-[a-z0-9]+)*):)?Q(\d+)')
#: What a bracket value may not hold: its own separators.
_BRACKET: Final = re.compile(r'[;,\]\[\r\n]')
_ANSWER: Final = 'python -m dev_lab.dev.task decide "<ruling>" --reason "<the user\'s words>" --answers <slug>:Q<n>'


def _utc(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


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


def kind_of(one: Ask) -> str:
    """*one*'s kind as filed; filed before kinds, ``frozen-receipt`` if it names frozen paths, else ``proposed-row``."""
    return one.kind or ('frozen-receipt' if one.frozen else 'proposed-row')


def _forum_bound(table: Mapping[str, object] | None) -> timedelta:
    held = dict(table) if table is not None else None
    return timedelta(seconds=declared_seconds(_TABLE, 'forum', FORUM_DEFAULT.total_seconds(), held))


def route_of(one: Ask, at: datetime, bound: timedelta = FORUM_DEFAULT) -> tuple[str, str]:
    """Where *one* goes at *at* (:data:`FORUM` or :data:`USER`) and why: its kind, an escalation or the bound."""
    kind = kind_of(one)
    if one.escalated:
        return USER, f'kind {kind}, escalated: {one.escalated}'
    if KINDS.get(kind, USER) == USER:
        return USER, f'kind {kind}'
    since = _since(one) if one.kind else max(_since(one), COLLECTED)
    if at - since >= bound:
        return USER, f'kind {kind}, unsettled by the forum past {_age(bound)}'
    return FORUM, f'kind {kind}'


def routed(kind: str) -> str:
    """What a filed question of *kind* does next, said to the asker (every wall teaches)."""
    if KINDS[kind] == FORUM:
        return (
            f'[task] kind {kind} routes FORUM-FIRST: the queue index lists it for the seats, who settle it with '
            f'{_SETTLE} or send it on with {ESCALATE_DOOR}; unsettled past [asks] forum it reaches the user'
        )
    return f'[task] kind {kind} routes to the USER: python -m dev_lab.dev.task present batches it'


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
    if kind not in KINDS:
        named = f'--kind {kind}' if kind else 'no --kind'
        msg = f'{named}: a question names its kind, which routes it ({_ROUTES}). Door: {DOOR}'
        raise TaskRefused(msg)
    if not options:
        msg = f'a question offers at least one --option, so the user answers with one letter. Door: {DOOR}'
        raise TaskRefused(msg)
    if len(options) > len(_LETTERS):
        msg = f'a question offers at most {len(_LETTERS)} options'
        raise TaskRefused(msg)
    letters = _LETTERS[: len(options)]
    if not recommend:
        msg = f'a question names its --recommend <letter> ({", ".join(letters)}), so one tap answers it'
        raise TaskRefused(msg)
    if recommend not in letters:
        msg = f'--recommend {recommend}: the question has no option {recommend} (its options: {", ".join(letters)})'
        raise TaskRefused(msg)
    shown = [f'({letter}) {_part(option, f"option {letter}")}' for letter, option in zip(letters, options, strict=True)]
    reason = [f'why: {_part(why, "the why")}'] if why else []
    at, here = _utc(now), taskproof.session_here() if session is None else session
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


def _records(root: Path) -> list[taskjournal.Record]:
    """Every open task of the ledger, read tolerantly."""
    folders = (d for d in sorted(root.iterdir()) if d.is_dir() and not d.name.startswith('.') and d.name != ARCHIVE)
    return [r for d in folders if (r := taskjournal.record(d, strict=False)) is not None and r.status == 'open']


def _since(one: Ask) -> datetime:
    return one.asked_at or datetime.fromisoformat(one.date).replace(tzinfo=UTC)


def _open(root: Path, slug: str | None = None) -> list[tuple[str, Ask]]:
    """Every open question ``(slug, ask)`` of the ledger (or of *slug*), oldest first."""
    found = [(r.slug, a) for r in _records(root) if slug in {None, r.slug} for a in r.journal.asks if a.open]
    return sorted(found, key=lambda pair: (_since(pair[1]), pair[0], pair[1].n))


def _age(span: timedelta) -> str:
    if span < _HOUR:
        return f'{max(int(span.total_seconds() // 60), 0)} min'
    return f'{span // _HOUR} h' if span < _DAYS_PAST else f'{span.days} d'


def _recommended(one: Ask) -> str:
    at = _LETTERS.find(one.recommend) if one.recommend else -1
    return f'({one.recommend}) {one.options[at]}' if 0 <= at < len(one.options) else '(none)'


def listed(
    root: Path, *, now: datetime | None = None, older: timedelta | None = None, slug: str | None = None,
    table: Mapping[str, object] | None = None,
) -> str:  # fmt: skip
    """``task asks``: one line per open question, oldest first, with its route; ``''`` when none is open."""
    at, bound = _utc(now), _forum_bound(table)
    lines: list[str] = []
    for where, one in _open(root, slug):
        age = at - _since(one)
        if older is not None and age < older:
            continue
        state = f'asked {_age(age)} ago' if one.state == 'asked' else f'presented (asked {_age(age)} ago)'
        route = f'route {route_of(one, at, bound)[0]} ({kind_of(one)})'
        blocks = f'  blocks {", ".join(one.blocks)}' if one.blocks else ''
        frozen = f'  frozen {", ".join(one.frozen)}' if one.frozen else ''
        lines.append(
            f'{where}:Q{one.n}  {state}  {route}  recommend {_recommended(one)}{blocks}{frozen} -- {one.question}'
        )
    return '\n'.join(lines)


def forum_rows(
    root: Path | None = None, *, now: datetime | None = None, table: Mapping[str, object] | None = None
) -> tuple[str, ...]:
    """The forum's batch: ``<slug>:Q<n> (<kind>, asked <age> ago) <question> -- recommend ...``, oldest first.

    *root* defaults to the machine's ledger; ``()`` without one.
    """
    try:
        held = ledger() if root is None else root
        at, bound = _utc(now), _forum_bound(table)
        found = [(where, one) for where, one in _open(held) if route_of(one, at, bound)[0] == FORUM]
    except LookupError, OSError:
        return ()
    return tuple(
        f'{where}:Q{one.n} ({kind_of(one)}, asked {_age(at - _since(one))} ago) {one.question} '
        f'-- recommend {_recommended(one)}'
        for where, one in found
    )


def _rendered(batch: Sequence[tuple[str, Ask]], at: datetime, bound: timedelta) -> str:
    lines = [f"[task] {len(batch)} question(s) await the user's ruling; answer each by its number and letter:"]
    for number, (where, one) in enumerate(batch, 1):
        about = [f'asked {_age(at - _since(one))} ago', route_of(one, at, bound)[1]]
        about += [f'blocks {", ".join(one.blocks)}'] if one.blocks else []
        about += [f'frozen {", ".join(one.frozen)}'] if one.frozen else []
        lines.append(f'{number}. {where}:Q{one.n} ({"; ".join(about)}) {one.question}')
        lines += [f'   why: {one.why}'] if one.why else []
        for letter, option in zip(_LETTERS, one.options, strict=False):
            lines.append(f'   ({letter}) {option}' + ('  <- recommended' if letter == one.recommend else ''))
    lines.append(f'Each ruling lands as: {_ANSWER}')
    return '\n'.join(lines)


def _user_asked(root: Path, at: datetime, bound: timedelta) -> list[tuple[str, Ask]]:
    return [(w, one) for w, one in _open(root) if one.state == 'asked' and route_of(one, at, bound)[0] == USER]


def present(
    root: Path, *, now: datetime | None = None, dry_run: bool = False, table: Mapping[str, object] | None = None
) -> str:
    """``task present``: every ``asked`` user-route question as ONE numbered batch, each then marked ``presented``.

    A forum-route question is not the user's: the batch names how many the forum holds and where.
    """
    at, bound = _utc(now), _forum_bound(table)
    with locked(root):
        batch = _user_asked(root, at, bound)
        forum = sum(1 for _, one in _open(root) if route_of(one, at, bound)[0] == FORUM)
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
    at = _utc(now)
    root = ledger()
    with locked(root):
        found, one = _resolve(root, ref, here)
        route, because = route_of(one, at, _forum_bound(table))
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
    root, at, bound = ledger(), _utc(now), _forum_bound(table)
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
    if text.startswith(_FORUM_MARK):
        if why := forum_refusal(refs):
            msg = f'decide refused, nothing written: {why}'
            raise TaskRefused(msg)
        return True
    if not reason:
        msg = (
            'decide refused: --answers needs --reason "<the user words>": a user-route question is closed only by a '
            f'user ruling; a forum-first one by a decision opening "{_FORUM_MARK}"'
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
        body += [f'  recommended: {_recommended(one)}']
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
    alarm_after = timedelta(seconds=declared_seconds(_TABLE, 'alarm', ALARM_DEFAULT.total_seconds(), held))
    stale = timedelta(seconds=declared_seconds(_TABLE, 'stale', STALE_DEFAULT.total_seconds(), held))
    at, bound, raised = _utc(now), _forum_bound(table), list[Alarm]()
    users = [(w, one) for w, one in _open(root) if route_of(one, at, bound)[0] == USER]
    asked = [(w, one) for w, one in users if one.state == 'asked']
    if asked and (age := at - _since(asked[0][1])) >= alarm_after:
        where, oldest = asked[0]
        subject = f'{len(asked)} question(s) await the user, the oldest {where}:Q{oldest.n} asked {_age(age)} ago'
        raised.append(_alarm(asked, f'asked:{where}:Q{oldest.n}', subject))
    shown = sorted(((w, one) for w, one in users if one.state == 'presented'), key=lambda p: p[1].presented_at or at)
    if shown and (periods := int((at - (shown[0][1].presented_at or at)) / stale)) >= 1:
        where, oldest = shown[0]
        waited = _age(at - (oldest.presented_at or at))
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
