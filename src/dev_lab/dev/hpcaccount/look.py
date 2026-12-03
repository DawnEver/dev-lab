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
* ``modules [<pattern>]`` -- the Lmod modules whose name holds *pattern* (a plain token, case-insensitively: ``em``,
  ``edt``, ``electronics``) from ``module -t avail``, ``module -t spider`` when avail lists none, one
  ``name/version`` per line (:func:`module_rows`);
* ``where <module> <tool>`` -- after ``module load <module>`` in the read's own shell (nothing persists): the
  modules loaded, the tool's resolved path and its real path. Measured 2026-11-28: the AEDT install had to be
  compared across every account and no read could say which module or path an account resolves;
* ``licenses <module>`` -- after ``module load <module>``: ``lmutil lmstat -a -c <server>`` from the
  module's install (``$ANSYS_INC``, else the ``ansys_inc/vNNN`` root of its resolved solvers), summarized per feature
  as total and in-use seats (:func:`license_rows`), then the raw lines (bounded). The server is
  ``$ANSYSLMD_LICENSE_FILE``, else an ``ansyslmd.ini``'s ``SERVER=`` lines (:data:`LICENSE_SOURCE`, which says the
  source it used or every file it looked in); LS-DYNA's is ``$LSTC_LICENSE_SERVER``, else the module files', queried
  with ``lstc_qrun -s <server> -R``, else the ANSYS server when ``LSTC_LICENSE`` is ``ANSYS`` (reported).
  ``licenses <module> --on-compute`` runs the same probe in one short read-only ``srun`` step on a compute node, on the
  partition and QOS :func:`~dev_lab.dev.hpcaccount.prep.route` gives the account (:func:`compute_step`, bounded);
* ``checkout <module> <tool>`` -- always in a compute step (as ``--on-compute``), any module version: *tool*
  (``mapdl``, ``fluent``, ``fluent-gu``, ``fluent-nocortex``, ``fluent-libstdcxx``, ``lsdyna``) runs its embedded deck
  (:data:`CHECKOUT_DECKS`) in a scratch dir under the account's root, removed on exit, while ``lmstat`` names the
  features this user holds; then exit status, wall time and ONE verdict, printed last -- license checked out, server
  unreachable, refused, or solver failed after checkout (:data:`CHECKOUT_VERDICT`); ``openfoam`` runs a tutorial case
  two steps, ran or failed; ``fluent-diag`` only reads why Cortex dies (:data:`FLUENT_DIAG`). Its only write is that
  scratch dir (user ruling 2026-12-03: the solvers must be measured on Ada);
* ``seats <module>`` -- always in a compute step: MEASURED seat counts without checking a seat out (they are shared
  university seats), each path marked ok or failed with its error (:func:`seats_command`): Ansys's own
  ``ansysli_util -printavail`` and ``-liusage``, ``lmstat -a`` against the server's resolved IP, ``lmdiag`` naming
  the failing daemon port; LS-DYNA has no info flag that cannot start a solve, so it is skipped, said;
* ``find <module> <name>`` -- after ``module load <module>``: every executable file named *name* under the module's
  install roots (``find -maxdepth 6``, bounded; ``ansysedt`` also ``*edt*``, case-insensitive), then
  every ``AnsysEM/*/Linux64`` executable. Measured 2026-12-03: the vendor seats must be measured, and after
  ``module load ansys-uon/2026R1`` neither ``ansysedt`` nor ``lmutil`` was on PATH, so no read could find them.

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
from dev_lab.dev.hpcaccount.prep import ASSOC_COMMAND, route
from dev_lab.dev.hpcaccount.spec import TICK_LOG
from dev_lab.dev.hpcaccount.storage import Pin, on_host
from dev_lab.dev.hpcaccount.transport import grant_runner

__all__ = [
    'EMPTY',
    'LICENSE_RAW_LINES',
    'LICENSE_SOURCE',
    'LOG_LINES',
    'MODULE_NAME',
    'READS',
    'REPO_NAME',
    'STALE_KIT_DOOR',
    'checkout_command',
    'command_of',
    'declared_login',
    'find_command',
    'home_path',
    'job_command',
    'license_rows',
    'licenses_command',
    'look',
    'main',
    'module_rows',
    'modules_command',
    'seats_command',
    'where_command',
]

#: How many lines of a tick log ``log`` reads.
LOG_LINES: Final = 200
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
    'licenses': "license seats per feature, total and in use, of a module's license servers (licenses <module>)",
    'seats': 'measured seat counts per feature, every read-only path marked ok or failed (seats <module>)',
    'checkout': 'a tiny deck run on a compute node: license checked out, status, wall (checkout <module> <tool>)',
    'find': "every executable named <name> under a module's install roots (find <module> <name>)",
    'runs': 'each run under <root>/runs: state and tree ages, repo, recorded; the run files; the queue',
    'preps': 'each environment prep under <root>/jobs/envprep: its job id, kit and the #SBATCH lines it submitted',
}
#: The reads that take an argument: ``stuck`` and ``inventory`` a home-relative path of such names.
_TAKES = {'stuck': 'path', 'inventory': 'path', 'job': 'job id or name'}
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
    'licenses': 'module load, lmstat and lstc_qrun printed nothing',
    'checkout': 'the compute step printed nothing',
    'seats': 'the compute step printed nothing',
    'find': 'module load printed nothing and no install root was found',
    'runs': 'the account holds no run, no run file and no queued job',
    'preps': '<root>/jobs/envprep holds no prep script: no environment prep was ever written on this account',
}
_TIMEOUT_S: Final = 120.0
#: How many raw lines ``licenses`` and ``find`` keep (the shell bounds them too).
LICENSE_RAW_LINES: Final = 400
#: The lmstat summary line of one feature.
_USERS_OF: Final = re.compile(
    r'Users of (?P<name>\S+?):\s*\(Total of (?P<total>\d+) licenses? issued;\s*'
    r'Total of (?P<used>\d+) licenses? in use\)'
)
#: Sets ``$roots`` to the module's install roots: ``$ANSYS_INC`` and the ``ansys_inc/vNNN`` of each resolved solver.
_ROOTS: Final = (
    'roots=$({ [ -n "$ANSYS_INC" ] && echo "$ANSYS_INC"; for t in mapdl fluent lsdyna ansysedt cfx5 workbench '
    'runwb2; do p=$(command -v "$t") && readlink -f "$p" | sed -n "s#^\\\\(.*/ansys_inc/v[0-9]*\\\\)/.*#\\\\1#p"; '
    'done; } | sort -u); echo "== roots"; echo "${roots:-(none: no ANSYS_INC and no solver on PATH)}"; '
)


def preps_command(root: str) -> str:
    """The read of every environment prep under *root*: its job id, its kit and the ``#SBATCH`` lines it asked."""
    preps = shlex.quote(f'{root}/jobs/envprep')
    return (
        f'for d in {preps}/*/; do [ -f "$d/prep.sbatch" ] || continue; '
        'echo "== $d job=$(cat "$d/job" 2>/dev/null) kit=$(cat "$d/kit" 2>/dev/null)"; '
        'grep "^#SBATCH" "$d/prep.sbatch"; done'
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
    """Every module (``module -t avail``, else ``module -t spider``) whose name holds *pattern*, case-insensitively.

    Raises:
        ValueError: a pattern that is not a plain token (:data:`REPO_NAME`) -- named, nothing run.

    """
    if pattern and not REPO_NAME.fullmatch(pattern):
        msg = f'look: {pattern!r} is not a module pattern: a plain token ({REPO_NAME.pattern})'
        raise ValueError(msg)
    keep = f' | grep -iF -e {pattern}' if pattern else ''
    return (
        f'{_LMOD}out=$(module -t avail 2>&1{keep}); '
        'if printf "%s\n" "$out" | grep -qv -e ":$" -e "^$"; then printf "%s\n" "$out"; '
        f'else module -t spider 2>&1{keep}; fi'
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


def _module_and(arg: str, read: str, what: str) -> tuple[str, str]:
    module, _, rest = arg.partition(' ')
    if not module or not rest or not REPO_NAME.fullmatch(rest) or rest == '..':
        msg = f'look: {read} takes <module> <{what}>: a module name and a plain file name'
        raise ValueError(msg)
    return _module(module, 'module name'), rest


#: Sets ``$srv`` and ``$src``: ``$ANSYSLMD_LICENSE_FILE``, else the ``SERVER=`` lines (joined by ``:``) of the first
#: ``ansyslmd.ini`` holding one -- the install's ``shared_files/licensing``, then the user's ``~/.ansys/v*/licensing``;
#: prints the source used (and its ``ANSYSLI_SERVERS``), or every file it looked in. Measured 2026-12-03: on Ada
#: ``ansys-uon/2026R1`` sets neither ``ANSYSLMD_LICENSE_FILE`` nor ``LSTC_LICENSE_SERVER``.
LICENSE_SOURCE: Final = (
    'srv="$ANSYSLMD_LICENSE_FILE"; src=ANSYSLMD_LICENSE_FILE; looked=; if [ -z "$srv" ]; then src=; '
    'for f in $(for r in $roots; do echo "$r/../shared_files/licensing/ansyslmd.ini '
    '$r/shared_files/licensing/ansyslmd.ini"; done) "$HOME"/.ansys/v*/licensing/ansyslmd.ini; do '
    'looked="$looked $f"; [ -z "$src" ] && [ -r "$f" ] || continue; '
    'v=$(sed -n "s/^[[:space:]]*SERVER=//p" "$f" | tr -d "\\r" | paste -sd: -); [ -n "$v" ] || continue; '
    'srv="$v"; src="$f"; li=$(sed -n "s/^[[:space:]]*ANSYSLI_SERVERS=//p" "$f" | tr -d "\\r" | head -n 1); '
    '[ -n "$li" ] && echo "== ANSYSLI_SERVERS=$li"; done; fi; '
    'if [ -n "$src" ]; then echo "== license source: $src"; echo "== license server: $srv"; '
    'else echo "== license source: (none found; looked in$looked)"; fi'
)


#: Sets ``$lm`` to the module's ``lmutil``: on ``PATH``, else under an install root's licensing directories.
_LMUTIL: Final = (
    'lm=$(command -v lmutil); for r in $roots; do for c in "$r/../shared_files/licensing/linx64/lmutil" '
    '"$r/licensingclient/linx64/lmutil"; do [ -z "$lm" ] && [ -x "$c" ] && lm="$c"; done; done; '
    'echo "== lmutil ${lm:-(none found)}"; '
)


def _lsdyna(module: str) -> str:
    """Set ``$lstc`` from ``$LSTC_LICENSE_SERVER``, else the module files; else report the ANSYS server it uses.

    LS-DYNA under ANSYS licensing (``LSTC_LICENSE`` ``ANSYS`` or unset) uses the ANSYS server ``$srv``.
    """
    return (
        'echo "== LSTC_LICENSE_SERVER=${LSTC_LICENSE_SERVER:-(unset)} LSTC_LICENSE=${LSTC_LICENSE:-(unset)}"; '
        f'lstc="$LSTC_LICENSE_SERVER"; if [ -z "$lstc" ]; then echo "== module show {module}: LSTC lines"; '
        f'ms=$(module show {module} 2>&1 | grep -i lstc | head -n 20); '
        'printf "%s\\n" "${ms:-(no LSTC line in the module files)}"; '
        'lstc=$(printf "%s\\n" "$ms" | grep LSTC_LICENSE_SERVER | head -n 1 | tr -c "A-Za-z0-9.@_:,\\n-" " " '
        '| awk "{print \\$NF}"); [ -n "$lstc" ] && echo "== LS-DYNA server from the module files: $lstc"; '
        'mode=${LSTC_LICENSE:-$(printf "%s\\n" "$ms" | grep -w LSTC_LICENSE | head -n 1 '
        '| tr -c "A-Za-z0-9\\n" " " | awk "{print \\$NF}")}; if [ -z "$lstc" ]; then case "$mode" in '
        '[Aa][Nn][Ss][Yy][Ss]|"") if [ -n "$src" ]; then '
        'echo "== LS-DYNA uses the ANSYS server (LSTC_LICENSE=${mode:-unset}): $srv from $src"; '
        'else echo "== LS-DYNA: no LSTC server and no ANSYS server found"; fi ;; '
        '*) echo "== LS-DYNA: LSTC_LICENSE=$mode and no LSTC server found" ;; esac; fi; fi; '
    )


def licenses_command(module: str) -> str:
    """``module load <module>``, then ``lmstat -a`` of its server (:data:`LICENSE_SOURCE`) and LS-DYNA's queue.

    Raises:
        ValueError: a missing or malformed module -- named, nothing run.

    """
    if not module or ' ' in module:
        msg = 'look: licenses takes one <module>'
        raise ValueError(msg)
    _module(module, 'module name')
    n = LICENSE_RAW_LINES
    return (
        f'{_LMOD}module load {module} 2>&1; {_ROOTS}'
        f'{_LMUTIL}{LICENSE_SOURCE}; '
        f'if [ -n "$lm" ] && [ -n "$srv" ]; then "$lm" lmstat -a -c "$srv" 2>&1 | head -n {n}; fi; '
        f'{_lsdyna(module)}'
        'if [ -n "$lstc" ]; then q=$(command -v lstc_qrun); for r in $roots; do [ -n "$q" ] || '
        'q=$(find "$r" -maxdepth 6 -name lstc_qrun -type f -perm -u+x 2>/dev/null | head -n 1); done; '
        'echo "== lstc_qrun ${q:-(none found)}"; '
        f'[ -n "$q" ] && "$q" -s "$lstc" -R 2>&1 | head -n {n}; fi'
    )


#: The bounds of ``licenses --on-compute``: the step's own time limit, how long it may wait for a node, and the
#: whole wait on the login node.
COMPUTE_TIME: Final = '00:05:00'
COMPUTE_QUEUE_S: Final = 120
COMPUTE_WAIT_S: Final = 480


def compute_step(grant: Grant, probe: str) -> str:
    """*probe* inside one short read-only Slurm step on *grant*'s routed partition (:func:`~.prep.route`), bounded.

    Measured 2026-12-03 on Ada: lmstat from the login node found the server down (-96,7:2) -- a license server
    reachable from compute nodes only.
    """
    flags = [f'--partition {grant.partitions[0]}'] if grant.partitions else []
    flags += [f'--qos {grant.account_qos}'] if grant.account_qos else []
    flags += [f'--account {grant.slurm_account}'] if grant.slurm_account else []
    return (
        f'timeout {COMPUTE_WAIT_S} srun {" ".join(flags)} --time {COMPUTE_TIME} --ntasks 1 --cpus-per-task 1 '
        f'--mem 1G --immediate={COMPUTE_QUEUE_S} --quiet bash -lc {shlex.quote(probe)} 2>&1'
    )


#: ``checkout``'s decks, each the file name it is written to and its text: the smallest input that makes the solver
#: check a license out -- MAPDL one static LINK180 bar, Fluent a journal that exits once started, LS-DYNA one solid
#: element run one cycle.
CHECKOUT_DECKS: Final[dict[str, tuple[str, str]]] = {
    'mapdl': (
        'in.dat',
        (
            '/batch\n/prep7\net,1,link180\nsectype,1,link\nsecdata,1e-4\nmp,ex,1,2e11\nn,1\nn,2,1\ne,1,2\n'
            'd,1,all\nd,2,uy\nd,2,uz\nf,2,fx,1000\nfinish\n/solu\nsolve\nfinish\n/exit,nosave\n'
        ),
    ),
    'fluent': ('in.jou', '/define/models/solver/pressure-based yes\nexit yes\n'),
    'fluent-gu': ('in.jou', '/define/models/solver/pressure-based yes\nexit yes\n'),
    'fluent-nocortex': ('in.jou', '/define/models/solver/pressure-based yes\nexit yes\n'),
    'fluent-libstdcxx': ('in.jou', '/define/models/solver/pressure-based yes\nexit yes\n'),
    'lsdyna': (
        'in.k',
        (
            '*KEYWORD\n*CONTROL_TERMINATION\n1.0e-6,1\n*PART\nbrick\n1,1,1\n*SECTION_SOLID\n1,1\n'
            '*MAT_ELASTIC\n1,7850.0,2.1e11,0.3\n*NODE\n1,0,0,0\n2,1,0,0\n3,1,1,0\n4,0,1,0\n'
            '5,0,0,1\n6,1,0,1\n7,1,1,1\n8,0,1,1\n*ELEMENT_SOLID\n1,1,1,2,3,4,5,6,7,8\n*END\n'
        ),
    ),
}
#: ``gmax <file>``: the highest ``GLIBCXX_3.4.N`` named in a binary, read with ``grep -a`` (no binutils needed);
#: ``vgt <a> <b>``: whether version *a* is greater than *b*.
_GMAX: Final = (
    'gmax() { [ -n "$1" ] && [ -r "$1" ] && grep -ao "GLIBCXX_3\\.4\\.[0-9]*" "$1" | sort -uV | tail -n 1; }; '
    'vgt() { [ "$1" != "$2" ] && [ "$(printf "%s\\n%s\\n" "$1" "$2" | sort -V | tail -n 1)" = "$1" ]; }; '
)
#: Sets ``$rel`` from ``$bmax`` and ``$smax``, compared as versions: ``same``, ``bundled newer than system``,
#: ``system newer than bundled``, or ``unknown`` when either is missing.
_GLIBCXX_RELATION: Final = (
    'if [ -z "$bmax" ] || [ -z "$smax" ]; then rel=unknown; elif [ "$bmax" = "$smax" ]; then rel=same; '
    'elif vgt "$bmax" "$smax"; then rel="bundled newer than system"; else rel="system newer than bundled"; fi'
)
#: Sets ``$sysok`` from ``$need`` (what cortex requires) and ``$smax``: ``yes``, ``no``, or ``unknown``.
_SYSTEM_SATISFIES: Final = (
    'if [ -z "$need" ] || [ -z "$smax" ]; then sysok=unknown; elif vgt "$need" "$smax"; then sysok=no; '
    'else sysok=yes; fi'
)
#: Sets and says ``$top`` (the fluent install above its launcher), ``$bundled``/``$bmax`` (its real
#: ``libstdc++.so.6.0.*``, never a ``-gdb.py`` beside it -- measured 2026-12-03 on Ada), ``$syslib``/``$smax`` (the
#: system's, from ``ldconfig -p``), ``$rel``, ``$cx``/``$need`` (a cortex binary and the GLIBCXX it requires) and
#: ``$sysok`` (measured 2026-12-03 on Ada: cortex needs 3.4.30, the system tops at 3.4.25).
_GLIBCXX: Final = (
    f'top=$(dirname "$(command -v fluent)")/..; {_GMAX}'
    'bundled=$(find -L "$top" -maxdepth 8 -name "libstdc++.so.6.0.*" ! -name "*.py" -type f 2>/dev/null | head -n 1); '
    'syslib=$(ldconfig -p 2>/dev/null | awk "/libstdc\\+\\+\\.so\\.6 .*x86-64/ {print \\$NF; exit}"); '
    'bmax=$(gmax "$bundled"); smax=$(gmax "$syslib"); '
    'echo "== libstdc++ bundled ${bundled:-(none)} ${bmax:-}"; echo "== libstdc++ system ${syslib:-(none)} ${smax:-}"; '
    f'{_GLIBCXX_RELATION}; echo "== GLIBCXX: $rel"; '
    'cx=$(find -L "$top" -maxdepth 8 -type f -path "*lnamd64*" -name "cortex*" -perm -u+x 2>/dev/null | head -n 1); '
    'need=$(gmax "$cx"); echo "== GLIBCXX the cortex binary requires: ${need:-(unknown)} (${cx:-no cortex binary})"; '
    f'{_SYSTEM_SATISFIES}; echo "== system satisfies cortex: $sysok (cortex needs ${{need:-?}}, system ${{smax:-?}}, '
    'bundled ${bmax:-?})"; '
)
#: Sets ``$ld`` to fluent's own library dirs, as its launcher builds them: ``lnamd64/syslib``, the
#: ``fluent/fluent*/lnamd64*`` dirs and ``cortex/lnamd64*`` (``fluent -env`` mixed in the module's Qt5 and nodejs).
_FLUENT_LD: Final = (
    'ld=$(find -L "$top" -maxdepth 5 -type d \\( -path "*/lnamd64/syslib" -o -path "*/fluent/fluent*/lnamd64*" '
    '-o -path "*/cortex/lnamd64*" \\) 2>/dev/null | paste -sd: -); echo "== fluent library dirs: ${ld:-(none)}"; '
)
#: Every ``fluent-libstdcxx`` line starting so is its verdict: nothing was run.
SKIPPED: Final = 'skipped: '
#: ``fluent-nocortex``: the flags that keep Cortex out, each kept only when ``fluent -help`` lists it.
_NOCORTEX: Final = (
    'help=$(timeout 30 fluent -help < /dev/null 2>&1); flags=; for fl in -gu "-driver null" -nm "-cortexwait 0"; do '
    'if printf "%s\\n" "$help" | grep -qw -e "${fl%% *}"; then flags="$flags $fl"; '
    'else echo "== fluent -help lists no ${fl%% *}: skipped"; fi; done; echo "== flags:$flags"; '
    'fluent 2ddp $flags -t1 -i in.jou < /dev/null'
)
#: ``fluent-libstdcxx``: when the system libstdc++ cannot satisfy cortex, prepend a dir whose libstdc++ does --
#: fluent's own ``lnamd64/syslib``, else GCCcore/13.3.0's, else the GCCcore the loaded Qt5 was built on -- then the
#: plain batch line; says which dir and its GLIBCXX. Skipped when the system already satisfies cortex.
_LIBSTDCXX: Final = (
    f'{_GLIBCXX}if [ "$sysok" = yes ]; then echo "{SKIPPED}the system libstdc++ ($smax) satisfies cortex ($need)"; '
    r'exit 0; fi; so() { ls "$1"/libstdc++.so.6* 2>/dev/null | grep -v "\.py$" | tail -n 1; }; '
    'ok() { m=$(gmax "$(so "$1")"); [ -n "$m" ] && { [ -z "$need" ] || ! vgt "$need" "$m"; }; }; '
    'dir=; used=; [ -n "$bundled" ] && ok "$(dirname "$bundled")" && dir=$(dirname "$bundled") && used="fluent own"; '
    'if [ -z "$dir" ]; then qt=${EBROOTGCCCORE:-}; type module > /dev/null 2>&1 || . /etc/profile > /dev/null 2>&1; '
    'module load GCCcore/13.3.0 > /dev/null 2>&1 && ok "$EBROOTGCCCORE/lib64" && dir=$EBROOTGCCCORE/lib64 '
    '&& used="GCCcore/13.3.0"; fi; '
    'if [ -z "$dir" ] && [ -n "$qt" ] && ok "$qt/lib64"; then dir=$qt/lib64; used="the GCCcore Qt5 was built on"; fi; '
    f'if [ -z "$dir" ]; then echo "{SKIPPED}no libstdc++ found that satisfies cortex ($need)"; exit 0; fi; '
    'echo "== libstdc++ used: $dir ($used, $(gmax "$(so "$dir")"))"; '
    'LD_LIBRARY_PATH="$dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" fluent 2ddp -g -t1 -i in.jou < /dev/null'
)
#: ``fluent-diag``: read-only, nothing solved -- the libraries ``ldd`` cannot find for the launcher and the cortex
#: binary, plain and under fluent's own library dirs (:data:`_FLUENT_LD`), the libstdc++ versions and whether the
#: system satisfies cortex (:data:`_GLIBCXX`), ``$DISPLAY`` and the GL/X libraries present.
FLUENT_DIAG: Final = (
    'f=$(command -v fluent); echo "== fluent ${f:-(not on PATH)}"; [ -n "$f" ] || exit 1; '
    f'{_GLIBCXX}{_FLUENT_LD}for b in "$f" $cx; do echo "== ldd $b: not found"; '
    'ldd "$b" 2>&1 | grep -e "not found" -e "not a dynamic" || echo "(none)"; '
    'echo "== ldd $b under fluent'
    "'"
    's library dirs: not found"; '
    'LD_LIBRARY_PATH="$ld${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" ldd "$b" 2>&1 | grep "not found" '
    '|| echo "(none remain)"; done; '
    'echo "== DISPLAY=${DISPLAY:-(unset)}"; for l in libGL libGLU libXt libXext; do '
    'ldconfig -p 2>/dev/null | grep -m 1 "$l\\.so" || echo "$l: not found"; done'
)
#: How each tool is started on its deck, its output on stdout, stdin ``/dev/null`` so a prompt fails fast. Fluent
#: takes its version first and its journal by ``-i`` (measured 2026-12-03 on Ada: a journal on stdin answered an
#: endless ``version>`` prompt); ``fluent`` is the plain batch line, ``fluent-gu`` the Cortex-less one for when
#: Cortex dies ("There is no active application").
_CHECKOUT_RUNS: Final = {
    'mapdl': 'mapdl -b -np 1 -i in.dat < /dev/null',
    'fluent': 'fluent 2ddp -g -t1 -i in.jou < /dev/null',
    'fluent-gu': 'fluent 2ddp -gu -driver null -nm -t1 -i in.jou < /dev/null',
    'fluent-nocortex': f'bash -c {shlex.quote(_NOCORTEX)} < /dev/null',
    'fluent-libstdcxx': f'bash -c {shlex.quote(_LIBSTDCXX)} < /dev/null',
    'lsdyna': 'lsdyna i=in.k ncpu=1 < /dev/null',
}
#: The tools ``checkout`` runs: each licensed one's deck, and ``openfoam`` (no license: :data:`OPENFOAM_RUN`).
CHECKOUT_TOOLS: Final = (*_CHECKOUT_RUNS, 'fluent-diag', 'openfoam')
#: What ``openfoam`` says when the module set no OpenFOAM environment to source (measured 2026-12-03 on Ada:
#: ``openfoam-uoneasy/11-foss-2023a`` leaves ``$FOAM_TUTORIALS`` unset until its bashrc is sourced).
FOAM_UNSET: Final = 'OpenFOAM environment not set: FOAM_BASH/WM_PROJECT_DIR unset'
#: ``openfoam``: its environment sourced (``$FOAM_BASH``, else ``$WM_PROJECT_DIR/etc/bashrc``), its case copied into
#: the scratch dir with ``endTime`` set to two time steps, then ``blockMesh`` and the solver, each to its own log:
#: OpenFOAM 11+ (``foamRun`` on ``PATH``) the ``incompressibleFluid/cavity`` tutorial under
#: ``foamRun -solver incompressibleFluid``, else the icoFoam cavity, else simpleFoam's pitzDaily.
OPENFOAM_RUN: Final = (
    'if [ -n "$FOAM_BASH" ]; then . "$FOAM_BASH"; elif [ -n "$WM_PROJECT_DIR" ]; then '
    '. "$WM_PROJECT_DIR/etc/bashrc"; fi; if [ -z "$FOAM_TUTORIALS" ]; then '
    f'echo "== {FOAM_UNSET}"; exit 1; fi; '
    't=$FOAM_TUTORIALS; if command -v foamRun > /dev/null; then c=$t/incompressibleFluid/cavity; '
    's="foamRun -solver incompressibleFluid"; elif [ -d "$t/incompressible/icoFoam/cavity/cavity" ]; then '
    'c=$t/incompressible/icoFoam/cavity/cavity; s=icoFoam; else c=$t/incompressible/simpleFoam/pitzDaily; '
    's=simpleFoam; fi; echo "== case $c ($s)"; cp -r "$c" case && '
    'cd case && dt=$(sed -n "s/^deltaT[[:space:]]*\\([^;]*\\);.*/\\1/p" system/controlDict) && '
    'sed -i "s/^endTime[[:space:]].*/endTime $(awk -v d="$dt" "BEGIN {print 2 * d}");/" system/controlDict && '
    'blockMesh > ../log.blockMesh 2>&1 && $s > ../log.solver 2>&1'
)
#: How many lines of each OpenFOAM log a failed run shows.
OPENFOAM_TAIL: Final = 30
#: ``fluent-diag``'s verdict: it reads, never solves.
DIAGNOSED: Final = 'diagnosed (read-only, nothing solved)'
#: ``openfoam``'s two verdicts: it has no license, so it ran or it failed.
RAN: Final = 'ran'
FAILED: Final = 'failed'
#: How long the solver may run inside the step (the step's own limit is :data:`COMPUTE_TIME`).
CHECKOUT_SOLVER_S: Final = 180
#: How many lines of the solver's output ``checkout`` shows.
LOG_TAIL: Final = 40
#: The four verdicts of ``checkout``, one per run, each a distinct cause.
CHECKED_OUT: Final = 'license checked out'
UNREACHABLE: Final = 'license server unreachable'
DENIED: Final = 'license refused by the server'
SOLVER_FAILED: Final = 'solver failed after checkout'
#: A solver log line that proves a license was checked out, whatever happens after (measured 2026-12-03: Fluent's
#: "Your license enables 4-way parallel execution", then a Cortex segfault and exit 124).
CHECKOUT_PROOF: Final = 'license enables [0-9]+-way|checked out license|license checked out'
#: Judges ``solver.log`` and ``$rc`` into one verdict line naming ``$logfeats`` (the features the solver log's
#: license lines name) and ``$seats`` (what lmstat saw: measured 2026-12-03 on Ada, lmstat answers -96 while
#: checkouts work -- the vendor-daemon port is filtered -- so the log, not lmstat, names the feature).
CHECKOUT_VERDICT: Final = (
    f'if grep -q "^{SKIPPED}" solver.log; then echo "== checkout: $(grep -m 1 "^{SKIPPED}" solver.log)"; '
    f'elif grep -Eqi -e "{CHECKOUT_PROOF}" solver.log; then if [ "$rc" = 0 ]; then echo "== checkout: '
    f'{CHECKED_OUT} (features: ${{logfeats:-none named in the solver log}}; lmstat: $seats)"; else '
    f'echo "== checkout: {SOLVER_FAILED} (status $rc; features: ${{logfeats:-none named in the solver log}}; '
    'lmstat: $seats)"; fi; '
    'elif grep -Eqi -e "\\((-96|-97|-15|-7),|down or not responding|cannot connect to( the)? licen[cs]e server" '
    f'solver.log; then echo "== checkout: {UNREACHABLE}"; '
    'elif grep -Eqi -e "\\((-4|-5|-18|-25|-34),|no such feature|already reached|licen[cs]e.*denied|'
    f'failed to check ?out|no licen[cs]e" solver.log; then echo "== checkout: {DENIED}"; '
    'elif [ "$rc" = 0 ]; then echo "== checkout: '
    f'{CHECKED_OUT} (features: ${{logfeats:-none named in the solver log}}; lmstat: $seats)"; '
    f'else echo "== checkout: {SOLVER_FAILED} (status $rc; features: ${{logfeats:-none named in the solver log}}; '
    'lmstat: $seats)"; fi'
)


#: What ``checkout`` says of the seats when lmstat cannot reach the vendor daemon.
LMSTAT_UNKNOWN: Final = 'count unknown (lmstat unreachable)'
#: How many of the solver log's license lines ``checkout`` shows.
LICENSE_LINES: Final = 10
#: The feature names in ``solver.log``'s license lines (``feature: acfd``, ``product=...``), joined by commas.
LOG_FEATURES: Final = (
    'grep -i "licen[cs]e" solver.log | grep -Eio "(feature|product|increment)[ :=]+[A-Za-z0-9_]+" '
    '| sed -E "s/.*[ :=]+//" | sort -u | paste -sd, -'
)


def checkout_command(module: str, tool: str, root: str) -> str:
    """Run *tool* after ``module load <module>`` (any version) in a scratch dir under *root*, removed on exit.

    A licensed tool runs its embedded deck while ``lmstat -a`` is asked which features this user holds
    (:data:`LMSTAT_UNKNOWN` when it cannot answer); then the solver log's license lines, the exit status, the wall
    time and the verdict (:data:`CHECKOUT_VERDICT`). ``openfoam`` runs :data:`OPENFOAM_RUN` and says
    :data:`RAN` or :data:`FAILED`. Measured 2026-12-03: lmstat alone cannot say a solver can check out.

    Raises:
        ValueError: a malformed module or a tool not of :data:`CHECKOUT_TOOLS` -- named, nothing run.

    """
    if tool not in CHECKOUT_TOOLS:
        msg = f'look: checkout takes <module> <tool>, the tool one of {", ".join(CHECKOUT_TOOLS)}'
        raise ValueError(msg)
    _module(module, 'module name')
    scratch = shlex.quote(f'{root}/scratch')
    setup = (
        f'mkdir -p {scratch} && d=$(mktemp -d {scratch}/look-checkout.XXXXXX) || exit 1; '
        """trap 'cd /; rm -rf "$d"' EXIT; cd "$d" || exit 1; echo "== scratch $d (removed on exit)"; """
    )
    timed = 'echo "== exit status $rc"; echo "== wall $((t1 - t0)) s"; '
    tail = f'echo "== solver log (last {LOG_TAIL} lines)"; tail -n {LOG_TAIL} "$d/solver.log"'
    if tool == 'fluent-diag':
        return f'{_LMOD}module load {module} 2>&1; {FLUENT_DIAG}; echo "== checkout: {DIAGNOSED}"'
    if tool == 'openfoam':
        return (
            f'{_LMOD}module load {module} 2>&1; {setup}t0=$(date +%s); '
            f'timeout {CHECKOUT_SOLVER_S} bash -c {shlex.quote(OPENFOAM_RUN)} < /dev/null > solver.log 2>&1; '
            f'rc=$?; t1=$(date +%s); {timed}{tail}; if [ "$rc" != 0 ]; then for f in log.blockMesh log.solver; do '
            f'[ -f "$f" ] && echo "== $f (last {OPENFOAM_TAIL} lines)" && tail -n {OPENFOAM_TAIL} "$f"; done; fi; '
            f'if [ "$rc" = 0 ]; then echo "== checkout: {RAN}"; else echo "== checkout: {FAILED} (status $rc)"; fi'
        )
    name, deck = CHECKOUT_DECKS[tool]
    return (
        f'{_LMOD}module load {module} 2>&1; {_ROOTS}{_LMUTIL}{LICENSE_SOURCE}; {setup}'
        f'printf %s {shlex.quote(deck)} > {name}; me=$(id -un); feats=; lmdown=; t0=$(date +%s); '
        f'timeout {CHECKOUT_SOLVER_S} {_CHECKOUT_RUNS[tool]} > solver.log 2>&1 & pid=$!; '
        'while kill -0 $pid 2>/dev/null; do if [ -n "$lm" ] && [ -n "$srv" ]; then '
        'o=$("$lm" lmstat -a -c "$srv" 2>&1); printf "%s\\n" "$o" | grep -q "^Users of " || lmdown=1; '
        'f=$(printf "%s\\n" "$o" | awk -v me="$me" '
        """'/^Users of /{sub(":", "", $3); feat=$3} $1 == me {print feat}'); """
        'feats=$(printf "%s,%s" "$feats" "$f" | tr ",\\n" "\\n\\n" | grep . | sort -u | paste -sd, -); fi; '
        'sleep 3; done; wait $pid; rc=$?; t1=$(date +%s); '
        f'echo "== solver license lines"; grep -i "licen[cs]e" solver.log | head -n {LICENSE_LINES}; '
        f'logfeats=$({LOG_FEATURES}); seats=${{feats:-$([ -n "$lmdown" ] && echo "{LMSTAT_UNKNOWN}" '
        '|| echo "none seen")}; '
        f'{timed}{tail}; {CHECKOUT_VERDICT}'
    )


#: How long each ``seats`` path may run.
SEATS_PATH_S: Final = 60
#: One ``seats`` path: ``attempt <label> <command...>`` runs it bounded, then says ``ok`` or ``failed`` with the
#: status and its first FlexLM error (``(-96,7:2)``), else its last line, then its output (bounded).
_ATTEMPT: Final = (
    'attempt() { label=$1; shift; out=$(timeout ' + str(SEATS_PATH_S) + ' "$@" < /dev/null 2>&1); rc=$?; '
    'err=$(printf "%s\\n" "$out" | grep -Eo -m 1 "\\(-[0-9]+,[0-9]+(:[0-9]+)?\\)"); '
    'if [ "$rc" = 0 ] && [ -z "$err" ]; then echo "== $label: ok"; else '
    'echo "== $label: failed (status $rc: ${err:-$(printf "%s\\n" "$out" | grep . | tail -n 1)})"; fi; '
    'printf "%s\\n" "$out" | head -n ' + str(LICENSE_RAW_LINES) + '; }; '
)


def seats_command(module: str) -> str:
    """Every read-only path to the seat counts of *module*'s license server, each marked ok or failed.

    Never a checkout: the seats are shared. ``ansysli_util`` comes from the install's ``licensingclient`` or
    ``shared_files/licensing``; ``lmstat`` asks the first server at its resolved IP (measured 2026-12-03 on Ada: -96
    by name while checkouts worked), ``lmdiag -n`` says which daemon port fails.

    Raises:
        ValueError: a missing or malformed module -- named, nothing run.

    """
    if not module or ' ' in module:
        msg = 'look: seats takes one <module>'
        raise ValueError(msg)
    _module(module, 'module name')
    return (
        f'{_LMOD}module load {module} 2>&1; {_ROOTS}{_LMUTIL}{LICENSE_SOURCE}; {_ATTEMPT}'
        'li=$(command -v ansysli_util); for r in $roots; do for c in "$r/licensingclient/linx64/ansysli_util" '
        '"$r/../shared_files/licensing/linx64/ansysli_util"; do [ -z "$li" ] && [ -x "$c" ] && li="$c"; done; done; '
        'if [ -n "$li" ]; then attempt "ansysli_util -printavail" "$li" -printavail; '
        'attempt "ansysli_util -liusage" "$li" -liusage; '
        'else echo "== ansysli_util: failed (not found under $roots)"; fi; '
        's=${srv%%:*}; port=${s%@*}; host=${s#*@}; ip=$(getent hosts "$host" | awk "{print \\$1; exit}"); '
        'if [ -z "$lm" ] || [ -z "$s" ]; then echo "== lmstat/lmdiag: failed (no lmutil or no server)"; else '
        'attempt "lmstat -a -c $port@${ip:-$host}" "$lm" lmstat -a -c "$port@${ip:-$host}"; '
        'attempt "lmdiag -n -c $port@$host" "$lm" lmdiag -n -c "$port@$host"; fi; '
        f'echo "== {LSDYNA_SKIPPED}"'
    )


#: Why ``seats`` asks LS-DYNA nothing.
LSDYNA_SKIPPED: Final = (
    'lsdyna: skipped -- no LS-DYNA license info flag runs without starting a solve; under LSTC_LICENSE=ANSYS its '
    'seats are the ANSYS server above'
)


def find_command(module: str, name: str) -> str:
    """``module load <module>``, then every executable *name* under its install roots and each ``AnsysEM`` binary.

    ``ansysedt`` also matches ``*edt*``, case-insensitively; both lists are bounded.

    Raises:
        ValueError: a malformed module or a name that is not a plain file name -- named, nothing run.

    """
    _module_and(f'{module} {name}', 'find', 'name')
    match = f"-iname {name} -o -iname '*edt*'" if name == 'ansysedt' else f'-iname {name}'
    n = LICENSE_RAW_LINES
    return (
        f'{_LMOD}module load {module} 2>&1; {_ROOTS}echo "== found"; for r in $roots; do '
        f'find "$r" -maxdepth 6 -type f \\( {match} \\) -perm -u+x 2>/dev/null; done | head -n {n}; '
        'echo "== AnsysEM executables"; for r in $roots; do for d in "$r"/AnsysEM/*/Linux64 "$r"/AnsysEM/Linux64; '
        'do [ -d "$d" ] && find "$d" -maxdepth 1 -type f -perm -u+x 2>/dev/null; done; done | head -n 200'
    )


def license_rows(out: str) -> list[str]:
    """Each lmstat feature as ``name total in_use``, then the raw lines (at most :data:`LICENSE_RAW_LINES`)."""
    features = [f'{m["name"]} {m["total"]} {m["used"]}' for m in _USERS_OF.finditer(out)]
    source = [line for line in out.splitlines() if line.startswith('== license source: ')][:1]
    raw = [line for line in out.splitlines() if line.strip()][:LICENSE_RAW_LINES]
    return [*source, '== features: name total in_use', *features, '== raw', *raw]


def module_rows(out: str) -> list[str]:
    """The ``name/version`` lines of a ``module -t`` listing: directory headers (``...:``) and blanks dropped."""
    return [line.strip() for line in out.splitlines() if line.strip() and not line.rstrip().endswith(':')]


#: The reads that load a module first, each from its one argument string.
_MODULE_READS: Final[dict[str, Callable[[str], str]]] = {
    'modules': modules_command,
    'where': lambda arg: where_command(*arg.partition(' ')[::2]),
    'licenses': licenses_command,
    'find': lambda arg: find_command(*_module_and(arg, 'find', 'name')),
}


def command_of(what: str, repo: str, root: str) -> str:
    """The fixed shell line of read *what* (*repo*: the path of ``stuck`` and ``inventory``) under *root*.

    Raises:
        ValueError: not one of :data:`READS`, or a repo that is not a checkout name -- named, nothing run.

    """
    if what not in READS:
        msg = f'look: {what!r} is not a read -- the reads are {", ".join(READS)}; there is no free-form command'
        raise ValueError(msg)
    if what in _MODULE_READS:
        return _MODULE_READS[what](repo)
    if what == 'seats':
        return seats_command(repo)
    if what == 'checkout':
        module, _, tool = repo.partition(' ')
        return checkout_command(module, tool, root)
    if (what in _TAKES) != bool(repo):
        msg = 'look: stuck and inventory take one home-relative path; no other read takes one'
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
    part = routed.partitions[0] if routed.partitions else 'default partition'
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

    *on_compute* (``licenses`` only) runs the probe in a short Slurm step on a compute node (:func:`compute_step`).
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
        if on_compute or what in {'checkout', 'seats'}:
            command, where = _on_compute(grant, shell, command)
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
    }.get(what, _lines)
    shown = rows(out)
    for line in shown:
        say(line)
    if not shown:
        say(f'look: {user}: {what} printed nothing -- {EMPTY[what]}')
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
        'repo',
        nargs='*',
        help='the path of stuck/inventory, the pattern of modules, <module> <tool> of where, '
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
