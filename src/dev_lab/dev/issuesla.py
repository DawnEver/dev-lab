"""AN ISSUE GETS AN ANSWER: routed to its answerer on open, listed while unanswered, escalated past its SLA.

THE DEFECT (v1, 2026-12-02): 198 open issues had no reply, some two weeks old -- nothing routed a new ``wall`` or
``question`` to a session that answers it, and nothing noticed the silence. Three halves, ONE declaration, the
repo's ``[tool.dev_lab.issues]`` (every key optional; :data:`DEFAULTS` is the one place a default lives)::

    [tool.dev_lab.issues]
    routes = { wall = "toolchain", question = "integrator" }   # label -> the role that answers it
    sla = "2 h"           # unanswered this long: the owner is named again, once
    user_after = "24 h"   # unanswered this long: on the integrator's list for the user, once

* ROUTED ON OPEN. A role IS a task slug: the hearer (:mod:`dev_lab.dev.forgefeed`) delivers every new or changed
  issue carrying a routed label to the sessions subscribed to ``task:<role>`` (:func:`dev_lab.dev.forgethreads.route`)
  -- a toolchain session's branch ``pr/toolchain/...`` subscribes it, the integrator subscribes ``task:integrator``.
  An issue whose body names ``owner: <role>`` (an audit) reaches that role already
  (:data:`dev_lab.dev.forgethreads.OWNER`), and that naming wins over a label route.
* UNANSWERED (:func:`unanswered`, ``python -m dev_lab.dev.forge issue unanswered [--older 30m] [--label a,b]``). An
  open issue no comment answers but its filer's -- the filer is the login AND the provenance stamp it opened with
  (:mod:`dev_lab.dev.forgestamp`), since every agent on a box shares one login -- oldest first, with its age and
  owner. An escalation comment is never an answer. A thread once answered is remembered in the client's cache
  directory, so a tick re-reads only the comments of the still-silent.
* ESCALATED (:func:`escalate`, the repo's poller each serve tick, :func:`dev_lab.dev.forgeservesteps.repo_wide`).
  Past ``sla``, ONE comment re-names the owner -- its change wakes the owner's sessions through the hearer; past
  ``user_after``, the label ``owner:integrator`` (:data:`dev_lab.dev.forgeorphan.LABEL`, the one place the integrator
  reads) and ONE comment saying the user rules on it. A hidden marker per step makes each idempotent across hosts and
  ticks; every write goes through the client's journaled door (:mod:`dev_lab.dev.forgeoutbox`). Each issue past its
  SLA is also an ``integration`` alarm on the host card (``forge queue``).
"""

from __future__ import annotations

import dataclasses
import json
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons.quantity import parse

from dev_lab.dev.family import declared_table
from dev_lab.dev.forgealarm import INTEGRATION, Alarm
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import LabelMissing, add_label, ensure_labels
from dev_lab.dev.forgeorphan import LABEL as INTEGRATOR_LABEL
from dev_lab.dev.forgepulls import ListingIncomplete, Marker, issues, marker
from dev_lab.dev.forgethreads import owner_named
from dev_lab.dev.gitdirs import checkout_of
from dev_lab.dev.issuecomments import issue_comments

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from pathlib import Path

    from dev_lab.dev.forgework import Client
    from dev_lab.dev.issuecomments import IssueComment

__all__ = [
    'DEFAULTS', 'TABLE', 'Policy', 'Unanswered', 'alarms', 'escalate', 'load', 'policy_of', 'serve_step', 'unanswered',
]  # fmt: skip

#: The ``[tool.dev_lab.<TABLE>]`` a repo declares its issue routes and SLA in.
TABLE: Final = 'issues'
#: Every key's default -- the one place it is declared; a duration carries its unit.
DEFAULTS: Final[Mapping[str, Any]] = {
    'routes': {'wall': 'toolchain', 'question': 'integrator'},
    'sla': '2 h',
    'user_after': '24 h',
}
#: The keys that are durations.
DURATIONS: Final = ('sla', 'user_after')
#: The hidden marker of each escalation step, keyed by the step.
SLA: Final = marker(Marker.UNANSWERED, 'sla')
USER: Final = marker(Marker.UNANSWERED, 'user')


@dataclass(frozen=True)
class Policy:
    """A repo's issue declaration: label -> answering role, and the two escalation bounds."""

    routes: Mapping[str, str]
    sla: timedelta
    user_after: timedelta

    def owner(self, labels: Iterable[str], text: str) -> str:
        """The role that answers an issue: the ``owner:`` its *text* names, else its first routed label; ``''``."""
        return owner_named(text) or next((self.routes[one] for one in labels if one in self.routes), '')


def policy_of(table: Mapping[str, Any]) -> Policy:
    """*table* (a ``[tool.dev_lab.issues]``) over :data:`DEFAULTS`.

    Raises:
        ValueError: an unknown key, a route that is not label -> role, or a bound that is not a positive duration.

    """
    where = f'[tool.dev_lab.{TABLE}]'
    if unknown := sorted(set(table) - set(DEFAULTS)):
        msg = f'{where} has no key {", ".join(unknown)}; it declares {", ".join(DEFAULTS)}'
        raise ValueError(msg)
    held = {**DEFAULTS, **table}
    routes: object = held['routes']
    if not isinstance(routes, dict) or not all(
        isinstance(v, str) and v for v in cast('dict[str, object]', routes).values()
    ):
        msg = f'{where} routes must map a label to a role, e.g. {{ wall = "toolchain" }}; got {routes!r}'
        raise ValueError(msg)
    sla, user = (timedelta(seconds=parse(f'{where} {k}', held[k], 'duration', positive=True)) for k in DURATIONS)
    if user < sla:
        msg = f'{where} user_after ({held["user_after"]}) is shorter than sla ({held["sla"]}): the owner comes first'
        raise ValueError(msg)
    return Policy(cast('dict[str, str]', routes), sla, user)


def load(root: Path) -> Policy:
    """The declaration of the checkout holding *root*; :data:`DEFAULTS` outside a checkout or without one."""
    found = checkout_of(root)
    if found is None or not (manifest := found / 'pyproject.toml').is_file():
        return policy_of({})
    return policy_of(declared_table(tomllib.loads(manifest.read_text(encoding='utf-8')), TABLE, {}))


@dataclass(frozen=True)
class Unanswered:
    """One open issue nobody but its filer answered: who filed it, when, its labels, owner and escalations."""

    number: int
    title: str
    filer: str
    created: datetime
    labels: tuple[str, ...]
    owner: str
    url: str
    escalated: frozenset[str] = frozenset()

    def age(self, now: datetime) -> timedelta:
        """How long it has waited at *now*."""
        return now - self.created

    def line(self, now: datetime) -> str:
        """One row of the listing."""
        tags = f' [{", ".join(self.labels)}]' if self.labels else ''
        return f'#{self.number} {said_age(self.age(now))} owner {self.owner or "(none routed)"}{tags} -- {self.title}'


def said_age(age: timedelta) -> str:
    """*age* as ``3 d 4 h``, ``2 h 13 min`` or ``7 min``."""
    minutes = int(age.total_seconds() // 60)
    days, hours, mins = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return f'{days} d {hours} h'
    return f'{hours} h {mins} min' if hours else f'{mins} min'


def _stamp(body: str) -> str:
    """The provenance stamp *body* opens with (``[machine · agent · branch]``); ``''`` when none."""
    first = body.lstrip().split('\n', 1)[0].strip()
    return first if first.startswith('[') and first.endswith(']') else ''


def _answers(comments: Sequence[IssueComment], filer: tuple[str, str]) -> bool:
    """Whether a comment other than an escalation's answers: another login, or the same login stamped otherwise."""
    return any((one.author, _stamp(one.body)) != filer and Marker.UNANSWERED.value not in one.body for one in comments)


def _memo(client: Client) -> Path | None:
    home = client.cache_dir
    return None if home is None else home / f'answered-{client.forge.owner}-{client.forge.repo}.json'


def _answered(client: Client) -> set[int]:
    path = _memo(client)
    try:
        held: object = json.loads(path.read_text(encoding='utf-8')) if path else []
    except OSError, ValueError:
        return set()
    return {n for n in cast('list[object]', held) if isinstance(n, int)} if isinstance(held, list) else set()


def unanswered(
    client: Client, policy: Policy, *, now: datetime, older: timedelta = timedelta(0), labels: Iterable[str] = ()
) -> list[Unanswered]:
    """Every open issue at least *older* old, carrying any of *labels* (all when none), that nobody answered."""
    wanted, known = set(labels), _answered(client)
    found: list[Unanswered] = []
    for raw in issues(client, state='open'):
        number, tags = int(raw['number']), tuple(str(one.get('name') or '') for one in raw.get('labels') or ())
        created = datetime.fromisoformat(str(raw.get('created_at') or now.isoformat()))
        if number in known or (wanted and not wanted & set(tags)) or now - created < older:
            continue
        user = cast('Mapping[str, object]', raw.get('user') or {})
        body, filer = str(raw.get('body') or ''), str(user.get('login') or '')
        comments = issue_comments(client, number) if raw.get('comments') else ()
        if _answers(comments, (filer, _stamp(body))):
            known.add(number)
            continue
        steps = frozenset(key for key in (SLA, USER) if any(key in one.body for one in comments))
        owner = policy.owner(tags, f'{raw.get("title") or ""}\n{body}')
        url = str(raw.get('html_url') or '')
        found.append(Unanswered(number, str(raw.get('title') or ''), filer, created, tags, owner, url, steps))
    if (path := _memo(client)) is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(known)), encoding='utf-8')
    return sorted(found, key=lambda one: (one.created, one.number))


def escalate(client: Client, policy: Policy, *, now: datetime) -> list[Unanswered]:
    """Name the owner of each issue past ``sla``, list for the user each past ``user_after`` -- once each.

    Returns every issue past ``sla``, as escalated now.
    """
    late = unanswered(client, policy, now=now, older=policy.sla)
    for index, one in enumerate(late):
        age, steps = said_age(one.age(now)), set(one.escalated)
        if SLA not in steps:
            who = f'`{one.owner}`, this is yours' if one.owner else 'no label routes it: the integrator routes it'
            client.issue_comment(
                one.number, f'{SLA}\nUnanswered for {age} (SLA {said_age(policy.sla)}): {who} -- answer here.'
            )
            steps.add(SLA)
        if one.age(now) >= policy.user_after and USER not in steps:
            ensure_labels(client, [INTEGRATOR_LABEL])
            add_label(client, one.number, INTEGRATOR_LABEL)
            client.issue_comment(
                one.number,
                f'{USER}\nUnanswered for {age} (past {said_age(policy.user_after)}): on the integrator`s list for '
                f'the user (label `{INTEGRATOR_LABEL}`).',
            )
            steps.add(USER)
        late[index] = dataclasses.replace(one, escalated=frozenset(steps))
    return late


def alarms(late: Iterable[Unanswered], repo: str, *, now: datetime) -> list[Alarm]:
    """One ``integration`` alarm per issue past its SLA: what the host card (``forge queue``) shows."""
    return [
        Alarm(
            INTEGRATION,
            repo,
            f'#{one.number} unanswered for {said_age(one.age(now))}',
            f'{one.line(now)} ({one.url}): its owner answers it, or the integrator routes it.',
            about=f'unanswered-{one.number}',
        )
        for one in late
    ]


def serve_step(
    root: Path,
    client: Client,
    repo: str,
    *,
    now: datetime,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """The repo poller's pass: :func:`escalate`, then one alarm per issue past its SLA; a failure is said."""
    try:
        late = escalate(client, load(root), now=now)
    except (ForgeCallFailed, ListingIncomplete, LabelMissing, OSError, ValueError) as failed:
        say(f'[serve] the unanswered issues were not escalated: {failed}')
        return
    say(f'[serve] unanswered: {len(late)} issue(s) past their SLA')
    for one in alarms(late, repo, now=now):
        alarm(one)
