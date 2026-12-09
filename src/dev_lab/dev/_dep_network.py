"""The network half of :mod:`dev_lab.dev.dep`: every resolving command through the ONE retry door, and submodules.

NETWORK-RETRY-THEN-REPORT (2026-10-19, a consumer): a ``uv sync`` of a git dependency failed once on forge auth
and was not retried, and a worktree's ``git submodule update`` from a LOCAL path was refused as ``transport
'file' not allowed`` and retried as if transient. :func:`run_change` routes by
:func:`~dev_lab.dev._netverb_argv.is_network_verb`; :func:`init_submodules` opens the file transport for that
one command, only when a submodule really is local.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import devdeclared
from dev_lab.dev._netverb_argv import is_network_verb
from dev_lab.dev.diskfull import DiskFull
from dev_lab.dev.netverb import Diagnosis, run_network_verb

__all__ = ['CHILD_WALL_S', 'failure_line', 'init_submodules', 'run_change']

#: A HANG DETECTOR on the child process, not a performance bound. Thirty minutes is the wall the
#: family's `gate` tier already declares for a whole verdict run: a dependency change still running
#: past the wall of the tier that would be waiting on it is hung by the family's own definition,
#: whatever an install normally costs. No install here has been timed on an idle box, and a timing
#: from a busy one is not a property of the command.
CHILD_WALL_S: Final = 30 * 60


def run_change(
    argv: Sequence[str],
    *,
    run: Callable[..., Any],
    timeout: float,
    cwd: Path | None,
    environment: dict[str, str] | None,
    verb: Sequence[str] | None = None,
) -> int:
    """*argv*'s exit code; a resolving command goes through the ONE retry door (NETWORK-RETRY-THEN-REPORT).

    *verb* is the command *argv* runs when *argv* wraps it (a box run): it decides whether *argv* resolves.
    A child that wrote into a full volume raises :class:`~dev_lab.dev.diskfull.DiskFull`: ``dep`` names it DISK-FULL.
    """
    if is_network_verb(verb or argv):
        report = run_network_verb(argv, run=_read(run), timeout=timeout, cwd=cwd, env=environment)
        if report.diagnosis is Diagnosis.DISK_FULL:
            raise DiskFull.of(report.attempts[-1].output)
        said_output = '\n'.join(attempt.output for attempt in report.attempts)
        if not _NOTICED and (notice := devdeclared.hardlink_notice(said_output, environment or {})):
            _NOTICED.append(notice)
            emit(f'[dep] {notice}', err=True)
        if not report.ok:
            emit(f'[netverb] {report.remedy}', err=True)
            said = [line.strip() for line in report.attempts[-1].output.splitlines() if line.strip()]
            _FAILED[:] = said[-1:] or [f'exit code {report.returncode}, no output']
        return report.returncode
    options: dict[str, Any] = {'check': False, 'timeout': timeout}
    if cwd is not None:
        options['cwd'] = cwd
    if environment is not None:
        options['env'] = environment
    return run(list(argv), **options).returncode


#: The off-volume cache notice, once said this process (a run spawns several uv commands; it is said once).
_NOTICED: list[str] = []

#: The last line a failed resolving child printed: the cause a bootstrap's closing refusal names.
_FAILED: list[str] = []


def failure_line() -> str:
    """The last line the most recent failed resolving command printed; ``''`` when none failed."""
    return _FAILED[-1] if _FAILED else ''


def _read(run: Callable[..., Any]) -> Callable[..., Any]:
    """*run* with the child's output CAPTURED for the retry door to classify, then echoed (v1 #2397).

    The door's runner streams to the console, so the classifier read ``''`` and retried a deterministic rustc
    error as unclassified; the output is now read once, both streams together, and still shown.
    """

    def attempt(argv: Sequence[str], **options: Any) -> Any:  # noqa: ANN401 -- subprocess.run's own signature
        done = run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options)
        if done.stdout:
            emit(done.stdout.rstrip('\n'), err=True)
        return done

    return attempt


def _local_submodule_urls(root: Path) -> bool:
    """Whether any submodule of *root* is fetched from a LOCAL path -- git's ``file`` transport.

    The effective URL is the repo config's (``git submodule init`` copies it there, and a worktree shares
    it), so a ``.gitmodules`` naming the forge can still clone from ``<main>/.git/modules/...``.
    """
    urls: list[str] = []
    for source in (['config'], ['config', '-f', str(root / '.gitmodules')]):
        done = _door.run(
            [shutil.which('git') or 'git', '-C', str(root), *source, '--get-regexp', r'^submodule\..*\.url$'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
            timeout=60,
        )
        urls += [line.split(None, 1)[1] for line in done.stdout.splitlines() if ' ' in line]
    return any(_is_local(url) for url in urls)


def _is_local(url: str) -> bool:
    """A path or ``file://`` URL, never ``scheme://`` or scp-style ``host:path`` (a drive letter is a path)."""
    if url.startswith('file://'):
        return True
    if '://' in url:
        return False
    head, colon, _ = url.partition(':')
    return not colon or (len(head) == 1 and head.isalpha()) or '/' in head


def init_submodules(root: Path, *, dry_run: bool = False) -> str | None:
    """Initialize every submodule *root*'s commit records, through the network door; why it failed, else ``None``.

    A path dependency may point INTO a submodule (a vendored checkout), so a
    checkout whose submodules were never initialized cannot be resolved: ``uv`` reports the path as not
    existing. MEASURED 2026-10-19 on a serve checkout of a consumer, which bootstrapped only after a
    manual ``git submodule update --init``. Every sync, bootstrap and lock therefore does this first.
    """
    if not (root / '.gitmodules').is_file():
        return None
    # 2026-10-19: a worktree's submodule cloned from `<main>/.git/modules/...` was refused as `transport 'file'
    # not allowed` (git's default since 2.38.1) and retried as transient. The opening is scoped to this one
    # command and only when a submodule really is local; a forge URL never needs it.
    opening = ['-c', 'protocol.file.allow=always'] if _local_submodule_urls(root) else []
    command = [shutil.which('git') or 'git', *opening, '-C', str(root), 'submodule', 'update', '--init', '--recursive']
    if dry_run:
        emit('would run: ' + ' '.join(command))
        return None
    report = run_network_verb(command, timeout=CHILD_WALL_S)
    return None if report.ok else f'submodules of {root} could not be initialized: {report.remedy}'
