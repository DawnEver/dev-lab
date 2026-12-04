"""The agent deny registry, RECORDS-NEVER-LAND-IN-SCRATCH row (PROPOSED) -- pure DATA, its pattern a prefilter.

The SHELL half of :mod:`dev_lab.dev.scratchrecords`. Whether a target lies under a checkout's DECLARED scratch is a
question of the filesystem and its ``layout.toml``, which no regex reads; so this pattern only PREFILTERS a line that
writes (a redirect, ``tee``, a PowerShell writer) AND names a ``scratch`` path segment. Only then does the engine ask
:func:`dev_lab.dev.scratchrecords.main` (``--admit``), which places each target and refuses a record or an append
under scratch. A line naming no scratch starts no interpreter.
"""

from __future__ import annotations

from dev_lab.dev.scratchrecords import DOOR, HAZARD, RULE_ID

__all__ = ['RECORDS_NEVER_LAND_IN_SCRATCH']

#: Something on the line WRITES: a redirect that is no fd duplication, ``tee``, or a PowerShell writer.
_WRITES = r'(?:>(?!&)|\btee\b|\b(?:Out-File|Set-Content|Add-Content|out-file|set-content|add-content)\b)'
#: A ``scratch`` path segment: ``scratch/...``, ``.../scratch``, or ``cd scratch``.
_SCRATCH = r"""(?:^|[\s"'=/\\])scratch(?:[/\\\s"';&|)]|$)"""

RECORDS_NEVER_LAND_IN_SCRATCH: dict[str, object] = {
    'id': RULE_ID,
    'pattern': rf'^(?=[\s\S]*{_WRITES})(?=[\s\S]*{_SCRATCH})',
    'matches': 'line',
    'asks': 'dev_lab.dev.scratchrecords',
    'hazard': HAZARD,
    'remedy': f'No door: {DOOR}',
    'needs': None,
    # Each is refused by the judge in any checkout with the family scratch/.
    'refuses': (
        'echo x >> scratch/probe/out.txt',
        'echo x > scratch/ws5-handoff.txt',
        'pytest 2>&1 | tee scratch/f2-verify.log',
        'cat notes | tee -a scratch/queue.txt',
        'cd scratch && echo hi >> seen.txt',
        "cat <<'EOF' > scratch/c2033.md\n[WS5] fix pushed\nEOF",
        'Add-Content -Path scratch\\seen.txt -Value x',
    ),
    'permits': (
        'python scratch/probe/run.py > scratch/probe/out.csv',
        'echo x > output/logs/26/12/04/run/run.log',
        'echo x > .claude/memory/2026/12/04/notes.md',
        'cat scratch/notes.md',
    ),
}
