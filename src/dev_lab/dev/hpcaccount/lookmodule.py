"""The ``look`` reads that load an Lmod module first: modules, where, licenses, seats, find and tutorials.

Each is a fixed shell line built from a validated module name (:mod:`~dev_lab.dev.hpcaccount.lookwords`); the
license server source, ``lmutil`` and install roots are shared shell fragments, also used by ``checkout``
(:mod:`~dev_lab.dev.hpcaccount.lookcheckout`). The lmstat and module listings are parsed into rows here.
"""

from __future__ import annotations

import re
from typing import Final

from dev_lab.dev.hpcaccount.lookwords import REPO_NAME, module_and, module_name

__all__ = [
    'FOAM_ENV',
    'FOAM_UNSET',
    'LICENSE_RAW_LINES',
    'LICENSE_SOURCE',
    'LMOD',
    'LMUTIL',
    'LSDYNA_SKIPPED',
    'ROOTS',
    'find_command',
    'license_rows',
    'licenses_command',
    'module_rows',
    'modules_command',
    'seats_command',
    'tutorials_command',
    'where_command',
]

#: What ``module`` needs in a non-login shell: the system profile, its chatter discarded.
LMOD: Final = '. /etc/profile >/dev/null 2>&1; '
#: How many raw lines ``licenses`` and ``find`` keep (the shell bounds them too).
LICENSE_RAW_LINES: Final = 400
#: The lmstat summary line of one feature.
_USERS_OF: Final = re.compile(
    r'Users of (?P<name>\S+?):\s*\(Total of (?P<total>\d+) licenses? issued;\s*'
    r'Total of (?P<used>\d+) licenses? in use\)'
)
#: Sets ``$roots`` to the module's install roots: ``$ANSYS_INC`` and the ``ansys_inc/vNNN`` of each resolved solver.
ROOTS: Final = (
    'roots=$({ [ -n "$ANSYS_INC" ] && echo "$ANSYS_INC"; for t in mapdl fluent lsdyna ansysedt cfx5 workbench '
    'runwb2; do p=$(command -v "$t") && readlink -f "$p" | sed -n "s#^\\\\(.*/ansys_inc/v[0-9]*\\\\)/.*#\\\\1#p"; '
    'done; } | sort -u); echo "== roots"; echo "${roots:-(none: no ANSYS_INC and no solver on PATH)}"; '
)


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
        f'{LMOD}out=$(module -t avail 2>&1{keep}); '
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
    module_name(module, 'module name')
    return (
        f'{LMOD}module load {module} 2>&1; echo "== loaded"; module -t list 2>&1; '
        f'echo "== path"; p=$(command -v {tool}) && {{ echo "$p"; echo "== realpath"; readlink -f "$p"; }} '
        f'|| echo "{tool}: not on PATH after module load {module}"'
    )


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
LMUTIL: Final = (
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
    module_name(module, 'module name')
    n = LICENSE_RAW_LINES
    return (
        f'{LMOD}module load {module} 2>&1; {ROOTS}'
        f'{LMUTIL}{LICENSE_SOURCE}; '
        f'if [ -n "$lm" ] && [ -n "$srv" ]; then "$lm" lmstat -a -c "$srv" 2>&1 | head -n {n}; fi; '
        f'{_lsdyna(module)}'
        'if [ -n "$lstc" ]; then q=$(command -v lstc_qrun); for r in $roots; do [ -n "$q" ] || '
        'q=$(find "$r" -maxdepth 6 -name lstc_qrun -type f -perm -u+x 2>/dev/null | head -n 1); done; '
        'echo "== lstc_qrun ${q:-(none found)}"; '
        f'[ -n "$q" ] && "$q" -s "$lstc" -R 2>&1 | head -n {n}; fi'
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
    module_name(module, 'module name')
    return (
        f'{LMOD}module load {module} 2>&1; {ROOTS}{LMUTIL}{LICENSE_SOURCE}; {_ATTEMPT}'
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


#: What an OpenFOAM read says when the module set no OpenFOAM environment to source (measured 2026-12-03 on Ada:
#: ``openfoam-uoneasy/11-foss-2023a`` leaves ``$FOAM_TUTORIALS`` unset until its bashrc is sourced).
FOAM_UNSET: Final = 'OpenFOAM environment not set: FOAM_BASH/WM_PROJECT_DIR unset'
#: Sources the OpenFOAM environment a module names (``$FOAM_BASH``, else ``$WM_PROJECT_DIR/etc/bashrc``); stops
#: with :data:`FOAM_UNSET` when ``$FOAM_TUTORIALS`` is still unset. Shared by ``tutorials`` and ``checkout openfoam``.
FOAM_ENV: Final = (
    'if [ -n "$FOAM_BASH" ]; then . "$FOAM_BASH"; elif [ -n "$WM_PROJECT_DIR" ]; then '
    '. "$WM_PROJECT_DIR/etc/bashrc"; fi; if [ -z "$FOAM_TUTORIALS" ]; then '
    f'echo "== {FOAM_UNSET}"; exit 1; fi; '
)
#: How many cases ``tutorials`` lists, and how long its walk may run.
TUTORIALS_CAP: Final = 2000
TUTORIALS_S: Final = 120
#: ``tutorials``' walk of ``$FOAM_TUTORIALS``: each dir holding ``system/controlDict`` as ``<path>\t<solver>`` (its
#: ``solver`` entry -- OpenFOAM 11 ``foamRun`` -- else ``application``, else ``-``), bounded, then a count line.
TUTORIALS_WALK: Final = (
    f'cd "$FOAM_TUTORIALS" || exit 1; timeout {TUTORIALS_S} find . -path "*/system/controlDict" -type f 2>/dev/null '
    f'| LC_ALL=C sort | head -n {TUTORIALS_CAP + 1} | {{ n=0; while IFS= read -r f; do n=$((n + 1)); '
    f'if [ "$n" -gt {TUTORIALS_CAP} ]; then n={TUTORIALS_CAP}; echo "== truncated at {TUTORIALS_CAP} cases"; break; '
    'fi; c=${f%/system/controlDict}; c=${c#./}; '
    'e() { sed -n "s/^[[:space:]]*$1[[:space:]][[:space:]]*\\([^;[:space:]]*\\)[[:space:]]*;.*/\\1/p" "$f" '
    '| head -n 1; }; s=$(e solver); [ -n "$s" ] || s=$(e application); printf "%s\\t%s\\n" "$c" "${s:--}"; done; '
    'echo "== $n cases under $FOAM_TUTORIALS"; }'
)


def tutorials_command(module: str) -> str:
    """``module load <module>``, its OpenFOAM environment sourced, then every tutorial case and its solver.

    Read-only, on the login host: no compute step and no scratch dir (:data:`TUTORIALS_WALK`).

    Raises:
        ValueError: a missing or malformed module -- named, nothing run.

    """
    if not module or ' ' in module:
        msg = 'look: tutorials takes one <module>'
        raise ValueError(msg)
    module_name(module, 'module name')
    return f'{LMOD}module load {module} > /dev/null 2>&1; {FOAM_ENV}{TUTORIALS_WALK}'


def find_command(module: str, name: str) -> str:
    """``module load <module>``, then every executable *name* under its install roots and each ``AnsysEM`` binary.

    ``ansysedt`` also matches ``*edt*``, case-insensitively; both lists are bounded.

    Raises:
        ValueError: a malformed module or a name that is not a plain file name -- named, nothing run.

    """
    module_and(f'{module} {name}', 'find', 'name')
    match = f"-iname {name} -o -iname '*edt*'" if name == 'ansysedt' else f'-iname {name}'
    n = LICENSE_RAW_LINES
    return (
        f'{LMOD}module load {module} 2>&1; {ROOTS}echo "== found"; for r in $roots; do '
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


__provenance__ = ('original',)
