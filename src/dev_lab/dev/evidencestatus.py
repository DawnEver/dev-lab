"""THE EVIDENCE RECORD's producers: the author's own run, posted as a commit status on the head it measured (D320).

The record is two contexts under :data:`~dev_lab.dev.forgecontexts.EVIDENCE_PREFIX` on the head sha, read by the
ready gate EVIDENCE-AT-HEAD (:mod:`dev_lab.dev.forgegates`) and the train:

* :data:`VERIFY_CONTEXT` -- ``verify --post``: the verdict's outcome as the state
  (:func:`~dev_lab.dev.forgestatus.state_for`), the counts and the log digest as the description
  (:func:`post_verify`);
* :data:`CARGO_CONTEXT` -- ``forge evidence cargo``: the declared ``cargo test`` and ``clippy`` of every workspace
  (:func:`dev_lab.dev.cargostep.argv`, boxed as the cargo part is), success only when every one exits 0
  (:func:`post_cargo`).

A run is evidence of a commit only when the tree was clean and HEAD unmoved throughout
(:func:`~dev_lab.dev.forgestatus.verdict_commit`); any other run posts nothing and says why. Both post through the
one status door, :func:`~dev_lab.dev.forgestatus.status_post`. These are the author's evidence, not the forge's
verdict (``tests/<part>``, VERDICTS-FROM-THE-FORGE): no producer claim is needed to post them.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev import cargostep
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import EVIDENCE_PREFIX
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgestatus import CommitStatus, head_sha, state_for, status_post, verdict_commit
from dev_lab.dev.forgework import Client
from dev_lab.dev.treedirt import status_paths

if TYPE_CHECKING:
    from dev_lab.dev.verdict import Verdict

__all__ = ['CARGO_COMMANDS', 'CARGO_CONTEXT', 'VERIFY_CONTEXT', 'main', 'post_cargo', 'post_verify']

VERIFY_CONTEXT: Final = f'{EVIDENCE_PREFIX}verify'
CARGO_CONTEXT: Final = f'{EVIDENCE_PREFIX}cargo'
#: What ``forge evidence cargo`` runs per workspace: the tests and the lint (fmt and doc stay the cargo part's).
CARGO_COMMANDS: Final = ('test', 'clippy')
_NO_COMMIT: Final = (
    'the tree was dirty or HEAD moved during the run, so it is evidence of no commit; commit, then re-run'
)


def post_verify(root: Path, verdict: Verdict, commit: str | None, *, client: Client | None = None) -> str:
    """Post *verdict* as :data:`VERIFY_CONTEXT` on *commit*; the one line to print (a refused post included)."""
    if commit is None:
        return f'verify --post: nothing posted -- {_NO_COMMIT} with --post'
    result = verdict.result
    reported = len(result.proof.reported) if result.proof is not None else 0
    description = (
        f'{result.outcome.value}: {reported} reported, {len(result.failures)} failed; '
        f'log {verdict.log.digest[:16]} ({verdict.log.lines} lines)'
    )
    try:
        status_post(
            client or client_for(root), commit, context=VERIFY_CONTEXT, state=state_for(result.outcome),
            description=description,
        )  # fmt: skip
    except ForgeCallFailed as failed:
        return f'verify --post: the post failed ({failed}); the verdict stands -- re-run with --post to post it'
    return f'verify --post: {VERIFY_CONTEXT} {state_for(result.outcome)} on {commit[:12]} -- {description}'


def post_cargo(
    root: Path, client: Client, *, launch: Callable[[list[str]], int], cargo: str
) -> tuple[str, CommitStatus]:
    """Run :data:`CARGO_COMMANDS` on every workspace at HEAD and post :data:`CARGO_CONTEXT` there: ``(sha, status)``.

    Raises:
        ValueError: no workspace is tracked, or the run is evidence of no commit (nothing is posted).

    """
    found = cargostep.tracked_workspaces(root)
    if not found:
        msg = f'forge evidence cargo: refused -- {root} tracks no cargo workspace, so there is no cargo evidence'
        raise ValueError(msg)
    before, start = head_sha(root), status_paths(root)
    codes = {
        cargostep.node(one, command): cargostep.boxed_run(root, cargo, one, command, launch)
        for one in found
        for command in CARGO_COMMANDS
    }
    commit = verdict_commit(before, head_sha(root), start, status_paths(root))
    if commit is None:
        msg = f'forge evidence cargo: nothing posted -- {_NO_COMMIT}'
        raise ValueError(msg)
    failed = [name for name, code in codes.items() if code]
    description = f'{len(codes) - len(failed)}/{len(codes)} passed' + (f'; failed: {", ".join(failed)}' * bool(failed))
    state = 'failure' if failed else 'success'
    return commit, status_post(client, commit, context=CARGO_CONTEXT, state=state, description=description)


def _say(line: str, *, err: bool = False) -> None:
    (sys.stderr if err else sys.stdout).write(f'{line}\n')


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """``forge evidence cargo``: exit 0 posted green, 1 posted red or the forge failed, 2 refused."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forge evidence', description=__doc__)
    parser.add_argument('kind', choices=('cargo',), help='cargo: test + clippy per workspace -> evidence/cargo')
    parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    cargo = shutil.which('cargo')
    if cargo is None:
        _say('forge evidence cargo: refused -- no cargo on this host; install the rust-toolchain.toml pin', err=True)
        return 2
    try:
        commit, posted = post_cargo(root, client_for(root), launch=cargostep.spawn_in(root), cargo=cargo)
    except ValueError as refused:
        _say(str(refused), err=True)
        return 2
    except ForgeCallFailed as failed:
        _say(f'forge evidence cargo: the post failed ({failed}); re-run once the forge answers', err=True)
        return 1
    _say(f'{CARGO_CONTEXT} {posted.state} on {commit[:12]}: {posted.description}')
    return 0 if posted.state == 'success' else 1
