"""The agent deny registry, HARNESS-OUTPUT-IS-NO-RECORD row -- pure DATA; the shell half of :mod:`.harnessoutput`."""

from __future__ import annotations

from dev_lab.dev.harnessoutput import HAZARD, PATTERN, REMEDY, RULE_ID

__all__ = ['HARNESS_OUTPUT_IS_NO_RECORD']

HARNESS_OUTPUT_IS_NO_RECORD: dict[str, object] = {
    'id': RULE_ID,
    'pattern': PATTERN,
    'matches': 'argument',
    'hazard': HAZARD,
    'remedy': REMEDY,
    'needs': None,
    # A HINT: the file is the only place the running command's output exists now; the door is for the next one.
    'severity': 'hint',
    'refuses': (
        'cat C:/home-x/AppData/Local/Temp/claude/d316/420666cb/tasks/bkfvi4knr.output',
        'tail -5 "C:\\home-x\\AppData\\Local\\Temp\\claude\\p\\s\\tasks\\b1.output"',
        'grep -n FAIL /tmp/claude/p/s/tasks/b2.output',
        'Get-Content $env:LOCALAPPDATA/Temp/claude/p/s/tasks/b3.output -Tail 20',
    ),
    'permits': (
        'cat output/logs/26/12/20/verify/run.log',
        'tail -5 /tmp/claude/p/s/tasks/notes.txt',
        'grep -n x src/dev_lab/dev/tasks/a.output.py',
        'ls /tmp/claude',
    ),
}
