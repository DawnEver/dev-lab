"""The FORGE a break-glass server reaches (:mod:`dev_lab.ops.breakglass`): its calls, their client, and the token.

:class:`Forge` is the narrow surface the server makes on one repository as the break-glass identity;
:class:`ClientForge` serves it over the family's forge client of the repo URL's backend (Gitea or GitHub), and
:func:`credential` is the token that client presents.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Final, Protocol, cast

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev._protect_steps import absent
from dev_lab.dev.branchsetmigrate import merge_branchset
from dev_lab.dev.failprint import Fingerprints
from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgeapp import installation
from dev_lab.dev.forgecred import authorization
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import add_label, ensure_labels
from dev_lab.dev.forgelandverdict import Resolved, sources
from dev_lab.dev.forgemergecall import merge
from dev_lab.dev.forgepause import Pause, paused
from dev_lab.dev.forgepulls import comment_list, pr_list
from dev_lab.dev.forgestatus import CommitStatus, fingerprints_at, status_list
from dev_lab.dev.forgework import GITHUB, Client, Transport, forge_transport
from dev_lab.dev.harness import child_env
from dev_lab.dev.landingfolds import clean_after_landing
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.relocktrigger import ClientExecutor, Run
from dev_lab.dev.reviewgate import file_at, manifest_at
from dev_lab.ops.config import Breakglass
from dev_lab.ops.served import app_of_forge
from dev_lab.ops.wavesweep import Pull

__all__ = [
    'ClientForge',
    'Forge',
    'MergeRules',
    'NotAncestor',
    'NotFastForward',
    'Posted',
    'clean_folds_at',
    'contains',
    'credential',
    'fast_forward',
    'merge_at',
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


def _map(value: object) -> Mapping[str, Any]:
    """*value* as a JSON object; anything else as an empty one."""
    return cast('Mapping[str, Any]', value) if isinstance(value, Mapping) else {}


def _list(value: object) -> list[object]:
    """*value* as a JSON array; anything else (Gitea's ``null``) as an empty one."""
    return list(cast('list[object]', value)) if isinstance(value, list) else []


def _rows(value: object) -> list[Mapping[str, Any]]:
    """*value* as a JSON array of objects."""
    return [_map(one) for one in _list(value)]


def _epoch(created: str) -> float:
    try:
        return datetime.fromisoformat(created).timestamp()
    except ValueError:
        return 0.0


@dataclass(frozen=True)
class Posted:
    """One comment of an issue as the board alarms take it: its body and when it was posted (epoch seconds)."""

    body: str
    at: float


@dataclass(frozen=True)
class MergeRules:
    """What a forge's rules ask of a normal merge into one branch: may this identity merge, which contexts it needs."""

    #: The identity's push (merge) permission; ``None`` when the forge did not say.
    can_merge: bool | None
    required: tuple[str, ...] = ()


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

    def comments(self, number: int) -> Sequence[str]:
        """The body of every comment on PR *number*, oldest first."""
        ...

    def merge(self, number: int, *, head: str, message: str, force: bool = True) -> str:
        """Merge PR *number* at *head* with a merge commit saying *message*; the head-delete line, else ``''``.

        *force* overrides the branch's unmet required checks (a wave); the LAND tick asks without it.
        """
        ...

    def review(self, number: int, boards: Sequence[int]) -> Resolved:
        """PR *number*'s verdicts read as ``forge land`` reads them (:func:`dev_lab.dev.forgelandverdict.sources`)."""
        ...

    def posts(self, number: int) -> Sequence[Posted]:
        """Every comment on issue *number* with when it was posted, oldest first (the board, D586)."""
        ...

    def labeled_issues(self, label: str) -> Sequence[int]:
        """The number of every open issue labeled *label*."""
        ...

    def open_issue(self, title: str, body: str, label: str) -> int:
        """Open an issue *title* saying *body*, labeled *label* (the label made when absent); its number."""
        ...

    def merge_rules(self, branch: str) -> MergeRules:
        """Whether this identity may merge, and every status context the forge requires on *branch*."""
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

    def workflow_runs(self, workflow: str) -> Sequence[Run]:
        """The newest listed runs of *workflow*, newest first."""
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
        return [Pull(one.number, one.base, one.head_sha, one.draft, one.head, one.labels, one.created)
                for one in pr_list(self._client)]  # fmt: skip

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

    def review(self, number: int, boards: Sequence[int]) -> Resolved:
        """PR *number*'s verdicts: its thread, its head branch's closed PRs and *boards*, resolved by head sha."""
        return sources(self._client, self._client.pr_view(number), boards=boards)

    def posts(self, number: int) -> Sequence[Posted]:
        """Every comment on issue *number* and its posting time; one with no time reads as posted at epoch 0."""
        return [Posted(one.body, _epoch(one.created)) for one in comment_list(self._client, number)]

    def labeled_issues(self, label: str) -> Sequence[int]:
        """Every open issue labeled *label* (the listing :func:`dev_lab.dev.forgepause.paused` reads too)."""
        return [one.number for one in self._client.issue_list(state='open', labels=(label,))]

    def open_issue(self, title: str, body: str, label: str) -> int:
        """Open and label an issue as :func:`dev_lab.dev.forgepause.pause` does; its number."""
        issue = self._client.issue_create(title, body)
        ensure_labels(self._client, [label])
        add_label(self._client, issue.number, label)
        return issue.number

    def merge_rules(self, branch: str) -> MergeRules:
        """Read the merge permission and *branch*'s required contexts, as the forge answers them now.

        GitHub: the repository's ``permissions.push`` and every ``required_status_checks`` rule that applies to the
        branch (``rules/branches/<b>``: rulesets, inherited ones too) plus classic protection's contexts. Gitea: the
        same permission and the matching ``branch_protections`` rule's ``status_check_contexts`` when it enables them.
        """
        client, quoted = self._client, urllib.parse.quote(branch, safe='')
        push = _map(_map(client.call('GET', client.repo)).get('permissions')).get('push')
        required: list[str] = []
        if client.backend is GITHUB:
            for rule in _rows(client.call('GET', f'{client.repo}/rules/branches/{quoted}')):
                if rule.get('type') == 'required_status_checks':
                    checks = _rows(_map(rule.get('parameters')).get('required_status_checks'))
                    required += [str(one.get('context', '')) for one in checks]
            try:
                classic = _map(client.call('GET', f'{client.repo}/branches/{quoted}/protection'))
            except ForgeCallFailed as failed:
                if not absent(failed):
                    raise
                classic = _map(None)
            required += [str(one) for one in _list(_map(classic.get('required_status_checks')).get('contexts'))]
        else:
            for rule in _rows(client.call('GET', f'{client.repo}/branch_protections')):
                if (rule.get('rule_name') or rule.get('branch_name')) == branch and rule.get('enable_status_check'):
                    required += [str(one) for one in _list(rule.get('status_check_contexts'))]
        return MergeRules(None if push is None else bool(push), tuple(dict.fromkeys(required)))

    def fast_forward(self, trunk: str, integration: str, sha: str) -> str:
        """Push *trunk* to *sha* as the break-glass identity (:func:`fast_forward`); returns the trunk before."""
        return fast_forward(self._url, self._header, trunk, integration, sha)

    def merge_at(self, number: int, *, sha: str, integration: str, message: str) -> str:
        """A merge of *sha* pushed as the break-glass identity (:func:`merge_at`); the PR stays open."""
        return merge_at(self._url, self._header, number, sha=sha, integration=integration, message=message)

    def file_at(self, path: str, ref: str) -> str:
        """The text of *path* at *ref*, as the forge holds it (:func:`dev_lab.dev.reviewgate.file_at`)."""
        return file_at(self._client, path, ref)

    def workflow_runs(self, workflow: str) -> Sequence[Run]:
        """The newest runs of *workflow*, newest first (:func:`dev_lab.dev.relocktrigger.runs_of`)."""
        return ClientExecutor(self._client).workflow_runs(workflow)

    def dispatch(self, workflow: str, ref: str) -> None:
        """Start *workflow* on *ref* by ``workflow_dispatch`` (the App needs ``actions: write``)."""
        ClientExecutor(self._client).dispatch(workflow, ref)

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

    def merge(self, number: int, *, head: str, message: str, force: bool = True) -> str:
        """Merge PR *number* at *head* (:func:`dev_lab.dev.forgemergecall.merge`, either backend); the delete line.

        Its head branch is deleted exactly when the integration path would delete it (D18): when the branch set
        the repo declares AT THE PR'S BASE (:func:`dev_lab.dev.branchsetmigrate.merge_branchset`;
        the head's when the base declares a retired key, #1115) puts the
        head name in an ephemeral namespace. A long-lived branch (the trunk, a declared session) is never deleted,
        and an ephemeral one only losslessly (:func:`~dev_lab.dev.forgemergecall.delete_merged_head`).
        The forge refuses a *head* that moved, so a moved head is neither merged nor deleted. A wave's merge is
        FORCED: it waives the tests, so the branch's unmet required checks are overridden, which Gitea does only when
        asked (:func:`~dev_lab.dev.forgemergecall.merge`). The LAND tick passes ``force=False``: the protection
        judges its merge as it judges any other.
        """
        found = self._client.pr_view(number)
        declared = merge_branchset(
            manifest_at(self._client, found.base), f'pyproject.toml at {found.base}',
            lambda: manifest_at(self._client, head), f'pyproject.toml at {head}',
        )  # fmt: skip
        ephemeral = declared.is_ephemeral(found.head)
        return merge(self._client, number, head=head, message=message, delete_branch=ephemeral, force=force)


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
