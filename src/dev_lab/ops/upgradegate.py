"""THE RELEASE GATE: a dev-lab release is never carried to a host whose config it refuses (user ruling 2026-12-10).

Before ``ops upgrade`` installs a target, the TARGET's own strict loader (its :func:`dev_lab.ops.config.load`, retired
keys refused) loads this host's LIVE file: the target's ``src`` is staged from its commit (:func:`staged`) and run on
``[ops] python`` (:data:`LOADS`). A refusal is weighed against the reviewed candidate (``[ops.config]``'s source):

* the candidate loads under the target: the upgrade proceeds, and its post-install self-check says
  ``config apply pending`` (:mod:`dev_lab.ops.upgrade`);
* the candidate ALSO refuses (or none is declared or readable): the upgrade is refused BEFORE anything is installed,
  naming the live file, the candidate and the refused key, with the door -- fix the reviewed source first;
* the target's loader cannot run on this python (its imports need the family the target pins): the gate is
  unchecked, said once in the upgrade's line; the post-install self-check and its rollback still stand.

A workstation asks the same question before a code is spent (:mod:`dev_lab.dev.planrunupgrade`): the reviewed host
file, loaded by structure with the granted sha's loader.
"""

from __future__ import annotations

import io
import subprocess
import tempfile
import zipfile
from collections.abc import Callable, Generator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.netverb import run_network_verb

__all__ = ['LOADS', 'REFUSED', 'Stager', 'Verdict', 'archived', 'staged', 'target_loads', 'weigh']

#: Runs a command line; its exit code and stdout.
type Runner = Callable[[Sequence[str]], tuple[int, str]]

#: ``(source, ref)`` -> the target commit's ``src``, staged for the duration of the context.
type Stager = Callable[[str, str], AbstractContextManager[Path]]

#: The exit code :data:`LOADS` gives a file its loader refuses; any other failure leaves the file unchecked.
REFUSED: Final = 3

#: Loads ``argv[2]`` with the loader of the ``src`` tree at ``argv[1]`` (``argv[3]``: ``structure`` or ``full``).
LOADS: Final = (
    'import sys\n'
    'sys.path.insert(0, sys.argv[1])\n'
    'from pathlib import Path\n'
    'try:\n'
    '    import dev_lab.ops\n'
    '    from dev_lab.ops.config import load\n'
    'except Exception as gone:\n'
    "    print(f'the target loader does not import here: {type(gone).__name__}: {gone}')\n"
    '    raise SystemExit(4) from None\n'
    'try:\n'
    "    load(Path(sys.argv[2]), structure_only=sys.argv[3] == 'structure')\n"
    'except (TypeError, ValueError) as refused:\n'
    '    print(refused)\n'
    f'    raise SystemExit({REFUSED}) from None\n'
)


@dataclass(frozen=True)
class Verdict:
    """What a target's loader said of one file: ``refused`` (the refusal in ``said``), or ``unchecked`` and why."""

    refused: bool = False
    unchecked: bool = False
    said: str = ''


def target_loads(python: str, src: Path, file: Path, probe: Runner, *, structure: bool = False) -> Verdict:
    """*file* loaded by the loader of the target tree *src* on *python*: clean, refused, or unchecked."""
    code, said = probe([python, '-c', LOADS, str(src), str(file), 'structure' if structure else 'full'])
    last = (said.strip().splitlines() or [''])[-1][:400]
    if code == 0:
        return Verdict()
    if code == REFUSED:
        return Verdict(refused=True, said=last)
    return Verdict(unchecked=True, said=last or f'exit {code}')


def archived(git: Sequence[str], commit: str, into: Path) -> Path:
    """*commit*'s ``src`` (``git archive`` through the *git* argv prefix) extracted under *into*; its ``src`` path."""
    done = _door.run([*git, 'archive', '--format=zip', commit, 'src'], check=True, capture_output=True, env=unlocated())
    with zipfile.ZipFile(io.BytesIO(done.stdout)) as archive:
        archive.extractall(into)
    return into / 'src'


@contextmanager
def staged(source: str, ref: str) -> Generator[Path]:
    """The ``src`` of the commit *ref* names in *source*: a shallow fetch into a scratch repo, archived beside it."""
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}target-') as scratch:
        git = ['git', '-C', str(Path(scratch) / 'repo')]
        _door.run(['git', 'init', '-q', str(Path(scratch) / 'repo')], check=True, capture_output=True, env=unlocated())
        report = run_network_verb([*git, 'fetch', '-q', '--depth', '1', source, ref], env=unlocated())
        if not report.ok:
            raise ValueError(report.remedy)
        yield archived(git, 'FETCH_HEAD', Path(scratch) / 'tree')


def weigh(
    python: str,
    live: Path,
    candidate: Callable[[], str | None],
    *,
    target: str,
    tree: AbstractContextManager[Path],
    probe: Runner,
) -> tuple[str, str]:
    """``(refusal, unchecked)`` of carrying *target* to this host (module docstring); both empty: it may go.

    *candidate* reads the reviewed file (``None``: no ``[ops.config]``; raises when unreadable).
    """
    try:
        with tree as src:
            now = target_loads(python, src, live, probe)
            if not now.refused:
                return '', f'release gate unchecked ({now.said})' if now.unchecked else ''
            try:
                text = candidate()
            except (OSError, ValueError) as unread:
                return _refusal(target, live, now.said, f'unread ({unread})'), ''
            if text is None:
                return _refusal(target, live, now.said, 'none: this host declares no [ops.config]'), ''
            with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}candidate-') as scratch:
                file = Path(scratch) / live.name
                file.write_text(text, encoding='utf-8')
                next_ = target_loads(python, src, file, probe)
    except (OSError, ValueError, subprocess.CalledProcessError) as unstaged:
        return '', f'release gate unchecked (the target tree is unreadable: {unstaged})'
    if next_.refused:
        return _refusal(target, live, now.said, f'refused too ({next_.said})'), ''
    return '', ''  # the candidate lands it: the post-install self-check says config apply pending


def _refusal(target: str, live: Path, live_said: str, candidate: str) -> str:
    return (
        f"refused: release {target[:12]} refuses this host's live {live} ({live_said}) and its reviewed candidate "
        f"is {candidate}; nothing was installed. Door: fix the key in the reviewed source (hosts-config, this host's "
        'file) first, land it with `config apply`, then upgrade again'
    )
