"""The ``look`` reads of an account's jobs and runs: ``job``, ``runs``, ``preps`` (``failed`` is one fixed line).

Each says why a job or run is where it is -- its ``sacct`` rows and the log its kind writes, the run tree's ages
and run files, the environment preps it submitted.
"""

from __future__ import annotations

import shlex
from typing import Final

from dev_lab.dev.hpcaccount.lookwords import REPO_NAME

__all__ = ['LOG_LINES', 'job_command', 'preps_command', 'runs_command']

#: How many lines of a tick log ``log`` reads.
LOG_LINES: Final = 200


def preps_command(root: str) -> str:
    """The read of every environment prep under *root*: its job id, its kit and the ``#SBATCH`` lines it asked."""
    preps = shlex.quote(f'{root}/jobs/envprep')
    return (
        f'for d in {preps}/*/; do [ -f "$d/prep.sbatch" ] || continue; '
        'echo "== $d job=$(cat "$d/job" 2>/dev/null) kit=$(cat "$d/kit" 2>/dev/null)"; '
        'grep "^#SBATCH" "$d/prep.sbatch"; done'
    )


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
        '-o JobID,JobName%40,State,ExitCode,Elapsed,TotalCPU,AllocCPUS,NodeList,WorkDir 2>&1 | tail -n 20; '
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


__provenance__ = ('original',)
