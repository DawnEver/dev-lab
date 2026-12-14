"""The FORGE a break-glass server reaches (:mod:`dev_lab.ops.breakglass`): its calls, their client, and the token.

:class:`Forge` is the narrow surface the server makes on one repository as the break-glass identity;
:class:`ClientForge` serves it over the family's forge client of the repo URL's backend (Gitea or GitHub), and
:func:`credential` is the token that client presents.

A git call the forge refuses carries its EVIDENCE (PROPOSED 2026-12-12: a refused push said only "failed to push
some refs", and the gap was filled by a guess): git's whole stderr -- the forge's own ``remote:`` lines -- flattened
to one line, then :func:`token_evidence`: the login the presented token is, whether the forge holds it disabled,
whether ``[ops.forge.accounts]`` declares it for break-glass, and the door that follows. Never the token.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Final, Protocol

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev.branchsetmigrate import merge_branchset
from dev_lab.dev.failprint import Fingerprints
from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgeapp import installation
from dev_lab.dev.forgecred import authorization
from dev_lab.dev.forgelandverdict import Resolved, sources
from dev_lab.dev.forgemergecall import delete_merged_head, merge
from dev_lab.dev.forgepause import Pause, paused
from dev_lab.dev.forgepulls import comment_list, open_pr_on, pr_list
from dev_lab.dev.forgestatus import CommitStatus, fingerprints_at, status_list
from dev_lab.dev.forgework import Client, Transport, forge_transport
from dev_lab.dev.harness import child_env
from dev_lab.dev.irstamp import declares_stamp
from dev_lab.dev.landingfolds import clean_after_landing
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.reviewgate import file_at, manifest_at
from dev_lab.dev.stampedland import Conflict, land, land_pull
from dev_lab.ops.config import Breakglass
from dev_lab.ops.forgewho import identity
from dev_lab.ops.served import app_of_forge
from dev_lab.ops.wavesweep import Pull

__all__ = [
    'ClientForge',
    'Evidence',
    'Forge',
    'NotAncestor',
    'NotFastForward',
    'clean_folds_at',
    'contains',
    'credential',
    'fast_forward',
    'merge_at',
    'token_evidence',
]

_GIT: Final = shutil.which('git') or 'git'


class NotFastForward(ValueError):
    """The trunk may not move to the sha: it is off the integration branch, or the move is not a fast-forward."""


class NotAncestor(ValueError):
    """The sha a ``merge --at`` names is not an ancestor of (nor equal to) the PR's head: it is not the PR's to land."""


#: What a refused git call says of the identity it presented (:func:`token_evidence`); ``''`` when unknown.
type Evidence = Callable[[], str]


def _none() -> str:
    return ''


def _refused(what: str, done: subprocess.CompletedProcess[str], evidence: Evidence) -> str:
    """*what* failed: git's whole stderr (the forge's ``remote:`` lines) on one line, then *evidence*."""
    said = ' / '.join(line.strip() for line in done.stderr.splitlines() if line.strip()) or f'exit {done.returncode}'
    told = evidence()
    return f'{what}: git said: {said}' + (f'; {told}' if told else '')


#: The door when the presented token is not the right live account: put the declared login's token in its place.
_REPLACE: Final = (
    'door: re-place the break-glass token with one of the declared login: forge token mint --login '
    '{login} --name NAME --scope SCOPES --into-role breakglass --rotate (consented), then retry'
)
#: The door when the login is right: the forge's protection refused it, as ``[tool.dev_lab.protection]`` renders.
_PROTECTION: Final = (
    'door: the refusal is the branch protection the forge holds: compare it with '
    '`forge protect check` and apply the declared one ([tool.dev_lab.protection], per username) '
    'with `forge protect apply`'
)


def token_evidence(
    url: str, token: str, *, declared: tuple[str, ...] | None, transport: Transport = forge_transport
) -> str:
    """Who *token* is on *url*'s Gitea, judged against the *declared* break-glass logins, and the door; never it.

    *declared* is ``None`` on a host without ``[ops.forge.accounts]``: the login is said, not judged.
    """
    host = forge_of_url(url).host
    named = ' or '.join(declared or ()) or 'LOGIN'
    try:
        who = identity(host, token, transport=transport)
    except OSError as unreached:
        return f'who the token is could not be read ({unreached}); door: forge token whoami --role breakglass'
    if who.refused:
        return (f'the presented break-glass token is REFUSED by the forge ({who.refused}): its account is disabled '
                f'or deleted, or the token revoked; {_REPLACE.format(login=named)}')  # fmt: skip
    said = f'the presented token authenticates as {who.login}'
    if who.disabled:
        return f'{said}, which the forge holds DISABLED; {_REPLACE.format(login=named)}'
    if declared is not None and who.login not in declared:
        return f'{said}, NOT a declared break-glass login ({named}); {_REPLACE.format(login=named)}'
    judged = 'enabled and declared for break-glass' if declared is not None else 'enabled (no declaration here)'
    return f'{said}, {judged}; {_PROTECTION}'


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


def contains(url: str, header: str, branch: str, sha: str, *, evidence: Evidence = _none) -> tuple[str, bool]:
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
            raise OSError(_refused(f'fetching {branch} failed', got, evidence))
        tip = _git(where, env, 'rev-parse', 'refs/b').stdout.strip()
        return tip, _git(where, env, 'merge-base', '--is-ancestor', sha, 'refs/b').returncode == 0


def fast_forward(url: str, header: str, trunk: str, integration: str, sha: str, *, evidence: Evidence = _none) -> str:
    """Move *url*'s *trunk* to *sha* by a NON-FORCED push; returns the trunk's sha before the move.

    *sha* must be on *integration* and contain the trunk (TRUNK-MOVES-BY-FAST-FORWARD), else :class:`NotFastForward`
    and nothing is pushed. *header* (``Authorization: ...``, may be ``''``) reaches git through the environment,
    never argv, so no process listing shows the token. A blobless fetch into a throwaway directory: nothing is kept.
    A refused fetch or push is an ``OSError`` carrying git's whole stderr and *evidence* (:func:`_refused`).
    """
    env = _env(header)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}breakglass-promote-') as held:
        where = Path(held)
        _git(where, env, 'init', '-q', '--bare')
        wanted = (f'+refs/heads/{integration}:refs/i', f'+refs/heads/{trunk}:refs/t')
        if (got := _git(where, env, 'fetch', '-q', '--filter=blob:none', url, *wanted)).returncode != 0:
            raise OSError(_refused(f'fetching {integration} and {trunk} failed', got, evidence))
        old = _git(where, env, 'rev-parse', 'refs/t').stdout.strip()
        if _git(where, env, 'merge-base', '--is-ancestor', sha, 'refs/i').returncode != 0:
            msg = f'{sha[:12]} is not a commit of {integration}'
            raise NotFastForward(msg)
        if _git(where, env, 'merge-base', '--is-ancestor', old, sha).returncode != 0:
            msg = f'{trunk} ({old[:12]}) is not an ancestor of {sha[:12]}: it cannot fast-forward'
            raise NotFastForward(msg)
        if (pushed := _git(where, env, 'push', '-q', url, f'{sha}:refs/heads/{trunk}')).returncode != 0:
            raise OSError(_refused(f'{trunk} did not take {sha[:12]}', pushed, evidence))
        return old


def merge_at(
    url: str, header: str, pr: int, *, sha: str, integration: str, message: str, evidence: Evidence = _none
) -> str:
    """Push to *url*'s *integration* a merge commit of *sha* saying *message*, NON-FORCED; returns the new tip.

    The merge is :func:`dev_lab.dev.stampedland.land`'s: its IR version stamped (D220), rebuilt on a moved tip.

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
            raise OSError(_refused(f'fetching {integration} and #{pr} head failed', got, evidence))
        head = _git(where, env, 'rev-parse', 'refs/h').stdout.strip()
        if _git(where, env, 'merge-base', '--is-ancestor', sha, 'refs/h').returncode != 0:
            msg = (f'{sha[:12]} is not an ancestor of #{pr} head {head[:12]}: --at lands only a commit '
                   f'the PR holds. Door: name a commit of its branch (git log {head[:12]}), or push the '
                   'reviewed one to it')  # fmt: skip
            raise NotAncestor(msg)
        try:  # D220: the merge is built and its IR version stamped here; a moved tip is rebuilt, never carried
            landed = land(where, env, integration, sha, message, identity=_IDENTITY)
        except Conflict as off:
            msg = f'{sha[:12]} conflicts with {integration} at {off.tip[:12]} on {off.paths}: sync it, then rerun'
            raise OSError(msg) from off
        except OSError as refused:
            told = evidence()
            raise OSError(f'{refused}; {told}' if told else str(refused)) from refused
        return landed.commit if landed else ''


def clean_folds_at(
    url: str, header: str, client: Client, number: int, *, landed_as: str, policy: Policy,
    ephemeral: Callable[[str], bool], evidence: Evidence = _none,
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
            return f'folds NOT cleaned -- {_refused(f"fetching {url} failed", got, evidence)}; the serve sweep retries'

        def push(root: Path, branch: str, sha: str) -> str:
            lease = f'--force-with-lease=refs/heads/{branch}:{sha}'
            done = _git(root, env, 'push', '-q', lease, url, '--delete', f'refs/heads/{branch}')
            return '' if done.returncode == 0 else _refused(f'deleting {branch}', done, evidence)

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

    def review(self, number: int) -> Resolved:
        """PR *number*'s verdicts read as ``forge land`` reads them (:func:`dev_lab.dev.forgelandverdict.sources`)."""
        ...

    #: The failure fingerprints of a ref (a sha, or a branch's tip), read from its run records.
    fingerprints: Callable[[str], Fingerprints]

    def labels(self, number: int) -> tuple[str, ...]:
        """The labels PR *number* carries now."""
        ...

    def comment(self, number: int, body: str) -> None:
        """Comment on PR *number*."""
        ...

    def comments(self, number: int) -> Sequence[str]:
        """The body of every comment on PR *number*, oldest first."""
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

    def relock_pull(self) -> tuple[int, str] | None:
        """The open relock PR's number and head sha, else ``None``."""
        ...

    def contains(self, branch: str, sha: str) -> tuple[str, bool]:
        """``(tip, held)``: *branch* re-read now, and whether it holds *sha*; raises ``OSError`` when unread."""
        ...

    def clean_folds(self, number: int, *, landed_as: str, policy: Policy) -> str:
        """Close and delete what landed PR *number* folds (:func:`clean_folds_at`); the line said. Never raises."""
        ...


class ClientForge:
    """:class:`Forge` over the family's forge client of *url*'s backend, presenting *token*.

    *evidence* is what a refused git call says of that token (:func:`token_evidence` on a token forge).
    """

    def __init__(
        self, url: str, token: str, *, transport: Transport = forge_transport, evidence: Evidence = _none
    ) -> None:
        """Reach *url*'s repository through *transport* (the network by default)."""
        self._client = Client(forge_of_url(url), token, transport=transport)
        self._url, self._token, self._evidence = url, token, evidence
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

    def comments(self, number: int) -> Sequence[str]:
        """The body of every comment on PR *number* (:func:`dev_lab.dev.forgepulls.comment_list`)."""
        return [one.body for one in comment_list(self._client, number)]

    def review(self, number: int) -> Resolved:
        """PR *number*'s verdicts: its thread and its head branch's closed PRs, resolved by head sha."""
        return sources(self._client, self._client.pr_view(number))

    def fast_forward(self, trunk: str, integration: str, sha: str) -> str:
        """Push *trunk* to *sha* as the break-glass identity (:func:`fast_forward`); returns the trunk before."""
        return fast_forward(self._url, self._header, trunk, integration, sha, evidence=self._evidence)

    def merge_at(self, number: int, *, sha: str, integration: str, message: str) -> str:
        """A merge of *sha* pushed as the break-glass identity (:func:`merge_at`); the PR stays open."""
        return merge_at(self._url, self._header, number, sha=sha, integration=integration, message=message,
                        evidence=self._evidence)  # fmt: skip

    def file_at(self, path: str, ref: str) -> str:
        """The text of *path* at *ref*, as the forge holds it (:func:`dev_lab.dev.reviewgate.file_at`)."""
        return file_at(self._client, path, ref)

    def relock_pull(self) -> tuple[int, str] | None:
        """The open relock PR's number and head sha (:func:`dev_lab.dev.forgepulls.open_pr_on`), else ``None``."""
        pull = open_pr_on(self._client, RELOCK_BRANCH)
        return None if pull is None else (pull.number, pull.head_sha)

    @property
    def _header(self) -> str:
        return f'Authorization: {authorization("x-access-token", self._token, "")}'

    def contains(self, branch: str, sha: str) -> tuple[str, bool]:
        """Whether *branch* holds *sha*, re-read as the break-glass identity (:func:`contains`)."""
        return contains(self._url, self._header, branch, sha, evidence=self._evidence)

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
            ephemeral=declared.is_ephemeral, evidence=self._evidence,
        )  # fmt: skip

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
        manifest = manifest_at(self._client, found.base)
        declared = merge_branchset(
            manifest, f'pyproject.toml at {found.base}',
            lambda: manifest_at(self._client, head), f'pyproject.toml at {head}',
        )  # fmt: skip
        ephemeral = declared.is_ephemeral(found.head)
        stamped = declares_stamp(manifest) and land_pull(self._client, self._url, self._header, number, head=head,
                                                         base=found.base, message=message)  # fmt: skip
        if stamped:  # D220: a due IR version stamp is written by the landing, never by the forge's merge API
            deleted = delete_merged_head(self._client, number, head=head) if ephemeral else ''
            return '; '.join(filter(None, (stamped, deleted)))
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


def client_forge(
    role: Breakglass, url: str, *, secret: Callable[[str], str], declared: tuple[str, ...] | None
) -> ClientForge:
    """The :class:`ClientForge` break-glass serves *url* with, presenting its :func:`credential`.

    On a token forge its refused git calls carry :func:`token_evidence`, judged against the *declared* logins.
    """
    token = credential(role, url, secret=secret)
    if app_of_forge(role.apps, url) is not None:  # an App's installation token: GitHub's, not a Gitea login
        return ClientForge(url, token)
    return ClientForge(url, token, evidence=partial(token_evidence, url, token, declared=declared))
