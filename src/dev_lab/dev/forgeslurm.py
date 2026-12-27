"""THE SLURM SIDE OF A CLUSTER RUN -- :class:`dev_lab.dev.forgerunstate.Cluster` through this login node's shell.

Everything here runs ON the cluster login node (``lab_commons.hpc``'s own shell, never ``ssh``):
submitting and gathering a run, where its jobs stand (:func:`progress_text`, the phrase its claim
carries), cancelling a run no limit lets start, the outcomes a run CARRIES from the nearest earlier runs of its env --
finished records and the finished shards of superseded ones (:mod:`dev_lab.dev.forgecarry`) -- and the
account's STANDING read locally each tick -- its supply
(cpu, memory, the QOS's remaining submissions over every grant and the machine file's declared tools,
:class:`lab_commons.hpc.provider.SlurmAccount` and the one seat provider, and the home's FILE headroom read by
:func:`dev_lab.dev.diskusage.read_usage`), the last day's core-hours per run from ``sacct``,
and the partitions, quota and storage a host card publishes. An unreadable quota is stated on the card
(``storage: unread``) and leaves files uncapped; a home at its file limit claims nothing and the card says so.

A JOB SLURM KILLED IS READ, NAMED AND LEARNED (:meth:`SlurmCluster.killed`; Ada 2026-10-25, 24 h: 71
``OUT_OF_MEMORY`` jobs and 14 % ``TIMEOUT``, none visible on a PR). ``sacct`` gives each its ask and its use
(``ReqMem``/``MaxRSS``, ``Timelimit``/``Elapsed``); a LIGHT OOM's need, grown from its measured peak, is
recorded (:func:`~lab_commons.compute.learned.record_kills`) and held to the most any grant gives
(:func:`~lab_commons.hpc.plan.grantable_gb`), so the part's next run asks for more. A TIMEOUT needs nothing
here: the gather already keeps a killed item's floor (:meth:`lab_commons.compute.measured.Measured.killed`).

A FORGE JOB WHOSE RUN IS GONE IS CANCELLED (:meth:`SlurmCluster.strays`; Ada 2026-10-25: 25 % of a day's
core-hours). A run whose ref is gone cancels its own jobs (:func:`dev_lab.dev.forgesupersede.supersede`); a job
no run file names at all -- its run lost to another owner, or dropped -- had nobody to cancel it.

A RUNNING FORGE TASK THAT STOPPED PROGRESSING IS CANCELLED (:meth:`SlurmCluster.stalled`; Ada 2026-10-24..26:
eight tasks of long-superseded shas ran 34-41 h at 100 % of a core, each on one hung test, until a human
cancelled them -- RUNNING read as healthy). The bound is the task's OWN manifest: the per-test walls the item
runner kills at (:class:`lab_commons.hpc.builds.ItemWall`), times :data:`dev_lab.dev.slurmstall.STALL_MULTIPLE`.
Every task, whatever its run -- current, draining for a newer tip, or one no run file names -- is judged, every tick.
"""

from __future__ import annotations

import functools
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from lab_commons.box.providers import account_seats
from lab_commons.compute import learned
from lab_commons.compute.measured import Measured
from lab_commons.compute.presence import cached
from lab_commons.config import config_path, section
from lab_commons.hpc.account import ClusterAccount
from lab_commons.hpc.accountcores import measured_grants
from lab_commons.hpc.allocation import resolve
from lab_commons.hpc.cluster import Runner, Unreachable, probe, scancel, submitter
from lab_commons.hpc.config import Config
from lab_commons.hpc.gather import gather_run
from lab_commons.hpc.grants import Grant, Machine, Session, load_grants
from lab_commons.hpc.layout import local_root
from lab_commons.hpc.needsets import vocabulary_at
from lab_commons.hpc.plan import grantable_gb
from lab_commons.hpc.progress import Progress, held_by_a_limit, where
from lab_commons.hpc.provider import SlurmAccount, unmeasured
from lab_commons.hpc.records import held_cells, run_shas
from lab_commons.hpc.run import _STARTED as STARTED  # the one spelling of a started task's squeue states
from lab_commons.hpc.run import NoRoom, cancel_run, job_name, load_state, submit_run, withdraw_pending
from lab_commons.hpc.shell import RunSpec
from lab_commons.hpc.slurm import FORGE_SESSION, Snapshot
from lab_commons.hpc.watch import PENDING, settle
from lab_commons.resources import Engine

from dev_lab.dev import cargostep, cargowall, casestep, hpcusage, quotawatch
from dev_lab.dev.diskusage import Usage, read_usage
from dev_lab.dev.forgeaffinity import NEAR_ITS_QUOTA
from dev_lab.dev.forgecarry import carry_from, env_carries, read_by
from dev_lab.dev.forgedemand import seat_builds
from dev_lab.dev.forgeoom import learn_floors, oom_floors, task_files, task_items
from dev_lab.dev.forgerecords import read_allocation
from dev_lab.dev.forgerunstate import Cluster, Draining, Killed, Run, Stalled, Standing, Started, Unrecorded
from dev_lab.dev.forgescope import scoped_files
from dev_lab.dev.forgestuck import parse_duration, remote_path
from dev_lab.dev.hpcaccount.prep import proven
from dev_lab.dev.partrows import needs_of_row
from dev_lab.dev.slurmkilled import KILLED_FIELDS, killed_jobs
from dev_lab.dev.slurmstall import FORGE_JOB, stalled_tasks

__all__ = [
    'SlurmCluster',
    'progress_text',
    'slurm_cluster',
    'standing_of',
]


def progress_text(where_: Progress) -> str:
    """The phrase a status description carries: ``queued 3/93``, ``running 40/93 done 12/93``, ``gathering``."""
    if where_.finished:
        return 'gathering'
    if where_.running == 0 and where_.done == 0:
        return f'queued {where_.pending}/{where_.shards}'
    return f'running {where_.running}/{where_.shards} done {where_.done}/{where_.shards}'


def _home_quota() -> Usage | None:
    return read_usage(Path.home(), cluster=True)


@dataclass(frozen=True)
class SlurmCluster:
    """:class:`Cluster` through ``lab_commons.hpc`` and this login node's own shell (:func:`slurm_cluster`)."""

    root: Path
    machine: Machine
    config: Config
    connect: Callable[[Grant], Runner]
    quota: Callable[[], Usage | None] = _home_quota

    def _runners(self) -> dict[tuple[str, str], Runner]:
        return {grant.account: self.connect(grant) for grant in self.machine.grants}

    def submitted(self, run: Run) -> list[str]:
        """The job ids ``hpc`` recorded for *run*'s sha -- its prep job, then every round's; ``[]`` when none.

        The prep job counts (lab-commons #arch-prep-job): a run whose prep left Slurm before round 0 is planned has
        no round yet, and it was submitted all the same -- never settled as "never submitted".
        """
        try:
            state, _ = load_state(run.sha, run.platform, self.machine, self._runners())
        except Unreachable:  # no host answered: nothing is known, which is never "nothing submitted"
            raise
        except RuntimeError:  # no state.json: nothing was submitted, or it died before writing one
            return []
        return job_ids(state)

    def finished(self, run: Run) -> bool:
        """Whether the recorded run of *run*'s sha and part ended: its state holds the record it was folded into."""
        return 'record' in load_state(run.sha, run.platform, self.machine, self._runners())[0]

    def orphans(self, run: Run) -> list[str]:
        """Jobs Slurm holds under this account with *run*'s job name (``run-<sha12>-<part>``), one id per array.

        An upgraded run's jobs may bear an older name too (:attr:`Run.job_aliases`); squeue is asked for every one.

        ``%F`` is the array's own job id: ``%i`` spells a pending array as ``7683032_[12-68%1]``, which
        ``scancel`` refuses, and that refusal crashed every tick of a host holding one (Ada, 2026-10-14).
        """
        shell = self.connect(self.machine.grants[0])
        names = ','.join((job_name(run.sha, run.platform), *run.job_aliases))
        return sorted(set(shell(f'squeue -h --me -n {names} -o %F', None).split()))

    def submit(self, run: Run) -> list[str]:
        """Fetch, build, collect, plan and submit round 0 (:func:`lab_commons.hpc.run.submit_run`)."""
        spec = RunSpec(
            sha=run.sha,
            repo_url=run.repo_url,
            collect=run.collect,
            vocabulary=vocabulary_at(self.root, run.sha),
            part=run.platform,
            pack_from=self.root,
            builds=cargowall.cold_priced(run.platform, seat_builds(self.root, run.sha), self.root, run.sha),
            only=scoped_files(self.root, run),
            **entry_of(run.platform, run.request),
        )
        state = submit_run(
            spec,
            self.machine,
            self.connect,
            policy=self.config.policy,
            history=learned.learned(run.repo_url),
        )
        return job_ids(state)

    def carry(self, sha: str, env: str, part: str) -> dict[str, tuple[dict[str, Any], str, str]]:
        """The cells *sha*'s run of *part* takes from its own earlier run and the nearest earlier runs of that part.

        Its own earlier run is one stopped before it ended -- released retryable and claimed again -- whose
        finished shards stand as they are (:func:`dev_lab.dev.forgecarry.carry_from`).

        A run of another part ran other ids; a run of another env is read only where the committed lock moved
        between them (:func:`dev_lab.dev.forgecarry.env_carries`) -- the lock is the env, and the carry then keeps
        only the outcomes no moved distribution reaches.
        """
        runners = self._runners()
        held: dict[str, Mapping[str, tuple[dict[str, Any], str]]] = {}
        shas = run_shas(self.machine, runners, part)
        for ancestor in read_by(self.root, sha, shas):
            state, shell = load_state(ancestor, part, self.machine, runners)
            if state.get('platform') == part and env_carries(
                self.root, ancestor, sha, env_a=str(state.get('env', '')), env_b=env
            ):
                held[ancestor] = held_cells(state, shell)
        return carry_from(self.root, sha, held)

    def tree(self, run: Run) -> Path:
        """``<root>/runs/<sha>/tree`` under this account's declared root (:mod:`lab_commons.hpc.layout`)."""
        return Path(local_root().root, 'runs', run.sha, 'tree')

    def gather(self, run: Run) -> Path | None:
        """One :func:`lab_commons.hpc.watch.settle` without waiting: the record it wrote, or ``None`` while pending.

        A run whose job pends on an ACCOUNT limit with nothing running past the stall bound
        (:func:`lab_commons.hpc.progress.held_by_a_limit`) is given back: its jobs are cancelled and :class:`NoRoom`
        releases the claim RETRYABLE. Nothing is learned: a limit is contention, never an under-priced need.
        """
        output = Path(run.output)
        if self._plans_round_zero(run):
            return None
        if settle([run.sha], self.machine, self.connect, self.config, output, part=run.platform, sleep=None) == PENDING:
            policy = self.config.policy
            why = held_by_a_limit(where(run.sha, run.platform, self.machine, self.connect, policy=policy), policy)
            if why:
                self.cancel(run)
                raise NoRoom(why)
            return None
        records = sorted(output.glob(f'run-{run.sha}-{run.platform}-*.json.gz'), key=lambda path: path.stat().st_mtime)
        if not records:
            msg = f'the run of {run.sha[:12]} ended without a record in {output}; its lines above say why'
            raise Unrecorded(msg)
        return records[-1]

    def _plans_round_zero(self, run: Run) -> bool:
        """Whether *run* has no round yet: its gather plans round 0 once the prep job left Slurm, with the carry.

        ``carry`` is a gather argument (:func:`lab_commons.hpc.gather.gather_run`): round 0 is planned from the
        collection the prep job wrote, so the cells *run* takes from earlier runs are named there.
        """
        state, _ = load_state(run.sha, run.platform, self.machine, self._runners())
        if 'record' in state or state.get('rounds') or not state.get('prep_job'):
            return False
        gather_run(
            run.sha,
            run.platform,
            self.machine,
            self.connect,
            cost=self.config.cost,
            policy=self.config.policy,
            carry=functools.partial(self.carry_of, run),
        )
        return True

    def carry_of(self, run: Run, env: str) -> dict[str, tuple[dict[str, Any], str, str]]:
        """:meth:`carry` of *run*'s sha and part, for the env key its prep job's build reported."""
        return self.carry(run.sha, env, run.platform)

    def killed(self, run: Run, record: Path | None = None) -> tuple[Killed, ...]:
        """*run*'s jobs Slurm killed for memory or time (:mod:`dev_lab.dev.slurmkilled`); an OOM's need is learned.

        A LIGHT OOM task raises the part's ask, grown from its measured peak and held to the most any grant gives
        (:func:`~lab_commons.compute.learned.record_kills`); a task that ran the run's heavy file, or whose need is
        heavy, never sizes the part (Ada 2026-11-09: 324-412 GB asked by ~7200 light files). Each file an OOM task
        ran is floored at its ask (:mod:`dev_lab.dev.forgeoom`), in the learned table and in *record*, the run
        record every host folds -- so a heavy file is packed alone at its own floor.
        """
        state, shell = load_state(run.sha, run.platform, self.machine, self._runners())
        ids = [str(job) for one in state['rounds'] for job in one['job_ids']]
        if not ids:
            return ()
        found = killed_jobs(shell(f'sacct -n -P -j {",".join(ids)} -o {KILLED_FIELDS}', None))
        oom = [one for one in found if one.state == 'OUT_OF_MEMORY']
        if oom:
            grants = self.machine.grants
            ceiling = grantable_gb([(g, probe(self.connect(g), g.slurm_account)) for g in grants])
            items = task_items(state, shell, [one.job for one in found])
            learned.record_kills(
                run.repo_url,
                needs_of_row(run.platform),
                [(one.asked_mb, one.used_mb, task_files(items.get(one.job, ()))) for one in oom],
                heavy=state.get('heavy', ()),
                safety=self.config.policy.safety,
                ceiling_gb=ceiling,
            )
            learn_floors(run.repo_url, oom_floors(found, items), record)
        return found

    def progress(self, run: Run) -> str:
        """Where the run's current job is, from the cluster's run state and one ``squeue``."""
        return progress_text(where(run.sha, run.platform, self.machine, self.connect, policy=self.config.policy))

    def rounds(self, run: Run) -> list[dict[str, Any]]:
        """The run state's rounds, read on this login node (:func:`lab_commons.hpc.run.load_state`)."""
        state, _ = load_state(run.sha, run.platform, self.machine, self._runners())
        return list(state.get('rounds', []))

    def handed(self, run: Run) -> dict[str, str]:
        """The run state's ``handed``: each test it leaves to another part, with that part's name."""
        state, _ = load_state(run.sha, run.platform, self.machine, self._runners())
        return dict(state.get('handed', {}))

    def cancel(self, run: Run) -> list[str]:
        """``scancel`` every recorded round of *run* and any job of its name Slurm still holds."""
        return cancel_run(run.sha, run.platform, self.machine, self.connect, also=run.job_ids, aliases=run.job_aliases)

    def strays(self, held: Callable[[], set[str]]) -> list[str]:
        """Cancel this account's forge jobs whose name *held* does not return; the ids cancelled, one per array.

        Squeue is read BEFORE *held*: a run file is saved before its sbatch (``submitting``), so a job seen
        here whose name is not held has no run left -- never one submitted between the two reads.
        """
        shell = self.connect(self.machine.grants[0])
        jobs = [line.partition('|') for line in shell("squeue -h --me -o '%F|%j'", None).splitlines()]
        names = held()
        stray = sorted({job for job, _, name in jobs if FORGE_JOB.fullmatch(name) and name not in names})
        if stray:
            scancel(shell, stray)
        return stray

    def stalled(self) -> list[Stalled]:
        """Cancel every RUNNING forge task past its stall bound (:func:`~dev_lab.dev.slurmstall.stalled_tasks`).

        Those cancelled, in queue order.
        """
        shell = self.connect(self.machine.grants[0])
        found = stalled_tasks(shell)
        if found:
            scancel(shell, [one.job_id for one in found])
        return found

    def withdraw(self, run: Run) -> list[str]:
        """Withdraw *run*'s pending tasks, keep its started ones; the ids still started."""
        return withdraw_pending(
            run.sha, run.platform, self.machine, self.connect, also=run.job_ids, aliases=run.job_aliases
        )

    def started_tasks(self, run: Run) -> Draining:
        """*run*'s started tasks, each priced as the packer priced it: its items' estimate times ``policy.safety``.

        The estimate is :meth:`lab_commons.compute.measured.Measured.estimate` over the learned table -- durations,
        floors, overheads, an unmeasured file at ``cost.seconds`` -- and ``policy.safety`` is the margin the plan
        turns it into a ``--time`` with (:func:`lab_commons.hpc.plan.plan`): one source, no new constant. A task
        of no round's manifest is priced at the prior alone. Start and now are both the cluster's clock.
        """
        state, shell = load_state(run.sha, run.platform, self.machine, self._runners())
        names = ','.join((job_name(run.sha, run.platform), *run.job_aliases))
        lines = shell(f"date +%s; squeue -h -r --me -n {names} -o '%i|%M|%T'", None).split()
        now = float(lines[0])
        measured = Measured.of(learned.learned(run.repo_url))
        cost, safety = self.config.cost, self.config.policy.safety
        manifests: dict[str, dict[str, Any]] = {}
        tasks: list[Started] = []
        rows = [row.split('|') for row in lines[1:]]
        pending = sum(1 for *_, at in rows if at == 'PENDING')
        for job_id, elapsed, at in rows:
            if at not in STARTED.split(','):
                continue
            base, _, index = job_id.partition('_')
            ids: list[list[str]] = []
            for one in state['rounds']:
                if base in {str(job) for job in one.get('job_ids', ())} and index.isdigit():
                    run_dir = one['run_dir']
                    if run_dir not in manifests:
                        manifests[run_dir] = json.loads(shell(f'cat {remote_path(run_dir)}/manifest.json', None))
                    start, stop = manifests[run_dir]['shards'][int(index)]
                    ids = [list(item.get('ids', ())) for item in manifests[run_dir]['items'][start:stop]]
            seconds = sum(measured.estimate(ids, cost)[0]) if ids else cost.seconds
            tasks.append(Started(job_id, now - parse_duration(elapsed), seconds * safety))
        rounds = state['rounds']
        ended = len(rounds) > 1 or (bool(rounds) and len(rounds[-1]['shards']) > pending + len(tasks))
        return Draining(now, tuple(tasks), pending, ended)

    def cancel_tasks(self, run: Run, ids: list[str]) -> list[str]:
        """``scancel`` exactly these tasks of *run*, under the account holding its run state."""
        if ids:
            scancel(load_state(run.sha, run.platform, self.machine, self._runners())[1], ids)
        return list(ids)

    def standing(self) -> Standing:
        """Probe EVERY grant locally into one supply; the last day's use and the first grant's partitions and quota.

        The supply also lists AND counts the needs this checkout's prep job proved on a compute node (:func:`proven`):
        a part's demand asks one of each need, and a proven tool is no seat -- every task may run it (``math.inf``).
        """
        grants = self.machine.grants
        probed = measured_grants([(grant, probe(self.connect(grant), grant.slurm_account)) for grant in grants])
        read = [(snapshot, snapshot.quota.default_qos, grant.concurrent_cores) for grant, snapshot in probed]
        usage = self.quota()
        left = quotawatch.admitted_files(usage, policy := quotawatch.declared_lines())
        account = SlurmAccount(read, files=math.inf if left is None else left)
        supply = Engine({self.scope: [account, account_seats(cached())]}).available(self.scope)
        # a need is never probed on the login node: the prep job proved it on a compute node (hpcaccount.prep.TOOLS)
        tools = proven(self.root)  # counted too: a part's demand asks one of each need, and a proven tool is no seat
        counted = {**supply.resources, **{tool: math.inf for tool in tools if not supply.resources[tool]}}
        supply = replace(supply, resources=type(supply.resources)(counted), listed=supply.present | tools)
        snapshot, qos, _ = read[0]
        shell = self.connect(self.machine.grants[0])
        facts: dict[str, object] = {
            'quota_cpus': snapshot.quota.cpus,
            'qos': qos,
            'partitions': {name: part.max_minutes for name, part in snapshot.partitions.items() if part.up},
            'storage': quotawatch.card(usage, policy),
            NEAR_ITS_QUOTA: quotawatch.judge(usage, policy).near,
            'untagged': sum(s.usage[''].tasks for s, _, _ in read if '' in s.usage),  # hpc.slurm.stream_of
        }
        day = hpcusage.parse(shell(hpcusage.COMMAND, None))  # the ONE sacct read: the budget's and the card's
        return Standing(
            supply, day.per_run(), {**facts, 'usage': day.summary()}, grantable_gb(probed), cores_held(probed),
            request_cap=(grants[0].request_cores, grants[0].request_cores_source),
        )  # fmt: skip

    @property
    def scope(self) -> str:
        """What this account's supply is named: ``slurm:<user>``."""
        return f'slurm:{self.machine.grants[0].user}'


def cores_held(probed: Sequence[tuple[Grant, Snapshot]]) -> str:
    """Each ceilinged grant's concurrent-core use, as a ``cpu`` refusal names it; ``''`` when no grant has a ceiling.

    The use is every core the caller's pending and running tasks hold on the account (the standing's ``squeue``),
    the figure admission judges against :attr:`~lab_commons.hpc.grants.Grant.concurrent_cores` (U-HPC-CONCURRENT).
    """
    said = [
        f'{grant.user}/{grant.slurm_account} holds {sum(one.cpus for one in snapshot.usage.values()):g} '
        f'of {grant.concurrent_cores} from {grant.concurrent_cores_source}'
        for grant, snapshot in probed
        if grant.concurrent_cores is not None
    ]
    return f'concurrent_cores: {", ".join(said)} (pending + running)' if said else ''


def entry_of(part: str, request: str = '') -> dict[str, str]:
    """``RunSpec`` ``entry`` and ``items`` of *part* or the request context *request*; none for a pytest part.

    The cargo part's own (:mod:`dev_lab.dev.cargostep`); a case request's (:mod:`dev_lab.dev.casestep`, PROPOSED D9).

    A part whose items are not pytest ids runs one ``module:function`` per item, listed in the prep job
    (lab-commons pr/toolchain/arch-part-entry): exit 0 passes, any other exit rejects, a raise is an environment
    error. Every other part is pytest (``{}``).
    """
    step = casestep if casestep.is_case(request) else cargostep if part == cargostep.PART else None
    return {'entry': step.ITEM_ENTRY, 'items': step.ITEMS_ENTRY} if step is not None else {}


def job_ids(state: dict[str, Any]) -> list[str]:
    """Every job id a run *state* records: its prep job's (``state['prep_job']['job_id']``), then each round's."""
    prep: Mapping[str, Any] = state.get('prep_job') or {}
    rounds: list[dict[str, Any]] = state.get('rounds', [])
    ids = [str(job) for one in rounds for job in one['job_ids']]
    return [str(prep['job_id']), *ids] if prep.get('job_id') else ids


def slurm_cluster(root: Path, seat: ClusterAccount | None) -> SlurmCluster:
    """The cluster of *seat*, through the grants of its account only (another user's home is not this one's)."""
    if seat is None:
        msg = 'this box is not on a cluster (no sbatch); a cluster run advances only on its login node'
        raise ValueError(msg)
    machine = load_grants()
    if machine.session is None:  # an explicit $LC_HPC_SESSION wins; else the forge names its own stream
        machine = replace(machine, session=Session(FORGE_SESSION))
    # an account's machine file reads every family grant its role reaches: its own is the one its render names
    own = section('devhost').get('host', '')
    grants = tuple(g for g in machine.grants if g.user == seat.account and own in ('', f'{g.cluster_name}-{g.user}'))
    if not grants:
        msg = (
            f'no [[hpc.grant]] in {config_path()} has user = "{seat.account}" (the Slurm user this runs as); '
            'add one naming its slurm_account and share so a cluster part can be planned'
        )
        raise ValueError(msg)
    resolved = resolve(machine, lambda: read_allocation(root))
    return SlurmCluster(root, Machine(session=resolved.session, grants=grants), Config(), submitter())


def standing_of(build: Callable[[], Cluster]) -> tuple[Cluster | None, Standing | None, str]:
    """The Slurm side and its standing read locally, or why there is none (not on a cluster, no grant)."""
    try:
        slurm = build()
    except (RuntimeError, ValueError) as why:
        return None, None, str(why)
    try:
        return slurm, slurm.standing(), ''
    except (RuntimeError, OSError, ValueError) as why:  # Slurm did not answer: an empty supply claims nothing
        return slurm, Standing(unmeasured('slurm')), str(why)


__provenance__ = ('original',)
