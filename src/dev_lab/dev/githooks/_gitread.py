"""What a git hook READS from git: the pre-push lines, the staged and pushed paths, the working-tree diff.

Split out of :mod:`dev_lab.dev.githooks.runner` (2026-11-25, MODULE-SIZE-ALARM) along its own seam: that module
selects and runs the hooks of a stage; this one only asks git what the stage is about.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    'GIT_TIMEOUT_S',
    'ZERO_SHA',
    'PushLine',
    'clean_merge',
    'git',
    'parse_push_lines',
    'push_range',
    'pushed_paths',
    'rewritten_paths',
    'staged_paths',
    'worktree_diff',
]

#: The object name git writes for the absent side of a ref: a deleted ref, or one the remote lacks.
ZERO_SHA: Final = '0' * 40

#: The fields of one pre-push line: local ref, local sha, remote ref, remote sha.
_PUSH_FIELDS: Final = 4

_GIT: Final = shutil.which('git') or 'git'
#: The wall on one git read of the runner (:mod:`dev_lab.dev.githooks.gitfailure` names it on expiry).
GIT_TIMEOUT_S: Final = 120


@dataclass(frozen=True)
class PushLine:
    """One ref a push updates, as git's pre-push protocol states it."""

    local_ref: str
    local_sha: str
    remote_ref: str
    remote_sha: str

    @property
    def deleted(self) -> bool:
        """The push deletes *remote_ref*: git writes the zero sha on the local side."""
        return self.local_sha == ZERO_SHA

    @property
    def line(self) -> str:
        """The line as git wrote it."""
        return f'{self.local_ref} {self.local_sha} {self.remote_ref} {self.remote_sha}'


def parse_push_lines(text: str) -> tuple[PushLine, ...]:
    """Git's pre-push stdin, one :class:`PushLine` per four-field line; anything else is not a ref line."""
    return tuple(
        PushLine(*fields) for fields in (line.split() for line in text.splitlines()) if len(fields) == _PUSH_FIELDS
    )


def git(root: Path, *args: str) -> str:
    return _door.run(
        [_GIT, '-C', str(root), *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=True,
        timeout=GIT_TIMEOUT_S,
    ).stdout


def staged_paths(root: Path) -> tuple[str, ...]:
    """The paths a commit would add or change -- deletions name no file a hook could read.

    During a merge (``MERGE_HEAD``), a path counts only when it differs from HEAD AND from every merged head: what
    the merge itself writes, never what one side already held.
    """
    found = _diff_names(root, '--cached')
    for parent in _merge_heads(root):
        theirs = set(_diff_names(root, '--cached', parent))
        found = tuple(path for path in found if path in theirs)
    return found


def _diff_names(root: Path, *args: str) -> tuple[str, ...]:
    out = git(root, 'diff', *args, '--name-only', '--diff-filter=ACMR', '-z')
    return tuple(path for path in out.split('\0') if path)


def _merge_heads(root: Path) -> tuple[str, ...]:
    """The heads an in-progress merge brings in (git's ``MERGE_HEAD`` file, one per line); none outside a merge."""
    path = Path(git(root, 'rev-parse', '--git-path', 'MERGE_HEAD').strip())
    path = path if path.is_absolute() else root / path
    return tuple(path.read_text(encoding='utf-8').split()) if path.is_file() else ()


def clean_merge(root: Path) -> bool:
    """The commit in progress is a CLEAN merge: one merged head, and the index tree is git's own merge of the two.

    ``git merge-tree --write-tree HEAD <head>`` writes the tree a conflict-free merge yields (exit 1 on a conflict);
    the index tree equal to it carries no resolution and no hand edit, only content its parents already held. An
    octopus, a conflict or git failing to answer is not clean, so every row runs.
    """
    heads = _merge_heads(root)
    if len(heads) != 1:
        return False
    try:
        written = git(root, 'merge-tree', '--write-tree', 'HEAD', heads[0]).split()
        merged = written[0] if written else ''
        return merged == git(root, 'write-tree').strip()
    except subprocess.CalledProcessError:
        return False


def pushed_paths(
    root: Path, lines: Sequence[PushLine], walked: dict[PushLine, tuple[str, ...]] | None = None
) -> tuple[str, ...]:
    """The paths the pushed commits change: commits the remote lacks, a merge counting only its own content.

    ``--cc`` (dense combined diff) names a merge's path only when it differs from every parent, so a merge of the
    integration branch into a lane carries none of integration's files. A ref the remote already holds walks only
    its own FIRST-PARENT range, ``<remote sha>..<local sha>``: what a merge brings in stays behind it, and the cost
    is the pushed range, never the number of refs (MEASURED: ``--not --remotes`` on a large repo outran the git
    wall). Only a NEW ref (no remote sha) walks past every remote-tracking ref (``--remotes``), its only bound; those
    refs are named whatever git was handed (a remote name or a URL, v1 D394: a URL matched none). A
    stage hands every hook's call the same *walked* memo, so each line is walked once however many hooks read it.
    """
    found: dict[str, None] = {}
    walked = {} if walked is None else walked
    for line in lines:
        if line not in walked:
            walked[line] = _line_paths(root, line)
        found.update(dict.fromkeys(walked[line]))
    return tuple(found)


def _line_paths(root: Path, line: PushLine) -> tuple[str, ...]:
    """The paths one pushed ref line changes (:func:`pushed_paths`)."""
    if line.deleted:
        return ()
    known = _has_commit(root, line.remote_sha)
    if not (known and line.remote_sha != ZERO_SHA) and (base := _integration_base(root, line.local_sha)):
        # A NEW ref: what it adds over integration is ONE tree diff from their merge-base. `log --cc` over every
        # unpushed merge of an integration branch outran the git wall on its first push (v1 #3320).
        out = git(root, 'diff', '--name-only', '--diff-filter=ACMR', '-z', base, line.local_sha)
    else:
        out = git(root, 'log', *push_range(line, known=known))
    return tuple(dict.fromkeys(path.strip() for path in out.split('\0') if path.strip()))


def _integration_base(root: Path, sha: str) -> str | None:
    """The merge-base of *sha* and ``origin/<integration>``; ``None`` when no integration ref is here."""
    from dev_lab.dev.checkoutfollow import integration  # noqa: PLC0415 -- only a new ref's push pays for it

    try:
        name = integration(root)
    except subprocess.CalledProcessError, OSError, ValueError:
        return None
    if not name:
        return None
    done = _door.run(
        [_GIT, '-C', str(root), 'merge-base', sha, f'refs/remotes/origin/{name}'],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT_S,
    )
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def push_range(line: PushLine, *, known: bool) -> tuple[str, ...]:
    """The ``git log`` arguments naming what *line* pushes (:func:`pushed_paths`); *known*: the remote sha is here."""
    head = ('--name-only', '--diff-filter=ACMR', '-z', '--format=')
    if known and line.remote_sha != ZERO_SHA:
        return ('--first-parent', '--cc', *head, line.local_sha, '--not', line.remote_sha)
    return ('--cc', *head, line.local_sha, '--not', '--remotes')


def _has_commit(root: Path, sha: str) -> bool:
    done = _door.run(
        [_GIT, '-C', str(root), 'cat-file', '-e', f'{sha}^{{commit}}'],
        capture_output=True,
        check=False,
        timeout=GIT_TIMEOUT_S,
    )
    return done.returncode == 0


def worktree_diff(root: Path) -> str:
    """The working tree's unstaged diff -- what a hook must not change during a commit."""
    return git(root, 'diff', '--no-color', '--binary')


def _per_path(diff: str) -> dict[str, str]:
    """*diff* (``git diff`` output) split into each path's own section, keyed by its post-image path."""
    sections: dict[str, str] = {}
    for section in re.split(r'^(?=diff --git )', diff, flags=re.MULTILINE):
        if header := re.match(r'diff --git a/.+? b/(.+)$', section, flags=re.MULTILINE):
            sections[header.group(1)] = section
    return sections


def rewritten_paths(before: str, after: str) -> tuple[str, ...]:
    """The paths whose working-tree diff differs between *before* and *after* (two :func:`worktree_diff`)."""
    old, new = _per_path(before), _per_path(after)
    return tuple(sorted(path for path in old.keys() | new.keys() if old.get(path) != new.get(path)))
