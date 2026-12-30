"""SEVERAL TASK DECISIONS UNDER ONE USER APPROVAL, and a task's SEAT (D426/D427, #1311): the request half of the door.

``python -m dev_lab.dev.task request ...`` records ONE request listing every item (:func:`items_of`):
``open <slug> "<goal>" [--seat <seat>]``, ``close <slug> [<slug> ...]``, ``seat <slug> <seat>``, ``modules <slug>
<module>...``, ``allocate|release <slug> <host> <what>``, or ``batch <file.toml>`` holding ``[[open]] slug=..
goal=.. [seat=..] [modules=[..]]``, ``[[close]] slug=.. [journal_only=["D<n>", ..] | "all"]``, ``[[seat]]``,
``[[modules]]``, ``[[allocate]]`` and ``[[release]]`` (each ``slug=.. host=.. what=..``) tables (:func:`parse_file`;
D145: one code reseats or remodules many tasks); ``journal_only`` keeps those decisions in the journal only, as ``task
close --journal-only`` does.
The user's ONE ``approve <code>`` grants every item (:func:`dev_lab.dev.taskauthority.grant_from_prompt`), and
``task apply <code>`` (:func:`apply`) applies them in order through the ordinary verbs, so each item lands as its own
journal line and commit -- history reads exactly as N single requests.

ALL OR NOTHING: every item is checked (:func:`check`) before the request is recorded and again, with each grant and
each verb's own dry run, before the first item is applied; one invalid item refuses the whole batch, naming it.

A task's seat is its TASK.md front-matter field ``seat: <seat>``, written by ``task open --seat`` and changed by
``task seat <slug> <seat>`` (:func:`set_seat`), which spends the user's ``seat`` grant like open and close do. Who may
approve is unchanged: only the user's own prompt grants.

A task's MODULES (D506) are its TASK.md field ``modules: ["<path>", ...]``, the only home of assignment, written by
``task open`` (a batch's ``modules``) and changed by ``task modules <slug> <module>...`` (:func:`set_modules`) under
the user's ``modules`` grant; :func:`dev_lab.dev.taskmodules.check_modules` refuses a module another open task claims.

A task's ROLES (toolchain D207) are its TASK.md field ``roles:``, changed by ``task roles <slug> <role>...`` under the
user's ``roles`` grant (:mod:`dev_lab.dev.taskroles`).

A task's ALLOCATIONS (CONFIG-IS-ACCESS-TASK-IS-ALLOCATION) are its TASK.md field ``allocations: ["<host>:<what>", ...]``
-- which host USES which account or software for this task, a fact hosts-config may not hold -- added by ``task
allocate <slug> <host> <what>`` (:func:`set_allocation`) under the user's ``allocate`` grant, once
:func:`dev_lab.dev.allocation.reach_refusal` finds the reach in hosts-config, and dropped by ``task release <slug>
<host> <what>`` (:func:`release_allocation`) under the user's ``release`` grant; an entry the task does not hold is
refused by name. Moving a seat to another account is ``allocate`` the new entry and ``release`` the old: two acts, each
its own journal line, as every field verb is -- and the release alone repairs a task already holding both. A user
ruling already journaled is either grant: ``--ruling <task>:D<n>`` (:mod:`dev_lab.dev._task_ruling`), one row's text
may hold both commands.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Final, NamedTuple, cast

from dev_lab.dev import allocation, hostclass, taskauthority, taskgrantstore, taskmodules, taskroles
from dev_lab.dev._task_io import Branches, Forge, TaskRefused, locked
from dev_lab.dev._task_record import check_seat, check_text, land_field, landed, open_record, slug_of
from dev_lab.dev._task_ruling import consent
from dev_lab.dev.taskledger import ledger

__all__ = [
    'RULED',
    'UsageError',
    'allocations_of',
    'applied',
    'apply',
    'check',
    'items_of',
    'modules_field',
    'parse_file',
    'release_allocation',
    'run',
    'set_allocation',
    'set_modules',
    'set_seat',
]

#: The fields each verb's item may carry, its slug first.
_FIELDS: Final = {
    'open': ('slug', 'goal', 'seat', 'modules'),
    'close': ('slug', 'journal_only'),
    'seat': ('slug', 'seat'),
    'modules': ('slug', 'modules'),
    'allocate': ('slug', 'host', 'what'),
    'release': ('slug', 'host', 'what'),
    'roles': ('slug', 'roles'),
}
#: The field verbs a journaled user ruling may settle in place of a grant (``--ruling``, :mod:`._task_ruling`).
RULED: Final = frozenset({'allocate', 'release'})
#: The tables a batch file may hold.
_TABLES: Final = ('open', 'close', 'modules', 'seat', 'allocate', 'release', 'roles')
_OPEN_ARGS: Final = 3
_SEAT_ARGS: Final = 3
#: A modules or roles item: the slug and at least one module or role.
_MODULES_ARGS: Final = 2
#: An allocate or release item: the slug, the host and the account or software.
_ALLOCATE_ARGS: Final = 3
_ALLOCATIONS: Final = re.compile(r'(?m)^allocations: (.*)$')


class _Through(NamedTuple):
    """What :func:`apply` hands each verb: journal date, forge, branch reader (``None``: the real ones)."""

    date: str | None
    forge: Forge | None
    branches: Branches | None


class UsageError(ValueError):
    """The words do not form a request; the caller prints the verb's usage."""


def _named(item: dict[str, str]) -> str:
    return f'{item.get("verb")} {item.get("slug")}'


def _check_one(root: Path, item: dict[str, str], seen: set[str]) -> None:
    verb, slug = item.get('verb', ''), slug_of(item.get('slug', ''))
    if slug in seen:
        msg = f'task {slug} is named twice in one request'
        raise TaskRefused(msg)
    seen.add(slug)
    if verb not in _FIELDS:
        msg = f'the verb {verb!r} is none of {", ".join(_FIELDS)}'
        raise TaskRefused(msg)
    if extra := sorted(set(item) - {'verb', *_FIELDS[verb]}):
        msg = f'{", ".join(extra)} is no field of a {verb} item (fields: {", ".join(_FIELDS[verb])})'
        raise TaskRefused(msg)
    if verb == 'open':
        check_text(item.get('goal', ''), 'the task goal')
        if (root / slug).exists():
            msg = f'task {slug} exists in the ledger'
            raise TaskRefused(msg)
    else:
        found = open_record(root, slug)
        if verb == 'close':
            _journal_only(item.get('journal_only', ''), slug, [n for n, _, _ in found.journal.decisions])
    if verb == 'seat' or item.get('seat'):
        check_seat(item.get('seat', ''))
    if verb == 'modules' or item.get('modules'):
        taskmodules.check_modules(root, slug, _modules(item))
    fields = {} if verb == 'open' else taskmodules.fields_of(root, slug)
    _refuse_light(root, item.get('seat') or fields.get('seat', ''),
                 _modules(item) if verb in {'open', 'modules'} else taskmodules.modules_of(fields))  # fmt: skip
    _check_grant_fields(root, slug, verb, item)


def _check_grant_fields(root: Path, slug: str, verb: str, item: dict[str, str]) -> None:
    """The allocate, release and roles items' own checks: the reach, the entry held, the role a task may hold."""
    if verb == 'allocate':
        _check_allocation(root, slug, item.get('host', ''), item.get('what', ''))
    if verb == 'release':
        _check_release(root, slug, item.get('host', ''), item.get('what', ''))
    if verb == 'roles':
        taskroles.check_roles(taskroles.roles_of_item(item))


def _refuse_light(root: Path, seat: str, modules: Sequence[str]) -> None:
    """A light-host *seat* given native-heavy *modules* is refused (:mod:`dev_lab.dev.hostclass`)."""
    hostclass.refuse_light_heavy(seat.strip(), modules, taskmodules.seats(root))


def allocations_of(head: str) -> list[str]:
    """The ``allocations:`` a TASK.md text *head* declares, ``<host>:<what>`` each, in order; ``[]`` when none."""
    found = _ALLOCATIONS.search(head.partition('\n---\n')[0])
    return [one.strip().strip('"') for one in found[1].strip().strip('[]').split(',') if one.strip()] if found else []


def _check_allocation(root: Path, slug: str, host: str, what: str, clone: Path | None = None) -> str:
    """The ``<host>:<what>`` entry task *slug* may add; refused when malformed, present, or not reached."""
    if not re.fullmatch(r'[\w.-]+', host) or not re.fullmatch(r'[\w./@-]+', what):
        msg = f'task allocate {slug} names host {host!r} and {what!r}: each is one name (no blank, comma or colon)'
        raise TaskRefused(msg)
    entry = f'{host}:{what}'
    if entry in allocations_of((open_record(root, slug).dir / 'TASK.md').read_text(encoding='utf-8')):
        msg = f'task {slug} already allocates {entry}'
        raise TaskRefused(msg)
    try:
        where = clone or allocation.config_clone()
    except LookupError as unknown:
        raise TaskRefused(str(unknown)) from None
    if refused := allocation.reach_refusal(where, host, what):
        raise TaskRefused(refused)
    return entry


def _check_release(root: Path, slug: str, host: str, what: str) -> str:
    """The ``<host>:<what>`` entry task *slug* may drop; refused, naming what it holds, when it holds no such entry.

    hosts-config is not asked: a reach it no longer records is exactly what a release must still drop.
    """
    entry = f'{host}:{what}'
    held = allocations_of((open_record(root, slug).dir / 'TASK.md').read_text(encoding='utf-8'))
    if entry not in held:
        msg = (
            f'task {slug} allocates no {entry} (its allocations: {", ".join(held) or "none"}).\nDoor: release an entry '
            f'it holds, python -m dev_lab.dev.task release {slug} <host> <account|software>'
        )
        raise TaskRefused(msg)
    return entry


def _modules(item: dict[str, str]) -> list[str]:
    """The modules an item lists (stored comma-joined, as a batch file's TOML array is)."""
    return [m.strip() for m in item.get('modules', '').split(',') if m.strip()]


def modules_field(modules: Sequence[str]) -> str:
    """The TASK.md ``modules:`` line holding *modules*."""
    return 'modules: [' + ', '.join(f'"{m}"' for m in modules) + ']'


def _journal_only(field: str, slug: str, decisions: Sequence[int]) -> list[int]:
    """The decisions a close's ``journal_only`` field keeps in the journal only: ``all`` is every one of *decisions*."""
    if field == 'all':
        return list(decisions)
    kept: list[int] = []
    for word in filter(None, (w.strip() for w in field.split(','))):
        n = int(word[1:]) if re.fullmatch(r'D\d+', word) else None
        if n is None or n not in decisions:
            msg = f'{word} is no decision of task {slug} (journal_only lists "D<n>" ids or is "all")'
            raise TaskRefused(msg)
        kept.append(n)
    return kept


def check(root: Path, items: Sequence[dict[str, str]]) -> None:
    """Refuse the WHOLE of *items*, naming the first invalid one, unless every item is valid in the ledger *root*."""
    if not items:
        msg = 'a request lists at least one item'
        raise TaskRefused(msg)
    seen: set[str] = set()
    for n, item in enumerate(items, 1):
        try:
            _check_one(root, item, seen)
        except TaskRefused as refused:
            msg = f'item {n} ({_named(item)}) refused, so the whole batch is: {refused}'
            raise TaskRefused(msg) from None


def parse_file(path: Path) -> list[dict[str, str]]:
    """The items of a batch file: its tables (:data:`_TABLES`), in the order the file states them."""
    try:
        table = tomllib.loads(path.read_text(encoding='utf-8'))
    except (OSError, tomllib.TOMLDecodeError) as failed:
        msg = f'the batch file {path.as_posix()} does not read as TOML: {failed}'
        raise TaskRefused(msg) from None
    if extra := sorted(set(table) - set(_TABLES)):
        msg = f'the batch file holds {", ".join(extra)}; its tables are ' + ', '.join(f'[[{t}]]' for t in _TABLES)
        raise TaskRefused(msg)
    items: list[dict[str, str]] = []
    for verb, rows in table.items():
        listed = cast('list[object]', rows) if isinstance(rows, list) else []
        tables = [cast('dict[str, object]', r) for r in listed if isinstance(r, dict)]
        if not tables or len(tables) != len(listed):
            msg = f'{verb} in the batch file is an array of tables: [[{verb}]]'
            raise TaskRefused(msg)
        items.extend({'verb': verb, **{k: _text(v) for k, v in row.items()}} for row in tables)
    return items


def _text(value: object) -> str:
    """A field's value as a request stores it: a TOML array is its items joined by commas."""
    if isinstance(value, list):
        return ','.join(str(v) for v in cast('list[object]', value))
    return str(value)


def items_of(words: Sequence[str], *, seat: str = '') -> list[dict[str, str]]:
    """The items ``request <words>`` asks for; :class:`UsageError` when the words form none."""
    sub, rest = (words[0], list(words[1:])) if words else ('', [])
    if sub == 'open' and len(words) >= _OPEN_ARGS:
        return [{'verb': 'open', 'slug': rest[0], 'goal': ' '.join(rest[1:]), **({'seat': seat} if seat else {})}]
    if sub == 'close' and rest and not seat:
        return [{'verb': 'close', 'slug': slug} for slug in rest]
    if sub == 'seat' and len(words) == _SEAT_ARGS:
        return [{'verb': 'seat', 'slug': rest[0], 'seat': rest[1]}]
    if sub in {'modules', 'roles'} and len(rest) >= _MODULES_ARGS and not seat:
        return [{'verb': sub, 'slug': rest[0], sub: ','.join(rest[1:])}]
    if sub in {'allocate', 'release'} and len(rest) == _ALLOCATE_ARGS and not seat:
        return [{'verb': sub, 'slug': rest[0], 'host': rest[1], 'what': rest[2]}]
    if sub == 'batch' and len(rest) == 1 and not seat:
        return parse_file(Path(rest[0]))
    raise UsageError(sub)


def _front(text: str, field: str, line: str) -> str:
    """TASK.md *text* with its front-matter *field* line replaced by *line* (appended when absent)."""
    front, sep, body = text.partition('\n---\n')
    return re.sub(rf'(?m)^{field}: .*\n?', '', front).rstrip('\n') + f'\n{line}' + sep + body


def set_seat(
    slug: str, seat: str, *, date: str | None = None, dry_run: bool = False, authority: str | None = None
) -> str:
    """Set task *slug*'s ``seat:`` field, spending the user's ``seat`` grant; the journal line written.

    *authority*: a grant recorded consumed whose write never landed (:func:`apply` resumes it, B162).
    """
    root = ledger()
    check_seat(seat)
    with locked(root):
        found = open_record(root, slug)
        return land_field(root, found, 'seat', said=lambda grant: f'seat: {seat} (authority {grant})',
                          rewrite=lambda text: _front(text, 'seat', f'seat: {seat}'),
                          message=f'chore(tasks): seat {slug} {seat}', date=date, dry_run=dry_run,
                          authority=authority)  # fmt: skip


def set_modules(
    slug: str, modules: Sequence[str], *, date: str | None = None, dry_run: bool = False, authority: str | None = None
) -> str:
    """Set task *slug*'s ``modules:`` field, spending the user's ``modules`` grant; the journal line written."""
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        taskmodules.check_modules(root, slug, modules)
        _refuse_light(root, taskmodules.fields_of(root, slug).get('seat', ''), modules)
        return land_field(root, found, 'modules',
                          said=lambda grant: f'modules: {", ".join(modules)} (authority {grant})',
                          rewrite=lambda text: _front(text, 'modules', modules_field(modules)),
                          message=f'chore(tasks): modules {slug}', date=date, dry_run=dry_run,
                          authority=authority)  # fmt: skip


def set_allocation(
    slug: str, host: str, what: str, *, clone: Path | None = None, date: str | None = None, dry_run: bool = False,
    authority: str | None = None, ruling: str = '',
) -> str:  # fmt: skip
    """Add ``<host>:<what>`` to task *slug*'s ``allocations:`` under the user's ``allocate`` grant; the journal line.

    Refused before the grant is spent when hosts-config (*clone*, default this machine's) does not record the reach.
    *ruling* (``<task>:D<n>``): the user's journaled ruling that settles it, in place of a grant (toolchain D280).
    """
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        entry = _check_allocation(root, slug, host, what, clone)
        settled = consent(root, ruling, slug, host, what, verb='allocate') if ruling else authority

        def rewrite(text: str) -> str:
            return _front(text, 'allocations', _allocations_field([*allocations_of(text), entry]))

        return land_field(root, found, 'allocate', said=lambda grant: f'allocation: {entry} (authority {grant})',
                          rewrite=rewrite, message=f'chore(tasks): allocate {slug} {entry}', date=date,
                          dry_run=dry_run, authority=settled)  # fmt: skip


def release_allocation(
    slug: str, host: str, what: str, *, date: str | None = None, dry_run: bool = False, authority: str | None = None,
    ruling: str = '',
) -> str:  # fmt: skip
    """Drop ``<host>:<what>`` from task *slug*'s ``allocations:`` under the user's ``release`` grant; the journal line.

    Refused before the grant is spent when the task holds no such entry. *ruling* (``<task>:D<n>``): the user's
    journaled ruling that settles it, in place of a grant (:func:`dev_lab.dev._task_ruling.consent`).
    """
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        entry = _check_release(root, slug, host, what)
        settled = consent(root, ruling, slug, host, what, verb='release') if ruling else authority

        def rewrite(text: str) -> str:
            return _front(text, 'allocations', _allocations_field([e for e in allocations_of(text) if e != entry]))

        return land_field(root, found, 'release',
                          said=lambda grant: f'allocation released: {entry} (authority {grant})', rewrite=rewrite,
                          message=f'chore(tasks): release {slug} {entry}', date=date, dry_run=dry_run,
                          authority=settled)  # fmt: skip


def _allocations_field(entries: Sequence[str]) -> str:
    """The TASK.md ``allocations:`` line holding *entries*."""
    return 'allocations: [' + ', '.join(f'"{e}"' for e in entries) + ']'


def _one(item: dict[str, str], cwd: Path, *, dry_run: bool, through: _Through, authority: str | None = None) -> str:
    from dev_lab.dev import task  # noqa: PLC0415 -- the door's verbs import this module

    verb, slug, date = item['verb'], item['slug'], through.date
    if verb == 'open':
        where = task.open_task(slug, item['goal'], seat=item.get('seat', ''), modules=_modules(item), date=date,
                               forge=through.forge, dry_run=dry_run)  # fmt: skip
        return f'[task] opened {slug} at {where.as_posix()}'
    if verb == 'close':
        found = open_record(ledger(), slug)
        kept = _journal_only(item.get('journal_only', ''), slug, [n for n, _, _ in found.journal.decisions])
        where = task.close(
            slug, cwd=cwd, journal_only=kept, date=date, forge=through.forge, branches=through.branches, dry_run=dry_run
        )
        return f'[task] closed {slug}; archived to {where.as_posix()}'
    return f'[task] {_field(verb, slug, item, date=date, dry_run=dry_run, authority=authority)}'


def _field(
    verb: str, slug: str, item: dict[str, str], *, date: str | None, dry_run: bool, authority: str | None = None
) -> str:
    """Apply one TASK.md field item (modules, allocate, release, roles or seat) under its grant; the journal line."""
    if verb == 'modules':
        return set_modules(slug, _modules(item), date=date, dry_run=dry_run, authority=authority)
    if verb == 'allocate':
        return set_allocation(slug, item['host'], item['what'], date=date, dry_run=dry_run, authority=authority)
    if verb == 'release':
        return release_allocation(slug, item['host'], item['what'], date=date, dry_run=dry_run, authority=authority)
    if verb == 'roles':
        return taskroles.set_roles(slug, taskroles.roles_of_item(item), date=date, dry_run=dry_run, authority=authority)
    return set_seat(slug, item['seat'], date=date, dry_run=dry_run, authority=authority)


def applied(root: Path, code: str) -> dict[tuple[str, str], str]:
    """The ``(verb, slug)`` items of request *code* whose grant from *code* is consumed, each to that grant's id.

    A batch interrupted part way (a ledger lock timeout on item 2 after item 1 landed) resumes from here: the request
    stays pending for its unapplied items instead of being burned by its applied ones.
    """
    history = taskgrantstore.events(root)
    spent = {e.get('id') for e in history if e.get('event') == 'consumed'}
    return {(str(g['verb']), str(g['slug'])): str(g['id']) for g in history
            if g.get('event') == 'granted' and g.get('code') == code and g.get('id') in spent}  # fmt: skip


def _unlanded(root: Path, verb: str, slug: str, grant: str) -> bool:
    """Whether field item *verb* *slug*'s grant *grant* is recorded consumed yet its write never landed (B162)."""
    if verb in {'open', 'close'}:
        return False
    try:
        return not landed(open_record(root, slug), grant)
    except TaskRefused:
        return False


def apply(
    code: str, cwd: Path, *, date: str | None = None, forge: Forge | None = None, branches: Branches | None = None,
    dry_run: bool = False,
) -> list[str]:  # fmt: skip
    """Apply every item of the approved request *code* in order, each checked (its grant too) before the first.

    *date*, *forge* and *branches* reach :func:`dev_lab.dev.task.open_task` and ``close``.
    """
    root, through = ledger(), _Through(date, forge, branches)
    asked = taskauthority.requested(root, code)
    spent = applied(root, code)
    resume = {k: g for k, g in spent.items() if _unlanded(root, *k, g)}
    done = {k for k in spent if k not in resume}
    items = [i for i in asked if (i['verb'], i['slug']) not in done]
    if not items:
        msg = f'request {code} is fully applied: every item spent its grant'
        raise TaskRefused(msg)
    check(root, items)
    for n, item in enumerate(items, 1):
        try:
            _one(item, cwd, dry_run=True, through=through, authority=resume.get((item['verb'], item['slug'])))
        except (TaskRefused, taskauthority.AuthorityRefused) as refused:
            msg = f'item {n} ({_named(item)}) of request {code} refused, so nothing is applied: {refused}'
            raise TaskRefused(msg) from None
    kept = [f'[task] already applied: {_named(i)}' for i in asked if (i['verb'], i['slug']) in done]
    if dry_run:
        return [*kept, *(f'[task] would {_named(i)}' for i in items)]
    out = list(kept)
    for item in items:
        try:
            out.append(_one(item, cwd, dry_run=False, through=through,
                            authority=resume.get((item['verb'], item['slug']))))  # fmt: skip
        except (TaskRefused, TimeoutError) as failed:
            msg = (
                f'{_named(item)} of request {code} failed: {failed}\nRequest {code} stays pending for its '
                f'unapplied items\nDoor: python -m dev_lab.dev.task apply {code} resumes there'
            )
            raise TaskRefused(msg) from None
    return out


def run(verb: str, words: Sequence[str], *, cwd: Path, seat: str = '', dry_run: bool = False, ruling: str = '') -> str:
    """The CLI's ``request``, ``apply`` and field verbs (``seat``, ``modules``, ``allocate``, ``release``, ``roles``).

    Anything else is usage.
    """
    if verb == 'apply':
        if len(words) != 1:
            raise UsageError(verb)
        return '\n'.join(apply(words[0], cwd, dry_run=dry_run))
    if verb in _FIELDS and verb not in {'open', 'close'}:
        item = items_of([verb, *words])[0]
        if ruling and verb in RULED:
            write = set_allocation if verb == 'allocate' else release_allocation
            return f'[task] {write(item["slug"], item["host"], item["what"], dry_run=dry_run, ruling=ruling)}'
        return f'[task] {_field(verb, item["slug"], item, date=None, dry_run=dry_run)}'
    items = items_of(words, seat=seat)
    check(ledger(), items)
    listed = '\n'.join(f'  {_named(i)}' for i in items)
    if dry_run:
        return f'[task] would record one request for:\n{listed}'
    code = taskauthority.request(ledger(), items)
    return (
        f'[task] one request for:\n{listed}\nAsk the user to reply `approve {code}` before {taskauthority.dies()} and '
        f'tell them that hour; then run python -m dev_lab.dev.task apply {code}\n'
        'Unanswered by then, the code grants nothing: run this request again and ask with the new code'
    )
