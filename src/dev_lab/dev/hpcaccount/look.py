"""``python -m dev_lab.dev.hpcaccount look --account <user> <what> [<repo>]`` -- a READ-ONLY look at one account.

Measured 2026-11-23: a key-only verification account's tick was hung and nothing could see it -- raw ssh is
forbidden, ``sshhold`` is for a key+TOTP host only (it asked a code there and died), and no ``hpcaccount`` verb read
a process or a log. This door reads, through the grant's own runner (:func:`~dev_lab.dev.hpcaccount.transport.
grant_runner`: the rate-limited, shared key ssh of :mod:`lab_commons.hpc.sshgate`), pinned to the account's declared
login host (where its crontab and its ticks live), ONE of a CLOSED set of reads (:data:`READS`):

* ``processes`` -- this user's processes there: pid, parent, elapsed seconds, command line;
* ``ticks`` -- every tick lock under ``<root>/serve`` and its holder record (pid, start, phase;
  :mod:`dev_lab.dev.tickholder`);
* ``log [<pattern>]`` -- the last :data:`~.lookslurm.LOG_LINES` lines of the account's ONE tick/cron log,
  ``<root>/serve/tick.log`` (:data:`~dev_lab.dev.hpcaccount.spec.TICK_LOG`: one poller per account, ONE-LOGIN-POLLER);
  with an extended regex *pattern*, the last of its lines that match (:func:`~.looktick.log_command`; the pattern
  is judged here and crosses as one quoted word, :func:`~.lookwords.log_pattern`);
* ``kit`` -- the dev-lab kit checkout the tick runs: branch, HEAD, commits behind ``origin/<declared ref>`` as the
  LAST fetch saw it and that fetch's age (it never fetches), the env key the tick computes and whether the venv is
  built for it, the venv in use and the last ``[tick] kit dev-lab`` line, stamped (:func:`~.looktick.kit_command`);
* ``crontab`` -- ``crontab -l``, refused (exit 2) when it holds more than the account's one poller, naming each line
  (ONE-LOGIN-POLLER, :func:`~dev_lab.dev.hpcaccount.cronline.crontab_refusal`);
* ``stuck <path>`` -- why entries under ``~/<path>`` cannot be removed (measured 2026-11-23: 206,412 entries kept
  with "Operation not permitted" and no read could say why): ``id``, the filesystem type, ``ls -ld`` and
  ``lsattr -d`` of every ancestor (GPFS keeps no such flags: ``lsattr`` says so), the owners and modes counted,
  the directories lacking ``u+wx``, and ``stat``/``lsattr``/``getfacl`` of one sample file;
* ``inventory [<path>]`` -- what ``~/<path>`` holds before it is archived or cleaned: each entry's files, bytes and
  newest change, and every git checkout in it judged pushed or NOT PUSHED (:mod:`~dev_lab.dev.hpcaccount.inventory`,
  whose rows are printed instead of the raw lines); no path (or ``.``) is the home root, walked within a wall-clock
  bound (past it: refused, exit 2) and followed by the account's quota (O75); a name may be hidden (``.cache``);
* ``failed`` -- the account's Slurm jobs of the last 24 h (``sacct``), failed first: id, name, state, exit, elapsed,
  CPU time against CPUs allocated (a job at 2 % CPU waits on a lock or the network);
* ``job <id|name>`` -- one job's ``sacct`` rows, then the tail of the log ITS KIND writes, which is never
  ``slurm-%j.out``: an ``envprep-<key12>`` job ``<root>/jobs/envprep/<key12>/prep.log``
  (``lab_commons.hpc.prep``), a ``lab-<name>`` job ``<root>/serve/<name>-<id>.log``
  (:func:`~dev_lab.dev.hpcaccount._fleet_kit.in_job`), a run job ``--output=/dev/null`` (its task log is node-local), so
  the ``results.jsonl`` of its newest run directory under ``<root>/jobs/*/``. Measured 2026-11-30: an integrator
  saw 90 of 201 jobs FAILED on a seat's card and no read could show one job's output;
* ``pending [<job id>]`` -- why this user's pending jobs (or one) wait: ``squeue``'s reason and expected start,
  ``sprio``'s priority factors, ``sshare``'s fair-share, and the ``sacctmgr`` limits of the QOSes they ask and of the
  user's associations -- the cap a ``*Limit`` reason names (:func:`~.lookslurm.pending_command`). Issue #1817: a
  queued job sat pending and no read could say whether priority, fair-share or a QOS limit held it;
* ``assoc`` -- this user's Slurm associations (``sacctmgr show assoc``): account, partition, QOS -- which
  account/partition pair ``sbatch`` accepts. Measured 2026-12-02: three research accounts' prep jobs were refused
  "Invalid account or account/partition combination" and no read could show the pairs;
* ``modules [<pattern>]`` -- the Lmod modules whose name holds *pattern* (a plain token, case-insensitively: ``em``,
  ``edt``, ``electronics``) from ``module -t avail``, ``module -t spider`` when avail lists none, one
  ``name/version`` per line (:func:`~.lookmodule.module_rows`);
* ``where <module> <tool>`` -- after ``module load <module>`` in the read's own shell (nothing persists): the
  modules loaded, the tool's resolved path and its real path. Measured 2026-11-28: the AEDT install had to be
  compared across every account and no read could say which module or path an account resolves;
* ``licenses <module>`` -- after ``module load <module>``: ``lmutil lmstat -a -c <server>`` from the
  module's install (``$ANSYS_INC``, else the ``ansys_inc/vNNN`` root of its resolved solvers), summarized per feature
  as total and in-use seats (:func:`~.lookmodule.license_rows`), then the raw lines (bounded). The server is
  ``$ANSYSLMD_LICENSE_FILE``, else an ``ansyslmd.ini``'s ``SERVER=`` lines
  (:data:`~.lookmodule.LICENSE_SOURCE`, which says the source it used or every file it looked in); LS-DYNA's is
  ``$LSTC_LICENSE_SERVER``, else the module files', queried with ``lstc_qrun -s <server> -R``, else the ANSYS server
  when ``LSTC_LICENSE`` is ``ANSYS`` (reported). ``licenses <module> --on-compute`` runs the same probe in one short
  read-only ``srun`` step on a compute node, on the partition and QOS :func:`~dev_lab.dev.hpcaccount.prep.route`
  gives the account (:func:`~.lookcheckout.compute_step`, bounded);
* ``checkout <module> <tool>`` -- always in a compute step (as ``--on-compute``), any module version: *tool*
  (``mapdl``, ``fluent``, ``lsdyna``) runs its embedded deck (:data:`~.lookcheckout.CHECKOUT_DECKS`) in a scratch
  dir under the account's root, removed on exit, while ``lmstat`` names the features this user holds; then exit
  status, wall time and ONE verdict, printed last -- license checked out, server unreachable, refused, or solver
  failed after checkout (:data:`~.lookcheckout.CHECKOUT_VERDICT`); ``openfoam`` runs a tutorial case two steps, ran
  or failed; ``fluent-diag`` only reads why Cortex dies (:data:`~.lookcheckout.FLUENT_DIAG`). Its only write is that
  scratch dir (user ruling 2026-12-03: the solvers must be measured on Ada);
* ``seats <module>`` -- always in a compute step: MEASURED seat counts without checking a seat out (they are shared
  university seats), each path marked ok or failed with its error (:func:`~.lookmodule.seats_command`): Ansys's own
  ``ansysli_util -printavail`` and ``-liusage``, ``lmstat -a`` against the server's resolved IP, ``lmdiag`` naming
  the failing daemon port; LS-DYNA has no info flag that cannot start a solve, so it is skipped, said;
* ``locks`` -- whether a ``flock`` held on the login host stops a compute node, on the account's own storage
  (:mod:`~.looklock`): a control on the same node, then one short compute step, then ONE verdict. Its only write is
  the probe file under ``<root>/cache``, removed on exit;
* ``tutorials <module>`` -- on the login host, read-only: after ``module load`` and the OpenFOAM environment
  sourced as ``checkout openfoam`` does (:data:`~.lookmodule.FOAM_ENV`), each case under ``$FOAM_TUTORIALS`` (a dir
  with ``system/controlDict``) as ``<path> TAB <solver>``, bounded (:data:`~.lookmodule.TUTORIALS_WALK`), then a count;
* ``find <module> <name>`` -- after ``module load <module>``: every executable file named *name* under the module's
  install roots (``find -maxdepth 6``, bounded; ``ansysedt`` also ``*edt*``, case-insensitive), then
  every ``AnsysEM/*/Linux64`` executable. Measured 2026-12-03: the vendor seats must be measured, and after
  ``module load ansys-uon/2026R1`` neither ``ansysedt`` nor ``lmutil`` was on PATH, so no read could find them;
* ``envlog <key>`` / ``nativelog <key>`` -- the last :data:`~.lookslurm.LOG_LINES` lines of an env (native) build's
  log, ``<root>/envs/<key>.log`` (``<root>/native/<key>.log``), the log a part released ``no part log=...
  class=environment`` names (:func:`~.lookslurm.build_log_door`);
* ``code`` -- which dev_lab the kit's current venv imports (``dev_lab.__file__``), whether that code's
  ``dev_lab.dev.forgehosts`` defines ``staleness``, the kit checkout's HEAD (``<root>/repos/dev-lab``) and its
  ``.venv`` link target, whose name is the build's lock digest and UTC stamp (:mod:`dev_lab.dev.venvcurrent`);
* ``proc <pid>`` -- one process: ``ps`` state, CPU, elapsed and wait channel, ``/proc/<pid>/wchan`` and its first
  :data:`~.lookproc.FD_LINES` open files;
* ``stack <pid>`` -- that process's Python stack (``py-spy dump``: on PATH, else through ``uvx``), else says py-spy
  is unavailable and reads ``proc``. Measured 2026-12-03: a ``forge serve`` sat 40 min in phase "serving <repo>"
  with no child process and no read could say which code it ran or where it waited.

``proc`` and ``stack`` take a decimal pid and read it only when it is a tick holder (``<root>/serve/*.lock.holder``)
or its descendant, walked by ``ps -o ppid=`` on the host; any other pid is
refused (exit 2, :data:`~.lookproc.OUTSIDE_TICK`) naming
the door: ``look ... ticks`` gives the holder's pid, ``look ... processes`` its descendants.

There is no free-form command: each read is a fixed shell line whose only inputs are the declared root, a repo
name of :data:`~.lookwords.REPO_NAME`'s shape, a home-relative path of such names (``stuck``, ``inventory``) and a
quoted ``log`` pattern, so the door cannot write. Anything else is refused naming the set. A verification
account needs this session's integrator role, as every verb (:func:`~dev_lab.dev.hpcaccount.division.reached_machine`).
"""

from __future__ import annotations

import argparse
import functools
import shlex
import subprocess
import tomllib
from collections.abc import Callable, Sequence
from typing import Final

from lab_commons import config as machineconfig
from lab_commons.hpc.cluster import Runner
from lab_commons.hpc.grants import Grant
from lab_commons.log import emit

from dev_lab.dev.hpcaccount import inventory
from dev_lab.dev.hpcaccount.cronline import crontab_refusal
from dev_lab.dev.hpcaccount.division import reached_machine
from dev_lab.dev.hpcaccount.fleet import config_source_of, declared_target, layer_target
from dev_lab.dev.hpcaccount.lookcheckout import checkout_command, compute_step
from dev_lab.dev.hpcaccount.looklock import ASK, holding, lock_rows
from dev_lab.dev.hpcaccount.lookmodule import (
    find_command,
    license_rows,
    licenses_command,
    module_rows,
    modules_command,
    seats_command,
    tutorials_command,
    where_command,
)
from dev_lab.dev.hpcaccount.lookproc import (
    OUTSIDE_TICK,
    PID_DOOR,
    code_command,
    in_tick,
    pid_of,
    proc_command,
    stack_command,
)
from dev_lab.dev.hpcaccount.lookreds import reds_command
from dev_lab.dev.hpcaccount.lookslurm import (
    BUILD_LOGS,
    build_log_command,
    job_command,
    pending_command,
    preps_command,
    runs_command,
)
from dev_lab.dev.hpcaccount.looktick import kit_command, log_command
from dev_lab.dev.hpcaccount.lookwords import home_path, listed_path, module_and
from dev_lab.dev.hpcaccount.prep import ASSOC_COMMAND, route
from dev_lab.dev.hpcaccount.storage import Pin, on_host
from dev_lab.dev.hpcaccount.transport import grant_runner

__all__ = ['EMPTY', 'READS', 'STALE_KIT_DOOR', 'command_of', 'declared_login', 'look', 'main']

#: The door when the kit's lab-commons predates the machine file's schema (a key it does not know).
STALE_KIT_DOOR: Final = (
    "the kit's lab-commons is older than the machine file -- sync it: "
    'python -m dev_lab.dev.dep --sync, run in the kit (or python -m dev_lab.dev.dep --bootstrap <worktree>)'
)
#: The closed set of reads, each with what it shows.
READS: Final = {
    'processes': "this user's processes on the declared login host",
    'ticks': 'every tick lock under <root>/serve and who holds it',
    'log': "the tail of the account's one tick/cron log; with a pattern, of its matching lines (log [<pattern>])",
    'kit': 'the kit checkout the tick runs: branch, HEAD, behind its ref at the last fetch, env key, venv, last line',
    'crontab': 'crontab -l',
    'stuck': 'why entries under ~/<path> cannot be removed (stuck <path>)',
    'inventory': 'what ~/<path> holds: entries, each git checkout pushed or not; no path: the home and its quota',
    'failed': "the account's Slurm jobs of the last 24 h, failed first",
    'assoc': "this user's Slurm associations: account|partition|qos (sacctmgr)",
    'job': "one Slurm job's sacct rows and the tail of its log (job <id|name>)",
    'pending': 'why pending jobs wait: squeue reason, sprio, fair-share, QOS/assoc limits (pending [<job id>])',
    'modules': 'the Lmod modules matching a pattern (modules [<pattern>])',
    'where': 'the path a tool resolves to after module load (where <module> <tool>)',
    'licenses': "license seats per feature, total and in use, of a module's license servers (licenses <module>)",
    'seats': 'measured seat counts per feature, every read-only path marked ok or failed (seats <module>)',
    'checkout': 'a tiny deck run on a compute node: license checked out, status, wall (checkout <module> <tool>)',
    'locks': 'whether a flock held on the login host stops a compute node, measured on the shared storage',
    'tutorials': 'every OpenFOAM tutorial case and its solver, after module load (tutorials <module>)',
    'find': "every executable named <name> under a module's install roots (find <module> <name>)",
    'runs': 'each run under <root>/runs: state and tree ages, repo, recorded; the run files; the queue',
    'reds': (
        'the failed tests of a run still in flight, each with its error, and what runs now (reds <sha> <part>); '
        'with a word after it, every line holding that word, whatever its status'
    ),
    'preps': 'each environment prep under <root>/jobs/envprep: its job id, kit and the #SBATCH lines it submitted',
    'envlog': "the tail of an env build's log, <root>/envs/<key>.log (envlog <key>)",
    'nativelog': "the tail of a native build's log, <root>/native/<key>.log (nativelog <key>)",
    'code': "which dev_lab the kit's venv imports, staleness in it, the kit HEAD and its .venv build",
    'proc': "one tick process's state, wait channel and open files (proc <pid>)",
    'stack': "one tick process's Python stack via py-spy, else proc (stack <pid>)",
}
#: The reads that take an argument: ``stuck`` a home-relative path of such names.
_TAKES = {'stuck': 'path', 'job': 'job id or name', 'proc': 'pid', 'stack': 'pid'}
#: Why each read can print nothing: an empty answer says why it is empty (every-wall-teaches).
EMPTY: Final = {
    'processes': 'no process of this user runs on the declared login host',
    'ticks': 'no tick lock under <root>/serve: no tick runs now (its last output: look ... log)',
    'log': '<root>/serve/tick.log is empty or absent, or no line matches the pattern: the cron poller never wrote '
    "it (look ... crontab); a job's output is in its own log: look ... failed, then look ... job <id|name>",
    'kit': 'the kit read printed nothing: the login shell ran no line',
    'crontab': 'crontab -l printed nothing',
    'stuck': 'the path printed nothing',
    'inventory': 'the path holds nothing',
    'failed': 'sacct lists no job of this user in the last 24 h',
    'assoc': 'sacctmgr lists no association for this user: sbatch accepts no account here',
    'job': 'sacct knows no such job and no log of its kind exists under <root>',
    'pending': 'squeue, sprio, sshare and sacctmgr printed nothing',
    'modules': 'no module matches',
    'where': 'module load printed nothing',
    'licenses': 'module load, lmstat and lstc_qrun printed nothing',
    'checkout': 'the compute step printed nothing',
    'seats': 'the compute step printed nothing',
    'locks': 'no probe file could be made under <root>/cache, or its lock was not taken',
    'find': 'module load printed nothing and no install root was found',
    'tutorials': 'module load and the walk printed nothing',
    'runs': 'the account holds no run, no run file and no queued job',
    'reds': 'the read printed nothing: python3 is missing on the login host',
    'preps': '<root>/jobs/envprep holds no prep script: no environment prep was ever written on this account',
    'envlog': 'tail printed nothing: the env build wrote an empty log',
    'nativelog': 'tail printed nothing: the native build wrote an empty log',
    'code': 'the kit printed nothing: <root>/repos/dev-lab is absent (hpcaccount deploy installs it)',
    'proc': 'ps knows no such process: it ended (look ... ticks)',
    'stack': 'py-spy and ps printed nothing: the process ended (look ... ticks)',
}
_TIMEOUT_S: Final = 120.0


#: The reads that load a module first, each from its one argument string.
_MODULE_READS: Final[dict[str, Callable[[str], str]]] = {
    'modules': modules_command,
    'where': lambda arg: where_command(*arg.partition(' ')[::2]),
    'licenses': licenses_command,
    'tutorials': tutorials_command,
    'find': lambda arg: find_command(*module_and(arg, 'find', 'name')),
}
#: The reads that build their line from their one argument string and the root.
_ROOTED_READS: Final[dict[str, Callable[[str, str], str]]] = {
    'seats': lambda arg, _root: seats_command(arg),
    'checkout': lambda arg, root: checkout_command(*arg.partition(' ')[::2], root),
    'proc': lambda arg, root: in_tick(pid := pid_of(arg), root) + proc_command(pid),
    'stack': lambda arg, root: in_tick(pid := pid_of(arg), root) + stack_command(pid),
    'pending': lambda arg, _root: pending_command(arg),
    'log': lambda arg, root: log_command(root, arg),
    'inventory': lambda arg, _root: inventory.command(listed_path(arg)),
    'reds': reds_command,
    **{read: functools.partial(build_log_command, read) for read in BUILD_LOGS},
}


def command_of(what: str, repo: str, root: str) -> str:
    """The fixed shell line of read *what* (*repo*: its one argument string) under *root*.

    Raises:
        ValueError: not one of :data:`READS`, or a repo that is not a checkout name -- named, nothing run.

    """
    if what not in READS:
        msg = f'look: {what!r} is not a read -- the reads are {", ".join(READS)}; there is no free-form command'
        raise ValueError(msg)
    if what in _MODULE_READS:
        return _MODULE_READS[what](repo)
    if what in _ROOTED_READS:
        return _ROOTED_READS[what](repo, root)
    if (what in _TAKES) != bool(repo):
        takes = '; '.join(f'{read} takes one {kind} ({read} <{kind}>)' for read, kind in _TAKES.items())
        msg = f'look: {what} {"needs" if what in _TAKES else "takes no"} argument -- {takes}; no other read takes one'
        raise ValueError(msg)
    if repo:
        home_path(repo, _TAKES[what])
    if what == 'job':
        return job_command(repo, root)
    serve = shlex.quote(f'{root}/serve')
    return {
        'processes': 'ps -u "$(id -un)" -o pid=,ppid=,etimes=,args= | cut -c1-300',
        'ticks': (
            f'cd {serve} 2>/dev/null || {{ echo "no serve dir at {root}/serve"; exit 0; }}; '
            'for f in *.lock; do [ -e "$f" ] || continue; echo "== $f"; '
            'if [ -s "$f.holder" ]; then cat "$f.holder"; echo; else echo "(no holder record)"; fi; done'
        ),
        'kit': kit_command(root),
        'crontab': 'crontab -l 2>&1',
        'runs': runs_command(root),
        'code': code_command(root),
        'locks': ASK,
        'preps': preps_command(root),
        'assoc': ASSOC_COMMAND,
        'failed': (
            'sacct -X -n -P -u "$(id -un)" -S now-24hours '
            '-o JobID,JobName%40,State,ExitCode,Elapsed,TotalCPU,AllocCPUS,NodeList 2>&1 '
            "| sort -t'|' -k3,3 | awk -F'|' '$3 !~ /^COMPLETED/ {print} $3 ~ /^COMPLETED/ {ok++} "
            'END {if (ok) print ok " COMPLETED"}\''
        ),
        'stuck': (
            f'p="$HOME"/{shlex.quote(repo)}; echo "== id"; id; echo "== fs"; stat -f -c "%T" "$p" 2>&1; '
            'echo "== ancestors"; d="$p"; while [ "$d" != / ]; do ls -ld "$d" 2>&1; lsattr -d "$d" 2>&1; '
            'd=$(dirname "$d"); done; '
            'echo "== owners"; find "$p" -printf "%u:%g\\n" 2>/dev/null | sort | uniq -c | sort -rn | head; '
            'echo "== modes"; find "$p" -printf "%y %M\\n" 2>/dev/null | sort | uniq -c | sort -rn | head; '
            'echo "== dirs lacking u+wx"; find "$p" -type d ! -perm -u+w -o -type d ! -perm -u+x 2>/dev/null '
            '| head -5; '
            'echo "== sample"; f=$(find "$p" ! -type d 2>/dev/null | head -1); stat -c "%U %a %n" "$f" 2>&1; '
            'lsattr "$f" 2>&1; getfacl -p "$f" 2>&1 | head -12'
        ),
    }[what]


def _lines(out: str) -> list[str]:
    return out.rstrip().splitlines()


def declared_login(grant: Grant) -> str:
    """``user@host`` of *grant*'s account as its layer ``[deploy] host`` declares it; ``''`` when unreadable here.

    2026-12-01: a look at an account declared on login02 led with login01 (the grant's order), whose host key this
    machine had never been given, so ssh refused before the account's own host was tried.
    """
    try:
        target = layer_target(grant, config_source_of(machineconfig.machine()))
    except OSError, ValueError, KeyError, tomllib.TOMLDecodeError:
        return ''
    return '' if isinstance(target, str) else f'{grant.user}@{target.host}'


def _judge(what: str, repo: str, *, on_compute: bool) -> None:
    command_of(what, repo, '/')
    if on_compute and what != 'licenses':
        msg = f'look: --on-compute is a licenses option only, not of {what!r}'
        raise ValueError(msg)


def _on_compute(grant: Grant, shell: Runner, probe: str) -> tuple[str, str]:
    """*probe* as a compute step on *grant*'s routed partition, and the heading's note of it.

    Raises:
        ValueError: no legal partition and QOS for the account -- named, no step submitted.

    """
    routed = route(grant, shell(ASSOC_COMMAND, None))
    if isinstance(routed, str):
        msg = f'look: {grant.user}: refused -- {routed}'
        raise ValueError(msg)  # noqa: TRY004 -- a refusal, not a type error
    part = ','.join(routed.partitions) or 'default partition'
    return compute_step(routed, probe), f' (on a compute node: {part})'


def look(
    user: str,
    what: str,
    repo: str = '',
    *,
    on_compute: bool = False,
    connect: Callable[..., Runner] = grant_runner,
    pin: Pin = on_host,
    say: Callable[[str], None] = emit,
) -> int:
    """Run read *what* on *user*'s account and say what it printed; 2 refused or unreachable.

    *on_compute* (``licenses`` only) runs the probe in a short Slurm step on a compute node
    (:func:`~.lookcheckout.compute_step`).
    """
    where = ''
    try:
        _judge(what, repo, on_compute=on_compute)  # the request is judged before anything is reached
        grant = next(g for g in reached_machine([user]).grants if g.user == user)
        first = declared_login(grant)
        target = declared_target(grant, connect(grant, first=first) if first else connect(grant))
        if isinstance(target, str):
            say(target)
            return 2
        shell = pin(grant, target.host)
        command = command_of(what, repo, target.root)
        if on_compute or what in {'checkout', 'locks', 'seats'}:
            command, where = _on_compute(grant, shell, command)
        if what == 'locks':
            command = holding(command, target.root)
        out = shell(command, None)
    except subprocess.TimeoutExpired as slow:
        say(f'look: {user}: refused -- the read ran past {slow.timeout:.0f} s')
        return 2
    except (ValueError, PermissionError, LookupError, RuntimeError, OSError) as refused:
        door = f' -- {STALE_KIT_DOOR}' if 'has unknown keys' in str(refused) else ''
        say(str(refused) if str(refused).startswith('look:') else f'look: {user}: refused -- {refused}{door}')
        return 2
    say(f'{user}@{target.host}: {what}{f" {repo}" if repo else ""}{where}')
    rows: Callable[[str], list[str]] = {
        'inventory': inventory.rows,
        'modules': module_rows,
        'licenses': license_rows,
        'seats': license_rows,
        'locks': lock_rows,
    }.get(what, _lines)
    shown = rows(out)
    for line in shown:
        say(line)
    if not shown:
        say(f'look: {user}: {what} printed nothing -- {EMPTY[what]}')
    if out.startswith(OUTSIDE_TICK):
        say(f'look: {user}: refused -- {PID_DOOR}')
        return 2
    if what == 'crontab' and (why := crontab_refusal(out)):
        say(f'look: {user}: refused -- {why}')
        return 2
    return 2 if what == 'inventory' and any(line.startswith(inventory.REFUSED) for line in shown) else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``look`` and run it."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.hpcaccount look', description=__doc__.splitlines()[0])
    parser.add_argument('--account', required=True, help='one account of the fleet')
    parser.add_argument('what', help=f'one of: {", ".join(READS)}')
    parser.add_argument(
        'repo',
        nargs='*',
        help='the path of stuck/inventory, the pattern of log/modules, <module> <tool> of where, '
        '<module> of licenses, <module> <name> of find',
    )
    parser.add_argument(
        '--on-compute', action='store_true', help='licenses: probe from a short Slurm step on a compute node'
    )
    args = parser.parse_args(list(argv or ()))
    return look(
        args.account,
        args.what,
        ' '.join(args.repo),
        on_compute=args.on_compute,
        connect=functools.partial(grant_runner, timeout=_TIMEOUT_S),
    )
