"""THE PREP JOB DOOR: a served repo's environment is built in a Slurm job, never on the login node.

ONE-LOGIN-POLLER (user ruling 2026-11-27): the login node runs one cron poller per account, and its tick does only
git fetch, the forge, claims, ``sbatch``/``squeue``/``sacct``/``scancel``, reading what jobs wrote and deciding
merges. All CPU work -- the venv install, the native build, the ``needs`` probes, moving uv to its pin -- runs in a
Slurm job (measured 2026-11-27: Ada compute nodes reach HTTPS, so downloads too).

So a tick whose repo's inputs (its committed lock among them) moved does not build: it asks :func:`submit` for a
PREP JOB that builds the environment the key names, and serves that repo only once :func:`prepared` reads an
environment stamped with the current key (:data:`~dev_lab.dev.hpcaccount.steps.STAMP`, the deploy's own stamp,
:func:`~dev_lab.dev.hpcaccount.steps.env_key`).

WHAT THE JOB RUNS is this kit's own verb, ``python -m dev_lab.dev.hpcaccount prep-build <repo>``
(:func:`dev_lab.dev.hpcaccount.tick.prep_build`, the line :func:`job_script` writes): uv to its pin, the repo's
``needs`` installed and probed, then :func:`~dev_lab.dev.hpcaccount.steps.build` -- built beside the live env and
published only once it succeeded, so the stamp moves last.

THE TOOLS STAMP (:data:`TOOLS`) is how a need proven on a compute node reaches ADMISSION. The prep job writes, into the
live environment beside its key stamp, each declared ``need`` whose ``--version`` ran on the node in the checkout (so a
``rust-toolchain.toml`` pin applies); the serve's Slurm supply (:meth:`dev_lab.dev.forgeslurm.SlurmCluster.standing`)
lists them as present (:func:`proven`). Measured 2026-11-28 (Ada, ezxmw9): every v1 ``cargo`` part waited
``not admitted: lacking cargo`` -- an account's supply named no tool a probe on the login node could not see, and that
node never runs one. An environment without the stamp is not :func:`prepared`, so the next tick asks the job again.

The job SUBMISSION is lab-commons' (``lab_commons.hpc.prep``); the
interface needed, by name:

    ``submit_env_prep(checkout: Path, key: str, *, python: str, root: str, script: str, kit: str, retry: bool)``

submits *script* (a POSIX shell line) as one Slurm job of the account's grant, keyed by *key*: it never queues a
second job for a key already queued or running, and returns one line saying what it did -- ``submitted job <id>``,
``job <id> already queued for <key>``, ``job <id> failed: <log path>`` -- never raising for a job's failure. A
lab-commons without it is refused by name (:data:`ABSENT`), the repo unserved.

A FAILED JOB IS NEVER A DEAD END (every-wall-teaches; measured 2026-11-28, Ada: a served repo's envprep jobs
failed ``Failed to build a native library through cargo`` before this kit installed cargo, and nothing could ever
retry them). *kit* is this kit's commit (:func:`kit_of`): a failure recorded under another kit predates what builds
the env now and is resubmitted once, naming why. A failure under this kit stays reported, and the line names its
door (:data:`RETRY`): ``hpcaccount prep-retry --account <user> <repo>`` (:mod:`~dev_lab.dev.hpcaccount.prepretry`)
resubmits once with *retry*.

THE JOB'S PARTITION AND QOS ARE THE ACCOUNT'S OWN (:func:`route`, G-PREP-QOS). The declared cluster's
``partitions`` and ``qos`` are shared by every account on it, so one account's legal pair is another's
``Invalid qos specification`` (measured 2026-12-02: research accounts holding only the free association were asked
the costed QOS). Before a submit, this user's associations are read (:data:`ASSOC_COMMAND`) and each grant is
narrowed to the first declared partition its DECLARED slurm_account's association admits, on a QOS that association
holds -- then widened to EVERY declared partition it admits on that same QOS (:func:`~._fleet_kit.cpu_partitions`, the
planner's one-qos rule), so Slurm starts the job wherever it fits first (2026-12-08: envprep jobs asked shortq alone and
sat PENDING for hours on its drained nodes while defq was idle). A partition's declared QOS when the association holds
it (one it lacks passes the partition over); undeclared, the partition's namesake when held, else no ``--qos`` at all --
the association's own default (measured 2026-12-03: asking only named QOSes sent every free-account prep to the one GPU
partition whose declared QOS it held, and found the costed account no route). No legal pair refuses before anything is
submitted (:data:`NO_ROUTE`), naming the association.
"""

from __future__ import annotations

import dataclasses
import getpass
import importlib
import shlex
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.hpc.grants import Grant, Machine, load_grants

from dev_lab.dev import venvpointer
from dev_lab.dev.forgestatus import head_sha
from dev_lab.dev.hpcaccount._fleet_kit import cpu_partitions
from dev_lab.dev.hpcaccount.spec import KIT, Deployment, Repo, checkout_of
from dev_lab.dev.hpcaccount.steps import STAMP

__all__ = [
    'ABSENT',
    'ASSOC_COMMAND',
    'NO_ROUTE',
    'RETRY',
    'TOOLS',
    'Submit',
    'job_script',
    'kit_of',
    'prepared',
    'proven',
    'route',
    'routed',
    'stamp_tools',
    'submit',
]

#: ``(checkout, key, python=, root=, script=, kit=, retry=) -> one line``: submit (or find in flight) *key*'s prep job.
type Submit = Callable[..., str]

# A kit whose lab-commons predates submit_env_prep refuses every repo whose environment is not current by ABSENT,
# never building it here.
#: The fields of one ``sacctmgr -nP show assoc`` row: account, partition, QOS.
_ASSOC_COLUMNS: Final = 3
_MODULE: Final = 'lab_commons.hpc.prep'
_FUNCTION: Final = 'submit_env_prep'
ABSENT: Final = (
    f"{_MODULE}.{_FUNCTION} is absent from this kit's lab-commons: a login-node tick never builds "
    '(ONE-LOGIN-POLLER), so this repo waits for the prep job -- update the kit to a lab-commons that provides it '
    '(lane pr/toolchain/arch-prep-job)'
)


#: The door a failed prep job's line names: resubmit it once, from the workstation.
RETRY: Final = 'python -m dev_lab.dev.hpcaccount prep-retry --account {account} {repo}'


#: The live environment's list of the needs its prep job proved on a compute node, one per line.
TOOLS: Final = '.lab-prep-tools'


def prepared(checkout: Path, key: str) -> bool:
    """Whether *checkout*'s live environment is stamped with *key* and carries its prep job's :data:`TOOLS` stamp."""
    live = venvpointer.current(checkout)
    stamp = live / STAMP
    return stamp.is_file() and stamp.read_text(encoding='utf-8') == key and (live / TOOLS).is_file()


def stamp_tools(checkout: Path, tools: Iterable[str]) -> None:
    """Record *tools* as proven on a compute node in *checkout*'s live environment (the prep job, after its build)."""
    (venvpointer.current(checkout) / TOOLS).write_text(''.join(f'{tool}\n' for tool in sorted(set(tools))), 'utf-8')


def proven(checkout: Path) -> frozenset[str]:
    """The needs *checkout*'s prep job proved on a compute node; none before it stamped them; never probed."""
    stamp = venvpointer.current(checkout) / TOOLS
    if not stamp.is_file():
        return frozenset()
    return frozenset(line.strip() for line in stamp.read_text(encoding='utf-8').splitlines()) - {''}


def job_script(spec: Deployment, repo: Repo) -> str:
    """The shell line a prep job runs: this kit's ``prep-build`` of *repo*, from the kit checkout."""
    kit = checkout_of(spec, next(one for one in spec.repos if one.name == KIT))
    python = venvpointer.shell_interpreter('.')
    return f'cd {shlex.quote(str(kit))} && {python} -m dev_lab.dev.hpcaccount prep-build {shlex.quote(repo.name)}'


def kit_of(spec: Deployment) -> str:
    """The commit of *spec*'s kit checkout -- what builds every environment; a stable placeholder when unreadable."""
    kit = checkout_of(spec, next(one for one in spec.repos if one.name == KIT))
    return (head_sha(kit) if kit.is_dir() else None) or f'unreadable:{kit.as_posix()}'


#: The association read: one ``account|partition|qos`` row per pair (an empty partition: every partition).
ASSOC_COMMAND: Final = 'sacctmgr -nP show assoc user="$(id -un)" format=account,partition,qos 2>&1'
#: How a prep with no legal partition and QOS for its account is refused, before anything is submitted.
NO_ROUTE: Final = 'prep job not submitted: no legal partition and QOS'


def route(grant: Grant, assoc: str) -> Grant | str:
    """*grant* narrowed to the partitions and QOS its slurm_account's association admits; else why none does.

    *assoc* is :data:`ASSOC_COMMAND`'s output. The module docstring gives the rule.
    """
    rows = [line.strip().split('|') for line in assoc.splitlines() if line.count('|') >= _ASSOC_COLUMNS - 1]
    mine = [(row[1], frozenset(filter(None, row[2].split(',')))) for row in rows if row[0] == grant.slurm_account]
    held = ', '.join('|'.join(row[:3]) for row in rows if row[0] == grant.slurm_account)
    if not mine:
        listed = ', '.join('|'.join(row[:3]) for row in rows) or 'none'
        return (
            f'{NO_ROUTE}: {grant.user} holds no association of slurm_account {grant.slurm_account} (sacctmgr: {listed})'
        )
    pairs: list[tuple[str, str]] = []
    for partition in grant.partitions or tuple(dict.fromkeys(part for part, _ in mine if part)) or ('',):
        admits = [qos for part, qos in mine if part in {'', partition}]
        if not admits:
            continue
        allowed = frozenset[str]().union(*admits)
        if asked := grant.qos.get(partition) or grant.account_qos:
            qos = asked if asked in allowed else (None if allowed else '')
        else:
            qos = partition if partition in allowed else ''
        if qos is not None:
            pairs.append((partition, qos))
    if pairs and not pairs[0][0]:
        return dataclasses.replace(grant, partitions=(), qos={}, account_qos=pairs[0][1])
    if pairs:
        legal = dataclasses.replace(grant, partitions=tuple(p for p, _ in pairs if p),
                                    qos={p: q for p, q in pairs if p and q}, account_qos='')  # fmt: skip
        kept = cpu_partitions(legal)
        return dataclasses.replace(legal, partitions=kept, qos={p: legal.qos[p] for p in kept if p in legal.qos},
                                   account_qos=pairs[0][1])  # fmt: skip
    asked = ', '.join(grant.partitions) or 'none declared'
    return (
        f'{NO_ROUTE}: {grant.user} association {held} admits no declared partition ({asked}) on a QOS it holds -- '
        f'declare a partition and QOS of slurm_account {grant.slurm_account} in the cluster table'
    )


def routed(read: Callable[[], str] | None = None) -> Machine | str:
    """The login's machine, each grant narrowed by :func:`route`; why none can submit when no grant routes."""
    machine = load_grants()
    assoc = read() if read is not None else _door.run(['sh', '-c', ASSOC_COMMAND], capture_output=True, text=True,
                                                    encoding='utf-8', check=False).stdout  # fmt: skip
    found = [route(grant, assoc) for grant in machine.grants]
    grants = tuple(one for one in found if isinstance(one, Grant))
    return dataclasses.replace(machine, grants=grants) if grants else '; '.join(map(str, found)) or NO_ROUTE


def submit(
    checkout: Path,
    key: str,
    *,
    python: str,
    root: str,
    script: str,
    kit: str,
    retry: bool = False,
    machine: Callable[[], Machine | str] = routed,
) -> str:
    """lab-commons' prep job for *key*, as one line; :data:`ABSENT` when this kit's lab-commons has none.

    The job runs on *machine*'s grants (default :func:`routed`); a refusal it returns is the line, nothing submitted.
    A failed job's line names :data:`RETRY` for this account and *checkout*'s repo.
    """
    try:
        door = importlib.import_module(_MODULE).submit_env_prep
    except ImportError, AttributeError:
        return ABSENT
    grants = machine()
    if isinstance(grants, str):
        return grants
    said = str(door(checkout, key, python=python, root=root, script=script, kit=kit, retry=retry, machine=grants))
    if said.startswith('job ') and ' failed: ' in said:
        said += ' -- once its cause is fixed, retry: ' + RETRY.format(account=getpass.getuser(), repo=checkout.name)
    return said
