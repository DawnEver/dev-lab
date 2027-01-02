"""The serve's data-PR step: an open PR on a repo this checkout consumes runs this checkout's tests at its head.

WHAT IS SCANNED IS DERIVED. The data repos are the urls of this served checkout's own
``[tool.dev_lab.data.*]`` rows (:func:`dev_lab.dev.datadeps.declared`) -- no second list
names them, and a checkout with no data row scans nothing.

THE PLAN IS :func:`dev_lab.dev.dataconsumers.runs`; this step only carries it out, in the consumer's own
checkout with the consumer's own interpreter (:func:`dev_lab.dev.venvpath.checkout_interpreter`, never a bare
``python``): sync the data copy to the PR head under the run's override, run the planned verify, then sync the
copy back to the pin with no override. The tracked tree and the pin are never touched -- the head reaches the
run only through :data:`dev_lab.dev.datadeps.OVERRIDE`.

A CLUSTER SEAT RUNS NOTHING FOR A DATA HEAD (:func:`read_step`). Its checkout's environment leaves the project out --
the package and its native are built in each run's own tree -- so the direct round there ended "not importable" at every
head (2027-01-01), and it would have run on a login node. A data head judged by its consumer IS a consumer commit whose
pin names that head: once a branch of the consumer holds one and its base part is recorded, the cells of the row's
``tests`` in that record are the verdict. Until then nothing is posted and the tick says what is missing.

THE RESULT GOES THROUGH THE OUTBOX (:mod:`dev_lab.dev.forgeoutbox`), like every test part, as a
``tests/consumer:<member>`` status addressed to the DATA repo (:attr:`~dev_lab.dev.forgeoutbox.Post.repo`);
the serve's own flush delivers it. A head whose context the data repo already holds is not run again. Only verify's
exit 1 is a red test; any other code past 0 (a refusal, nothing settled) is no verdict and posts ``error``, and both
name verify's own last line (2026-12-25: ``exit 2`` alone sent its reader to a host's log).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons import launch
from lab_commons.home import repos
from lab_commons.hpc.needsets import BASE
from lab_commons.log import emit

from dev_lab.dev import dataconsumers, datadeps
from dev_lab.dev.forgealarm import INTEGRATION, Alarm
from dev_lab.dev.forgecarry import SETTLED
from dev_lab.dev.forgeclaim import this_seat
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeoutbox import Post, enqueue, unprompted_client
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgerecordfailures import cells_at
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.harness import child_env
from dev_lab.dev.platformparts import origin_url
from dev_lab.dev.venvpath import checkout_interpreter, current_os_name

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    from lab_commons.hpc.testcells import TestCell

    from dev_lab.dev._forge_records import PullRequest

__all__ = ['RUN_TIMEOUT_S', 'adopters', 'read_step', 'serve_step', 'step']

_SYNC: Final = ('-m', 'dev_lab.dev.datadeps', 'sync')
#: A line naming a rule that refused (``DECLARED-LAYOUT: ...``), or verify's own verdict on why nothing ran.
_REFUSAL: Final = re.compile(r'[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+: |verify: (?:refused|inconclusive)')


def step(
    root: Path,
    member: str,
    *,
    pulls: Callable[[str], Sequence[PullRequest]],
    decided: Callable[[str, str], Collection[str]],
    execute: Callable[[list[str], Path, Mapping[str, str]], tuple[int, str]],
    interpreter: Callable[[Path], Path],
    say: Callable[[str], None],
) -> None:
    """Run and queue every consumer run *root* (the family member *member*) owes an open data PR.

    *pulls* lists a data repo's open PRs, *decided* the contexts a commit already holds there, *execute* runs an
    argv in a directory with an environment and returns its exit code and output -- each a seam a test fakes.
    """
    urls = sorted({dep.url for dep in datadeps.declared(root, overridden=False)})
    for url in urls:
        for pull in pulls(url):
            if not pull.head_sha or pull.draft:
                continue
            held = decided(url, pull.head_sha)
            for run in dataconsumers.runs(url, pull.head_sha, {member: root}):
                if run.context in held:
                    continue
                python = str(interpreter(run.root))
                env = child_env(run.env)
                execute([python, *_SYNC], run.root, env)
                code, output = execute([python, *run.argv[1:]], run.root, env)
                restored = child_env(drop=(datadeps.OVERRIDE,))
                execute([python, *_SYNC], run.root, restored)  # the copy goes back to the pin
                state = {0: 'success', 1: 'failure'}.get(code, 'error')
                why = f': {_said(output)}' if code else ''
                text = f'{member} at #{pull.number}: exit {code}{why}'
                enqueue(root, Post(pull.head_sha, run.context, state, text, repo=url))
                say(f'[serve] {run.context} on {url} #{pull.number} {pull.head_sha[:12]}: {state}')


def adopters(root: Path, head: str) -> list[str]:
    """The fetched branch tips of *root* whose ``pyproject.toml`` names *head*, the newest commit first."""
    tips = sorted(set(_git(root, 'for-each-ref', '--format=%(objectname)', 'refs/remotes/origin').split()))
    found = _git(root, 'grep', '-l', '-F', head, *tips, '--', 'pyproject.toml').splitlines() if tips else []
    shas = [line.partition(':')[0] for line in found]
    return _git(root, 'rev-list', '--no-walk', *shas).split() if shas else []


def _git(root: Path, *args: str) -> str:
    done = launch.run(['git', '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                      errors='replace', check=False, env=unlocated())  # fmt: skip
    return done.stdout  # grep's exit 1 is "no match", and a git that cannot answer finds no adopter


def _under(node: str, tests: Sequence[str]) -> bool:
    return not tests or any(node == one or node.startswith((f'{one.rstrip("/")}/', f'{one}::')) for one in tests)


def read_step(
    root: Path,
    member: str,
    *,
    pulls: Callable[[str], Sequence[PullRequest]],
    decided: Callable[[str, str], Collection[str]],
    adopted: Callable[[str], Sequence[str]],
    cells: Callable[[str], Mapping[str, TestCell] | None],
    say: Callable[[str], None],
) -> None:
    """Queue the verdict *root*'s own records hold on every open data PR it consumes; run nothing.

    *adopted* names the consumer commits whose pin is a data head, *cells* the base cells recorded at one of them
    (``None``: no final record). *decided* holds only RESULTS here: an ``error`` is no verdict, and is replaced.
    """
    context = f'{dataconsumers.CONTEXT}{member}'
    for dep in datadeps.declared(root, overridden=False):
        for pull in pulls(dep.url):
            if not pull.head_sha or pull.draft or context in decided(dep.url, pull.head_sha):
                continue
            said, judged = f'no branch of {member} pins it yet', None
            for sha in adopted(pull.head_sha):
                held = {node: cell for node, cell in (cells(sha) or {}).items() if _under(node, dep.tests)}
                if held and all(cell.status.decided for cell in held.values()):
                    judged = sha, held
                    break
                said = f'{member} {sha[:12]} pins it, and its base record does not answer every test of the row yet'
            if judged is None:
                say(f'[serve] {context} on {dep.url} #{pull.number} {pull.head_sha[:12]}: waits -- {said}')
                continue
            sha, held = judged
            red = sorted(node for node, cell in held.items() if cell.red)
            state = 'failure' if red else 'success'
            text = f'{member} {sha[:12]} pins it: {len(held)} tests, {len(red)} red{f", {red[0]}" if red else ""}'
            enqueue(root, Post(pull.head_sha, context, state, text, repo=dep.url))
            say(f'[serve] {context} on {dep.url} #{pull.number} {pull.head_sha[:12]}: {state}')


#: The longest one consumer run may take inside a serve tick.
RUN_TIMEOUT_S: Final = 3600


def _member(root: Path) -> str:
    """*root*'s family member name in this machine's ``[repos]``; its directory name when it is not listed."""
    mine = root.resolve()
    return next((name for name, path in repos().items() if Path(path).resolve() == mine), root.name)


def _said(output: str) -> str:
    """The line of verify's *output* naming why it did not pass: its first refusal, else its last line."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return next((line for line in lines if _REFUSAL.match(line)), lines[-1] if lines else 'it said nothing')


def _execute(argv: list[str], cwd: Path, env: Mapping[str, str]) -> tuple[int, str]:
    done = launch.run(
        argv, cwd=cwd, env=dict(env), check=False, timeout=RUN_TIMEOUT_S, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
    )  # fmt: skip
    emit(done.stdout, flush=True)
    return done.returncode, done.stdout


def serve_step(root: Path, *, say: Callable[[str], None], alarm: Callable[[Alarm], object]) -> None:
    """:func:`step`, or a cluster seat's :func:`read_step`, with the real forge and outbox; failure-contained."""
    os_name = current_os_name()

    def pulls(url: str) -> Sequence[PullRequest]:
        return pr_list(unprompted_client(root, url=url))

    def decided(url: str, sha: str) -> Collection[str]:
        return {one.context for one in status_list(unprompted_client(root, url=url), sha)}

    def results(url: str, sha: str) -> Collection[str]:
        return {one.context for one in status_list(unprompted_client(root, url=url), sha) if one.state in SETTLED}

    try:
        if this_seat() is not None:
            read_step(
                root, _member(root), pulls=pulls, decided=results, adopted=lambda head: adopters(root, head),
                cells=lambda sha: cells_at(unprompted_client(root), sha, BASE), say=say,
            )  # fmt: skip
            return
        step(
            root, _member(root), pulls=pulls, decided=decided, execute=_execute,
            interpreter=lambda here: checkout_interpreter(here, os_name=os_name), say=say,
        )  # fmt: skip
    except (datadeps.DataRefused, ForgeCallFailed, ListingIncomplete, OSError) as failed:
        alarm(Alarm(INTEGRATION, origin_url(root), 'a data PR could not run its consumer tests', str(failed)))


# ORIGINAL: the serve step that carries out a data PR's consumer runs (2026-11-11); no consumer held it.
__provenance__ = ('original',)
