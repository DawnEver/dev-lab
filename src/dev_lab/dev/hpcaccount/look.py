"""``python -m dev_lab.dev.hpcaccount look --account <user> <what> [<repo>]`` -- a READ-ONLY look at one account.

Measured 2026-11-23: a key-only verification account's tick was hung and nothing could see it -- raw ssh is
forbidden, ``sshhold`` is for a key+TOTP host only (it asked a code there and died), and no ``hpcaccount`` verb read
a process or a log. This door reads, through the grant's own runner (:func:`~dev_lab.dev.hpcaccount.transport.
grant_runner`: the rate-limited, shared key ssh of :mod:`lab_commons.hpc.sshgate`), pinned to the account's declared
login host (where its crontab and its ticks live), ONE of a CLOSED set of reads (:data:`READS`):

* ``processes`` -- this user's processes there: pid, parent, elapsed seconds, command line;
* ``ticks`` -- every tick lock under ``<root>/serve`` and its holder record (pid, start, phase;
  :mod:`dev_lab.dev.tickholder`);
* ``log`` -- the last :data:`LOG_LINES` lines of the account's ONE tick/cron log, ``<root>/serve/tick.log``
  (:data:`~dev_lab.dev.hpcaccount.spec.TICK_LOG`: one poller per account, ONE-LOGIN-POLLER);
* ``crontab`` -- ``crontab -l``, refused (exit 2) when it holds more than the account's one poller, naming each line
  (ONE-LOGIN-POLLER, :func:`~dev_lab.dev.hpcaccount.cronline.crontab_refusal`);
* ``stuck <path>`` -- why entries under ``~/<path>`` cannot be removed (measured 2026-11-23: 206,412 entries kept
  with "Operation not permitted" and no read could say why): ``id``, the filesystem type, ``ls -ld`` and
  ``lsattr -d`` of every ancestor (GPFS keeps no such flags: ``lsattr`` says so), the owners and modes counted,
  the directories lacking ``u+wx``, and ``stat``/``lsattr``/``getfacl`` of one sample file;
* ``inventory <path>`` -- what ``~/<path>`` holds before it is archived or cleaned: each entry's files, bytes and
  newest change, and every git checkout in it judged pushed or NOT PUSHED (:mod:`~dev_lab.dev.hpcaccount.inventory`,
  whose rows are printed instead of the raw lines);
* ``failed`` -- the account's Slurm jobs of the last 24 h (``sacct``), failed first: id, name, state, exit, elapsed,
  CPU time against CPUs allocated (a job at 2 % CPU waits on a lock or the network);
* ``job <id|name>`` -- one job's ``sacct`` rows, then the tail of the log ITS KIND writes, which is never
  ``slurm-%j.out``: an ``envprep-<key12>`` job ``<root>/jobs/envprep/<key12>/prep.log``
  (``lab_commons.hpc.prep``), a ``lab-<name>`` job ``<root>/serve/<name>-<id>.log``
  (:func:`~dev_lab.dev.hpcaccount._fleet_kit.in_job`), a run job ``--output=/dev/null`` (its task log is node-local), so
  the ``results.jsonl`` of its newest run directory under ``<root>/jobs/*/``. Measured 2026-11-30: an integrator
  saw 90 of 201 jobs FAILED on a seat's card and no read could show one job's output;
* ``assoc`` -- this user's Slurm associations (``sacctmgr show assoc``): account, partition, QOS -- which
  account/partition pair ``sbatch`` accepts. Measured 2026-12-02: three research accounts' prep jobs were refused
  "Invalid account or account/partition combination" and no read could show the pairs;
* ``modules [<pattern>]`` -- the Lmod modules matching *pattern* (``module -t avail``, ``module -t spider`` when
  avail lists none), one ``name/version`` per line (:func:`module_rows`);
* ``where <module> <tool>`` -- after ``module load <module>`` in the read's own shell (nothing persists): the
  modules loaded, the tool's resolved path and its real path. Measured 2026-11-28: the AEDT install had to be
  compared across every account and no read could say which module or path an account resolves;
* ``code`` -- which dev_lab the kit's current venv imports (``dev_lab.__file__``), whether that code's
  ``dev_lab.dev.forgehosts`` defines ``staleness``, the kit checkout's HEAD (``<root>/repos/dev-lab``) and its
  ``.venv`` link target, whose name is the build's lock digest and UTC stamp (:mod:`dev_lab.dev.venvcurrent`);
* ``proc <pid>`` -- one process: ``ps`` state, CPU, elapsed and wait channel, ``/proc/<pid>/wchan`` and its first
  :data:`FD_LINES` open files;
* ``stack <pid>`` -- that process's Python stack (``py-spy dump``: on PATH, else through ``uvx``), else says py-spy
  is unavailable and reads ``proc``. Measured 2026-12-03: a ``forge serve`` sat 40 min in phase "serving <repo>"
  with no child process and no read could say which code it ran or where it waited.

``proc`` and ``stack`` take a decimal pid and read it only when it is a tick holder (``<root>/serve/*.lock.holder``)
or its descendant, walked by ``ps -o ppid=`` on the host; any other pid is refused (exit 2, :data:`OUTSIDE_TICK`)
naming the door: ``look ... ticks`` gives the holder's pid, ``look ... processes`` its descendants.

There is no free-form command: each read is a fixed shell line whose only inputs are the declared root, a repo
name of :data:`REPO_NAME`'s shape and a home-relative path of such names
(``stuck``, ``inventory``), so the door cannot write. Anything else is refused naming the set. A verification
account needs this session's integrator role, as every verb (:func:`~dev_lab.dev.hpcaccount.division.reached_machine`).
"""

from __future__ import annotations

import argparse
import functools
import re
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
from dev_lab.dev.hpcaccount.prep import ASSOC_COMMAND
from dev_lab.dev.hpcaccount.spec import TICK_LOG
from dev_lab.dev.hpcaccount.storage import Pin, on_host
from dev_lab.dev.hpcaccount.transport import grant_runner
from dev_lab.dev.venvpointer import shell_interpreter

__all__ = [
    'EMPTY',
    'FD_LINES',
    'LOG_LINES',
    'MODULE_NAME',
    'OUTSIDE_TICK',
    'READS',
    'REPO_NAME',
    'STALE_KIT_DOOR',
    'command_of',
    'declared_login',
    'home_path',
    'job_command',
    'look',
    'main',
    'module_rows',
    'modules_command',
    'pid_of',
    'proc_command',
    'where_command',
]

#: How many lines of a tick log ``log`` reads.
LOG_LINES: Final = 200
#: How many open files ``proc`` lists.
FD_LINES: Final = 60
#: The first words of the host's answer when a pid is no tick holder's descendant: the read is refused.
OUTSIDE_TICK: Final = 'look: refused -- pid'
#: Where a pid read sends a pid it refused: the reads that name a tick's processes.
_PID_DOOR: Final = 'look ... ticks gives the tick holder pid, look ... processes its descendants'
#: A repo name a read may carry: a checkout name, never a path or a shell word.
REPO_NAME: Final = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
#: A module name or pattern (``ansys``, ``ansys/2024R1``, ``AEDT``): never a shell word, never ``..``.
MODULE_NAME: Final = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+/-]*')
#: What ``module`` needs in a non-login shell: the system profile, its chatter discarded.
_LMOD: Final = '. /etc/profile >/dev/null 2>&1; '
#: The door when the kit's lab-commons predates the machine file's schema (a key it does not know).
STALE_KIT_DOOR: Final = (
    "the kit's lab-commons is older than the machine file -- sync it: "
    'python -m dev_lab.dev.dep --sync, run in the kit (or python -m dev_lab.dev.dep --bootstrap <worktree>)'
)
#: The closed set of reads, each with what it shows.
READS: Final = {
    'processes': "this user's processes on the declared login host",
    'ticks': 'every tick lock under <root>/serve and who holds it',
    'log': "the tail of the account's one tick/cron log",
    'crontab': 'crontab -l',
    'stuck': 'why entries under ~/<path> cannot be removed (stuck <path>)',
    'inventory': 'what ~/<path> holds: entries, and each git checkout pushed or not (inventory <path>)',
    'failed': "the account's Slurm jobs of the last 24 h, failed first",
    'assoc': "this user's Slurm associations: account|partition|qos (sacctmgr)",
    'job': "one Slurm job's sacct rows and the tail of its log (job <id|name>)",
    'modules': 'the Lmod modules matching a pattern (modules [<pattern>])',
    'where': 'the path a tool resolves to after module load (where <module> <tool>)',
    'runs': 'each run under <root>/runs: state and tree ages, repo, recorded; the run files; the queue',
    'preps': 'each environment prep under <root>/jobs/envprep: its job id, kit and the #SBATCH lines it submitted',
    'code': "which dev_lab the kit's venv imports, staleness in it, the kit HEAD and its .venv build",
    'proc': "one tick process's state, wait channel and open files (proc <pid>)",
    'stack': "one tick process's Python stack via py-spy, else proc (stack <pid>)",
}
#: The reads that take an argument: ``stuck`` and ``inventory`` a home-relative path of such names.
_TAKES = {'stuck': 'path', 'inventory': 'path', 'job': 'job id or name', 'proc': 'pid', 'stack': 'pid'}
#: Why each read can print nothing: an empty answer says why it is empty (every-wall-teaches).
EMPTY: Final = {
    'processes': 'no process of this user runs on the declared login host',
    'ticks': 'no tick lock under <root>/serve: no tick runs now (its last output: look ... log)',
    'log': '<root>/serve/tick.log is empty or absent: the cron poller never wrote it (look ... crontab); '
    "a job's output is in its own log: look ... failed, then look ... job <id|name>",
    'crontab': 'crontab -l printed nothing',
    'stuck': 'the path printed nothing',
    'inventory': 'the path holds nothing',
    'failed': 'sacct lists no job of this user in the last 24 h',
    'assoc': 'sacctmgr lists no association for this user: sbatch accepts no account here',
    'job': 'sacct knows no such job and no log of its kind exists under <root>',
    'modules': 'no module matches',
    'where': 'module load printed nothing',
    'runs': 'the account holds no run, no run file and no queued job',
    'preps': '<root>/jobs/envprep holds no prep script: no environment prep was ever written on this account',
    'code': 'the kit printed nothing: <root>/repos/dev-lab is absent (hpcaccount deploy installs it)',
    'proc': 'ps knows no such process: it ended (look ... ticks)',
    'stack': 'py-spy and ps printed nothing: the process ended (look ... ticks)',
}
_TIMEOUT_S: Final = 120.0


def preps_command(root: str) -> str:
    """The read of every environment prep under *root*: its job id, its kit and the ``#SBATCH`` lines it asked."""
    preps = shlex.quote(f'{root}/jobs/envprep')
    return (
        f'for d in {preps}/*/; do [ -f "$d/prep.sbatch" ] || continue; '
        'echo "== $d job=$(cat "$d/job" 2>/dev/null) kit=$(cat "$d/kit" 2>/dev/null)"; '
        'grep "^#SBATCH" "$d/prep.sbatch"; done'
    )


def pid_of(text: str) -> int:
    """*text* as a pid: ASCII decimal digits only, above 1.

    Raises:
        ValueError: anything else -- named with the door that gives a pid, nothing run.

    """
    if not (text.isascii() and text.isdigit()) or int(text) < 2:  # noqa: PLR2004 -- 0 and 1 are no tick's
        msg = f'look: {text!r} is not a pid (decimal digits) -- {_PID_DOOR}'
        raise ValueError(msg)
    return int(text)


def _in_tick(pid: int, root: str) -> str:
    """The host line that refuses *pid* unless it is a tick holder's pid or its descendant, then reads on."""
    serve = shlex.quote(f'{root}/serve')
    return (
        f"holders=$(cat {serve}/*.lock.holder 2>/dev/null | grep -o '\"pid\": *[0-9]*' | grep -o '[0-9]*$'); "
        f'p={pid}; under=; while [ -n "$p" ] && [ "$p" -gt 1 ]; do '
        'for h in $holders; do [ "$h" = "$p" ] && under=$h; done; [ -n "$under" ] && break; '
        'p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d " "); done; '
        f'if [ -z "$under" ]; then echo "{OUTSIDE_TICK} {pid} is not a tick holder nor its descendant '
        f'(holders: ${{holders:-none}})"; exit 0; fi; echo "== under tick holder $under"; '
    )


def proc_command(pid: int) -> str:
    """The read of process *pid*: ``ps`` state and wait channel, ``/proc/<pid>/wchan``, its first open files."""
    return (
        f'echo "== ps"; ps -o pid,stat,%cpu,etime,wchan:30 -p {pid} 2>&1; '
        f'echo "== wchan"; cat /proc/{pid}/wchan 2>&1; echo; '
        f'echo "== fd"; ls -l /proc/{pid}/fd 2>&1 | head -n {FD_LINES}'
    )


def stack_command(pid: int) -> str:
    """*pid*'s Python stack by ``py-spy dump`` (on PATH, else ``uvx``); unavailable or failing, said, then ``proc``."""
    return (
        'PATH="$HOME/.local/bin:$PATH"; '
        f'if command -v py-spy >/dev/null 2>&1; then py-spy dump --pid {pid} 2>&1; '
        f'elif command -v uvx >/dev/null 2>&1; then uvx py-spy dump --pid {pid} 2>&1; else false; fi '
        f'|| {{ echo "== py-spy unavailable or refused here: the process read instead"; {proc_command(pid)}; }}'
    )


def code_command(root: str) -> str:
    """Which dev_lab the kit's current venv imports, whether it defines ``staleness``, the kit HEAD and venv link."""
    kit = shlex.quote(f'{root}/repos/dev-lab')
    probe = (
        'import inspect, dev_lab, dev_lab.dev.forgehosts as f; print(dev_lab.__file__); '
        "print('staleness:', 'def staleness' in inspect.getsource(f))"
    )
    return (
        f'echo "== import"; {shell_interpreter(kit)} -c {shlex.quote(probe)} 2>&1 | tail -n 5; '
        f'echo "== HEAD"; git -C {kit} rev-parse HEAD 2>&1; '
        f'echo "== .venv"; ls -ld {kit}/.venv 2>&1; readlink -f {kit}/.venv 2>&1'
    )


def home_path(path: str, what: str = 'path') -> str:
    """*path* when it is a home-relative path of :data:`REPO_NAME` names joined by ``/`` (never ``..``, never absolute).

    Raises:
        ValueError: anything else -- named, nothing run.

    """
    if not path or not all(REPO_NAME.fullmatch(part) and part != '..' for part in path.split('/')):
        msg = f'look: {path!r} is not a {what} of names ({REPO_NAME.pattern}, joined by /, no ..)'
        raise ValueError(msg)
    return path


def _module(name: str, what: str) -> str:
    if not MODULE_NAME.fullmatch(name) or '..' in name:
        msg = f'look: {name!r} is not a {what} ({MODULE_NAME.pattern}, no ..)'
        raise ValueError(msg)
    return name


def modules_command(pattern: str = '') -> str:
    """``module -t avail <pattern>``, then ``module -t spider <pattern>`` when avail lists none.

    Raises:
        ValueError: a pattern that is not a module name -- named, nothing run.

    """
    arg = f' {_module(pattern, "module pattern")}' if pattern else ''
    return (
        f'{_LMOD}out=$(module -t avail{arg} 2>&1); '
        'if printf "%s\\n" "$out" | grep -qv -e ":$" -e "^$"; then printf "%s\\n" "$out"; '
        f'else module -t spider{arg} 2>&1; fi'
    )


def where_command(module: str, tool: str) -> str:
    """``module load <module>`` in this read's own shell, then the loaded list and *tool*'s path and real path.

    Raises:
        ValueError: a missing or malformed module or tool -- named, nothing run.

    """
    if not module or not tool or not REPO_NAME.fullmatch(tool):
        msg = 'look: where takes <module> <tool>: a module name and a command name'
        raise ValueError(msg)
    _module(module, 'module name')
    return (
        f'{_LMOD}module load {module} 2>&1; echo "== loaded"; module -t list 2>&1; '
        f'echo "== path"; p=$(command -v {tool}) && {{ echo "$p"; echo "== realpath"; readlink -f "$p"; }} '
        f'|| echo "{tool}: not on PATH after module load {module}"'
    )


def module_rows(out: str) -> list[str]:
    """The ``name/version`` lines of a ``module -t`` listing: directory headers (``...:``) and blanks dropped."""
    return [line.strip() for line in out.splitlines() if line.strip() and not line.rstrip().endswith(':')]


def command_of(what: str, repo: str, root: str) -> str:
    """The fixed shell line of read *what* (*repo*: the path of ``stuck`` and ``inventory``) under *root*.

    Raises:
        ValueError: not one of :data:`READS`, or a repo that is not a checkout name -- named, nothing run.

    """
    if what not in READS:
        msg = f'look: {what!r} is not a read -- the reads are {", ".join(READS)}; there is no free-form command'
        raise ValueError(msg)
    if what == 'modules':
        return modules_command(repo)
    if what == 'where':
        module, _, tool = repo.partition(' ')
        return where_command(module, tool)
    if what in {'proc', 'stack'}:
        pid = pid_of(repo)
        return _in_tick(pid, root) + (proc_command(pid) if what == 'proc' else stack_command(pid))
    if (what in _TAKES) != bool(repo):
        msg = f'look: {", ".join(_TAKES)} take one argument (a path, job or pid); no other read takes one'
        raise ValueError(msg)
    if repo:
        home_path(repo, _TAKES[what])
    if what == 'inventory':
        return inventory.command(repo)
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
        'log': f'tail -n {LOG_LINES} {shlex.quote(f"{root}/serve/{TICK_LOG}")}',
        'crontab': 'crontab -l 2>&1',
        'runs': runs_command(root),
        'code': code_command(root),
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


def runs_command(root: str) -> str:
    """Each ``runs/<sha>``: newest state and tree ages in hours, recorded or not, its repo; each run file; the queue.

    Measured 2026-12-01: a verification account kept 926 k files of one retired repo's run, retention called it in
    flight, and no read could say by which clause (state, tree, run file or job).
    """
    r = shlex.quote(root)
    age = (
        'a() { m=$(stat -c %Y "$@" 2>/dev/null | sort -n | tail -n 1); '
        '[ -n "$m" ] && echo $(((now - m) / 3600))h || echo -; }'
    )
    field = r"""f() { tr -d '\n ' < "$2" 2>/dev/null | grep -o "\"$1\":[^,}]*" | head -n 1 | cut -d: -f2-; }"""
    return (
        f'now=$(date +%s); {age}; {field}; echo "== runs: sha state_age tree_age recorded repo builds"; '
        f'for d in {r}/runs/*/; do [ -d "$d" ] || continue; s=$(basename "$d"); rec=no; repo=; b=; '
        r'for st in "$d"*/state.json; do [ -e "$st" ] || continue; grep -qs "\"record\"" "$st" && rec=yes; '
        r'[ -n "$repo" ] || repo=$(f repo "$st"); '
        r'b="$b$(tr -d "\n " < "$st" | grep -o "\"builds\":{[^}]*}")"; done; '
        r'echo "$s $(a "$d"*/state.json) $(a "$d"tree "$d"tree/.lab-ci "$d"tree/.lab-ci/*) '
        r'$rec${repo:-(none)}$b"; done; '
        r'echo "== run files (forge-runs): name age phase job_ids"; '
        r'for g in $(find "$HOME" -maxdepth 3 -type d -name forge-runs 2>/dev/null); do echo "== in $g"; '
        r'for j in "$g"/*.json; do '
        r'[ -e "$j" ] || continue; echo "$(basename "$j") $(a "$j") $(f phase "$j") '
        r'$(tr -d "\n " < "$j" | grep -o "\"job_ids\":\[[^]]*")"; done; done; '
        f'for k in envs native jobs artifacts cache/git cache/packs cache/cargo; do echo "== {root}/$k"; '
        f'ls -1 {r}/$k 2>/dev/null; done; '
        r'echo "== queue"; squeue --me -h -o "%i %j %T %Z" 2>&1'
    )


def job_command(job: str, root: str) -> str:
    """The read of one job (*job*: its id or name): its ``sacct`` rows, then the tail of the log its kind writes.

    Raises:
        ValueError: a job that is not an id or a name -- named, nothing run.

    """
    if not REPO_NAME.fullmatch(job) or '..' in job:
        msg = f'look: job takes one Slurm job id or name ({REPO_NAME.pattern}), not {job!r}'
        raise ValueError(msg)
    q = shlex.quote
    select = f'-j {job}' if job.isdigit() else f'--name={q(job)} -S now-7days'
    show = f'f="$1"; if [ -s "$f" ]; then echo "== $f"; tail -n {LOG_LINES} "$f"; else echo "== no log at $f"; fi'
    return (
        f'echo "== sacct"; sacct -n -P {select} '
        '-o JobID,JobName%40,State,ExitCode,Elapsed,TotalCPU,AllocCPUS,NodeList,WorkDir 2>&1 | tail -n 20; '
        f'id=$(sacct -X -n -P {select} -o JobID 2>/dev/null | tail -n 1); '
        f'name=$(sacct -X -n -P {select} -o JobName%80 2>/dev/null | tail -n 1); '
        f'[ -n "$name" ] || name={q(job)}; show() {{ {show}; }}; '
        'case "$name" in '
        f'envprep-*) show {q(root)}/jobs/envprep/"${{name#envprep-}}"/prep.log ;; '
        f'lab-*) show {q(root)}/serve/"${{name#lab-}}-$id".log ;; '
        f'*) d=$(ls -1td {q(root)}/jobs/*/"$name"-* 2>/dev/null | head -n 1); '
        'if [ -n "$d" ]; then show "$d"/results.jsonl; '
        'else echo "== no run directory $name-* under the jobs tree: a run job writes --output=/dev/null"; fi ;; '
        'esac'
    )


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


def look(
    user: str,
    what: str,
    repo: str = '',
    *,
    connect: Callable[..., Runner] = grant_runner,
    pin: Pin = on_host,
    say: Callable[[str], None] = emit,
) -> int:
    """Run read *what* on *user*'s account and say what it printed; 2 refused or unreachable."""
    try:
        command_of(what, repo, '/')  # the request is judged before anything is reached
        grant = next(g for g in reached_machine([user]).grants if g.user == user)
        first = declared_login(grant)
        target = declared_target(grant, connect(grant, first=first) if first else connect(grant))
        if isinstance(target, str):
            say(target)
            return 2
        out = pin(grant, target.host)(command_of(what, repo, target.root), None)
    except subprocess.TimeoutExpired as slow:
        say(f'look: {user}: refused -- the read ran past {slow.timeout:.0f} s')
        return 2
    except (ValueError, PermissionError, LookupError, RuntimeError, OSError) as refused:
        door = f' -- {STALE_KIT_DOOR}' if 'has unknown keys' in str(refused) else ''
        say(str(refused) if str(refused).startswith('look:') else f'look: {user}: refused -- {refused}{door}')
        return 2
    say(f'{user}@{target.host}: {what}{f" {repo}" if repo else ""}')
    rows: Callable[[str], list[str]] = {'inventory': inventory.rows, 'modules': module_rows}.get(what, _lines)
    shown = rows(out)
    for line in shown:
        say(line)
    if not shown:
        say(f'look: {user}: {what} printed nothing -- {EMPTY[what]}')
    if out.startswith(OUTSIDE_TICK):
        say(f'look: {user}: refused -- {_PID_DOOR}')
        return 2
    if what == 'crontab' and (why := crontab_refusal(out)):
        say(f'look: {user}: refused -- {why}')
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``look`` and run it."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.hpcaccount look', description=__doc__.splitlines()[0])
    parser.add_argument('--account', required=True, help='one account of the fleet')
    parser.add_argument('what', help=f'one of: {", ".join(READS)}')
    parser.add_argument(
        'repo', nargs='*', help='the path of stuck/inventory, the pattern of modules, <module> <tool> of where'
    )
    args = parser.parse_args(list(argv or ()))
    return look(
        args.account, args.what, ' '.join(args.repo), connect=functools.partial(grant_runner, timeout=_TIMEOUT_S)
    )
