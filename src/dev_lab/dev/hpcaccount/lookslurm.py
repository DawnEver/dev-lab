"""The ``look`` reads of an account's jobs and runs: ``job``, ``pending``, ``runs``, ``preps`` (``failed`` is one line).

Each says why a job or run is where it is -- its ``sacct`` rows and the log its kind writes, the run tree's ages
and run files, the environment preps it submitted.
"""

from __future__ import annotations

import re
import shlex
from typing import Final

from dev_lab.dev.hpcaccount.lookwords import REPO_NAME

__all__ = [
    'BUILD_LOGS',
    'LOG_LINES',
    'build_log_command',
    'build_log_door',
    'job_command',
    'pending_command',
    'preps_command',
    'runs_command',
]

#: How many lines of a tick log ``log`` reads.
LOG_LINES: Final = 200
#: The build-log reads: each read's directory under the root, whose ``<key>.log`` an env or native build writes.
BUILD_LOGS: Final = {'envlog': 'envs', 'nativelog': 'native'}
_BUILD_LOG: Final = re.compile(r'/(envs|native)/([A-Za-z0-9][A-Za-z0-9._-]*)\.log\b')


def build_log_command(read: str, key: str, root: str) -> str:
    """The tail of ``<root>/<envs|native>/<key>.log`` (:data:`BUILD_LOGS`), bounded to :data:`LOG_LINES` lines.

    Raises:
        ValueError: *key* not a plain name -- named, nothing run.

    """
    if not REPO_NAME.fullmatch(key) or key == '..':
        msg = f'look: {read} takes one build key ({read} <key>, {REPO_NAME.pattern})'
        raise ValueError(msg)
    path = shlex.quote(f'{root}/{BUILD_LOGS[read]}/{key}.log')
    return f'tail -n {LOG_LINES} {path} 2>&1'


def build_log_door(text: str) -> str:
    """The read (``look envlog`` of ``python -m dev_lab.dev.hpcaccount``) of the log *text* names, else ``''``.

    Short -- the key and the account are the log path's, beside it -- for a forge status cut at 139 characters.
    """
    if not (named := _BUILD_LOG.search(text)):
        return ''
    return f'look {next(r for r, d in BUILD_LOGS.items() if d == named[1])}'


def preps_command(root: str) -> str:
    """The read of every environment prep under *root*: its job id, its kit and the ``#SBATCH`` lines it asked."""
    preps = shlex.quote(f'{root}/jobs/envprep')
    return (
        f'for d in {preps}/*/; do [ -f "$d/prep.sbatch" ] || continue; '
        'echo "== $d job=$(cat "$d/job" 2>/dev/null) kit=$(cat "$d/kit" 2>/dev/null)"; '
        'grep "^#SBATCH" "$d/prep.sbatch"; done'
    )


#: One line a run: its sha, newest state and tree ages, recorded or not, repo, each state's builds. A state file holds
#: every id of its run (15 MB), so it is mapped and searched from the end its key stands at, never read whole five
#: times over: 94 s for one account, and ssh gave up on the silence (2026-12-30).
_RUNS: Final = r"""
import mmap, os, re, sys, time
from pathlib import Path
def age(paths):
    made = [os.stat(p).st_mtime for p in paths if os.path.exists(p)]
    return f'{int((time.time() - max(made)) / 3600)}h' if made else '-'
def said(path):
    with open(path, 'rb') as f:
        try:
            held = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:
            return False, '', ''
        with held:
            repo = re.search(rb'"repo"\s*:\s*"([^"]*)"', held)
            builds = re.search(rb'"builds"\s*:\s*(\{[^}]*\})', held)
            words = [re.sub(rb'\s+', b'', m.group(1)).decode() if m else '' for m in (repo, builds)]
            return (held.rfind(b'"record"') >= 0, *words)
print('== runs: sha state_age tree_age recorded repo builds', flush=True)
runs = Path(sys.argv[1], 'runs')
for run in sorted(runs.iterdir()) if runs.is_dir() else ():
    if not run.is_dir():
        continue
    states = sorted(run.glob('*/state.json'))
    told = [said(s) for s in states]
    repo = next((r for _, r, _ in told if r), '(none)')
    recorded = 'yes' if any(t[0] for t in told) else 'no'
    tree = run / 'tree'
    trees = [tree, tree / '.lab-ci', *(tree / '.lab-ci').glob('*')]
    print(run.name, age(states), age(trees), recorded, repo, *(b for _, _, b in told if b), flush=True)
"""


def runs_command(root: str) -> str:
    """Each ``runs/<sha>``: newest state and tree ages in hours, recorded or not, its repo; each run file; the queue.

    Measured 2026-12-01: a verification account kept 926 k files of one retired repo's run, retention called it in
    flight, and no read could say by which clause (state, tree, run file or job).
    """
    r = shlex.quote(root)
    age = 'a() { m=$(stat -c %Y "$1" 2>/dev/null); [ -n "$m" ] && echo $(((now - m) / 3600))h || echo -; }'
    field = r"""f() { tr -d '\n ' < "$2" 2>/dev/null | grep -o "\"$1\":[^,}]*" | head -n 1 | cut -d: -f2-; }"""
    return (
        f'python3 -c {shlex.quote(_RUNS)} {r}; now=$(date +%s); {age}; {field}; '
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

    The rows carry the memory asked and the peak Slurm SAMPLED: a job killed for memory may show a peak far below it.

    A run's prep job is known by the ``prep.sbatch`` in its ``sacct`` WorkDir: its ``prep.log`` and every step's
    ``<step>.txt`` there are shown, so a prep that failed in seconds names why (v1 #442).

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
        '-o JobID,JobName%40,State,ExitCode,Elapsed,TotalCPU,AllocCPUS,ReqMem,MaxRSS,NodeList,WorkDir 2>&1 '
        '| tail -n 20; '
        f'id=$(sacct -X -n -P {select} -o JobID 2>/dev/null | tail -n 1); '
        f'name=$(sacct -X -n -P {select} -o JobName%80 2>/dev/null | tail -n 1); '
        f'w=$(sacct -X -n -P {select} -o WorkDir%400 2>/dev/null | tail -n 1); '
        f'[ -n "$name" ] || name={q(job)}; show() {{ {show}; }}; '
        # a run's prep job (lab_commons.hpc.prep) keeps prep.log and one <step>.txt per step where it was submitted
        'if [ -n "$w" ] && [ -f "$w/prep.sbatch" ]; then show "$w"/prep.log; '
        'for s in "$w"/*.txt; do [ -f "$s" ] && show "$s"; done; else '
        'case "$name" in '
        f'envprep-*) show {q(root)}/jobs/envprep/"${{name#envprep-}}"/prep.log ;; '
        f'lab-*) show {q(root)}/serve/"${{name#lab-}}-$id".log ;; '
        f'*) d=$(ls -1td {q(root)}/jobs/*/"$name"-* 2>/dev/null | head -n 1); '
        'if [ -n "$d" ]; then show "$d"/results.jsonl; '
        'else echo "== no run directory $name-* under the jobs tree and no prep.sbatch at its WorkDir ${w:-(none)}: '
        'an array task keeps only the tail its worker --close writes into results.jsonl"; fi ;; '
        'esac; fi'
    )


#: The QOS and association columns that cap what a user's pending job may start: per-user jobs, submits and TRES,
#: the group's, and the wall.
_QOS_LIMITS: Final = 'Name,Priority,MaxJobsPU,MaxSubmitPU,MaxTRESPU,GrpJobs,GrpTRES,MaxWall'
_ASSOC_LIMITS: Final = 'Account,Partition,QOS,Fairshare,MaxJobs,MaxSubmit,GrpJobs,GrpTRES'


def pending_command(job: str) -> str:
    """Why this user's pending jobs (or job *job*, an id) wait: reason, priority factors, fair-share, limits.

    ``squeue`` names each job's reason (``Priority``, ``Resources``, ``QOSMaxJobsPerUserLimit``, ...) and expected
    start; ``sprio`` its priority factors; ``sshare`` this user's fair-share; ``sacctmgr`` the limits of the QOSes the
    pending jobs ask and of this user's associations -- the cap a ``*Limit`` reason names. Read-only (issue #1817).

    Raises:
        ValueError: *job* that is not a Slurm job id -- named, nothing run.

    """
    if job and not job.isdigit():
        msg = f'look: pending takes one Slurm job id or none (every pending job of this user), not {job!r}'
        raise ValueError(msg)
    one = f' -j {job}' if job else ''
    pending = f'squeue --me -h -t PD{one}'
    return (
        'echo "== pending: id|name|partition|qos|reason|priority|expected start"; '
        f'{pending} -o "%i|%j|%P|%q|%r|%Q|%S" 2>&1; '
        f'echo "== sprio (priority factors)"; sprio -l{one or ' -u "$(id -un)"'} 2>&1 | head -n 50; '
        'echo "== sshare (fair-share)"; sshare -l -U 2>&1; '
        f'q=$({pending} -o %q 2>/dev/null | sort -u | paste -sd, -); echo "== qos limits: ${{q:-(no pending job)}}"; '
        f'[ -z "$q" ] || sacctmgr -n -P show qos "$q" format={_QOS_LIMITS} 2>&1; '
        f'echo "== association limits"; sacctmgr -n -P show assoc user="$(id -un)" format={_ASSOC_LIMITS} 2>&1'
    )


__provenance__ = ('original',)
