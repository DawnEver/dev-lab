"""An undeclared machine renders the family default and is refused write and HPC doors by name; bridge.hpc renders."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from lab_commons import config as machineconfig
from lab_commons import storage
from lab_commons.hpc.grants import AccessRefused
from lab_commons.storage import StorageError

from dev_lab.dev import devcredential, devdeclared, devhost, devprofile, devschema, tomlleaves
from dev_lab.dev.hpcaccount import division
from dev_lab.ops.configcheck import check_family, check_host

FAMILY = """\
[dev]
ref = "integrate/main"
forges = { "forge.example" = ["dev-user"] }
bridge = { hpc = { cadence = "6 h" } }

[dev.default]
forges = {}
hpc = []
hooks = "warn"

[hpc]
session_reach = { lead = ["verification"] }
"""

HOST = '[dev]\nhpc = ["research"]\nos = "windows"\n'
#: The machine's dev-lab checkout, the local fact the bridge interpreter derives from (#782, D96).
LIVE = {'repos': {'dev-lab': '/opt/dev-lab'}}
#: The derived bridge interpreter per declared os: the checkout's ``.venv`` pointer, never resolved.
BRIDGE = {'ws': '/opt/dev-lab/.venv/Scripts/python.exe', 'stranger': '/opt/dev-lab/.venv/bin/python'}


def _clone(tmp_path: Path, family: str = FAMILY) -> Path:
    clone = tmp_path / 'config-source'
    (clone / 'hosts').mkdir(parents=True)
    (clone / 'family.toml').write_text(family, encoding='utf-8')
    (clone / 'hosts' / 'ws.toml').write_text(HOST, encoding='utf-8')
    return clone


def test_an_unknown_hostname_renders_the_default_stamped_unmanaged(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    rendered = tomllib.loads(devhost.render(clone, 'stranger', LIVE))
    assert rendered['devhost']['unmanaged'] == 'stranger'
    assert rendered['devhost']['hooks'] == 'warn'
    assert rendered['hpc']['reach'] == [], 'the default reaches no HPC role'
    assert 'capabilities' not in rendered, 'the default holds no vendor seat'
    dev = devdeclared.declared(clone / 'hosts' / 'stranger.toml', clone / 'family.toml')
    assert dev['forges'] == {}, "the default REPLACES the family's forges: no write account"


def test_a_declared_host_is_unaffected(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    rendered = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    assert 'unmanaged' not in rendered['devhost']
    assert 'hooks' not in rendered['devhost']
    assert rendered['hpc']['reach'] == ['research']
    assert devprofile.refusal(rendered, 'an HPC action') is None
    notice = devhost.notice({**rendered, 'devhost': {**rendered['devhost'], 'unmanaged': 'ws'}})
    assert notice is not None
    assert notice.startswith('HOST-CONFIG FIRST: this machine is UNMANAGED'), (
        'the session start names the enrollment door first on an unmanaged machine'
    )


def test_bridge_hpc_renders_on_every_dev_machine_from_the_family(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = _clone(tmp_path)
    monkeypatch.setattr(devprofile, 'current_os_name', lambda: 'posix')  # 'stranger' declares no os: its renderer's
    for host in ('ws', 'stranger'):
        hpc = tomllib.loads(devhost.render(clone, host, LIVE))['bridge']['hpc']
        assert hpc['command'] == [BRIDGE[host], *devprofile.HPC_READ_DOOR]
        assert hpc['cadence'] == '6 h'


def test_the_bridge_interpreter_is_derived_from_the_dev_lab_checkout_never_the_renderers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#782, D96: two renders from different interpreters agree byte for byte; no checkout is refused by name.

    PLANTED CONTROL: the same family and host with no ``[repos] dev-lab`` is refused, naming the local door.
    """
    clone = _clone(tmp_path)
    renders = []
    for caller in ('/wt/a/.venvs/x/python', '/wt/b/.venv/python'):
        monkeypatch.setattr(devprofile, 'running_interpreter', lambda caller=caller: caller)
        renders.append(devhost.render(clone, 'ws', LIVE))
    assert renders[0] == renders[1]
    with pytest.raises(ValueError, match=r'local set repos\.dev-lab'):
        devhost.render(clone, 'ws', {})


def test_drift_names_an_unrenderable_machine_file_never_crashes(tmp_path: Path) -> None:
    """2026-11-20: ``devhost drift`` crashed on the bridge interpreter's refusal; it is one line naming the door.

    PLANTED CONTROL: the same machine with its dev-lab checkout set drifts on no render line.
    """
    clone = _clone(tmp_path)
    own = {'devhost': {'host': 'ws', 'source': str(clone)}}
    found = devhost.drift(own)
    assert found[0].startswith('the machine file cannot be rendered:'), found
    assert 'local set repos.dev-lab' in found[0]
    healed = devhost.drift({**own, **LIVE})
    assert not any('cannot be rendered' in line for line in healed), healed


def test_without_a_declared_default_an_unknown_host_is_refused_by_name(tmp_path: Path) -> None:
    clone = _clone(tmp_path, FAMILY.replace('[dev.default]\nforges = {}\nhpc = []\nhooks = "warn"\n', ''))
    with pytest.raises(LookupError, match=r'\[dev.default\]'):
        devhost.render(clone, 'stranger', LIVE)


def test_the_unmanaged_machine_is_refused_write_and_hpc_naming_the_enrollment_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live = tomllib.loads(devhost.render(_clone(tmp_path), 'stranger', LIVE))
    monkeypatch.setattr(division.config, 'machine', lambda: live)
    with pytest.raises(AccessRefused, match=r'declare hosts/stranger\.toml .* render --host stranger'):
        division.reached_machine()
    monkeypatch.setattr(devcredential.machineconfig, 'machine', lambda: live)
    code = devcredential.main(['--login', 'dev-user', '--forge-config', str(tmp_path / 'absent.toml')])
    assert code == 2
    assert 'hosts/stranger.toml' in capsys.readouterr().out


def test_the_family_default_and_bridge_are_checked(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    assert check_family(clone / 'family.toml') == []
    assert check_host(clone / 'hosts' / 'ws.toml', clone / 'family.toml') == []
    bad = FAMILY.replace('hooks = "warn"', 'hooks = "off"').replace('cadence = "6 h"', 'cadence = "30 min"')
    found = devschema.check_family(tomllib.loads(bad))
    assert any('default.hooks' in line for line in found), found
    assert any('cadence = "30 min" must be 1 h..168 h' in line for line in found), found
    bare = devschema.check_family(tomllib.loads(FAMILY.replace('cadence = "6 h"', 'cadence = 6')))
    assert any('bridge.hpc.cadence = 6 is a bare number' in line for line in bare), bare
    old = devschema.check_family(tomllib.loads(FAMILY.replace('cadence = "6 h"', 'cadence_hours = 6')))
    assert any('cadence_hours = 6 is retired' in line and 'write cadence = "6 h"' in line for line in old), old
    assert devschema.check({'dev': {'default': {}}}, tomllib.loads(FAMILY)), 'a host may not declare the default'


def test_the_enrollment_door_names_the_config_sources_own_checkout_loop() -> None:
    """#745: a proposal runs IN the config source's checkout, so its own hooks and forge judge it."""
    text = devprofile.enrollment('WSX')
    assert 'own checkout' in text
    assert 'worktree add' in text
    assert 'forge pr create` FROM that worktree' in text
    # the control: the render door is still named last
    assert text.rstrip().endswith('render --host WSX --write')


def test_local_set_heals_the_missing_checkout_the_bridge_refusal_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Measured 2026-11-20: a refusal's door refused itself; the door it names now sets the key it names.

    PLANTED CONTROL: render with the checkout still unset is refused by name and writes nothing.
    """
    clone = _clone(tmp_path)
    rendered = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    rendered.pop('repos')
    rendered.pop('bridge')
    machine = tmp_path / 'machine.toml'
    machine.write_text(devhost.dumps(rendered), encoding='utf-8')
    before = machine.read_text(encoding='utf-8')
    backups = str(tmp_path / 'b')
    code = devhost.main(['--machine', str(machine), 'render', '--write', '--backups', backups])
    assert code == 2, 'a render missing the local checkout is refused, never a traceback'
    assert 'local set repos.dev-lab' in capsys.readouterr().err
    assert machine.read_text(encoding='utf-8') == before, 'a refused render writes nothing'
    checkout = (tmp_path / 'dev-lab').as_posix()
    code = devhost.main(['--machine', str(machine), 'local', 'set', 'repos.dev-lab', checkout, '--backups', backups])
    assert code == 0, 'the door the refusal names sets the key it names'
    healed = tomllib.loads(machine.read_text(encoding='utf-8'))
    assert healed['bridge']['hpc']['command'][0] == f'{checkout}/.venv/Scripts/python.exe'


def test_the_render_never_copies_a_family_only_storage_fact(tmp_path: Path) -> None:
    """The render never copies the family's [storage] remotes; it names the [family] source the reader uses.

    Measured 2026-11-20: the copy was refused by the storage reader ("a family fact"), so every pre-push failed.

    PLANTED CONTROL: the same remotes in a machine file are refused by the reader.
    """
    family_text = FAMILY + (
        '\n[storage.remotes.store-x]\ntype = "s3"\nendpoint = "https://store.example"\n'
        'secret_keys = ["secret_access_key"]\n'
    )
    host_text = HOST + '\n[storage.reach.store-x]\ncredentials_file = "/secrets/store-x"\n'
    clone = _clone(tmp_path, family_text)
    (clone / 'hosts' / 'ws.toml').write_text(host_text, encoding='utf-8')
    rendered = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    assert 'remotes' not in rendered.get('storage', {}), 'a family-only fact stays in the family file'
    assert rendered['storage']['reach'] == {'store-x': {'credentials_file': '/secrets/store-x'}}
    family = tomllib.loads(family_text)
    assert rendered['family'] == {'source': clone.resolve().as_posix()}
    assert [remote.name for remote in storage.declared(rendered, family).reach] == ['store-x']
    with pytest.raises(StorageError, match='family fact'):
        storage.declared(
            {**rendered, 'storage': {**rendered['storage'], 'remotes': family['storage']['remotes']}}, family
        )


def test_the_render_restates_no_family_leaf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With [family] source declared, the machine file holds no leaf the family file holds (one rule, every table).

    Measured 2026-11-20: after [storage] remotes, the render still copied [breakglass] endpoint and the reader
    refused it ("restates a key the family layer holds"). An older render's copy in the live file is dropped too.

    PLANTED CONTROL: the reader's own restatement check refuses the old copy the render no longer writes.
    """
    family_text = FAMILY + '\n[breakglass]\nendpoint = "bg@forge.example"\n'
    clone = _clone(tmp_path, family_text)
    stale = {**LIVE, 'breakglass': {'endpoint': 'bg@forge.example'}}
    rendered = tomllib.loads(devhost.render(clone, 'ws', stale))
    family = {k: v for k, v in tomllib.loads(family_text).items() if k != 'dev'}
    restated = sorted(set(tomlleaves.leaves(rendered)) & set(tomlleaves.leaves(family)))
    assert restated == [], f'the render restates family leaves {restated}'
    assert rendered['family'] == {'source': clone.resolve().as_posix()}
    monkeypatch.setattr(machineconfig, 'family', lambda: family)
    monkeypatch.setattr(machineconfig, 'machine', lambda: rendered)
    assert machineconfig.section('breakglass') == family['breakglass'], 'the reader takes it from the family file'
    monkeypatch.setattr(machineconfig, 'machine', lambda: stale)
    with pytest.raises(ValueError, match='restates a key the family layer holds'):
        machineconfig.section('breakglass')


def test_a_host_value_for_a_family_leaf_is_refused_by_name(tmp_path: Path) -> None:
    """A host giving a family leaf another value is refused at render, naming the family file -- never silently lost."""
    clone = _clone(tmp_path, FAMILY + '\n[breakglass]\nendpoint = "bg@forge.example"\n')
    (clone / 'hosts' / 'ws.toml').write_text(
        HOST + '\n[breakglass]\nendpoint = "other@forge.example"\n', encoding='utf-8'
    )
    with pytest.raises(ValueError, match=r'\[breakglass\]\.endpoint.*family file'):
        devhost.render(clone, 'ws', LIVE)


@pytest.mark.parametrize(
    ('declared', 'renderer', 'spelled'),
    [
        ('windows', 'posix', '/opt/dev-lab/.venv/Scripts/python.exe'),
        ('Windows', 'posix', '/opt/dev-lab/.venv/Scripts/python.exe'),
        ('linux', 'nt', '/opt/dev-lab/.venv/bin/python'),
        ('', 'nt', '/opt/dev-lab/.venv/Scripts/python.exe'),
        ('', 'posix', '/opt/dev-lab/.venv/bin/python'),
    ],
)
def test_the_bridge_interpreter_is_spelled_for_the_host_s_platform(
    declared: str, renderer: str, spelled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-11-22: an unmanaged Windows machine rendered ``.venv/bin/python``; an undeclared os is the renderer's.

    PLANTED CONTROL: the same render for a Windows and a POSIX host gives the two spellings, either way round.
    """
    monkeypatch.setattr(devprofile, 'current_os_name', lambda: renderer)
    assert devprofile.bridge_python(LIVE, declared) == spelled


#: A host class written once (user ruling 2026-12-06): the vendors, capabilities and writable roots its hosts repeat.
PROFILED = (
    FAMILY
    + """
[profiles.strong.dev.vendors.jmag]
seats = 4
version = "25.2"
in_use = { process = ["jam.exe"] }

[profiles.strong.capabilities.workstation]

[profiles.strong.writeroots]
allow = ["{repos}"]
"""
)


def test_a_host_names_its_profile_and_renders_its_tables_under_its_own(tmp_path: Path) -> None:
    clone = _clone(tmp_path, PROFILED)
    (clone / 'hosts' / 'ws.toml').write_text(
        'profile = "strong"\n'
        + HOST
        + '[dev.vendors.jmag]\nhome = "C:/JMAG"\n\n[dev.vendors.plecs]\nseats = 1\nhome = "C:/plecs"\n',
        encoding='utf-8',
    )
    rendered = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    assert rendered['capabilities']['jmag'] == {'seats': 4, 'in_use': {'process': ['jam.exe']}}
    assert rendered['capabilities']['plecs'] == {'seats': 1}, 'an extra of the host renders beside its profile'
    assert rendered['capabilities']['workstation'] == {}
    assert rendered['writeroots'] == {'allow': ['{repos}']}
    assert 'profile' not in rendered, 'the profile is a source, never a machine fact'
    assert 'profiles' not in rendered
    dev = devdeclared.declared(clone / 'hosts' / 'ws.toml', clone / 'family.toml')
    assert dev['vendors']['jmag'] == {
        'seats': 4, 'version': '25.2', 'in_use': {'process': ['jam.exe']}, 'home': 'C:/JMAG',
    }  # fmt: skip
    assert check_family(clone / 'family.toml') == []
    assert check_host(clone / 'hosts' / 'ws.toml', clone / 'family.toml') == []


def test_a_host_restating_its_profile_or_naming_none_is_refused(tmp_path: Path) -> None:
    """PLANTED CONTROL: one fact, one place -- a profile leaf in the host file, even equal, is refused by name."""
    clone = _clone(tmp_path, PROFILED)
    host = clone / 'hosts' / 'ws.toml'
    host.write_text('profile = "strong"\n' + HOST + '[dev.vendors.jmag]\nseats = 4\n', encoding='utf-8')
    (line,) = check_host(host, clone / 'family.toml')
    assert 'dev.vendors.jmag.seats restates profile "strong"' in line, line
    with pytest.raises(ValueError, match='restates profile'):
        devhost.render(clone, 'ws', LIVE)
    host.write_text('profile = "weak"\n' + HOST, encoding='utf-8')
    (line,) = check_host(host, clone / 'family.toml')
    assert 'profile names "weak", no family.toml [profiles.weak] (declared: strong)' in line, line


def test_a_profile_holds_only_the_tables_a_host_class_shares(tmp_path: Path) -> None:
    clone = _clone(tmp_path, PROFILED + '\n[profiles.strong.dev]\nhpc = ["research"]\n')
    (line,) = check_family(clone / 'family.toml')
    assert '[profiles.strong] dev.hpc is not a profile table' in line, line
    assert 'a profile holds dev.vendors, dev.channels, dev.native_build_env, capabilities, writeroots' in line, line


#: D234: the user's channel on the workstations only -- the workstation profile carries it, a server names none.
CHANNELED = PROFILED + '\n[profiles.strong.dev.channels]\n"bridge-x" = "123456"\n'


def test_a_profile_carries_the_channel_to_its_hosts_and_to_no_other(tmp_path: Path) -> None:
    """PLANTED CONTROL (D234): the profile's host resolves the channel; a host without the profile resolves none."""
    clone = _clone(tmp_path, CHANNELED)
    (clone / 'hosts' / 'ws.toml').write_text('profile = "strong"\n' + HOST, encoding='utf-8')
    (clone / 'hosts' / 'server.toml').write_text(HOST, encoding='utf-8')
    assert check_family(clone / 'family.toml') == []
    assert check_host(clone / 'hosts' / 'ws.toml', clone / 'family.toml') == []
    ws = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    assert devschema.declared_channels(ws) == {'bridge-x': '123456'}
    dev = devdeclared.declared(clone / 'hosts' / 'ws.toml', clone / 'family.toml')
    assert dev['channels'] == {'bridge-x': '123456'}
    server = tomllib.loads(devhost.render(clone, 'server', LIVE))
    assert devschema.declared_channels(server) == {}
    assert 'channels' not in devdeclared.declared(clone / 'hosts' / 'server.toml', clone / 'family.toml')


def test_a_host_restating_the_profile_channel_is_refused(tmp_path: Path) -> None:
    """PLANTED CONTROL: one fact, one place -- the profile's channel restated in the host file is refused by name."""
    clone = _clone(tmp_path, CHANNELED)
    host = clone / 'hosts' / 'ws.toml'
    host.write_text('profile = "strong"\n' + HOST + 'channels = { "bridge-x" = "123456" }\n', encoding='utf-8')
    (line,) = check_host(host, clone / 'family.toml')
    assert 'dev.channels.bridge-x restates profile "strong"' in line, line
    with pytest.raises(ValueError, match='restates profile'):
        devhost.render(clone, 'ws', LIVE)


@pytest.mark.parametrize('channels', ['"bridge-x"', '{ "bridge-x" = 123456 }', '{ "bridge-x" = "" }'])
def test_a_profile_channel_of_a_bad_shape_is_refused(tmp_path: Path, channels: str) -> None:
    """PLANTED CONTROL: a profile's channel must map source strings to user strings, judged in the family file."""
    clone = _clone(tmp_path, PROFILED + f'\n[profiles.strong.dev]\nchannels = {channels}\n')
    found = check_family(clone / 'family.toml')
    assert any('[profiles.strong] dev.channels' in line for line in found), found


def test_a_profile_holds_the_native_build_env_of_its_class(tmp_path: Path) -> None:
    """D243: native_build_env lives once in a profile; its host renders it and may not restate it."""
    clone = _clone(tmp_path, PROFILED + '\n[profiles.strong.dev]\nnative_build_env = { CARGO_BUILD_JOBS = "1" }\n')
    host = clone / 'hosts' / 'ws.toml'
    host.write_text('profile = "strong"\n' + HOST, encoding='utf-8')
    assert check_family(clone / 'family.toml') == []
    assert check_host(host, clone / 'family.toml') == []
    rendered = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    assert rendered['devhost']['native_build_env'] == {'CARGO_BUILD_JOBS': '1'}
    host.write_text('profile = "strong"\n' + HOST + 'native_build_env = { CARGO_BUILD_JOBS = "1" }\n', encoding='utf-8')
    (line,) = check_host(host, clone / 'family.toml')
    assert 'dev.native_build_env.CARGO_BUILD_JOBS restates profile "strong"' in line, line


def test_a_capabilities_seat_is_refused_naming_its_move_to_dev_vendors(tmp_path: Path) -> None:
    """D243: a software seat is read from [dev.vendors.<v>] only; a host's [capabilities.<v>] seats is refused."""
    clone = _clone(tmp_path)
    host = clone / 'hosts' / 'ws.toml'
    host.write_text(HOST + '\n[capabilities.mapdl]\nseats = 1\n\n[capabilities.workstation]\n', encoding='utf-8')
    (line,) = check_host(host, clone / 'family.toml')
    assert '[capabilities.mapdl] seats is a software seat' in line, line
    assert 'D243' in line
    assert '[dev.vendors.<vendor>.mapdl] seats' in line


def test_a_vendor_sub_feature_renders_its_own_capability_row(tmp_path: Path) -> None:
    """D243: [dev.vendors.<v>.<feature>] seats and in_use render as [capabilities.<feature>]."""
    clone = _clone(tmp_path)
    host = clone / 'hosts' / 'ws.toml'
    host.write_text(
        HOST + '\n[dev.vendors.ansys]\nhome = "C:/ANSYS"\n\n[dev.vendors.ansys.mapdl]\nseats = 1\n'
        'in_use = { process = ["MAPDL.exe"] }\n',
        encoding='utf-8',
    )
    assert check_host(host, clone / 'family.toml') == []
    rendered = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    assert rendered['capabilities']['mapdl'] == {'seats': 1, 'in_use': {'process': ['MAPDL.exe']}}
    assert 'ansys' not in rendered['capabilities'], 'a vendor without its own seats renders no row'
    host.write_text(HOST + '\n[dev.vendors.ansys.mapdl]\nseats = "many"\n', encoding='utf-8')
    assert any('vendors.ansys.mapdl.seats' in line for line in check_host(host, clone / 'family.toml'))


#: D249 (2c): a second profile a host stacks on the first; its channel is OVERRIDABLE, its build env is not shared.
STACKED = (
    PROFILED
    + """
[profiles.strong.dev.channels]
"bridge-x" = "111"

[profiles.light.dev]
native_build_env = { CARGO_BUILD_JOBS = "1" }

[profiles.light.dev.channels]
"bridge-x" = "222"
"""
)


def test_a_host_stacks_its_profiles_in_order_under_its_own_file(tmp_path: Path) -> None:
    """D249: ``profile = [a, b]`` lays b over a and the host over both; one string is the one-element list."""
    clone = _clone(tmp_path, STACKED)
    family = tomllib.loads((clone / 'family.toml').read_text(encoding='utf-8'))
    host = tomllib.loads('profile = ["strong", "light"]\n' + HOST)
    merged = devprofile.with_profile(host, family)
    assert merged['dev']['vendors']['jmag']['seats'] == 4, 'the first profile renders'
    assert merged['dev']['native_build_env'] == {'CARGO_BUILD_JOBS': '1'}, 'the second profile renders'
    assert merged['dev']['channels'] == {'bridge-x': '222'}, 'a later profile overlays an OVERRIDABLE leaf'
    assert devprofile.profile_defects(host, family) == []
    single = devprofile.with_profile(tomllib.loads('profile = "strong"\n' + HOST), family)
    assert single == devprofile.with_profile(tomllib.loads('profile = ["strong"]\n' + HOST), family)


def test_two_stacked_profiles_sharing_a_leaf_or_a_host_restating_either_is_refused(tmp_path: Path) -> None:
    """PLANTED CONTROL (D249): a non-OVERRIDABLE leaf in two profiles names both; a restated leaf names its owner."""
    clone = _clone(tmp_path, STACKED + '\n[profiles.light.dev.vendors.jmag]\nseats = 2\n')
    family = tomllib.loads((clone / 'family.toml').read_text(encoding='utf-8'))
    (line,) = devprofile.profile_defects(tomllib.loads('profile = ["strong", "light"]\n' + HOST), family)
    assert 'dev.vendors.jmag.seats is set by both profile "strong" and profile "light"' in line, line
    with pytest.raises(ValueError, match='set by both'):
        devprofile.with_profile(tomllib.loads('profile = ["strong", "light"]\n' + HOST), family)
    clone = _clone(tmp_path / 'b', STACKED)
    family = tomllib.loads((clone / 'family.toml').read_text(encoding='utf-8'))
    restated = 'profile = ["strong", "light"]\n' + HOST + 'native_build_env = { CARGO_BUILD_JOBS = "1" }\n'
    (line,) = devprofile.profile_defects(tomllib.loads(restated), family)
    assert 'dev.native_build_env.CARGO_BUILD_JOBS restates profile "light"' in line, line
    (line,) = devprofile.profile_defects(tomllib.loads('profile = ["strong", "nope"]\n' + HOST), family)
    assert 'profile names "nope", no family.toml [profiles.nope]' in line, line


@pytest.mark.parametrize(
    ('resources', 'heavy'),
    [('cores = 24\nmemory = "64 GiB"\n', {'heavy_compute'}), ('cores = 4\n', set()), ('', set())],
)
def test_the_render_writes_heavy_compute_for_a_strong_host_only(
    tmp_path: Path, resources: str, heavy: set[str]
) -> None:
    """D249 (3): a strong host (from a declared figure) renders [capabilities.heavy_compute]; light or unknown none.

    The runtime refusal (lab_commons.box.heavy) reads exactly that machine fact, so the class decides it.
    """
    clone = _clone(tmp_path, PROFILED)
    body = 'profile = "strong"\n' + HOST + (f'\n[dev.resources]\n{resources}' if resources else '')
    (clone / 'hosts' / 'ws.toml').write_text(body, encoding='utf-8')
    rendered = tomllib.loads(devhost.render(clone, 'ws', LIVE))
    assert set(rendered['capabilities']) & {'heavy_compute'} == heavy, rendered['capabilities']
    assert rendered['capabilities']['workstation'] == {}
