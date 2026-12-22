"""The agent deny registry, PYTHON-STDIN row -- pure DATA.

MEASURED 2026-12-20 (one consumer session, user-authorized fix): in one day five subagents ran
``python - <<'EOF' ... EOF`` (some with an empty heredoc) or ``python -I -``; through the harness the
interpreter's stdin arrived empty or never closed, and each process hung until it was stopped. The hazard
is the PROGRAM read from stdin, whatever spells it: an explicit ``-`` script operand, or no script operand
at all with stdin redirected (``python <<EOF``, ``python < x.py``). Any
interpreter path counts -- bare, a venv's, a quoted ``Program Files`` one -- with or without flags
(``-I``, ``-u``, ``-X utf8``, ``-W ignore``).

NOT a stdin program, so permitted: ``-m <module>`` and ``-c <code>`` (each ends the interpreter's options and
names the program; a ``-`` after them is the program's argument), a file operand (``x.py -``), the info flags
(``-V``, ``--version``, ``-h``), and a ``-`` inside a quoted argument of another command.

WHY A REFUSAL AND NOT A HINT: a hint lets the call run, and this call is the hang -- the hint would arrive with
the very process that never returns. WHY ``'shell'``: the shape is an interpreter launched by a SHELL; a line
of python or node source that begins ``py < 3`` is a comparison, never an invocation.
"""

from __future__ import annotations

from dev_lab.dev.venvpath import PYTHON_SLOT, VENV_LAYOUTS

__all__ = ['PYTHON_STDIN']

_NT = '/'.join(VENV_LAYOUTS['nt'])
_POSIX = '/'.join(VENV_LAYOUTS['posix'])

#: The interpreter word: python, pythonN[.M], or the py launcher, with an optional ``.exe``.
_PY = r'(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?'
#: Any path before it, a quoted one (spaces allowed) included.
_PROGRAM = rf'(?:["\'][^"\'\n]*[/\\]|["\']|[^\s"\';&|<>]*[/\\])?{_PY}["\']?'
#: The no-value flags that leave the program operand still to come (never ``c``/``m``, which name it, nor the
#: info flags ``h``/``V``, which print and exit).
_FLAGS = 'bBdEiIOPqsSuvx'
#: One option before the program operand: a flag cluster, ``-X``/``-W`` with its value, the launcher's ``-3[.N]``.
_OPTION = rf'(?:-[{_FLAGS}]*[XW](?:\S+|\s+\S+)|-[{_FLAGS}]+|-[23](?:\.\d+)*(?:-(?:32|64))?)'

PYTHON_STDIN: dict[str, object] = {
    'id': 'PYTHON-STDIN',
    # The program operand is `-`, or there is none and stdin is redirected. A bare `python` stays a door spelling:
    # the remedies name `{python} <args>`, and no incident was a bare REPL.
    'pattern': rf'{_PROGRAM}(?:\s+{_OPTION})*(?:\s+-(?=\s|$|[<>])|\s*(?=<))',
    'matches': 'shell',
    'hazard': 'python reading its program from stdin (`-`, or no script) hangs when the harness hands it '
    'an empty or unterminated stdin.',
    'remedy': f'Write the script to a file under scratch/ and run it as a file argument: {PYTHON_SLOT} '
    f'scratch/<name>.py [args]; for one line use {PYTHON_SLOT} -c "<code>"; then '
    f'{PYTHON_SLOT} -m dev_lab.dev.scratch discard scratch/<name>.py --as spent-helper.',
    'needs': None,
    'refuses': (
        "python - <<'EOF'",
        'python - <<EOF',
        'python -',
        'python -I -',
        'python -u -I - arg1 <<EOF',
        'python -X utf8 - <<PY',
        'python -Xutf8 -W ignore -',
        'python3.13 -',
        f'{_NT} - <<EOF',
        f'C:/work/repo/{_NT} -I -',
        f'/c/work/repo/{_POSIX} -',
        '"C:/Program Files/Python313/python.exe" -',
        'py -3 -',
        'python <<EOF',
        f'{_NT} -I <<EOF',
        'python < x.py',
    ),
    'permits': (
        f'{_NT} -m dev_lab.dev.verify',
        f'{_NT} -c "print(1)"',
        f'{_NT} -I -c "import sys" -',
        f'{_NT} -Im json.tool x.json',
        f'{_NT} scratch/probe.py -',
        f'{_NT} -X utf8 scratch/probe.py',
        f'{_NT} -V',
        f'{_NT} --version',
        'git commit -m "python - <<EOF hung"',
        "echo 'python -I -'",
        'pythonic-tool -',
        'py -0p',
        f'{_NT}',
    ),
}
