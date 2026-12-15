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
        self.withdrawn: list[str] = []
        self.cut: list[str] = []

    def withdraw(self, run: Run) -> list[str]:
        self.withdrawn.append(run.sha)
        return [one.job_id for one in self.started.get(run.sha, [])]

    def started_tasks(self, run: Run) -> Draining:
        return Draining(self.now, tuple(self.started.get(run.sha, [])))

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
    runs: list[Run], cluster: _Cluster, client: _Client, said: list[str], alarms: list[Alarm]
) -> forgeyield.Preempted:
    return forgeyield.preempt(
        runs, integration=INTEGRATION, trunk=TRUNK, cluster=cast('forgerunstate.Cluster', cluster),
        client=cast('Client', client), lease=HOURS6, say=said.append, alarm=alarms.append,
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


def test_a_drained_yielding_run_is_released_retryable_whatever_integration_does_next() -> None:
    busy = _run('pr/y', 'c' * 40)
    cluster, client, said, alarms = _Cluster(), _Client(), [], []
    cluster.started['c' * 40] = [Started('7_0', 900.0, 3600.0)]
    _preempt([_run(INTEGRATION, 'a' * 40), busy], cluster, client, said, alarms)
    cluster.started = {'a' * 40: [Started('8_0', 1000.0, 3600.0)]}  # integration started; the PR task finished
    (left,) = [one for one in forgerunstate.live(REPO) if one.ref == 'pr/y']
    done = _preempt([*forgerunstate.live(REPO)], cluster, client, said, alarms)
    assert done.holds is None
    assert [one.sha for one in done.runs] == ['a' * 40]
    assert left.yielded_to
    assert [one.sha for one in forgerunstate.live(REPO)] == ['a' * 40]
    assert client.posts[-1]['state'] == 'error'
    assert client.posts[-1]['description'].startswith(REQUEUES)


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
    assert done.holds is not None, 'drained and released this tick: still held'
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
