"""THE STAMPED LANDING: a merge commit built by git plumbing, its IR version stamped, pushed NON-FORCED (D220, D221).

A forge's merge API writes a tree the door cannot touch, so a landing whose IR version is due a step
(:func:`dev_lab.dev.irstamp.stamp`) is built here instead: in a blobless throwaway clone of the repository, the
integration tip and the landed commit merge by ``git merge-tree --write-tree``, the version file is written into
that tree (:func:`~dev_lab.dev.irstamp.stamped_tree`), ``git commit-tree`` makes the merge commit with the
``IR-Schema-Version`` trailer, and it is pushed to the integration branch WITHOUT force. Both landing doors use it:
break-glass's ``--at`` landing always (:func:`dev_lab.ops.breakglassforge.merge_at`), and a whole-head landing --
the merge decision's (:func:`dev_lab.dev.forgemergeready.land`, the one landing the integration tick uses too) and
break-glass's -- when a stamp is due (:func:`land_pull`; with none due the forge's merge API lands it as before).

A MOVED TRUNK IS RECOMPUTED, NEVER CARRIED: a rejected push re-reads the integration tip; when it moved, the merge
and its stamp are rebuilt from the new tip (at most :data:`ATTEMPTS` times). A push refused with the tip unmoved is
the forge's refusal, said with git's own lines (an ``OSError``), never retried. After a whole-head landing the PR is
recorded merged: Gitea is told it was merged by this commit (``Do: manually-merged``); GitHub marks a PR merged
itself once its head is in the base.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import sessionprs
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepr import pr_close
from dev_lab.dev.forgework import GITHUB
from dev_lab.dev.harness import child_env
from dev_lab.dev.irstamp import Stamp, declared_major, stamp, stamped_message, stamped_tree

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_lab.dev.forgework import Client

__all__ = ['ATTEMPTS', 'IDENTITY', 'Conflict', 'Landed', 'build', 'git_env', 'land', 'land_pull']

#: How many times a landing rebuilds on a moved integration tip before it says so.
ATTEMPTS: Final = 3
_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 600.0
#: The committer of a landing's merge commit (``git -c`` pairs); break-glass passes its own.
IDENTITY: Final = ('-c', 'user.name=landing', '-c', 'user.email=landing@localhost')


class Conflict(OSError):
    """The landed commit conflicts with the integration tip; *paths* are the conflicted files."""

    def __init__(self, tip: str, sha: str, paths: str) -> None:
        """Name the conflict of *sha* with *tip* on *paths*."""
        super().__init__(f'{sha[:12]} conflicts with the integration tip {tip[:12]} on {paths}: sync it, then rerun')
        self.tip, self.sha, self.paths = tip, sha, paths


@dataclass(frozen=True)
class Landed:
    """A pushed merge commit and the stamp it carries (``None``: none was due)."""

    commit: str
    stamp: Stamp | None


def git_env(header: str) -> dict[str, str]:
    """Git's environment for a forge clone: no prompt, *header* (``Authorization: ...``) through config, never argv."""
    env = child_env({'GIT_TERMINAL_PROMPT': '0'})
    if header:
        env |= {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.extraHeader', 'GIT_CONFIG_VALUE_0': header}
    return env


def _git(cwd: Path, env: Mapping[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run([_GIT, '-C', str(cwd), *args], capture_output=True, text=True, encoding='utf-8',
                     errors='replace', check=False, timeout=_GIT_TIMEOUT_S, env=dict(env))  # fmt: skip


def _said(done: subprocess.CompletedProcess[str]) -> str:
    return ' / '.join(line.strip() for line in done.stderr.splitlines() if line.strip()) or f'exit {done.returncode}'


def _tip(where: Path, env: Mapping[str, str], integration: str) -> str:
    got = _git(where, env, 'fetch', '-q', '--filter=blob:none', 'origin', f'+refs/heads/{integration}:refs/i')
    if got.returncode != 0:
        msg = f'fetching {integration} failed: git said: {_said(got)}'
        raise OSError(msg)
    return _git(where, env, 'rev-parse', 'refs/i').stdout.strip()


def build(where: Path, env: Mapping[str, str], tip: str, sha: str, message: str, *,
          identity: tuple[str, ...] = IDENTITY) -> Landed:  # fmt: skip
    """The merge commit of *sha* onto *tip* in *where*, its stamp written when due; raises :class:`Conflict`."""
    tree = _git(where, env, 'merge-tree', '--write-tree', '--name-only', tip, sha)
    if tree.returncode != 0:
        paths = ', '.join(tree.stdout.split('\n\n')[0].splitlines()[1:]) or tree.stderr.strip()[-300:]
        raise Conflict(tip, sha, paths)
    merged = tree.stdout.splitlines()[0]
    found = stamp(where, tip, merged, major=declared_major(where, tip, sha, env), env=env)
    if found is not None:
        merged = stamped_tree(where, merged, found, env)
    made = _git(where, env, *identity, 'commit-tree', merged, '-p', tip, '-p', sha, '-m',
                stamped_message(message, found))  # fmt: skip
    if made.returncode != 0:
        msg = f'the merge commit of {sha[:12]} could not be written: {made.stderr.strip()[-300:]}'
        raise OSError(msg)
    return Landed(made.stdout.strip(), found)


def land(where: Path, env: Mapping[str, str], integration: str, sha: str, message: str, *,
         due: Callable[[Landed], bool] = lambda _landed: True,
         identity: tuple[str, ...] = IDENTITY) -> Landed | None:  # fmt: skip
    """Push the stamped merge of *sha* to *integration* from the clone *where* (remote ``origin``), NON-FORCED.

    *due* decides from the built merge whether this door pushes it at all (``None``: it does not). A rejected push
    with the tip moved rebuilds from the new tip, at most :data:`ATTEMPTS` times; with the tip unmoved it is the
    forge's refusal, an ``OSError`` carrying git's lines.
    """
    tip = _tip(where, env, integration)
    for _ in range(ATTEMPTS):
        landed = build(where, env, tip, sha, message, identity=identity)
        if not due(landed):
            return None
        pushed = _git(where, env, 'push', '-q', 'origin', f'{landed.commit}:refs/heads/{integration}')
        if pushed.returncode == 0:
            return landed
        moved = _tip(where, env, integration)
        if moved == tip:
            msg = f'{integration} did not take the merge of {sha[:12]}: git said: {_said(pushed)}'
            raise OSError(msg)
        tip = moved  # D220: the stamp is recomputed from the new tip, never carried
    msg = (f'{integration} moved under each of {ATTEMPTS} landings of {sha[:12]} (each rebuilt and restamped): '
           'land it again once the queue is quiet')  # fmt: skip
    raise OSError(msg)


def land_pull(client: Client, url: str, header: str, number: int, *, head: str, base: str, message: str) -> str:
    """Land PR *number* at *head* on *base* by a stamped merge when a stamp is due; ``''`` when none is.

    ``''`` leaves the landing to the forge's merge API (nothing was pushed). Otherwise the merge is pushed
    (:func:`land`), the PR recorded merged and its session records ended; the line said names the merge and stamp.
    """
    env = git_env(header)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}landing-') as held:
        where = Path(held)
        _git(where, env, 'init', '-q', '--bare')
        _git(where, env, 'remote', 'add', 'origin', url)
        got = _git(where, env, 'fetch', '-q', '--filter=blob:none', 'origin', f'+refs/pull/{number}/head:refs/h')
        if got.returncode != 0 or _git(where, env, 'rev-parse', 'refs/h').stdout.strip() != head:
            msg = f'#{number} head is not {head[:12]} on the forge (or could not be fetched): judge it again'
            raise OSError(msg)
        landed = land(where, env, base, head, message, due=lambda built: built.stamp is not None)
    if landed is None or landed.stamp is None:
        return ''
    if client.backend is not GITHUB:  # GitHub marks it merged itself once the head is in the base
        _record_merged(client, number, landed.commit, base)
    sessionprs.ended(client.forge, number)
    return f'landed as {landed.commit[:12]} with {landed.stamp.trailer}'


def _record_merged(client: Client, number: int, commit: str, base: str) -> None:
    """Have the forge show PR *number* merged by *commit*; where it allows no such mark, close it naming *commit*.

    The merge is pushed: *base* holds it, whatever the page says. A repository that does not allow the mark answered
    400, and a landed batch stood open and was said "NOT merged" (2027-01-02).
    """
    try:
        client.call('POST', f'{client.repo}/pulls/{number}/merge', {'Do': 'manually-merged', 'MergeCommitID': commit})
    except ForgeCallFailed as refused:
        if client.pr_view(number).state == 'open':
            pr_close(client, number, f'landed on {base} as {commit}; the forge did not mark it merged: {refused}')


# ORIGINAL: 2026-12-13, D220/D221: the landing that writes the derived IR version into its merge commit
__provenance__ = ('original',)
