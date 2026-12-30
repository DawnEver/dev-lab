"""A Gitea repo's relock is the ``[ops.relock]`` duty of the ops host its family binds (user ruling D139).

Each pass runs the CI job's own verb (``python -m dev_lab.dev.relock``) in a fresh checkout of the integration tip,
under the host's work dir and temp prefix, with the promote credential; a failure is an alert, never quiet.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from _ops_fixtures import config, git, origin
from lab_commons.temp import TEMP_PREFIX

from dev_lab.ops import hostverbs, install
from dev_lab.ops import relock as relock_module
from dev_lab.ops.clones import read_only_helper
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.relock import Outcome, credential_overlay, credentials_for, run

#: The relock's own key of the GitHub App (user ruling D169/D170), apart from the break-glass key.
APP_KEY = '/etc/relock/app.pem'


def _quiet(_title: str, _detail: str) -> None:
    """A page nobody reads."""


def _host(tmp_path: Path, repos: list[str], *, app_key: str = APP_KEY) -> OpsConfig:
    listed = ', '.join(f'"{url}"' for url in repos)
    key = f'app_key = "{app_key}"\n' if app_key else ''
    return config(tmp_path, [], extra=f'[ops.relock]\nrepos = [{listed}]\n{key}')


def test_the_relock_verb_runs_in_a_checkout_of_the_integration_tip(tmp_path: Path) -> None:
    url, tip = origin(tmp_path)
    host = _host(tmp_path, [url])
    seen: list[tuple[list[str], Path, str, str]] = []

    def verb(argv: list[str], tree: Path) -> tuple[int, str]:
        seen.append((argv, tree, git(tree, 'rev-parse', 'HEAD'), (tree / 'x').read_text(encoding='utf-8')))
        return 0, '[relock] relocked integrate/main'

    [outcome] = run(host, relock=verb, page=_quiet)
    [(argv, tree, head, text)] = seen
    assert argv == ['-I', '-m', 'dev_lab.dev.relock', '--root', str(tree)], 'the CI job runs the same verb'
    assert (head, text) == (tip, 'x'), 'a working checkout of origin/<integration>'
    assert tree.parent.name.startswith(TEMP_PREFIX), 'under the declared temp prefix'
    assert host.home in tree.parents, "in the ops host's work dir"
    assert not tree.exists(), 'the checkout is removed after the pass'
    assert outcome == Outcome('alpha', 'relocked', '[relock] relocked integrate/main')


def test_the_checkout_pushes_with_the_promote_credential(tmp_path: Path) -> None:
    url, _ = origin(tmp_path)
    host = _host(tmp_path, [url])
    helpers: list[str] = []
    run(
        host,
        relock=lambda _argv, tree: (helpers.append(git(tree, 'config', 'credential.helper')), (0, ''))[1],
        page=_quiet,
    )
    assert host.promote is not None
    assert helpers == [read_only_helper(host.promote.credentials)]


def test_a_failing_relock_is_a_failure_naming_what_it_said(tmp_path: Path) -> None:
    url, _ = origin(tmp_path)
    [outcome] = run(_host(tmp_path, [url]), relock=lambda _argv, _tree: (1, 'the push lost its lease'), page=_quiet)
    assert (outcome.state, outcome.detail) == ('failed', 'relock exit 1: the push lost its lease')


def test_one_failing_repo_does_not_stop_the_next(tmp_path: Path) -> None:
    url, _ = origin(tmp_path)
    missing = (tmp_path / 'forge' / 'owner' / 'gone.git').as_uri()
    outcomes = run(_host(tmp_path, [missing, url]), relock=lambda _argv, _tree: (0, ''), page=_quiet)
    assert [outcome.state for outcome in outcomes] == ['failed', 'relocked']


def test_a_host_without_the_duty_is_refused_naming_it(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r'enables no \[ops\.relock\]'):
        run(config(tmp_path, []), page=_quiet)


def test_the_duty_needs_the_promote_identity(tmp_path: Path) -> None:
    path = tmp_path / 'supervise.toml'
    path.write_text(f'[ops]\nhome = "{tmp_path.as_posix()}"\npython = "py"\n[ops.relock]\nrepos = []\n', 'utf-8')
    from dev_lab.ops.config import load  # noqa: PLC0415

    with pytest.raises(ValueError, match=r'declare \[ops\.promote\]'):
        load(path, environ={})


def test_every_failure_is_alerted(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: a relocked repo alerts nothing."""
    alerted: list[tuple[str, str]] = []
    passes = [Outcome('a', 'failed', 'relock exit 1: red'), Outcome('b', 'relocked', 'ok')]
    monkeypatch.setattr(hostverbs.relock, 'run', lambda _config, **_kw: passes)
    monkeypatch.setattr(hostverbs, 'alert', lambda _config, _kind, title, detail: alerted.append((title, detail)))
    assert hostverbs.relock_verb(cast('OpsConfig', None)) == 1
    assert alerted == [('relock FAILED a', 'relock exit 1: red')]


def test_install_renders_the_hourly_relock_unit_as_the_promote_user(tmp_path: Path) -> None:
    host = _host(tmp_path, [])
    rendered = install.files(host)
    service = rendered[f'etc/systemd/system/{install.UNIT}-relock.service']
    timer = rendered[f'etc/systemd/system/{install.UNIT}-relock.timer']
    assert 'User=promote' in service
    assert ' relock' in service
    assert 'OnCalendar=hourly' in timer


def test_a_failure_carries_its_key_error_line_and_door_not_a_cut_tail(tmp_path: Path) -> None:
    """forge-a1 2026-12-13: the alert's detail began mid-word (``-build-isolation`)``, a 600-char tail."""
    url, _ = origin(tmp_path)
    uv = (
        'Resolved 120 packages | x Failed to build `pyfoo==1.0` | |-> The build backend returned an error | '
        + 'noise ' * 200
        + '| help: `pyfoo` was included because `v1` depends on it; pass `--no-build-isolation`'
    )
    said = (
        f'::error title=relock failed::the integrate/main lock could not be relocked: uv lock refused: {uv}\n'
        + 'noise\n' * 200
        + 'Moved past the bound (2 days): ai-lab (29 behind)'
    )
    host = _host(tmp_path, [url])
    [outcome] = run(host, relock=lambda _argv, _tree: (1, said), page=_quiet)
    assert outcome.cause == (
        'the integrate/main lock could not be relocked: uv lock refused: Resolved 120 packages '
        '-- x Failed to build `pyfoo==1.0`'
    )
    assert outcome.door == 'help: `pyfoo` was included because `v1` depends on it; pass `--no-build-isolation`'
    assert outcome.detail == f'relock exit 1: {outcome.cause}\nDoor: {outcome.door}'
    assert 'noise' not in outcome.detail


def test_consecutive_failures_page_and_note_the_relock_pr(tmp_path: Path) -> None:
    url, _ = origin(tmp_path)
    host = _host(tmp_path, [url])
    pages: list[str] = []
    notes: list[tuple[str, str]] = []

    def note(_config: OpsConfig, at: str, text: str) -> None:
        notes.append((at, text))

    for _ in range(2):
        run(host, relock=lambda _argv, _tree: (1, 'error: boom'), page=lambda t, _b: pages.append(t), note=note)
    assert len(pages) == 1
    [(at, text)] = notes
    assert at == url
    assert 'error: boom' in text


def test_every_git_the_verb_starts_reads_the_promote_credential(tmp_path: Path) -> None:
    """forge-a1 2026-12-07: uv fetched a private dependency from its cache, outside the clone: no credential."""
    env = {'PATH': os.environ['PATH'], **credential_overlay('/srv/creds')}
    elsewhere = tmp_path / 'not-a-clone'
    elsewhere.mkdir()
    argv = [shutil.which('git') or 'git', 'config', '--get', 'credential.helper']
    said = subprocess.run(argv, cwd=elsewhere, env=env, capture_output=True, text=True, encoding='utf-8', check=True)
    assert said.stdout.strip() == read_only_helper('/srv/creds')


def _gitea_repo(root: Path) -> Path:
    root.mkdir()
    git_exe = shutil.which('git')
    assert git_exe is not None
    subprocess.run([git_exe, 'init', '-q', str(root)], check=True)
    subprocess.run([git_exe, '-C', str(root), 'remote', 'add', 'origin', 'https://forge.example/o/r.git'], check=True)
    (root / 'pyproject.toml').write_text('[project]\nname = "r"\n[tool.dev_lab]\nforge = "gitea"\n', 'utf-8')
    return root


def test_a_relock_render_reads_the_ops_family_layer_with_no_machine_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _roles_fixtures import _SEATS_FAMILY  # noqa: PLC0415

    from dev_lab.dev.ciworkflows import workflows  # noqa: PLC0415
    from dev_lab.ops.relock import family_overlay  # noqa: PLC0415

    family = tmp_path / 'family.toml'
    family.write_text(_SEATS_FAMILY.replace('{rhea}', 'research'), encoding='utf-8')
    repo = _gitea_repo(tmp_path / 'repo')
    monkeypatch.delenv('DEV_LAB_ROLES', raising=False)
    monkeypatch.delenv('CI', raising=False)
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'absent.toml'))  # the ops host: no machine file
    held = tmp_path / 'held'
    held.mkdir()
    for key, value in family_overlay(family.as_posix(), held).items():
        monkeypatch.setenv(key, value)
    relocked = workflows(repo)
    workstation = tmp_path / 'workstation.toml'  # a dev machine naming the same family layer
    workstation.write_text(f'[family]\nsource = "{family.as_posix()}"\n', encoding='utf-8')
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(workstation))
    assert relocked == workflows(repo), 'the relock renders exactly what a workstation with the family layer renders'


def test_a_host_naming_no_family_layer_carries_none() -> None:
    from dev_lab.ops.relock import family_overlay  # noqa: PLC0415

    assert family_overlay('', Path('unused')) == {}


def test_the_promote_credential_is_read_and_never_written(tmp_path: Path) -> None:
    """forge-a1 2026-12-08: the store helper could not lock its file in a root-owned dir, and git said ``fatal:``.

    The overlay's helper answers ``get`` from the file and does nothing for ``store`` and ``erase``.
    """
    store = tmp_path / 'creds' / 'git-credentials'
    store.parent.mkdir()
    user, secret = 'promote', 'not-a-secret'  # composed: no credential-shaped URL sits in the tree
    store.write_bytes(f'https://{user}:{secret}@forge.example\n'.encode())  # LF: the store reads no CRLF line
    before = store.read_bytes()
    home = tmp_path / 'home'
    home.mkdir()
    env = {
        'PATH': os.environ['PATH'], 'HOME': str(home), 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0',
        **credential_overlay(store.as_posix()),
    }  # fmt: skip
    git_exe = shutil.which('git') or 'git'

    def cred(verb: str, text: str) -> subprocess.CompletedProcess[str]:
        argv = [git_exe, 'credential', verb]
        return subprocess.run(
            argv, input=text, env=env, cwd=tmp_path, capture_output=True, text=True, encoding='utf-8', check=False
        )

    filled = cred('fill', 'protocol=https\nhost=forge.example\n\n')
    assert f'password={secret}' in filled.stdout, filled.stderr
    for verb in ('approve', 'reject'):
        done = cred(verb, 'protocol=https\nhost=other.example\nusername=u\npassword=p\n\n')
        assert (done.returncode, done.stderr) == (0, '')
    assert store.read_bytes() == before
    assert sorted(path.name for path in store.parent.iterdir()) == ['git-credentials'], 'no lock file, no write'


def test_a_github_repo_relocks_as_the_hosts_github_app(tmp_path: Path) -> None:
    """ONE RELOCK PRODUCER (user ruling 2026-12-09): a GitHub repo relocks on the ops host as its App, never Actions."""
    host = _host(tmp_path, [])
    minted: list[tuple[str, int, Path]] = []

    def mint(url: str, app_id: int, key_file: Path) -> str:
        minted.append((url, app_id, key_file))
        return 'installation-token'

    held = tmp_path / 'held'
    held.mkdir()
    store = credentials_for(host, 'https://github.com/owner/alpha.git', held, mint=mint)
    assert minted == [('https://github.com/owner/alpha.git', 4242, Path(APP_KEY))], "the relock's key, not root's"
    assert Path(store).parent == held, 'the minted token lives only in the pass'
    user, token, host_name = 'x-access-token', 'installation-token', 'github.com'  # composed: no credential-shaped URL
    assert Path(store).read_text(encoding='utf-8') == f'https://{user}:{token}@{host_name}\n'


def test_an_app_forge_without_a_relock_key_is_refused_naming_the_key_and_its_door(tmp_path: Path) -> None:
    """The break-glass key is root's: a GitHub repo with no ``[ops.relock] app_key`` mints nothing, borrows nothing."""
    host = _host(tmp_path, [], app_key='')

    def unminted(*_args: object) -> str:
        msg = 'no key, no mint'
        raise AssertionError(msg)

    with pytest.raises(ValueError, match=r'\[ops\.relock\] app_key') as refused:
        credentials_for(host, 'https://github.com/owner/alpha.git', tmp_path, mint=unminted)
    assert 'ops secret place' in str(refused.value)


def test_a_forge_with_no_app_relocks_with_the_promote_credential(tmp_path: Path) -> None:

    host = _host(tmp_path, [])
    assert host.promote is not None

    def unminted(*_args: object) -> str:
        msg = 'a token forge mints nothing'
        raise AssertionError(msg)

    for url in ('https://gitea.example/owner/alpha.git', (tmp_path / 'o' / 'r.git').as_uri()):
        assert credentials_for(host, url, tmp_path, mint=unminted) == host.promote.credentials


def test_every_git_reads_the_repos_own_forge_first_then_the_promote_credential(tmp_path: Path) -> None:
    """A GitHub repo's lock may float a Gitea sibling: both stores answer, each for its own host."""
    env = {'PATH': os.environ['PATH'], **credential_overlay('/srv/app', '/srv/creds')}
    argv = [shutil.which('git') or 'git', 'config', '--get-all', 'credential.helper']
    said = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, encoding='utf-8', check=True)
    assert said.stdout.splitlines()[-2:] == [read_only_helper('/srv/app'), read_only_helper('/srv/creds')]
    assert credential_overlay('/srv/creds', '/srv/creds') == credential_overlay('/srv/creds'), 'one store once'


@pytest.mark.parametrize(
    ('text', 'pull', 'said'),
    [
        ('relock recovered: r relocked again.', 7, ['comment 7', 'edit 3', 'close 3']),
        ('relock recovered: r relocked again.', None, ['edit 3', 'close 3']),
        ('The ops relock of r failed 2 runs.', 7, ['comment 7']),
        ('The ops relock of r failed 2 runs.', None, ['edit 3']),
    ],
    ids=['recovered-with-its-pr', 'recovered', 'failing-with-a-pr', 'failing'],
)
def test_a_recovered_relock_closes_its_issue_also_when_its_pr_is_open(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str, pull: int | None, said: list[str]
) -> None:
    """2026-12-30: the run that recovers opens the PR, so the note went there and three alarm issues stood open."""
    calls: list[str] = []
    client = SimpleNamespace(
        issue_edit=lambda number, _body: calls.append(f'edit {number}'),
        issue_close=lambda number: calls.append(f'close {number}'),
        issue_create=lambda title, _body: calls.append(f'create {title}'),
    )
    held = [{'number': 3, 'body': relock_module.marker(relock_module.Marker.RELOCK_FAILURE)}]
    opened = None if pull is None else SimpleNamespace(number=pull)
    monkeypatch.setattr(relock_module, 'declared', lambda _config, _url: (tmp_path, None))
    monkeypatch.setattr(relock_module, 'client_for', lambda *_a, **_k: client)
    monkeypatch.setattr(relock_module, 'open_pr_on', lambda _client, _branch: opened)
    monkeypatch.setattr(relock_module, 'issues', lambda _client, **_k: held)
    monkeypatch.setattr(
        relock_module, 'comment_upsert', lambda _client, number, **_k: calls.append(f'comment {number}')
    )
    relock_module.forge_note(cast('OpsConfig', SimpleNamespace(home=tmp_path)), 'https://f.example/o/r.git', text)
    assert calls == said
