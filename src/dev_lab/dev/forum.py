"""THE FORUM SEAT'S VERBS: watch every comment of a repository, take a census of its seats, read comments whole.

These verbs are the first consumer-facing surface of the seat-presence and watch layer, devlab-host stage 4
(``docs-src/dev/devlab-host.md``: the ``sessions`` registry and ``mailbox``). They are not a parallel tool: today
:func:`census` computes presence from forge and git facts (a seat's last tagged post, the last push to each
``origin/pr/*/integration``); in stage 4 the host's ``sessions`` registry replaces that source and the verbs keep
their shape.

* ``watch [--repo R] [--self TAG] [--seat S]... [--follow]`` -- every new issue and PR comment repo-wide, read
  through the ONE forge client (:func:`~dev_lab.dev.forgeclient.client_for`, its HTTP cache included) from
  ``/issues/comments?since=`` with a machine-local cursor under the hearer's directory
  (:func:`~dev_lab.dev.forgethreads.feed_dir`). PROPOSED, fast-review and D656 posts are marked; forge tidy, folded,
  superseded and retargeted posts and the poster's own tag (``--self``) are dropped. ``--follow`` keeps polling,
  one flushed line per comment, for a Monitor.
* ``census [--repo R] [--seat S]... [--hours H] [--silent-min N] [--json]`` -- each seat's last post (the seat
  its speaker read from the post's head by :func:`seat_of`)
  and the last push to each ``origin/pr/*/integration`` (fetched through :mod:`dev_lab.dev.netverb`); a seat silent
  past N minutes is ``SILENT``, one whose last post is a wait or a wall is ``WAIT``.
* ``read [--repo R] <id>...`` -- each comment printed in full.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Protocol, cast

from lab_commons.compute.durable import durable_text
from lab_commons.log import emit

from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgethreads import feed_dir, read_json
from dev_lab.dev.lanepolicy import FAMILY_INTEGRATION, Policy, load_policy
from dev_lab.dev.taskhead import GLOBS, task_of

__all__ = ['census', 'main', 'marks', 'noise', 'watch_once']

#: A post's opener ``**<TAG>:**`` (the board form): the seat a post speaks as when it names no known seat.
OPENER: Final = re.compile(r'\*\*(?P<tag>[^*\s:][^*\n:]*?):\*\*')
#: A seat id: a host or role word, a dash, a suffix (``M2-forum``, ``G-1``, ``Meng-2``, ``G-integrator``).
SEAT: Final = re.compile(r'[A-Za-z]+\d*(?:-[\w]+)+')
#: The run of ``[...]`` tags a post opens with.
HEAD_TAGS: Final = re.compile(r'(?:\[[^\]\n]{1,100}\]\s*)+')
#: One ``[...]`` tag's inside.
TAG: Final = re.compile(r'\[([^\]\n]+)\]')
#: The separators inside a machine header tag: the middle dot.
DOT: Final = '·'
#: How far into a comment its seat tag must sit.
TAG_SPAN: Final = 160
#: The marks a forum reader must not miss.
MARKS: Final = (
    ('PROPOSED', re.compile(r'\bPROPOSED\b')),
    ('FAST-REVIEW', re.compile(r'\bfast[- ]review', re.IGNORECASE)),
    ('D656', re.compile(r'\bD656\b')),
)
#: Machine posts no seat needs to read: forge tidy, folded, superseded, retargeted, break-glass merges.
NOISE: Final = re.compile(
    r'\*\*forge tidy\*\*|folded into #\d+|\bsuperseded by\b|^\s*retargeted from|^\s*BREAK-GLASS merge\b',
    re.IGNORECASE | re.MULTILINE,
)
#: A last post that says its seat is waiting or walled.
WAIT: Final = re.compile(r'block|wait|stuck|refus|wall|lacking|cannot|outage|pending|queued', re.IGNORECASE)
#: The poll period of ``watch --follow``.
POLL_S: Final = 120.0
#: The page size asked of the forge.
PAGE: Final = 50
#: Seen ids kept beside the cursor (the ``since`` boundary is inclusive).
SEEN_KEEP: Final = 2000
#: Every verb and its options.
USAGE: Final = (
    'usage: python -m dev_lab.dev.forum watch [--repo R] [--self TAG] [--seat S]... [--follow]'
    ' | census [--repo R] [--seat S]... [--hours H] [--silent-min N] [--json] | read [--repo R] <id>...'
)

Comment = dict[str, Any]


class _Where(Protocol):
    @property
    def host(self) -> str: ...
    @property
    def owner(self) -> str: ...
    @property
    def repo(self) -> str: ...


class ForgeReader(Protocol):
    """What these verbs need of the forge client: its repository path and one REST call."""

    @property
    def repo(self) -> str:
        """The repository's API path, ``repos/<owner>/<name>``."""
        ...

    @property
    def forge(self) -> _Where:
        """The forge and repository the client speaks to."""
        ...

    def call(self, method: str, path: str) -> Any:  # noqa: ANN401 -- JSON
        """One REST call."""
        ...


def _stamp(at: datetime) -> str:
    return at.strftime('%Y-%m-%dT%H:%M:%SZ')


def _parse(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp)


def _minutes(now: datetime, stamp: str) -> int:
    return int((now - _parse(stamp)).total_seconds() // 60)


def fetch(client: ForgeReader, since: str) -> list[Comment]:
    """Every issue and PR comment of *client*'s repository updated since *since*, oldest id first."""
    out: list[Comment] = []
    q = urllib.parse.quote(since, safe='-TZ')
    page = 1
    while True:
        batch: object = client.call('GET', f'{client.repo}/issues/comments?since={q}&limit={PAGE}&page={page}')
        if not isinstance(batch, list) or not batch:
            break
        out += [c for c in batch if isinstance(c, dict)]  # pyright: ignore[reportUnknownVariableType]
        if len(batch) < PAGE:  # pyright: ignore[reportUnknownArgumentType]
            break
        page += 1
    return sorted(out, key=lambda c: int(c['id']))


def _known(name: str, known: Sequence[str]) -> str:
    """*name* in its known spelling when a known seat matches it case-insensitively, else *name*."""
    return next((k for k in known if k.lower() == name.lower()), name)


def trunk_roles(root: Path | None) -> frozenset[str]:
    """The header roles that mean "on the trunk": *root*'s registered integration branch and trunk, and ``''``.

    With no checkout, or one registering no branch, the family defaults (:data:`FAMILY_INTEGRATION` and its trunk):
    a post header names no repository, so only a known checkout can narrow it (user ruling D82).
    """
    family = Policy(integration=FAMILY_INTEGRATION)
    try:
        policy = load_policy(root) if root is not None else family
    except ValueError:
        policy = family
    return frozenset({policy.integration, policy.trunk, ''})


#: The trunk roles when no checkout is known.
FAMILY_TRUNK_ROLES: Final = trunk_roles(None)


def seat_of(body: str, seats: Iterable[str] = (), trunks: Collection[str] = FAMILY_TRUNK_ROLES) -> str:
    """The seat *body* speaks as, read from its HEAD only; ``''`` when the head names none.

    A post names its speaker first: its leading ``[...]`` tags, then the words right after them. In order:

    1. a leading tag whose first part (before ``·`` or ``/``) is a seat id (:data:`SEAT`), e.g. ``[M2-forum]``,
       ``[G-1 · claude]``, ``[M1-2 / field-solve]``, a seat message's ``[WSa -> G · codex]`` (a known *seats*
       name counts as one here: ``G``);
    2. the first word after the tags when it is a seat id or a known *seats* name (``M4-1: checked``), or an
       :data:`OPENER` there (``**lead-7:**``);
    3. the machine header ``[<host> · <agent> · <role>]`` alone: ``<host>-<role>``, the role a branch's task
       (``pr/<task>/...``) or bare ``<host>`` on the trunk -- a role in *trunks* (:func:`trunk_roles`).

    A seat merely NAMED later (``-> M5-3``, ``re: **ENG-2:**``) or a bold heading inside the text is never the speaker.
    """
    known = sorted(set(seats), key=len, reverse=True)
    head = body[:TAG_SPAN].lstrip()
    tags = HEAD_TAGS.match(head)
    parts = [t.strip() for t in TAG.findall(tags.group(0))] if tags else []
    for tag in parts:
        first = re.split(rf'\s*(?:[{DOT}/]|->)\s*', tag, maxsplit=1)[0].strip()
        if SEAT.fullmatch(first) or first.lower() in {k.lower() for k in known}:
            return _known(first, known)
    rest = head[tags.end() :] if tags else head
    if opened := re.match(OPENER, rest):
        return _known(opened['tag'].strip(), known)
    word = re.match(r'([\w-]+)', rest)
    if word and (SEAT.fullmatch(word.group(1)) or word.group(1).lower() in {k.lower() for k in known}):
        return _known(word.group(1), known)
    found = ''
    for tag in parts:  # the last header with a role wins: a session's own tag follows its checkout's
        bits = [b.strip() for b in tag.split(DOT)]
        if len(bits) == 3:  # noqa: PLR2004 -- host, agent, role
            host, _agent, role = bits
            if role.startswith('pr/'):
                role = role.split('/')[1]
            trunk = role in trunks
            found = (found or host) if trunk else f'{host}-{role}'
    return found


def marks(body: str) -> list[str]:
    """The :data:`MARKS` *body* carries."""
    return [name for name, pattern in MARKS if pattern.search(body)]


def noise(body: str) -> bool:
    """Whether *body* opens as a machine post no seat needs (:data:`NOISE`)."""
    return bool(NOISE.search(body[: TAG_SPAN * 2]))


def _field(found: object, key: str) -> str:
    """*found*'s *key* as text when *found* is a JSON object, else ``''``."""
    return str(cast('dict[str, object]', found).get(key) or '') if isinstance(found, dict) else ''


def _body(c: Comment) -> str:
    return str(c.get('body') or '')


def _line(c: Comment) -> str:
    num = str(c.get('issue_url') or c.get('pull_request_url') or '').rstrip('/').rsplit('/', 1)[-1]
    tags = ''.join(f'[{m}] ' for m in marks(_body(c)))
    login = _field(c.get('user'), 'login')
    flat = ' '.join(_body(c).split())
    return f'#{num} c{c["id"]} {login} {c.get("created_at", "")} {tags}{flat[:300]}'


def _cursor(client: ForgeReader) -> Path:
    where = client.forge
    return feed_dir() / 'forum' / where.host / where.owner / f'{where.repo}.json'


def watch_once(
    client: ForgeReader,
    *,
    self_tag: str = '',
    seats: Iterable[str] = (),
    now: datetime,
    trunks: Collection[str] = FAMILY_TRUNK_ROLES,
) -> list[str]:
    """The lines of every comment new since the persisted cursor, which then moves past them."""
    known = {*seats, self_tag} - {''}
    path = _cursor(client)
    state = read_json(path)
    since = str(state.get('since') or _stamp(now - timedelta(hours=1)))
    kept: object = state.get('seen') or []
    seen = {int(i) for i in cast('list[int]', kept)}
    lines: list[str] = []
    comments = fetch(client, since)
    for c in comments:
        if int(c['id']) in seen:
            continue
        seen.add(int(c['id']))
        if noise(_body(c)) or (self_tag and seat_of(_body(c), known, trunks).lower() == self_tag.lower()):
            continue
        lines.append(_line(c))
    since = max([since, *(str(c.get('updated_at') or c['created_at']) for c in comments)])
    path.parent.mkdir(parents=True, exist_ok=True)
    durable_text(path, json.dumps({'since': since, 'seen': sorted(seen)[-SEEN_KEEP:], 'polled': _stamp(now)}))
    return lines


def ledger_seat_names() -> list[str]:
    """The seats of the machine ledger's open tasks: the names a post is told apart by."""
    from dev_lab.dev._forgefeed_hear import ledger_seats  # noqa: PLC0415 -- read only by census and watch

    return sorted(set(ledger_seats().values()))


def integration_pushes(root: Path) -> dict[str, str]:
    """Each task integration branch (:mod:`dev_lab.dev.taskhead`) -> its tip's committer time (UTC), after a fetch."""
    from dev_lab.dev.checkout import git_out  # noqa: PLC0415 -- census only
    from dev_lab.dev.netverb import run_network_verb  # noqa: PLC0415 -- census only

    report = run_network_verb(['git', 'fetch', '--quiet', 'origin'], cwd=root)
    if not report.ok:
        emit(
            '[forum] fetch failed; pushes are as last fetched (door: python -m dev_lab.dev.netverb -- git fetch)',
            err=True,
        )
    shown = git_out(
        root,
        'for-each-ref',
        '--format=%(refname:short) %(committerdate:iso-strict)',
        *(f'refs/remotes/origin/{glob}' for glob in GLOBS),
    )
    rows = (row.partition(' ') for row in (shown or '').splitlines())
    # ref[7:] drops 'origin/': the branch taskhead names
    return {ref: _stamp(_parse(when).astimezone(UTC)) for ref, _, when in rows if when and task_of(ref[7:])}


def census(
    client: ForgeReader,
    pushes: Mapping[str, str],
    *,
    now: datetime,
    seats: Iterable[str] = (),
    hours: float = 6,
    silent_min: int = 30,
    trunks: Collection[str] = FAMILY_TRUNK_ROLES,
) -> dict[str, list[dict[str, Any]]]:
    """Each seat's last post with its flags, and each integration branch's last push, oldest first."""
    known = set(seats)
    last: dict[str, Comment] = {}
    for c in fetch(client, _stamp(now - timedelta(hours=hours))):
        if not noise(_body(c)) and (seat := seat_of(_body(c), known, trunks)):
            last[seat] = c
    rows: list[dict[str, Any]] = []
    for seat, c in sorted(last.items(), key=lambda kv: str(kv[1]['created_at'])):
        minutes = _minutes(now, str(c['created_at']))
        post = ' '.join(_body(c).split())
        flags = (['SILENT'] if minutes > silent_min else []) + (['WAIT'] if WAIT.search(post) else [])
        rows.append(
            {
                'seat': seat,
                'comment': c['id'],
                'at': c['created_at'],
                'minutes': minutes,
                'flags': flags,
                'post': post[:150],
            }
        )
    branches: list[dict[str, Any]] = [
        {'branch': ref, 'pushed': at, 'minutes': _minutes(now, at)}
        for ref, at in sorted(pushes.items(), key=lambda kv: kv[1])
    ]
    return {'seats': rows, 'branches': branches}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forum', usage=USAGE)
    verbs = parser.add_subparsers(dest='verb')
    w = verbs.add_parser('watch')
    w.add_argument('--self', dest='self_tag', default='')
    w.add_argument('--follow', action='store_true')
    c = verbs.add_parser('census')
    c.add_argument('--hours', type=float, default=6)
    c.add_argument('--silent-min', type=int, default=30)
    c.add_argument('--json', action='store_true')
    r = verbs.add_parser('read')
    r.add_argument('ids', nargs='+')
    for sub in (w, c, r):
        sub.add_argument('--repo', default='')
    for sub in (w, c):
        sub.add_argument('--seat', action='append', default=[])
    return parser


@dataclass(frozen=True)
class _Run:
    client: ForgeReader
    clock: Callable[[], datetime]
    pushes: Callable[[], Mapping[str, str]]
    seats: Callable[[], Iterable[str]]
    sleep: Callable[[float], None]
    trunks: Collection[str] = FAMILY_TRUNK_ROLES


def _read(run: _Run, ids: Sequence[str]) -> int:
    for raw in ids:
        cid = raw.lstrip('c')
        emit(f'#### c{cid}', flush=True)
        found: object = run.client.call('GET', f'{run.client.repo}/issues/comments/{cid}')
        emit(_field(found, 'body'), flush=True)
    return 0


def _census(run: _Run, args: argparse.Namespace) -> int:
    got = census(
        run.client,
        run.pushes(),
        now=run.clock(),
        seats=[*run.seats(), *args.seat],
        hours=args.hours,
        silent_min=args.silent_min,
        trunks=run.trunks,
    )
    if args.json:
        emit(json.dumps(got, indent=2))
        return 0
    for s in got['seats']:
        emit(f'{s["minutes"]:5d}min {s["seat"]:12s} c{s["comment"]} {",".join(s["flags"]):12s} {s["post"]}')
    for b in got['branches']:
        emit(f'{b["minutes"]:5d}min push {b["branch"]}')
    if not got['seats']:
        emit(f'no seat post in the last {args.hours:g}h on {run.client.repo}')
    if not got['branches']:
        emit('no origin/pr/*/integration branch in this checkout')
    return 0


def _watch(run: _Run, *, self_tag: str, follow: bool, extra: Sequence[str]) -> int:
    seats = [*run.seats(), *extra]
    while True:
        try:
            for line in watch_once(run.client, self_tag=self_tag, seats=seats, now=run.clock(), trunks=run.trunks):
                emit(line, flush=True)
        except Exception as failed:  # a follow reports and keeps polling
            if not follow:
                raise
            emit(f'FORUM-POLL-ERROR {type(failed).__name__}: {failed}', flush=True)
        if not follow:
            return 0
        run.sleep(POLL_S)


def main(
    argv: Sequence[str] | None = None,
    *,
    client: ForgeReader | None = None,
    now: datetime | None = None,
    pushes: Callable[[], Mapping[str, str]] | None = None,
    seats: Callable[[], Iterable[str]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run one verb (:data:`USAGE`); 2 with the usage on a call matching none."""
    words = list(sys.argv[1:] if argv is None else argv)
    if not words or words[0] not in {'watch', 'census', 'read'}:
        emit(USAGE, err=True)
        return 2
    args = _parser().parse_args(words)
    root = Path.cwd()
    if client is None:
        from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415 -- the one forge client

        client = client_for(root, repo=args.repo)
    run = _Run(
        client=client,
        clock=(lambda: now) if now is not None else (lambda: datetime.now(UTC)),
        pushes=pushes or (lambda: integration_pushes(root)),
        seats=seats or ledger_seat_names,
        sleep=sleep,
        trunks=trunk_roles(root),
    )
    try:
        if args.verb == 'read':
            return _read(run, args.ids)
        if args.verb == 'census':
            return _census(run, args)
        return _watch(run, self_tag=args.self_tag, follow=args.follow, extra=args.seat)
    except ForgeCallFailed as failed:
        emit(
            f'FORUM REFUSED: {failed} -- door: run from a checkout of that repository (cd into it); '
            "--repo names another repository on this checkout's forge only",
            err=True,
        )
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

# the forum seat's verbs, first surface of devlab-host stage 4 presence/watch
__provenance__ = ('original',)
