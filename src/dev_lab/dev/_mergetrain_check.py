"""THE MERGE TRAIN'S ONE CHECK of a chain commit: boxed cargo on the touched crates, then the forge's parts.

* :func:`cargo_check` -- ``cargo check --locked`` and ``cargo clippy --locked -- -D warnings`` on every crate the
  commit touches from the base (:func:`dev_lab.dev._mergetrain_git.touched_crates`), each through the boxed cargo
  door (:mod:`dev_lab.dev.cargobox`) in a disposable detached tree (:func:`dev_lab.dev.scratchtree.scratch`). It
  catches dev-lab #1368's class -- two PRs green alone whose union does not compile -- in minutes, on this box,
  before anything is published, and it is what makes a bisect cheap.
* :func:`forge_parts` -- the claimed ``tests/<part>`` parts, PRODUCED BY THE FORGE SERVE, never run here
  (VERDICTS-FROM-THE-FORGE): the commit is published as a train branch (``[tool.dev_lab.forge] train_refs``,
  :func:`dev_lab.dev.forgeschedule.train_refs`), which the serve claims like a PR head, and its verdict is read by
  :func:`dev_lab.dev.forgewatch.watch` until it settles or the deadline passes (undecided, never a culprit).
* :func:`checks` -- the first non-green of several, in order.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev._mergetrain_core import GREEN, RED, UNDECIDED, Check, Rider, Verdict
from dev_lab.dev._mergetrain_git import touched_crates
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.forgewatch import TESTS, watch
from dev_lab.dev.forgework import Client
from dev_lab.dev.scratchtree import discard, scratch

__all__ = ['CARGO_STEPS', 'cargo_check', 'checks', 'failing_line', 'forge_parts']

#: The cargo commands each touched crate must pass, each run as ``cargo <step> --manifest-path <crate>``.
CARGO_STEPS: Final = (('check', '--locked'), ('clippy', '--locked', '--', '-D', 'warnings'))
_CARGO_WALL_S: Final = 3600

#: Runs one argv in a tree: ``(exit code, combined output)``.
Runner = Callable[[Sequence[str], Path], tuple[int, str]]


def _run(argv: Sequence[str], cwd: Path) -> tuple[int, str]:
    done = _door.run(
        list(argv),
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=_CARGO_WALL_S,
    )
    return done.returncode, done.stdout + done.stderr


def failing_line(output: str) -> str:
    """The first ``error`` line of a cargo run's output, else its last non-empty line."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return next((line for line in lines if line.startswith('error')), lines[-1] if lines else 'no output')


def cargo_check(root: Path, base: str, *, run: Runner = _run) -> Check:
    """The boxed cargo check of a chain commit against *base*; green when it touches no crate."""

    def judged(sha: str, _riders: Sequence[Rider]) -> Verdict:
        crates = touched_crates(root, base, sha)
        if not crates:
            return Verdict(GREEN)
        name = f'train-{sha[:12]}'
        made = scratch(root, name, sha)
        if not made.startswith('made'):
            return Verdict(UNDECIDED, f'no tree for {sha[:12]}: {made}')
        tree = Path(made.split()[1])
        try:
            for crate in crates:
                for step in CARGO_STEPS:
                    argv = [sys.executable, '-m', 'dev_lab.dev.cargobox', '--', 'cargo', step[0]]
                    code, output = run([*argv, '--manifest-path', crate, *step[1:]], tree)
                    if code:
                        return Verdict(RED, f'cargo {step[0]} {crate}: {failing_line(output)}')
        finally:
            discard(root, name)
        return Verdict(GREEN)

    return judged


def forge_parts(
    client: Client,
    publish: Callable[[str], str],
    *,
    deadline_s: float,
    every_s: float = 120.0,
    say: Callable[[str], None] = lambda _line: None,
    wait: Callable[..., int] = watch,
) -> Check:
    """The forge-produced parts of a chain commit: *publish* it (``''`` or the remedy), then watch its verdict."""

    def judged(sha: str, _riders: Sequence[Rider]) -> Verdict:
        if refused := publish(sha):
            return Verdict(UNDECIDED, f'{sha[:12]} not published: {refused}')
        code = wait(client, [sha], deadline_s=deadline_s, every_s=every_s, say=say)
        if code == 0:
            return Verdict(GREEN)
        if code == 1:
            red = [one for one in status_list(client, sha) if one.context.startswith(TESTS) and one.state != 'success']
            said = '; '.join(f'{one.context} {one.state}: {one.description}' for one in red)
            return Verdict(RED, said or f'{sha[:12]} red')
        return Verdict(UNDECIDED, f'{sha[:12]} parts not settled within {deadline_s:g} s')

    return judged


def checks(*ordered: Check) -> Check:
    """Each of *ordered* in turn; the first verdict that is not green, else green."""

    def judged(sha: str, riders: Sequence[Rider]) -> Verdict:
        for one in ordered:
            verdict = one(sha, riders)
            if verdict.state != GREEN:
                return verdict
        return Verdict(GREEN)

    return judged
