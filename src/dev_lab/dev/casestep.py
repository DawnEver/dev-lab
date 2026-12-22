"""A CASE REQUEST ON A CLUSTER SEAT -- the repository's declared case entry as ONE lab-commons array item (PROPOSED).

A consumer user ruling (system-level D9): "a dev-lab case-run producer runs a native case on a research seat (forge
request case --seat ezzls2)". The request (:data:`dev_lab.dev.forgerequest.CASE`) is claimed by the pinned research
seat like a test request (:func:`dev_lab.dev.forgeseatrequest.seat_runs`) and runs on the part path
(:mod:`dev_lab.dev.forgerun`): its run's ``collect`` carries the request's paths -- the case id, then each word of its
selection (:func:`dev_lab.dev.forgeseatrequest.seat_collect`) -- and it is an ITEM KIND of the lab-commons array like
the cargo part (:func:`dev_lab.dev.forgeslurm.entry_of`): :data:`ITEMS_ENTRY` lists ONE item in the prep job,
:data:`ITEM_ENTRY` runs it on a compute node.

THE COMMAND IS THE REPOSITORY'S. :func:`items` reads ``[tool.dev_lab.requests.case]`` at the run's sha, in the run's
own tree, through :func:`~dev_lab.dev.forgerequest.declared_request` -- the same reader and refusals the publisher
and the claim used -- so the node runs exactly what the commit declares, the case appended. The item exits as the
entry does: 0 passes, any other exit is a decided red naming the case and its exit, and no interpreter raises an
environment error. What the entry writes and the row declares as ``outputs`` is packed beside the run record
(:mod:`dev_lab.dev.artifacts`) and read back with ``forge records``.

THE COLLECT REACHES ``items`` AS ITS THIRD ARGUMENT. lab-commons' entry runner calls ``items(tree, sha)`` today; a
case needs the run's ``collect`` too, so until the runner passes it (``items(tree, sha, collect)``) :func:`items`
refuses naming that gap rather than guessing a case.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door

from dev_lab.dev.forgerequest import CASE, case_of, context_producer, declared_request

__all__ = ['ITEMS_ENTRY', 'ITEM_ENTRY', 'is_case', 'items', 'node', 'run_item']

#: The lab-commons array entry (``module:function``) that runs the case item on a compute node.
ITEM_ENTRY: Final = 'dev_lab.dev.casestep:run_item'
#: The lab-commons prep entry (``module:function``, ``items(tree, sha, collect)``) listing the case item.
ITEMS_ENTRY: Final = 'dev_lab.dev.casestep:items'
#: How much of the entry's output a red's reason keeps (its tail: where a run says why it stopped).
_TAIL: Final = 2000
_NO_COLLECT: Final = (
    'a case item needs the run collect (the case id and selection): this lab-commons entry runner calls '
    'items(tree, sha) only -- door: relock onto a lab-commons whose entry runner passes items(tree, sha, collect)'
)


def is_case(request: str) -> bool:
    """Whether the request context *request* is a :data:`~dev_lab.dev.forgerequest.CASE` request."""
    return bool(request) and context_producer(request) == CASE


def node(case: str, selection: str = '') -> str:
    """The cell id the case run is recorded under: ``case <id>`` with ``--select <s>`` when given."""
    return f'case {case} --select {selection}' if selection else f'case {case}'


def items(root: Path, sha: str, collect: str = '') -> list[dict[str, Any]]:
    """:data:`ITEMS_ENTRY`: the ONE item of *sha*'s case request whose paths *collect* carries (shell-quoted).

    Raises:
        UndeclaredRequest: the case or its row is refused at *sha* (the publisher's own refusal).
        ValueError: no *collect* reached it (:data:`_NO_COLLECT`).

    """
    if not collect:
        raise ValueError(_NO_COLLECT)
    paths = tuple(shlex.split(collect))
    declared = declared_request(root, sha, CASE, paths)
    return [{'node': node(*case_of(paths)), 'argv': list(declared.argv)}]


def run_item(item: dict[str, Any]) -> dict[str, Any]:
    """:data:`ITEM_ENTRY`: run the declared entry with this tree's interpreter (the cwd is the tree).

    Exit 0 passes; any other exit RETURNS a reason naming the case, its exit and the output's tail, so the item is a
    decided red; an interpreter that cannot start raises, an environment error.
    """
    done: subprocess.CompletedProcess[str] = _door.run(
        [sys.executable, *item['argv']], cwd=Path.cwd(), capture_output=True, text=True, encoding='utf-8',
        errors='replace', check=False,
    )  # fmt: skip
    if done.returncode == 0:
        return {'exit': 0, 'node': item['node']}
    tail = (done.stdout + done.stderr)[-_TAIL:]
    text = f'{item["node"]}: exit {done.returncode}\n{tail}'
    return {'exit': done.returncode, 'node': item['node'], 'reason': {'kind': 'exit', 'text': text}}


# ORIGINAL: 2026-12-20, the case request on a research seat (consumer system-level D9, PROPOSED)
__provenance__ = ('original',)
