"""The BACKGROUND-SHELL-IS-BOUNDED and SLEEP-POLL deny rows -- pure DATA; the first judged only in the background.

``when: 'background'``: the engine binds the row only when the call carries ``run_in_background``, and then asks
:mod:`dev_lab.dev.shelllife` (``--admit``) for the judgment -- a line starts with ``timeout <n>``, and above
:data:`DEFAULT_LIFETIME_S` carries the USER's grant (user ruling 2026-11-15). This pattern is the judgment only
where no interpreter can be asked. The default is declared HERE: the deny registry may not import the sweep,
which imports the registry through ``stoprun``. Refused rather than rewritten: the hook API's ``updatedInput`` is
dropped for Bash (the engine's own note, ``DENY, NOT REWRITE``).
"""

from __future__ import annotations

from typing import Final

__all__ = ['BACKGROUND_BOUNDED', 'DEFAULT_LIFETIME_S', 'SLEEP_POLL']

#: THE DEFAULT LIFETIME of an agent's background shell (user demand 2026-11-15), declared once.
DEFAULT_LIFETIME_S: Final = 50 * 60.0

_MINUTES = f'{DEFAULT_LIFETIME_S / 60:.0f}m'

BACKGROUND_BOUNDED: dict[str, object] = {
    'id': 'BACKGROUND-SHELL-IS-BOUNDED',
    # The whole line, not a segment: a bound on a LATER segment leaves the first one unbounded.
    'pattern': r'^(?![ \t]*(?:[A-Za-z_]\w*=\S*[ \t]+)*timeout[ \t]+(?:-\S+[ \t]+)*\d)',
    'matches': 'line',
    'when': 'background',
    'hazard': f'a background shell outlives its purpose and its session; the reaper stops one at {_MINUTES} '
    'unless the user granted more.',
    'remedy': f"Start the line with timeout {_MINUTES} <command> (compound: timeout {_MINUTES} bash -c '<line>'; one "
    f'that forks with & runs through the tree door: timeout {_MINUTES} {{python}} -m lab_commons.launch -- bash -c '
    "'<line>', since timeout ends only its own child). "
    'Longer: ask the user for the code; once they approve, {python} -m dev_lab.ops.consent grant <request.json> '
    '--code <code> (a longer bound names the request).',
    'needs': None,
    'refuses': (
        'until test -f done; do sleep 30; done',
        'python -m dev_lab.dev.forge watch --stream',
        'cd x && timeout 50m make',
        'echo timeout 5m',
    ),
    'permits': (
        'timeout 50m python -m dev_lab.dev.forge watch --stream',
        'timeout 40m sh -c "until test -f done; do sleep 30; done"',
        'timeout -k 10 90m make',
        'LC_ALL=C timeout 300 make',
    ),
}

#: A forge read: the family door (never ``forgefeed``, the door itself), ``gh``/``tea``, or a forge REST path.
_FORGE_READ = r'(?:dev_lab\.dev\.forge(?![\w])|\bgh\s+(?:pr|issue|api|run)\b|\btea\s|/api/v1/repos/|api\.github\.com/)'

SLEEP_POLL: dict[str, object] = {
    'id': 'SLEEP-POLL',
    # The whole line: the sleep and the forge read sit in different segments of one loop or chain.
    'pattern': r'(?=[^\n]*\b(?:sleep|Start-Sleep)\b)(?=[^\n]*' + _FORGE_READ + r')',
    'matches': 'line',
    'hazard': 'polling the forge with sleep (D319) spends a read per lap, hears an event a lap late, and wakes nobody '
    'when the turn ends.',
    'remedy': 'Wait on the one machine hearer instead, as a bounded background command: '
    '{python} -m dev_lab.dev.forgefeed await --session <id> --timeout 25m (it prints every new comment on each '
    'changed thread and moves your read receipt).',
    'needs': None,
    'refuses': (
        'sleep 60; python -m dev_lab.dev.forge pr view 9',
        'while true; do python -m dev_lab.dev.forge issue view 7; sleep 30; done',
        'until gh pr view 9 --json state | grep MERGED; do sleep 30; done',
        'sleep 120 && curl -s https://forge.example/api/v1/repos/o/r/issues/7/comments',
        'while ($true) { python -m dev_lab.dev.forge issue view 7; Start-Sleep 30 }',
    ),
    'permits': (
        'timeout 30m python -m dev_lab.dev.forgefeed await --session s1 --timeout 25m',
        'python -m dev_lab.dev.forge issue view 7',
        'sleep 5',
        'until test -f done; do sleep 30; done',
    ),
}
