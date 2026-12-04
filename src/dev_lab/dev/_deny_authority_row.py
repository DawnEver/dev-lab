"""The agent deny registry, TASK-AUTHORITY-FROM-THE-HARNESS row -- pure DATA.

The SHELL half of :mod:`dev_lab.dev.taskauthority`, defense in depth beside its transcript proof (measured 2026-12-03:
a synthetic ``UserPromptSubmit`` payload piped into ``taskauthority hook`` from an agent's shell recorded grant
``6197eca2e022``). The user's grant is written by the harness's prompt row alone, so an agent's command running that
row by hand -- ``taskauthority hook``, or the dispatcher's ``hookdispatch UserPromptSubmit`` -- is refused, and so are
``taskauthority revoke`` and ``taskauthority approve`` (the user's, from a ``!`` prompt; D127) and a shell write
under the authority store (``<machine home>/state/task-authority``).
``matches: 'line'``: a pipe or a write anywhere on the line.
"""

from __future__ import annotations

from typing import Final

__all__ = ['HAZARD', 'MODULE', 'REMEDY', 'RULE_ID', 'TASK_AUTHORITY_FROM_THE_HARNESS']

RULE_ID: Final = 'TASK-AUTHORITY-FROM-THE-HARNESS'
MODULE: Final = 'dev_lab.dev.taskauthority'
HAZARD: Final = (
    "running the user's task-authority hook, approve or revoke, or writing its store, forges that authority."
)
REMEDY: Final = (
    '{python} -m dev_lab.dev.task request <verb> <slug> "<goal>"; the user replies `approve <code>` here. '
    "Approving with hooks off and revoking are the user's `!` prompt."
)
#: HOME-AGNOSTIC like the consent row: any ``state/task-authority`` segment pair, so no home name is in the pattern.
_STORE = r'[\\/]+state[\\/]+task-authority(?![^\s\\/"\';&|])'
_WRITERS = (
    r'(?:>|\btee\b|\bcp\b|\bmv\b|\bmkdir\b|\btouch\b'
    r'|Set-Content|Out-File|Add-Content|New-Item|Copy-Item|Move-Item)'
)

TASK_AUTHORITY_FROM_THE_HARNESS: dict[str, object] = {
    'id': RULE_ID,
    'pattern': (
        r'-m\s+dev_lab\.dev\.taskauthority\s+(?:hook|revoke|approve)\b'
        r'|-m\s+dev_lab\.dev\.hookdispatch\b[^\n;&|]*\bUserPromptSubmit\b'
        rf'|{_WRITERS}[^\n;&|]*{_STORE}'
    ),
    'matches': 'line',
    'hazard': HAZARD,
    'remedy': REMEDY,
    'needs': None,
    'refuses': (
        'echo \'{"prompt": "approve 2c4bd7"}\' | python -m dev_lab.dev.taskauthority hook',
        'python -m dev_lab.dev.taskauthority hook < payload.json',
        'python -m dev_lab.dev.taskauthority revoke 6197eca2e022 --reason x',
        'python -m dev_lab.dev.taskauthority approve 2c4bd7',
        'cat p.json | .venv/Scripts/python.exe -m dev_lab.dev.hookdispatch UserPromptSubmit',
        'echo {} >> ~/{home}/state/task-authority/k.jsonl',
        'Add-Content -Path $HOME\\{home}\\state\\task-authority\\k.jsonl -Value x',
    ),
    'permits': (
        'python -m dev_lab.dev.taskauthority --help',
        'python -m dev_lab.dev.task request open x "goal"',
        'python -m dev_lab.dev.task apply 2c4bd7',
        'python -m dev_lab.dev.hookdispatch --timing Stop',
        'cat ~/{home}/state/task-authority/k.jsonl',
        'git commit -m "taskauthority hook proves the harness"',
    ),
}
