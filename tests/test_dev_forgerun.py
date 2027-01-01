"""THE RESUMABLE CLUSTER TICK: each serve call advances on-disk state; Slurm is the truth; only the owner renews.

The forge is a store of status posts answering the two calls a claim makes (post, list), with its own
clock; Slurm is a fake that counts submissions. A "crash" is a new tick reading the state back from disk.
"""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import inspect
import io
import json
import os
import tarfile
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from lab_commons.compute import learned, measured
from lab_commons.compute.admission import admit
from lab_commons.compute.model import Job
from lab_commons.config import CONFIG_ENV
from lab_commons.hpc import records
from lab_commons.hpc import run as hpc_run
from lab_commons.hpc.account import ClusterAccount
from lab_commons.hpc.accountcores import recorded
from lab_commons.hpc.cluster import Unreachable
from lab_commons.hpc.config import Config
from lab_commons.hpc.declared import RetiredTable
from lab_commons.hpc.grants import SESSION_ENV, Grant, Machine, Session
from lab_commons.hpc.progress import Progress
from lab_commons.hpc.run import NoRoom
from lab_commons.hpc.shell import FULL, INCREMENTAL
from lab_commons.hpc.slurm import FORGE_SESSION, Node, Quota, Snapshot, parse_usage
from lab_commons.hpc.tree import NotSubmitted

from dev_lab.dev import (
    _forgeserve_advance,
    artifactindex,
    artifactpack,
    artifactrestore,
    artifacts,
    forgecarry,
    forgerun,
    forgerunpost,
    forgerunshow,
    forgerunstate,
    forgescope,
    forgeship,
    forgeslurm,
    forgesupersede,
    forgewithdraw,
    slurmstall,
)
from dev_lab.dev.artifactfolder import FolderStore
from dev_lab.dev.artifactindex import MemberFact
from dev_lab.dev.artifactstores import RECORD_ARCHIVES, RECORD_INDEXES, manifest_of, run_id_of
from dev_lab.dev.forgealarm import LEASE, RUN, Alarm
from dev_lab.dev.forgeclaim import DONE, OPEN, REFUSED_AT_COMMIT, Claim, Work, assess
from dev_lab.dev.forgecoalesce import DRAINING
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgestatus import DESCRIPTION_LIMIT, CommitStatus
from dev_lab.dev.forgework import GITEA
from dev_lab.dev.hpcaccount import prep
from dev_lab.dev.netverb import Attempt, Diagnosis, Report
from dev_lab.dev.platformparts import ClusterPart, PartRefusal, part_context
from dev_lab.dev.producer import RETRYABLE, Owner, ProducerExit, owner_of, release_reason

SHA = 'c' * 40
NOW = datetime(2026, 10, 11, 12, tzinfo=UTC)
HOURS6 = timedelta(hours=6)
HERE = Claim('login2', 'alice', NOW + HOURS6, 'ada/alice')
OTHER_HOST = Claim('login1', 'alice', NOW + HOURS6, 'ada/alice')
BOB = Claim('login2', 'bob', NOW + HOURS6, 'ada/bob')


class _Store:
    """Every status post on one commit, ids ascending; the forge's clock is :attr:`now`."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.now = NOW
        self.refuse = False

    def add(self, state: str, description: str) -> None:
        self.posts.append(
            {'id': len(self.posts) + 1, 'context': 'tests/linux', 'status': state, 'description': description}
        )


class _Client:
    """The forge as one login sees it -- only what a claim and a release call."""

    backend = GITEA
    repo = '/api/v1/repos/o/r'
    forge = SimpleNamespace(host='f', owner='o', repo='r')

    def __init__(self, store: _Store) -> None:
        self.store = store

    @property
    def answered(self) -> str:
        return format_datetime(self.store.now, usegmt=True)

    def call(self, method: str, _path: str, body: dict[str, str] | None = None, durable: object = None) -> object:
        if method == 'POST':
            if self.store.refuse:
                attempt = Attempt(1, 403, 'forbidden', Diagnosis.FORGE_REFUSED)
                raise ForgeCallFailed(Report(('POST', _path), (attempt,), 3))
            assert body is not None
            self.store.add(body['state'], body['description'])
            return self.store.posts[-1]
        return list(self.store.posts)


class _Slurm:
    """Counts submissions; *state* is what ``hpc`` recorded on the cluster, *queue* what squeue holds."""

    def __init__(self, record: Path) -> None:
        self.recorded: list[str] = []
        self.queue: list[str] = []
        self.submits = 0
        self.done = False
        self.record = record
        self.phrase = 'queued 4/4'
        self.cancelled: list[str] = []
        self.withdrawn: list[str] = []
        self.started: list[str] = []
        self.draining = forgerunstate.Draining(0.0, ())
        self.cut: list[str] = []
        self.state_rounds: list[dict[str, Any]] = []

    def submitted(self, _run: forgerunstate.Run) -> list[str]:
        return list(self.recorded)

    def finished(self, _run: forgerunstate.Run) -> bool:
        return self.done

    def orphans(self, _run: forgerunstate.Run) -> list[str]:
        return list(self.queue)

    def submit(self, _run: forgerunstate.Run) -> list[str]:
        self.submits += 1
        self.recorded = ['4242']
        return ['4242']

    def gather(self, _run: forgerunstate.Run) -> Path | None:
        return self.record if self.done else None

    def killed(self, _run: forgerunstate.Run, _record: Path | None = None) -> tuple[forgerunstate.Killed, ...]:
        return ()

    def progress(self, _run: forgerunstate.Run) -> str:
        return self.phrase

    def rounds(self, _run: forgerunstate.Run) -> list[dict[str, Any]]:
        return list(self.state_rounds)

    def handed(self, _run: forgerunstate.Run) -> dict[str, str]:
        return {}

    def cancel(self, run: forgerunstate.Run) -> list[str]:
        self.cancelled += run.job_ids
        return list(run.job_ids)

    def withdraw(self, run: forgerunstate.Run) -> list[str]:
        self.withdrawn += run.job_ids
        return list(self.started)

    def tree(self, _run: forgerunstate.Run) -> Path:
        return self.record.parent / 'tree'

    def started_tasks(self, _run: forgerunstate.Run) -> forgerunstate.Draining:
        return self.draining

    def cancel_tasks(self, _run: forgerunstate.Run, ids: list[str]) -> list[str]:
        self.cut += ids
        self.started = [one for one in self.started if f'{one}_0' not in ids]
        return list(ids)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'home' / 'config.toml'))
    monkeypatch.setattr(forgerun, 'pyproject_at', lambda _root, _sha: '')
    monkeypatch.setattr(forgerun, 'route', lambda *_a: ())
    monkeypatch.setattr(forgerun, 'read_record', lambda _path: {'sha': SHA})
    monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: SHA)  # the run's sha is its ref's tip
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref: SHA)  # the run's sha is its ref's tip
    monkeypatch.setattr(forgesupersede, 'coalesced', lambda _root, _ref: True)
    monkeypatch.setattr(forgesupersede, '_integration', lambda _root: INTEGRATION_REF)
    return tmp_path


#: The integration branch the ``home`` fixture declares, and a PR head: NEWEST-HEAD-ONLY differs between them (D111).
INTEGRATION_REF = 'integrate/main'
PR_REF = 'pr/lane/integration'  # D558: a task's integration branch, the one landing PR head


def _start(
    tmp_path: Path, store: _Store, owner: Claim = HERE, outputs: tuple[str, ...] = (), ref: str = INTEGRATION_REF
) -> forgerunstate.Run:
    store.add('pending', owner.description())
    part = ClusterPart('https://f/o/r.git', 'tests', tmp_path / 'parts', outputs)
    return forgerun.start(Work(ref, SHA, 'linux', 'mine', owner, cluster=part), owner)


def _tick(
    store: _Store, slurm: _Slurm, *, me: Claim = HERE, alarms: list[Alarm] | None = None, root: Path | None = None
) -> forgerunstate.Run | None:
    """One serve call: read the run back from disk (a fresh process) and advance it."""
    (run,) = forgerunstate.live('https://f/o/r.git')
    return forgerun.advance(
        root or Path(),
        run,
        client=_Client(store),
        me=me,
        lease=HOURS6,
        cluster=slurm,
        say=lambda _line: None,
        alarm=(alarms if alarms is not None else []).append,
    )


def test_each_tick_advances_the_run_and_a_restart_resumes_without_resubmitting(home: Path, monkeypatch) -> None:
    store, slurm = _Store(), _Slurm(home / 'run.json.gz')
    posted: list[Path] = []
    monkeypatch.setattr(forgecarry, 'post', lambda _root, path: posted.append(path) or 'posted')
    _start(home, store)
    after = _tick(store, slurm)
    assert after is not None
    assert (after.phase, after.job_ids, slurm.submits) == (forgerunstate.SUBMITTED, ('4242',), 1)
    assert _tick(store, slurm) is not None, 'still running: the tick returns, nothing waits'
    assert slurm.submits == 1, 'a restart (state re-read from disk) resumes; it never resubmits'
    slurm.done = True
    assert _tick(store, slurm) is None, 'gathered, published, released in one tick'
    assert posted == [home / 'run.json.gz']
    assert forgerunstate.live('https://f/o/r.git') == (), 'released: the state file is gone'


def test_a_retry_round_moves_the_runs_job_ids_to_the_round_in_flight(home: Path) -> None:
    """Each tick re-reads every round's job id from the cluster; the run file never keeps its submit's.

    Measured 2026-10-12 on Ada: r0 and r1 died OUT_OF_MEMORY, r2 ran, and every tick still said
    ``running (jobs 7667160)`` -- the r0 job squeue had long forgotten -- because the run file kept the
    ids of its SUBMIT. The retries are hpc's (one per gather); each tick re-reads them from the cluster.
    """
    store, slurm = _Store(), _Slurm(home / 'r')
    _start(home, store)
    _tick(store, slurm)
    slurm.recorded = ['7667160', '7667161', '7667163']
    said: list[str] = []
    (run,) = forgerunstate.live('https://f/o/r.git')
    after = forgerun.advance(
        Path(), run, client=_Client(store), me=HERE, lease=HOURS6, cluster=slurm, say=said.append, alarm=[].append
    )
    assert after is not None
    assert after.job_ids == ('7667160', '7667161', '7667163'), 'every round, so a cancel reaches them all'
    assert forgerunstate.live('https://f/o/r.git')[0].job_ids == after.job_ids, 'and the file carries them'
    assert any('job 7667163' in line and 'round 3' in line for line in said), said


def test_a_crash_after_sbatch_adopts_the_jobs_slurm_recorded(home: Path) -> None:
    """PLANTED CONTROL: phase still ``claimed`` on disk, but hpc recorded the run -- Slurm, not the file, decides."""
    store, slurm = _Store(), _Slurm(home / 'r')
    _start(home, store)
    slurm.recorded = ['777']
    after = _tick(store, slurm)
    assert after is not None
    assert (after.phase, after.job_ids, slurm.submits) == (forgerunstate.SUBMITTED, ('777',), 0)


@pytest.mark.parametrize(('told', 'submits'), [('failure', 1), ('error', 1), ('pending', 0)])
def test_a_part_asked_again_after_it_was_told_runs_again_never_reposts_its_record(
    home: Path, monkeypatch: pytest.MonkeyPatch, told: str, submits: int
) -> None:
    """2026-12-22: ``forge request full`` on a red part posted the morning's record again; no job was submitted.

    PLANTED CONTROL: ``pending`` -- a finished run nothing was told of (a crash before its post) is adopted.
    """
    store, slurm = _Store(), _Slurm(home / 'r')
    posted: list[Path] = []
    monkeypatch.setattr(forgecarry, 'post', lambda _root, path: posted.append(path) or 'posted')
    slurm.recorded, slurm.done = ['777'], True
    store.add(told, 'what this part was last told')
    _start(home, store)
    assert _tick(store, slurm) is None, 'this cluster ends a run at once: gathered and published in one tick'
    assert posted == [home / 'r']
    assert slurm.submits == submits


def test_a_part_told_before_still_adopts_a_run_that_is_going(home: Path) -> None:
    store, slurm = _Store(), _Slurm(home / 'r')
    slurm.recorded = ['777']
    store.add('error', 'released retryable')
    _start(home, store)
    after = _tick(store, slurm)
    assert after is not None
    assert (after.job_ids, slurm.submits) == (('777',), 0)


def test_the_cluster_reads_a_run_as_finished_by_its_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run: Any = SimpleNamespace(sha='a' * 40, platform='base')
    going = {'rounds': [], 'prep_job': {'job_id': 77}}
    assert not _prep_cluster(tmp_path, monkeypatch, going).finished(run)
    assert _prep_cluster(tmp_path, monkeypatch, {**going, 'record': {}}).finished(run)


def test_orphaned_jobs_raise_an_alarm_and_are_never_resubmitted(home: Path) -> None:
    store, slurm, alarms = _Store(), _Slurm(home / 'r'), []
    _start(home, store)
    slurm.queue = ['555']
    after = _tick(store, slurm, alarms=alarms)
    assert after is not None
    assert (after.phase, slurm.submits) == (forgerunstate.CLAIMED_PHASE, 0)
    assert [a.kind for a in alarms] == [LEASE]
    assert 'scancel' in alarms[0].body


class _CrashAtSbatch(_Slurm):
    """``sbatch`` queued the jobs, then the login node died before ``hpc`` wrote the run state."""

    def submit(self, _run: forgerunstate.Run) -> list[str]:
        self.queue = ['555']
        msg = 'the login node went down mid-submit'
        raise ConnectionResetError(msg)


def test_the_submit_is_journaled_before_sbatch_so_a_crash_mid_submit_is_resumed_not_orphaned(home: Path) -> None:
    """D19: the run file says ``submitting`` BEFORE sbatch; jobs found under it are ours, cancelled and resubmitted.

    PLANTED CONTROL: :func:`test_orphaned_jobs_raise_an_alarm_and_are_never_resubmitted` -- the same jobs under a
    run never journaled as submitting still alarm and wait for a human.
    """
    store, crashing, alarms = _Store(), _CrashAtSbatch(home / 'r'), []
    _start(home, store)
    with pytest.raises(ConnectionResetError):
        _tick(store, crashing)
    (journaled,) = forgerunstate.live('https://f/o/r.git')
    assert journaled.phase == forgerunstate.SUBMITTING, 'the intent was on disk before sbatch was called'
    slurm = _Slurm(home / 'r')
    slurm.queue = list(crashing.queue)
    after = _tick(store, slurm, alarms=alarms)
    assert after is not None
    assert (after.phase, after.job_ids, slurm.submits) == (forgerunstate.SUBMITTED, ('4242',), 1)
    assert slurm.cancelled == ['555'], 'the interrupted submit is cancelled, never left running twice'
    assert alarms == [], 'no human is needed: the journal says the jobs were ours'


def test_another_login_host_of_this_account_holding_it_live_is_left_alone(home: Path) -> None:
    """ONE HOST PER ACCOUNT: flock on GPFS is not cross-host, so the idempotent state is the guard."""
    store, slurm = _Store(), _Slurm(home / 'r')
    _start(home, store, owner=OTHER_HOST)
    before = list(store.posts)
    after = _tick(store, slurm, me=HERE)
    assert after is not None
    assert after.owner == OTHER_HOST.description()
    assert (store.posts, slurm.submits) == (before, 0), 'nothing posted, nothing submitted'


def test_a_lapsed_owner_on_another_host_is_adopted_and_slurm_says_where_the_run_is(home: Path) -> None:
    """PLANTED CONTROL: the same foreign owner, its lease past by the FORGE's clock."""
    store, slurm = _Store(), _Slurm(home / 'r')
    _start(home, store, owner=OTHER_HOST)
    slurm.recorded = ['777']
    store.now = NOW + HOURS6 + timedelta(minutes=1)
    after = _tick(store, slurm, me=HERE)
    assert after is not None
    assert Claim.parse(after.owner) == dataclasses.replace(HERE, until=store.now + HOURS6)
    assert (after.job_ids, slurm.submits) == (('777',), 0)


def test_a_claim_another_owner_won_stands_the_run_down(home: Path) -> None:
    store, slurm, alarms = _Store(), _Slurm(home / 'r'), []
    _start(home, store)
    store.now = NOW + HOURS6 + timedelta(minutes=1)
    store.add('pending', dataclasses.replace(BOB, until=store.now + HOURS6).description())
    assert _tick(store, slurm, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    assert [a.kind for a in alarms] == [LEASE]
    assert slurm.submits == 0, 'a loser never produces'


def test_only_the_owner_renews_and_only_once_a_third_of_the_lease_has_passed(home: Path) -> None:
    store, slurm = _Store(), _Slurm(home / 'r')
    _start(home, store)
    _tick(store, slurm)
    posted = len(store.posts)  # the claim, then its progress: building, queued 4/4
    _tick(store, slurm)
    assert len(store.posts) == posted, 'a fresh claim with unchanged progress is not re-posted every five minutes'
    store.now = NOW + timedelta(hours=2, minutes=1)
    _tick(store, slurm)
    assert len(store.posts) == posted + 1
    renewed = dataclasses.replace(HERE, until=store.now + HOURS6, progress='queued 4/4')
    assert Claim.parse(store.posts[-1]['description']) == renewed, 'the renewal still shows the progress'


def test_a_lease_that_cannot_be_renewed_alarms_and_keeps_the_run(home: Path) -> None:
    store, slurm, alarms = _Store(), _Slurm(home / 'r'), []
    _start(home, store)
    store.now, store.refuse = NOW + timedelta(hours=3), True
    after = _tick(store, slurm, alarms=alarms)
    assert after is not None
    assert after.phase == forgerunstate.CLAIMED_PHASE
    assert [a.kind for a in alarms] == [LEASE]
    assert slurm.submits == 0


def test_an_inconclusive_record_is_released_never_posted(home: Path, monkeypatch) -> None:
    store, slurm = _Store(), _Slurm(home / 'r')
    slurm.done = True

    def refuse(_root: Path, _path: Path) -> str:
        msg = 'INCONCLUSIVE: 3 lost'
        raise PartRefusal(msg)

    routed: list[object] = []
    monkeypatch.setattr(forgecarry, 'post', refuse)
    monkeypatch.setattr(forgerun, 'route', lambda _client, record, _areas: routed.append(record) or ())
    _start(home, store)
    assert _tick(store, slurm) is None
    assert (store.posts[-1]['status'], store.posts[-1]['description']) == (
        'error',
        release_reason(ProducerExit.PART_REFUSED, outage=None, detail=': INCONCLUSIVE: 3 lost'),
    ), 'W5 (dev-lab#644): a part refusal is its own class, requeued by it'
    assert routed == [{'sha': SHA}], 'its reported reds are real reds: an inconclusive record is still routed'


def test_a_failed_build_is_released_inconclusive_naming_its_log(home: Path) -> None:
    """Live 2026-10-11 (a consumer's part): a native build lacking cmake submitted nothing and was released FAIL.

    PLANTED CONTROL: the same tick with a build that succeeds submits and keeps the run.
    """
    log = 'log=/ci/native/k.log'

    class _Unbuilt(_Slurm):
        def submit(self, _run: forgerunstate.Run) -> list[str]:
            msg = f'the build for {SHA[:12]} failed on h, nothing was submitted; {log}\ncmake not found'
            raise NotSubmitted(msg)

    store = _Store()
    _start(home, store)
    assert _tick(store, _Unbuilt(home / 'r')) is None, 'released and dropped'
    assert (store.posts[-1]['status'], store.posts[-1]['description']) == (
        'error',
        release_reason(ProducerExit.INCONCLUSIVE, outage=None).replace(' class=', f' {log} (look nativelog) class='),
    )
    assert forgerunstate.live('https://f/o/r.git') == ()
    _start(home, store)
    assert _tick(store, _Slurm(home / 'r')).phase == forgerunstate.SUBMITTED


def test_a_part_nothing_was_submitted_for_is_released_naming_the_part_and_the_cause(home: Path) -> None:
    """Live 2026-11-28 (a consumer's tests/cargo): every release read ``inconclusive (exit 3) -- no part``.

    The prep job collected nothing for the part and said so; the release dropped that sentence because it held no
    ``log=`` word, so the requeue livelock named neither the part nor its cause (every-wall-teaches).

    PLANTED CONTROL: :func:`test_a_failed_build_is_released_inconclusive_naming_its_log` -- a cause carrying a log
    keeps naming it.
    """
    cause = 'nothing collected under tests in /runs/t: no test id matches the part'

    class _Empty(_Slurm):
        def submit(self, _run: forgerunstate.Run) -> list[str]:
            raise NotSubmitted(cause)

    store = _Store()
    _start(home, store)
    assert _tick(store, _Empty(home / 'r')) is None, 'released and dropped'
    description = store.posts[-1]['description']
    assert 'no part: not submitted -- nothing collected under tests' in description, description
    assert owner_of('error', description) is Owner.ENVIRONMENT, 'the class field survives the status cut'


def test_a_host_with_no_room_releases_the_part_open_never_inconclusive(home: Path) -> None:
    """A host with no room releases its part RETRYABLE: no room is a fact about the HOST, not the sha.

    Live 2026-10-16 (a consumer's base part): the release read ``released: inconclusive``, the part was
    never claimed again, and the sha got no verdict.

    PLANTED CONTROL: :func:`test_a_failed_build_is_released_inconclusive_naming_its_log` -- a run that
    built nothing for its own reasons is still released inconclusive.
    """

    class _Full(_Slurm):
        def submit(self, _run: forgerunstate.Run) -> list[str]:
            msg = 'h has no headroom now for one task of 1 CPU and 352.2 GB'
            raise NoRoom(msg)

    store = _Store()
    _start(home, store)
    assert _tick(store, _Full(home / 'r')) is None, 'released and dropped'
    post = store.posts[-1]
    assert post['status'] == 'error'
    assert post['description'].startswith(RETRYABLE), post['description']
    assert 'inconclusive' not in post['description']
    assert forgerunstate.live('https://f/o/r.git') == ()
    released = CommitStatus(context=part_context('tests'), state='error', description=post['description'], url='')
    assert assess([released], part_context('tests'), me=HERE, now=NOW)[0] == OPEN, 'claimable by any host again'


#: A live schema-1 run as Ada held it (2026-10-17, account sanitized): an in-code value, never a tracked data file (H2).
SCHEMA_1: dict[str, Any] = {
    'repo_url': 'https://forge.example/lab/consumer.git',
    'sha': 'c4b6bfd37f235761a21c79390ff1cf218c88cf98',
    'ref': 'feat/optimization',
    'collect': 'tests',
    'output': '/shared/home/alice/src/consumer/output/logs/26/10/17/parts/c4b6bfd37f235761a21c79390ff1cf218c88cf98',
    'owner': 'claim machine=login1 login=alice until=2026-10-17T20:10:45Z hpc=site-ada/alice',
    'phase': 'submitted',
    'job_ids': ['7715287', '7716448'],
    'record': '',
    'platform': 'base',
    'scope': 'full',
    'outputs': [],
    'artifact': '',
    'schema': 1,
    'progress': 'running 3/17 done 8/17',
}


def _plant_schema_1() -> dict[str, Any]:
    """A live schema-1 run as Ada held it (2026-10-17, account sanitized), planted in this home's forge-runs/."""
    raw = dict(SCHEMA_1)
    forgerunstate.directory().mkdir(parents=True, exist_ok=True)
    repo = hashlib.sha256(raw['repo_url'].encode('utf-8')).hexdigest()[:12]
    name = f'{repo}-{raw["sha"]}-{raw["platform"]}-{raw["scope"]}.json'
    (forgerunstate.directory() / name).write_text(json.dumps(raw, indent=2), encoding='utf-8')
    return raw


@pytest.mark.usefixtures('home')
def test_a_live_schema_1_run_is_refused_by_name_with_the_remedy_and_left_in_place() -> None:
    """FORMATS-MIGRATE-ONCE: an older schema is never read; the file is named, its remedy given, and kept."""
    raw = _plant_schema_1()
    (path,) = forgerunstate.directory().glob('*.json')
    with pytest.raises(forgerunstate.ForeignSchema, match=r'schema 1.*squeue --me'):
        forgerunstate.live(raw['repo_url'])
    assert json.loads(path.read_text(encoding='utf-8')) == raw, 'a refused file is not rewritten'


def test_a_new_run_has_no_job_alias(home: Path) -> None:
    """PLANTED CONTROL for the alias: only an upgraded run's jobs may bear the old name."""
    assert _start(home, _Store()).job_aliases == ()


def test_a_live_run_of_an_unknown_schema_is_refused_with_the_remedy(home: Path) -> None:
    """PLANTED CONTROL: the same file at this schema is read."""
    store = _Store()
    run = _start(home, store)
    assert forgerunstate.live(run.repo_url) == (run,)
    (path,) = forgerunstate.directory().glob('*.json')
    path.write_text(json.dumps({**json.loads(path.read_text(encoding='utf-8')), 'schema': 0}), encoding='utf-8')
    with pytest.raises(forgerunstate.ForeignSchema, match=r'schema 0.*squeue --me'):
        forgerunstate.live(run.repo_url)


def test_one_refused_run_is_skipped_and_named_the_rest_are_read(home: Path) -> None:
    """A tick must not die on one bad file: with *refused* given, it hears the refusal and gets the other runs."""
    store = _Store()
    run = _start(home, store)
    bad = forgerunstate.save(dataclasses.replace(run, sha='d' * 40))
    bad.write_text(json.dumps({**json.loads(bad.read_text(encoding='utf-8')), 'schema': 99}), encoding='utf-8')
    heard: list[str] = []
    assert forgerunstate.live(run.repo_url, refused=heard.append) == (run,)
    assert len(heard) == 1
    assert 'schema 99' in heard[0]


def test_the_state_is_keyed_by_repo_sha_platform_and_scope(home: Path) -> None:
    store = _Store()
    run = _start(home, store)
    other = dataclasses.replace(run, repo_url='https://f/o/other.git')
    forgerunstate.save(other)
    assert forgerunstate.live(run.repo_url) == (run,)
    assert forgerunstate.live(other.repo_url) == (other,)
    assert len(list(forgerunstate.directory().glob('*.json'))) == 2


def _progress(store: _Store) -> list[str]:
    return [found.progress for post in store.posts if (found := Claim.parse(post['description'])) and found.progress]


def test_a_run_in_flight_shows_its_progress_on_the_forge_and_a_repeat_posts_nothing(home: Path) -> None:
    """Any machine reading the claim sees where the run is. PLANTED CONTROL: an unchanged phrase is not re-posted."""
    store, slurm = _Store(), _Slurm(home / 'r')
    _start(home, store)
    _tick(store, slurm)
    assert _progress(store) == ['building', 'queued 4/4']
    _tick(store, slurm)
    assert _progress(store) == ['building', 'queued 4/4'], 'the same progress is not posted twice'
    slurm.phrase = 'running 3/4 done 1/4'
    _tick(store, slurm)
    assert _progress(store)[-1] == 'running 3/4 done 1/4'
    latest = Claim.parse(store.posts[-1]['description'])
    assert latest is not None
    assert latest.same_owner(HERE), 'progress never changes who owns the claim'


def test_progress_text_reads_the_slurm_counts() -> None:
    assert forgeslurm.progress_text(Progress('s', '1', 4, pending=4)) == 'queued 4/4'
    assert forgeslurm.progress_text(Progress('s', '1', 4, pending=1, running=2)) == 'running 2/4 done 1/4'
    assert forgeslurm.progress_text(Progress('s', '1', 4, finished=True)) == 'gathering'


def test_a_long_progress_is_cut_to_what_every_forge_stores() -> None:
    long = dataclasses.replace(HERE, progress='x' * 300)
    assert len(long.description()) == DESCRIPTION_LIMIT
    assert Claim.parse(long.description()) is not None


def _shipping(home: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, _Slurm]:
    """A real record and work tree, a ``folder`` large store, and the archive just over its 1 MB threshold."""
    monkeypatch.setattr(forgerun, 'read_record', records.read_record)
    monkeypatch.setattr(forgeship, 'forge_from_remote', lambda _root: SimpleNamespace(repo='r'))
    big, root = home / 'big', home / 'repo'
    root.mkdir()
    table = f'[tool.dev_lab.integrator]\nintegration = "{INTEGRATION_REF}"\n'  # declared first: tests append to it
    table += f'[tool.lab_commons.artefacts]\nbackend = "folder"\nremote = "{big.as_posix()}"\nthreshold = "1 MiB"\n'
    table += 'member_index_max_members = 100\nmember_index_max = "65536 B"\nmember_index_max_path = "4096 B"\n'
    (root / 'pyproject.toml').write_text(table, encoding='utf-8')
    record = records.write_record({'sha': SHA, 'platform': 'linux', 'req': 'r1', 'cells': {}}, home / 'gathered')
    tree = record.parent / 'tree'
    (tree / 'fields').mkdir(parents=True)
    (tree / 'fields' / 'b.h5').write_bytes(os.urandom(2 << 20))  # 2 MB incompressible
    (tree / 'undeclared.log').write_bytes(b'never uploaded')
    slurm = _Slurm(record)
    slurm.done = True
    return root, big, slurm


def test_declared_outputs_are_stored_and_named_in_the_record_before_it_is_posted(home: Path, monkeypatch) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    posted: list[Path] = []
    monkeypatch.setattr(forgecarry, 'post', lambda _root, path: posted.append(path) or 'posted')
    store = _Store()
    _start(home, store, outputs=('fields/*.h5',))
    assert _tick(store, slurm, root=root) is None
    (entry,) = records.read_record(posted[0])[RECORD_ARCHIVES]
    (ref,) = FolderStore(big, 'r').list(None)
    assert entry == manifest_of(ref)
    assert ref.backend == 'folder'
    index = records.read_record(posted[0])[RECORD_INDEXES]
    assert index == {ref.sha256: {'schema': 'lab-commons-members-v1', 'members': [_b_member(slurm)]}}
    assert artifacts.parsed_run_id(run_id_of(ref))['account'] == 'alice', "the claim owner's cluster account writes it"
    fetched = FolderStore(big, 'r').get(ref, home / 'fetched')
    with tarfile.open(fileobj=io.BytesIO(fetched.read_bytes())) as tar:
        assert tar.getnames() == ['fields/b.h5'], 'only the declared output; undeclared.log stays on the cluster'


def _b_member(slurm: _Slurm) -> dict[str, object]:
    data = (slurm.record.parent / 'tree' / 'fields' / 'b.h5').read_bytes()
    return {
        'path': 'fields/b.h5',
        'type': 'file',
        'logical_bytes': len(data),
        'sha256': hashlib.sha256(data).hexdigest(),
    }


def _posting(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    posted: list[Path] = []
    monkeypatch.setattr(forgecarry, 'post', lambda _root, path: posted.append(path) or 'posted')
    return posted


def _policy(root: Path, text: str) -> None:
    with (root / 'pyproject.toml').open('a', encoding='utf-8') as stream:
        stream.write(text)


@pytest.mark.parametrize(('entries', 'payload'), [(2, 2 << 20), (3, (2 << 20) - 1)])
def test_shipping_budget_refuses_before_archive_store_or_post(
    home: Path, monkeypatch: pytest.MonkeyPatch, entries: int, payload: int
) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    _policy(root, f'expanded_output_max_entries = {entries}\nexpanded_output_max = "{payload} B"\n')
    posted = _posting(monkeypatch)
    store = _Store()
    run = _start(home, store, outputs=('fields/*.h5',))
    alarms: list[Alarm] = []
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == (), 'terminal: an unchanged oversized output is never retried'
    assert store.posts[-1]['status'] == 'error'
    assert 'output budget refused' in store.posts[-1]['description']
    assert [a.kind for a in alarms] == [forgerun.RUN]
    assert posted == []
    assert not big.exists()
    assert list(Path(run.output).glob(f'*{artifacts.ARCHIVE}')) == []


def test_shipping_exact_expanded_budget_keeps_reference_contract(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL for the budget refusal above: the exact footprint ships, its Ref unchanged."""
    root, big, slurm = _shipping(home, monkeypatch)
    _policy(root, f'expanded_output_max_entries = 3\nexpanded_output_max = "{2 << 20} B"\n')
    posted = _posting(monkeypatch)
    store = _Store()
    _start(home, store, outputs=('fields/*.h5',))
    assert _tick(store, slurm, root=root) is None
    (entry,) = records.read_record(posted[0])[RECORD_ARCHIVES]
    (ref,) = FolderStore(big, 'r').list(None)
    assert entry == manifest_of(ref)
    assert set(entry) == {'backend', 'ref', 'bytes', 'sha256'}


def test_store_filesystem_failure_remains_live_and_unpublished(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    big.write_bytes(b'not a store directory')
    posted = _posting(monkeypatch)
    store = _Store()
    run = _start(home, store, outputs=('fields/*.h5',))
    alarms: list[Alarm] = []
    with pytest.raises(OSError, match='big'):
        _tick(store, slurm, root=root, alarms=alarms)
    assert len(forgerunstate.live('https://f/o/r.git')) == 1, 'a store failure is not a budget failure: it retries'
    assert posted == []
    assert alarms == []
    big.unlink()  # remove only this test's deliberate obstruction, then actually retry
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    (entry,) = records.read_record(posted[0])[RECORD_ARCHIVES]
    (ref,) = FolderStore(big, 'r').list(None)
    assert entry == manifest_of(ref)
    assert list(Path(run.output).glob(f'*{artifacts.ARCHIVE}')) == [], 'the packed archive is never left behind'
    assert alarms == []


@pytest.mark.parametrize('delta', [0, -1])
def test_member_index_budget_matches_actual_record_value_bytes(
    home: Path, monkeypatch: pytest.MonkeyPatch, delta: int
) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    expected = {'0' * 64: {'schema': 'lab-commons-members-v1', 'members': [_b_member(slurm)]}}
    exact = len(json.dumps(expected, sort_keys=True, ensure_ascii=True).encode())
    policy = root / 'pyproject.toml'
    policy.write_text(
        '\n'.join(
            f'member_index_max = "{exact + delta} B"' if line.startswith('member_index_max =') else line
            for line in policy.read_text(encoding='utf-8').splitlines()
        ),
        encoding='utf-8',
    )
    posted = _posting(monkeypatch)
    store = _Store()
    _start(home, store, outputs=('fields/*.h5',))
    alarms: list[Alarm] = []
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    if delta:
        assert posted == []
        assert not big.exists()
        assert len(alarms) == 1
        assert 'output budget refused' in store.posts[-1]['description']
    else:
        actual = records.read_record(posted[0])[RECORD_INDEXES]
        assert len(json.dumps(actual, sort_keys=True, ensure_ascii=True).encode()) == exact
        assert alarms == []


def test_real_shipment_record_catalogue_and_selection_need_no_archive(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    posted = _posting(monkeypatch)
    store = _Store()
    _start(home, store, outputs=('fields/*.h5',))
    assert _tick(store, slurm, root=root) is None
    digest = hashlib.sha256(posted[0].read_bytes()).hexdigest()
    record = records.read_record(
        posted[0], max_compressed_bytes=65536, max_decompressed_bytes=262144, expected_sha256=digest
    )
    ref = artifacts.ref_of_entry(record[RECORD_ARCHIVES][0])
    (big / ref.ref).unlink()  # a catalogue is an index declaration, never an archive verification
    _policy(
        root,
        'record_max_compressed = "65536 B"\nrecord_max_decompressed = "262144 B"\n'
        f'expanded_output_max_entries = 3\nexpanded_output_max = "{2 << 20} B"\n',
    )
    b = _b_member(slurm)
    fact = MemberFact('fields/b.h5', cast('int', b['logical_bytes']), cast('str', b['sha256']))
    selected = artifacts.query_members(
        root, posted[0], ref, ['fields/b.h5'], case_sensitive=False, expected_sha256=digest
    )
    assert selected == (fact,)
    members = artifactindex.catalogue(record, ref, max_members=100, max_index_bytes=65536, max_path_bytes=4096)
    assert members == (fact,)
    assert (
        artifactindex.select_members(
            members, ['fields/b.h5'], max_entries=3, max_bytes=2 << 20, max_path_bytes=4096, case_sensitive=False
        )
        == members
    )


def _ship_for_recovery(home: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path, Path]:
    root, big, slurm = _shipping(home, monkeypatch)
    tree = slurm.record.parent / 'tree'
    (tree / 'fields' / 'zero.h5').write_bytes(b'')
    _policy(
        root,
        'record_max_compressed = "65536 B"\nrecord_max_decompressed = "262144 B"\n'
        'expanded_output_max_entries = 6\nexpanded_output_max = "3145728 B"\n',
    )
    posted = _posting(monkeypatch)
    status = _Store()  # forge status transport only; archive I/O is the real FolderStore
    _start(home, status, outputs=('fields/*.h5',))
    assert _tick(status, slurm, root=root) is None
    (record_path,) = posted
    return root, big, tree, record_path


@pytest.mark.parametrize('corrupt', ['', 'stored', 'retrieved'])
def test_real_shipment_record_query_fetch_and_selective_materialization(
    home: Path, monkeypatch: pytest.MonkeyPatch, corrupt: str
) -> None:
    root, big, tree, record_path = _ship_for_recovery(home, monkeypatch)
    record_bytes = record_path.read_bytes()
    record_sha = hashlib.sha256(record_bytes).hexdigest()
    config = artifacts.load_config(root)
    record = records.read_record(
        record_path,
        max_compressed_bytes=config.record_max_compressed,
        max_decompressed_bytes=config.record_max_decompressed,
        expected_sha256=record_sha,
    )
    (declaration,) = record[RECORD_ARCHIVES]
    ref = artifacts.ref_of_entry(declaration)
    limits = {
        'max_members': cast('int', config.member_index_max_members),
        'max_index_bytes': cast('int', config.member_index_max),
        'max_path_bytes': cast('int', config.member_index_max_path),
    }
    complete = artifactindex.catalogue(record, ref, **limits)
    selected = artifacts.query_members(
        root, record_path, ref, ['fields/b.h5'], case_sensitive=False, expected_sha256=record_sha
    )
    assert len(complete) == 2
    assert selected == tuple(member for member in complete if member.path == 'fields/b.h5')
    destination = home / 'materialization'
    destination.mkdir()
    stored = big / ref.ref
    store = FolderStore(big, 'r')
    if corrupt == 'stored':
        with stored.open('r+b') as stream:
            stream.write(b'corrupt')
        with pytest.raises(artifacts.ArtifactRefused, match='sha256'):
            store.get(ref, home / 'download')
    else:
        fetched = store.get(ref, home / 'download')
        assert fetched.stat().st_size == ref.bytes
        assert hashlib.sha256(fetched.read_bytes()).hexdigest() == ref.sha256
        if corrupt == 'retrieved':
            with fetched.open('r+b') as stream:
                stream.write(b'corrupt')
        options = dict(
            limits,
            max_compressed_bytes=ref.bytes,
            max_metadata_bytes=4096,
            max_uncompressed_bytes=4 << 20,
            max_entries=cast('int', config.expanded_output_max_entries),
            max_bytes=cast('int', config.expanded_output_max),
        )
        if corrupt:
            with pytest.raises(artifacts.ArtifactRefused, match='authentication'):
                artifactrestore.materialize_newpack_archive(
                    fetched, ref, complete, ['fields/b.h5'], destination, case_sensitive=False, **options
                )
        else:
            recovered = artifactrestore.materialize_newpack_archive(
                fetched, ref, complete, ['fields/b.h5'], destination, case_sensitive=False, **options
            )
            assert (recovered / selected[0].path).read_bytes() == (tree / 'fields' / 'b.h5').read_bytes()
            assert not (recovered / 'fields' / 'zero.h5').exists()
            receipt = json.loads((recovered / 'materialization-complete.json').read_bytes())
            assert receipt == {
                'schema': 'lab-commons-materialized-v1',
                'archive': manifest_of(ref),
                'selected_paths': ['fields/b.h5'],
            }
            assert hashlib.sha256(stored.read_bytes()).hexdigest() == ref.sha256
    if corrupt:
        assert list(destination.iterdir()) == []
    assert record_path.read_bytes() == record_bytes
    assert stored.is_file()
    assert (tree / 'fields' / 'b.h5').stat().st_size == 2 << 20
    assert (tree / 'fields' / 'zero.h5').is_file()


def test_shipment_refuses_archive_changed_at_external_store_boundary(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    posted = _posting(monkeypatch)

    def metadata_after_archive_mutation(_root: Path) -> SimpleNamespace:
        (archive,) = (home / 'parts').rglob(f'*{artifacts.ARCHIVE}')
        archive.write_bytes(b'y' * (2 << 20))
        return SimpleNamespace(repo='r')

    monkeypatch.setattr(forgeship, 'forge_from_remote', metadata_after_archive_mutation)
    store = _Store()
    _start(home, store, outputs=('fields/*.h5',))
    alarms: list[Alarm] = []
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    assert posted == []
    assert forgerunstate.live('https://f/o/r.git') == ()
    assert len(alarms) == 1
    assert 'output integrity refused' in store.posts[-1]['description']
    assert len(FolderStore(big, 'r').list(None)) == 1


def test_shipment_source_identity_change_is_terminal_integrity(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    source = slurm.record.parent / 'tree' / 'fields' / 'b.h5'
    original = artifactpack._HashingReader.read
    changed: list[bool] = []

    def drifting(self: artifactpack._HashingReader, size: int = -1) -> bytes:
        if not changed:
            changed.append(True)
            before = source.stat()
            with source.open('r+b') as stream:
                stream.write(b'changed-source')
            os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns + 10**9))
        return original(self, size)

    monkeypatch.setattr(artifactpack._HashingReader, 'read', drifting)
    posted = _posting(monkeypatch)
    store = _Store()
    _start(home, store, outputs=('fields/*.h5',))
    alarms: list[Alarm] = []
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    assert posted == []
    assert len(alarms) == 1
    assert 'output integrity refused' in store.posts[-1]['description']
    assert not big.exists()


@pytest.mark.parametrize('missing', ['all', 'member_index_max_members', 'member_index_max', 'member_index_max_path'])
def test_shipping_requires_explicit_member_index_policy(
    home: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    policy = root / 'pyproject.toml'
    prefix = 'member_index_' if missing == 'all' else f'{missing} ='
    kept = [line for line in policy.read_text(encoding='utf-8').splitlines() if not line.startswith(prefix)]
    policy.write_text('\n'.join(kept), encoding='utf-8')
    posted = _posting(monkeypatch)
    store = _Store()
    _start(home, store, outputs=('fields/*.h5',))
    alarms: list[Alarm] = []
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    assert posted == []
    assert not big.exists()
    assert len(alarms) == 1
    assert 'budget refused' in store.posts[-1]['description']


@pytest.mark.parametrize(
    ('name', 'value'),
    [('member_index_max_members', 'true'), ('member_index_max_members', '0'), ('expanded_output_max_entries', 'true')],
)
def test_invalid_output_budget_policy_is_terminal(
    home: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    policy = root / 'pyproject.toml'
    lines = [line for line in policy.read_text(encoding='utf-8').splitlines() if not line.startswith(name)]
    policy.write_text('\n'.join([*lines, f'{name} = {value}']), encoding='utf-8')
    posted = _posting(monkeypatch)
    store = _Store()
    run = _start(home, store, outputs=('fields/*.h5',))
    alarms: list[Alarm] = []
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    assert posted == []
    assert not big.exists()
    assert list(Path(run.output).glob(f'*{artifacts.ARCHIVE}')) == []
    assert len(alarms) == 1
    assert 'output budget refused' in store.posts[-1]['description']


def test_planted_control_nothing_declared_stores_nothing(home: Path, monkeypatch) -> None:
    root, big, slurm = _shipping(home, monkeypatch)
    posted: list[Path] = []
    monkeypatch.setattr(forgecarry, 'post', lambda _root, path: posted.append(path) or 'posted')
    store = _Store()
    _start(home, store)
    assert _tick(store, slurm, root=root) is None
    assert RECORD_ARCHIVES not in records.read_record(posted[0])
    assert not big.exists()


def test_a_missing_declared_output_fails_the_run_loudly(home: Path, monkeypatch) -> None:
    root, _big, slurm = _shipping(home, monkeypatch)
    posted: list[Path] = []
    monkeypatch.setattr(forgecarry, 'post', lambda _root, path: posted.append(path) or 'posted')
    store, alarms = _Store(), []
    _start(home, store, outputs=('fields/*.h5', 'fields/*.vtu'))
    assert _tick(store, slurm, root=root, alarms=alarms) is None
    assert posted == [], 'a run missing a declared output never posts a part'
    assert store.posts[-1]['status'] == 'error'
    assert 'fields/*.vtu' in store.posts[-1]['description']
    assert [a.kind for a in alarms] == [forgerun.RUN]
    assert forgerunstate.live('https://f/o/r.git') == ()


def test_a_started_run_produces_the_part_it_claimed(home: Path) -> None:
    """A cluster claims any need-set it has (base, linux, ...); its run posts THAT part, never a fixed one."""
    part = ClusterPart('https://f/o/r.git', 'tests', home / 'parts')
    run = forgerun.start(Work('integrate/main', SHA, 'linux+matlab', 'mine', HERE, cluster=part), HERE)
    assert run.platform == 'linux+matlab'
    assert forgerun.start(Work('integrate/main', SHA, 'base', 'mine', HERE, cluster=part), HERE).platform == 'base'


def test_an_orphan_array_is_named_by_its_own_job_id_never_its_pending_range(tmp_path: Path) -> None:
    """``squeue -o %i`` spells a pending array ``7683032_[12-68%1]``; scancel refuses it and the tick died.

    PLANTED CONTROL: the runner answers only the ``%F`` query; a ``%i`` query would get the range back.
    """
    asked: list[str] = []

    def runner(command: str, _stdin: object) -> str:
        asked.append(command)
        return '7683032 7683032 7683040' if command.endswith('-o %F') else '7683032_[12-68%1]'

    machine: Any = SimpleNamespace(grants=[object()])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _grant: runner)
    run: Any = SimpleNamespace(sha='a' * 40, platform='base', job_aliases=())
    assert cluster.orphans(run) == ['7683032', '7683040']
    assert asked == [f'squeue -h --me -n run-{"a" * 12}-base -o %F']


def test_an_upgraded_runs_jobs_are_found_under_their_old_name_too(tmp_path: Path) -> None:
    """Jobs a schema-1 tool sbatched are named ``run-<sha12>``: squeue asks for both names."""
    asked: list[str] = []

    def runner(command: str, _stdin: object) -> str:
        asked.append(command)
        return '7716448'

    machine: Any = SimpleNamespace(grants=[object()])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _grant: runner)
    run: Any = SimpleNamespace(sha='a' * 40, platform='base', job_aliases=(f'run-{"a" * 12}',))
    assert cluster.orphans(run) == ['7716448']
    assert asked == [f'squeue -h --me -n run-{"a" * 12}-base,run-{"a" * 12} -o %F']


def test_a_run_held_by_an_account_limit_is_cancelled_returned_and_nothing_learned(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measured 2026-10-16: 52 tasks of 352 GB pended an hour on ``AssocGrpMemLimit``, 0 running, on one host.

    The gather cancels the array and raises :class:`NoRoom` -- the retryable release path -- so a host with
    headroom takes it. A limit is CONTENTION, never a need: learning its ask ratcheted Ada's base row to the
    whole 360 GB ceiling (2026-11-08), so nothing is learned. PLANTED CONTROL: pending for priority is kept.
    """
    asked: list[str] = []

    def runner(command: str, _stdin: object) -> str:
        asked.append(command)
        return ''

    held = Progress('a' * 40, '7', 52, pending=52, reasons=('AssocGrpMemLimit',), pending_minutes=59.0)
    monkeypatch.setattr(forgeslurm, 'settle', lambda *_a, **_k: forgeslurm.PENDING)
    monkeypatch.setattr(forgeslurm, 'where', lambda *_a, **_k: held)
    state = {'rounds': [{'job_ids': ['7'], 'mem_mb': 360658}]}
    monkeypatch.setattr(forgeslurm, 'load_state', lambda *_a: (state, runner))
    monkeypatch.setattr(hpc_run, 'load_state', lambda *_a: (state, runner))  # the one cancel path reads it there
    machine: Any = SimpleNamespace(grants=[SimpleNamespace(account=('h', 'u'))])
    cluster = forgeslurm.SlurmCluster(home, machine, Config(), lambda _grant: runner)
    run: Any = SimpleNamespace(
        job_aliases=(), sha='a' * 40, output=str(home), repo_url='https://f/o/r.git', platform='base', job_ids=()
    )
    with pytest.raises(NoRoom, match='AssocGrpMemLimit'):
        cluster.gather(run)
    assert any(command.startswith('scancel 7') for command in asked), asked
    assert learned.learned('https://f/o/r.git').get('runs', {}) == {}, 'contention writes no floor'
    monkeypatch.setattr(forgeslurm, 'where', lambda *_a, **_k: dataclasses.replace(held, reasons=('Priority',)))
    assert cluster.gather(run) is None


class _Unrecorded(_Slurm):
    """Its jobs ended without writing a record: every gather says so."""

    def gather(self, run: forgerunstate.Run) -> Path | None:
        msg = f'the run of {run.sha[:12]} ended without a record in /out'
        raise forgerunstate.Unrecorded(msg)


def _submitted_run(home: Path, store: _Store, slurm: _Slurm, ref: str = INTEGRATION_REF) -> None:
    _start(home, store, ref=ref)
    assert _tick(store, slurm).phase == forgerunstate.SUBMITTED


def test_a_run_that_ended_without_a_record_settles_once_and_never_re_alarms(home: Path) -> None:
    """Ada 2026-10-17: femm of 59ad34a6657d alarmed "ended without a record" every tick, forever.

    The run settles: released with the reason on record, its file dropped, ONE alarm. PLANTED CONTROL: a
    run still running is kept and raises nothing.
    """
    store, alarms = _Store(), []
    _submitted_run(home, store, _Slurm(home / 'r'))
    running = _Slurm(home / 'r')
    running.recorded = ['4242']
    assert _tick(store, running, alarms=alarms) is not None
    assert alarms == []
    ended = _Unrecorded(home / 'r')
    ended.recorded = ['4242']
    assert _tick(store, ended, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == (), 'settled: the next tick has nothing to re-alarm'
    assert [a.kind for a in alarms] == [RUN]
    post = store.posts[-1]
    assert post['status'] == 'error'
    assert post['description'].startswith(
        release_reason(ProducerExit.INCONCLUSIVE, outage=None).removesuffix(' class=environment')
    ), post['description']
    assert owner_of('error', post['description']) is Owner.ENVIRONMENT


def test_a_run_whose_own_sha_refuses_to_publish_settles_once_and_a_transient_failure_is_retried(
    home: Path, monkeypatch
) -> None:
    """Ada 2026-10-30: adb3e21b88e2 held ``publishing`` every tick, alarming "cannot advance".

    Its tree declares a table this kit retired, which it refuses. That is fixed AT THE SHA: no retry
    can publish it, so the run settles -- released inconclusive naming the cause, dropped, one alarm.
    PLANTED CONTROL: a transient publish failure (the forge unreachable) keeps the run for the next tick.
    """
    store, slurm = _Store(), _Slurm(home / 'r')
    slurm.done = True

    def unreachable(_root: Path, _sha: str) -> str:
        msg = 'forge unreachable'
        raise OSError(msg)

    monkeypatch.setattr(forgerun, 'pyproject_at', unreachable)
    _start(home, store)
    with pytest.raises(OSError, match='unreachable'):
        _tick(store, slurm)
    (kept,) = forgerunstate.live('https://f/o/r.git')
    assert kept.phase == forgerunstate.GATHERED, 'a transient failure leaves the run to be retried'

    cause = 'a retired table: declare it under its new namespace'

    def retired(_root: Path, _sha: str) -> str:
        raise RetiredTable(cause)

    alarms: list[Alarm] = []
    monkeypatch.setattr(forgerun, 'pyproject_at', retired)
    assert _tick(store, slurm, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == (), 'settled: the host is free'
    assert [a.kind for a in alarms] == [RUN]
    post = store.posts[-1]
    assert post['status'] == 'error'
    assert post['description'].startswith(
        release_reason(ProducerExit.INCONCLUSIVE, outage=None).removesuffix(' class=environment')
    ), post['description']
    assert owner_of('error', post['description']) is Owner.ENVIRONMENT
    assert cause in post['description']


def test_a_run_whose_part_was_never_submitted_is_released_claimable_while_its_sha_is_the_tip(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-fix femm run read base's state as its own: phase ``submitted``, no state and no job of its part.

    Still the ref's tip, it is released RETRYABLE -- any host claims it afresh. PLANTED CONTROL: the same
    run once the ref moved on is settled as superseded, which no host claims again.
    """
    for tip, open_again in ((SHA, True), ('d' * 40, False)):
        monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: SHA)  # submitted while it was the tip
        monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref: SHA)  # submitted while it was the tip
        store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
        _submitted_run(home, store, slurm)
        monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref, tip=tip: tip)
        monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref, tip=tip: tip)
        slurm.recorded = []  # the part's state.json never existed: the ids were another part's
        assert _tick(store, slurm, alarms=alarms) is None
        assert forgerunstate.live('https://f/o/r.git') == ()
        assert [a.kind for a in alarms] == [RUN]
        post = store.posts[-1]
        assert post['status'] == 'error'
        released = CommitStatus(context=part_context('tests'), state='error', description=post['description'], url='')
        state = assess([released], part_context('tests'), me=HERE, now=NOW)[0]
        assert (state == OPEN) is open_again, post['description']
        assert ('superseded' in post['description']) is not open_again


@pytest.mark.parametrize(
    'case',
    [
        ('d' * 40, False, True, True),  # a newer sha queued, nothing of this run started: its slot goes to the tip
        ('d' * 40, True, True, True),  # STARTED: pending withdrawn, the started task drains (ruling 2026-10-22)
        (SHA, True, True, False),  # PLANTED CONTROL: still the tip, nothing supersedes it
        ('d' * 40, True, False, False),  # PLANTED CONTROL: a started run of a non-coalesced class is kept
        ('d' * 40, False, False, False),  # PLANTED CONTROL: a lane is tested at every pushed sha
    ],
)
def test_a_run_whose_coalesced_ref_moves_on_withdraws_its_pending_tasks_and_drains_its_started_ones(
    home: Path, monkeypatch: pytest.MonkeyPatch, case: tuple[str, bool, bool, bool]
) -> None:
    """NEWEST-HEAD-ONLY (user ruling 2026-10-22): two heads pushed in a row -- the older head's pending tasks go.

    Ada, 7 days to 2026-10-22: 44.3% of 9,727 forge core-h was cancelled WHILE RUNNING, 34.4 points of it for
    supersession. A started task within its deadline is never cancelled for it (past it: the test below, ruling
    2026-10-24 "B"): the run keeps its claim as ``draining`` -- so the
    tip waits behind it and carries what it finishes (:func:`lab_commons.hpc.records.held_cells`) -- and is
    released as superseded once nothing runs: one alarm. A class not in ``Schedule.coalesce`` is tested at
    every pushed sha.
    """
    tip, began, coalesced, superseded = case
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm, ref=PR_REF)
    monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: tip)
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref: tip)
    monkeypatch.setattr(forgesupersede, 'coalesced', lambda _root, _ref: coalesced)
    slurm.started = ['4242'] if began else []
    after = _tick(store, slurm, alarms=alarms)
    assert slurm.cancelled == [], 'a task within its deadline is never killed for supersession'
    if not superseded:
        assert after is not None
        assert (slurm.withdrawn, alarms) == ([], [])
        return
    assert slurm.withdrawn[-1:] == ['4242'], 'its pending tasks are withdrawn'
    if began:
        assert after is not None, 'a started task drains: the run is kept'
        assert (store.posts[-1]['status'], alarms) == ('pending', [])
        holder = Claim.parse(store.posts[-1]['description'])
        assert holder is not None
        assert holder.progress.startswith(DRAINING), 'the tip waits behind it, so it carries what drains'
        assert tip[:12] in holder.progress
        slurm.started = []  # the started task ended; its streamed cells stay on the cluster
        after = _tick(store, slurm, alarms=alarms)
        assert slurm.cancelled == []
    assert after is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    post = store.posts[-1]
    assert post['status'] == 'error'
    assert 'superseded' in post['description']
    assert tip[:12] in post['description'], 'it names the tip that takes its slot'
    released = CommitStatus(context=part_context('tests'), state='error', description=post['description'], url='')
    assert assess([released], part_context('tests'), me=HERE, now=NOW)[0] != OPEN
    [alarm] = alarms
    assert alarm.kind == RUN
    assert f'superseded by {tip[:12]}' in alarm.subject


@pytest.mark.parametrize(
    ('carries', 'cancelled'),
    [
        (False, True),  # no live head: its ref is gone and the integration tip cannot carry it -- cancelled
        (True, False),  # PLANTED CONTROL: its result carries to the integration tip (P6) -- kept
    ],
)
def test_a_run_whose_ref_is_gone_is_cancelled_started_tasks_too_unless_its_result_carries(
    home: Path, monkeypatch: pytest.MonkeyPatch, *, carries: bool, cancelled: bool
) -> None:
    """A run whose sha is no ref's tip any more -- its PR merged or closed, the branch deleted -- drains for no one.

    Ada 2026-10-24: 16 started shards of eight consumer-a shas that were no origin head ran 7 h to 1 d 16 h while
    the live PR crawled. NEWEST-HEAD-ONLY keeps a superseded run's started tasks because its TIP carries them;
    a deleted ref has no tip, so unless the integration tip carries its result (equivalent, P6) every job goes.
    """
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm)
    integration = 'e' * 40
    monkeypatch.setattr(forgerun, 'tip_of', lambda _root, ref: integration if ref == 'integration' else '')
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, ref: integration if ref == 'integration' else '')
    monkeypatch.setattr(forgesupersede, '_integration', lambda _root: 'integration')
    monkeypatch.setattr(forgesupersede, 'equivalent', lambda _root, a, b: carries and (a, b) == (SHA, integration))
    slurm.started = ['4242']
    after = _tick(store, slurm, alarms=alarms)
    if not cancelled:
        assert after is not None
        assert (slurm.cancelled, alarms) == ([], [])
        return
    assert slurm.cancelled == ['4242'], 'started tasks too: no live head carries them'
    assert after is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    post = store.posts[-1]
    assert (post['status'], 'superseded' in post['description']) == ('error', True)
    [alarm] = alarms
    assert alarm.kind == RUN


def test_a_submitted_run_with_jobs_of_its_name_still_queued_is_kept(home: Path) -> None:
    """PLANTED CONTROL: no state yet but squeue holds jobs of the run's name -- not "never submitted"."""
    store, slurm = _Store(), _Slurm(home / 'r')
    _submitted_run(home, store, slurm)
    slurm.recorded, slurm.queue = [], ['4242']
    assert _tick(store, slurm) is not None


@pytest.mark.parametrize('queued', [False, True])
def test_a_submitted_run_whose_cluster_state_is_gone_is_released_not_held(
    home: Path, monkeypatch: pytest.MonkeyPatch, *, queued: bool
) -> None:
    """A submitted run whose cluster state is gone and of which Slurm holds no job is released, not held.

    2026-11-08: gather could not ``cat .../manifest.json``; held, the run kept the account's whole memory
    'used' and starved every PR part there. PLANTED CONTROL: jobs of its name still queued -- may be transient.
    """
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm)
    monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: SHA)

    def gone(_run: forgerunstate.Run) -> Path | None:
        msg = 'bash exited 1: cat: <tree>/.lab-hpc/run-x-base-r0/manifest.json: No such file or directory'
        raise RuntimeError(msg)

    monkeypatch.setattr(slurm, 'gather', gone)
    slurm.queue = ['4242'] if queued else []
    if queued:
        with pytest.raises(RuntimeError):
            _tick(store, slurm, alarms=alarms)
        return
    assert _tick(store, slurm, alarms=alarms) is None
    assert forgerunstate.live('https://f/o/r.git') == ()
    post = store.posts[-1]
    assert (post['status'], post['description'].startswith(RETRYABLE)) == ('error', True)


class _Host(_Client):
    """The forge as the serve host's login sees it: it also answers who it is."""

    def whoami(self) -> str:
        return HERE.login


def _serve_pass(store: _Store, slurm: _Slurm, alarms: list[Alarm]) -> list[str]:
    """One serve tick's advance pass over the runs on disk; the shas it still holds in flight."""
    return _forgeserve_advance.advance_runs(
        Path(), forgerunstate.live('https://f/o/r.git'), client=lambda _root: cast(Any, _Host(store)),
        machine=HERE.machine, seat=ClusterAccount('ada', 'alice'), lease=HOURS6, slurm=cast(Any, slurm), why='',
        say=lambda _line: None, alarm=alarms.append,
    )  # fmt: skip


def test_a_gathered_run_whose_record_is_gone_is_released_retryable_and_never_held_again(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A verification account, 2026-11-14..12-17: two gathered runs alarmed "cannot advance" every tick.

    Their record file was gone (log retention or a quota cleanup), so no tick could ever publish them, yet
    the host held them ``publishing`` with their claims. One pass releases such a run RETRYABLE -- the part
    is tested anew, never dropped -- drops it from the host's runs and alarms ONCE naming the file.
    PLANTED CONTROL: a transient failure -- a missing file that is not the run's record -- waits and alarms.
    """
    store, slurm, alarms = _Store(), _Slurm(home / 'logs' / 'run-c-base.json.gz'), list[Alarm]()
    slurm.done = True
    _start(home, store)

    def no_git(_root: Path, _sha: str) -> str:
        raise FileNotFoundError(2, 'No such file or directory', 'git')

    monkeypatch.setattr(forgerun, 'pyproject_at', no_git)
    assert _serve_pass(store, slurm, alarms) == [SHA], 'a transient failure keeps the run in flight'
    assert [(a.kind, a.subject) for a in alarms] == [(RUN, f'the cluster run of {SHA[:12]} cannot advance')]
    (kept,) = forgerunstate.live('https://f/o/r.git')
    assert (kept.phase, store.posts[-1]['status']) == (forgerunstate.GATHERED, 'pending')

    monkeypatch.setattr(forgerun, 'pyproject_at', lambda _root, _sha: '')
    monkeypatch.setattr(forgerun, 'read_record', records.read_record)  # the real read: its file is gone
    alarms.clear()
    assert _serve_pass(store, slurm, alarms) == [], 'released: not in flight'
    assert forgerunstate.live('https://f/o/r.git') == (), 'dropped: the next tick has nothing to re-alarm'
    (alarm,) = alarms
    assert alarm.kind == RUN
    assert str(slurm.record) in alarm.body
    post = store.posts[-1]
    assert (post['status'], post['description'].startswith(RETRYABLE)) == ('error', True), post['description']
    released = CommitStatus(context=part_context('tests'), state='error', description=post['description'], url='')
    assert assess([released], part_context('tests'), me=HERE, now=NOW)[0] == OPEN, 'claimable again'
    assert _serve_pass(store, slurm, alarms) == []
    assert len(alarms) == 1, 'one alarm, never one per tick'


def test_an_unreachable_cluster_is_never_read_as_nothing_submitted(tmp_path: Path) -> None:
    """``load_state`` raises :class:`Unreachable` (a RuntimeError) when no login host answered; that is not ``[]``."""

    def down(_command: str, _stdin: object) -> str:
        msg = 'no host answered'
        raise Unreachable(msg)

    machine: Any = SimpleNamespace(grants=[SimpleNamespace(account=('h', 'u'))])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _grant: down)
    run: Any = SimpleNamespace(sha='a' * 40, platform='base')
    with pytest.raises(Unreachable):
        cluster.submitted(run)
    empty = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _grant: lambda *_a: '')
    assert empty.submitted(run) == [], 'PLANTED CONTROL: a host that answered with no state is nothing submitted'


def _built(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> forgeslurm.SlurmCluster:
    grant = Grant('alice', ('login1',), 'acct')
    monkeypatch.setattr(forgeslurm, 'load_grants', lambda: Machine(session=_session_from_env(), grants=(grant,)))
    monkeypatch.setattr(forgeslurm, 'resolve', lambda machine, _read: machine)
    monkeypatch.setattr(forgeslurm, 'submitter', lambda: lambda _grant: None)
    return forgeslurm.slurm_cluster(tmp_path, ClusterAccount('ada', 'alice'))


def _session_from_env() -> Session | None:
    name = os.environ.get(SESSION_ENV, '')
    return Session(name) if name else None


def test_the_forge_serve_tags_its_own_submissions_without_a_session_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-10-17: cron sets no ``$LC_HPC_SESSION``, so every forge array was untagged and alarmed on.

    The forge is a known stream and names itself. PLANTED CONTROL: an explicit ``$LC_HPC_SESSION`` still wins.
    """
    monkeypatch.delenv(SESSION_ENV, raising=False)
    assert _built(monkeypatch, tmp_path).machine.comment == f'lc:session={FORGE_SESSION}'
    monkeypatch.setenv(SESSION_ENV, 'campaign')
    assert _built(monkeypatch, tmp_path).machine.comment == 'lc:session=campaign'


def test_untagged_counts_only_jobs_that_are_not_the_forges_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Arrays the forge sbatched before it tagged itself bear its job names (``run-<sha12>[-<part>]``): not alarmed.

    PLANTED CONTROL: another session's untagged job (``wdg-design``) is still counted, and a tagged one never is.
    """
    squeue = (
        '1|1G|1|(null)|run-89f11a39d6fe\n'
        '1|1G|1|(null)|run-89f11a39d6fe\n'
        '1|1G|1|(null)|run-4ad64054bba3-base\n'
        '1|1G|1|(null)|wdg-design\n'
        '1|1G|1|lc:session=campaign|campaign-7\n'
        '1|1G|1|(null)|run-notasha12xyz\n'
    )
    snapshot = dataclasses.replace(_snapshot_untagged(), usage=parse_usage(squeue))
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: snapshot)
    machine: Any = SimpleNamespace(grants=[Grant(user='alice', hosts=('h',), slurm_account='a')])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _g: lambda *_a: '', lambda: None)
    assert cluster.standing().facts['untagged'] == 2


def test_the_standing_carries_the_most_any_grant_gives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ada 2026-11-09: a cluster part demanded 324 GB of a 240 GB grantable ceiling and was never admitted.

    The standing reads the ceiling the demand is held to (:func:`~lab_commons.hpc.plan.grantable_gb`).
    PLANTED CONTROL: a grant reporting no memory ceiling leaves it ``None``.
    """
    capped = _snapshot_untagged()
    capped = dataclasses.replace(capped, quota=dataclasses.replace(capped.quota, mem_mb=240 * 1024))
    grant = Grant(user='alice', hosts=('h',), slurm_account='a')
    machine: Any = SimpleNamespace(grants=[grant])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _g: lambda *_a: '', lambda: None)
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: capped)
    ceiling = cluster.standing().ceiling_gb
    assert ceiling is not None
    assert ceiling == forgeslurm.grantable_gb([(grant, capped)])
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: _snapshot_untagged())
    assert cluster.standing().ceiling_gb is None


def test_a_cargo_part_is_admitted_once_the_prep_job_stamped_cargo_proven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-11-28: every v1 cargo part waited ``not admitted: lacking cargo`` -- the supply never named it.

    The supply lists the needs the prep job proved on a compute node (``hpcaccount.prep.TOOLS``); the login node
    probes none. PLANTED CONTROL: before the stamp, the same part waits ``lacking cargo``.
    """
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: _snapshot_untagged())
    machine: Any = SimpleNamespace(grants=[Grant(user='alice', hosts=('h',), slurm_account='a')])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _g: lambda *_a: '', lambda: None)
    part = Job('repo', 'a' * 40, 'tests/cargo', frozenset({'cargo'}))
    assert admit(part, {}, cluster.standing().supply).why == 'lacking cargo'
    (tmp_path / '.venv').mkdir()
    prep.stamp_tools(tmp_path, ['cargo'])
    supply = cluster.standing().supply
    assert admit(part, {}, supply).admitted
    assert {'cargo', 'cpu'} <= supply.present, 'the measured names stay listed beside it'


def test_a_proven_need_is_counted_as_well_as_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ada 2026-11-28, after #1106: v1's cargo part still waited ``lacking cargo (1 asked, 0 free)``.

    A cluster part's demand asks ONE of each need (``Run.demand``), so listing a proven need present is not enough:
    the supply must also COUNT it. A tool proven on the compute nodes is not a seat -- every task may run it.
    PLANTED CONTROL: before the stamp, the same demand waits ``lacking cargo``.
    """
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: _snapshot_untagged())
    machine: Any = SimpleNamespace(grants=[Grant(user='alice', hosts=('h',), slurm_account='a')])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _g: lambda *_a: '', lambda: None)
    needs = frozenset({'cargo'})
    part, demand = Job('repo', 'a' * 40, 'tests/cargo', needs), learned.CLUSTER_PRIOR.demand(needs)
    assert demand['cargo'] == 1, 'the shape of the demand this test guards'
    assert admit(part, demand, cluster.standing().supply).lacking == ('cargo',)
    (tmp_path / '.venv').mkdir()
    prep.stamp_tools(tmp_path, ['cargo'])
    verdict = admit(part, demand, cluster.standing().supply)
    assert verdict.admitted, verdict.why


def test_the_standing_measures_each_accounts_grptres_cpu_and_admits_against_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """User 2026-12-10 (toolchain): uon-free's ceiling is its MEASURED GrpTRES cpu (96), never a declared 90.

    The standing's probe measures it, records it with its time, and the cpu refusal names it. PLANTED CONTROL: a
    grant's own concurrent_cores still overrides the measurement.
    """
    snapshot = _snapshot_untagged()
    snapshot = dataclasses.replace(snapshot, quota=dataclasses.replace(snapshot.quota, grp_cpus=96))
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: snapshot)
    grant = Grant(user='alice', hosts=('h',), slurm_account='a', concurrent_cores=90, account_cores=90)
    machine: Any = SimpleNamespace(grants=[grant])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _g: lambda *_a: '', lambda: None)
    held = cluster.standing().cores_held
    assert 'holds 0 of 96 from a GrpTRES cpu = 96, measured ' in held, held
    assert 'declared slurm_accounts.a cores = 90 disagrees' in held
    assert recorded()['a'].cpus == 96, 'the measurement persists with its time for every grant reader'
    own = dataclasses.replace(grant, concurrent_cores=32, concurrent_cores_source='own', cores_override=32)
    machine.grants = [own]
    assert 'holds 0 of 32 from own' in cluster.standing().cores_held


def _snapshot_untagged() -> Snapshot:
    quota = Quota(account='a', cpus=8, mem_mb=None, gpus=None, default_qos='q', qos_max_submit={}, queued={})
    return Snapshot(
        nodes=(Node('n1', ('defq',), 8, 8192, 0, schedulable=True, total_cpus=8),), partitions={}, quota=quota
    )


@pytest.mark.parametrize('ref', [INTEGRATION_REF, PR_REF])
def test_a_started_integration_run_finishes_on_its_own_sha_when_integration_moves(
    home: Path, monkeypatch: pytest.MonkeyPatch, ref: str
) -> None:
    """D111: a STARTED integration run is never superseded -- integration moves faster than one run finishes.

    Superseding it left no integration commit a full verdict, so ``integrate promote`` had nothing to promote.

    A started integration run is never superseded: nothing withdrawn, nothing drained, kept as running, then
    published on its own sha. PLANTED CONTROL: the same started run of a PR head still drains for its tip.
    """
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm, ref=ref)
    monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: 'd' * 40)
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref: 'd' * 40)
    monkeypatch.setattr(forgecarry, 'post', lambda _root, _path: 'posted')
    slurm.started = ['4242']
    after = _tick(store, slurm, alarms=alarms)
    assert after is not None
    holder = Claim.parse(store.posts[-1]['description'])
    if ref == PR_REF:
        assert slurm.withdrawn == ['4242']
        assert holder is not None
        assert holder.progress.startswith(DRAINING)
        return
    assert slurm.withdrawn == [], 'a started integration run is kept whole'
    assert (slurm.cancelled, alarms) == ([], [])
    assert holder is None or not holder.progress.startswith(DRAINING)
    slurm.done = True
    assert _tick(store, slurm, alarms=alarms) is None
    assert 'superseded' not in store.posts[-1]['description'], 'it reaches its verdict on its own sha'


def test_a_run_not_yet_submitted_whose_ref_moved_on_is_released_superseded_without_a_submit(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-10-21: a superseded head kept "building" and retrying its submit, eating its grant's QOS quota.

    A run that has submitted nothing has started nothing, so the 2026-10-19 ruling applies before the submit
    too: released superseded, naming the tip, NO sbatch. PLANTED CONTROL: still the tip, it submits.
    """
    for tip, superseded in (('d' * 40, True), (SHA, False)):
        monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref, tip=tip: tip)
        monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref, tip=tip: tip)
        store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
        _start(home, store)
        after = _tick(store, slurm, alarms=alarms)
        if not superseded:
            assert after is not None
            assert slurm.submits == 1
            continue
        assert after is None
        assert slurm.submits == 0, 'nothing is submitted for a sha that is no longer the tip'
        assert forgerunstate.live('https://f/o/r.git') == ()
        post = store.posts[-1]
        assert post['status'] == 'error'
        assert 'superseded' in post['description']
        assert tip[:12] in post['description'], post['description']
        released = CommitStatus(context=part_context('tests'), state='error', description=post['description'], url='')
        assert assess([released], part_context('tests'), me=HERE, now=NOW)[0] != OPEN
        assert [a.kind for a in alarms] == [RUN]


@pytest.mark.parametrize('change', ['docs', 'memory', 'code'])
def test_a_run_whose_ref_moved_on_to_a_docs_only_tip_is_never_cancelled(
    home: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """DOCS-ONLY-CARRIES (user ruling 2026-10-21): the tip's part IS this run's result, carried when it lands.

    A DATA-ONLY tip (P6: a memory or docs head a whole-tree test still reads) is not equivalent, yet it waits
    on this run and then carries every outcome its diff cannot reach (:func:`dev_lab.dev.forgecarry.docs_only`):
    cancelling the run for it would only throw that carry away.
    PLANTED CONTROL: the same moved tip with a change a test reaches -- the run is superseded for it.
    """
    kept = change != 'code'
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm, ref=PR_REF)
    monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: 'd' * 40)
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref: 'd' * 40)

    def docs(_root: Path, a: str, b: str) -> bool:
        return change == 'docs' and (a, b) == (SHA, 'd' * 40)

    monkeypatch.setattr(forgesupersede, 'equivalent', docs)

    def memory(_root: Path, a: str, b: str) -> bool:
        return change == 'memory' and (a, b) == (SHA, 'd' * 40)

    monkeypatch.setattr(forgesupersede, 'data_only', memory)
    slurm.phrase = 'running 3/4 done 1/4'
    after = _tick(store, slurm, alarms=alarms)
    assert (after is not None) is kept
    assert slurm.withdrawn == ([] if kept else ['4242'])
    assert slurm.cancelled == []


@pytest.mark.parametrize('head', ['superseded', 'still the tip'])
def test_a_superseded_runs_started_task_drains_until_its_learned_deadline_then_is_cancelled(
    home: Path, monkeypatch: pytest.MonkeyPatch, head: str
) -> None:
    """USER RULING 2026-10-24 "B": a superseded run drains WITH A DEADLINE.

    Ada 2026-10-24: five superseded heads of live PRs held user4 for up to 1 d 16 h. A started task's deadline
    is its learned limit (the estimate times ``policy.safety``, :meth:`SlurmCluster.started_tasks`) counted
    from supersession or its own start, whichever is later; past it the task is cancelled, its tests left to
    the tip, and the run releases once nothing else runs. PLANTED CONTROL: a run that is still its ref's tip,
    at the same clock, is untouched.
    """
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    superseded = head == 'superseded'
    _submitted_run(home, store, slurm, ref=PR_REF)
    monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: 'd' * 40 if superseded else SHA)
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref: 'd' * 40 if superseded else SHA)
    slurm.started = ['4242']
    task = forgerunstate.Started('4242_0', started_at=1000.0, limit_s=600.0)
    slurm.draining = forgerunstate.Draining(1100.0, (task,))  # superseded at 1100: deadline 1700
    assert _tick(store, slurm, alarms=alarms) is not None
    assert slurm.cut == [], 'within its deadline a started task drains'
    if superseded:
        holder = Claim.parse(store.posts[-1]['description'])
        assert holder is not None
        assert holder.progress.startswith(DRAINING)
    slurm.draining = forgerunstate.Draining(1800.0, (task,))
    after = _tick(store, slurm, alarms=alarms)
    if not superseded:
        assert after is not None
        assert (slurm.cut, slurm.cancelled, alarms) == ([], [], [])
        return
    assert slurm.cut == ['4242_0'], 'past its deadline the task is cancelled, its tests left for the tip'
    assert slurm.cancelled == [], 'only that task, never the whole run'
    assert after is None, 'nothing else runs: the run releases its claim'
    assert forgerunstate.live('https://f/o/r.git') == ()
    assert 'superseded' in store.posts[-1]['description']
    [alarm] = alarms
    assert '4242_0' in alarm.body


def test_a_deadline_counts_from_supersession_or_the_tasks_start_whichever_is_later() -> None:
    """A task started just before supersession is never cut short below its own limit."""
    early = forgerunstate.Started('1_0', started_at=0.0, limit_s=100.0)
    late = forgerunstate.Started('1_1', started_at=90.0, limit_s=100.0)
    assert forgesupersede.overdue(forgerunstate.Draining(139.0, (early, late)), since=40.0) == []
    assert forgesupersede.overdue(forgerunstate.Draining(150.0, (early, late)), since=40.0) == ['1_0']
    assert forgesupersede.overdue(forgerunstate.Draining(191.0, (early, late)), since=40.0) == ['1_0', '1_1']


def test_a_started_task_is_priced_from_the_learned_table_times_the_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is the packer's own estimate of the task's items (``Measured.estimate``) times ``policy.safety``.

    An unmeasured file is priced at ``cost.seconds``, the prior the packer uses.
    """
    manifest = {'shards': [[0, 1], [1, 2]], 'items': [{'ids': ['t/a.py::x', 't/a.py::y']}, {'ids': ['t/new.py::z']}]}

    def runner(command: str, _stdin: object) -> str:
        if command.startswith('date'):
            return '5000\n7_0|10:00|RUNNING\n7_1|1-00:00:00|COMPLETING\n7_2|0:00|PENDING\n'
        assert command == 'cat /runs/r0/manifest.json', command
        return json.dumps(manifest)

    state = {'rounds': [{'job_ids': ['7'], 'run_dir': '/runs/r0', 'shards': [0, 1, 2]}]}
    monkeypatch.setattr(forgeslurm, 'load_state', lambda *_a: (state, runner))
    monkeypatch.setattr(learned, 'learned', lambda _repo: {'durations': {'t/a.py::x': 30.0, 't/a.py::y': 10.0}})
    config = Config()
    cluster = forgeslurm.SlurmCluster(tmp_path, cast('Any', SimpleNamespace(grants=[])), config, lambda _g: runner)
    run: Any = SimpleNamespace(sha='a' * 40, platform='base', job_aliases=(), repo_url='https://f/o/r.git')
    drain = cluster.started_tasks(run)
    safety = config.policy.safety
    assert drain.now == 5000.0
    assert [(t.job_id, t.started_at) for t in drain.tasks] == [('7_0', 4400.0), ('7_1', 5000.0 - 86400)]
    assert (drain.pending, drain.ended) == (1, False), 'one task queued, none ended'
    state['rounds'][0]['shards'] = [0, 1, 2, 3]
    assert cluster.started_tasks(run).ended, 'a shard the queue no longer holds has ended'
    assert [t.limit_s for t in drain.tasks] == [
        pytest.approx(40.0 * safety, rel=1e-9, abs=0.0),
        pytest.approx(config.cost.seconds * safety, rel=1e-9, abs=0.0),
    ]


def test_the_ref_gone_tip_never_rebinds_a_hold_verdict() -> None:
    """``_hold``'s verdicts and ``_superseding_tip``'s ref-gone sentinel are two names: neither shadows the other."""
    assert forgerun._GONE == 'gone'
    assert forgesupersede.REF_GONE not in {forgerun._ADVANCE, forgerun._WAIT, forgerun._GONE}


#: ``sacct -n -P -j 7,8 -o JobID,State,ReqMem,MaxRSS,Elapsed,Timelimit`` of one OOM, one timeout, one success.
_SACCT_KILLED = """7_0|OUT_OF_MEMORY|4G||00:03:10|01:00:00
7_0.batch|OUT_OF_MEMORY||4300000K|00:03:10|
7_0.extern|COMPLETED||1000K|00:03:10|
7_1|COMPLETED|4G||00:10:00|01:00:00
7_1.batch|COMPLETED||2000000K|00:10:00|
8_0|TIMEOUT|8000M||01:00:02|01:00:00
8_0.batch|CANCELLED||5000000K|01:00:03|
"""


def test_a_job_slurm_killed_for_memory_or_time_is_read_with_its_ask_and_use_and_the_oom_ask_learned(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-10-25, 24 h: 71 OUT_OF_MEMORY and 14 % TIMEOUT jobs, none of them visible on a PR.

    Each killed job is read from ``sacct`` with what it asked and what it used; an OOM's ask is learned grown,
    held to the most any grant gives, so the next run of the part asks for more. PLANTED CONTROL: the
    completed task is not reported.
    """
    asked: list[str] = []
    manifest = {'shards': [[0, 1], [1, 2]], 'items': [{'ids': ['tests/a.py::t']}, {'ids': ['tests/b.py::t']}]}

    def runner(command: str, _stdin: object) -> str:
        asked.append(command)
        return json.dumps(manifest) if command.startswith('cat ') else _SACCT_KILLED

    state = {'rounds': [{'job_ids': ['7'], 'run_dir': '/r0'}, {'job_ids': ['8'], 'run_dir': '/r1'}]}
    monkeypatch.setattr(forgeslurm, 'load_state', lambda *_a: (state, runner))
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: None)
    monkeypatch.setattr(forgeslurm, 'grantable_gb', lambda _snapshots: 360.0)
    machine: Any = SimpleNamespace(grants=[SimpleNamespace(account=('h', 'u'), slurm_account='acct')])
    cluster = forgeslurm.SlurmCluster(home, machine, Config(), lambda _grant: runner)
    run: Any = SimpleNamespace(job_aliases=(), sha='a' * 40, repo_url='https://f/o/r.git', platform='base')
    record = home / 'run.json.gz'
    record.write_bytes(gzip.compress(json.dumps({'peaks_mb': {'tests/a.py': 700.0}}).encode()))
    oom, timeout = cluster.killed(run, record)
    assert asked[0] == 'sacct -n -P -j 7,8 -o JobID,State,ReqMem,MaxRSS,Elapsed,Timelimit'
    assert (oom.job, oom.state, oom.asked_mb, oom.used_mb) == ('7_0', 'OUT_OF_MEMORY', 4096, 4199)
    assert (timeout.job, timeout.state, timeout.asked_s, timeout.used_s) == ('8_0', 'TIMEOUT', 3600, 3602)
    assert learned.cluster_demand('https://f/o/r.git')(frozenset())['mem_gb'] == pytest.approx(
        measured.killed_need_mb(4199, 4096) / 1024, rel=1e-12, abs=0.0
    ), 'grown from the measured peak; the ceiling hold is record_ask (lab-commons test_compute_learned)'
    # the OOM task's file is floored at its ask, locally and in the record every host folds; the TIMEOUT's is not
    assert learned.learned('https://f/o/r.git')['peaks_mb'] == {'tests/a.py': 4096.0}
    assert json.loads(gzip.decompress(record.read_bytes()))['peaks_mb'] == {'tests/a.py': 4096.0}


#: Two OOM tasks of one round: 7_0 ran the run's heavy file, 7_1 a light one.
_SACCT_HEAVY_AND_LIGHT = """7_0|OUT_OF_MEMORY|200G||00:03:10|01:00:00
7_0.batch|OUT_OF_MEMORY||220200960K|00:03:10|
7_1|OUT_OF_MEMORY|4G||00:03:10|01:00:00
7_1.batch|OUT_OF_MEMORY||4300000K|00:03:10|
"""


def test_a_heavy_oom_kill_floors_its_file_and_only_a_light_kill_sizes_the_part(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-11-09: one heavy sdm file's kill raised ``slurm|`` to 324-412 GB, asked by ~7200 light files.

    The run's ``heavy`` file's kill floors that file only (``forgeoom``); the part's row is raised by the light
    kill alone, grown from its measured peak. PLANTED CONTROL: the light kill does raise it.
    """
    manifest = {'shards': [[0, 1], [1, 2]], 'items': [{'ids': ['tests/heavy.py::t']}, {'ids': ['tests/a.py::t']}]}

    def runner(command: str, _stdin: object) -> str:
        return json.dumps(manifest) if command.startswith('cat ') else _SACCT_HEAVY_AND_LIGHT

    state = {'rounds': [{'job_ids': ['7'], 'run_dir': '/r0'}], 'heavy': ['tests/heavy.py']}
    monkeypatch.setattr(forgeslurm, 'load_state', lambda *_a: (state, runner))
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: None)
    monkeypatch.setattr(forgeslurm, 'grantable_gb', lambda _snapshots: 360.0)
    machine: Any = SimpleNamespace(grants=[SimpleNamespace(account=('h', 'u'), slurm_account='acct')])
    cluster = forgeslurm.SlurmCluster(home, machine, Config(), lambda _grant: runner)
    run: Any = SimpleNamespace(job_aliases=(), sha='a' * 40, repo_url='https://f/o/r.git', platform='base')
    cluster.killed(run)
    light_gb = measured.killed_need_mb(4199, 4096) / 1024
    assert learned.cluster_demand('https://f/o/r.git')(frozenset())['mem_gb'] == pytest.approx(
        light_gb, rel=1e-12, abs=0.0
    )
    assert learned.learned('https://f/o/r.git')['peaks_mb'] == {'tests/heavy.py': 204800.0, 'tests/a.py': 4096.0}


class _Killed(_Slurm):
    """Its record is written; one of its jobs died OUT_OF_MEMORY on the way."""

    def killed(self, _run: forgerunstate.Run, _record: Path | None = None) -> tuple[forgerunstate.Killed, ...]:
        return (forgerunstate.Killed('7_0', 'OUT_OF_MEMORY', 4096, 4199, 3600, 190),)


def test_a_gathered_run_with_killed_jobs_posts_them_as_their_own_status(home: Path, monkeypatch) -> None:
    store, slurm = _Store(), _Killed(home / 'run.json.gz')
    monkeypatch.setattr(forgecarry, 'post', lambda _root, _path: 'posted')
    contexts: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        forgerunpost,
        'status_post',
        lambda _c, _sha, *, context, state, description: contexts.append((context, state, description)),
    )
    _start(home, store)
    _tick(store, slurm)
    slurm.done = True
    _tick(store, slurm)
    [(context, state, description)] = [one for one in contexts if one[0].startswith('slurm/')]
    assert (context, state) == ('slurm/linux', 'failure')
    assert '1 OUT_OF_MEMORY' in description
    assert '4199/4096 MB' in description


def test_a_forge_job_whose_run_is_gone_is_cancelled_and_one_whose_run_lives_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-10-25, 24 h: 25 % of core-hours went to jobs no run state named any more.

    Squeue is read BEFORE the run files, so a job sbatched after the read had its run file saved first
    (``submitting`` is journaled before sbatch) and is never taken for a stray. PLANTED CONTROLS: a job of a
    live run, and a job of another name, are kept.
    """
    order: list[str] = []
    cancelled: list[str] = []

    def runner(command: str, _stdin: object) -> str:
        order.append(command.split(maxsplit=1)[0])
        return f'9001|run-{"a" * 12}-base\n9002|run-{"b" * 12}-base\n9003|interactive\n9001|run-{"a" * 12}-base\n'

    def held() -> set[str]:
        order.append('held')
        return {f'run-{"b" * 12}-base'}

    monkeypatch.setattr(forgeslurm, 'scancel', lambda _shell, ids: cancelled.extend(ids))
    machine: Any = SimpleNamespace(grants=[object()])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _grant: runner)
    assert cluster.strays(held) == ['9001']
    assert cancelled == ['9001']
    assert order[:2] == ['squeue', 'held']


def test_a_forge_task_whose_stream_stalls_past_its_bound_is_cancelled_and_a_slow_progressing_one_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-10-24..26: eight tasks ran 34-41 h on one hung test each and no tick noticed; RUNNING was healthy.

    The bound is the manifest's own per-test walls (the ones the item runner kills at) times
    :data:`slurmstall.STALL_MULTIPLE`: a stream silent past twice its longest wall, or a task past twice the sum
    of its walls, has a runner that is not enforcing them. PLANTED CONTROLS: a slow task whose stream moves and
    whose walls cover its run is kept; a task with no walls declared is never judged; a non-forge job is ignored.
    """
    now, sha = 100_000, 'c' * 40
    run_dir = f'/h/ci/trees/{sha}/.lab-hpc/run-{sha[:12]}-base-1-r0'
    ring = 'tests/w.py::test_ring'
    manifest = {
        'items': [
            {'ids': [ring], 'stream': '.lab-ci/hung.jsonl', 'item': 0, 'walls': {ring: 600}},
            {'ids': ['a', 'b', 'c'], 'stream': '.lab-ci/slow.jsonl', 'item': 1, 'walls': dict.fromkeys('abc', 600)},
            {'ids': ['d'], 'stream': '.lab-ci/slow.jsonl', 'item': 2, 'walls': {'d': 600}},
            {'ids': ['e'], 'stream': '.lab-ci/slow.jsonl', 'item': 3},
        ],
        'shards': [[0, 1], [1, 2], [2, 3], [3, 4]],
    }
    mtimes = {'hung.jsonl': now - 5000, 'slow.jsonl': now - 60}
    queue = [
        f'7_0|run-{sha[:12]}-base|1-17:57:36|{run_dir}',  # silent 83 min > 2 x 10 min: stalled
        f'7_1|run-{sha[:12]}-base|50:00|{run_dir}',  # 50 min < 2 x 30 min, stream moving: kept
        f'7_2|run-{sha[:12]}-base|2:00:00|{run_dir}',  # 2 h > 2 x 10 min although a sibling moves the file
        f'7_3|run-{sha[:12]}-base|9-00:00:00|{run_dir}',  # no walls: never judged
        '8|interactive|9-00:00:00|/h',
    ]

    def runner(command: str, _stdin: object) -> str:
        if command.startswith('date'):
            return '\n'.join([str(now), *queue]) + '\n'
        if command.startswith('cat '):
            return json.dumps(manifest)
        if command.startswith('stat '):
            return '\n'.join(str(t) for name, t in mtimes.items() if name in command) + '\n'
        if command.startswith('grep '):
            return f'{{"item": 0, "begin": 1}}\n{{"item": 0, "start": "{ring}"}}\n{{"item": 1, "start": "a"}}\n'
        raise AssertionError(command)

    cancelled: list[str] = []
    monkeypatch.setattr(forgeslurm, 'scancel', lambda _shell, ids: cancelled.extend(ids))
    machine: Any = SimpleNamespace(grants=[object()])
    cluster = forgeslurm.SlurmCluster(tmp_path, machine, cast('Any', None), lambda _grant: runner)
    found = cluster.stalled()
    assert [one.job_id for one in found] == ['7_0', '7_2']
    assert cancelled == ['7_0', '7_2']
    hung = found[0]
    assert (hung.sha, hung.last) == (sha, ring)
    assert hung.text().startswith(f'7_0 {sha[:12]} in {ring}: ')
    assert 'stream' in hung.why
    assert 'sum' in found[1].why
    assert found[1].last == ''


def test_a_crate_that_still_writes_output_is_never_stalled_and_a_silent_one_is() -> None:
    """2026-12-28: a crate still running its tests was cancelled at 254 min on five commits, past a one-test wall."""
    now, sha = 100_000, 'c' * 40
    run_dir = f'/h/ci/trees/{sha}/.lab-hpc/run-{sha[:12]}-cargo-1-r0'
    crates = ['cargo test crates/slow/Cargo.toml', 'cargo test crates/hung/Cargo.toml']
    items = [
        {'ids': [one], 'stream': '.lab-ci/r0.jsonl', 'item': i, 'walls': {one: 7200}, 'entry': 'pkg:run'}
        for i, one in enumerate(crates)
    ]
    ages = {'r0.jsonl': 15_240, 'crates-slow': 30, 'crates-hung': 15_000}  # one stream line at each start, then output
    queue = [f'7_{i}|run-{sha[:12]}-cargo|4:14:00|{run_dir}' for i in range(2)]

    def runner(command: str, _stdin: object) -> str:
        if command.startswith('date'):
            return '\n'.join([str(now), *queue])
        if command.startswith('cat '):
            return json.dumps({'items': items, 'shards': [[0, 1], [1, 2]]})
        return '\n'.join(
            str(now - age) for name, age in ages.items() if command.startswith('stat ') and name in command
        )

    found = slurmstall.stalled_tasks(runner)
    assert [one.job_id for one in found] == ['7_1'], 'past twice one test wall by the clock, both; silent, one'
    assert 'took no line for 250 min' in found[0].why


def test_every_run_file_here_holds_its_job_names_whatever_its_repo(home: Path) -> None:
    store = _Store()
    _start(home, store)
    assert forgerunstate.held_names() == {f'run-{SHA[:12]}-linux', f'run-{SHA[:12]}'}


@pytest.mark.parametrize(
    ('landed', 'carries', 'superseded'),
    [
        (True, False, True),  # its head is already in the integration ref: the integration tip runs it in full
        (True, True, False),  # PLANTED CONTROL: its result carries to the integration tip (P6) -- it finishes
        (False, False, False),  # PLANTED CONTROL: a live PR head that is not superseded is never touched
    ],
)
def test_a_pr_run_whose_head_already_landed_in_integration_is_superseded_by_the_integration_tip(
    home: Path, monkeypatch: pytest.MonkeyPatch, *, landed: bool, carries: bool, superseded: bool
) -> None:
    """User ruling 2026-11-07: a commit already contained in the integration ref is superseded like a moved head.

    The integrator settled such claims by hand that day: the PR's own ref had not moved, so nothing withdrew
    them. Its claim is settled ``error`` "superseded by <integration tip>": DONE, never retaken at lease lapse.
    """
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm, ref=PR_REF)
    integration = 'e' * 40
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, ref: integration if ref == INTEGRATION_REF else SHA)
    monkeypatch.setattr(forgesupersede, 'contained', lambda _root, a, b: landed and (a, b) == (SHA, integration))
    monkeypatch.setattr(forgesupersede, 'equivalent', lambda _root, _a, _b: carries)
    after = _tick(store, slurm, alarms=alarms)
    if not superseded:
        assert after is not None
        assert (slurm.withdrawn, slurm.cancelled, alarms) == ([], [], [])
        return
    assert after is None
    assert slurm.withdrawn[-1:] == ['4242'], 'its pending tasks are withdrawn'
    post = store.posts[-1]
    assert post['status'] == 'error'
    assert post['description'].startswith(f'{forgesupersede.SUPERSEDED_BY} {integration}')
    released = CommitStatus(context=part_context('tests'), state='error', description=post['description'], url='')
    assert assess([released], part_context('tests'), me=HERE, now=NOW)[0] == DONE


@pytest.mark.parametrize('settled', ['superseded', 'verdict'])
def test_a_run_whose_claim_was_settled_superseded_on_the_forge_withdraws_and_drains_without_posting(
    home: Path, settled: str
) -> None:
    """``forge run supersede`` settles a claim on the forge; the OWNER's next tick does the Slurm half.

    Before 2026-11-07 a DONE part only dropped the run file, so the next tick's stray sweep cancelled every
    started task with it. Now its pending tasks are withdrawn, its started ones drain to their deadline, and
    nothing is posted: the settlement stands. PLANTED CONTROL: a part settled by a verdict touches no job.
    """
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm, ref=PR_REF)
    if settled == 'superseded':
        store.add('error', f'{forgesupersede.SUPERSEDED_BY} {"d" * 40} -- settled by forge run supersede')
    else:
        store.add('success', 'scope=full ran=3 hands=')
    slurm.started = ['4242']
    task = forgerunstate.Started('4242_0', started_at=1000.0, limit_s=600.0)
    slurm.draining = forgerunstate.Draining(1100.0, (task,))
    posts = len(store.posts)
    after = _tick(store, slurm, alarms=alarms)
    if settled == 'verdict':
        assert after is None
        assert (slurm.withdrawn, slurm.cut) == ([], [])
        return
    assert after is not None, 'its started task drains within its deadline'
    assert slurm.withdrawn[-1:] == ['4242']
    assert (slurm.cancelled, slurm.cut, len(store.posts)) == ([], [], posts), 'nothing posted, nothing killed'
    slurm.draining = forgerunstate.Draining(1800.0, (task,))
    assert _tick(store, slurm, alarms=alarms) is None
    assert slurm.cut == ['4242_0'], 'past its deadline the task is cancelled'
    assert forgerunstate.live('https://f/o/r.git') == ()
    assert len(store.posts) == posts


def test_a_claimed_run_carries_its_candidates_scope(home: Path) -> None:
    """A PR head's run is INCREMENTAL (user ruling 2026-11-07); the scope the claim pass took is the run's."""
    store = _Store()
    store.add('pending', HERE.description())
    part = ClusterPart('https://f/o/r.git', 'tests', home / 'parts', ())
    run = forgerun.start(Work(PR_REF, SHA, 'linux', 'mine', HERE, cluster=part, scope=INCREMENTAL), HERE)
    assert run.scope == INCREMENTAL
    assert forgerunstate.live('https://f/o/r.git')[0].scope == INCREMENTAL


def _settle_fixture(monkeypatch: pytest.MonkeyPatch, history: dict[str, list[CommitStatus]]) -> list[tuple[str, dict]]:
    posts: list[tuple[str, dict]] = []
    monkeypatch.setattr(forgesupersede, '_integration', lambda _root: INTEGRATION_REF)
    monkeypatch.setattr(forgesupersede, 'status_history', lambda _client, sha: tuple(history.get(sha, ())))
    monkeypatch.setattr(forgesupersede, 'status_post', lambda _client, sha, **kw: posts.append((sha, kw)))
    return posts


def test_forge_run_supersede_settles_every_superseded_heads_claim_and_never_a_live_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The integrator's door verb (user ruling 2026-11-07): no human posts a status by hand again.

    Every live or lapsed claim on the ref's EARLIER heads is settled ``error`` "superseded by <tip>". PLANTED
    CONTROLS: the live head's own claim, an earlier head already settled, and one ``publishing`` stay untouched.
    """
    tip, old, verdict, publishing = 'a' * 40, 'b' * 40, 'c' * 40, 'f' * 40
    held = dataclasses.replace(HERE, progress='running 3/9 done 1/9').description()
    last = dataclasses.replace(HERE, progress='publishing').description()
    history = {
        tip: [CommitStatus('tests/base', 'pending', held, '')],
        old: [CommitStatus('tests/base', 'pending', held, ''), CommitStatus('tests/linux', 'pending', held, '')],
        verdict: [CommitStatus('tests/base', 'success', 'scope=full ran=1 hands=', '')],
        publishing: [CommitStatus('tests/base', 'pending', last, '')],
    }
    posts = _settle_fixture(monkeypatch, history)
    since: list[str] = []

    def earlier(_root: Path, _sha: str, *, since: str = '', seen: list[str] = since) -> list[str]:
        seen.append(since)
        return [old, verdict, publishing]

    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, ref: tip if ref == PR_REF else 'e' * 40)
    monkeypatch.setattr(forgesupersede, 'earlier_tips', earlier)
    monkeypatch.setattr(forgesupersede, 'contained', lambda _root, _a, _b: False)
    settled = forgesupersede.settle_superseded(Path(), cast('Any', None), PR_REF)
    assert settled == [(old, 'tests/base', tip), (old, 'tests/linux', tip)]
    assert since == [f'refs/remotes/origin/{INTEGRATION_REF}'], 'a PR head reads only its own commits'
    assert {sha for sha, _ in posts} == {old}
    assert all(kw['state'] == 'error' and kw['description'].startswith(f'superseded by {tip}') for _, kw in posts)


def test_forge_run_supersede_settles_a_landed_pr_heads_claim_for_the_integration_tip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PR head already contained in the integration ref is superseded by the integration tip, its own claim too."""
    tip, integration = 'a' * 40, 'e' * 40
    history = {tip: [CommitStatus('tests/base', 'pending', HERE.description(), '')]}
    posts = _settle_fixture(monkeypatch, history)
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, ref: tip if ref == PR_REF else integration)
    monkeypatch.setattr(forgesupersede, 'earlier_tips', lambda *_a, **_k: [])
    monkeypatch.setattr(forgesupersede, 'contained', lambda _root, a, b: (a, b) == (tip, integration))
    assert forgesupersede.settle_superseded(Path(), cast('Any', None), PR_REF) == [(tip, 'tests/base', integration)]
    [(sha, kw)] = posts
    assert (sha, kw['description'].startswith(f'superseded by {integration}')) == (tip, True)


def _request_run(tmp_path: Path) -> forgerunstate.Run:
    """A request run a verification seat holds on a PR head, submitted (job 4242)."""
    run = forgerunstate.Run(
        'https://f/o/r.git', SHA, PR_REF, '', str(tmp_path / 'out'), HERE.description(), request='request/tests'
    )
    return dataclasses.replace(run, phase=forgerunstate.SUBMITTED, job_ids=('4242',))


@pytest.mark.parametrize(
    ('case', 'superseded'),
    [
        ('moved', True),  # its ref's tip moved past it: the stale WIP the seat kept for hours
        ('gone', True),  # its PR closed or merged and the ref deleted
        ('landed', True),  # the integration tip already contains its sha
        ('tip', False),  # PLANTED CONTROL: still its ref's tip -- it runs on
        ('carries', False),  # PLANTED CONTROL: moved, but its result carries to the tip (P6)
    ],
)
def test_a_request_run_whose_head_moved_landed_or_is_gone_releases_its_seat_saying_why(
    home: Path, monkeypatch: pytest.MonkeyPatch, case: str, *, superseded: bool
) -> None:
    """Toolchain 2026-12-14: request runs were pinned to their sha and never superseded, so they held the seat.

    A superseded request run cancels every job and settles the request REFUSED AT ITS COMMIT (DONE: no host takes it
    again), naming its tip and the door to ask again there.
    """
    newer, integration = 'd' * 40, 'e' * 40
    tips = {PR_REF: {'moved': newer, 'gone': '', 'carries': newer}.get(case, SHA), INTEGRATION_REF: integration}
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, ref: tips[ref])
    monkeypatch.setattr(
        forgesupersede, 'contained', lambda _root, a, b: case == 'landed' and (a, b) == (SHA, integration)
    )
    monkeypatch.setattr(forgesupersede, 'equivalent', lambda _root, _a, _b: case == 'carries')
    monkeypatch.setattr(forgesupersede, 'data_only', lambda _root, _a, _b: False)
    monkeypatch.setattr(forgesupersede, 'coalesced', lambda _root, _ref: False)  # a request never needs coalescing
    run = _request_run(home)
    tip = forgesupersede.superseding_tip(home, run, cast('Any', None), lambda _line: None)
    if not superseded:
        assert tip == ''
        return
    assert tip == {'moved': newer, 'gone': forgesupersede.REF_GONE, 'landed': integration}[case]
    store, slurm, alarms = _Store(), _Slurm(home / 'r'), []
    forgerunstate.save(run)
    after = forgesupersede.supersede(
        cast('Any', _Client(store)),
        run,
        tip,
        cluster=cast('Any', slurm),
        lease=HOURS6,
        say=lambda _l: None,
        alarm=alarms.append,
        tag='t',
    )
    assert after is None
    assert slurm.cancelled == ['4242'], 'a request result carries to no tip: every job goes, started ones too'
    assert forgerunstate.live('https://f/o/r.git') == ()
    post = store.posts[-1]
    assert post['status'] == 'error'
    assert post['description'].startswith(f'{REFUSED_AT_COMMIT} {forgesupersede.SUPERSEDED_BY} {tip[:12]}')
    assert 'ask again at the tip' in post['description']
    assert [a.kind for a in alarms] == [RUN]


def test_forge_run_supersede_settles_the_requests_on_earlier_heads_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """The door frees a stale request on an earlier head -- waiting, claimed or released retryable -- saying why.

    PLANTED CONTROLS: the tip's own request, a request with a verdict, one already refused, and one publishing stay.
    """
    tip, old = 'a' * 40, 'b' * 40
    held = HERE.description()
    last = dataclasses.replace(HERE, progress='publishing').description()
    history = {
        tip: [CommitStatus('request/tests', 'pending', 'asked by bob', '')],
        old: [
            CommitStatus('request/tests', 'pending', 'asked by bob', ''),
            CommitStatus('request/claimed', 'pending', held, ''),
            CommitStatus('request/retry', 'error', 'released: retryable', ''),
            CommitStatus('request/done', 'success', 'request done: exit 0', ''),
            CommitStatus('request/refused', 'error', f'{REFUSED_AT_COMMIT} no room', ''),
            CommitStatus('request/last', 'pending', last, ''),
        ],
    }
    posts = _settle_fixture(monkeypatch, history)
    monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, ref: tip if ref == PR_REF else 'e' * 40)
    monkeypatch.setattr(forgesupersede, 'earlier_tips', lambda *_a, **_k: [old])
    monkeypatch.setattr(forgesupersede, 'contained', lambda _root, _a, _b: False)
    settled = forgesupersede.settle_superseded(Path(), cast('Any', None), PR_REF)
    assert settled == [(old, context, tip) for context in ('request/claimed', 'request/retry', 'request/tests')]
    assert all(kw['description'].startswith(f'{REFUSED_AT_COMMIT} superseded by {tip[:12]}') for _, kw in posts)


def test_forge_run_supersede_is_a_door_verb(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``forge run supersede --ref <ref>`` routes to the settlement and names each claim it settled."""
    asked: list[str] = []

    def settle(_root: Path, _client: object, ref: str) -> list[tuple[str, str, str]]:
        asked.append(ref)
        return [('b' * 40, 'tests/base', 'a' * 40)]

    monkeypatch.setattr(forgerunshow, 'client_for', lambda _root, **_k: None)
    monkeypatch.setattr(forgesupersede, 'settle_superseded', settle)
    lines: list[str] = []
    monkeypatch.setattr(forgerunshow, 'emit', lambda line, **_k: lines.append(line))
    assert forgerunshow.main(['supersede', '--ref', PR_REF], cwd=tmp_path) == 0
    assert asked == [PR_REF]
    assert lines == [f'{"b" * 12} tests/base: superseded by {"a" * 12}']


def _withdraw_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = SimpleNamespace(integration=INTEGRATION_REF, trunk='main')
    monkeypatch.setattr(forgewithdraw, 'load_policy', lambda _root: policy)
    monkeypatch.setattr(forgewithdraw, 'tip_of', lambda _root, _ref: SHA)


def test_forge_run_withdraw_releases_a_pr_tips_claim_retryable_and_its_seat_cancels_the_unstarted_tasks(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """User ruling 2026-12-02: the tip's OWN claim is released RETRYABLE; the seat's next tick withdraws the run.

    The forge write is the cancel request: the part is open again (never judged failed), and the owning seat
    withdraws the run's pending tasks and drops it, posting nothing more.
    """
    store, alarms, slurm = _Store(), [], _Slurm(home / 'r')
    _submitted_run(home, store, slurm, ref=PR_REF)
    _withdraw_policy(monkeypatch)
    posts = len(store.posts)
    tip, released = forgewithdraw.withdraw_tip(Path(), cast('Any', _Client(store)), PR_REF, 'integration run')
    assert (tip, released) == (SHA, ['tests/linux'])
    post = store.posts[-1]
    assert (post['status'], post['description'].startswith(forgewithdraw.WITHDRAWN)) == ('error', True)
    assert post['description'].startswith(RETRYABLE), 'back to the queue, never judged failed'
    release = CommitStatus(context='tests/linux', state='error', description=post['description'], url='')
    assert assess([release], 'tests/linux', me=HERE, now=NOW)[0] == OPEN
    assert _tick(store, slurm, alarms=alarms) is None
    assert slurm.withdrawn[-1:] == ['4242'], 'its unstarted tasks are cancelled'
    assert (slurm.cancelled, len(store.posts), alarms) == ([], posts + 1, [])
    assert forgerunstate.live('https://f/o/r.git') == ()


@pytest.mark.parametrize('ref', [INTEGRATION_REF, 'main'])
def test_forge_run_withdraw_refuses_the_integration_branch_and_the_trunk_by_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ref: str
) -> None:
    """Withdrawing integration (or the trunk) is never this verb's job: refused by name, nothing written."""
    store = _Store()
    store.add('pending', HERE.description())
    _withdraw_policy(monkeypatch)
    monkeypatch.setattr(forgerunshow, 'client_for', lambda _root, **_k: _Client(store))
    lines: list[str] = []
    monkeypatch.setattr(forgerunshow, 'emit', lambda line, **_k: lines.append(line))
    assert forgerunshow.main(['withdraw', '--ref', ref], cwd=tmp_path) == 1
    assert len(store.posts) == 1, 'nothing written'
    [said] = lines
    assert ref in said
    assert ('integration branch' if ref == INTEGRATION_REF else 'trunk') in said


def test_forge_run_withdraw_with_no_live_claim_is_a_no_op_that_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A tip whose part holds a verdict has no live claim: nothing is written, the line says so, exit 0."""
    store = _Store()
    store.add('success', 'scope=full ran=3 hands=')
    _withdraw_policy(monkeypatch)
    monkeypatch.setattr(forgerunshow, 'client_for', lambda _root, **_k: _Client(store))
    lines: list[str] = []
    monkeypatch.setattr(forgerunshow, 'emit', lambda line, **_k: lines.append(line))
    assert forgerunshow.main(['withdraw', '--ref', PR_REF], cwd=tmp_path) == 0
    assert len(store.posts) == 1
    assert lines == [f'{PR_REF} at {SHA[:12]}: no live claim -- nothing withdrawn']


def test_forge_run_withdraw_says_what_it_released_and_what_the_seat_will_cancel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The door names each released claim, the cancel request the seat acts on next tick, and the re-offer."""
    store = _Store()
    store.add('pending', HERE.description())
    _withdraw_policy(monkeypatch)
    monkeypatch.setattr(forgerunshow, 'client_for', lambda _root, **_k: _Client(store))
    lines: list[str] = []
    monkeypatch.setattr(forgerunshow, 'emit', lambda line, **_k: lines.append(line))
    assert forgerunshow.main(['withdraw', '--ref', PR_REF], cwd=tmp_path) == 0
    assert lines[0] == f'{SHA[:12]} tests/linux: claim released retryable'
    assert 'next tick' in lines[1]
    assert lines[2] == f'{PR_REF} is offered again on a later tick'


@pytest.mark.parametrize(
    ('scope', 'reach', 'narrowed'),
    [
        (INCREMENTAL, frozenset({'tests/test_a.py'}), True),  # a PR head runs only the files its diff reaches
        (FULL, frozenset({'tests/test_a.py'}), False),  # PLANTED CONTROL: the integration tip runs everything
        (INCREMENTAL, None, False),  # any doubt about the reach runs everything
        (INCREMENTAL, frozenset(), False),  # nothing reached is no run of nothing: everything runs
    ],
)
def test_an_incremental_run_submits_only_the_test_files_its_diff_reaches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str, reach: frozenset[str] | None, *, narrowed: bool
) -> None:
    """``RunSpec.only`` is the one incremental switch :mod:`lab_commons.hpc.run` reads (user ruling 2026-11-07).

    The selection is by TEST FILE: every collected id of a reached file runs, a collection error of one is kept.
    """
    seen: list[Any] = []
    monkeypatch.setattr(forgeslurm, 'vocabulary_at', lambda _root, _sha: None)
    monkeypatch.setattr(forgeslurm, 'seat_builds', lambda _root, _sha: None)
    monkeypatch.setattr(forgeslurm, 'submit_run', lambda spec, *_a, **_k: seen.append(spec) or {'rounds': []})
    monkeypatch.setattr(
        forgescope, 'reached_tests', lambda _root, ref, sha: reach if (ref, sha) == ('integ', SHA) else None
    )
    monkeypatch.setattr(forgescope, 'load_policy', lambda _root: SimpleNamespace(integration='integ'))
    cluster = forgeslurm.SlurmCluster(tmp_path, cast('Any', SimpleNamespace(grants=[])), Config(), lambda _g: None)
    run = forgerunstate.Run('https://f/o/r.git', SHA, PR_REF, 'tests', str(tmp_path), HERE.description(), scope=scope)
    assert cluster.submit(run) == []
    [spec] = seen
    if not narrowed:
        assert (spec.only, spec.scope) == (None, FULL)
        return
    assert spec.scope == INCREMENTAL
    assert 'tests/test_a.py::test_x' in spec.only
    assert 'tests/test_a.py::TestA::test_y[1]' in spec.only
    assert 'tests/test_c.py::test_c' not in spec.only
    assert list(spec.only) == ['tests/test_a.py'], 'a file collection error is matched by its path'


def test_an_oom_ask_grows_from_the_measured_peak_not_the_limit(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GROW FROM MEASUREMENT (lab-commons #147 B): the next ask is the read peak x MEASURED_GROWTH.

    The kill read ``MaxRSS`` 4199 MB at a 4096 MB limit, so ``killed_need_mb`` of the two is asked -- never the
    limit x OOM_GROWTH, which grows a part that measured its need past what it needs.
    """
    manifest = {'shards': [[0, 1], [1, 2]], 'items': [{'ids': ['tests/a.py::t']}, {'ids': ['tests/b.py::t']}]}

    def runner(command: str, _stdin: object) -> str:
        return json.dumps(manifest) if command.startswith('cat ') else _SACCT_KILLED

    asks: list[float] = []
    state = {'rounds': [{'job_ids': ['7'], 'run_dir': '/r0'}, {'job_ids': ['8'], 'run_dir': '/r1'}]}
    monkeypatch.setattr(forgeslurm, 'load_state', lambda *_a: (state, runner))
    monkeypatch.setattr(forgeslurm, 'probe', lambda *_a: None)
    monkeypatch.setattr(forgeslurm, 'grantable_gb', lambda _snapshots: 1000.0)
    monkeypatch.setattr(learned, 'record_ask', lambda _url, _kind, _needs, gb, **_k: asks.append(gb))
    machine: Any = SimpleNamespace(grants=[SimpleNamespace(account=('h', 'u'), slurm_account='acct')])
    cluster = forgeslurm.SlurmCluster(home, machine, Config(), lambda _grant: runner)
    run: Any = SimpleNamespace(job_aliases=(), sha='a' * 40, repo_url='https://f/o/r.git', platform='base')
    record = home / 'run.json.gz'
    record.write_bytes(gzip.compress(json.dumps({'peaks_mb': {}}).encode()))
    cluster.killed(run, record)
    assert asks == [pytest.approx(4199 / 1024 * measured.MEASURED_GROWTH, rel=1e-12, abs=0.0)]


def _retire(path: Path) -> dict[str, Any]:
    """*path* rewritten the way a run file was stored before the US-spelling rename (2026-11-24)."""
    raw = json.loads(path.read_text(encoding='utf-8'))
    old = {('artefact' if key == 'artifact' else key): value for key, value in raw.items()}  # spelling-ignore-line
    path.write_text(json.dumps(old, indent=2), encoding='utf-8')
    return old


def test_an_old_spelling_record_beside_a_current_one_is_named_and_the_current_one_read(home: Path) -> None:
    """Ada 2026-11-25: one retired-key record crashed every serve tick; refused BY NAME, the rest advance."""
    run = _start(home, _Store())
    old = forgerunstate.save(dataclasses.replace(run, sha='d' * 40))
    _retire(old)
    heard: list[str] = []
    assert forgerunstate.live(run.repo_url, refused=heard.append) == (run,)
    assert len(heard) == 1
    assert heard[0].split(maxsplit=1)[0] == str(old), 'the refusal names the file first: the alarm is about it'
    assert 'artefact` is retired (renamed, now `artifact`)' in heard[0]  # spelling-ignore-line
    assert forgerunstate.MIGRATE in heard[0]
    with pytest.raises(forgerunstate.RetiredKeys):
        forgerunstate.live(run.repo_url)


def test_a_key_no_schema_declares_is_refused_not_a_crash(home: Path) -> None:
    """PLANTED CONTROL for the general case: an undeclared key is a named refusal, never a TypeError."""
    run = _start(home, _Store())
    (path,) = forgerunstate.directory().glob('*.json')
    path.write_text(json.dumps({**json.loads(path.read_text(encoding='utf-8')), 'stray': 1}), encoding='utf-8')
    with pytest.raises(forgerunstate.ForeignSchema, match=r"\['stray'\].*squeue --me"):
        forgerunstate.live(run.repo_url)


def test_migrate_dry_run_writes_nothing_and_apply_makes_both_records_read(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _start(home, _Store())
    old_run = dataclasses.replace(run, sha='d' * 40, artifact='a-run-id')
    old = forgerunstate.save(old_run)
    before = _retire(old)
    stamp = old.stat().st_mtime_ns
    assert forgerunstate.main(['migrate']) == 0
    assert 'would rename artefact -> artifact' in capsys.readouterr().out  # spelling-ignore-line
    assert json.loads(old.read_text(encoding='utf-8')) == before, 'the dry run wrote nothing'
    assert forgerunstate.main(['migrate', '--apply']) == 0
    assert 'renamed artefact -> artifact' in capsys.readouterr().out  # spelling-ignore-line
    assert old.stat().st_mtime_ns == stamp, 'the run keeps its place in the live order'
    assert set(forgerunstate.live(run.repo_url)) == {run, old_run}
    assert forgerunstate.migrate(apply=True) == (), 'migrated once: nothing left to migrate'


def test_migrate_leaves_a_record_carrying_both_spellings_as_it_is(home: Path) -> None:
    _start(home, _Store())
    (path,) = forgerunstate.directory().glob('*.json')
    raw = {**json.loads(path.read_text(encoding='utf-8')), 'artefact': 'x'}  # spelling-ignore-line
    path.write_text(json.dumps(raw), encoding='utf-8')
    (line,) = forgerunstate.migrate(apply=True)
    assert 'nothing written' in line
    assert json.loads(path.read_text(encoding='utf-8')) == raw


def _prep_cluster(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: dict[str, Any]) -> forgeslurm.SlurmCluster:
    monkeypatch.setattr(forgeslurm, 'load_state', lambda *_a: (state, None))
    machine: Any = SimpleNamespace(grants=[SimpleNamespace(account=('h', 'u'))])
    return forgeslurm.SlurmCluster(tmp_path, machine, Config(), lambda _grant: None)


def test_a_run_whose_prep_left_before_round_zero_is_submitted_never_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """lab-commons arch-prep-job: ``submit_run`` records the prep job and ``rounds=[]``; round 0 comes with a gather.

    A run whose prep job left Slurm while round 0 is not yet planned has no round and no orphan -- read as
    "never submitted" it was released and its prep thrown away. Its prep job id is a submitted id.
    PLANTED CONTROL: a state with no prep job and no round is nothing submitted.
    """
    run: Any = SimpleNamespace(sha='a' * 40, platform='base')
    assert _prep_cluster(tmp_path, monkeypatch, {'rounds': [], 'prep_job': {'job_id': 77}}).submitted(run) == ['77']
    assert _prep_cluster(tmp_path, monkeypatch, {'rounds': []}).submitted(run) == []
    both = {'rounds': [{'job_ids': ['78']}], 'prep_job': {'job_id': 77}}
    assert _prep_cluster(tmp_path, monkeypatch, both).submitted(run) == ['77', '78']


def test_the_submit_reports_the_prep_job_and_round_zero_is_planned_by_a_gather_with_the_carry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``carry`` moved from ``submit_run`` to ``gather_run``. PLANTED CONTROL: a run with a round settles as before."""
    asked: dict[str, Any] = {}
    monkeypatch.setattr(forgeslurm, 'vocabulary_at', lambda _root, _sha: None)
    monkeypatch.setattr(forgeslurm, 'seat_builds', lambda _root, _sha: None)
    monkeypatch.setattr(forgeslurm, 'scoped_files', lambda _root, _run: None)
    monkeypatch.setattr(
        forgeslurm, 'submit_run', lambda _spec, *_a, **kw: asked.update(kw) or {'rounds': [], 'prep_job': {'job_id': 9}}
    )
    cluster = _prep_cluster(tmp_path, monkeypatch, {'rounds': [], 'prep_job': {'job_id': 9}})
    run = forgerunstate.Run('https://f/o/r.git', SHA, PR_REF, 'tests', str(tmp_path), HERE.description())
    assert cluster.submit(run) == ['9']
    assert 'carry' not in asked, 'the submit no longer takes the carry'
    gathered: list[Any] = []
    settled: list[str] = []
    real_gather = inspect.signature(forgeslurm.gather_run)

    def gather(*args: object, **kw: object) -> None:
        real_gather.bind(*args, **kw)  # the call must fit lab-commons' signature, not a fake's
        gathered.append(kw['carry'])

    monkeypatch.setattr(forgeslurm, 'gather_run', gather)
    monkeypatch.setattr(forgeslurm, 'settle', lambda *_a, **_k: settled.append('settle') or forgeslurm.PENDING)
    monkeypatch.setattr(forgeslurm, 'where', lambda *_a, **_k: None)
    monkeypatch.setattr(forgeslurm, 'held_by_a_limit', lambda *_a: '')
    assert cluster.gather(run) is None
    assert len(gathered) == 1
    assert callable(gathered[0])
    assert settled == []
    planned = _prep_cluster(tmp_path, monkeypatch, {'rounds': [{'job_ids': ['10']}], 'prep_job': {'job_id': 9}})
    assert planned.gather(run) is None
    assert (len(gathered), settled) == (1, ['settle'])


def test_a_held_run_of_a_per_feature_ref_is_cancelled_and_released_as_no_landing_candidate(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D558 and the user, 2026-12-07: the hosts spent their claims on per-feature heads while task tips starved.

    A held run whose ref lands nothing has every job cancelled, started ones too, and its claim released naming
    why. PLANTED CONTROL: the same run of a task's integration branch is kept.
    """
    for ref, kept in (('pr/v1/old-feature', False), (PR_REF, True)):
        store, alarms, slurm = _Store(), [], _Slurm(home / ref.replace('/', '-'))
        with monkeypatch.context() as before:  # submitted before D558 made its ref no landing candidate
            before.setattr(forgesupersede, 'landing', lambda *_a: True)
            _submitted_run(home, store, slurm, ref=ref)
        monkeypatch.setattr(forgerun, 'tip_of', lambda _root, _ref: SHA)
        monkeypatch.setattr(forgesupersede, 'tip_of', lambda _root, _ref: SHA)
        slurm.started = ['4242']
        after = _tick(store, slurm, alarms=alarms)
        if kept:
            assert after is not None
            assert slurm.cancelled == []
            continue
        assert after is None
        assert slurm.cancelled == ['4242']
        post = store.posts[-1]
        assert post['status'] == 'error'
        assert 'released: pr/v1/old-feature is not a landing candidate (D558)' in post['description']
