"""The FORGE a break-glass server reaches (:mod:`dev_lab.ops.breakglass`): its calls, their client, and the token.

:class:`Forge` is the narrow surface the server makes on one repository as the break-glass identity;
:class:`ClientForge` serves it over the family's forge client of the repo URL's backend (Gitea or GitHub), and
:func:`credential` is the token that client presents.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Final, Protocol

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import breakglassfrozen
from dev_lab.dev.branchsetmigrate import merge_branchset
from dev_lab.dev.failprint import Fingerprints
from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgeapp import installation
from dev_lab.dev.forgecred import authorization
from dev_lab.dev.forgelabels import labeled_issues
from dev_lab.dev.forgemergecall import merge
from dev_lab.dev.forgepause import Pause, paused
from dev_lab.dev.forgepulls import comment_list, pr_list
from dev_lab.dev.forgestamp import seat_of
from dev_lab.dev.forgestatus import CommitStatus, fingerprints_at, status_list
from dev_lab.dev.forgework import Client, Transport, forge_transport
from dev_lab.dev.harness import child_env
from dev_lab.dev.landingfolds import clean_after_landing
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.reviewgate import file_at, manifest_at
from dev_lab.ops.config import Breakglass
from dev_lab.ops.served import app_of_forge
from dev_lab.ops.wavesweep import Pull

__all__ = [
    'ClientForge',
    'Forge',
    'NotAncestor',
    'NotFastForward',
    'clean_folds_at',
    'contains',
    'credential',
    'fast_forward',
    'merge_at',
    'tree_walls',
]

_GIT: Final = shutil.which('git') or 'git'


class NotFastForward(ValueError):
    """The trunk may not move to the sha: it is off the integration branch, or the move is not a fast-forward."""


class NotAncestor(ValueError):
    """The sha a ``merge --at`` names is not an ancestor of (nor equal to) the PR's head: it is not the PR's to land."""


#: The committer of a ``merge --at`` merge commit.
_IDENTITY: Final = ('-c', 'user.name=break-glass', '-c', 'user.email=break-glass@localhost')


def _git(cwd: Path, env: Mapping[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run([_GIT, '-C', str(cwd), *args], capture_output=True, text=True, encoding='utf-8', check=False,
                     timeout=600, env=dict(env))  # fmt: skip


def _env(header: str) -> dict[str, str]:
    """The git environment: no prompt, and *header* (``Authorization: ...``) through config, never argv."""
    env = child_env({'GIT_TERMINAL_PROMPT': '0'})
    if header:
        env |= {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.extraHeader', 'GIT_CONFIG_VALUE_0': header}
    return env


def contains(url: str, header: str, branch: str, sha: str) -> tuple[str, bool]:
    """``(tip, held)``: *url*'s *branch* RE-READ now, and whether ``merge-base --is-ancestor <sha> <tip>`` holds.

    A commits-only fetch (``--filter=tree:0``: ancestry needs no tree) into a throwaway directory, nothing kept; a
    *sha* the fetched history lacks is not held, never fetched lazily. Raises ``OSError`` when the branch cannot be
    fetched.
    """
    env = _env(header) | {'GIT_NO_LAZY_FETCH': '1'}
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}breakglass-landed-') as held:
        where = Path(held)
        _git(where, env, 'init', '-q', '--bare')
        got = _git(where, env, 'fetch', '-q', '--filter=tree:0', url, f'+refs/heads/{branch}:refs/b')
        if got.returncode != 0:
            msg = f'fetching {branch} failed: {got.stderr.strip()[-300:]}'
            raise OSError(msg)
        tip = _git(where, env, 'rev-parse', 'refs/b').stdout.strip()
        return tip, _git(where, env, 'merge-base', '--is-ancestor', sha, 'refs/b').returncode == 0


def fast_forward(url: str, header: str, trunk: str, integration: str, sha: str) -> str:
    """Move *url*'s *trunk* to *sha* by a NON-FORCED push; returns the trunk's sha before the move.

    *sha* must be on *integration* and contain the trunk (TRUNK-MOVES-BY-FAST-FORWARD), else :class:`NotFastForward`
    and nothing is pushed. *header* (``Authorization: ...``, may be ``''``) reaches git through the environment,
    never argv, so no process listing shows the token. A blobless fetch into a throwaway directory: nothing is kept.
    """
    env = _env(header)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}breakglass-promote-') as held:
        where = Path(held)
        _git(where, env, 'init', '-q', '--bare')
        wanted = (f'+refs/heads/{integration}:refs/i', f'+refs/heads/{trunk}:refs/t')
        if (got := _git(where, env, 'fetch', '-q', '--filter=blob:none', url, *wanted)).returncode != 0:
            msg = f'fetching {integration} and {trunk} failed: {got.stderr.strip()[-300:]}'
            raise OSError(msg)
        old = _git(where, env, 'rev-parse', 'refs/t').stdout.strip()
        if _git(where, env, 'merge-base', '--is-ancestor', sha, 'refs/i').returncode != 0:
            msg = f'{sha[:12]} is not a commit of {integration}'
            raise NotFastForward(msg)
        if _git(where, env, 'merge-base', '--is-ancestor', old, sha).returncode != 0:
            msg = f'{trunk} ({old[:12]}) is not an ancestor of {sha[:12]}: it cannot fast-forward'
            raise NotFastForward(msg)
        if (pushed := _git(where, env, 'push', '-q', url, f'{sha}:refs/heads/{trunk}')).returncode != 0:
            msg = f'{trunk} did not take {sha[:12]}: {pushed.stderr.strip()[-300:]}'
            raise OSError(msg)
        return old


def merge_at(url: str, header: str, pr: int, *, sha: str, integration: str, message: str) -> str:
    """Push to *url*'s *integration* a merge commit of *sha* saying *message*, NON-FORCED; returns the new tip.

    *sha* must be an ancestor of (or equal to) PR *pr*'s head (``refs/pull/<pr>/head``), else :class:`NotAncestor`
    naming its door, and nothing is pushed; a textual conflict with *integration* is an ``OSError`` naming its paths.
    The merge is git's own (``merge-tree --write-tree``) in a blobless throwaway clone; *header* reaches git through
    the environment, never argv.
    """
    env = _env(header)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}breakglass-at-') as held:
        where = Path(held)
        _git(where, env, 'init', '-q', '--bare')
        _git(where, env, 'remote', 'add', 'origin', url)
        wanted = (f'+refs/heads/{integration}:refs/i', f'+refs/pull/{pr}/head:refs/h')
        if (got := _git(where, env, 'fetch', '-q', '--filter=blob:none', 'origin', *wanted)).returncode != 0:
            msg = f'fetching {integration} and #{pr} head failed: {got.stderr.strip()[-300:]}'
            raise OSError(msg)
        head = _git(where, env, 'rev-parse', 'refs/h').stdout.strip()
        if _git(where, env, 'merge-base', '--is-ancestor', sha, 'refs/h').returncode != 0:
            msg = (f'{sha[:12]} is not an ancestor of #{pr} head {head[:12]}: --at lands only a commit '
                   f'the PR holds. Door: name a commit of its branch (git log {head[:12]}), or push the '
                   'reviewed one to it')  # fmt: skip
            raise NotAncestor(msg)
        tip = _git(where, env, 'rev-parse', 'refs/i').stdout.strip()
        tree = _git(where, env, 'merge-tree', '--write-tree', '--name-only', tip, sha)
        if tree.returncode != 0:
            paths = ', '.join(tree.stdout.split('\n\n')[0].splitlines()[1:]) or tree.stderr.strip()[-300:]
            msg = f'{sha[:12]} conflicts with {integration} at {tip[:12]} on {paths}: sync it, then rerun'
            raise OSError(msg)
        made = _git(where, env, *_IDENTITY, 'commit-tree', tree.stdout.splitlines()[0], '-p', tip, '-p', sha,
                    '-m', message)  # fmt: skip
        if made.returncode != 0:
            msg = f'the merge commit of {sha[:12]} could not be written: {made.stderr.strip()[-300:]}'
            raise OSError(msg)
        merged = made.stdout.strip()
        if (pushed := _git(where, env, 'push', '-q', url, f'{merged}:refs/heads/{integration}')).returncode != 0:
            msg = f'{integration} did not take the merge of {sha[:12]}: {pushed.stderr.strip()[-300:]}'
            raise OSError(msg)
        return merged


#: The label of the board issue (D410) whose comments carry ``LAND`` / ``CC`` / ``FIX`` lines beside each PR thread.
BOARD_LABEL: Final = 'board'


def tree_walls(url: str, header: str, pr: int, *, base: str, head: str) -> tuple[str, tuple[str, ...]]:
    """``(conflict, frozen)`` of PR *pr*'s *head* into *url*'s *base*: auto-land's CONFLICT and FROZEN gates.

    *conflict* is ``''`` when ``git merge-tree --write-tree`` of *head* into *base*'s tip is clean, else the paths;
    *frozen* is :func:`dev_lab.dev.breakglassfrozen.problems` (the frozen pre-commit's own predicate) at *head*.
    A throwaway clone with whole objects (frozen's own git reads carry no credential, so nothing may be fetched
    lazily); *header* reaches git through the environment, never argv. Run only once the comment gates pass, so a
    clone is made per landing candidate, not per PR per tick. Raises ``OSError`` when the refs cannot be fetched.
    """
    env = _env(header)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}autoland-tree-') as held:
        where = Path(held)
        _git(where, env, 'init', '-q')
        _git(where, env, 'remote', 'add', 'origin', url)
        wanted = (f'+refs/heads/{base}:refs/remotes/origin/{base}', f'+refs/pull/{pr}/head:refs/h')
        if (got := _git(where, env, 'fetch', '-q', 'origin', *wanted)).returncode != 0:
            msg = f'fetching {base} and #{pr} head failed: {got.stderr.strip()[-300:]}'
            raise OSError(msg)
        if (found := _git(where, env, 'rev-parse', 'refs/h').stdout.strip()) != head:
            return f'#{pr} head is {found[:12]}, not the judged {head[:12]}', ()
        tree = _git(where, env, 'merge-tree', '--write-tree', '--name-only', f'refs/remotes/origin/{base}', head)
        conflict = ''
        if tree.returncode != 0:
            paths = ', '.join(tree.stdout.split('\n\n')[0].splitlines()[1:]) or tree.stderr.strip()[-300:]
            conflict = f'{head[:12]} conflicts with {base} on {paths}: sync it'
        manifest = _git(where, env, 'show', f'{head}:pyproject.toml')
        if manifest.returncode == 0:  # frozen reads the declaration from the root it judges
            (where / 'pyproject.toml').write_text(manifest.stdout, encoding='utf-8')
        frozen = breakglassfrozen.problems(where, base, head, fetch=lambda _root: None)
        return conflict, tuple(frozen)


def clean_folds_at(
    url: str, header: str, client: Client, number: int, *, landed_as: str, policy: Policy,
    ephemeral: Callable[[str], bool],
) -> str:  # fmt: skip
    """PR *number*'s landing fold cleanup (:func:`dev_lab.dev.landingfolds.clean_after_landing`) on *url*; its line.

    Judged in a throwaway repository holding every branch of *url* as ``origin/<branch>`` (whole objects: the content
    judge reads blobs, and no lazy fetch runs without the header); each delete is a leased push as the break-glass
    identity. Never raises: a fetch that fails is the line.
    """
    env = _env(header)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}breakglass-folds-') as held:
        where = Path(held)
        _git(where, env, 'init', '-q')
        got = _git(where, env, 'fetch', '-q', '--no-tags', url, '+refs/heads/*:refs/remotes/origin/*')
        if got.returncode != 0:
            return f'folds NOT cleaned -- fetching {url} failed: {got.stderr.strip()[-300:]}; the serve sweep retries'

        def push(root: Path, branch: str, sha: str) -> str:
            lease = f'--force-with-lease=refs/heads/{branch}:{sha}'
            done = _git(root, env, 'push', '-q', lease, url, '--delete', f'refs/heads/{branch}')
            return '' if done.returncode == 0 else done.stderr.strip()[-300:]

        return clean_after_landing(
            where, client, number, policy=policy, landed_as=landed_as, ephemeral=ephemeral, session='break-glass',
            say=lambda _line: None, fetch=lambda _root: None, push=push,
        )  # fmt: skip


class Forge(Protocol):
    """The forge calls the role makes, on one repository, as the break-glass identity."""

    def declaration(self, ref: str) -> str:
        """The repository's ``pyproject.toml`` at *ref*; raises ``ValueError`` when it cannot be read."""
        ...

    def pull(self, number: int) -> tuple[str, str, str]:
        """``(state, base, head_sha)`` of PR *number*."""
        ...

    def statuses(self, head: str) -> Sequence[CommitStatus]:
        """The commit statuses *head* carries, newest first."""
        ...

    def open_pulls(self) -> Sequence[Pull]:
        """Every open PR (:mod:`dev_lab.ops.wavesweep` lands the green ones of an open wave)."""
        ...

    #: The failure fingerprints of a ref (a sha, or a branch's tip), read from its run records.
    fingerprints: Callable[[str], Fingerprints]

    def labels(self, number: int) -> tuple[str, ...]:
        """The labels PR *number* carries now."""
        ...

    def comment(self, number: int, body: str) -> None:
        """Comment on PR *number*."""
        ...

    def merge(self, number: int, *, head: str, message: str) -> str:
        """Merge PR *number* at *head* with a merge commit saying *message*; the head-delete line, else ``''``."""
        ...

    def fast_forward(self, trunk: str, integration: str, sha: str) -> str:
        """Push *trunk* to *sha*, non-forced; raises :class:`NotFastForward`; returns the trunk before."""
        ...

    def merge_at(self, number: int, *, sha: str, integration: str, message: str) -> str:
        """Push a merge of *sha*, an ancestor of PR *number*'s head, to *integration*; raises :class:`NotAncestor`."""
        ...

    def paused(self) -> Pause | None:
        """The repository's standing landing pause (:func:`dev_lab.dev.forgepause.paused`), else ``None``."""
        ...

    def file_at(self, path: str, ref: str) -> str:
        """The text of *path* at *ref*; raises ``ValueError`` when it cannot be read."""
        ...

    def workflow_runs(self, workflow: str) -> Sequence[float]:
        """When each listed run of *workflow* was created (epoch seconds), newest first."""
        ...

    def dispatch(self, workflow: str, ref: str) -> None:
        """Start *workflow* on *ref* (``workflow_dispatch``)."""
        ...

    def contains(self, branch: str, sha: str) -> tuple[str, bool]:
        """``(tip, held)``: *branch* re-read now, and whether it holds *sha*; raises ``OSError`` when unread."""
        ...

    def clean_folds(self, number: int, *, landed_as: str, policy: Policy) -> str:
        """Close and delete what landed PR *number* folds (:func:`clean_folds_at`); the line said. Never raises."""
        ...

    def author(self, number: int) -> tuple[str, str]:
        """``(seat, login)`` of PR *number*: its body stamp's seat (``''``: none) and its forge author (auto-land)."""
        ...

    def changed_paths(self, number: int) -> tuple[str, ...]:
        """Every path PR *number* changes against its base (auto-land's compile gate)."""
        ...

    def board_comments(self, number: int) -> Sequence[tuple[int, str, str]]:
        """``(id, login, body)`` of PR *number*'s thread and every open board issue's comments (auto-land)."""
        ...

    def tree_walls(self, number: int, base: str, head: str) -> tuple[str, tuple[str, ...]]:
        """``(conflict, frozen)`` of *head* into *base* (:func:`tree_walls`)."""
        ...


class ClientForge:
    """:class:`Forge` over the family's forge client of *url*'s backend, presenting *token*."""

    def __init__(self, url: str, token: str, *, transport: Transport = forge_transport) -> None:
        """Reach *url*'s repository through *transport* (the network by default)."""
        self._client = Client(forge_of_url(url), token, transport=transport)
        self._url, self._token = url, token
        self.fingerprints = partial(fingerprints_at, self._client)  # :func:`~dev_lab.dev.forgestatus.fingerprints_at`

    def declaration(self, ref: str) -> str:
        """The ``pyproject.toml`` at *ref*, as the forge holds it (:func:`dev_lab.dev.reviewgate.manifest_at`)."""
        return manifest_at(self._client, ref)

    def pull(self, number: int) -> tuple[str, str, str]:
        """``(state, base, head_sha)`` of PR *number*."""
        found = self._client.pr_view(number)
        return found.state, found.base, found.head_sha

    def statuses(self, head: str) -> Sequence[CommitStatus]:
        """The commit statuses *head* carries (:func:`dev_lab.dev.forgestatus.status_list`)."""
        return status_list(self._client, head)

    def open_pulls(self) -> Sequence[Pull]:
        """Every open PR (:func:`dev_lab.dev.forgepulls.pr_list`)."""
        return [Pull(one.number, one.base, one.head_sha, one.draft) for one in pr_list(self._client)]

    def paused(self) -> Pause | None:
        """The repository's standing landing pause (:func:`dev_lab.dev.forgepause.paused`), else ``None``."""
        return paused(self._client)

    def labels(self, number: int) -> tuple[str, ...]:
        """The labels PR *number* carries, read fresh (both backends' pull JSON lists them by name)."""
        return self._client.pr_view(number).labels

    def comment(self, number: int, body: str) -> None:
        """Comment on PR *number*."""
        self._client.issue_comment(number, body)

    def fast_forward(self, trunk: str, integration: str, sha: str) -> str:
        """Push *trunk* to *sha* as the break-glass identity (:func:`fast_forward`); returns the trunk before."""
        return fast_forward(self._url, self._header, trunk, integration, sha)

    def merge_at(self, number: int, *, sha: str, integration: str, message: str) -> str:
        """A merge of *sha* pushed as the break-glass identity (:func:`merge_at`); the PR stays open."""
        return merge_at(self._url, self._header, number, sha=sha, integration=integration, message=message)

    def file_at(self, path: str, ref: str) -> str:
        """The text of *path* at *ref*, as the forge holds it (:func:`dev_lab.dev.reviewgate.file_at`)."""
        return file_at(self._client, path, ref)

    def workflow_runs(self, workflow: str) -> Sequence[float]:
        """When the newest runs of *workflow* were created (epoch seconds), newest first (GitHub Actions)."""
        answer: Any = self._client.call('GET', f'{self._client.repo}/actions/workflows/{workflow}/runs?per_page=5')
        runs = answer.get('workflow_runs', []) if isinstance(answer, dict) else []
        return [datetime.fromisoformat(one['created_at']).timestamp() for one in runs if one.get('created_at')]

    def dispatch(self, workflow: str, ref: str) -> None:
        """Start *workflow* on *ref* by ``workflow_dispatch`` (the App needs ``actions: write``)."""
        self._client.call('POST', f'{self._client.repo}/actions/workflows/{workflow}/dispatches', {'ref': ref})

    @property
    def _header(self) -> str:
        return f'Authorization: {authorization("x-access-token", self._token, "")}'

    def contains(self, branch: str, sha: str) -> tuple[str, bool]:
        """Whether *branch* holds *sha*, re-read as the break-glass identity (:func:`contains`)."""
        return contains(self._url, self._header, branch, sha)

    def clean_folds(self, number: int, *, landed_as: str, policy: Policy) -> str:
        """What landed PR *number* folds, closed and deleted (:func:`clean_folds_at`) under the merge's branch set."""
        try:
            found = self._client.pr_view(number)
            declared = merge_branchset(
                manifest_at(self._client, found.base), f'pyproject.toml at {found.base}',
                lambda: manifest_at(self._client, found.head_sha), f'pyproject.toml at {found.head_sha}',
            )  # fmt: skip
        except (OSError, ValueError) as unread:
            return f'folds NOT cleaned -- the branch set was not read: {unread}; the serve sweep retries'
        return clean_folds_at(
            self._url, self._header, self._client, number, landed_as=landed_as, policy=policy,
            ephemeral=declared.is_ephemeral,
        )  # fmt: skip

    def author(self, number: int) -> tuple[str, str]:
        """The seat of the ``[machine · agent · branch]`` stamp opening PR *number*'s body, and its forge author."""
        found = self._client.pr_view(number)
        return seat_of(found.body), found.author

    def changed_paths(self, number: int) -> tuple[str, ...]:
        """The ``b/`` path of every ``diff --git`` header of PR *number*'s diff."""
        heads = (line for line in self._client.pull_diff(number).splitlines() if line.startswith('diff --git '))
        return tuple(dict.fromkeys(line.rsplit(' b/', 1)[-1] for line in heads))

    def board_comments(self, number: int) -> Sequence[tuple[int, str, str]]:
        """PR *number*'s thread, then each open issue labeled :data:`BOARD_LABEL`, as ``(id, forge login, body)``."""
        threads = dict.fromkeys((number, *labeled_issues(self._client, BOARD_LABEL)))
        return [(one.id, one.author, one.body) for thread in threads for one in comment_list(self._client, thread)]

    def tree_walls(self, number: int, base: str, head: str) -> tuple[str, tuple[str, ...]]:
        """``(conflict, frozen)`` of *head* into *base*, read as the break-glass identity (:func:`tree_walls`)."""
        return tree_walls(self._url, self._header, number, base=base, head=head)

    def merge(self, number: int, *, head: str, message: str) -> str:
        """Merge PR *number* at *head* (:func:`dev_lab.dev.forgemergecall.merge`, either backend); the delete line.

        Its head branch is deleted exactly when the integration path would delete it (D18): when the branch set
        the repo declares AT THE PR'S BASE (:func:`dev_lab.dev.branchsetmigrate.merge_branchset`;
        the head's when the base declares a retired key, #1115) puts the
        head name in an ephemeral namespace. A long-lived branch (the trunk, a declared session) is never deleted,
        and an ephemeral one only losslessly (:func:`~dev_lab.dev.forgemergecall.delete_merged_head`).
        The forge refuses a *head* that moved, so a moved head is neither merged nor deleted. The merge is FORCED:
        a wave waives the tests, so the branch's unmet required checks are overridden, which Gitea does only when
        asked (:func:`~dev_lab.dev.forgemergecall.merge`).
        """
        found = self._client.pr_view(number)
        declared = merge_branchset(
            manifest_at(self._client, found.base), f'pyproject.toml at {found.base}',
            lambda: manifest_at(self._client, head), f'pyproject.toml at {head}',
        )  # fmt: skip
        ephemeral = declared.is_ephemeral(found.head)
        return merge(self._client, number, head=head, message=message, delete_branch=ephemeral, force=True)


def _installation_token(url: str, app_id: int, key_file: Path) -> str:
    return installation(forge_of_url(url), app_id, key_file)[1]


def credential(
    role: Breakglass, url: str, *, secret: Callable[[str], str],
    mint: Callable[[str, int, Path], str] = _installation_token,
) -> str:  # fmt: skip
    """The token break-glass presents on *url*'s forge: *mint* its App's installation token, else *secret* its file.

    On a forge with an App (GitHub) the token is minted per wave by :func:`dev_lab.dev.forgeapp.installation`, the
    ONE minting code; a token forge (Gitea) reads its declared file.
    """
    if (app := app_of_forge(role.apps, url)) is not None:
        return mint(url, *app)
    return secret(role.token_file(url))
