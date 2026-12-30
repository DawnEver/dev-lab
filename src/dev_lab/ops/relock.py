"""EVERY FAMILY REPO IS RELOCKED BY ITS OPS HOST: the ``[ops.relock]`` duty is the ONE relock producer.

User rulings D139 (a Gitea repo) and 2026-12-09 (GitHub alike: GitHub Actions skipped its scheduled ``relock.yml``
runs for weeks, silently; that workflow is retired). The family binds ``relock = { host = "<name>" }`` for each forge
(:mod:`dev_lab.dev.roles`); that host's ``[ops.relock] repos`` lists the repos it relocks, and the config-source check
holds the list to the binding (:func:`dev_lab.ops.configcheck.check_roles`). Each pass (the hourly timer,
:mod:`dev_lab.ops.install`), per repo:

* picks the repo's credential (:func:`credentials_for`): on a forge where the host acts as an App
  (``[ops.breakglass.apps]``, GitHub) an installation token minted for this pass, else the promote credential;
* fetches the host's clone (:func:`dev_lab.ops.clones.sync`, made on first use) with it -- the clone's own
  ``credential.helper`` hands it to both git and the forge client;
* checks out ``origin/<integration>`` in a fresh worktree under ``[ops] home`` and the family temp prefix;
* runs ``python -m dev_lab.dev.relock --root <checkout>``, bounded by :data:`TIMEOUT_S`: it relocks lock-only, pushes
  :data:`dev_lab.dev.relock.BRANCH` with a lease, opens or edits the rolling pull request, and sounds the ``relock``
  drift alarm on a failure or a silent relock;
* removes the checkout.

The verb runs with the repo's credential, then the promote credential, in its environment
(:func:`credential_overlay`), not only in the clone's config: ``uv lock`` fetches a private git dependency from uv's
own cache, where the clone's ``credential.helper`` is not read -- forge-a1 2026-12-07, every resolution of v1 ended
in ``could not read Username ... terminal prompts disabled``.

A failed pass is an alert naming the verb's KEY error line and the door it names (:func:`key_lines`) -- never a cut
tail, which began mid-word on forge-a1 2026-12-13 (:func:`dev_lab.ops.hostverbs.relock_verb`); one failing repo never
stops the next. A repo failing run after run escalates (:func:`dev_lab.ops.relockwatch.failures`): it pages once per
(repo, cause) and keeps ONE comment on its open ``pr/relock`` PR, else one issue (:func:`forge_note`).

The verb's renderers read the repo's roles from the family layer (:func:`dev_lab.dev.roles.roles_of`), yet an ops
host holds no rendered machine file: the layer is the file ``[ops.config] family`` puts at ``to``. The verb's
environment points lab-commons at a machine file naming exactly that layer (:func:`family_overlay`), so the render
reads the one roles table a workstation reads -- never a copied one.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

import lab_commons.launch as _door
from lab_commons.config import CONFIG_ENV, FAMILY_TABLE
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgeapp import installation
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgepulls import Marker, comment_upsert, issues, marker, open_pr_on
from dev_lab.dev.relock import BRANCH
from dev_lab.ops.clones import CloneUnusable, declared, git, read_only_helper, sync
from dev_lab.ops.config import OpsConfig, repo_name
from dev_lab.ops.relockwatch import RECOVERED, failures
from dev_lab.ops.served import app_of_forge

__all__ = [
    'TIMEOUT_S',
    'Mint',
    'Note',
    'Outcome',
    'credential_overlay',
    'credentials_for',
    'family_overlay',
    'forge_note',
    'key_lines',
    'run',
]

#: The bound on one repo's relock: twice the door's own (:data:`dev_lab.dev.relock.DOOR_TIMEOUT_S`).
TIMEOUT_S: Final = 3600.0
#: The committer the relock commit names (the push identity is the credential's).
_IDENTITY: Final = (('user.name', 'relock'), ('user.email', 'relock@localhost'))
#: A part of what the verb said that is an error: uv's ``x``/multiplication-sign lead, an ``error:`` or a ``Failed``.
_ERROR: Final = re.compile(r'^(?:x |\u00d7 |error\b|failed\b)|\berror:', re.IGNORECASE)
#: A part that is the door the error names: uv's ``help:``/``hint:``, a ``Door:``, a ``Retry `...```.
_DOOR: Final = re.compile(r'^(?:help|hint|door):|^Retry `', re.IGNORECASE)


@dataclass(frozen=True)
class Outcome:
    """One repo's pass: ``relocked`` (the verb exited 0) or ``failed``, with what was said, its cause and its door."""

    repo: str
    state: str
    detail: str = ''
    cause: str = ''
    door: str = ''


#: The relock verb: its interpreter arguments and the checkout -> its exit and what it said.
Relock = Callable[[list[str], Path], tuple[int, str]]


#: The one relock-failure note on a repository: the config, its URL and the text.
Note = Callable[[OpsConfig, str, str], object]


#: An App's installation token for a repository: its URL, the App id and its key file -> the token.
Mint = Callable[[str, int, Path], str]


def _installation_token(url: str, app_id: int, key_file: Path) -> str:
    return installation(forge_of_url(url), app_id, key_file)[1]


def credentials_for(config: OpsConfig, url: str, held: Path, *, mint: Mint = _installation_token) -> str:
    """The credential store the relock of *url* presents: its forge's App, else the promote credential.

    Where ``[ops.breakglass.apps]`` names an App for *url*'s forge (GitHub refuses a standing token) the host's ONE
    identity there is that App: an installation token is minted (:func:`dev_lab.dev.forgeapp.installation`, the one
    minting code) from the relock's own key ``[ops.relock] app_key`` -- never the break-glass key, root's alone --
    and written to a store file in *held*, the pass's own directory, so it outlives no pass. No ``app_key`` there
    is a :class:`ValueError` naming it and its door.
    """
    apps: Mapping[str, Mapping[str, Any]] = config.breakglass.apps if config.breakglass is not None else {}
    found = app_of_forge(apps, url) if urlsplit(url).hostname in apps else None
    if found is None:
        return config.promote.credentials if config.promote is not None else ''  # load refuses that: no promote
    key = config.relock.app_key if config.relock is not None else ''
    if not key:
        msg = (
            f"{url}'s forge acts as an App, yet {config.path} declares no [ops.relock] app_key (the relock's own "
            'key of that App, promote-owned): declare it, then place it with '
            '`python -m dev_lab.ops secret place --path <app_key>`'
        )
        raise ValueError(msg)
    host = forge_of_url(url).host
    store = held / f'{host}-credentials'
    store.write_text(
        f'https://x-access-token:{mint(url, found[0], Path(key))}@{host}\n', encoding='utf-8', newline='\n'
    )
    store.chmod(0o600)
    return store.as_posix()


def credential_overlay(*stores: str) -> dict[str, str]:
    """The environment overlay giving every git a child starts a ``credential.helper`` per store, in order.

    Git's ``GIT_CONFIG_COUNT`` keys, so a git anywhere -- uv's cache included -- authenticates: each store answers
    for its own host (the repo's forge first, then the promote credential, a sibling on another forge). Each helper
    is :func:`~dev_lab.ops.clones.read_only_helper`, so no git ever writes or locks beside a file.
    """
    once = list(dict.fromkeys(stores))
    overlay = {'GIT_CONFIG_COUNT': str(len(once))}
    for index, store in enumerate(once):
        overlay |= {
            f'GIT_CONFIG_KEY_{index}': 'credential.helper',
            f'GIT_CONFIG_VALUE_{index}': read_only_helper(store),
        }
    return overlay


def family_overlay(family: str, held: Path) -> dict[str, str]:
    """The environment overlay pointing lab-commons at the family file *family*: a machine file in *held* naming it.

    Empty when *family* is empty (the host declares no ``[ops.config] family``): the render then refuses naming
    the missing layer (:class:`dev_lab.dev.roles.Unbound`).
    """
    if not family:
        return {}
    machine = held / 'relock-machine.toml'
    machine.write_text(f'[{FAMILY_TABLE}]\nsource = {json.dumps(family)}\n', encoding='utf-8')
    return {CONFIG_ENV: str(machine)}


def _verb(python: str, overlay: dict[str, str]) -> Relock:
    def relock(argv: list[str], tree: Path) -> tuple[int, str]:
        try:
            done = _door.run([python, *argv], cwd=tree, capture_output=True, text=True, encoding='utf-8',
                             check=False, timeout=TIMEOUT_S, env_set=overlay)  # fmt: skip
        except subprocess.TimeoutExpired:
            return 124, f'timed out after {TIMEOUT_S:.0f} s'
        return done.returncode, '\n'.join(part for part in (done.stdout.strip(), done.stderr.strip()) if part)

    return relock


def _one(config: OpsConfig, url: str, credentials: str, relock: Relock) -> Outcome:
    name = repo_name(url)
    try:
        sync(config, url, credentials=credentials)
        root, policy = declared(config, url)
    except CloneUnusable as unusable:
        return Outcome(name, 'failed', str(unusable))
    tip = git(root, 'rev-parse', '--verify', '--quiet', f'origin/{policy.integration}').stdout.strip()
    if not tip:
        return Outcome(name, 'failed', f'origin/{policy.integration} does not resolve')
    for key, value in _IDENTITY:
        git(root, 'config', key, value)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}relock-', dir=config.home) as held:
        tree = Path(held) / name
        added = git(root, 'worktree', 'add', '--detach', str(tree), tip)
        if added.returncode != 0:
            return Outcome(name, 'failed', f'checkout of {tip[:12]}: {added.stderr.strip()}')
        try:
            code, said = relock(['-I', '-m', 'dev_lab.dev.relock', '--root', str(tree)], tree)
        finally:
            git(root, 'worktree', 'remove', '--force', '--force', str(tree))
            git(root, 'worktree', 'prune')
    if code != 0:
        cause, door = key_lines(said)
        detail = f'relock exit {code}: {cause}' + (f'\nDoor: {door}' if door else '')
        return Outcome(name, 'failed', detail, cause, door)
    return Outcome(name, 'relocked', said.splitlines()[-1] if said else '')


def key_lines(said: str) -> tuple[str, str]:
    """The failing verb's KEY error line and the door it names (empty when it names none), whole, never cut.

    The verb's ``relock failed`` annotation (:func:`dev_lab.dev.relock.failure_line`) joins the tool's lines with
    `` | ``: its cause is the subject, the tool's first line and its first error part; its door the first ``help:``
    / ``hint:`` / ``Door:`` part. Without the annotation the first error line leads, else the last line said. A tail
    cut by length began mid-word (forge-a1 2026-12-13: ``-build-isolation`)``), so nothing is cut.
    """
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    failed = next((line for line in lines if 'title=relock failed::' in line), '')
    if not failed:
        door = next((line for line in lines if _DOOR.search(line)), '')
        return next((line for line in lines if _ERROR.search(line)), lines[-1] if lines else ''), door
    subject, _, told = failed.partition('::')[2].partition('::')[2].partition(': ')
    parts = [part.strip() for part in told.split(' | ') if part.strip()] or ['']
    error = next((part for part in parts[1:] if _ERROR.search(part)), '')
    door = next((part for part in parts if _DOOR.search(part)), '')
    return f'{subject}: {parts[0]}' + (f' -- {error}' if error else ''), door


def forge_note(config: OpsConfig, url: str, text: str) -> None:
    """Keep ONE relock-failure note on *url*: a comment on its open ``pr/relock`` PR, else one open issue.

    The comment is :func:`~dev_lab.dev.forgepulls.comment_upsert`'s (updated, never duplicated); the issue is found
    by the same hidden marker, its body replaced, and closed once the note says the relock recovered -- also when a PR
    is open by then: the run that recovers is the one that opens it, and three issues stood open for days behind
    theirs (2026-12-30). The client presents the store this pass relocked with: :func:`~dev_lab.ops.clones.sync`
    set it as the clone's ``credential.helper``, so a note is written only for a repo this pass synced.
    """
    root, _ = declared(config, url)
    client = client_for(root, url=url, outbox=config.home)
    recovered = text.startswith(RECOVERED)
    pull = open_pr_on(client, BRANCH)
    if pull is not None:
        comment_upsert(client, pull.number, kind=Marker.RELOCK_FAILURE, text=text)
        if not recovered:
            return
    line = marker(Marker.RELOCK_FAILURE)
    body = f'{line}\n{text}'
    found = next((raw for raw in issues(client, state='open') if line in str(raw.get('body') or '')), None)
    if found is None:
        if not recovered:
            client.issue_create(f'relock failing: {repo_name(url)}', body)
        return
    number = int(found['number'])
    client.issue_edit(number, body)
    if recovered:
        client.issue_close(number)


def run(
    config: OpsConfig,
    *,
    page: Callable[[str, str], object],
    relock: Relock | None = None,
    mint: Mint = _installation_token,
    note: Note = forge_note,
) -> list[Outcome]:
    """Relock every ``[ops.relock]`` repo, one line each; a failure in one never stops the next.

    Then :func:`~dev_lab.ops.relockwatch.failures` escalates a repo failing run after run: *page* (the immediate
    channel) once per (repo, cause), and its one *note* on the forge, written while this pass's credential lives.
    """
    if config.relock is None or config.promote is None:
        msg = f'{config.path} enables no [ops.relock]'
        raise ValueError(msg)
    family = config.config_source.family.get('to', '') if config.config_source is not None else ''
    config.home.mkdir(parents=True, exist_ok=True)
    outcomes: list[Outcome] = []
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}relock-family-', dir=config.home) as held:
        layer = family_overlay(family, Path(held))
        synced: dict[str, str] = {}
        for url in config.relock.repos:
            try:
                credentials = credentials_for(config, url, Path(held), mint=mint)
            except (OSError, ValueError, TypeError) as unminted:  # the App refused, its key unreadable
                outcomes.append(Outcome(repo_name(url), 'failed', f'no credential: {unminted}', str(unminted)))
                continue
            synced[repo_name(url)] = url
            overlay = {**credential_overlay(credentials, config.promote.credentials), **layer}
            verb = _verb(config.python, overlay) if relock is None else relock
            outcomes.append(_one(config, url, credentials, verb))

        def noted(repo: str, text: str) -> None:
            if repo not in synced:
                msg = f'{repo} has no credential this pass, so its note waits for the next'
                raise ValueError(msg)
            note(config, synced[repo], text)

        escalated = failures(outcomes, state=config.home, page=page, note=noted)
    for outcome in outcomes:
        emit(f'[ops relock] {outcome.repo}: {outcome.state} {outcome.detail}'.rstrip())
    for line in escalated:
        emit(line)
    return outcomes
