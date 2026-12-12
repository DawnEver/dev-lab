"""A cluster seat admits against each grant's CONCURRENT-core ceiling; a ``cpu`` refusal names it (U-HPC-CONCURRENT).

The user (2026-12-03): "not a 24 h total -- at most 16 cores at once"; (2026-12-04) 16 on a verification grant,
whose main job is testing, and no cap on a research one. The ceiling is the grant's ``concurrent_cores``
(:attr:`lab_commons.hpc.grants.Grant.concurrent_cores`, derived from its Slurm account, D182/D183);
what its pending and running tasks hold counts against it, and a part that does not fit is told the ceiling, its source,
the use and the door.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from lab_commons.compute.model import Candidate, Resources, Supply
from lab_commons.hpc.grants import Grant
from lab_commons.hpc.slurm import Held, Quota, Snapshot

from dev_lab.dev.forgeslurm import cores_held
from dev_lab.dev.forgetake import ClaimPass

NOW = datetime(2026, 12, 4, tzinfo=UTC)
WANTED = Candidate('r', 'main', 'a' * 40, 'base', 'part', NOW, 'slurm:u')
HELD = 'concurrent_cores: u/acct holds 14 of 16 from acct cores = 16 (pending + running)'


def _pass(cpu: float) -> ClaimPass:
    none = cast('Any', None)
    return ClaimPass(
        Path(), none, SimpleNamespace(hpc=True), none, NOW, none, None, dry_run=True, repo='r',  # a cluster seat
        supply=Supply('slurm:u', Resources({'cpu': cpu})),
        size=lambda _w, _n: {'cpu': 4.0}, cores_held=HELD,
    )  # fmt: skip


def test_a_cpu_refusal_names_the_ceiling_the_use_and_the_door() -> None:
    why = _pass(2.0)._admission(WANTED, frozenset())
    assert why.startswith(f'not admitted: lacking cpu (4 asked, 2 free); {HELD}')
    assert 'MEASURED GrpTRES cpu' in why, 'the door (user 2026-12-10): the ceiling is measured, not declared'
    assert _pass(8.0)._admission(WANTED, frozenset()) == '', 'PLANTED CONTROL: room admits'


def test_the_held_line_reads_each_grants_ceiling_against_its_pending_and_running_cores() -> None:
    grant = Grant(
        user='u', hosts=('h',), slurm_account='acct', concurrent_cores=16, concurrent_cores_source='acct cores = 16'
    )
    quota = Quota(account='acct', cpus=96, mem_mb=None, gpus=None, default_qos='normal')
    snapshot = Snapshot(nodes=(), partitions={}, quota=quota, usage={'forge': Held(1, 8.0), '': Held(1, 6.0)})
    assert cores_held([(grant, snapshot)]) == HELD
    assert cores_held([(Grant(user='u', hosts=('h',), slurm_account='acct'), snapshot)]) == '', (
        'PLANTED CONTROL: no ceiling, nothing to name'
    )
