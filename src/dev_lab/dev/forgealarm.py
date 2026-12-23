"""A FAILURE NOBODY WATCHES MUST REACH A HUMAN -- the alarms ``forge serve`` raises from an unattended host.

A cron tick on a cluster login node logs into a file nobody reads. Five failures there are SILENT
unless raised: the forge refusing the stored credential (``auth``: a 401/403 that ``GET /user``
confirms even after git's refresh of an expired OAuth token, or none stored), a claim whose lease cannot be
renewed (``lease``: the forge refused the post, another owner
holds the claim now, or Slurm holds orphaned jobs), a cluster run that cannot advance (``run``), and
an account IDLE while work it could serve is pending (``idle``: nothing claimed, nothing in flight),
and a traffic jam: a candidate waiting past its class's bound (``starved``,
:mod:`dev_lab.dev.forgeschedule`), keyed by the candidate so each repeats on its own. One more is not
a failure but a PROMPT: on any host, an integration-queue row was written to its forge issue -- a lane
went READY, the integration tip became promotable, or a red needs routing (``integration``,
:mod:`dev_lab.dev.integrator`), keyed by the row so each new one is delivered at once. Two more are
origin's branch hygiene (:mod:`dev_lab.dev.branchprune`), raised by whichever host prunes: the merged
branches it deleted, or a prune that failed (``pruned``), and unmerged branches idle past the grace
(``stale-branch``), which are never deleted; and an account whose storage is still near its quota after
the retention pass (``storage``), and jobs on a cluster account that carry no session tag
(``untagged``), and a question awaiting the user's ruling past its bound (``asks``, :mod:`dev_lab.dev.taskasks`),
and a served repo's declared tool that no longer runs on its account (``needs``),
and a fleet gone dark -- every host of a platform stale, or a tick serving nothing
(``fleet``, :mod:`dev_lab.dev.forgefleet`), and a host PRESSED for disk, memory or CPU (``pressure``,
:mod:`dev_lab.dev.hostalarm`, ruling D54), keyed by which pressure so each repeats on its own, and a lock
left behind its dependency or a host off its lock (``drift``, :mod:`dev_lab.dev.drift`), keyed by the dependency,
and a serve ended at its tick wall, or stopped, naming its phase (``wall``, :mod:`dev_lab.dev.forgerounds`).
And one is raised from a workflow, not a host: a full (nightly or promotion) run's red row -- the Windows and macOS
legs a pull request no longer runs among them (``nightly``, :mod:`dev_lab.dev.nightlyred`, D178), keyed by its row.
And one is a fact about a UNIT, not a host: the same commit and context gave
two different results (``nondeterminism``, :func:`dev_lab.dev.forgeoutbox.flush`) -- the first stands.

EVERY ALARM IS ONE STRUCTURED LINE ON STDERR, ALWAYS: ``{"event": "lab_commons.forge.alarm", ...}``
(:data:`EVENT`). That line is the contract with a consumer that routes it (cc-config's Telegram/system
notify reads the tick's output); it carries no token, only the kind, the repo, a subject and a body.
WHERE THE FAMILY'S OWN CHANNELS ARE CONFIGURED THEY ARE USED TOO: the machine file's ``[alerts]``
table (:mod:`lab_commons.config`) drives :class:`dev_lab.supervise.alert.Notifier` -- Telegram,
email, webhook -- exactly as supervision does. No table, or none enabled, delivers nothing beyond the
line, and says so on the line (``"delivered": []``).
AND EVERY ALARM A TICK RAISES RIDES ON THAT HOST'S CARD (:mod:`dev_lab.dev.forgehosts`), which
``forge queue`` prints: the forge is the channel every machine reads, with or without ``[alerts]``.

ONLY FOUR KINDS PAGE (user ruling, toolchain ledger 2026-12-10, :mod:`dev_lab.supervise.alertlevel`): of these, a
platform dark for an hour (``fleet-dark``) and a pressed SERVER (``server-pressure``) page once on entry and once on
recovery; every other kind is recorded and told in ONE daily digest, unless ``[alerts] page`` promotes it.

A CRON TICK EVERY FIVE MINUTES MUST NOT PAGE EVERY FIVE MINUTES. A delivery of one ``(kind, repo)``
is repeated at most once per REPEAT WINDOW, which belongs to the person the alarms reach and so is
declared in the machine file's ``[alerts] repeat`` (:func:`repeat_window`, a duration; absent: 6 h)
(state: ``forge-alarms.json`` beside the machine file);
the structured line is written every time, because it is the log, and says ``"repeat": true`` inside
that window so a consumer routes only the first. A channel that failed is retried on the next tick.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.compute.durable import durable_text, read_table
from lab_commons.config import config_path, section
from lab_commons.log import emit
from lab_commons.quantity import Renamed, parse, refuse_renamed

from dev_lab.dev import metrics
from dev_lab.supervise.alert import Notifier
from dev_lab.supervise.alertlevel import CONDITIONS, Router
from dev_lab.supervise.notice import Context, Notice, host_label
from dev_lab.supervise.verdict import Severity

if TYPE_CHECKING:
    from dev_lab.dev._forge_records import PullRequest

__all__ = [
    'ASKS',
    'AUTH',
    'DRIFT',
    'ESCAPE',
    'EVENT',
    'FAMILY',
    'FLEET',
    'IDLE',
    'INTEGRATION',
    'LEASE',
    'NEEDS',
    'NIGHTLY',
    'NONDETERMINISM',
    'PRESSURE',
    'PRUNED',
    'RUN',
    'STALE_BRANCH',
    'STARVED',
    'STORAGE',
    'UNTAGGED',
    'WALL',
    'Alarm',
    'linked',
    'main',
    'pull_context',
    'repeat_window',
    'sound',
]  # fmt: skip

#: The ``event`` field of every alarm line -- what a consumer routes on.
EVENT: Final = 'lab_commons.forge.alarm'

#: The kinds (module docstring).
AUTH: Final = 'auth'
LEASE: Final = 'lease'
IDLE: Final = 'idle'
RUN: Final = 'run'
#: A candidate waited past its class's bound (:mod:`dev_lab.dev.forgeschedule`).
STARVED: Final = 'starved'
#: An integration row this host created or changed on the forge (:mod:`dev_lab.dev.integrator`).
INTEGRATION: Final = 'integration'
#: A host deleted merged idle origin branches, or failed to (:mod:`dev_lab.dev.branchprune`).
PRUNED: Final = 'pruned'
#: An UNMERGED origin branch sat idle past the declared grace; never deleted (:mod:`dev_lab.dev.branchprune`).
STALE_BRANCH: Final = 'stale-branch'
#: One unit gave two different results; the first stands (:func:`dev_lab.dev.forgeoutbox.flush`).
NONDETERMINISM: Final = 'nondeterminism'
#: Usage still at the quota pressure line after the retention pass (:mod:`dev_lab.dev.retention`).
STORAGE: Final = 'storage'
#: Jobs on a cluster account carry no session tag: they hold an unthrottled share (:mod:`lab_commons.hpc.allocation`).
UNTAGGED: Final = 'untagged'
#: A served repo's declared need no longer runs on its cluster account (:mod:`dev_lab.dev.hpcaccount.tick`).
NEEDS: Final = 'needs'
#: Every host of a platform is stale, or a tick serves nothing: once per episode (:mod:`dev_lab.dev.forgefleet`).
FLEET: Final = 'fleet'
#: A host pressed for disk, memory or CPU; *about* names which (:mod:`dev_lab.dev.hostalarm`, ruling D54).
PRESSURE: Final = 'pressure'
#: A lock pin behind its dependency past the bound, or a host running what its lock does not pin
#: (:mod:`dev_lab.dev.drift`, user ruling 2026-11-03); *about* names the dependency.
DRIFT: Final = 'drift'
#: A file written outside every allowed root, found by the tick's census (:mod:`dev_lab.dev.escapes`, 2026-11-03).
ESCAPE: Final = 'escape'
#: A family member not fully joined, found by the tick's family watch (:mod:`dev_lab.dev.family.watch`, 2026-11-09).
FAMILY: Final = 'family'
#: A vendor capability with no declared seat count, withheld from this host's supply (:mod:`.forgeservedeclared`).
SEAT: Final = 'seat'
#: A serve asked to stop at its tick wall (or by ``tick-stop``), named with its phase (:mod:`.forgerounds`).
WALL: Final = 'wall'
#: A full run's row read red, opened as a FIX (:mod:`dev_lab.dev.nightlyred`, D178); *about* names the row.
NIGHTLY: Final = 'nightly'
#: A question awaiting the user's ruling past its bound (:mod:`dev_lab.dev.taskasks`, PROPOSED); *about* names it.
ASKS: Final = 'asks'


#: The alarms that are a prompt or a notice, not a failure: they are no host failure in the metrics log.
PROMPTS: Final = (INTEGRATION, STALE_BRANCH, ASKS)


#: ``[alerts]`` keys retired by the 2026-11-25 ruling (the value carries its unit), refused with their new line.
ALERTS_RENAMED: Final = {'repeat_hours': Renamed('repeat', 'h')}
#: How long one delivery waits before it is delivered again when ``[alerts] repeat`` is undeclared.
REPEAT_UNDECLARED: Final = timedelta(hours=6)


def repeat_window(alerts: Mapping[str, Any]) -> timedelta:
    """How long one delivery waits before it is delivered again: ``[alerts] repeat`` (a duration), absent 6 h."""
    refuse_renamed('[alerts]', alerts, ALERTS_RENAMED)
    if 'repeat' not in alerts:
        return REPEAT_UNDECLARED
    return timedelta(seconds=parse('[alerts] repeat', alerts['repeat'], 'duration', positive=True))


@dataclass(frozen=True)
class Alarm:
    """One silent failure, named: its kind, the repo it concerns, a one-line subject and the remedy.

    *about* names WHICH thing of its kind (a starved candidate), so two of one kind repeat independently.
    *context* is what it concerns -- the PR (number, title, link), branch, commit, run, service -- so the humans
    are sent it as fields; *repo* fills its repository, and a forge URL links the PR and the commit.
    *notice* is the structured notice when the raiser has a reading of its own (host pressure); absent,
    :meth:`as_notice` builds one from the subject, the body and the context.
    """

    kind: str
    repo: str
    subject: str
    body: str
    about: str = ''
    context: Context = field(default_factory=Context)
    notice: Notice | None = None
    #: A CONDITION's reading that no longer holds (:data:`~dev_lab.supervise.alertlevel.CONDITIONS`): its recovery.
    cleared: bool = False

    def as_notice(self) -> Notice:
        """What the humans are sent: the raiser's own notice, else the subject, the context and the body."""
        if self.notice is not None:
            return self.notice
        return Notice(
            title=self.subject,
            severity=Severity.WARNING if self.kind in PROMPTS else Severity.CRITICAL,
            host=host_label(),
            context=linked(self.context, self.repo),
            findings=tuple(line for line in self.body.splitlines() if line.strip()),
            action='Act on the details below.',
        )


def linked(context: Context, repo: str) -> Context:
    """*context* with *repo* as its repository, and its PR and commit linked when *repo* is a forge URL."""
    web = repo.removesuffix('.git') if repo.startswith(('https://', 'http://')) else ''
    name = web.split('://', 1)[1].split('/', 1)[-1] if web else repo
    return replace(
        context,
        repo=context.repo or name,
        pr_url=context.pr_url or (f'{web}/pulls/{context.pr}' if web and context.pr is not None else ''),
        sha_url=context.sha_url or (f'{web}/commit/{context.sha}' if web and context.sha else ''),
    )


def pull_context(pull: PullRequest) -> Context:
    """A pull request's number, title, link, branch and head commit, as an alarm's context."""
    return Context(pr=pull.number, pr_title=pull.title, pr_url=pull.url, branch=pull.head, sha=pull.head_sha)


def _state() -> Path:
    return config_path().parent / 'forge-alarms.json'


def _last(path: Path) -> dict[str, str]:
    return read_table(path)


def sound(
    alarm: Alarm,
    *,
    alerts: Mapping[str, Any] | None = None,
    send: Callable[[Notice], list[Any]] | None = None,
    now: datetime | None = None,
    root: Path | None = None,
) -> tuple[str, ...]:
    """Write the alarm's line; route it by its kind's level unless delivered within the window.

    The window is :func:`repeat_window` of *alerts*. The level is :mod:`dev_lab.supervise.alertlevel`'s (user ruling,
    toolchain ledger 2026-12-10): a paging kind is sent now, every other kind is recorded for the daily digest
    (``delivered: ["digest"]``). A CONDITION kind (a dark platform, a pressed server) pages once on entry and once
    when an alarm with ``cleared`` says it recovered, never in between.

    *alerts* is the ``[alerts]`` table (default: the machine file's); *send* replaces the notifier.
    Returns the channels that took it.
    """
    now = now or datetime.now(UTC)
    table = section('alerts') if alerts is None else alerts
    router = Router(table, send or Notifier({'alerts': table}).send)
    key = ':'.join(filter(None, (alarm.kind, alarm.repo, alarm.about)))
    if alarm.kind in CONDITIONS:  # entered once (after its hold), recovered once, never repeated
        where_ = ':'.join(filter(None, (alarm.repo, alarm.about)))
        results = router.state(alarm.kind, alarm.as_notice(), active=not alarm.cleared, key=where_, now=now)
        due = bool(results)
        if alarm.cleared and not due:
            return ()
        delivered = tuple(d.channel for d in results if d.ok)
        _emit(alarm, delivered, due=due)
        return delivered
    if alarm.cleared:
        return ()
    path = _state()
    last = _last(path)
    due = key not in last or now - datetime.fromisoformat(last[key]) >= repeat_window(table)
    delivered: tuple[str, ...] = ()
    if due and alarm.kind not in PROMPTS:
        where = running_checkout() if root is None else root
        try:
            metrics.record(metrics.HOST_FAILURE, root=where, repo=alarm.repo, rule=alarm.kind, reason=alarm.kind)
        except (OSError, RuntimeError, TypeError, ValueError) as lost:  # its path is read from the machine file
            emit(f'[alarm] no metrics line for this alarm, which is still raised: {lost}', err=True)
    if due:
        results = router.alert(alarm.kind, alarm.as_notice(), now=now)  # pages, or waits for the daily digest
        delivered = tuple(d.channel for d in results if d.ok)
        if delivered or not results:  # taken, or nothing to retry: the line alone is the delivery
            durable_text(path, json.dumps({**last, key: now.isoformat()}))
    _emit(alarm, delivered, due=due)
    return delivered


def _emit(alarm: Alarm, delivered: tuple[str, ...], *, due: bool) -> None:
    line = {'event': EVENT, 'kind': alarm.kind, 'repo': alarm.repo, 'subject': alarm.subject}
    emit(json.dumps({**line, 'body': alarm.body, 'delivered': list(delivered), 'repeat': not due}), err=True)


def running_checkout() -> Path:
    """The checkout holding the code that runs: the first ancestor of this file with a ``.git``.

    THE METRICS ROOT IS NEVER THE CWD: the hpc deploy and a scheduled tick start this in the home directory, and a
    cwd root wrote ``~/output/logs/...`` there (user report 2026-11-24). An editable install sits in its checkout's
    ``src/``; an installed one in its checkout's ``.venv``; either way an ancestor holds ``.git``.

    Raises:
        FileNotFoundError: no ancestor is a checkout, naming the ``root`` argument that supplies one.

    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / '.git').exists():
            return parent
    msg = f'{here} lies in no checkout, so a metrics line has no home: pass sound(..., root=<checkout>) or --root'
    raise FileNotFoundError(msg)


def main(argv: Sequence[str] | None = None) -> int:
    """``[--root R] <kind> <repo> <subject> <body>``: sound one alarm from another process (the hpc deploy)."""
    args = list(sys.argv[1:] if argv is None else argv)
    root = None
    if args[:1] == ['--root'] and len(args) > 1:
        root, args = Path(args[1]), args[2:]
    try:
        kind, repo, subject, body = args
    except ValueError:
        emit('usage: python -m dev_lab.dev.forgealarm [--root <checkout>] <kind> <repo> <subject> <body>', err=True)
        return 2
    sound(Alarm(kind, repo, subject, body), root=root)
    return 0


if __name__ == '__main__':
    sys.exit(main())


__provenance__ = ('original',)
