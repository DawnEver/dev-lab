"""The judge role runs one ``forge review judge`` per configured repo; ``upgrade`` installs only the configured tip."""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest
from _ops_fixtures import unstaged

from dev_lab.dev.machinehome import default_layout
from dev_lab.ops import __main__ as door
from dev_lab.ops import hostverbs, installpaths, judge, upgrade, upgradegate
from dev_lab.ops.config import OpsConfig, load
from dev_lab.ops.install import install
from dev_lab.ops.installpaths import under

ALPHA = 'https://gitea.example/owner/alpha'
BETA = 'https://github.com/owner/beta'


def _config(tmp: Path, body: str) -> OpsConfig:
    path = tmp / 'supervise.toml'
    head = f'[ops]\nhome = "{(tmp / "home").as_posix()}"\npython = "/opt/ops/bin/python"\n'
    path.write_text(head + body, encoding='utf-8')
    return load(path, environ={})


def _judge_table(tmp: Path) -> str:
    gitea, github = (tmp / 'judge-gitea').as_posix(), (tmp / 'judge-github.pem').as_posix()
    return (
        f'[ops.judge]\nuser = "judge"\nschedule = "*:0/5"\nrepos = ["{ALPHA}", "{BETA}"]\n'
        f'environment_file = "{(tmp / "judge.env").as_posix()}"\nmemory_max = "3G"\n'
        f'[ops.judge.tokens]\n"gitea.example" = "{gitea}"\n'
        f'[ops.judge.apps]\n"github.com" = {{app_id = 7, key_file = "{github}"}}\n'
    )


def test_install_renders_the_judge_unit_and_timer(tmp_path: Path) -> None:
    host = _config(tmp_path, _judge_table(tmp_path))
    done = install(host, tmp_path / 'root')
    units = tmp_path / 'root' / 'etc' / 'systemd' / 'system'
    service = (units / 'dev-lab-ops-judge.service').read_text(encoding='utf-8')
    timer = (units / 'dev-lab-ops-judge.timer').read_text(encoding='utf-8')
    assert 'User=judge\n' in service
    assert f'EnvironmentFile={(tmp_path / "judge.env").as_posix()}\n' in service
    assert service.splitlines()[-2].endswith(' judge')  # ExecStart=<python> -m dev_lab.ops --config <file> judge
    assert 'MemoryMax=3G\n' in service
    assert 'OnCalendar=*:0/5\n' in timer
    assert any('useradd' in step and 'judge' in step for step in done.next_steps)
    assert 'apt-get install -y python3-venv' in done.next_steps  # the review runtime builds a venv (AMD-1, 11-08)
    assert any(step.startswith('chown judge ') and 'judge-github' in step for step in done.next_steps)
    assert any(step.startswith('chown root:root') and 'judge.env' in step for step in done.next_steps)


def test_no_judge_table_renders_no_judge_unit(tmp_path: Path) -> None:
    install(_config(tmp_path, ''), tmp_path / 'root')
    assert not (tmp_path / 'root' / 'etc' / 'systemd' / 'system' / 'dev-lab-ops-judge.service').exists()


@pytest.mark.parametrize(
    ('repos', 'tokens', 'why'),
    [
        ('', '', 'serves no repo'),
        (f'"{ALPHA}", "{ALPHA}"', '"gitea.example" = "t"\n', 'twice'),
        (f'"{ALPHA}", "{BETA}"', '"gitea.example" = "t"\n', 'names no token'),
        (f'"{ALPHA}"', '"gitea.example" = "t"\n"other.example" = "u"\n', 'serves no repo in'),
    ],
)
def test_a_judge_declaration_that_lies_is_refused(tmp_path: Path, repos: str, tokens: str, why: str) -> None:
    table = f'[ops.judge]\nuser = "judge"\nschedule = "*:0/5"\nrepos = [{repos}]\n[ops.judge.tokens]\n{tokens}'
    with pytest.raises(ValueError, match=why):
        _config(tmp_path, table)


def test_the_judge_runs_one_pass_and_a_failing_repo_does_not_stop_the_next(tmp_path: Path) -> None:
    host = _config(tmp_path, _judge_table(tmp_path))
    ran: list[list[str]] = []

    def fake(argv: Sequence[str]) -> int:
        ran.append(list(argv))
        return 2 if ALPHA in argv else 0

    outcomes = judge.run(host, runner=fake)
    assert [o.state for o in outcomes] == ['failed', 'judged']
    assert ran[1] == [
        '/opt/ops/bin/python', '-m', 'dev_lab.dev.forge', 'review', 'judge', '--url', BETA,
        '--app-id', '7', '--app-key-file', (tmp_path / 'judge-github.pem').as_posix(),
    ]  # fmt: skip


def test_the_judge_verb_alerts_a_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host = _config(tmp_path, _judge_table(tmp_path))
    alerts: list[str] = []
    monkeypatch.setattr(hostverbs, 'alert', lambda _c, _kind, title, _d: alerts.append(title))
    monkeypatch.setattr(judge, '_subprocess', lambda argv: 1 if BETA in argv else 0)
    assert door.main(['--config', str(host.path), 'judge']) == 1
    assert alerts == [f'judge FAILED {BETA}']


def test_the_judge_verb_refuses_a_host_with_no_judge(tmp_path: Path) -> None:
    host = _config(tmp_path, '')
    assert door.main(['--config', str(host.path), 'judge']) == 2


UPGRADE = (
    '[ops.upgrade]\nsource = "https://forge.example/owner/dev-lab.git"\nref = "main"\nextras = ["ops"]\n'
    'uv ="/usr/local/bin/uv"\n'
    'packages = ["ai-lab @ git+https://forge.example/owner/ai-lab.git"]\n'
)


def test_upgrade_builds_exactly_the_configured_command(tmp_path: Path) -> None:
    assert upgrade.command(_config(tmp_path, UPGRADE)) == [
        '/usr/local/bin/uv', 'pip', 'install', '--python', '/opt/ops/bin/python', '--reinstall-package', 'dev-lab',
        'dev-lab[ops] @ git+https://forge.example/owner/dev-lab.git@main',
        'ai-lab @ git+https://forge.example/owner/ai-lab.git',
    ]  # fmt: skip


OLD, NEW = 'a' * 40, 'b' * 40


def _fetch(_source: str, ref: str) -> tuple[str, str]:
    """The configured ref names NEW; a sha names itself. An empty lock: no family override lines."""
    return (NEW if ref == 'main' else ref), ''


def _dev_lab_at(line: list[str]) -> str:
    """The dev-lab requirement an install line names."""
    return next(part for part in line if part.startswith('dev-lab['))


def _upgrade_fakes(
    installed_after: list[str], *, passes: bool
) -> tuple[list[list[str]], list[list[str]], upgrade.Runner, upgrade.Runner]:
    """An install that records its line; a probe answering the commit from ``installed_after`` and failing checks."""
    installed: list[list[str]] = []
    checked: list[list[str]] = []
    state = {'sha': OLD}

    def install(argv: Sequence[str]) -> tuple[int, str]:
        installed.append(list(argv))
        state['sha'] = installed_after[len(installed) - 1]
        return 0, ''

    def probe(argv: Sequence[str]) -> tuple[int, str]:
        if 'direct_url.json' in argv[-1]:
            return 0, state['sha']
        if argv[2:3] == [upgradegate.LOADS]:  # the release gate: the target loads this file
            return 0, ''
        checked.append(list(argv))
        return (0 if passes or state['sha'] != NEW else 1), ''

    return installed, checked, install, probe


def test_a_passing_self_check_keeps_the_tip(tmp_path: Path) -> None:
    """PLANTED CONTROL for the rollback: a passing check installs once and restores nothing."""
    host = _config(tmp_path, UPGRADE)
    installed, checked, install, probe = _upgrade_fakes([NEW], passes=True)
    assert upgrade.run(host, install=install, probe=probe, fetch=_fetch, follow=lambda _c, _p: '', stage=unstaged) == (
        0,
        f'dev-lab {OLD} -> {NEW}',
    )
    assert [_dev_lab_at(line) for line in installed] == [
        f'dev-lab[ops] @ git+https://forge.example/owner/dev-lab.git@{NEW}'
    ]
    assert checked == list(upgrade.checks(host).values())
    _i, _c, install, probe = _upgrade_fakes([NEW], passes=True)
    lagging = upgrade.run(
        host, install=install, probe=probe, fetch=_fetch, follow=lambda _c, _p: 'uv did not follow', stage=unstaged
    )
    assert lagging == (0, f'dev-lab {OLD} -> {NEW}; uv did not follow'), 'the upgrade stands; the line says so'


def test_a_failing_self_check_restores_the_recorded_commit(tmp_path: Path) -> None:
    host = _config(tmp_path, UPGRADE)
    installed, _checked, install, probe = _upgrade_fakes([NEW, OLD], passes=False)
    code, said = upgrade.run(host, install=install, probe=probe, fetch=_fetch, stage=unstaged)
    assert code != 0
    assert said == f'self-check loads FAILED on tip {NEW}; restored {OLD}'
    assert [_dev_lab_at(line).rsplit('@', 1)[1] for line in installed] == [NEW, OLD]


def test_no_recordable_commit_refuses_before_installing(tmp_path: Path) -> None:
    host = _config(tmp_path, UPGRADE)
    installed: list[list[str]] = []
    code, said = upgrade.run(
        host, install=lambda argv: (installed.append(list(argv)), (0, ''))[1], probe=lambda _a: (0, '')
    )
    assert code != 0
    assert 'no rollback' in said
    assert installed == []


def test_the_self_check_loads_this_host_s_config_and_reaches_breakglass(tmp_path: Path) -> None:
    host = _config(tmp_path, UPGRADE)
    found = upgrade.checks(host)
    assert found['loads'][-1] == str(host.path)
    assert found['breakglass'] == [
        '/opt/ops/bin/python', '-m', 'dev_lab.ops', '--config', str(host.path), 'breakglass', '--help',
    ]  # fmt: skip


@pytest.mark.parametrize('extra', [['deadbeef'], ['--ref', 'x'], ['https://forge.example/other.git']])
def test_upgrade_accepts_no_argument(tmp_path: Path, extra: list[str]) -> None:
    host = _config(tmp_path, UPGRADE)
    with pytest.raises(SystemExit) as refused:
        door.main(['--config', str(host.path), 'upgrade', *extra])
    assert refused.value.code == 2


def test_upgrade_refuses_a_host_with_no_upgrade_table(tmp_path: Path) -> None:
    host = _config(tmp_path, '')
    assert door.main(['--config', str(host.path), 'upgrade']) == 2
    with pytest.raises(ValueError, match=r'\[ops.upgrade\]'):
        upgrade.command(host)


def test_upgrade_refuses_a_table_with_no_source(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='source'):
        _config(tmp_path, '[ops.upgrade]\nref = "main"\n')


def _app_table(tmp: Path) -> str:
    key = (tmp / 'github-app.pem').as_posix()
    return (
        f'[ops.judge]\nuser = "forge-judge"\nschedule = "*:0/5"\nrepos = ["{BETA}"]\n'
        f'[ops.judge.apps]\n"github.com" = {{app_id = 5619495, key_file = "{key}"}}\n'
    )


def test_a_github_app_judge_runs_with_the_app_credential(tmp_path: Path) -> None:
    host = _config(tmp_path, _app_table(tmp_path))
    assert judge.command(host, BETA)[-4:] == [
        '--app-id', '5619495', '--app-key-file', (tmp_path / 'github-app.pem').as_posix(),
    ]  # fmt: skip


def test_install_hands_the_app_key_to_the_judge_and_gives_it_a_home(tmp_path: Path) -> None:
    host = _config(tmp_path, _app_table(tmp_path))
    done = install(host, tmp_path / 'root')
    service = (tmp_path / 'root' / 'etc/systemd/system/dev-lab-ops-judge.service').read_text(encoding='utf-8')
    assert 'Environment=HOME=/var/lib/forge-judge\n' in service
    assert 'EnvironmentFile' not in service  # the model key lives in the HOME's credential store, never a unit file
    assert any(step.startswith('chown forge-judge ') and 'github-app.pem' in step for step in done.next_steps)
    assert any('--create-home --home-dir /var/lib/forge-judge forge-judge' in step for step in done.next_steps)
    assert any('credential.helper store' in step for step in done.next_steps)


def test_install_names_the_remedy_when_the_judge_cannot_enter_its_keys_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deployed fault: the key 600 forge-judge's, its directory root:root 700; the remedy is named, not applied.

    Install never opens a directory it did not make. PLANTED CONTROL: an enterable directory gets no such step.
    """
    host = _config(tmp_path, _app_table(tmp_path))
    root = tmp_path / 'root'
    keys = root / tmp_path.relative_to(tmp_path.anchor)
    keys.mkdir(parents=True)
    (keys / 'github-app.pem').write_text('k', encoding='utf-8')
    where = tmp_path.as_posix()
    remedy = f'forge-judge cannot enter {where}: chown root:forge-judge {where} && chmod 750 {where}'
    for enters, named in ((False, True), (True, False)):
        monkeypatch.setattr(installpaths, '_may_enter', lambda path, _user, enters=enters: enters or path != keys)
        steps = install(host, root, chown=lambda *_: None).next_steps
        assert any(step.startswith(remedy) for step in steps) is named


@pytest.mark.parametrize(
    ('apps', 'tokens', 'why'),
    [
        (
            '"github.com" = {app_id = 1, key_file = "k"}\n"gitea.example" = {app_id = 2, key_file = "k"}\n',
            '',
            'serves no repo in',
        ),
    ],
)
def test_an_app_declaration_that_lies_is_refused(tmp_path: Path, apps: str, tokens: str, why: str) -> None:
    table = (
        f'[ops.judge]\nuser = "judge"\nschedule = "*:0/5"\nrepos = ["{BETA}"]\n'
        f'[ops.judge.tokens]\n{tokens}[ops.judge.apps]\n{apps}'
    )
    with pytest.raises(ValueError, match=why):
        _config(tmp_path, table)


NL = chr(10)
BUNDLE = f'[keys]{NL}anthropic = ["k"]{NL}'


def test_install_loads_the_judge_s_key_bundle_from_its_root_only_file(tmp_path: Path) -> None:
    """2026-11-05: the judge's model keys are the pr-review task's ONE bundle, loaded on stdin, naming no provider.

    PLANTED CONTROL: with no ``keys_file`` the step asks the operator to pipe the bundle.
    """
    bundle = (tmp_path / 'pr-review.toml').as_posix()
    table = _app_table(tmp_path).replace('repos = [', f'keys_file = "{bundle}"\nrepos = [', 1)
    placed = under(tmp_path / 'root', bundle)
    placed.parent.mkdir(parents=True)
    placed.write_text(BUNDLE, encoding='utf-8')
    steps = install(_config(tmp_path, table), tmp_path / 'root').next_steps
    (load,) = [step for step in steps if 'ai_lab.auth' in step]
    assert load.startswith('sudo -u forge-judge ')
    assert load.endswith(f'-I -m ai_lab.auth login --task pr-review --bundle - < {bundle}')
    owned = [step for step in steps if 'pr-review.toml' in step and step.startswith('chown')]
    assert owned == [f'chown root:root {bundle} && chmod 600 {bundle}'], 'root-only, never handed to the judge'
    assert not [step for step in steps if 'anthropic' in step.lower()], 'ai-lab routes say which provider'
    bare = install(_config(tmp_path, _app_table(tmp_path)), tmp_path / 'bare').next_steps
    (piped,) = [step for step in bare if 'ai_lab.auth' in step]
    assert piped.endswith('--bundle -  (the pr-review key bundle on stdin)')


@pytest.mark.parametrize('content', ['not = [toml', f'[other]{NL}a = 1{NL}'])
def test_a_root_load_refuses_a_keys_file_not_a_bundle_and_loads_one_not_yet_placed(
    tmp_path: Path, content: str
) -> None:
    """F-62e1a094ad3a: ``keys_file`` takes ``environment_file``'s one root-secret read; the bundle is never echoed.

    An ABSENT declared keys_file loads (not yet placed: ``secret place`` writes only a declared path, so the config
    declaring it must apply first). PLANTED CONTROL: a readable ``[keys]`` bundle is accepted, and a non-root load
    never reads the root-only file.
    """
    bundle = tmp_path / 'pr-review.toml'
    table = _app_table(tmp_path).replace('repos = [', f'keys_file = "{bundle.as_posix()}"{NL}repos = [', 1)
    path = tmp_path / 'supervise.toml'
    head = f'[ops]{NL}home = "{(tmp_path / "home").as_posix()}"{NL}python = "/p"{NL}'
    path.write_text(head + table, encoding='utf-8')
    assert load(path, environ={}, as_root=True).judge is not None  # absent: declared, not yet placed
    bundle.write_text(content, encoding='utf-8')
    why = 'not a key bundle'
    table = _app_table(tmp_path).replace('repos = [', f'keys_file = "{bundle.as_posix()}"{NL}repos = [', 1)
    path = tmp_path / 'supervise.toml'
    head = f'[ops]{NL}home = "{(tmp_path / "home").as_posix()}"{NL}python = "/p"{NL}'
    path.write_text(head + table, encoding='utf-8')
    with pytest.raises(ValueError, match=why) as refused:
        load(path, environ={}, as_root=True)
    assert 'not = [toml' not in str(refused.value)
    assert load(path, environ={}, as_root=False).judge is not None
    bundle.write_text(BUNDLE, encoding='utf-8')
    assert load(path, environ={}, as_root=True).judge is not None


def test_install_refuses_a_declared_keys_file_not_yet_placed(tmp_path: Path) -> None:
    """The order is config apply (declares it) -> secret place -> install; install names the placing door.

    PLANTED CONTROL: the same config installs once the bundle is placed.
    """
    root = tmp_path / 'root'
    table = _app_table(tmp_path).replace('repos = [', f'keys_file = "/etc/pr-review.toml"{NL}repos = [', 1)
    host = _config(tmp_path, table)
    with pytest.raises(ValueError, match=r'declared but not placed: place it with `secret place --path /etc/pr-'):
        install(host, root)
    assert not (root / 'etc' / 'systemd').exists(), 'refused before anything is written'
    (root / 'etc').mkdir(parents=True)
    (root / 'etc' / 'pr-review.toml').write_text(BUNDLE, encoding='utf-8')
    assert install(host, root).next_steps


def test_install_narrows_a_0644_keys_file_to_root_0600(tmp_path: Path) -> None:
    """F-62e1a094ad3a: a world-readable bundle is narrowed and root-owned, exactly as ``environment_file`` is."""
    root = tmp_path / 'root'
    bundle = root / 'etc' / 'pr-review.toml'
    bundle.parent.mkdir(parents=True)
    bundle.write_text(BUNDLE, encoding='utf-8')
    bundle.chmod(0o644)
    table = _app_table(tmp_path).replace('repos = [', f'keys_file = "/etc/pr-review.toml"{NL}repos = [', 1)
    seen: list[tuple[str, str | None, str | None]] = []

    def chown(path: Path, user: str | None, group: str | None) -> None:
        seen.append((path.name, user, group))

    install(_config(tmp_path, table), root, chown=chown)
    assert ('pr-review.toml', 'root', 'root') in seen
    if sys.platform != 'win32':
        assert bundle.stat().st_mode & 0o777 == 0o600


def test_install_renders_the_judges_machine_file_with_the_family_layer(tmp_path: Path) -> None:
    """The judge reads its review month through lab-commons' family layer: install renders that one table."""
    family = '[ops.judge.family]\nsource = "/srv/family-config"\nfile = "family.toml"\nmax_age = 172800\n'
    host = _config(tmp_path, _judge_table(tmp_path) + family)
    done = install(host, tmp_path / 'root')
    machine_home, under_home = default_layout()
    machine = tmp_path / 'root' / 'var/lib/judge' / machine_home / under_home
    rendered = tomllib.loads(machine.read_text(encoding='utf-8'))
    assert rendered == {'family': {'source': '/srv/family-config', 'file': 'family.toml', 'max_age': 172800}}
    chown = f'chown -R judge: /var/lib/judge/{machine_home}'
    assert chown in done.next_steps
    useradd = next(i for i, step in enumerate(done.next_steps) if 'useradd' in step)
    assert useradd < done.next_steps.index(chown)  # the account exists first


def test_no_family_renders_no_judge_machine_file(tmp_path: Path) -> None:
    install(_config(tmp_path, _judge_table(tmp_path)), tmp_path / 'root')
    assert not (tmp_path / 'root' / 'var/lib/judge' / default_layout()[0]).exists()


def test_a_family_with_no_source_is_refused_at_load(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='names no source'):
        _config(tmp_path, _judge_table(tmp_path) + '[ops.judge.family]\nfile = "family.toml"\n')
