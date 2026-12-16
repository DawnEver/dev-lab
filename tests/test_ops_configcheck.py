"""A config-source repository is checked by STRUCTURE: hosts load; the family file holds no local fact or secret."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import accounthost
from dev_lab.ops import config as opsconfig
from dev_lab.ops import configcheck, forgewrite
from dev_lab.ops.configcheck import check_family, check_host, needs_consent

HOST = """\
[ops]
home = "/var/lib/ops"
python = "/opt/dev-lab/.venv/bin/python"
environment_file = "/etc/dev-lab/alerts.env"
repos = ["https://forge.example/o/a.git"]

[ops.judge]
repos = ["https://forge.example/o/a.git"]
keys_file = "/etc/dev-lab/judge.keys"
user = "judge"
schedule = "*:0/5"

[ops.judge.tokens]
"forge.example" = "/etc/dev-lab/judge.token"
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding='utf-8')
    return path


def test_the_live_loader_refuses_a_host_file_off_its_host(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='environment_file'):
        opsconfig.load(_write(tmp_path, 'h.toml', HOST), environ={}, as_root=False)


def test_structure_only_skips_the_host_environment_and_secret_files(tmp_path: Path) -> None:
    loaded = opsconfig.load(_write(tmp_path, 'h.toml', HOST), environ={}, as_root=True, structure_only=True)
    assert loaded.judge is not None


def test_check_host_reports_a_structural_defect(tmp_path: Path) -> None:
    assert check_host(_write(tmp_path, 'ok.toml', HOST)) == []
    bad = HOST.replace(
        'repos = ["https://forge.example/o/a.git"]\n\n',
        'repos = ["https://forge.example/o/a.git", "https://forge.example/p/a.git"]\n\n',
        1,
    )
    assert any('twice' in found for found in check_host(_write(tmp_path, 'bad.toml', bad)))


@pytest.mark.parametrize(
    ('extra', 'named'),
    [
        ('[bogus_section]\nx = 1\n', 'bogus_section'),
        ('[alerts]\ncooldwon = 600\n', 'alerts.cooldwon'),
        ('[ops.bogus]\nx = 1\n', 'bogus'),
        ('[ops.judge.bogus]\nx = 1\n', 'bogus'),
    ],
)
def test_check_host_refuses_an_undeclared_table_or_key_by_name(tmp_path: Path, extra: str, named: str) -> None:
    assert check_host(_write(tmp_path, 'ok.toml', HOST + '\n[components.anything]\nenabled = true\n')) == []
    found = check_host(_write(tmp_path, 'bad.toml', HOST + '\n' + extra))
    assert len(found) == 1
    assert named in found[0]


def test_a_misspelt_ops_scalar_is_refused_at_load(tmp_path: Path) -> None:
    host = _write(tmp_path, 'h.toml', HOST.replace('[ops]\n', '[ops]\npyhton = "x"\n', 1))
    with pytest.raises(ValueError, match='python'):
        opsconfig.load(host, environ={}, as_root=False, structure_only=True)


@pytest.mark.parametrize('table', ['repos', 'writeroots', 'sync'])
def test_the_family_file_refuses_a_local_only_table(tmp_path: Path, table: str) -> None:
    found = check_family(_write(tmp_path, 'family.toml', f'[{table}]\nx = "y"\n'))
    assert any(table in line and 'local' in line for line in found)


def test_a_host_declares_its_writable_roots_and_a_forbidden_one_is_named(tmp_path: Path) -> None:
    """Ruling R8: every host file may declare [writeroots] allow; an entry no machine may allow is refused by name."""
    good = HOST + '\n[writeroots]\nallow = ["{repos}", "/srv/lab"]\n'
    assert check_host(_write(tmp_path, 'good.toml', good)) == []
    bad = HOST + '\n[writeroots]\nallow = ["{repos}", "/tmp"]\n'
    found = check_host(_write(tmp_path, 'bad.toml', bad))
    assert any("'/tmp' is refused" in line for line in found), found


def test_the_family_file_refuses_a_secret_value_and_admits_a_path(tmp_path: Path) -> None:
    ok = '[ai_lab.review]\ntoken_file = "/etc/dev-lab/review.token"\n'
    assert check_family(_write(tmp_path, 'ok.toml', ok)) == []
    bad = '[ai_lab.review]\napi_key = "sk-ant-abcdefabcdefabcdef"\n'
    found = check_family(_write(tmp_path, 'bad.toml', bad))
    assert any('ai_lab.review.api_key' in line for line in found)
    assert not any('sk-ant' in line for line in found)  # a refusal never repeats the value


def test_a_token_shaped_value_is_refused_under_any_name(tmp_path: Path) -> None:
    found = check_family(_write(tmp_path, 'f.toml', '[x]\nnote = "ghp_' + 'a' * 36 + '"\n'))
    assert any('x.note' in line for line in found)


def test_needs_consent_names_the_boundary_keys_a_change_touches() -> None:
    old = HOST
    assert needs_consent(old, old.replace('/opt/dev-lab', '/srv/dev-lab')) == ('ops.python',)
    assert needs_consent(old, old.replace('repos = ["https://forge.example/o/a.git"]\nkeys', 'repos = []\nkeys')) == ()
    assert needs_consent('', old)[0].startswith('ops.')


DEV_HOST = '[dev]\nhpc = []\nref = "integrate/main"\n'
SSH_ROUTES = '[ssh.jump]\n"node.example" = "bastion.example"\n\n[ssh.hold]\nceiling = "8 h"\nidle = "30 min"\n'


def test_a_dev_host_file_declares_its_ssh_routes(tmp_path: Path) -> None:
    assert check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n' + SSH_ROUTES)) == []


@pytest.mark.parametrize(
    ('extra', 'named'),
    [
        ('[ssh]\nbogus = 1\n', 'ssh.bogus'),
        ('[ssh.hold]\nmax_hour = 8\n', 'ssh.hold.max_hour'),
        ('[ssh.jump]\n"node.example" = 22\n', 'ssh.jump'),
        ('[ssh.jump]\n"node.example" = ""\n', 'ssh.jump'),
        ('[ssh]\njump = "bastion.example"\n', 'ssh.jump'),
        ('[ssh.hold]\nceiling = "8"\n', 'ssh.hold.ceiling = "8" is a bare number'),
        ('[ssh.hold]\nmax_hours = 8\n', 'max_hours = 8 is retired'),
    ],
)
def test_an_ssh_key_or_value_off_the_schema_is_refused(tmp_path: Path, extra: str, named: str) -> None:
    found = check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n' + extra))
    assert len(found) == 1, found
    assert named in found[0]


def test_a_host_key_or_its_unfilled_placeholder_is_declarable(tmp_path: Path) -> None:
    """SSH-HOST-KEY-DECLARED: the placeholder passes the check and is refused where the door uses it."""
    key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample'
    for value in (key, 'FILL-FROM-A-TRUSTED-SOURCE'):
        text = f'{DEV_HOST}\n[ssh.host_keys]\n"node.example" = "{value}"\n'
        assert check_host(_write(tmp_path, 'G.toml', text)) == []


def test_a_dev_host_file_carrying_serve_is_refused(tmp_path: Path) -> None:
    """A workstation never serves a merge's parts (user ruling 2026-11-16); PLANTED CONTROL: the same card without."""
    assert check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n' + SSH_ROUTES)) == []
    found = check_host(_write(tmp_path, 'W.toml', DEV_HOST + '\n' + SSH_ROUTES + '\n[serve]\nparts = "every"\n'))
    assert [line for line in found if line.startswith('W.toml: [serve] on a host that is no HPC account')]


APP_FAMILY = '[dev]\nref = "integrate/main"\napps = ["demo"]\n'
APP_TABLE = '[demo.core]\ncache_cap_gb = 10\n'


def test_a_family_declared_app_table_is_open_in_a_dev_host_file(tmp_path: Path) -> None:
    """[dev] apps (family-only) opens [<app>] for every host; PLANTED CONTROL: without it the table is refused."""
    host = DEV_HOST.replace('ref = "integrate/main"\n', '') + '\n' + APP_TABLE
    family = _write(tmp_path, 'family.toml', APP_FAMILY)
    assert check_host(_write(tmp_path, 'G.toml', host), family) == []
    bare = _write(tmp_path, 'bare.toml', '[dev]\nref = "integrate/main"\n')
    assert [line for line in check_host(_write(tmp_path, 'H.toml', host), bare) if 'demo is not a declared key' in line]


def test_apps_is_a_family_fact_never_a_host_one(tmp_path: Path) -> None:
    family = _write(tmp_path, 'family.toml', APP_FAMILY)
    found = check_host(_write(tmp_path, 'G.toml', '[dev]\nhpc = []\napps = ["demo"]\n'), family)
    assert [line for line in found if 'apps' in line and 'family' in line], found


def test_a_family_declared_app_table_is_open_in_an_account_file() -> None:
    """The same opening reaches an HPC account file; PLANTED CONTROL: an undeclared app stays refused."""
    host = {'deploy': {'host': 'login01'}, 'demo': {'core': {'cache_cap_gb': 10}}}
    opened = {'dev': {'apps': ['demo']}}
    assert not [
        line for line in accounthost.check(Path('c-u.toml'), host, opened) if 'demo is not an account table' in line
    ]
    assert [line for line in accounthost.check(Path('c-u.toml'), host, {}) if 'demo is not an account table' in line]


FORGE_HOST = """\
[ops]
home = "/var/lib/ops"
python = "/opt/dev-lab/.venv/bin/python"

[ops.caddy]
sites = ["forge.example"]
allow = ["127.0.0.1/32"]

[ops.forge]
api = "http://127.0.0.1:3000"
admin = "site-admin"
repos = ["o/a", "o/b"]

[ops.forge.accounts.reader]
role = "read"
"""
FORGE_FAMILY = """\
[family_repos]
a = { remote = "https://forge.example/o/a.git", branch = "main" }
b = { remote = "https://forge.example/o/b.git", branch = "main" }
c = { remote = "https://github.com/x/c.git", branch = "main" }
"""


def test_the_forge_repos_are_the_family_repos_on_that_forge(tmp_path: Path) -> None:
    host, family = _write(tmp_path, 'f.toml', FORGE_HOST), _write(tmp_path, 'family.toml', FORGE_FAMILY)
    assert check_host(host, family) == []


@pytest.mark.parametrize(
    ('family', 'named'),
    [
        (FORGE_FAMILY + 'd = { remote = "https://forge.example/o/d.git", branch = "main" }\n', "missing ['o/d']"),
        (FORGE_FAMILY.replace('o/b.git', 'o/z.git'), "extra ['o/b']"),
    ],
)
def test_forge_repos_off_the_family_are_refused(tmp_path: Path, family: str, named: str) -> None:
    """Planted control: the forge's set is derived from [family_repos]; a repo either side lacks is named."""
    found = check_host(_write(tmp_path, 'f.toml', FORGE_HOST), _write(tmp_path, 'family.toml', family))
    assert [line for line in found if '[ops.forge] repos' in line and named in line], found


def test_an_account_file_may_declare_its_priority() -> None:
    """``[priority]`` (whose jobs the account serves first) is an account fact (hosts-config #73, user 2026-11-20).

    PLANTED CONTROL: an undeclared table is still refused.
    """
    host = {'deploy': {'host': 'login01'}, 'priority': {'logins': ['someone']}, 'nonsense': {}}
    found = accounthost.check(Path('c-u.toml'), host, {})
    assert not [line for line in found if 'priority is not an account table' in line], found
    assert [line for line in found if 'nonsense is not an account table' in line], found


REACH = '[storage.reach.results]\ncredentials_file = "~/.secrets/results"\n'


def test_a_host_file_declares_which_storage_remote_it_reaches(tmp_path: Path) -> None:
    """[storage.reach] is the host's own fact (lab_commons.storage); PLANTED CONTROL: an unknown table stays refused."""
    family = _write(tmp_path, 'family.toml', '[dev]\nref = "integrate/main"\n')
    host = DEV_HOST.replace('ref = "integrate/main"\n', '')
    assert check_host(_write(tmp_path, 'G.toml', host + '\n' + REACH), family) == []
    found = check_host(_write(tmp_path, 'H.toml', host + '\n[nope]\nx = 1\n'), family)
    assert [line for line in found if 'nope is not a declared key' in line]


def test_an_account_file_declares_which_storage_remote_it_reaches() -> None:
    host = {'deploy': {'host': 'login01'}, 'storage': {'reach': {'results': {'credentials_file': '~/.secrets/r'}}}}
    assert not [line for line in accounthost.check(Path('c-u.toml'), host, {}) if 'storage' in line]


def test_a_non_serving_account_declaring_a_schedule_is_refused() -> None:
    """SCHEDULER-ONLY-FOR-SERVING, at the declaration: ``[schedule]`` (the tick period) is serving baggage elsewhere.

    Measured 2026-11-20: every Ada research account file carried a ``[schedule]`` tick period (then
    ``tick_minutes = 15``, now ``tick = "15 min"``).
    PLANTED CONTROL: the same table on a verification account is admitted.
    """

    def family(role: str) -> dict[str, object]:
        return {'hpc': {'grant': [{'cluster': 'c', 'user': 'u', 'role': role, 'slurm_account': 'a'}]}}

    host = {'deploy': {'host': 'login01'}, 'schedule': {'tick': '15 min'}}
    refused = accounthost.check(Path('c-u.toml'), host, family('research'))
    assert [line for line in refused if '[schedule]' in line and 'SCHEDULER-ONLY-FOR-SERVING' in line], refused
    admitted = accounthost.check(Path('c-u.toml'), host, family('verification'))
    assert not [line for line in admitted if '[schedule]' in line], admitted


def test_a_verification_account_may_declare_any_capability() -> None:
    """An HPC account is general (user ruling 2026-12-06): a verification account holds what a research one does.

    D510 (no vendor program inside a forge test run there) is the serve's refusal (``forgeservedeclared.in_house``).
    PLANTED CONTROL: before the ruling each row below was refused on a verification account.
    """

    def family(role: str) -> dict[str, object]:
        return {'hpc': {'grant': [{'cluster': 'c', 'user': 'u', 'role': role, 'slurm_account': 'a'}]}}

    host = {
        'deploy': {'host': 'login01'},
        'capabilities': {'mapdl': {}},
        'dev': {'vendors': {'openfoam': {'seats': 'unlimited'}}},
    }
    for role in ('verification', 'research'):
        found = accounthost.check(Path('c-u.toml'), host, family(role))
        assert not [line for line in found if 'capabilities' in line or 'dev' in line], found


def test_an_account_seat_lives_under_dev_vendors_and_a_capabilities_seat_is_refused() -> None:
    """D249 (4): an account declares its seats as a development host does; the old spelling is refused by name.

    PLANTED CONTROL: ``[capabilities.<v>] seats`` on an account was admitted before the ruling.
    """
    family = {'hpc': {'grant': [{'cluster': 'c', 'user': 'u', 'role': 'research', 'slurm_account': 'a'}]}}
    seated = {'deploy': {'host': 'login01'}, 'dev': {'vendors': {'mapdl': {'seats': 4}}}}
    assert accounthost.is_account(seated), 'a [dev] holding only vendors is still an account'
    assert not accounthost.is_dev_machine(seated)
    assert not accounthost.is_account({'deploy': {'host': 'h'}, 'dev': {'hpc': ['research']}}), 'a machine'
    assert not [line for line in accounthost.check(Path('c-u.toml'), seated, family) if 'seat' in line]
    old = {'deploy': {'host': 'login01'}, 'capabilities': {'mapdl': {'seats': 4}}}
    (line,) = [line for line in accounthost.check(Path('c-u.toml'), old, family) if 'seats' in line]
    assert '[capabilities.mapdl] seats is a software seat read from [dev.vendors.<vendor>] only' in line, line
    assert 'move it to [dev.vendors.mapdl] seats' in line, line
    other = {'deploy': {'host': 'login01'}, 'dev': {'vendors': {}, 'channels': {}}}
    assert not accounthost.is_account(other), 'any other [dev] table makes a development machine'


def test_a_storage_remote_judges_its_keys_by_its_own_secret_keys(tmp_path: Path) -> None:
    """A remote's ``secret_keys`` is the one source of which of its keys are secret (hosts-config family.toml, D95).

    Measured 2026-11-21: the declared public ``access_key_id`` (40 hex) was refused by the token-shape heuristic.
    PLANTED CONTROL: a key the remote lists in ``secret_keys`` holding a value is still refused.
    """
    remote = (
        '[storage.remotes.r]\ntype = "s3"\naccess_key_id = "' + 'a' * 40 + '"\nsecret_keys = ["secret_access_key"]\n'
    )
    assert check_family(_write(tmp_path, 'ok.toml', remote)) == []
    found = check_family(_write(tmp_path, 'bad.toml', remote + 'secret_access_key = "plain"\n'))
    assert [line for line in found if 'storage.remotes.r.secret_access_key holds a secret value' in line], found


def test_an_account_file_takes_its_root_from_the_family_cluster() -> None:
    """An account file states no root; its cluster's ``[hpc.clusters.<c>] root`` is it (dev-lab #878).

    Measured 2026-11-21: configcheck refused "no root declared" on every account file of a family declaring the root.
    PLANTED CONTROL: a family whose cluster declares no root still refuses.
    """
    host = {'deploy': {'host': 'login01', 'repos': [{'name': 'r', 'url': 'https://x/r.git', 'ref': 'main'}]}}
    grant = [{'cluster': 'c', 'user': 'u', 'role': 'research', 'slurm_account': 'a'}]

    def family(cluster: dict[str, str]) -> dict[str, object]:
        return {'hpc': {'clusters': {'c': cluster}, 'grant': grant}}

    def rootless(found: list[str]) -> list[str]:
        return [line for line in found if 'no root declared' in line]

    path = Path('c-u.toml')
    assert not rootless(accounthost.check(path, host, family({'root': '/fs/{user}/lab'})))
    assert rootless(accounthost.check(path, host, family({})))


BUDGET = '[test_budget]\ntest = "10 min"\n'


def test_a_dev_host_file_declares_its_test_budget(tmp_path: Path) -> None:
    """``[test_budget]`` is a machine table (dev_lab.dev.testcost); PLANTED CONTROL: a malformed one is refused."""
    assert check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n' + BUDGET)) == []
    found = check_host(_write(tmp_path, 'H.toml', DEV_HOST + '\n' + BUDGET.replace('10 min', '0 min')))
    assert [line for line in found if line.startswith('H.toml: [test_budget] test') and 'positive' in line], found


def test_an_account_file_declares_its_test_budget() -> None:
    """The tests executor is an account: its budget is its own fact. PLANTED CONTROL: a malformed one is refused."""
    host = {'deploy': {'host': 'login01'}, 'test_budget': {'test': '2 h'}}
    assert not [line for line in accounthost.check(Path('c-u.toml'), host, {}) if 'test_budget' in line]
    host['test_budget'] = {'test': '-1 h'}
    found = accounthost.check(Path('c-u.toml'), host, {})
    assert [line for line in found if '[test_budget] test' in line and 'positive' in line], found


@pytest.mark.parametrize('key', ['test_seconds', 'gpus'])
def test_an_undeclared_test_budget_key_is_refused_naming_the_declared_ones(tmp_path: Path, key: str) -> None:
    found = check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n' + BUDGET + f'{key} = 1\n'))
    assert [line for line in found if f'[test_budget] {key}' in line and 'only test' in line], found


def test_an_undeclared_machine_table_names_the_declared_ones_and_where_to_open_one(tmp_path: Path) -> None:
    """EVERY WALL TEACHES: the refusal names the tables a host file may declare and the list that opens one."""
    found = check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n[nope]\nx = 1\n'))
    line = next(line for line in found if 'nope is not a declared key' in line)
    assert 'test_budget' in line, line
    assert 'devschema.MACHINE_TABLES' in line, line


def test_an_undeclared_account_table_names_the_declared_ones_and_where_to_open_one() -> None:
    found = accounthost.check(Path('c-u.toml'), {'deploy': {'host': 'login01'}, 'nonsense': {}}, {})
    line = next(line for line in found if 'nonsense is not an account table' in line)
    assert 'test_budget' in line, line
    assert 'accounthost.TABLES' in line, line


ORACLEGC = '[oraclegc.repos.frozen]\nroots = [{ glob = "cases/**/*.toml", key = "sha256" }]\n'


def test_the_family_file_admits_an_oraclegc_root_declaration(tmp_path: Path) -> None:
    """PLANTED CONTROL beside it: a malformed entry is refused by name."""
    assert check_family(_write(tmp_path, 'family.toml', ORACLEGC)) == []
    bad = ORACLEGC.replace(', key = "sha256"', '')
    assert [line for line in check_family(_write(tmp_path, 'bad.toml', bad)) if '[oraclegc.repos] frozen' in line]
    stray = '[oraclegc]\nroots = []\n'
    assert [line for line in check_family(_write(tmp_path, 'stray.toml', stray)) if '[oraclegc]' in line]


def test_an_oraclegc_root_declaration_is_family_only(tmp_path: Path) -> None:
    found = check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n' + ORACLEGC))
    want = 'G.toml: [oraclegc] is a family fact (the GC root set is the same on every machine); it lives in family.toml'
    assert found == [want]


def _writer(row: str) -> str:
    return FORGE_HOST + f'\n[ops.forge.accounts.agent]\nrole = "write"\n{row}'


@pytest.mark.parametrize(
    ('row', 'named'),
    [
        ('repos = ["o/a"]\n', "[ops.forge.accounts.agent] repos omits ['o/b']"),
        ('repos = ["o/a"]\nwithheld = ["o/z"]\n', "withheld names ['o/z'], no [ops.forge] repos"),
        ('repos = ["o/a"]\nwithheld = ["o/a", "o/b"]\n', "withheld names ['o/a'], which its repos grant"),
    ],
)
def test_a_write_account_omitting_a_forge_repo_is_refused_naming_it(tmp_path: Path, row: str, named: str) -> None:
    """Planted: a write account works on, and reads the CI of, every forge repo; a gap is named with its line."""
    found = check_host(_write(tmp_path, 'f.toml', _writer(row)), _write(tmp_path, 'family.toml', FORGE_FAMILY))
    assert [line for line in found if named in line], found


def test_the_refusal_names_the_line_that_closes_the_gap(tmp_path: Path) -> None:
    found = check_host(
        _write(tmp_path, 'f.toml', _writer('repos = ["o/a"]\n')), _write(tmp_path, 'family.toml', FORGE_FAMILY)
    )
    assert [line for line in found if 'drop its repos line' in line and 'withheld = ["o/b"]' in line], found


@pytest.mark.parametrize('row', ['', 'withheld = ["o/b"]\n'])
def test_a_write_account_covering_every_forge_repo_or_withholding_by_name_passes(tmp_path: Path, row: str) -> None:
    """Control: the whole set (no repos), or a gap withheld BY NAME, is admitted."""
    assert check_host(_write(tmp_path, 'f.toml', _writer(row)), _write(tmp_path, 'family.toml', FORGE_FAMILY)) == []


def test_a_read_account_may_hold_a_subset() -> None:
    """Control: only a write account works on the repos; a reader's subset is its own business."""
    assert forgewrite.write_gaps({'repos': ['o/a', 'o/b'], 'accounts': {'r': {'role': 'read', 'repos': ['o/a']}}}) == []


REPO_FAMILY = {
    'family_repos': {'kit': {'remote': 'https://forge.example/o/kit.git', 'branch': 'integrate/main'}},
    'hpc': {
        'clusters': {'c': {'root': '/fs/{user}/lab'}},
        'grant': [{'cluster': 'c', 'user': 'u', 'role': 'research'}],
    },
}


def _account(row: dict[str, object]) -> dict[str, object]:
    return {'deploy': {'host': 'login01', 'repos': [row]}}


def test_an_account_repo_row_naming_a_family_repo_takes_its_remote_and_branch() -> None:
    """A ``[deploy] repos`` row names a ``[family_repos]`` row; its url and ref are the family's (hosts-config #44)."""
    assert accounthost.check(Path('c-u.toml'), _account({'name': 'kit'}), REPO_FAMILY) == []
    resolved = accounthost.resolved_repos({'repos': [{'name': 'kit', 'verify': ['tests/*']}]}, REPO_FAMILY)
    want = {'name': 'kit', 'url': 'https://forge.example/o/kit.git', 'ref': 'integrate/main', 'verify': ['tests/*']}
    assert resolved == [want]
    assert list(resolved[0]) == ['name', 'url', 'ref', 'verify']  # the render's row order is the stated one


@pytest.mark.parametrize(
    ('row', 'named'),
    [
        ({'name': 'kit', 'url': 'https://forge.example/o/kit.git'}, 'deploy.repos kit url restates [family_repos] kit'),
        ({'name': 'kit', 'ref': 'integrate/main'}, 'deploy.repos kit ref restates [family_repos] kit'),
    ],
)
def test_an_account_repo_row_restating_its_family_row_is_refused(row: dict[str, object], named: str) -> None:
    """Planted: a url or ref equal to the family row's is a second copy of one fact; the refusal names the line."""
    found = accounthost.check(Path('c-u.toml'), _account(row), REPO_FAMILY)
    assert [line for line in found if named in line and 'drop it' in line], found


def test_an_account_repo_row_may_follow_another_ref_than_the_family_branch() -> None:
    """Control: a ref the family row does not hold is the account's own fact, kept (an override, not a copy)."""
    assert accounthost.check(Path('c-u.toml'), _account({'name': 'kit', 'ref': 'main'}), REPO_FAMILY) == []


def test_an_account_repo_row_naming_no_family_repo_and_no_url_is_refused_by_name() -> None:
    """Planted: a row the family cannot complete names the repo and both doors."""
    found = accounthost.check(Path('c-u.toml'), _account({'name': 'stray'}), REPO_FAMILY)
    assert [line for line in found if 'stray' in line and '[family_repos]' in line and 'url' in line], found


def test_a_forge_account_restating_the_forge_set_less_its_withheld_is_refused(tmp_path: Path) -> None:
    """Planted: ``repos`` equal to what the login holds without it is a restated fact; the refusal names the line."""
    host = _writer('repos = ["o/a"]\nwithheld = ["o/b"]\n')
    found = check_host(_write(tmp_path, 'f.toml', host), _write(tmp_path, 'family.toml', FORGE_FAMILY))
    assert [line for line in found if '[ops.forge.accounts.agent] repos restates' in line and 'drop' in line], found


def test_an_allocation_in_any_host_file_is_refused_naming_the_task_door(tmp_path: Path) -> None:
    """CONFIG-IS-ACCESS-TASK-IS-ALLOCATION: dev, account and server files alike; the door, not "undeclared"."""
    door = 'python -m dev_lab.dev.task allocate <task> <host> <account|software>'
    dev = check_host(_write(tmp_path, 'G.toml', DEV_HOST + '\n[capabilities.jmag]\nfor = "wdg"\n'))
    server = check_host(_write(tmp_path, 'srv.toml', HOST + '\n[allocation]\nWS2 = "jmag"\n'))
    for lines in (dev, server):
        assert [line for line in lines if door in line], lines
        assert not [line for line in lines if 'not a declared key' in line], lines
    account = accounthost.check(Path('ada-u.toml'), {'deploy': {'host': 'h'}, 'scenario': {}}, {})
    assert not [line for line in account if 'scenario is not an account table' in line]


def test_a_value_naming_an_open_task_is_refused(tmp_path: Path) -> None:
    host = _write(tmp_path, 'G.toml', DEV_HOST + 'os = "linux wdg-optimization"\n')
    assert configcheck.check_slugs([host], ['wdg-optimization'])[0].startswith(
        "G.toml: dev.os names the open task 'wdg-optimization'"
    )


def test_a_host_declaring_the_alert_digest_time_passes(tmp_path: Path) -> None:
    """``[alerts] digest_at`` (D191) is a supervise DEFAULTS key; PLANTED CONTROL: an undeclared key is refused."""
    assert check_host(_write(tmp_path, 'ok.toml', HOST + '\n[alerts]\ndigest_at = "06:30 UTC"\n')) == []
    found = check_host(_write(tmp_path, 'bad.toml', HOST + '\n[alerts]\ndigest_hour = 6\n'))
    assert [line for line in found if 'digest_hour is not a declared key' in line], found
