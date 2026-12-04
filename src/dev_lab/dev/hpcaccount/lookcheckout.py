"""The ``look`` reads run on a compute node: ``checkout``'s decks and verdicts, and the Slurm step that bounds them.

A license server reachable from compute nodes only is read through :func:`compute_step`; ``checkout`` runs the
smallest deck that makes a solver check a license out and judges its log (:data:`CHECKOUT_VERDICT`).
"""

from __future__ import annotations

import shlex
from typing import Final

from lab_commons.hpc.grants import Grant

from dev_lab.dev.hpcaccount.lookmodule import LICENSE_SOURCE, LMOD, LMUTIL, ROOTS
from dev_lab.dev.hpcaccount.lookwords import module_name

__all__ = ['CHECKOUT_DECKS', 'CHECKOUT_TOOLS', 'checkout_command', 'compute_step']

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
    'fluent': ('run.jou', '/file/set-batch-options no yes yes no\n/exit yes\n'),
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
#: Sets and says ``$top`` (the fluent install above its launcher), ``$bundled``/``$bmax`` (its real
#: ``libstdc++.so.6.0.*``, never a ``-gdb.py`` beside it -- measured 2026-12-03 on Ada), ``$syslib``/``$smax`` (the
#: system's, from ``ldconfig -p``), ``$rel`` and ``$cx``/``$need`` (a cortex binary and the GLIBCXX it requires);
#: facts only.
_GLIBCXX: Final = (
    f'top=$(dirname "$(command -v fluent)")/..; {_GMAX}'
    'bundled=$(find -L "$top" -maxdepth 8 -name "libstdc++.so.6.0.*" ! -name "*.py" -type f 2>/dev/null | head -n 1); '
    'syslib=$(ldconfig -p 2>/dev/null | awk "/libstdc\\+\\+\\.so\\.6 .*x86-64/ {print \\$NF; exit}"); '
    'bmax=$(gmax "$bundled"); smax=$(gmax "$syslib"); '
    'echo "== libstdc++ bundled ${bundled:-(none)} ${bmax:-}"; echo "== libstdc++ system ${syslib:-(none)} ${smax:-}"; '
    f'{_GLIBCXX_RELATION}; echo "== GLIBCXX: $rel"; '
    'cx=$(find -L "$top" -maxdepth 8 -type f -path "*lnamd64*" -name "cortex*" -perm -u+x 2>/dev/null | head -n 1); '
    'need=$(gmax "$cx"); echo "== GLIBCXX the cortex binary requires: ${need:-(unknown)} (${cx:-no cortex binary})"; '
)
#: Sets ``$ld`` to fluent's own library dirs, as its launcher builds them: ``lnamd64/syslib``, the
#: ``fluent/fluent*/lnamd64*`` dirs and ``cortex/lnamd64*`` (``fluent -env`` mixed in the module's Qt5 and nodejs).
_FLUENT_LD: Final = (
    'ld=$(find -L "$top" -maxdepth 5 -type d \\( -path "*/lnamd64/syslib" -o -path "*/fluent/fluent*/lnamd64*" '
    '-o -path "*/cortex/lnamd64*" \\) 2>/dev/null | paste -sd: -); echo "== fluent library dirs: ${ld:-(none)}"; '
)
#: ``fluent-diag``: read-only, nothing solved -- the libraries ``ldd`` cannot find for the launcher and the cortex
#: binary, plain and under fluent's own library dirs (:data:`_FLUENT_LD`), the libstdc++ versions and the GLIBCXX
#: cortex requires (:data:`_GLIBCXX`), facts only, ``$DISPLAY`` and the GL/X libraries present.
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
#: ``fluent``'s environment and launch, v0's working recipe (v0's fluent ``run.py`` ``command()`` and
#: ``launch_env`` ``solver_env()``): inside a Slurm step Intel MPI asks Slurm for a step of its own and hangs until
#: the timeout kills Cortex (measured 2026-12-03 on Ada), so every ``SLURM_*`` is unset and Hydra bootstraps by
#: fork; TEMP/TMP stay in the run dir; the license comes from ``ansyslmd.ini``.
_FLUENT_RUN: Final = (
    'for v in $(compgen -e | grep "^SLURM_"); do unset "$v"; done; export I_MPI_HYDRA_BOOTSTRAP=fork; '
    'mkdir -p "$PWD/tmp"; export TEMP="$PWD/tmp" TMP="$PWD/tmp"; '
    'fluent 3ddp -g -t1 -i "$PWD/run.jou" -wait < /dev/null'
)
#: How each tool is started on its deck in the run dir, its output on stdout, stdin ``/dev/null`` so a prompt
#: fails fast.
_CHECKOUT_RUNS: Final = {
    'mapdl': 'mapdl -b -np 1 -i in.dat < /dev/null',
    'fluent': f'bash -c {shlex.quote(_FLUENT_RUN)} < /dev/null',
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
    f'if grep -Eqi -e "{CHECKOUT_PROOF}" solver.log; then if [ "$rc" = 0 ]; then echo "== checkout: '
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
    module_name(module, 'module name')
    scratch = shlex.quote(f'{root}/scratch')
    setup = (
        f'mkdir -p {scratch} && d=$(mktemp -d {scratch}/look-checkout.XXXXXX) || exit 1; '
        """trap 'cd /; rm -rf "$d"' EXIT; cd "$d" || exit 1; echo "== scratch $d (removed on exit)"; """
    )
    timed = 'echo "== exit status $rc"; echo "== wall $((t1 - t0)) s"; '
    tail = f'echo "== solver log (last {LOG_TAIL} lines)"; tail -n {LOG_TAIL} "$d/solver.log"'
    if tool == 'fluent-diag':
        return f'{LMOD}module load {module} 2>&1; {FLUENT_DIAG}; echo "== checkout: {DIAGNOSED}"'
    if tool == 'openfoam':
        return (
            f'{LMOD}module load {module} 2>&1; {setup}t0=$(date +%s); '
            f'timeout {CHECKOUT_SOLVER_S} bash -c {shlex.quote(OPENFOAM_RUN)} < /dev/null > solver.log 2>&1; '
            f'rc=$?; t1=$(date +%s); {timed}{tail}; if [ "$rc" != 0 ]; then for f in log.blockMesh log.solver; do '
            f'[ -f "$f" ] && echo "== $f (last {OPENFOAM_TAIL} lines)" && tail -n {OPENFOAM_TAIL} "$f"; done; fi; '
            f'if [ "$rc" = 0 ]; then echo "== checkout: {RAN}"; else echo "== checkout: {FAILED} (status $rc)"; fi'
        )
    name, deck = CHECKOUT_DECKS[tool]
    return (
        f'{LMOD}module load {module} 2>&1; {ROOTS}{LMUTIL}{LICENSE_SOURCE}; {setup}'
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


__provenance__ = ('original',)
