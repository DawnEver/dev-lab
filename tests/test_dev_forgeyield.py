"""INTEGRATION PREEMPTS PR RUNS ON ITS SEAT: planted runs, a fake cluster with its own clock, a recording forge."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from lab_commons.compute.model import Candidate
from lab_commons.config import CONFIG_ENV

from dev_lab.dev import forgerunstate, forgeyield
from dev_lab.dev.forgealarm import RUN, Alarm
from dev_lab.dev.forgeclaim import Claim
from dev_lab.dev.forgerunstate import Draining, Run, Started
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import GITEA, Client
from dev_lab.dev.producer import REQUEUES, RETRYABLE
from dev_lab.dev.requeue import requeued

REPO = 'https://f/o/r.git'
INTEGRATION, TRUNK = 'integrate/main', 'main'
OWNER = Claim('login2', 'alice', datetime(2026, 12, 2, 18, tzinfo=UTC) + timedelta(hours=6), 'ada/alice')
HOURS6 = timedelta(hours=6)


class _Client:
    """The forge as a release and a progress post see it: every post recorded, a fixed clock."""

    backend = GITEA
    repo = '/api/v1/repos/o/r'
    forge = SimpleNamespace(host='f', owner='o', repo='r')
    answered = 'Wed, 02 Dec 2026 18:00:00 GMT'

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []

    def call(self, method: str, _path: str, body: dict[str, str] | None = None, durable: object = None) -> object:
        if method == 'POST' and body is not None:
            self.posts.append(body)
            return body
        return []


class _Cluster:
    """Started tasks per run sha on the cluster's clock *now*; records every withdraw and cancel."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.started: dict[str, list[Started]] = {}
        self.pending: dict[str, int] = {}  # a run not named here has one
        self.ended: set[str] = set()
        self.spent: dict[str, int] = {}  # rounds; a run not named here is in its first
        self.withdrawn: list[str] = []
        self.cut: list[str] = []

    def withdraw(self, run: Run) -> list[str]:
        self.withdrawn.append(run.sha)
        self.pending[run.sha] = 0
        return [one.job_id for one in self.started.get(run.sha, [])]

    def started_tasks(self, run: Run) -> Draining:
        tasks = tuple(self.started.get(run.sha, []))
        return Draining(self.now, tasks, self.pending.get(run.sha, 1), run.sha in self.ended)

    def rounds(self, run: Run) -> list[dict[str, Any]]:
        return [{}] * self.spent.get(run.sha, 1)

    def handed(self, _run: Run) -> dict[str, str]:
        return {}

    def cancel_tasks(self, run: Run, ids: list[str]) -> list[str]:
        self.cut += ids
        self.started[run.sha] = [one for one in self.started.get(run.sha, []) if one.job_id not in ids]
        return list(ids)


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    return tmp_path


def _run(ref: str, sha: str, *, phase: str = forgerunstate.SUBMITTED, jobs: tuple[str, ...] = ('1',)) -> Run:
    run = Run(REPO, sha, ref, 'tests', '/o', OWNER.description(), phase=phase, job_ids=jobs)
    forgerunstate.save(run)
    return run


def _preempt(
    runs: list[Run], cluster: _Cluster, client: _Client, said: list[str], alarms: list[Alarm],
    *, first: tuple[str, ...] = (), batch: str = '',
) -> forgeyield.Preempted:  # fmt: skip
    return forgeyield.preempt(
        runs, integration=INTEGRATION, trunk=TRUNK, cluster=cast('forgerunstate.Cluster', cluster),
        client=cast('Client', client), lease=HOURS6, say=said.append, alarm=alarms.append, first=first,
        batch=batch,
    )  # fmt: skip


def _candidate(ref: str) -> Candidate:
    return cast('Candidate', SimpleNamespace(ref=ref))


def test_a_queued_integration_run_holds_pr_claims_and_withdraws_their_unstarted_tasks() -> None:
    """(a) Integration queued: no PR claim; an unstarted PR run released retryable naming it; a started one drains."""
    integration, idle, busy = _run(INTEGRATION, 'a' * 40), _run('pr/x', 'b' * 40), _run('pr/y', 'c' * 40)
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    cluster.started['c' * 40] = [Started('7_0', 900.0, 3600.0)]
    done = _preempt([integration, idle, busy], cluster, client, said, alarms)
    assert done.holds is not None
    assert 'a' * 12 in done.holds(_candidate('pr/z')), 'no new PR-head run is claimed, and why names integration'
    assert done.holds(_candidate(INTEGRATION)) == ''
    assert done.holds(_candidate(TRUNK)) == ''
    assert [one.sha for one in done.runs] == ['a' * 40], 'integration advances; neither PR run does'
    assert cluster.withdrawn == ['b' * 40, 'c' * 40], 'the unstarted tasks of both PR runs are withdrawn'
    (release,) = [post for post in client.posts if post['state'] == 'error']
    assert release['description'].startswith(REQUEUES), 'released retryable, never judged'
    assert 'a' * 12 in release['description']
    assert any('b' * 8 in line and forgeyield.YIELDS_TO in line and 'a' * 12 in line for line in said), said
    held = {one.sha: one for one in forgerunstate.live(REPO)}
    assert 'b' * 40 not in held, 'the released run is dropped'
    assert held['c' * 40].yielded_to == 'a' * 40, 'the started run is kept, draining'
    assert cluster.cut == [], 'a started task within its deadline is never cancelled'


def test_what_the_user_put_first_makes_a_queued_head_give_its_cores_back() -> None:
    """Live 2027-01-01: a batch put first waited over two hours behind 30 queued tasks of a lower head.

    PLANTED CONTROLS: without the label nothing yields, and integration and trunk keep their jobs beside it.
    """
    batch, lower, trunk = _run('pr/i/integration', 'a' * 40), _run('pr/x', 'b' * 40), _run(TRUNK, 'd' * 40)
    line = _run(INTEGRATION, 'e' * 40)
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    cluster.started['e' * 40] = [Started('9_0', 900.0, 3600.0)]
    runs = [lower, batch, line, trunk]
    done = _preempt(runs, cluster, client, said, alarms)
    assert (done.holds, cluster.withdrawn) == (None, [])
    done = _preempt(runs, cluster, client, said, alarms, first=('pr/i/integration',))
    assert cluster.withdrawn == ['b' * 40]
    assert [one.sha for one in done.runs] == ['a' * 40, 'e' * 40, 'd' * 40]
    assert done.holds is not None
    assert 'a' * 12 in done.holds(_candidate('pr/z'))
    assert done.holds(_candidate('pr/i/integration')) == done.holds(_candidate(INTEGRATION)) == ''


def test_a_waiting_merge_batch_makes_the_others_yield_and_goes_behind_what_the_user_put_first() -> None:
    """User ruling 2027-01-02. PLANTED CONTROL: a batch beside a waiting user's head is neither served nor robbed."""
    batch, lower = _run('pr/integrator/integration-97', 'a' * 40), _run('pr/x', 'b' * 40)
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    done = _preempt([lower, batch], cluster, client, said, alarms, batch=batch.ref)
    assert (cluster.withdrawn, [one.sha for one in done.runs]) == (['b' * 40], ['a' * 40])
    assert done.holds is not None
    assert done.holds(_candidate(INTEGRATION)) == '' != done.holds(_candidate('pr/z'))
    asked = _run('pr/y', 'c' * 40)
    done = _preempt([batch, asked], cluster, client, said, alarms, first=(asked.ref,), batch=batch.ref)
    assert cluster.withdrawn == ['b' * 40]
    assert done.holds is not None
    assert 'c' * 12 in done.holds(_candidate('pr/z'))


def test_the_refs_put_first_are_read_from_the_open_pulls(monkeypatch: pytest.MonkeyPatch) -> None:
    pulls = [
        SimpleNamespace(number=1, head='pr/a', labels=('kind:bug', forgeyield.USER_LABEL)),
        SimpleNamespace(number=2, head='pr/b', labels=()),
        SimpleNamespace(number=9, head='pr/integrator/integration-98', labels=()),
        SimpleNamespace(number=8, head='pr/integrator/integration-97', labels=()),
        SimpleNamespace(number=3, head='pr/geometry/integration', labels=()),
    ]
    monkeypatch.setattr(forgeyield, 'pr_list', lambda _client, *, state: pulls if state == 'open' else [])
    said: list[str] = []
    assert forgeyield.put_first(cast('Client', _Client()), said.append) == (('pr/a',), 'pr/integrator/integration-97')

    def silent(_client: Client, *, state: str) -> list[object]:
        raise OSError(state)

    monkeypatch.setattr(forgeyield, 'pr_list', silent)
    assert forgeyield.put_first(cast('Client', _Client()), said.append) == ((), ''), 'a tick goes on without the forge'
    assert len(said) == 1


def test_a_seat_held_to_a_branch_makes_it_yield_to_no_integration_run() -> None:
    """2026-12-27: the account was claimed for one PR branch, and a trunk two landings old made that branch yield."""
    old, claimed = _run(INTEGRATION, 'a' * 40), _run('pr/x', 'b' * 40)
    cluster, client, said, alarms = _Cluster(), _Client(), [], []

    def outside(ref: str) -> str:
        return '' if ref == 'pr/x' else f'held to pr/x ({ref})'

    done = forgeyield.preempt(
        [old, claimed], integration=INTEGRATION, trunk=TRUNK, cluster=cast('forgerunstate.Cluster', cluster),
        client=cast('Client', client), lease=HOURS6, say=said.append, alarm=alarms.append, outside=outside,
    )  # fmt: skip
    assert done.holds is None, 'and its newer head may be claimed'
    assert [one.sha for one in done.runs] == ['a' * 40, 'b' * 40], 'both advance: the old run keeps its own jobs'
    assert cluster.withdrawn == []
    assert client.posts == []


def test_an_integration_run_that_finds_no_room_to_submit_makes_pr_runs_yield(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-25: one PR's shards filled the cores, and the claimed trunk run submitted nothing at two ticks."""
    stuck = _run(INTEGRATION, 'a' * 40, phase=forgerunstate.CLAIMED_PHASE, jobs=())
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    monkeypatch.setattr(forgeyield.time, 'time', lambda: cluster.now)
    cluster.started['c' * 40] = [Started('7_0', 900.0, 3600.0)]
    done = _preempt([stuck, _run('pr/y', 'c' * 40)], cluster, client, said, alarms)
    assert done.holds is not None
    assert cluster.withdrawn == ['c' * 40], 'the pending shards of the PR run give their cores back'
    assert [one.sha for one in done.runs] == ['a' * 40], 'integration advances: this tick may submit it'
    cluster.now += _bound() + 60
    _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    (alarm,) = alarms
    assert 'none submitted yet, for want of room' in alarm.body


def test_a_pr_run_that_finds_no_room_makes_nobody_yield() -> None:
    """PLANTED CONTROL: only the integration branch goes first."""
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    stuck = _run('pr/x', 'b' * 40, phase=forgerunstate.CLAIMED_PHASE, jobs=())
    done = _preempt([stuck, _run('pr/y', 'c' * 40)], cluster, client, said, alarms)
    assert (done.holds, cluster.withdrawn, client.posts) == (None, [], [])


def test_a_run_with_nothing_pending_is_left_to_be_gathered() -> None:
    """2026-12-22: a run whose four tasks had all COMPLETED was released ungathered and ran again."""
    done_run, last = _run('pr/x', 'b' * 40), _run('pr/y', 'c' * 40)
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    cluster.pending = {'b' * 40: 0, 'c' * 40: 0}
    cluster.ended = {'b' * 40, 'c' * 40}
    cluster.started['c' * 40] = [Started('7_3', 900.0, 3600.0)]
    done = _preempt([_run(INTEGRATION, 'a' * 40), done_run, last], cluster, client, said, alarms)
    assert [one.sha for one in done.runs] == ['a' * 40, 'b' * 40, 'c' * 40], 'both advance: the next gather reads them'
    assert (cluster.withdrawn, client.posts) == ([], [])
    assert done.holds is not None, 'no new PR head is claimed all the same'


def test_a_yielding_run_that_worked_keeps_its_answers_and_goes_on_after_the_hold() -> None:
    """Two of its tasks ended, the rest pend: those are withdrawn, nothing is released, and later it advances."""
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    cluster.ended = {'b' * 40}
    _preempt([_run(INTEGRATION, 'a' * 40), _run('pr/x', 'b' * 40)], cluster, client, said, alarms)
    assert cluster.withdrawn == ['b' * 40], 'P1: its unstarted tasks go'
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert [one.sha for one in done.runs] == ['a' * 40], 'while the hold stands no gather submits them again'
    assert [post for post in client.posts if post['state'] == 'error'] == [], 'its claim is kept'
    cluster.now += _bound() + 60
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert done.holds is None, 'a kept run occupies nothing, so the hold lifts at its bound'
    assert {one.sha: one.yielded_to for one in done.runs} == {'a' * 40: '', 'b' * 40: ''}, 'it goes on'


def test_a_drained_yielding_run_goes_on_once_integration_started_or_is_released_with_its_rounds_spent() -> None:
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    for sha in ('c' * 40, 'd' * 40):
        cluster.started[sha] = [Started('7_0', 900.0, 3600.0)]
    cluster.spent['d' * 40] = 3
    _preempt(
        [_run(INTEGRATION, 'a' * 40), _run('pr/y', 'c' * 40), _run('pr/z', 'd' * 40)], cluster, client, said, alarms
    )
    cluster.started = {'a' * 40: [Started('8_0', 1000.0, 3600.0)]}  # integration started; the PR tasks finished
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert sorted(one.sha for one in done.runs) == ['a' * 40, 'c' * 40]
    assert sorted(one.sha for one in forgerunstate.live(REPO)) == ['a' * 40, 'c' * 40], 'a fourth round would lose it'
    (release,) = [post for post in client.posts if post['state'] == 'error']
    assert release['description'].startswith(REQUEUES)


@pytest.mark.parametrize('integration_started', [True, False], ids=['integration-running', 'integration-absent'])
def test_planted_control_without_a_queued_integration_run_pr_claims_proceed(*, integration_started: bool) -> None:
    """(b) PLANTED CONTROL: integration running or absent -- nothing held, nothing withdrawn, nothing released."""
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    runs = [_run('pr/x', 'b' * 40)]
    if integration_started:
        runs.insert(0, _run(INTEGRATION, 'a' * 40))
        cluster.started['a' * 40] = [Started('8_0', 900.0, 3600.0)]
    done = _preempt(runs, cluster, client, said, alarms)
    assert done.holds is None
    assert [one.sha for one in done.runs] == [one.sha for one in runs]
    assert (cluster.withdrawn, client.posts, alarms) == ([], [], [])


def test_the_integration_run_itself_is_never_withdrawn() -> None:
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    done = _preempt([_run(INTEGRATION, 'a' * 40), _run(TRUNK, 'd' * 40)], cluster, client, said, alarms)
    assert cluster.withdrawn == []
    assert len(done.runs) == 2


def test_a_queued_integration_run_alarms_after_the_bound_not_before() -> None:
    """(c) The wait is clocked from the tick that first saw it; one alarm past the bound names it and the PR runs."""
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    busy = _run('pr/y', 'c' * 40)
    cluster.started['c' * 40] = [Started('7_0', 900.0, 7200.0)]
    _preempt([_run(INTEGRATION, 'a' * 40), busy], cluster, client, said, alarms)
    bound = forgeyield.QUEUED_ALARM_AFTER.total_seconds()
    cluster.now += bound  # exactly at the bound: still silent
    _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert alarms == [], 'no alarm before the bound'
    cluster.now += 60
    _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    (alarm,) = alarms
    assert alarm.kind == RUN
    assert 'a' * 12 in alarm.subject
    assert f'pr/y@{"c" * 12}' in alarm.body, 'it names the PR run ahead of it'


def test_an_integration_run_that_starts_clears_its_wait_clock() -> None:
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    _preempt([_run(INTEGRATION, 'a' * 40)], cluster, client, said, alarms)
    assert forgerunstate.live(REPO)[0].queued_at == cluster.now
    cluster.started['a' * 40] = [Started('8_0', 1000.0, 3600.0)]
    _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert forgerunstate.live(REPO)[0].queued_at == 0.0


def _bound() -> float:
    return forgeyield.QUEUED_ALARM_AFTER.total_seconds()


def test_the_hold_stands_past_the_bound_while_this_seats_own_pr_tasks_still_occupy() -> None:
    """P1 itself: a PR run of this seat still draining keeps the hold however long integration waits."""
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    cluster.started['c' * 40] = [Started('7_0', 900.0, 4 * _bound())]
    _preempt([_run(INTEGRATION, 'a' * 40), _run('pr/y', 'c' * 40)], cluster, client, said, alarms)
    cluster.now += 2 * _bound()
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert done.holds is not None, 'its own PR task still occupies the allocation: the hold gains something'
    assert 'outside this seat' not in alarms[-1].body
    assert f'pr/y@{"c" * 12}' in alarms[-1].body


def test_the_hold_lifts_once_no_own_task_occupies_for_the_bound_and_the_alarm_says_outside() -> None:
    """Own tasks gone and integration still waits past the bound: the seat claims PR heads again, named why."""
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    _preempt([_run(INTEGRATION, 'a' * 40), _run('pr/x', 'b' * 40)], cluster, client, said, alarms)
    assert cluster.withdrawn == ['b' * 40], 'the pending PR tasks are withdrawn at once (P1)'
    cluster.now += _bound()
    assert _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms).holds is not None, 'at the bound'
    cluster.now += 60
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert done.holds is None, 'nothing of this seat starves it: holding PR heads gains nothing'
    (alarm,) = alarms
    assert 'outside this seat' in alarm.body
    assert 'claims PR heads again' in alarm.body


def test_pr_heads_claimed_after_the_lift_are_not_withdrawn_again_unless_their_tasks_start_ahead() -> None:
    """No flapping: a lifted seat's pending PR run is left alone; one whose task starts re-arms the hold and bound."""
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    _preempt([_run(INTEGRATION, 'a' * 40)], cluster, client, said, alarms)
    cluster.now += _bound() + 60
    _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    _run('pr/z', 'e' * 40)  # claimed after the lift; its jobs pend behind integration
    for _ in range(3):
        cluster.now += 600
        done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
        assert done.holds is None
        assert 'e' * 40 in [one.sha for one in done.runs], 'it advances'
    assert cluster.withdrawn == [], 'never withdrawn for the same waiting integration run'
    cluster.started['e' * 40] = [Started('9_0', cluster.now, 600.0)]  # its own task now occupies ahead of it
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert done.holds is not None
    assert cluster.withdrawn == ['e' * 40]
    cluster.started['e' * 40] = []
    cluster.now += 60
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert done.holds is not None, 'drained this tick: still held'
    cluster.now += 60
    assert _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms).holds is not None, 'the bound runs anew'
    cluster.now += _bound() + 60
    assert _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms).holds is None


def test_a_yield_release_says_how_it_comes_back_and_requeues_by_itself() -> None:
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    _preempt([_run(INTEGRATION, 'a' * 40), _run('pr/x', 'b' * 40)], cluster, client, said, alarms)
    (release,) = [post for post in client.posts if post['state'] == 'error']
    text = release['description']
    assert text.startswith(REQUEUES), text
    assert not text.startswith(RETRYABLE), 'nothing was unreachable'
    assert 'a' * 12 in text
    assert 'starts' in text
    history = [CommitStatus('tests/base', 'error', text, '')]
    assert requeued(history, newest=False, now=datetime(2026, 12, 2, tzinfo=UTC)), 'open again without a seat asking'


def test_one_unreadable_cluster_state_stops_no_seat(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED: the state of one live run is refused; the tick advances every run, holds nothing and says why."""

    class _Refusing(_Cluster):
        def started_tasks(self, run: Run) -> Draining:
            msg = f'run state of {run.sha} is a retired shape'
            raise ValueError(msg)

    monkeypatch.setattr(forgeyield, 'load_policy', lambda _root: SimpleNamespace(integration=INTEGRATION, trunk=TRUNK))
    runs = [_run(INTEGRATION, 'a' * 40), _run('pr/t/integration', 'b' * 40)]
    alarms: list[Alarm] = []
    kept, holds = forgeyield.seat_yields(
        Path(), runs, cast('forgerunstate.Cluster', _Refusing()), client=lambda _root: cast('Client', _Client()),
        lease=HOURS6, say=lambda _line: None, alarm=alarms.append,
    )  # fmt: skip
    assert kept == runs
    assert holds is None
    assert [one.kind for one in alarms] == [RUN]
    assert 'retired shape' in alarms[0].body
