"""THE HARNESS ENTRY: tick, produce or advance, publish -- a contract break fails loudly, a silent failure alarms."""

from __future__ import annotations

import dataclasses
import errno
import functools
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from _box_fake import TEST_MACHINE, ended, quiet, record
from _forge_fake import git_out, run_git
from _forge_state import StateForge
from _roles_fixtures import EVERY_CI, HPC_REVIEWED, carry, seats_family
from lab_commons.box import GB, Capacity, Holding, ProcessEnd, Refused, hold
from lab_commons.compute import learned
from lab_commons.compute.measured import OOM_GROWTH
from lab_commons.compute.model import Candidate, Ranked, Resources, Supply
from lab_commons.compute.presence import Evidence, Presence
from lab_commons.config import CONFIG_ENV
from lab_commons.hpc.account import ClusterAccount
from lab_commons.hpc.records import write_record
from lab_commons.hpc.shell import FULL

from dev_lab.dev import (
    _forgeproduce_box,
    _forgeserve_tidy,
    branchpolicy,
    forgeaffinity,
    forgeclaim,
    forgehosts,
    forgekeep,
    forgepoller,
    forgeproduce,
    forgerounds,
    forgerun,
    forgerunpost,
    forgerunstate,
    forgeserve,
    forgeservesteps,
    forgeship,
    forgesubmit,
    forgeyield,
    metrics,
    prlanded,
)
from dev_lab.dev.forgealarm import AUTH, IDLE, INTEGRATION, PRUNED, RUN, STARVED, UNTAGGED, Alarm
from dev_lab.dev.forgeclaim import OPEN, Claim, Work
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeintegration import Child, Feedback, Ticked
from dev_lab.dev.forgeproduce import Produced
from dev_lab.dev.forgetick import TickReport
from dev_lab.dev.forgetidy import Hygiene
from dev_lab.dev.netverb import Attempt, Diagnosis, Report
from dev_lab.dev.platformparts import ClusterPart
from dev_lab.dev.producer import (
    PRODUCING_VAR,
    REQUEUES,
    RETRYABLE,
    Owner,
    ProducerExit,
    outage_env,
    owner_of,
    release_reason,
)
from dev_lab.dev.shatree import Tree, TreeFailed

_DECLARED = "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n"  # every repo declares it (D83)


@pytest.fixture(autouse=True)
def _declared(tmp_path: Path) -> None:
    """Every repo declares its integration branch (D83), so the serve root a test hands over declares it too."""
    (tmp_path / 'pyproject.toml').write_text(_DECLARED, encoding='utf-8')


SHA = 'a' * 40
BOX = Capacity(cpu=3.0, mem_bytes=24 * GB, seats={})
UNREACHABLE = 'forge unreachable'
NOW = datetime(2026, 10, 11, 12, tzinfo=UTC)
FORGE_NOW = NOW + timedelta(minutes=7)  # the forge's clock, deliberately not the host's
ME = Claim('G', 'alice', NOW + timedelta(hours=6))
SEAT = ClusterAccount('ada', 'alice')


class _Proc:
    """A fake producer: prints *lines*, outlives *beats* heartbeats, exits *code*; the box records *box*.

    *box* defaults to the child's own exit; a :class:`Refused`, a killed :class:`ProcessEnd` or ``None`` (a
    crashed box, no record) is what the box decided instead.
    """

    _OWN: object = object()

    def __init__(
        self,
        code: int,
        lines: tuple[str, ...] = (),
        beats: int = 0,
        pid: int | None = None,
        box: ProcessEnd | Refused | object | None = _OWN,
        *,
        said: str = '',
    ) -> None:
        self.code, self.beats, self.pid, self.said = code, beats, pid, said
        self.box = ended(code) if box is _Proc._OWN else box
        self.stdout = iter(f'{line}\n' for line in lines)

    def wait(self, timeout: float | None = None) -> int:
        if self.beats:
            self.beats -= 1
            cmd = 'fake'
            raise subprocess.TimeoutExpired(cmd, timeout or 0)
        return self.code

    def kill(self) -> None:
        self.beats = 0


class _Forge:
    """Records every status post; a part's producer may post its own verdict."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, str, str]] = []

    def post(self, _client, _sha, *, context, state, description, target_url='') -> None:
        self.posts.append((context, state, description))

    def history(self, _client, _sha) -> tuple[SimpleNamespace, ...]:
        return tuple(SimpleNamespace(context=c, state=s, description=d, created=None) for c, s, d in self.posts)

    def claimed(self, client, sha) -> tuple[SimpleNamespace, ...]:
        """The history as the claim gate reads it: ``ME``'s claim on each part heads it."""
        head = [SimpleNamespace(context=f'tests/{part}', state='pending', description=ME.description(), created=None)
                for part in ('windows', 'linux')]  # fmt: skip
        return (*head, *self.history(client, sha))

    def route(self, monkeypatch) -> None:
        """Every forge seam the producer reaches -- its own, and the claim gate's -- onto this forge."""
        monkeypatch.setattr(forgeproduce, 'status_post', self.post)
        monkeypatch.setattr(forgeproduce, 'status_history', self.history)
        monkeypatch.setattr(forgeclaim, 'status_post', self.post)
        monkeypatch.setattr(forgeclaim, 'status_history', self.claimed)
        monkeypatch.setattr(forgeclaim, 'forge_now', lambda _client: NOW)


class _Trees:
    """The producer's per-sha trees: which were opened and closed; *refuse* makes opening one fail."""

    def __init__(self, tmp_path: Path, refuse: str = '') -> None:
        self.base, self.refuse = tmp_path / 'trees', refuse
        self.opened: list[str] = []
        self.closed: list[str] = []
        self.logs: list[str] = []

    def open(self, _root: Path, sha: str, _context: str) -> Tree:
        self.opened.append(sha)
        if self.refuse:
            raise TreeFailed(self.refuse)
        return Tree(self.base / sha[:12], self.base / sha[:12] / 'python')

    def close(self, _root: Path, sha: str, _context: str, *, log: str = '') -> str:
        self.closed.append(sha)
        self.logs.append(log)
        return f'tree {sha[:12]}: removed'


@pytest.fixture(autouse=True)
def _nothing_put_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """No open pull request of these planted forges carries the user's label (:mod:`test_dev_forgeyield` has those)."""
    monkeypatch.setattr(forgeyield, 'put_first', lambda *_: ((), ''))
    monkeypatch.setattr(forgeserve, 'land_first', lambda *_a, **_k: [])  # tests/test_dev_forgelandfirst.py


@pytest.fixture(autouse=True)
def _a_checkout(tmp_path: Path) -> None:
    """Serve runs in a checkout: its run journal and outbox live in the main checkout git names."""
    run_git(tmp_path, 'init', '-q')


def _client(_root: Path) -> SimpleNamespace:
    return SimpleNamespace(answered=format_datetime(FORGE_NOW, usegmt=True), whoami=lambda: 'alice')


def _said(report: TickReport, say: Callable[[str], None]) -> TickReport:
    """*report*, each line said as the real tick says it while adding it (forgetick._Said)."""
    for line in report.lines:
        say(line)
    return report


def _serve(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ticked: TickReport,
    procs: dict[str, _Proc] | None = None,
    forge: _Forge | None = None,
    *,
    seat: ClusterAccount | None = None,
    cluster=lambda: None,
    spawned: list[dict] | None = None,
    cards: list | None = None,
    host: str | None = None,
    tidy=lambda _root, _client, **_kw: (),
    trees: _Trees | None = None,
    seen: dict[str, object] | None = None,
    holding: tuple[Holding, ...] = (),
    later: tuple[TickReport, ...] = (),
    ticks: list[dict] | None = None,
    table: dict | None = None,
    retain=lambda _root, **_kw: None,
    observe=None,
    drafts=None,
    prune=lambda _root, _client, **_kw: (),
    close_landed=lambda *_a, **_k: None,
    sweep=lambda *_a, **_k: 0,
    records_prune=lambda _root, _client, **_kw: (),
    starving: tuple = (),
    issue_tidy=lambda _client, _hygiene, **_k: [],
    children: tuple = (),
    present=lambda _root: {},
    clock=lambda: NOW,
    reviewed: list | None = None,
    elected: tuple[bool, str] = (True, 'G'),
    submit=None,
    on_forge: tuple = (),
) -> tuple[forgeserve.ServeReport, list[str], list]:
    """Serve once: the first round's tick answers *ticked*, each later one the next of *later*, then nothing.

    *seen* is what the FIRST tick was given; *ticks* collects what every tick was given; *on_forge* is the host
    cards the forge's hosts issue holds.
    """
    said: list[str] = []
    alarms: list = []
    forge = forge or _Forge()
    seen = seen if seen is not None else {}
    cards = cards if cards is not None else []

    answers = iter((ticked, *later))
    given: list[dict] = ticks if ticks is not None else []

    def tick(*_a: object, **kwargs: object) -> TickReport:
        if not given:
            seen.update(kwargs, cards_before=list(cards))
        given.append(kwargs)
        return _said(next(answers, TickReport((), (), ())), cast('Callable[[str], None]', kwargs['say']))

    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    monkeypatch.setattr(forgerounds, 'tick', tick)
    monkeypatch.setattr(forgeserve, 'origin_url', lambda _root: 'https://f/o/r.git')
    monkeypatch.setattr(forgehosts, 'origin_url', lambda _root: 'https://f/o/r.git')
    monkeypatch.setattr(_forgeproduce_box, 'origin_url', lambda _root: 'https://f/o/r.git')
    monkeypatch.setattr(forgeserve, 'flush', lambda _root, **_k: ['status: tests/windows=failure'])
    forge.route(monkeypatch)
    monkeypatch.setattr(forgehosts, 'publish', lambda _client, card: cards.append(card) or 'updated')
    monkeypatch.setattr(forgeship, 'tidy', tidy)
    trees = trees or _Trees(tmp_path)
    monkeypatch.setattr(forgeproduce, 'open_tree', trees.open)
    monkeypatch.setattr(forgeproduce, 'close_tree', trees.close)

    def spawn(argv: list[str], **kwargs: object) -> _Proc:
        (spawned if spawned is not None else []).append({'argv': argv, **kwargs})
        proc = (procs or {})[argv[argv.index('--') + 2]]  # boxed: after '--', the tree's own interpreter
        record(argv, proc.box)
        if proc.said:  # the producer declares its outage where serve named
            target = next(iter(outage_env(Path(argv[argv.index('--outcome') + 1])).values()))
            Path(target).write_text(proc.said, encoding='utf-8')
        return proc

    monkeypatch.setattr(forgeservesteps, 'observe', observe or (lambda *_a, **_k: []))
    monkeypatch.setattr(forgeservesteps, 'idle_drafts', drafts or (lambda *_a, **_k: []))  # reads open PRs (D53)
    monkeypatch.setattr(forgeservesteps, 'late_reviews', lambda *_a, **_k: [])  # reads open PRs too (backlog)
    monkeypatch.setattr(
        forgeservesteps, 'orphans', lambda *_a, **_k: []
    )  # reads open PRs: tests/test_dev_forgeorphan.py
    monkeypatch.setattr(forgeservesteps, 'ready_when_current', lambda *_a, **_k: [])  # its own tests
    monkeypatch.setattr(forgeservesteps, 'upper_ready', lambda *_a, **_k: [])  # tests/test_dev_forgedraft.py
    monkeypatch.setattr(forgeservesteps, 'integration_tick', lambda *_a, **_k: Ticked((), tuple(children)))
    monkeypatch.setattr(
        forgeservesteps,
        'review_step',
        lambda _root, _built, **kw: (reviewed if reviewed is not None else []).append(kw),
    )
    monkeypatch.setattr(forgeservesteps, 'serve_continue_landed', lambda *_a, **_k: None)  # its own tests
    for name, stub in (
        ('serve_close_landed', close_landed),
        ('serve_prune', prune),
        ('serve_sweep', sweep),
        ('serve_records_prune', records_prune),
        ('observe', lambda *_a, **_k: ()),  # tests/test_dev_branchpolicy.py
    ):
        monkeypatch.setattr(branchpolicy, name, stub)  # the prune duty's steps
    for name, stub in (
        ('security_step', lambda _root, _client, **_kw: None),  # its own tests
        ('trunk_red', lambda *_a: []),  # tests/test_dev_trunkred.py
        ('issue_tidy', issue_tidy),
    ):
        monkeypatch.setattr(forgeservesteps, name, stub)
    monkeypatch.setattr(forgeservesteps, 'labeled_issues', lambda *_a: ())  # requests: test_dev_forgerequest.py
    monkeypatch.setattr(forgeservesteps, 'request_statuses', lambda *_a, **_k: None)  # test_dev_forgerequestreap.py
    monkeypatch.setattr(forgeservesteps, 'forge_queue', lambda *_a, **_k: (list(starving), []))
    monkeypatch.setattr(forgeserve, 'read_cards', lambda _client: on_forge)
    monkeypatch.setattr(forgeaffinity, 'read_named', lambda *_a: None)  # the seat's claims: test_dev_forgeaffinity.py
    monkeypatch.setattr(forgepoller, 'elect', lambda _client, **_kw: elected)
    report = forgeserve.serve(
        tmp_path,
        client=_client,
        machine='G',
        seat=seat,
        cluster=cluster,
        spawn=spawn,
        clock=clock,
        say=said.append,
        alarm=alarms.append,
        renew_s=0.01,
        table=table or {},
        fetch=lambda _root: None,
        host=host,
        supplied=functools.partial(forgerounds.supply_now, capacity=lambda: BOX, read=quiet(BOX)),
        holding=lambda: holding,
        retain=retain,
        present=present,
        submit=submit,
    )
    said.append(f'running={seen.get("running")}')
    return report, said, alarms


class _Slurm:
    """The Slurm side as serve reads it before the tick: a standing, and jobs it may cancel."""

    def __init__(self) -> None:
        self.cancelled: list[str] = []
        self.withdrawn: list[str] = []
        self.started: list[str] = []

    def standing(self) -> forgerunstate.Standing:
        return forgerunstate.Standing(
            Supply('slurm:alice', Resources(cpu=64, mem_gb=128, submits=10)), {}, {'partitions': {'defq': 2880}}
        )

    def cancel(self, run: forgerunstate.Run) -> list[str]:
        self.cancelled += run.job_ids
        return list(run.job_ids)

    def withdraw(self, run: forgerunstate.Run) -> list[str]:
        self.withdrawn += run.job_ids
        return list(self.started)

    def started_tasks(self, _run: forgerunstate.Run) -> forgerunstate.Draining:
        return forgerunstate.Draining(0.0, tuple(forgerunstate.Started(one, 0.0, 3600.0) for one in self.started))

    def strays(self, _held: object) -> list[str]:
        return []

    def stalled(self) -> list[forgerunstate.Stalled]:
        return []

    def tree(self, run: forgerunstate.Run) -> Path:
        return Path('no-tree-yet') / run.sha


def _claimed(*work: Work) -> TickReport:
    return TickReport(work, work, ('tick: one line',))


def test_the_producers_streamed_output_reaches_the_tree_closer(monkeypatch, tmp_path: Path) -> None:
    """The run's log reaches :func:`close_tree`, which keeps it in the serving checkout before removing the tree."""
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    trees = _Trees(tmp_path)
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(1, ('collected 9', '1 failed'))}, trees=trees)
    assert trees.closed == [SHA]
    assert trees.logs == ['collected 9\n1 failed\n']


def test_an_unbound_seats_stale_card_feeds_no_fleet_alarm_and_names_its_door(monkeypatch, tmp_path: Path) -> None:
    """A research seat's card, stale since it stopped serving, is no dark platform or resource: it never serves.

    Live 2026-11-25: "no host supplies femm" on every verification tick, fed by four research seats. PLANTED CONTROL:
    the family grants the same seat a role its roles bind -- the same stale card makes linux and femm dark again.
    """
    run_git(tmp_path, 'remote', 'add', 'origin', 'https://f/o/r.git')
    monkeypatch.setattr(forgehosts, 'machine_layer', seats_family)
    stale = forgehosts.HostCard(
        'ada/rhea', 'alice', 'linux', (NOW - timedelta(days=19)).isoformat(), tools={'femm': {'present': True}}
    )
    _report, said, alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), on_forge=(stale,))
    assert not [one for one in alarms if one.kind in {'fleet', 'fleet-dark'} and not one.cleared], alarms
    assert any('ada/rhea' in line and 'forge hosts retire ada/rhea' in line for line in said), said
    monkeypatch.setattr(forgehosts, 'machine_layer', lambda: seats_family('verification'))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), on_forge=(stale,))
    subjects = {one.subject for one in alarms if one.kind in {'fleet', 'fleet-dark'} and not one.cleared}
    assert 'every linux host is stale: nothing serves linux work' in subjects
    assert 'no host supplies femm: every host providing it is stale' in subjects


def test_a_claimed_local_part_is_produced_inline_and_published(monkeypatch, tmp_path: Path) -> None:
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    report, said, _alarms = _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(1, ('collected 9',))})
    assert [(p.platform, p.returncode) for p in report.produced] == [('windows', 1)], 'a red part is not a failure'
    assert report.published == ('status: tests/windows=failure',)
    assert report.broken == ()
    assert 'tick: one line' in said
    assert f'[windows@{SHA[:8]}] collected 9' in said


def test_the_producer_is_spawned_holding_its_claim_and_nothing_else_is(monkeypatch, tmp_path: Path) -> None:
    """VERDICTS-FROM-THE-FORGE: serve is the one door to a full suite -- its producer carries the part it claimed."""
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    spawned: list[dict] = []
    monkeypatch.delenv(PRODUCING_VAR, raising=False)
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(0)}, spawned=spawned)
    assert [kwargs['env'][PRODUCING_VAR] for kwargs in spawned] == [f'tests/windows@{SHA}']
    assert PRODUCING_VAR not in os.environ, "the claim is the child's, never leaked into serve itself"


def test_the_producer_runs_in_the_box_at_the_demand_it_was_admitted_at(monkeypatch, tmp_path: Path) -> None:
    """Admission and enforcement are one number, held against the ONE capacity reading the producer sized it by.

    Unmeasured (no demand, nothing learned), a box part declares its selection -- here the per-task floor a
    worker, at as many workers as this 3-core box allows -- never the whole box
    (:func:`~lab_commons.compute.learned.selection_gb`).
    """
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    spawned: list[dict] = []
    monkeypatch.setattr(forgeproduce.Capacity, 'read', staticmethod(lambda: BOX))
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(0)}, spawned=spawned)
    (argv,) = [one['argv'] for one in spawned]
    assert argv[1:4] == ['-m', 'lab_commons.box', 'run']
    assert argv[argv.index('--cpu') + 1] == '3'
    assert argv[argv.index('--mem-gb') + 1] == '3'
    assert json.loads(argv[argv.index('--capacity') + 1]) == json.loads(json.dumps(dataclasses.asdict(BOX))), (
        'the child holds this size'
    )
    assert argv[argv.index('--fingerprint') + 1] == SHA
    assert argv[argv.index('--') + 2 :] == ['verify']
    admitted = dataclasses.replace(local, demand={'cpu': 2.0, 'mem_gb': 5.5})
    spawned.clear()
    _serve(monkeypatch, tmp_path, _claimed(admitted), {'verify': _Proc(0)}, spawned=spawned)
    (argv,) = [one['argv'] for one in spawned]
    assert (argv[argv.index('--cpu') + 1], argv[argv.index('--mem-gb') + 1]) == ('2', '5.5'), 'what it was admitted at'


def test_a_producer_refusing_its_argv_is_a_broken_contract_not_a_skip(monkeypatch, tmp_path: Path) -> None:
    """PLANTED: a renamed flag makes argparse exit 2; that must surface as a failure with the argv shown."""
    stale = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify', '--install', 'x'))
    report, _said, _alarms = _serve(monkeypatch, tmp_path, _claimed(stale), {'verify': _Proc(ProducerExit.USAGE)})
    assert len(report.broken) == 1
    assert 'verify --install x' in report.broken[0]


def test_the_cli_exits_two_on_a_broken_contract(monkeypatch, tmp_path: Path, capsys) -> None:
    broken = forgeserve.ServeReport((), (), (), (), ('windows aaaa: the producer refused its argv: verify --x',))
    monkeypatch.setattr(forgeserve, 'serve', lambda *_a, **_k: broken)
    assert forgeserve.main([], cwd=tmp_path, seat_of=lambda: None) == ProducerExit.USAGE
    assert 'CONTRACT BROKEN' in capsys.readouterr().err
    with pytest.raises(SystemExit):
        forgeserve.main(['--nonsense'], cwd=tmp_path)


def test_any_host_prompts_the_integrator_and_n_hosts_page_once(monkeypatch, tmp_path: Path) -> None:
    """No owner: every host derives the queue and alarms each row on its card, re-derived every tick.

    User ruling 2026-11-14: a routine notice is never an issue. PLANTED CONTROLS: a changed row is alarmed
    changed; a row no longer derived is alarmed no more -- the card leaves it by itself.
    """
    prompt = Alarm(INTEGRATION, 'o/r', 'feat/a is READY', 'merge it', about='merge feat/a@abc')
    rows = [prompt]

    def observe(_root: Path, _repo: str, *, statuses: object) -> list[Alarm]:
        assert callable(statuses)
        return list(rows)

    assert prompt in _serve(monkeypatch, tmp_path, TickReport((), (), ()), observe=observe)[2]
    assert prompt in _serve(monkeypatch, tmp_path, TickReport((), (), ()), observe=observe)[2]
    rows[:] = [dataclasses.replace(prompt, body='merge it now')]
    assert _serve(monkeypatch, tmp_path, TickReport((), (), ()), observe=observe)[2] == rows
    rows[:] = []
    assert _serve(monkeypatch, tmp_path, TickReport((), (), ()), observe=observe)[2] == []


def test_every_host_runs_the_review_step_poller_or_not(monkeypatch, tmp_path: Path) -> None:
    """Where the review runs follows what it needs (the command), never the poller lease (2026-10-26).

    The step itself decides whether this host can run the command. PLANTED CONTROL: a tick whose integration
    queue cannot be derived still reviews -- the review does not ride on the integrator's derivation.
    """
    (tmp_path / 'pyproject.toml').write_text(_DECLARED, encoding='utf-8')
    reviewed: list = []
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), reviewed=reviewed)
    ((given,),) = [tuple(one['policy'] for one in reviewed)]
    assert given.integration == 'integrate/main'
    assert reviewed[0]['host'] == 'G'

    def unreachable(*_a: object, **_k: object) -> list[Alarm]:
        msg = 'the forge is down'
        raise OSError(msg)

    reviewed.clear()
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), observe=unreachable, reviewed=reviewed)
    assert len(reviewed) == 1


def test_every_tick_reports_behind_and_conflicts_and_alarms_past_the_bound(monkeypatch, tmp_path: Path) -> None:
    """D12: the behind/conflict report runs each tick; a child past ``behind_max`` or conflicting is an alarm.

    PLANTED CONTROL: a child at the bound and clean raises nothing; the same set with a conflicting and a
    far-behind child raises exactly those two, beside the integrator's prompts.
    """
    (tmp_path / 'pyproject.toml').write_text(_DECLARED, encoding='utf-8')
    calm = (Child('lane/ok', 'a' * 40, None), Feedback('t', 'pending', 's', behind=20))
    assert _serve(monkeypatch, tmp_path, TickReport((), (), ()), children=(calm,))[2] == []
    far = (Child('lane/far', 'b' * 40, None), Feedback('t', 'pending', 's', behind=21))
    torn = (Child('lane/torn', 'c' * 40, None), Feedback('t', 'failure', 's', conflicts=('x.py',)))
    raised = _serve(monkeypatch, tmp_path, TickReport((), (), ()), children=(calm, far, torn))[2]
    subjects = {one.subject: one.body for one in raised}
    assert sorted(subjects) == [
        'lane/far needs a sync with integrate/main',
        'lane/torn needs a sync with integrate/main',
    ]
    assert {one.kind for one in raised} == {INTEGRATION}
    assert 'forge sync' in subjects['lane/far needs a sync with integrate/main']


def test_a_live_local_producer_renews_its_claim_on_the_forges_clock(monkeypatch, tmp_path: Path) -> None:
    forge = _Forge()
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(0, beats=2)}, forge)
    renewed = [d for c, s, d in forge.posts if c == 'tests/windows' and s == 'pending']
    assert len(renewed) == 2
    assert Claim.parse(renewed[0]) == dataclasses.replace(ME, until=FORGE_NOW + forgeserve.DEFAULT_LEASE)


def test_the_serving_card_is_published_naming_its_phase_before_the_first_tick(monkeypatch, tmp_path: Path) -> None:
    """Ada 2026-12-03: a serve ran its 40-min wall inside its tick and no card said it was serving.

    PLANTED CONTROL: the card published after the tick carries no phase -- the tick finished.
    """
    seen: dict[str, object] = {}
    cards: list = []
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seen=seen, cards=cards)
    (opening,) = cast('list', seen['cards_before'])
    assert opening.held['phase'] == 'claiming and producing'
    assert opening.held['pid'] == os.getpid()
    assert not opening.stale(datetime.fromisoformat(opening.held['seen'])), 'the serving card reads live'
    assert not cards[-1].held, 'the card after the tick names no phase'


def test_the_ticks_lines_reach_the_log_through_the_say_it_is_given(monkeypatch, tmp_path: Path) -> None:
    """The tick says each line itself, as it adds it; serve forwards its own *say* and repeats none."""
    _report, said, _alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ('waiting x: not admitted',)))
    assert said.count('waiting x: not admitted') == 1


def test_a_producing_host_keeps_publishing_its_card_while_the_producer_runs(monkeypatch, tmp_path: Path) -> None:
    """A part runs for hours inline; the card must tick at the tick period, holding the part, so STALE means down."""
    forge, cards = _Forge(), []
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(0, beats=3)}, forge, cards=cards)
    during = cards[2:-1]  # the serving card, then the round's; the last is the one published after the tick
    assert len(during) == 3, 'one card per heartbeat while producing'
    assert all(card.holds[0].startswith(f'{SHA[:12]} windows producing') for card in during)
    assert len([d for c, s, d in forge.posts if s == 'pending']) == 3, 'every beat inside the renew interval renews'


def test_a_beat_shorter_than_the_renewal_renews_only_when_the_renewal_is_due(monkeypatch, tmp_path: Path) -> None:
    """The card beats at the tick period; the claim is still renewed on its own, longer, cadence."""
    forge, beats = _Forge(), []
    item = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    forge.route(monkeypatch)
    monkeypatch.setattr(forgeproduce, 'open_tree', _Trees(tmp_path).open)
    monkeypatch.setattr(forgeproduce, 'close_tree', _Trees(tmp_path).close)
    monkeypatch.setattr(_forgeproduce_box, 'origin_url', lambda _root: 'https://f/o/r.git')
    waits: list[float | None] = []
    proc = _Proc(0, beats=6)
    inner = proc.wait
    monkeypatch.setattr(proc, 'wait', lambda timeout=None: waits.append(timeout) or inner(timeout))
    forgeproduce.produce(
        tmp_path, item, client=_client, spawn=lambda *_a, **_k: proc, clock=lambda: NOW, say=lambda _l: None,
        lease=timedelta(hours=6), renew_s=30.0, beat_s=10.0, beat=beats.append, fetch=lambda _root: None,
    )  # fmt: skip
    assert waits[0] == 10.0, 'the loop wakes at the beat, not the lease third'
    assert len(beats) == 6
    assert len([d for c, s, d in forge.posts if s == 'pending']) == 2, 'renewed on beats 3 and 6 only'


def test_a_crashed_producer_releases_its_claim(monkeypatch, tmp_path: Path) -> None:
    """PLANTED: the producer dies without posting; its pending claim must not be left to age out."""
    forge = _Forge()
    forge.post(None, SHA, context='tests/windows', state='pending', description=ME.description())
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(-9)}, forge)
    assert forge.posts[-1] == ('tests/windows', 'error', 'released: producer crashed (exit -9) class=environment')


def test_a_local_part_is_judged_in_its_own_tree_at_the_claimed_sha(monkeypatch, tmp_path: Path) -> None:
    """PLANTED (live 2026-10-12, 4e394b6): the serving checkout sat at e9bc0d4 and verify judged THAT.

    The producer runs the declared argv with the interpreter of a tree AT the claimed sha, in that tree,
    and removes the tree afterwards -- the serving checkout (``tmp_path``) is never the cwd.
    """
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify', '--full'))
    trees, spawned = _Trees(tmp_path), []
    report, said, _alarms = _serve(
        monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(0)}, spawned=spawned, trees=trees
    )
    tree = tmp_path / 'trees' / SHA[:12]
    assert [(k['argv'][k['argv'].index('--') + 1 :], k['cwd']) for k in spawned] == [
        ([str(tree / 'python'), 'verify', '--full'], tree)
    ]
    assert (trees.opened, trees.closed) == ([SHA], [SHA])
    assert report.produced[0].argv == (str(tree / 'python'), 'verify', '--full')
    assert f'[windows@{SHA[:8]}] tree {SHA[:12]}: removed' in said


def test_a_tree_that_cannot_be_built_spawns_nothing_and_names_the_step(monkeypatch, tmp_path: Path) -> None:
    forge = _Forge()
    forge.post(None, SHA, context='tests/windows', state='pending', description=ME.description())
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    trees, spawned = _Trees(tmp_path, refuse='dep --bootstrap exited 1: no lock'), []
    report, _said, _alarms = _serve(
        monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(0)}, forge, spawned=spawned, trees=trees
    )
    assert spawned == []
    assert report.produced[0].returncode == ProducerExit.INCONCLUSIVE
    assert forge.posts[-1] == (
        'tests/windows',
        'error',
        f'released: no tree at {SHA[:12]} -- dep --bootstrap exited 1: no lock class=environment',
    )
    assert trees.closed == [SHA], 'a half-built tree is removed too'


def test_a_tree_the_box_did_not_admit_is_released_retryable_never_an_error_verdict(monkeypatch, tmp_path: Path) -> None:
    """PLANTED (live 2026-10-17, 1d698d494d31): a full box queue refused the bootstrap; serve posted it as error."""
    forge = _Forge()
    forge.post(None, SHA, context='tests/windows', state='pending', description=ME.description())
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    refusal = (
        'dep --bootstrap exited 1: REFUSED: dep:x: not admitted -- no room within the queue limit -- '
        "queued behind 'verify:p8', which came first (strict FIFO)"
    )
    trees, spawned = _Trees(tmp_path, refuse=refusal), []
    report, _said, _alarms = _serve(
        monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(0)}, forge, spawned=spawned, trees=trees
    )
    assert spawned == []
    assert report.produced[0].returncode == ProducerExit.UNREACHABLE
    context, _state, description = forge.posts[-1]
    assert context == 'tests/windows'
    assert description.startswith(RETRYABLE), 'the next tick claims it again (forgeclaim.assess: OPEN)'
    assert owner_of('error', description) is Owner.SCHEDULING, 'not the author red: the box had no room'
    assert trees.closed == [SHA]


def test_a_producer_that_posted_its_part_is_left_alone(monkeypatch, tmp_path: Path) -> None:
    forge = _Forge()
    forge.post(None, SHA, context='tests/windows', state='failure', description='FAIL')
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(1)}, forge)
    assert forge.posts == [('tests/windows', 'failure', 'FAIL')]


def test_inconclusive_and_unreachable_producers_are_released_never_red(monkeypatch, tmp_path: Path) -> None:
    """PLANTED (live 2026-10-11): a runner over its wall said INCONCLUSIVE; serve said "refused its argv"."""
    for proc, reason in (
        (_Proc(ProducerExit.INCONCLUSIVE), 'released: inconclusive (exit 3) -- no part'),
        (_Proc(ProducerExit.UNREACHABLE, said='unreachable: npm is missing'), RETRYABLE),
        (_Proc(ProducerExit.UNREACHABLE), 'released: producer exited 4 without declaring an outage'),
        (_Proc(1, box=Refused('cpu: wants 4 of 3')), RETRYABLE),  # the box had no room in time: open, never red
        (_Proc(1, box=ended(-9, 'memory')), 'released: the box killed it past its declared memory'),
        (_Proc(1, box=None), 'released: the box crashed'),
    ):
        forge = _Forge()
        forge.post(None, SHA, context='tests/windows', state='pending', description=ME.description())
        local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
        report, _said, _alarms = _serve(monkeypatch, tmp_path, _claimed(local), {'verify': proc}, forge)
        assert report.broken == ()
        assert forge.posts[-1][1] == 'error'
        assert forge.posts[-1][2].startswith(reason)


def _inconclusive(monkeypatch, tmp_path: Path, made: tuple[Path, ...]) -> str:
    """The description an inconclusive local run of ``tests/windows`` is released with, its tree having *made* files."""
    monkeypatch.setattr(forgeproduce, 'record_files', lambda _r, _s, _c: made)
    forge = _Forge()
    forge.post(None, SHA, context='tests/windows', state='pending', description=ME.description())
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(ProducerExit.INCONCLUSIVE)}, forge)
    assert forge.posts[-1][1] == 'error'
    said = forge.posts[-1][2]
    assert said.startswith(release_reason(ProducerExit.INCONCLUSIVE, outage=None).removesuffix(' class=environment'))
    assert owner_of('error', said) is Owner.ENVIRONMENT
    return said


def test_an_inconclusive_part_that_wrote_no_record_says_so(monkeypatch, tmp_path: Path) -> None:
    """W1.4 (live on Ada): a part ending ``inconclusive (exit 3) -- no part`` gave its author nothing to act on.

    Live 2026-12-17: a tree that DECLARED its record directory but wrote nothing there read as written -- the bare
    reason. PLANTED CONTROL: a written record names its cause instead (the test below).
    """
    assert 'the run wrote no record' in _inconclusive(monkeypatch, tmp_path, ())


def test_an_inconclusive_part_names_the_cause_its_record_states(monkeypatch, tmp_path: Path) -> None:
    """Live 2026-12-17: every consumer ``tests/base`` read the bare reason though its record held why."""
    cells = {
        'tests/test_a.py::test_a': {'status': 'ok', 'evidence': 'observed'},
        'tests/test_b.py::test_b': {
            'status': 'timeout',
            'evidence': 'observed',
            'reason': {'kind': 'timeout', 'text': 'timed out after 300 s'},
        },
    }
    plain = {'sha': SHA, 'platform': 'windows', 'scope': 'full', 'req': 'r1', 'cells': cells, 'handed': {}}
    made = write_record(plain, tmp_path / 'parts')
    said = _inconclusive(monkeypatch, tmp_path, (tmp_path / 'notes.txt', made))
    cause = ': 1 of 2 test(s) gave no answer -- timed out after 300 s (tests/test_b.py::test_b)'
    assert said == release_reason(ProducerExit.INCONCLUSIVE, outage=None, detail=cause)
    assert 'the run wrote no record' not in said


@pytest.mark.parametrize('code', [69, 137])
def test_a_producer_exiting_a_former_box_sentinel_on_its_own_is_judged_by_its_code(
    monkeypatch, tmp_path: Path, code: int
) -> None:
    """PLANTED (SR-20261015-002): a producer exiting 69 was re-claimed every tick, read as "the box refused it".

    The box recorded the producer's OWN exit, so its code is judged as any other: a crash, never retryable.
    """
    forge = _Forge()
    forge.post(None, SHA, context='tests/windows', state='pending', description=ME.description())
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': _Proc(code)}, forge)
    assert forge.posts[-1][1:] == ('error', release_reason(code, outage=None))
    assert not forge.posts[-1][2].startswith(RETRYABLE)


def test_a_claimed_cluster_part_starts_a_run_and_is_advanced_never_spawned(monkeypatch, tmp_path: Path) -> None:
    cluster_claim = dataclasses.replace(ME, hpc='ada/alice')
    part = ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'parts')
    work = Work('integrate/main', SHA, 'base', 'mine', cluster_claim, cluster=part)
    advanced: list[tuple[str, str]] = []

    def advance(_root: Path, run: forgerunstate.Run, **kwargs: object) -> forgerunstate.Run:
        me = kwargs['me']
        assert isinstance(me, Claim)
        advanced.append((run.phase, me.hpc))
        return run

    monkeypatch.setattr(forgerun, 'advance', advance)
    report, said, _alarms = _serve(monkeypatch, tmp_path, _claimed(work), seat=SEAT, cluster=_Slurm)
    assert report.produced == (), 'a cluster part is never a blocking process'
    assert advanced == [(forgerunstate.CLAIMED_PHASE, 'ada/alice')]
    assert report.in_flight == (SHA,)
    assert 'running=()' in said
    report, said, _alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm)
    (line,) = [one for one in said if one.startswith('running=')][-1:]
    assert line == "running=(Demand({'cpu': 1.0, 'mem_gb': 1.0, 'files': 50000.0, 'submits': 1.0}),)", (
        'the next tick reads the run back from disk as running demand'
    )
    assert len(advanced) == 2


def test_a_submitted_cluster_run_is_not_running_demand_again_its_tasks_are_in_the_standing(
    monkeypatch, tmp_path: Path
) -> None:
    cluster_claim = dataclasses.replace(ME, hpc='ada/alice')
    part = ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'parts')
    work = Work('integrate/main', SHA, 'base', 'mine', cluster_claim, cluster=part)

    def advance(_root: Path, run: forgerunstate.Run, **_kwargs: object) -> forgerunstate.Run:
        moved = dataclasses.replace(run, phase=forgerunstate.SUBMITTED, job_ids=('100',))
        forgerunstate.save(moved)
        return moved

    monkeypatch.setattr(forgerun, 'advance', advance)
    _serve(monkeypatch, tmp_path, _claimed(work), seat=SEAT, cluster=_Slurm)
    _report, said, _alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm)
    (line,) = [one for one in said if one.startswith('running=')][-1:]
    assert line == 'running=()', (
        "a submitted run's pending and running tasks are already held in the account's standing: counting its "
        'demand again starved the integration head on Ada (2026-10-23, 0 free while PR runs were in flight)'
    )


def test_a_run_with_no_cluster_to_advance_on_alarms_and_waits(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    part = ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'parts')
    forgerun.start(Work('integrate/main', SHA, 'base', 'mine', ME, cluster=part), ME)

    def no_grant() -> None:
        msg = 'no [[hpc.grant]] has user = "alice"'
        raise ValueError(msg)

    report, _said, alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=no_grant)
    assert [a.kind for a in alarms] == [RUN]
    assert report.in_flight == (SHA,)
    assert len(forgerunstate.live('https://f/o/r.git')) == 1, 'the run is kept for the next tick'


def test_the_alarms_a_tick_raises_ride_on_its_host_card(monkeypatch, tmp_path: Path) -> None:
    """A stuck run is read from the forge, not from a cron log. PLANTED CONTROL: a calm tick's card is clean."""
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    cards: list = []
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, cards=cards, host='base')
    assert cards[-1].alarms == ()
    part = ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'parts')
    forgerun.start(Work('integrate/main', SHA, 'base', 'mine', ME, cluster=part), ME)

    def no_grant() -> None:
        msg = 'no [[hpc.grant]] has user = "alice"'
        raise ValueError(msg)

    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=no_grant, cards=cards, host='base')
    (raised,) = cards[-1].alarms
    assert raised['kind'] == RUN
    assert raised['subject'] == f'the cluster run of {SHA[:12]} cannot advance'
    assert 'no [[hpc.grant]]' in raised['body']


def test_an_account_idle_with_work_pending_alarms(monkeypatch, tmp_path: Path) -> None:
    """PLANTED CONTROL: the same pending request, claimed, raises nothing."""
    pending = Work('integrate/main', SHA, 'windows', OPEN)
    why = 'tests/windows: not claimed -- its declared outputs could exceed threshold'
    idle = TickReport((pending,), (), ('tick',), (why,), pending=(pending,))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, idle)
    assert [a.kind for a in alarms] == [IDLE]
    assert 'not claimed' in alarms[0].body
    claimed = dataclasses.replace(pending, state='mine', holder=ME, argv=('verify',))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, _claimed(claimed), {'verify': _Proc(0)})
    assert alarms == []


def test_an_idle_alarm_names_the_account_not_the_login_node(monkeypatch, tmp_path: Path) -> None:
    """Accounts share a cluster's login nodes, so only the seat tells two idle hosts apart."""
    pending = Work('integrate/main', SHA, 'base', OPEN)
    idle = TickReport((pending,), (), ('tick',), (), pending=(pending,))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, idle, seat=SEAT, cluster=_Slurm, host='base')
    (raised,) = [a for a in alarms if a.kind == IDLE]
    assert raised.subject == f'{SEAT} is idle with work pending'


def test_an_idle_alarm_names_what_blocks_each_pending_part(monkeypatch, tmp_path: Path) -> None:
    """An idle account says WHY per part: its queue row's block, never a bare 'nothing was claimed'.

    PLANTED CONTROL: a pending part with no queue row still reads 'nothing was claimed'.
    """
    pending = Work('integrate/main', SHA, 'base', OPEN)
    block = 'not admitted: lacking mem_gb (161.286 asked, 25.4863 free)'
    row = Ranked(Candidate('o/r', 'integrate/main', SHA, 'base', 'part', NOW, FULL), 60.0, 4.0, 15.0, 1.0, block)
    idle = TickReport((pending,), (), ('tick',), (), queue=(row,), pending=(pending,))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, idle)
    (raised,) = [a for a in alarms if a.kind == IDLE]
    assert f'integrate/main {SHA[:12]} base -- {block}' in raised.body
    assert 'nothing was claimed' not in raised.body
    bare = TickReport((pending,), (), ('tick',), (), pending=(pending,))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, bare)
    (raised,) = [a for a in alarms if a.kind == IDLE]
    assert raised.body.endswith('nothing was claimed')


def test_work_this_host_cannot_serve_never_makes_it_idle(monkeypatch, tmp_path: Path) -> None:
    """Another platform's open part is in every host's work; only the tick's servable *pending* alarms idle."""
    elsewhere = Work('integrate/main', SHA, 'linux', OPEN)
    _report, _said, alarms = _serve(monkeypatch, tmp_path, TickReport((elsewhere,), (), ('tick',)))
    assert alarms == []


def test_a_refused_credential_alarms_and_still_fails(monkeypatch, tmp_path: Path) -> None:
    refused = Report(('GET', '/api/v1/user'), (Attempt(1, 401, 'unauthorized', Diagnosis.FORGE_REFUSED),), 3)

    def tick(*_a: object, **_k: object) -> TickReport:
        raise ForgeCallFailed(refused)

    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))  # never this box's own machine file
    monkeypatch.setattr(forgerounds, 'tick', tick)
    monkeypatch.setattr(forgeserve, 'origin_url', lambda _root: 'https://f/o/r.git')
    monkeypatch.setattr(forgeserve, 'read_cards', lambda _client: ())
    alarms: list = []
    with pytest.raises(ForgeCallFailed):
        forgeserve.serve(
            tmp_path, client=_client, machine='G', seat=None, cluster=lambda: None, alarm=alarms.append,
            table={}, supplied=functools.partial(forgerounds.supply_now, capacity=lambda: BOX, read=quiet(BOX)),
            holding=tuple, retain=lambda _root, **_kw: None,
        )  # fmt: skip
    assert [a.kind for a in alarms] == [AUTH]


def _waiting(kind: str, waited_h: float, blocked: str) -> Ranked:
    one = Candidate('o/r', 'feat/x', SHA, 'windows', kind, NOW - timedelta(hours=waited_h), FULL)
    return Ranked(one, 60.0, 4.0, 15.0, waited_h, blocked)


def test_any_host_raises_starved_for_a_part_no_host_admits_and_n_hosts_page_once(monkeypatch, tmp_path: Path) -> None:
    """Every host reads the queue ACROSS hosts; every candidate past its bound is starved, blocked or not (D558).

    PLANTED CONTROLS: a blocked wait under the bound and one held behind its own ref's run in flight raise nothing
    (b9d4f5fa9: a host-local block such as a busy tree no longer exempts a candidate), and a second host reading the
    same queue raises the same alarm on its own card.
    """
    nobody = 'no host admits it -- G lacking cpu; ada/alice lacking mem_gb'
    queue = [
        _waiting('pr', 13, nobody),
        _waiting('pr', 11, nobody),
        _waiting('pr', 14, 'waiting behind its ref run in flight'),
    ]

    _report, _said, alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ('tick',)), starving=tuple(queue))
    (alarm,) = alarms
    assert (alarm.kind, alarm.about) == (STARVED, f'feat/x@{SHA[:12]}:windows')
    assert 'waited 13.0 h, past its 12 h bound' in alarm.body
    assert nobody in alarm.body, 'the starved alarm names every host and what it lacks'
    again = _serve(monkeypatch, tmp_path, TickReport((), (), ('tick',)), host='other', starving=tuple(queue))
    assert [one.subject for one in again[2]] == [alarm.subject]


def test_every_tick_publishes_the_host_card(monkeypatch, tmp_path: Path) -> None:
    """Who it is, what it serves, its supply and facts, and why each candidate waits."""
    cards: list = []
    ticked = TickReport((), (), ('tick',), (), (_waiting('pr', 1, 'not admitted: lacking cpu'),))
    _serve(monkeypatch, tmp_path, ticked, seat=SEAT, cluster=_Slurm, cards=cards, host='base')
    *_, card = cards  # the serving card, one per round, then the closing one: the last carries the tick
    assert (card.host, card.login, card.platform) == ('ada/alice', 'alice', 'base')
    assert card.supply == {'cpu': 64.0, 'mem_gb': 128.0, 'submits': 10.0}
    assert card.facts == {'partitions': {'defq': 2880}}
    assert card.ticked == FORGE_NOW.isoformat(), "the forge's clock, never the host's"
    assert card.waiting == {f'feat/x@{SHA[:12]}:windows': 'not admitted: lacking cpu'}


def test_the_card_carries_the_probed_tools_never_the_declarations(monkeypatch, tmp_path: Path) -> None:
    """D21: the tick re-probes its tools first, and its card shows each verdict with its evidence."""
    cards: list = []
    found = Presence('femm', present=False, evidence=(Evidence('find', 'not found', NOW.isoformat()),))
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), cards=cards, present=lambda _root: {'femm': found})
    *_, card = cards  # the serving card, one per round, then the closing one: the last carries the tick
    assert card.tools == {'femm': found.row()}
    assert card.tools_present() == frozenset(), 'absent as probed, whatever a machine file declares'


def test_a_part_whose_infrastructure_did_not_answer_demotes_its_tools(monkeypatch) -> None:
    """D21 (4): a declared outage on a femm part demotes femm; a red part (exit 1) is the code's, never the tool's."""
    demoted: list = []
    monkeypatch.setattr(forgeservesteps, 'demote', lambda tools, why: demoted.append((tools, why)))
    monkeypatch.setattr(forgeservesteps, 'needs_of_row', lambda _platform: frozenset({'femm', 'windows'}))
    red = Produced('r', 'a' * 40, 'femm', (), 1)
    forgeservesteps.demote_unreachable([red])
    assert demoted == [], 'PLANTED CONTROL: a failed test is not a failed tool'
    forgeservesteps.demote_unreachable([dataclasses.replace(red, returncode=ProducerExit.UNREACHABLE)])
    assert demoted == [], 'PLANTED CONTROL: exit 4 the producer never declared an outage is not a failed tool'
    forgeservesteps.demote_unreachable([dataclasses.replace(red, returncode=ProducerExit.UNREACHABLE, outage=True)])
    assert [tools for tools, _ in demoted] == [['femm']]


def test_a_box_admits_against_its_capacity_less_every_box_ledger_claim(monkeypatch, tmp_path: Path) -> None:
    """The box ledger is the ONE source: an interactive verify and a producer are claims on it alike.

    PLANTED CONTROL: no claim on the ledger, the whole capacity is admitted against.
    """
    seen: dict[str, object] = {}
    (tmp_path / 'home').mkdir()  # the machine _serve names: this test takes a real hold, on the test box's floor
    (tmp_path / 'home' / 'config.toml').write_text(TEST_MACHINE, encoding='utf-8')
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seen=seen)
    supply = seen['supply']
    assert isinstance(supply, Supply)
    assert (supply.scope, supply.resources['cpu'], supply.resources['mem_gb']) == ('G', 3.0, 24.0)
    verify = Holding('verify:r', 1, cpu=2, mem_bytes=4 * GB, seats={}, deadline=0.0)
    cards: list = []
    with hold({'cpu': 2, 'mem_gb': 4}, 60, 'verify:r', 1, key='verify', capacity=BOX, read=quiet(BOX)):
        _serve(monkeypatch, tmp_path, TickReport((), (), ()), seen=seen, holding=(verify,), cards=cards)
    assert (seen['supply'].resources['cpu'], seen['supply'].resources['mem_gb']) == (1.0, 20.0)
    assert seen['running'] == (), 'a ledger claim is in the supply already, never counted twice'
    assert cards[-1].running == ('verify:r (pid 1)',)


class _Until(_Proc):
    """A producer that lives, beating, until *event* is set."""

    def __init__(self, event: threading.Event, code: int = 0, pid: int | None = None) -> None:
        super().__init__(code, pid=pid)
        self.event = event

    def wait(self, timeout: float | None = None) -> int:
        if self.event.wait(timeout=timeout):
            return self.code
        cmd = 'fake'
        raise subprocess.TimeoutExpired(cmd, timeout or 0)


class _Sets(_Proc):
    """A producer that beats *beats* times (a little apart), then sets *event* and exits."""

    def __init__(self, event: threading.Event, code: int = 0, beats: int = 0, pid: int | None = None) -> None:
        super().__init__(code, beats=beats, pid=pid)
        self.event = event

    def wait(self, timeout: float | None = None) -> int:
        if self.beats:
            self.event.wait(timeout=0.02)
        code = super().wait(timeout)
        self.event.set()
        return code


#: A tick period short enough that a second round comes while a producer runs.
QUICK = {'tick': '0.06 s'}


def test_two_admitted_local_parts_are_produced_at_once(monkeypatch, tmp_path: Path) -> None:
    """Each part runs in its own thread with its own claim: the first producer waits until the second started.

    Sequential production would deadlock the first on that wait (bounded: it then fails the assertion).
    """
    other = 'b' * 40
    first = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('first',))
    second = Work('feat/a', other, 'windows', 'mine', ME, argv=('second',))
    started = threading.Event()

    class _Waits(_Proc):
        def wait(self, timeout: float | None = None) -> int:
            assert started.wait(timeout=10), 'the second producer never started while the first ran'
            return super().wait(timeout)

    class _Starts(_Proc):
        def wait(self, timeout: float | None = None) -> int:
            started.set()
            return super().wait(timeout)

    procs = {'first': _Waits(0), 'second': _Starts(1)}
    spawned: list[dict] = []
    trees = _Trees(tmp_path)
    report, _said, _alarms = _serve(monkeypatch, tmp_path, _claimed(first, second), procs, spawned=spawned, trees=trees)
    assert [(p.sha, p.returncode) for p in report.produced] == [(SHA, 0), (other, 1)], 'reported in claim order'
    assert sorted(trees.closed) == sorted([SHA, other]), 'each part in its own tree'


def _moved_on(tmp_path: Path) -> str:
    """*tmp_path* as a checkout whose origin integrate/main moved past :data:`SHA`; the new tip."""
    run_git(tmp_path, 'init', '-q')
    run_git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x')
    tip = git_out(tmp_path, 'rev-parse', 'HEAD')
    run_git(tmp_path, 'update-ref', 'refs/remotes/origin/integrate/main', tip)
    return tip


def test_a_cluster_run_whose_ref_moved_on_is_kept_and_advanced(monkeypatch, tmp_path: Path) -> None:
    """A PART UNDER TEST IS NOT SUPERSEDED (design item 9): a push to B never cancels A's cluster run."""
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    forge = _Forge()
    monkeypatch.setattr(forgerunpost, 'status_post', forge.post)
    monkeypatch.setattr(forgerun, 'advance', lambda _root, run, **_k: run)
    run = forgerunstate.Run('https://f/o/r.git', SHA, 'integrate/main', 'tests', str(tmp_path), ME.description(),
                       phase=forgerunstate.SUBMITTED, job_ids=('77',))  # fmt: skip
    forgerunstate.save(run)
    kept, _said, _alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm)
    assert kept.in_flight == (SHA,)
    tip = _moved_on(tmp_path)
    slurm = _Slurm()
    report, said, _alarms = _serve(
        monkeypatch, tmp_path, TickReport((), (), ()), forge, seat=SEAT, cluster=lambda: slurm
    )
    assert report.in_flight == (SHA,), f'A runs on after the ref moved to {tip[:12]}'
    assert slurm.cancelled == []
    assert not [post for post in forge.posts if 'superseded' in post[2]]
    assert [one.sha for one in forgerunstate.live('https://f/o/r.git')] == [SHA]
    assert not any('superseded' in line for line in said)


def test_a_local_producer_whose_ref_moved_on_runs_to_its_end(monkeypatch, tmp_path: Path) -> None:
    """A PART UNDER TEST IS NOT SUPERSEDED (design item 9): every heartbeat after the push only renews."""
    _moved_on(tmp_path)
    forge = _Forge()
    item = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    proc = _Proc(0, beats=5)
    report, _said, _alarms = _serve(monkeypatch, tmp_path, _claimed(item), {'verify': proc}, forge)
    assert report.produced[0].returncode == 0
    assert proc.beats == 0
    renewed = [d for c, s, d in forge.posts if c == 'tests/windows' and s == 'pending']
    assert len(renewed) == 5, 'renewed at every heartbeat, never stopped'
    assert not [post for post in forge.posts if 'superseded' in post[2]]


def test_only_a_cluster_host_cleans_the_artifact_stores_and_a_failed_cleanup_alarms(
    monkeypatch, tmp_path: Path
) -> None:
    """PLANTED CONTROL: the same serve off a cluster (no seat) never cleans -- a workstation only reads."""

    def due(_root: Path, **_kw: object) -> bool:  # its period is test_dev_forgeserve_tidy's
        return True

    monkeypatch.setattr(_forgeserve_tidy, 'tidy_due', due)
    cleaned: list[tuple[Path, str]] = []

    def tidy(root: Path, _client: object, *, account: str, say: object, spent: object) -> tuple[str, ...]:
        del say, spent
        cleaned.append((root, account))
        return ()

    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=None, tidy=tidy)
    assert cleaned == []
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, tidy=tidy)
    assert cleaned == [(tmp_path, SEAT.account)], "it cleans its own account's runs only"

    def broken(_root: Path, _client: object, **_kw: object) -> tuple[str, ...]:
        msg = 'rclone lsjson exited 1'
        raise OSError(msg)

    _report, _said, alarms = _serve(
        monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, tidy=broken
    )
    assert [a.kind for a in alarms] == [RUN]


def test_the_poller_runs_the_branch_prune(monkeypatch, tmp_path: Path) -> None:
    """The prune is the repo's: the host holding the poller lease runs it (a raced delete is still a no-op)."""
    offered: list[Path] = []

    def prune(root: Path, _client: object, **kwargs: object) -> tuple[()]:
        assert 'host' not in kwargs
        offered.append(root)
        return ()

    _serve(monkeypatch, tmp_path, TickReport((), (), ()), prune=prune)
    assert offered == [tmp_path]


def test_every_tick_closes_landed_prs_before_the_prune_and_a_failure_only_alarms(monkeypatch, tmp_path: Path) -> None:
    """A landed PR is closed before its branch is pruned; a failed close alarms and the tick still prunes."""
    order: list[str] = []

    def failing(*_a: object, **_k: object) -> int:
        order.append('close')
        raise ConnectionError(errno.ECONNREFUSED, UNREACHABLE)

    monkeypatch.setattr(prlanded, 'close_landed', failing)
    forge_client = SimpleNamespace(forge=SimpleNamespace(repo='o/r'))

    def close(root: Path, _client: object, **kwargs: object) -> None:
        prlanded.serve_close_landed(root, forge_client, **kwargs)

    _report, _said, alarms = _serve(
        monkeypatch,
        tmp_path,
        TickReport((), (), ()),
        close_landed=close,
        prune=lambda _root, _c, **_k: order.append('prune') or (),
    )
    assert order == ['close', 'prune']
    (raised,) = alarms
    assert (raised.kind, raised.repo) == (PRUNED, 'o/r')
    assert UNREACHABLE in raised.body


def test_every_tick_offers_the_records_prune_its_rate_limit_decides(monkeypatch, tmp_path: Path) -> None:
    """A retention rule nobody runs is not a rule: the tick offers the records/unit-result prune."""
    offered: list[Path] = []
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), records_prune=lambda root, _c, **_k: offered.append(root))
    assert offered == [tmp_path]


def test_the_poller_tidies_the_repos_issues(monkeypatch, tmp_path: Path) -> None:
    """Issues never rot: every served repo is tidied each poll, by its defaults when it declares nothing."""
    given: list[Hygiene] = []

    def issue_tidy(_client: object, hygiene: Hygiene) -> list[str]:
        given.append(hygiene)
        return ['#7: closed']

    _report, said, _alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), issue_tidy=issue_tidy)
    assert given == [Hygiene()]
    assert '[serve] tidy: #7: closed' in said


def test_a_failed_tidy_is_said_and_the_tick_goes_on(monkeypatch, tmp_path: Path) -> None:
    def issue_tidy(_client: object, _hygiene: Hygiene, **_k: str) -> list[str]:
        msg = 'bad table'
        raise ValueError(msg)

    report, said, _alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), issue_tidy=issue_tidy)
    assert '[serve] the issue hygiene did not run: bad table' in said
    assert report.published, 'the outbox is still flushed'


def test_a_host_not_holding_the_poller_lease_claims_and_publishes_but_never_polls(monkeypatch, tmp_path: Path) -> None:
    """ONE POLLER PER REPO (2026-10-24): every repo-wide step is the lease holder's; this host only serves."""
    ran: list[str] = []
    cards: list = []
    reviewed: list = []
    report, said, _alarms = _serve(
        monkeypatch,
        tmp_path,
        TickReport((), (), ()),
        cards=cards,
        reviewed=reviewed,
        elected=(False, 'ada/alice'),
        prune=lambda *_a, **_k: ran.append('prune') or (),
        close_landed=lambda *_a, **_k: ran.append('close'),
        sweep=lambda *_a, **_k: ran.append('sweep') or 0,
        records_prune=lambda *_a, **_k: ran.append('records') or (),
        issue_tidy=lambda *_a, **_k: ran.append('tidy') or [],
        observe=lambda *_a, **_k: ran.append('observe') or [],
    )
    assert ran == []
    assert len(reviewed) == 1, 'the review is not repo-wide: a capable non-poller runs it'
    assert cards, 'its card is still published'
    assert report.published, 'its outbox is still flushed'
    assert '[serve] poller: ada/alice; this host claims and produces only' in said


def test_planted_control_the_lease_holder_runs_every_repo_wide_step(monkeypatch, tmp_path: Path) -> None:
    ran: list[str] = []
    _serve(
        monkeypatch,
        tmp_path,
        TickReport((), (), ()),
        prune=lambda *_a, **_k: ran.append('prune') or (),
        close_landed=lambda *_a, **_k: ran.append('close'),
        sweep=lambda *_a, **_k: ran.append('sweep') or 0,
        records_prune=lambda *_a, **_k: ran.append('records') or (),
        issue_tidy=lambda *_a, **_k: ran.append('tidy') or [],
        observe=lambda *_a, **_k: ran.append('observe') or [],
        drafts=lambda *_a, **_k: ran.append('drafts') or [],
    )
    assert ran == ['close', 'sweep', 'prune', 'records', 'tidy', 'observe', 'drafts']


def test_every_repo_wide_step_reads_through_one_pass_memo_and_the_review_through_none(
    monkeypatch, tmp_path: Path
) -> None:
    """2026-11-04: the poller's steps re-read each open PR's statuses once per step; one memo per pass reads once."""
    given: list = []
    _serve(
        monkeypatch,
        tmp_path,
        TickReport((), (), ()),
        close_landed=lambda _root, built, **_k: given.append(built),
        sweep=lambda _root, built, **_k: given.append(built) or 0,
        prune=lambda _root, built, **_k: given.append(built) or (),
    )
    memos = {id(one.memo) for one in given}
    assert len(given) == 3
    assert len(memos) == 1
    assert given[0].memo is not None


def test_a_repo_whose_prune_is_bound_to_ci_is_never_closed_swept_or_pruned_by_serve(
    monkeypatch, tmp_path: Path
) -> None:
    """D73: prune bound to ci -- its CI closes, sweeps and prunes; the PLANTED CONTROL above runs them here."""
    ran: list[str] = []
    carry(monkeypatch, EVERY_CI)
    (tmp_path / 'pyproject.toml').write_text(_DECLARED, encoding='utf-8')
    _serve(
        monkeypatch,
        tmp_path,
        TickReport((), (), ()),
        prune=lambda *_a, **_k: ran.append('prune') or (),
        close_landed=lambda *_a, **_k: ran.append('close'),
        sweep=lambda *_a, **_k: ran.append('sweep') or 0,
        records_prune=lambda *_a, **_k: ran.append('records') or (),
        issue_tidy=lambda *_a, **_k: ran.append('tidy') or [],
        observe=lambda *_a, **_k: ran.append('observe') or [],
        drafts=lambda *_a, **_k: ran.append('drafts') or [],
    )
    assert ran == ['tidy', 'observe', 'drafts']


def test_a_routine_notice_is_an_alarm_on_the_card_and_never_an_issue(tmp_path: Path, monkeypatch) -> None:
    """User ruling 2026-11-14: prompt() hands each notice to ``alarm`` and opens no issue, tick after tick.

    PLANTED CONTROL: with no notice found, nothing is alarmed -- the assertion can say no.
    """
    forge = StateForge()
    notice = Alarm(INTEGRATION, 'o/r', 'integrate/main took break-glass #7', 'merged without a verdict')
    found: list[Alarm] = []
    for name in ('observe', 'sync_alarms', 'scarce_red', 'idle_drafts', 'late_reviews'):
        monkeypatch.setattr(forgeservesteps, name, lambda *_a, **_k: [])
    monkeypatch.setattr(forgeservesteps, 'load_policy', lambda _root: SimpleNamespace(integration='integrate/main'))
    monkeypatch.setattr(forgeservesteps, 'integration_tick', lambda *_a, **_k: SimpleNamespace(lines=(), said=()))
    monkeypatch.setattr(forgeservesteps, 'ready_when_current', lambda *_a, **_k: [])
    monkeypatch.setattr(forgeservesteps, 'security_step', lambda *_a, **_k: None)
    monkeypatch.setattr(forgeservesteps, 'declared_wait', lambda _root: timedelta(hours=1))
    monkeypatch.setattr(forgeservesteps, 'break_glass', lambda *_a: [])
    forgeservesteps.prompt(tmp_path, 'o/r', forge, say=lambda _l: None, alarm=found.append, host='h')
    assert found == []
    monkeypatch.setattr(forgeservesteps, 'break_glass', lambda *_a: [notice])
    for _tick in range(2):
        forgeservesteps.prompt(tmp_path, 'o/r', forge, say=lambda _l: None, alarm=found.append, host='h')
    assert found == [notice, notice], 'derived anew each tick: the card dedupes by subject'
    assert forge.issues_by_number == {}, 'no issue was opened'


def test_a_producer_stopped_on_purpose_releases_its_claim_as_stopped(monkeypatch, tmp_path: Path) -> None:
    """A stop door notes a serve's producer before it kills it; the serve names the release ``stopped``, not a crash."""
    forge = _Forge()
    forge.post(None, SHA, context='tests/windows', state='pending', description=ME.description())
    local = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    proc = _Proc(1, pid=77)
    monkeypatch.setattr(forgeproduce, 'was_stopped', lambda pid: pid == 77)
    _serve(monkeypatch, tmp_path, _claimed(local), {'verify': proc}, forge)
    assert forge.posts[-1] == ('tests/windows', 'error', 'stopped class=scheduling')


def _produce_one(monkeypatch, tmp_path: Path, proc: _Proc, **kwargs: object) -> forgeproduce.Produced:
    """One local part through :func:`forgeproduce.produce`, every forge and tree seam faked."""
    forge = _Forge()
    item = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('verify',))
    forge.route(monkeypatch)
    monkeypatch.setattr(forgeproduce, 'open_tree', _Trees(tmp_path).open)
    monkeypatch.setattr(forgeproduce, 'close_tree', _Trees(tmp_path).close)
    monkeypatch.setattr(forgeproduce, 'was_stopped', lambda _pid: False)
    monkeypatch.setattr(_forgeproduce_box, 'origin_url', lambda _root: 'https://f/o/r.git')
    kwargs.setdefault('spawn', lambda *_a, **_k: proc)
    return forgeproduce.produce(
        tmp_path, item, client=_client, say=lambda _l: None,
        lease=timedelta(hours=6), renew_s=30.0, fetch=lambda _root: None, **cast('dict[str, Any]', kwargs),
    )  # fmt: skip


def test_a_finished_box_run_learns_its_peak_wall_and_measured_cpu(monkeypatch, tmp_path: Path) -> None:
    """The box half of the one demand table: the tree's peak and its MEASURED cpu-seconds, never wall x cores."""
    learned: list = []
    gb, cpu = iter([2.0, None, 3.5, 1.0]), iter([10.0, None, 30.0, 45.0])
    ticks = iter(NOW + timedelta(seconds=s) for s in range(0, 1000, 10))
    _produce_one(
        monkeypatch, tmp_path, _Proc(0, beats=4, pid=4242), clock=lambda: next(ticks),
        sample=lambda _pid: next(gb), meter=lambda _pid: lambda: next(cpu),
        learn=lambda *a, **k: learned.append((a, k)),
    )  # fmt: skip
    ((root, done, run), how) = learned[0]
    assert (root, done.platform, run.peak_mem_gb, run.cpu_s, how) == (tmp_path, 'windows', 3.5, 45.0, {'ended': 'exit'})
    assert run.wall_s > 0


def test_a_run_never_sampled_learns_nothing(monkeypatch, tmp_path: Path) -> None:
    """PLANTED CONTROL: no wake, no reading -- nothing is learned."""
    learned: list = []
    _produce_one(
        monkeypatch, tmp_path, _Proc(0, beats=0, pid=4242), clock=lambda: NOW,
        sample=lambda _pid: 1.0, meter=lambda _pid: lambda: 5.0, learn=lambda *a, **_k: learned.append(a),
    )  # fmt: skip
    assert learned == []


#: Windows' STATUS_NO_MEMORY: what a Job Object's memory limit leaves as the killed tree's exit code.
_NO_MEMORY = 0xC0000017


def _killed_for_memory(monkeypatch, tmp_path: Path, **kwargs: object) -> None:
    """One part the box killed for memory before serve's first sample: the box's record is all that measured it."""
    proc = _Proc(_NO_MEMORY, beats=0, pid=4242, box=ended(_NO_MEMORY, 'memory'))
    _produce_one(
        monkeypatch, tmp_path, proc, clock=lambda: NOW, spawn=lambda argv, **_k: record(argv, proc.box) or proc,
        sample=lambda _pid: None, meter=lambda _pid: lambda: None, capacity=lambda: BOX, **kwargs,
    )  # fmt: skip


def test_a_part_the_box_killed_for_memory_learns_the_limit_it_died_at(monkeypatch, tmp_path: Path) -> None:
    """A memory kill is a floor at the DECLARED limit, read from the box's record, never nothing.

    THE INCIDENT: a part killed past its declared memory before serve's first sample learned NOTHING, so the
    next tick claimed it at the same figure and the box killed it again. ``record_run`` grows the floor.
    """
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    learned: list = []
    _killed_for_memory(monkeypatch, tmp_path, learn=lambda *a, **k: learned.append((a, k)))
    declared = _forgeproduce_box.box_claim(Work('integrate/main', SHA, 'windows', 'mine', ME), BOX, root=tmp_path)
    ((_root, _item, run), how) = learned[0]
    assert (run.peak_mem_gb, how) == (declared['mem_gb'], {'ended': 'memory'})


def test_a_killed_part_is_reclaimed_at_a_grown_figure(monkeypatch, tmp_path: Path) -> None:
    """End to end on the real learn path: claimed, killed for memory, re-claimed at OOM_GROWTH x the limit."""
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    monkeypatch.setattr(_forgeproduce_box, 'origin_url', lambda _root: 'https://f/o/r.git')
    item = Work('integrate/main', SHA, 'windows', 'mine', ME)
    first = _forgeproduce_box.box_claim(item, BOX, root=tmp_path)['mem_gb']
    _killed_for_memory(monkeypatch, tmp_path)
    again = _forgeproduce_box.box_claim(item, BOX, root=tmp_path)['mem_gb']
    assert again == min(first * OOM_GROWTH * learned.BOX_HEADROOM, BOX.mem_bytes / GB) > first


def test_a_part_the_box_refused_learns_nothing(monkeypatch, tmp_path: Path) -> None:
    """A refusal ran nothing: serve's samples are the box CLI waiting in the queue, never the part's need.

    Measured on the real box: a refusal after a kill replaced the grown 6.03 GB floor with the waiting
    wrapper's 0.03 GB, and the next claim shrank back to the figure the box had killed.
    """
    learned: list = []
    proc = _Proc(1, beats=2, pid=4242, box=Refused('no room'))
    _produce_one(
        monkeypatch, tmp_path, proc, clock=lambda: NOW, spawn=lambda argv, **_k: record(argv, proc.box) or proc,
        sample=lambda _pid: 0.03, meter=lambda _pid: lambda: 0.4, learn=lambda *a, **_k: learned.append(a),
    )  # fmt: skip
    assert learned == []


def test_a_box_record_with_no_peak_and_no_sample_learns_nothing(monkeypatch, tmp_path: Path) -> None:
    """PLANTED CONTROL: an exit the box measured nothing of, and serve never sampled, invents no peak."""
    learned: list = []
    proc = _Proc(0, beats=0, pid=4242)
    _produce_one(
        monkeypatch, tmp_path, proc, clock=lambda: NOW, spawn=lambda argv, **_k: record(argv, proc.box) or proc,
        sample=lambda _pid: None, meter=lambda _pid: lambda: None, learn=lambda *a, **_k: learned.append(a),
    )  # fmt: skip
    assert learned == []


def test_a_run_with_no_cpu_reading_learns_nothing(monkeypatch, tmp_path: Path) -> None:
    """A tree whose cpu cannot be read records no demand: an unmeasured cpu is never invented."""
    learned: list = []
    _produce_one(
        monkeypatch, tmp_path, _Proc(0, beats=2, pid=4242), clock=lambda: NOW,
        sample=lambda _pid: 1.0, meter=lambda _pid: lambda: None, learn=lambda *a, **_k: learned.append(a),
    )  # fmt: skip
    assert learned == []


def test_a_host_producing_one_part_claims_another_that_fits_while_it_runs(monkeypatch, tmp_path: Path) -> None:
    """Serve keeps ticking while a producer lives: the next round sees it RUNNING, and claims more.

    The first producer lives until the second ends, so the second can only have been claimed while it ran.
    """
    other = 'b' * 40
    first = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('first',))
    second = Work('feat/a', other, 'windows', 'mine', ME, argv=('second',))
    second_done = threading.Event()
    procs = {'first': _Until(second_done), 'second': _Sets(second_done, code=1, beats=3)}
    ticks: list[dict] = []
    cards: list = []
    report, _said, _alarms = _serve(
        monkeypatch, tmp_path, _claimed(first), procs, ticks=ticks, later=(_claimed(second),), table=QUICK, cards=cards,
    )  # fmt: skip
    assert [(p.sha, p.returncode) for p in report.produced] == [(SHA, 0), (other, 1)], 'in start order'
    assert ticks[1]['running'] == ticks[0]['running'], (
        'a live producer is a box ledger claim: in the supply, never twice'
    )
    assert any(len(card.holds) == 2 for card in cards), 'a card while both run names both'
    assert report.tick == ('tick: one line', 'tick: one line'), 'every round says what it claimed'


def test_a_producer_stopped_on_purpose_ends_the_claiming(monkeypatch, tmp_path: Path) -> None:
    """A stop (stoprun) means serve exits: no round after it, the live producer is waited for, nothing new starts.

    Deterministic by construction: the beat is the default (minutes), so the only wake-up is a producer
    ending, and the live producer ends only once the stopped one's result is RECORDED. A short beat raced
    the stopped producer's own bookkeeping: a beat that fired before it recorded ran a second round.

    PLANTED CONTROL: the same two producers, neither stopped, and a later round runs.
    """
    other, third = 'b' * 40, 'c' * 40
    claims = (
        Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('stopped',)),
        Work('feat/a', other, 'windows', 'mine', ME, argv=('lives',)),
    )
    later = (_claimed(Work('feat/b', third, 'windows', 'mine', ME, argv=('never',))),)
    original = forgerounds.Producing._one

    def run(stopped_pid: int) -> tuple[list[dict], list[dict]]:
        recorded = threading.Event()

        def recording(self: forgerounds.Producing, item: Work) -> None:
            try:
                original(self, item)
            finally:
                if item.argv == ('stopped',):
                    recorded.set()

        class _AfterStopped(_Proc):
            def wait(self, timeout: float | None = None) -> int:
                assert recorded.wait(timeout=10), 'the stopped producer never recorded its result'
                return super().wait(timeout)

        procs = {'stopped': _Proc(-9, pid=77), 'lives': _AfterStopped(0), 'never': _Proc(0)}
        monkeypatch.setattr(forgerounds.Producing, '_one', recording)
        monkeypatch.setattr(forgeproduce, 'was_stopped', lambda pid: pid == stopped_pid)
        ticks: list[dict] = []
        spawned: list[dict] = []
        _serve(monkeypatch, tmp_path, _claimed(*claims), procs, ticks=ticks, later=later, spawned=spawned)
        return ticks, spawned

    ticks, spawned = run(77)
    assert len(ticks) == 1
    assert sorted(one['argv'][one['argv'].index('--') + 2] for one in spawned) == ['lives', 'stopped']
    ticks, _spawned = run(0)
    assert len(ticks) >= 2, 'PLANTED CONTROL: a crash is not a stop; the host claims on'


def test_a_round_that_raises_joins_every_producer_first(monkeypatch, tmp_path: Path) -> None:
    """No producer thread outlives serve: a later round failing waits for the live producer before it raises."""
    ended = threading.Event()
    first = Work('integrate/main', SHA, 'windows', 'mine', ME, argv=('first',))
    procs = {'first': _Sets(ended, beats=20)}
    failed = ForgeCallFailed(Report(('GET', '/x'), (Attempt(1, 128, 'boom', Diagnosis.TRANSIENT),), 3))
    calls: list[int] = []

    def tick(*_a: object, **_k: object) -> TickReport:
        calls.append(1)
        if len(calls) > 1:
            raise failed
        return _claimed(first)

    monkeypatch.setattr(forgerounds, '_tick', lambda *_a, **kw: tick(**kw))
    with pytest.raises(ForgeCallFailed):
        _serve(monkeypatch, tmp_path, _claimed(first), procs, table=QUICK)
    assert ended.is_set(), 'the producer ended before serve raised'
    assert not [t for t in threading.enumerate() if t.name.startswith('produce-')]


def _runs_on_disk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, count: int) -> list[str]:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    part = ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'parts')
    shas = [str(n) * 40 for n in range(1, count + 1)]
    for sha in shas:
        forgerun.start(Work('integrate/main', sha, 'base', 'mine', ME, cluster=part), ME)
    return shas


def test_a_cluster_host_publishes_its_card_before_each_run_it_advances(monkeypatch, tmp_path: Path) -> None:
    """A run's gather, route, post or submit is slow; the card goes out before each, so a live host is never STALE.

    Ada 2026-10-17: one tick spent 47 min advancing runs with the card published only at its end, and
    ``forge queue`` called the live host down. PLANTED CONTROL: a tick with no run publishes the serving card, its
    round's card and the tick's.
    """
    cards: list = []
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, cards=cards, host='base')
    assert len(cards) == 3
    shas = _runs_on_disk(monkeypatch, tmp_path, 2)
    published_before: list[int] = []

    def advance(_root: Path, run: forgerunstate.Run, **_kw: object) -> forgerunstate.Run:
        published_before.append(len(cards))
        return run

    monkeypatch.setattr(forgerun, 'advance', advance)
    cards.clear()
    report, _said, _alarms = _serve(
        monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, cards=cards, host='base'
    )
    assert published_before == [3, 4], 'the serving and round cards, then a fresh card before every run'
    assert len(cards) == 5, 'and the tick card at its end'
    assert sorted(report.in_flight) == shas


def test_a_touched_run_sorts_last_even_when_the_clock_has_not_moved(monkeypatch, tmp_path: Path) -> None:
    """A coarse filesystem clock never lets a run just reached sort first again.

    CI 2026-11-20 (Linux): two touches inside one mtime tick got EQUAL stamps, the name broke the tie, and the
    second slow tick restarted at the run the first had reached. PLANTED CONTROL: untouched, the runs keep their
    start order.
    """
    shas = _runs_on_disk(monkeypatch, tmp_path, 3)
    assert [run.sha for run in forgerunstate.live('https://f/o/r.git')] == shas, 'PLANTED: start order'
    frozen = forgerunstate.time.time_ns()
    monkeypatch.setattr(forgerunstate.time, 'time_ns', lambda: frozen)
    for run in forgerunstate.live('https://f/o/r.git')[:2]:
        forgerunstate.touch(run)
    assert [run.sha for run in forgerunstate.live('https://f/o/r.git')] == [shas[2], shas[0], shas[1]]


def test_a_tick_past_its_period_leaves_the_runs_it_did_not_reach_for_the_next(monkeypatch, tmp_path: Path) -> None:
    """A tick is bounded: once its period is spent it advances no further run; the rest stay in flight.

    PLANTED CONTROL: the same runs advanced in no time are all advanced; and a tick always advances one.
    """
    shas = _runs_on_disk(monkeypatch, tmp_path, 3)
    now = [NOW]
    advanced: list[str] = []

    def slow(_root: Path, run: forgerunstate.Run, **_kw: object) -> forgerunstate.Run:
        advanced.append(run.sha)
        now[0] += timedelta(minutes=4)
        return run

    monkeypatch.setattr(forgerun, 'advance', slow)
    report, said, _alarms = _serve(
        monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm,
        table={'tick': '5 min'}, clock=lambda: now[0],
    )  # fmt: skip
    assert advanced == shas[:2], 'the third would start past the 5 min period'
    assert sorted(report.in_flight) == shas, 'a run not reached is still in flight, untouched'
    assert any(line == f'[serve] the tick ran past its period: {shas[2][:12]} wait for the next' for line in said), said
    advanced.clear()
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, table={'tick': '5 min'})
    assert sorted(advanced) == shas, 'PLANTED: a quick tick advances every run'
    advanced.clear()
    _rounds_take(monkeypatch, now, timedelta(hours=1))
    monkeypatch.setattr(forgerun, 'advance', lambda _r, run, **_k: advanced.append(run.sha) or run)
    _serve(
        monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm,
        table={'tick': '5 min'}, clock=lambda: now[0],
    )  # fmt: skip
    assert sorted(advanced) == shas, 'the rounds ran an hour, and the runs still get their own period'


def _rounds_take(monkeypatch: pytest.MonkeyPatch, now: list[datetime], took: timedelta) -> None:
    """The tick's rounds (its integration pass, claims, producers) move *now* on by *took*."""
    real = forgerounds.Rounds.serve

    def slow(self: forgerounds.Rounds, beat_s: float) -> object:
        now[0] += took
        return real(self, beat_s)

    monkeypatch.setattr(forgerounds.Rounds, 'serve', slow)


def test_bookkeeping_that_spends_the_period_does_not_starve_the_runs(monkeypatch, tmp_path: Path) -> None:
    """The runs' budget starts when the runs do, so a long integration pass cannot cut them to one per tick.

    Ada 2026-10-23: a tick spent ~25 min on rounds and bookkeeping before the runs, ``spent()`` was already
    true, one run of six advanced per tick, and a superseded run's cheap withdrawal waited hours.
    PLANTED CONTROL: runs that themselves overrun the period are still cut off after the one past it.
    """
    shas = _runs_on_disk(monkeypatch, tmp_path, 3)
    now = [NOW]
    advanced: list[str] = []
    _rounds_take(monkeypatch, now, timedelta(minutes=25))

    def clock() -> datetime:
        return now[0]

    monkeypatch.setattr(forgerun, 'advance', lambda _r, run, **_k: advanced.append(run.sha) or run)
    _serve(
        monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm,
        table={'tick': '5 min'}, clock=clock,
    )  # fmt: skip
    assert sorted(advanced) == shas, "every quick run, a superseded one's withdrawal among them, advances"
    advanced.clear()

    def slow(_root: Path, run: forgerunstate.Run, **_kw: object) -> forgerunstate.Run:
        advanced.append(run.sha)
        now[0] += timedelta(minutes=6)
        return run

    monkeypatch.setattr(forgerun, 'advance', slow)
    _serve(
        monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm,
        table={'tick': '5 min'}, clock=clock,
    )  # fmt: skip
    assert len(advanced) == 1, 'PLANTED: runs that overrun their own period still stop after one'


def test_consecutive_slow_ticks_reach_every_run_least_recently_advanced_first(monkeypatch, tmp_path: Path) -> None:
    """A tick reaches its runs least-recently-advanced first, so no run is left unreached tick after tick.

    Ada 2026-10-23: runs were advanced in sha order, the first two spent every period, and a superseded
    integration run behind them was never reached -- its pending tasks never withdrawn, every newer tip
    waiting behind it. PLANTED CONTROL: the first slow tick still reaches only the first two.
    """
    shas = _runs_on_disk(monkeypatch, tmp_path, 3)
    now = [NOW]
    advanced: list[str] = []

    def slow(_root: Path, run: forgerunstate.Run, **_kw: object) -> forgerunstate.Run:
        advanced.append(run.sha)
        now[0] += timedelta(minutes=4)
        return run

    monkeypatch.setattr(forgerun, 'advance', slow)
    for _ in range(2):
        _serve(
            monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm,
            table={'tick': '5 min'}, clock=lambda: now[0],
        )  # fmt: skip
    assert advanced[:2] == shas[:2], 'PLANTED: the first slow tick reaches the first two'
    assert advanced[2] == shas[2], 'the second tick starts at the run the first did not reach'


def test_a_tick_gathers_and_posts_before_any_run_it_submits(monkeypatch, tmp_path: Path) -> None:
    """A submit builds and COLLECTS on the login node (an hour cold); a finished run never waits behind it.

    Ada 2026-11-07: a tick spent over an hour in ``pytest --collect-only`` for a fresh claim while the
    runs behind it held finished results, and ``flock -n`` skipped every tick until it ended. So a tick
    advances its submitted runs (gather, post) before its claimed ones (submit), each side least recently
    advanced first. PLANTED CONTROL: with no run to submit, the order is the least-recently-advanced one.
    """
    shas = _runs_on_disk(monkeypatch, tmp_path, 3)
    for sha in shas[1:]:
        (run,) = [one for one in forgerunstate.live('https://f/o/r.git') if one.sha == sha]
        forgerunstate.save(dataclasses.replace(run, phase=forgerunstate.SUBMITTED, job_ids=('1',)))
    advanced: list[str] = []
    monkeypatch.setattr(forgerun, 'advance', lambda _r, run, **_k: advanced.append(run.sha) or run)
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, host='base')
    assert advanced[-1] == shas[0], 'the claimed run submits only after every submitted run was gathered'
    assert sorted(advanced[:2]) == shas[1:], advanced
    advanced.clear()
    (first,) = [one for one in forgerunstate.live('https://f/o/r.git') if one.sha == shas[0]]
    forgerunstate.save(dataclasses.replace(first, phase=forgerunstate.SUBMITTED, job_ids=('1',)))
    order = [one.sha for one in forgerunstate.live('https://f/o/r.git')]
    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, host='base')
    assert advanced == order, 'PLANTED: no submit, least recently advanced first'


def _phased(sha: str, phase: str) -> forgerunstate.Run:
    (run,) = [one for one in forgerunstate.live('https://f/o/r.git') if one.sha == sha]
    moved = dataclasses.replace(run, phase=phase, job_ids=('1',) if phase == forgerunstate.SUBMITTED else ())
    forgerunstate.save(moved)
    return moved


def test_a_tick_hands_a_run_to_submit_to_its_own_process_and_never_advances_it(monkeypatch, tmp_path: Path) -> None:
    """The tick detaches a claimed run's submit and gathers the rest; it never runs a build or a collection itself.

    Ada 2026-11-07: a submit's collection ran over an hour inside the tick's ``flock``. PLANTED CONTROL: with
    the submit lock held by a live submit, the tick neither advances the run nor starts a second submit.
    """
    shas = _runs_on_disk(monkeypatch, tmp_path, 2)
    _phased(shas[1], forgerunstate.SUBMITTED)
    advanced: list[str] = []
    handed: list[str] = []
    monkeypatch.setattr(forgerun, 'advance', lambda _r, run, **_k: advanced.append(run.sha) or run)

    def submit(run: forgerunstate.Run) -> str:
        handed.append(run.sha)
        return 'detached'

    report, said, _a = _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, submit=submit)
    assert handed == [shas[0]], 'the claimed run goes to its own process'
    assert advanced == [shas[1]], 'only the submitted run is advanced in the tick'
    assert sorted(report.in_flight) == shas
    assert any(line.endswith(': detached') for line in said), said
    handed.clear()
    advanced.clear()
    (claimed,) = [one for one in forgerunstate.live('https://f/o/r.git') if one.sha == shas[0]]
    with forgesubmit.held(claimed) as mine:
        assert mine
        _r, said, _a = _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, submit=submit)
    assert handed == [], 'PLANTED: a live submit holds it, none is started'
    assert advanced == [shas[1]]
    assert any(line.endswith('submitting in its own process') for line in said), said


def test_a_heads_crates_submit_before_its_tests(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """2026-12-29: the tests submitted 10 s ahead took all 90 cores for hours. PLANTED: another head's never wait."""
    first, other = _runs_on_disk(monkeypatch, tmp_path, 2)
    part = ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'parts')
    forgerun.start(Work('integrate/main', first, 'cargo', 'mine', ME, cluster=part), ME)

    def handed() -> list[tuple[str, str]]:
        went: list[tuple[str, str]] = []
        runs = forgerunstate.live('https://f/o/r.git')
        left = forgesubmit.hand_off(runs, lambda run: went.append((run.sha, run.platform)) or 'detached', _quiet)[1]
        assert sorted(left) == sorted(run.sha for run in runs), 'a waiting run stays in flight'
        return sorted(went)

    crates, tests, others = (first, 'cargo'), (first, 'base'), (other, 'base')
    assert handed() == [crates, others]
    (cargo,) = [run for run in forgerunstate.live('https://f/o/r.git') if run.platform == 'cargo']
    with forgesubmit.held(cargo):
        assert handed() == [others], 'its submit runs now'
    forgerunstate.save(dataclasses.replace(cargo, phase=forgerunstate.SUBMITTING))
    assert handed() == [tests, crates, others], 'tried and not submitted: it holds no one back'
    path = forgerunstate.save(cargo)
    os.utime(path, (1.0, 1.0))
    assert handed() == [tests, crates, others], 'stuck before its first try: it holds no one back'


def _quiet(_line: str) -> None:
    """Say nothing."""


def test_submit_one_advances_the_named_run_under_its_lock(monkeypatch, tmp_path: Path) -> None:
    """``serve --submit <run>`` advances exactly that run inline; PLANTED CONTROL: a held lock advances nothing."""
    shas = _runs_on_disk(monkeypatch, tmp_path, 2)
    (run,) = [one for one in forgerunstate.live('https://f/o/r.git') if one.sha == shas[1]]
    advanced: list[str] = []
    locked: list[bool] = []

    def advance(one: forgerunstate.Run) -> None:
        advanced.append(one.sha)
        locked.append(forgesubmit.busy(one))

    def submit_it() -> int:
        return forgesubmit.submit_one('https://f/o/r.git', forgerunstate.name_of(run), advance, lambda _line: None)

    assert submit_it() == 0
    assert advanced == [shas[1]], 'that one run'
    assert locked == [True], 'while its lock is held'
    assert not forgesubmit.busy(run), 'the lock is released'
    advanced.clear()
    with forgesubmit.held(run):
        assert submit_it() == 0
    assert advanced == [], 'PLANTED: another submit holds it'


def test_a_dead_submits_lock_is_taken_over(monkeypatch, tmp_path: Path) -> None:
    """A lock older than its staleness bound is a crashed submit's; PLANTED CONTROL: a fresh one excludes."""
    (sha,) = _runs_on_disk(monkeypatch, tmp_path, 1)
    (run,) = forgerunstate.live('https://f/o/r.git')
    with forgesubmit.held(run) as first, forgesubmit.held(run) as second:
        assert first
        assert not second, 'PLANTED: one live submit at a time'
    forgerunstate.submit_lock(run).write_text('1', encoding='ascii')
    old = time.time() - forgesubmit.STALE_LOCK_S - 60
    os.utime(forgerunstate.submit_lock(run), (old, old))
    assert not forgesubmit.busy(run)
    with forgesubmit.held(run) as taken:
        assert taken
    assert sha


class _Untagged(_Slurm):
    """Slurm holding jobs that carry no session tag."""

    def standing(self) -> forgerunstate.Standing:
        held = super().standing()
        return dataclasses.replace(held, facts={**held.facts, 'untagged': 3})


def test_jobs_without_a_session_tag_alarm(monkeypatch, tmp_path: Path) -> None:
    """Untagged jobs are one more stream in the max-min share (lab_commons.hpc.allocation); the forge says so."""
    quiet = TickReport((), (), ('tick',))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, quiet, seat=SEAT, cluster=_Untagged, host='base')
    (raised,) = [a for a in alarms if a.kind == UNTAGGED]
    assert '3' in raised.subject
    assert 'LC_HPC_SESSION' in raised.body
    # Planted control: every job tagged, nothing is raised.
    _report, _said, alarms = _serve(monkeypatch, tmp_path, quiet, seat=SEAT, cluster=_Slurm, host='base')
    assert [a for a in alarms if a.kind == UNTAGGED] == []


class _Strays(_Slurm):
    """Slurm holding forge jobs no run file names any more."""

    def strays(self, _held: object) -> list[str]:
        return ['9001', '9002']


def test_forge_jobs_whose_run_is_gone_are_cancelled_and_counted(monkeypatch, tmp_path: Path) -> None:
    """Ada 2026-10-25: 25 % of a day's core-hours were orphans; every tick sweeps them, with no run in flight too."""
    quiet = TickReport((), (), ('tick',))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, quiet, seat=SEAT, cluster=_Strays, host='base')
    (raised,) = [a for a in alarms if 'orphaned' in a.subject]
    assert '2' in raised.subject
    assert '9001 9002' in raised.body
    # Planted control: no stray, nothing is raised.
    _report, _said, alarms = _serve(monkeypatch, tmp_path, quiet, seat=SEAT, cluster=_Slurm, host='base')
    assert [a for a in alarms if 'orphaned' in a.subject] == []


class _Stalls(_Slurm):
    """Slurm holding a forge task whose stream stopped past its bound (Ada 2026-10-24..26, eight such tasks)."""

    def stalled(self) -> list[forgerunstate.Stalled]:
        why = 'its stream took no line for 2455 min, past 2 x its longest test wall (120 min)'
        return [
            forgerunstate.Stalled('7811859_0', 'run-9be9382e8d6e-base', '9be9382e8d6e' + 'f' * 28, 'tests/w.py::t', why)
        ]


def test_a_stalled_forge_task_is_cancelled_every_tick_and_named_with_its_sha_and_last_test(
    monkeypatch, tmp_path: Path
) -> None:
    """RUNNING is not healthy: a task whose stream stopped is cancelled and alarmed, with no run in flight too."""
    quiet = TickReport((), (), ('tick',))
    _report, _said, alarms = _serve(monkeypatch, tmp_path, quiet, seat=SEAT, cluster=_Stalls, host='base')
    (raised,) = [a for a in alarms if 'stalled' in a.subject]
    assert raised.kind == RUN
    assert '1 stalled' in raised.subject
    assert '7811859_0 9be9382e8d6e in tests/w.py::t' in raised.body
    # Planted control: nothing stalled, nothing is raised.
    _report, _said, alarms = _serve(monkeypatch, tmp_path, quiet, seat=SEAT, cluster=_Slurm, host='base')
    assert [a for a in alarms if 'stalled' in a.subject] == []


@pytest.mark.parametrize('failure', [OSError('the run journal is gone'), RuntimeError('a defect in the tick')])
def test_a_serve_that_fails_before_any_status_is_a_host_failure(monkeypatch, tmp_path: Path, failure) -> None:
    """P0 metrics: a serve failing before it posts anything reaches nobody as a PR status, so it is logged."""

    def fails(*_a: object, **_k: object) -> forgeserve.ServeReport:
        raise failure

    monkeypatch.setattr(forgeserve, 'serve', fails)
    if isinstance(failure, OSError):
        assert forgeserve.main([], cwd=tmp_path, seat_of=lambda: None) == 1
    else:
        with pytest.raises(RuntimeError):
            forgeserve.main([], cwd=tmp_path, seat_of=lambda: None)
    lines = metrics.read(metrics.HOST_FAILURE, root=tmp_path)
    assert [(one['lab.rule.id'], one['error.type']) for one in lines] == [('serve', type(failure).__name__)]


def test_a_serve_that_served_logs_no_host_failure(monkeypatch, tmp_path: Path) -> None:
    """PLANTED CONTROL for the one above: the success path writes nothing."""
    monkeypatch.setattr(forgeserve, 'serve', lambda *_a, **_k: forgeserve.ServeReport((), (), (), (), ()))
    assert forgeserve.main([], cwd=tmp_path, seat_of=lambda: None) == 0
    assert metrics.read(metrics.HOST_FAILURE, root=tmp_path) == []


def test_every_tick_reads_the_host_pressure_as_its_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """D54: the humans' channel is the tick. PLANTED CONTROL for conftest's stub: deleting serve's call reds this."""
    called: list[dict[str, object]] = []
    monkeypatch.setattr(forgeserve, 'pressed', lambda root, _repo, **kw: called.append({'root': root, **kw}))
    _serve(monkeypatch, tmp_path, TickReport((), (), ()))
    assert [(one['root'], one['who']) for one in called] == [(tmp_path, 'G')]


def test_an_os_row_reaching_the_producer_is_read_as_its_part(monkeypatch, tmp_path: Path) -> None:
    """A status row (``femm@windows``) needs what its part (``femm``) needs: produce prices and demotes it so.

    PLANTED CONTROL: the bare part claims the same box figure, and its row is never refused as a part name.
    """
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    monkeypatch.setattr(_forgeproduce_box, 'origin_url', lambda _root: 'https://f/o/r.git')
    bare, row = (
        _forgeproduce_box.box_claim(Work('integrate/main', SHA, part, 'mine', ME), BOX, root=tmp_path)
        for part in ('base', 'base@windows')
    )
    assert row == bare
    demoted: list = []
    monkeypatch.setattr(forgeservesteps, 'demote', lambda tools, _why: demoted.append(tools))
    forgeservesteps.demote_unreachable(
        [Produced('r', 'a' * 40, 'femm@windows', (), ProducerExit.UNREACHABLE, outage=True)]
    )
    assert demoted == [sorted({'femm'} & forgeservesteps.CHECKS.keys())]


@pytest.fixture(autouse=True)
def _hpc_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    """These repos are served by an HPC executor: the family binds tests, merge and prune there (planted)."""
    carry(monkeypatch, HPC_REVIEWED)


def test_a_cluster_tick_runs_retention_before_it_claims_when_over_pressure_and_always_after(
    monkeypatch, tmp_path: Path
) -> None:
    """The quota guard: before any claim the pass runs gated on the pressure line; the routine pass ends every tick."""
    calls: list[tuple[bool, int]] = []
    ticks: list[dict] = []

    def retain(_root: Path, **kw: object) -> None:
        calls.append((bool(kw.get('only_over')), len(ticks)))

    _serve(monkeypatch, tmp_path, TickReport((), (), ()), seat=SEAT, cluster=_Slurm, retain=retain, ticks=ticks)
    assert calls[0] == (True, 0), 'the gated pass runs before the first claim round'
    assert calls[-1][0] is False, 'the routine pass ends the tick'
    assert calls[-1][1] >= 1


def test_a_queue_read_git_cannot_answer_is_said_and_the_later_poller_steps_still_run(
    monkeypatch, tmp_path: Path
) -> None:
    """The starved pass says a git failure and returns: :func:`forgeservesteps.repo_wide` goes on to security."""

    def broken(*_args: object, **_kwargs: object) -> object:
        raise subprocess.CalledProcessError(128, ['git', 'ls-tree', 'f' * 40])

    monkeypatch.setattr(forgeservesteps, 'load_schedule', lambda _root: None)
    monkeypatch.setattr(forgeservesteps, 'forge_now', lambda _built: NOW)
    monkeypatch.setattr(forgeservesteps, 'forge_queue', broken)
    said: list[str] = []
    forgeservesteps.starved(tmp_path, 'o/r', cast(Any, None), (), say=said.append, alarm=lambda _one: None)
    assert any('starved parts were not raised' in line and 'ls-tree' in line for line in said), said


@pytest.mark.parametrize('queued', [True, False], ids=['integration-queued', 'planted-control-running'])
def test_a_queued_integration_run_holds_the_seats_claims_and_releases_its_pr_runs(
    monkeypatch, tmp_path: Path, *, queued: bool
) -> None:
    """User ruling 2026-12-02 (:mod:`dev_lab.dev.forgeyield`), wired: the tick is handed *yields*, the PR run goes.

    PLANTED CONTROL: the integration run already started -- nothing held, the PR run advances as before.
    """
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    forge = _Forge()
    monkeypatch.setattr(forgerunpost, 'status_post', forge.post)
    monkeypatch.setattr(forgerun, 'advance', lambda _root, run, **_k: run)
    policy = SimpleNamespace(integration='integrate/main', trunk='main')
    monkeypatch.setattr(forgeyield, 'load_policy', lambda _root: policy)
    pr_sha = 'e' * 40
    for sha, ref in ((SHA, 'integrate/main'), (pr_sha, 'pr/lane')):
        forgerunstate.save(forgerunstate.Run('https://f/o/r.git', sha, ref, 'tests', str(tmp_path), ME.description(),
                                             phase=forgerunstate.SUBMITTED, job_ids=(sha[:2],)))  # fmt: skip
    slurm, seen = _Slurm(), {}
    slurm.started = [] if queued else ['77_0']
    report, _said, _alarms = _serve(monkeypatch, tmp_path, TickReport((), (), ()), forge, seat=SEAT,
                                    cluster=lambda: slurm, seen=seen)  # fmt: skip
    if queued:
        assert callable(seen['yields'])
        assert report.in_flight == (SHA,), 'the PR run is released, never advanced'
        assert slurm.withdrawn == [pr_sha[:2]]
        assert any(state == 'error' and why.startswith(REQUEUES) and SHA[:12] in why for _, state, why in forge.posts)
    else:
        assert seen['yields'] is None
        assert sorted(report.in_flight) == sorted([SHA, pr_sha])
        assert slurm.withdrawn == []


def test_a_cluster_serve_names_every_sub_phase_in_its_tick_holder_record(monkeypatch, tmp_path: Path) -> None:
    """Ada 2026-12-04: the serve sat 40 min in its quota guard while the record said only 'serving <repo>'.

    Every step the serve takes is named (:func:`dev_lab.dev.tickholder.phase`), so the wall names the one that ran long.
    """
    named: list[str] = []
    for one in (forgeserve, forgerounds, forgekeep):
        monkeypatch.setattr(one, 'phase', named.append)
    monkeypatch.setattr(forgerun, 'advance', lambda _root, run, **_k: run)
    cluster_claim = dataclasses.replace(ME, hpc='ada/alice')
    work = Work(
        'integrate/main',
        SHA,
        'base',
        'mine',
        cluster_claim,
        cluster=ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'p'),
    )
    _serve(monkeypatch, tmp_path, _claimed(work), seat=SEAT, cluster=_Slurm)
    assert named[:4] == [
        'reading the runs and the declaration', 'guarding the quota (retention when near it)',
        'reading the cluster standing', 'reading host cards and reattaching',
    ]  # fmt: skip
    assert 'round 1: claiming' in named
    assert 'waiting on producers' in named
    assert 'advancing 1 cluster run(s)' in named
    assert (
        named.index('advancing 1 cluster run(s)')
        < named.index('reading host pressure')
        < named.index('the poller sweep')
    )
