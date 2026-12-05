"""The guard's SELF-REPAIR DOOR: which commands a broken agent guard still admits, and the sequence it names.

EVERY WALL TEACHES, AND A GUARD'S REPAIR DOORS ARE NEVER REFUSED BY THE GUARD THEY REPAIR (dev-lab #1193, #1195).
Two checkouts were left unrepairable by any agent: one whose ``agent_guard --install`` prescribed
``hook_adoption --repo`` that the PreToolUse bootstrap refused first, and one whose ``.js`` -> ``.cjs`` rename left
no ``.cjs`` engine, so even the fast-forward that would have brought it was refused. So when the engine or its rules
are missing, or the engine crashes, the bootstrap admits exactly the kit's repair invocations -- matched by MODULE
ARGV under a family interpreter (the :data:`~dev_lab.dev.agent_wiring.LAUNCHER_REL` launcher or a ``python``),
never by a loose substring, and with no shell operator riding along -- and refuses everything else naming
:data:`REPAIR_SEQUENCE`. Everything not matched stays fail closed.
"""

from __future__ import annotations

from typing import Final

__all__ = ['REPAIR_MODULES', 'REPAIR_PATTERN', 'REPAIR_SEQUENCE', 'repair_check']

#: The kit's repair invocations, as the module argv after ``-m dev_lab.dev.``: a JS regex alternative each.
REPAIR_MODULES: Final = (
    r'agent_guard --install',
    r'hook_adoption',
    r'famfiles',
    r'dep --(?:sync|bootstrap)',
    r'netverb -- git (?:fetch|pull --ff-only)',
)

#: A family interpreter: the node launcher (``py.cjs``) or a python, quoted or bare.
_INTERPRETER: Final = (
    r'(?:node +(?:"[^"]*py\.cjs"|[^\s"]*py\.cjs)|"[^"]*python[0-9.]*(?:\.exe)?"|[^\s"]*python[0-9.]*(?:\.exe)?)'
)

#: The whole command must be ONE repair invocation: no ``; & | < >``, backtick, ``$(`` or line break anywhere.
REPAIR_PATTERN: Final = (
    r'^(?![\s\S]*(?:[;&|<>`\n\r]|\$\())'
    + _INTERPRETER
    + r' +-m dev_lab\.dev\.(?:'
    + '|'.join(REPAIR_MODULES)
    + r')(?: [^\n\r]*)?$'
)


def repair_check() -> str:
    """The shell step exiting 0 when the hook payload on stdin is one repair invocation (:data:`REPAIR_PATTERN`)."""
    return (
        r"""node -e 'let s="";process.stdin.on("data",(d)=>s+=d).on("end",()=>{let c="";"""
        r"""try{c=String(JSON.parse(s).tool_input.command||"")}catch{}"""
        f"process.exit(/{REPAIR_PATTERN}/.test(c.trim())?0:1)}})'"
    )


#: The door a refusal names: each step one command under the launcher (or the checkout's python), in this order.
REPAIR_SEQUENCE: Final = (
    'run each alone with node "$CLAUDE_PROJECT_DIR/.claude/hooks/py.cjs" (or the venv python): '
    '-m dev_lab.dev.netverb -- git pull --ff-only, then -m dev_lab.dev.dep --sync, '
    'then -m dev_lab.dev.agent_guard --install (installs the engine and renders its rules)'
)
