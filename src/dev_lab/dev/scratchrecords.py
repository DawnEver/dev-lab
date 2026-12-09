"""RECORDS-NEVER-LAND-IN-SCRATCH (PROPOSED vocabulary, 2026-12-04): a record is never written under ``scratch/``.

User-flagged gap 2026-12-04: handoffs, notes, ruling drafts, logs, queues and poll state piled up in a consumer's
``scratch/`` -- about 700 MB from many seats -- and are lost when it is cleared, because ``scratch/`` admits only a
one-off experiment and is emptied by :mod:`dev_lab.dev.scratch` ``discard``. Every thing written has ONE home
(:data:`dev_lab.dev.codeplace.FAMILY_HOMES`): a LOG or RECORD goes to the dated log tree
``output/logs/<yy>/<mm>/<dd>/<kind>/`` (:mod:`dev_lab.dev.datedlog`), KNOWLEDGE (a handoff, a note, a ruling draft)
to ``.claude/memory/<yyyy>/<mm>/<dd>/``, and ``scratch/`` keeps only the experiment.

WHAT IS A RECORD, conservatively (:func:`record_kind`): a file named ``*.log``, ``*.jsonl`` or ``*.md``, or one whose
name holds ``handoff``, ``notes``, ``ruling``, ``queue`` or ``state``; never a code file
(:data:`~dev_lab.dev.codeplace.CODE_SUFFIXES`), which is the experiment itself whatever its name. A shell write that
APPENDS (``>>``, ``tee -a``, ``Add-Content``, ``-Append``) under scratch is a record whatever its name: a file grown
across calls is a log, a queue or a poll state. ``scratch/README.md``, the scratch anchor, is no record.

TWO HALVES, ONE PREDICATE. The ``codeplace`` write hook (Write/Edit/MultiEdit/NotebookEdit) calls
:func:`refuse_record_in_scratch`; the shell deny row :mod:`dev_lab.dev._deny_scratchrecord_row` prefilters a line
that writes and names ``scratch`` and asks :func:`main` (``--admit``), which places every target the line writes
through WRITES-STAY-IN-THE-TREE's shell reading (:func:`dev_lab.dev._writeroots_shell.shell_writes`, ``cd``
followed). A hookless machine is covered by the census (:mod:`dev_lab.dev.scratchcensus`), which REPORTS records
already under scratch and never moves one.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, BinaryIO, Final, cast

from dev_lab.dev._scratch_clear import SCRATCH_README
from dev_lab.dev._writeroots_shell import shell_assignments, shell_writes
from dev_lab.dev.codeplace import CODE_SUFFIXES, PlacementNotDeclared, checkout_root, scratch_placement
from dev_lab.dev.disclosure import details_for
from dev_lab.dev.shellplace import place
from dev_lab.dev.venvpath import current_os_name, expand_interpreter
from dev_lab.dev.writeroots import FORGE_BODY_DOOR

__all__ = [
    'DOOR',
    'HAZARD',
    'RECORD_SUFFIXES',
    'RECORD_WORDS',
    'RULE_ID',
    'judge',
    'main',
    'record_kind',
    'refuse_record_in_scratch',
    'scratch_of',
]

RULE_ID: Final = 'RECORDS-NEVER-LAND-IN-SCRATCH'
HAZARD: Final = (
    'scratch/ admits only a one-off experiment and is cleared, so a record there (a handoff, note, ruling draft, log, '
    'queue or poll state) is lost with it.'
)
#: Where each kind goes instead -- the one statement every refusal and report ends on.
DOOR: Final = (
    'a log or record goes to output/logs/<yy>/<mm>/<dd>/<kind>/ (the dated log tree); knowledge -- a handoff, a '
    'note, a ruling draft -- to .claude/memory/<yyyy>/<mm>/<dd>/<slug>.md; scratch/ admits only a one-off experiment. '
    f'{FORGE_BODY_DOOR}'
)
#: The suffixes that make a file a record, and what each is.
RECORD_SUFFIXES: Final = {'.log': 'a log', '.jsonl': 'a record stream', '.md': 'a note'}
#: Why an appending shell write under scratch is a record whatever its name.
_APPEND: Final = 'an append (a file grown across calls: a log, a queue, a poll state)'
#: Words that make a file a record when its name holds one (case-insensitive).
RECORD_WORDS: Final = ('handoff', 'notes', 'ruling', 'queue', 'state')


def record_kind(name: str) -> str | None:
    """What makes the file *name* a record (``'a log (.log)'``, ``"a record named 'handoff'"``); ``None`` if none."""
    path = Path(name.casefold())
    if path.suffix in CODE_SUFFIXES:
        return None
    if path.suffix in RECORD_SUFFIXES:
        return f'{RECORD_SUFFIXES[path.suffix]} ({path.suffix})'
    word = next((one for one in RECORD_WORDS if one in path.stem), None)
    return f'a record named {word!r}' if word else None


def scratch_of(path: Path) -> tuple[Path, Path] | None:
    """``(checkout, its declared scratch dir)`` when *path* lies under that scratch (never its README); else ``None``.

    The checkout is the nearest ancestor holding ``.git`` (a linked worktree judged on its own); its scratch is the
    one its ``layout.toml`` declares, the family ``scratch/`` without one.
    """
    target = Path(os.path.normpath(Path(path).resolve()))
    root = checkout_root(target)
    if root is None:
        return None
    try:
        scratch = (root / scratch_placement(root).scratch).resolve()
    except PlacementNotDeclared:
        return None
    if not target.is_relative_to(scratch) or target in {scratch, scratch / SCRATCH_README}:
        return None
    return root, scratch


def _refusal(path: Path, root: Path, why: str) -> str:
    """The refusal for the record *path* in *root*: what and why, the door with today's literal homes, details."""
    rel = Path(os.path.normpath(Path(path).resolve())).relative_to(root.resolve()).as_posix()
    day = time.localtime()
    here = (
        f'output/logs/{time.strftime("%y/%m/%d", day)}/<kind>/{Path(path).name} or '
        f'.claude/memory/{time.strftime("%Y/%m/%d", day)}/<slug>.md'
    )
    said = f'{RULE_ID}: {rel} is {why} -- {HAZARD}\nDoor: {DOOR} Here: {here}.\n{details_for(RULE_ID)}'
    return expand_interpreter(said, root, os_name=current_os_name())


def refuse_record_in_scratch(path: Path) -> str | None:
    """THE WRITE HALF: the refusal for writing *path*, or ``None`` when it is no record under a checkout's scratch."""
    found = scratch_of(path)
    why = record_kind(Path(path).name) if found else None
    return _refusal(path, found[0], why) if found and why else None


def judge(payload: dict[str, Any]) -> str | None:
    """THE SHELL HALF: the refusal for the shell call in hook *payload*, or ``None``.

    Each target the line writes is placed (``cd`` followed, same-line literal assignments expanded); one under a
    checkout's scratch is refused when it appends or is named a record. A target spelled through a variable the line
    does not assign is not this rule's: WRITES-STAY-IN-THE-TREE places or names it.
    """
    tool_input = payload.get('tool_input')
    command = cast('dict[str, object]', tool_input).get('command') if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    base = Path(str(payload.get('cwd') or Path.cwd()))
    env = shell_assignments(command)  # a session variable is WRITES-STAY-IN-THE-TREE's to place, never read here
    for target, cwd, appends in shell_writes(command):
        path = place(target, cwd, base, env=env)
        found = scratch_of(path) if path is not None else None
        if path is None or found is None:
            continue
        why = record_kind(path.name) or (_APPEND if appends else None)
        if why:
            return _refusal(path, found[0], why)
    return None


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``--admit``: judge the shell hook payload on stdin; exit 1 with the refusal on stdout, else 0."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.scratchrecords', description=main.__doc__)
    parser.add_argument('--admit', action='store_true', required=True)
    parser.parse_args(argv)
    try:
        payload = json.loads((stdin or sys.stdin.buffer).read().decode('utf-8'))
    except ValueError:
        return 0
    reason = judge(cast('dict[str, Any]', payload)) if isinstance(payload, dict) else None
    if reason is None:
        return 0
    out = stdout or sys.stdout.buffer
    out.write(reason.encode('utf-8'))
    out.flush()
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
