"""A development machine is declared in its host file; its machine file is the render; drift is reported."""

from __future__ import annotations

import json
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from _arch_corpus import module_names
from _ops_fixtures import git

from dev_lab.dev import devdeclared, devhost, devschema, devsource, opsserver, vendordetect, vendorhome, venvfollow
from dev_lab.dev.agent_wiring import WIRING
from dev_lab.ops.configcheck import check_family, check_host

FAMILY = """\
[dev]
ref = "integrate/main"
forges = { "forge.example" = ["dev-user"] }
helpers = { "forge.example" = "store" }

[consent]
endpoint = "consent@forge.example"

[hpc]
session_reach = { lead = ["verification"] }

[hpc.clusters.c]
hosts = ["login.example"]
slurm_accounts = { a = { billed = false } }

[[hpc.grant]]
user = "u1"
cluster = "c"
slurm_account = "a"
role = "research"
"""

HOST = """\
[dev]
hpc = ["research"]
os = "windows"

[dev.resources]
cpu = "cpu-x"
cores = 16
logical_cores = 24
memory = "64 GiB"
gpu = "gpu-x"

[dev.vendors.solverx]
seats = 4
version = "1.0"
home = "C:/Program Files/SolverX"

[capabilities.solverx]
in_use = { process = ["solverx.exe"] }
"""

LOCAL = """\
[user]
text_editor_command = "edit"

[repos]
dev-lab = "C:/src/dev-lab"
"""


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def _clone(tmp_path: Path, host: str = HOST) -> Path:
    clone = tmp_path / 'config-source'
    _write(clone, 'family.toml', FAMILY)
    _write(clone, 'hosts/ws.toml', host)
    return clone


def test_a_dev_host_file_passes_with_its_family(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    assert check_family(clone / 'family.toml') == []


@pytest.mark.parametrize(
    ('host', 'named'),
    [
        (HOST.replace('cores = 16', 'cores = 16\nbogus = 1'), 'bogus'),
        (HOST.replace('hpc = ["research"]', 'role = "integrator"'), '`[dev] role` is retired'),
        (HOST.replace('hpc = ["research"]', 'hpc = "research"'), 'hpc must list'),
        (HOST.replace('cores = 16', 'cores = "16"'), 'resources.cores'),
        (HOST.replace('version = "1.0"', 'license = "x"'), 'license'),
        (HOST.replace('[dev]\n', '[dev]\nref = "main"\n', 1), 'restates'),
        (HOST + '\n[consent]\nendpoint = "consent@elsewhere"\n', 'consent.endpoint restates'),
        (HOST + '\n[bogus_table]\nx = 1\n', 'bogus_table'),
        (HOST.replace('[dev]\n', '[dev]\nsession_worktrees = "1"\n', 1), 'session_worktrees'),
        (HOST.replace('[dev]\n', '[dev]\nsession_worktrees = 0\n', 1), 'session_worktrees'),
    ],
)
def test_a_dev_host_defect_is_refused_by_name(tmp_path: Path, host: str, named: str) -> None:
    clone = _clone(tmp_path, host)
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert [line for line in found if named in line], found


def test_a_host_session_worktree_cap_passes_and_is_declared(tmp_path: Path) -> None:
    clone = _clone(tmp_path, HOST.replace('[dev]\n', '[dev]\nsession_worktrees = 1\n', 1))
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    assert devhost.declared(clone / 'hosts/ws.toml', clone / 'family.toml')['session_worktrees'] == 1


def _capped(tmp_path: Path, cap: int) -> list[str]:
    """A host declaring ``session_worktrees = cap`` under a family capping it at 10."""
    clone = _clone(tmp_path, HOST.replace('[dev]\n', f'[dev]\nsession_worktrees = {cap}\n', 1))
    family = clone / 'family.toml'
    text = family.read_text(encoding='utf-8').replace('[dev]\n', '[dev]\nsession_worktrees = 10\n', 1)
    family.write_text(text, encoding='utf-8')
    return check_host(clone / 'hosts/ws.toml', family)


def test_a_host_session_worktree_cap_equal_to_the_family_one_restates(tmp_path: Path) -> None:
    found = _capped(tmp_path, 10)
    assert [line for line in found if 'session_worktrees restates' in line], found


def test_a_host_may_lower_the_family_session_worktree_cap(tmp_path: Path) -> None:
    assert _capped(tmp_path, 1) == []


def test_a_host_may_not_raise_the_family_session_worktree_cap(tmp_path: Path) -> None:
    found = _capped(tmp_path, 11)
    assert [line for line in found if 'session_worktrees = 11' in line and 'cap 10' in line], found


def test_a_host_forge_login_equal_to_the_family_one_is_refused(tmp_path: Path) -> None:
    """The family declares the workstation login once; a host copying it is a second source (planted control)."""
    host = HOST.replace('os = "windows"', 'os = "windows"\nforges = { "forge.example" = ["dev-user"] }')
    clone = _clone(tmp_path, host)
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert [line for line in found if 'forges' in line and 'restates' in line], found


def test_a_host_forge_login_that_differs_overrides_the_family_one(tmp_path: Path) -> None:
    """Another person's machine names its own login: an override, not a restatement."""
    host = HOST.replace('os = "windows"', 'os = "windows"\nforges = { "forge.example" = ["other-user"] }')
    clone = _clone(tmp_path, host)
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    assert devhost.declared(clone / 'hosts/ws.toml', clone / 'family.toml')['forges'] == {
        'forge.example': ['other-user'],
    }


def test_a_host_without_forges_inherits_the_family_login(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    assert devhost.declared(clone / 'hosts/ws.toml', clone / 'family.toml')['forges'] == {
        'forge.example': ['dev-user'],
    }


def test_a_differing_host_value_of_a_non_overridable_key_still_restates(tmp_path: Path) -> None:
    clone = _clone(tmp_path, HOST.replace('os = "windows"', 'os = "windows"\nref = "main"'))
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert [line for line in found if 'ref restates' in line], found


def test_a_server_file_may_not_carry_a_machine_table(tmp_path: Path) -> None:
    server = _write(tmp_path, 's.toml', '[ops]\nhome = "/h"\npython = "/p"\n\n[capabilities.x]\nseats = 1\n')
    assert any('capabilities' in line for line in check_host(server))


def test_without_the_family_the_shared_ref_is_missing(tmp_path: Path) -> None:
    found = check_host(_write(tmp_path, 'ws.toml', HOST))
    assert any('ref is required' in line for line in found)


def test_a_family_dev_key_outside_the_schema_is_refused(tmp_path: Path) -> None:
    found = check_family(_write(tmp_path, 'family.toml', FAMILY.replace('[dev]\n', '[dev]\nrefs = "x"\n')))
    assert any('refs' in line for line in found)


def test_the_render_layers_family_host_and_local_and_drops_dev(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    text = devhost.render(clone, 'ws', tomllib.loads(LOCAL))
    assert text.startswith('# RENDERED')
    assert 'consent' not in tomllib.loads(text), 'a family table stays in the family file'
    rendered = devdeclared.layered(tomllib.loads(text))  # the whole machine a reader sees
    assert rendered['consent'] == {'endpoint': 'consent@forge.example'}
    assert rendered['hpc']['grant'] == [{'user': 'u1', 'cluster': 'c', 'slurm_account': 'a', 'role': 'research'}]
    assert rendered['hpc']['reach'] == ['research'], "the host's [dev] hpc renders as the machine's reach"
    assert rendered['hpc']['session_reach'] == {'lead': ['verification']}, 'the family keeps the session rule'
    assert rendered['capabilities'] == {
        'solverx': {'in_use': {'process': ['solverx.exe']}, 'seats': 4},
        'heavy_compute': {},  # D249: the fixture host is strong (16 cores)
    }
    assert rendered['user'] == {'text_editor_command': 'edit'}
    assert rendered['devhost'] == {'host': 'ws', 'source': clone.as_posix()}
    assert 'dev' not in rendered


def test_a_declared_table_replaces_the_live_copy(tmp_path: Path) -> None:
    live = tomllib.loads(LOCAL + '\n[consent]\nendpoint = "consent@stale"\n')
    rendered = tomllib.loads(devhost.render(_clone(tmp_path), 'ws', live))
    assert 'consent' not in rendered, 'the stale local copy of a family table is dropped, not kept'
    assert devdeclared.layered(rendered)['consent'] == {'endpoint': 'consent@forge.example'}


@pytest.fixture(autouse=True)
def _credentials_agree(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real git store and helpers are not the fixture's: credential drift is tested on its own."""
    monkeypatch.setattr(devhost.forgecredential, 'drift', lambda _dev: [])


def _rendered_machine(tmp_path: Path) -> dict:
    return tomllib.loads(devhost.render(_clone(tmp_path), 'ws', tomllib.loads(LOCAL)))


def test_a_fresh_render_has_no_drift_and_an_unrendered_file_is_silent(tmp_path: Path) -> None:
    assert devhost.drift(_rendered_machine(tmp_path)) == []
    assert devhost.drift(tomllib.loads(LOCAL)) == []
    assert devhost.notice(tomllib.loads(LOCAL)) is None


def test_a_hand_edit_is_drift_named_by_key_and_its_owning_layer(tmp_path: Path) -> None:
    live = _rendered_machine(tmp_path)
    live['consent'] = {'endpoint': 'consent@elsewhere'}
    del live['capabilities']
    live['hpc']['reach'] = ['verification']
    edit = f'change it there through its pull request, then {devhost.RENDER_DOOR}'
    assert devhost.drift(live) == [
        f'[capabilities].heavy_compute is absent -- host layer (hosts/ws.toml [dev], rendered): {edit}',
        f'[capabilities].solverx.in_use.process is absent -- host layer (hosts/ws.toml): {edit}',
        f'[capabilities].solverx.seats is absent -- host layer (hosts/ws.toml [dev], rendered): {edit}',
        f'[consent].endpoint is not the render -- family layer (family.toml): {edit}',
        f'[hpc].reach is not the render -- host layer (hosts/ws.toml [dev], rendered): {edit}',
    ]
    line = devhost.notice(live)
    assert line is not None
    assert devhost.RENDER_DOOR in line


def test_a_family_repo_without_a_path_is_drift_with_its_door(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    family = (clone / 'family.toml').read_text(encoding='utf-8')
    (clone / 'family.toml').write_text(
        family + '\n[family_repos]\ndev-lab = { remote = "https://forge.example/o/dev-lab.git", branch = "main" }\n'
        'other = { remote = "https://forge.example/o/other.git", branch = "main" }\n',
        encoding='utf-8',
    )
    live = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    found = devhost.drift(live)
    assert len(found) == 1, found
    assert found[0].startswith('family repo other has no [repos] path')


def test_the_local_door_refuses_a_rendered_table(tmp_path: Path) -> None:
    live = _rendered_machine(tmp_path)
    with pytest.raises(ValueError, match=r'\[consent\] is rendered from the config source'):
        devhost.local_set(live, 'consent.endpoint', 'x')
    assert devhost.local_set(live, 'user.text_editor_command', 'vi')['user'] == {'text_editor_command': 'vi'}


def test_the_local_door_re_renders_a_rendered_machine_file(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    machine = _write(tmp_path, 'machine/m.toml', devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    other = (tmp_path / 'other').as_posix()
    argv = ['--machine', str(machine), 'local', 'set', 'repos.other', other, '--backups', str(tmp_path / 'b')]
    assert devhost.main(argv) == 0
    live = tomllib.loads(machine.read_text(encoding='utf-8'))
    assert live['repos'] == {'dev-lab': 'C:/src/dev-lab', 'other': other}
    assert devhost.drift(live) == []


def test_a_dev_lab_checkout_off_the_declared_ref_is_drift(tmp_path: Path) -> None:
    kit = tmp_path / 'kit'
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', '-b', 'feature', str(kit)], check=True)
    live = _rendered_machine(tmp_path)
    live['repos'] = {'dev-lab': str(kit)}
    assert devhost.drift(live) == ["the dev-lab checkout is on 'feature', declared ref 'integrate/main'"]


def test_a_stale_source_path_is_one_drift_line_and_from_names_the_clone(tmp_path: Path) -> None:
    live = _rendered_machine(tmp_path)
    clone = Path(live[devdeclared.OWN_TABLE]['source'])
    live[devdeclared.OWN_TABLE]['source'] = (tmp_path / 'another-machine').as_posix()
    (stale,) = devhost.drift(live)
    assert 'is not a clone here' in stale
    assert '--from' in stale
    compared = devhost.drift(live, clone)  # the control: --from renders, so it compares key by key
    assert any(line.startswith('[devhost].source is not the render') for line in compared), compared
    machine = _write(tmp_path, 'machine/m.toml', devhost.dumps(live))
    assert devhost.main(['--machine', str(machine), 'drift', '--from', str(clone)]) == 1


def test_drift_writes_nothing_and_render_write_backs_up_first(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    machine = _write(tmp_path, 'machine/m.toml', LOCAL)
    before = machine.read_bytes()
    assert devhost.main(['--machine', str(machine), 'drift']) == 0
    assert machine.read_bytes() == before
    backups = tmp_path / 'backups'
    argv = ['--machine', str(machine), 'render', '--host', 'ws', '--from', str(clone), '--write', '--backups']
    assert devhost.main([*argv, str(backups)]) == 0
    assert [p.read_bytes() for p in backups.iterdir()] == [before]
    assert devhost.main(['--machine', str(machine), 'drift']) == 0
    assert sorted(p.name for p in machine.parent.iterdir()) == ['m.toml']


def test_a_shared_box_offers_its_allotment_never_its_total() -> None:
    whole = {'resources': {'cores': 20, 'memory': '160 GiB'}}
    assert devschema.usable(whole) == (20, 160 * 1024**3)
    shared = {'resources': {**whole['resources'], 'shared': True}}
    assert devschema.usable(shared) == (None, None)
    allotted = {'resources': {**shared['resources'], 'allotted_cores': 8, 'allotted_memory': '48 GiB'}}
    assert devschema.usable(allotted) == (8, 48 * 1024**3)


def test_machine_memory_carries_its_unit_and_the_old_key_is_refused_with_its_line(tmp_path: Path) -> None:
    """User ruling 2026-11-25: ``memory = "64 GiB"`` passes; a bare number and ``memory_gb`` are refused by name."""
    clone = _clone(tmp_path)
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == [], 'PLANTED CONTROL: the new shape passes'
    clone = _clone(tmp_path / 'bare', HOST.replace('memory = "64 GiB"', 'memory = 64'))
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert any('resources.memory = 64 is a bare number' in line and '"64 GiB"' in line for line in found), found
    clone = _clone(tmp_path / 'old', HOST.replace('memory = "64 GiB"', 'memory_gb = 64'))
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert any('memory_gb = 64 is retired' in line and 'write memory = "64 GiB"' in line for line in found), found
    clone = _clone(tmp_path / 'time', HOST.replace('memory = "64 GiB"', 'memory = "64 min"'))
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert any('is a duration, not a size' in line for line in found), found


def test_a_resources_type_defect_is_refused(tmp_path: Path) -> None:
    clone = _clone(tmp_path, HOST.replace('gpu = "gpu-x"', 'gpu = "gpu-x"\nshared = "yes"'))
    assert any('resources.shared' in line for line in check_host(clone / 'hosts/ws.toml', clone / 'family.toml'))


def test_a_vendor_with_seats_and_no_home_is_named_with_the_detect_door(tmp_path: Path) -> None:
    clone = _clone(tmp_path, HOST.replace('home = "C:/Program Files/SolverX"\n', ''))
    live = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    assert devhost.drift(live) == [vendorhome.fill_remedy(['solverx'])]
    line = devhost.notice(live)
    assert line is not None
    assert line.startswith('HOST-CONFIG FIRST:')
    assert vendorhome.DETECT_DOOR in line


def _unfilled_machine(tmp_path: Path) -> dict:
    clone = _clone(tmp_path, HOST.replace('"C:/Program Files/SolverX"', f'"{vendorhome.UNFILLED}"'))
    return tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))


def test_the_placeholder_passes_configcheck_and_is_named_by_render_and_drift(tmp_path: Path) -> None:
    clone = _clone(tmp_path, HOST.replace('"C:/Program Files/SolverX"', f'"{vendorhome.UNFILLED}"'))
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    assert devhost.drift(_unfilled_machine(tmp_path))[0] == vendorhome.fill_remedy(['solverx'])


def test_the_session_start_verb_says_the_unfilled_home_and_a_render_says_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The notice the Stop hook once blocked on is said at session start, as context, never a block."""
    unfilled, rendered = tmp_path / 'unfilled.toml', tmp_path / 'rendered.toml'
    clone = _clone(tmp_path, HOST.replace('"C:/Program Files/SolverX"', f'"{vendorhome.UNFILLED}"'))
    unfilled.write_text(devhost.render(clone, 'ws', tomllib.loads(LOCAL)), encoding='utf-8')
    assert devhost.main(['--machine', str(unfilled), 'session-start']) == 0
    said = capsys.readouterr().out
    assert vendorhome.DETECT_DOOR in said
    assert 'decision' not in said, 'a notice, never a block'
    rendered.write_text(devhost.render(_clone(tmp_path / 'b'), 'ws', tomllib.loads(LOCAL)), encoding='utf-8')
    assert devhost.main(['--machine', str(rendered), 'session-start']) == 0
    assert capsys.readouterr().out == '', 'PLANTED CONTROL: a machine file that is its render says nothing'


def test_the_machine_notice_has_one_trigger_once_per_session() -> None:
    """Drift cannot change within a turn: one SessionStart row, once; no Stop row, and venvfollow no longer says it."""
    rows = [w for w in WIRING if w.module == 'dev_lab.dev.devhost']
    assert [(w.events, w.argv, w.once, w.may_block) for w in rows] == [
        (('SessionStart',), ('session-start',), True, False)
    ]
    assert not any('Stop' in w.events for w in rows), 'PLANTED CONTROL: the Stop row is gone'
    assert 'devhost' not in module_names(venvfollow), 'the notice is said by its own row alone'


def test_a_path_needing_an_unfilled_home_refuses_with_the_remedy() -> None:
    with pytest.raises(vendorhome.HomeUnfilled, match='detect'):
        vendorhome.home_of({'vendors': {'solverx': {'seats': 1, 'home': vendorhome.UNFILLED}}}, 'solverx')
    with pytest.raises(vendorhome.HomeUnfilled):
        vendorhome.home_of({'vendors': {'solverx': {'seats': 1}}}, 'solverx')
    assert vendorhome.home_of({'vendors': {'solverx': {'home': 'C:/x'}}}, 'solverx') == Path('C:/x')


def test_a_session_fair_box_is_sized_live_and_its_share_is_a_declared_enum(tmp_path: Path) -> None:
    fair = {'resources': {'logical_cores': 20, 'memory': '160 GiB', 'shared': True, 'cpu_share': 'session-fair'}}
    assert devschema.usable(fair) == (None, None)
    clone = _clone(tmp_path, HOST.replace('gpu = "gpu-x"', 'gpu = "gpu-x"\nshared = true\ncpu_share = "even"'))
    assert any('cpu_share' in line for line in check_host(clone / 'hosts/ws.toml', clone / 'family.toml'))


def test_detect_finds_the_newest_matching_home_and_nothing_else(tmp_path: Path) -> None:
    for name in ('SolverX-24.1', 'SolverX-25.2', 'Other'):
        (tmp_path / name).mkdir()
    (tmp_path / 'SolverX-99.notadir').write_text('', encoding='utf-8')
    patterns = {'solverx': [f'{tmp_path.as_posix()}/SolverX-*'], 'absent': [f'{tmp_path.as_posix()}/Nope*']}
    assert vendordetect.detect(patterns) == {'solverx': (tmp_path / 'SolverX-25.2').as_posix()}


def test_a_detect_entry_that_is_not_a_pattern_list_is_refused(tmp_path: Path) -> None:
    family = FAMILY.replace('[dev]\n', '[dev]\ndetect = { solverx = "C:/x" }\n')
    assert any('detect.solverx' in line for line in check_family(_write(tmp_path, 'family.toml', family)))


def test_a_host_declaring_no_hpc_renders_a_reach_of_none(tmp_path: Path) -> None:
    """PLANTED CONTROL for the reach render: a host with no [dev] hpc reaches nothing, never the family's accounts."""
    rendered = tomllib.loads(
        devhost.render(_clone(tmp_path, HOST.replace('hpc = ["research"]\n', '')), 'ws', tomllib.loads(LOCAL))
    )
    assert rendered['hpc']['reach'] == []


def _reach(by: str) -> str:
    return HOST.replace('hpc = ["research"]\n', f'hpc = ["research"]\nhpc_reach = {{ c = "{by}" }}\n')


def test_a_declared_hpc_reach_renders_with_the_direct_machines(tmp_path: Path) -> None:
    """User ruling 2026-11-27: a vpn machine's render names the machines that reach the cluster directly."""
    clone = _clone(tmp_path, _reach('vpn'))
    _write(clone, 'hosts/near.toml', _reach('direct'))
    _write(clone, 'hosts/far.toml', _reach('vpn'))
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    live = tomllib.loads(LOCAL)
    rendered = tomllib.loads(devhost.render(clone, 'ws', live))
    assert rendered['hpc']['cluster_reach'] == {'c': {'reach': 'vpn', 'direct': ['near']}}
    assert tomllib.loads(devhost.render(clone, 'near', live))['hpc']['cluster_reach']['c']['reach'] == 'direct'


def test_an_undeclared_hpc_reach_renders_none(tmp_path: Path) -> None:
    """PLANTED CONTROL: undeclared renders nothing, so lab_commons.hpc.reach refuses the ssh by name."""
    assert 'cluster_reach' not in tomllib.loads(devhost.render(_clone(tmp_path), 'ws', tomllib.loads(LOCAL)))['hpc']


@pytest.mark.parametrize(
    ('declared', 'defect'),
    [
        ('{ c = "campus" }', "hpc_reach.c = 'campus' must be one of ['direct', 'vpn']"),
        ('{ nowhere = "direct" }', 'hpc_reach.nowhere names no family [hpc.clusters] cluster'),
        ('"direct"', 'hpc_reach'),
    ],
)
def test_configcheck_refuses_a_bad_hpc_reach_by_name(tmp_path: Path, declared: str, defect: str) -> None:
    clone = _clone(tmp_path, HOST.replace('hpc = ["research"]\n', f'hpc = ["research"]\nhpc_reach = {declared}\n'))
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert any(defect in line for line in found), found


def test_the_family_may_not_declare_an_hpc_reach(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    _write(clone, 'family.toml', FAMILY.replace('[dev]\n', '[dev]\nhpc_reach = { c = "direct" }\n', 1))
    assert any('hpc_reach is one machine fact' in line for line in check_family(clone / 'family.toml'))


DATED = """\
[hpc.clusters.d.slurm_accounts.b.budget]
since = 2026-09-01
checked = 2026-11-12T08:30:00Z
local = 2026-11-12T08:30:00
at = 08:30:00
"""


def test_toml_dates_round_trip_through_the_render(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    _write(clone, 'family.toml', FAMILY + '\n' + DATED)
    rendered = devdeclared.layered(tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL))))
    budget = rendered['hpc']['clusters']['d']['slurm_accounts']['b']['budget']
    assert budget == tomllib.loads(DATED)['hpc']['clusters']['d']['slurm_accounts']['b']['budget']


def test_render_write_refuses_a_render_that_does_not_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = _clone(tmp_path)
    machine = _write(tmp_path, 'machine/m.toml', LOCAL)
    before = machine.read_bytes()
    monkeypatch.setattr(devhost, 'render', lambda *_: 'since = datetime.date(2026, 9, 1)\n')
    argv = ['--machine', str(machine), 'render', '--host', 'ws', '--from', str(clone), '--write', '--backups']
    assert devhost.main([*argv, str(tmp_path / 'backups')]) == 2
    assert machine.read_bytes() == before
    assert not (tmp_path / 'backups').exists()


CHANNELS = HOST.replace('os = "windows"\n', 'os = "windows"\nchannels = { "bridge-x" = "user-x" }\n')


def test_declared_channels_render_as_the_agent_table_and_read_back(tmp_path: Path) -> None:
    clone = _clone(tmp_path, CHANNELS)
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    rendered = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    assert rendered['agent'] == {'channels': {'bridge-x': 'user-x'}}
    assert devschema.declared_channels(rendered) == {'bridge-x': 'user-x'}
    assert devhost.drift(rendered) == []


def test_a_machine_declaring_no_channel_grants_none(tmp_path: Path) -> None:
    rendered = _rendered_machine(tmp_path)
    assert 'agent' not in rendered, 'no declaration renders no table, never an empty grant'
    assert devschema.declared_channels(rendered) == {}
    assert devschema.declared_channels(tomllib.loads(LOCAL)) == {}


@pytest.mark.parametrize(
    'channels',
    [
        '"bridge-x"',
        '{ "bridge-x" = 1 }',
        '{ "bridge-x" = ["user-x"] }',
        '{ "bridge-x" = "" }',
        '{ "" = "user-x" }',
        '{ "bridge-x" = { user = "user-x" } }',
    ],
)
def test_a_channel_declaration_that_is_not_source_to_user_strings_is_refused(tmp_path: Path, channels: str) -> None:
    clone = _clone(tmp_path, HOST.replace('os = "windows"\n', f'os = "windows"\nchannels = {channels}\n'))
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    assert [line for line in found if 'channels' in line], found
    live = {'agent': {'channels': tomllib.loads(f'c = {channels}')['c']}}
    with pytest.raises(ValueError, match='channels'):
        devschema.declared_channels(live)


FAMILY_CHANNELS = FAMILY.replace('[dev]\n', '[dev]\nchannels = { "bridge-x" = "123456" }\n')


def _host_channel(user: str) -> str:
    return HOST.replace('os = "windows"\n', f'os = "windows"\nchannels = {{ "bridge-x" = "{user}" }}\n')


def test_the_family_declares_the_users_channel_for_every_dev_machine(tmp_path: Path) -> None:
    """User ruling 2026-12-14: the user's Telegram IS the user on every dev machine, declared once by the family."""
    clone = _clone(tmp_path)
    _write(clone, 'family.toml', FAMILY_CHANNELS)
    assert check_family(clone / 'family.toml') == []
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    rendered = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    assert devschema.declared_channels(rendered) == {'bridge-x': '123456'}


def test_a_host_may_name_another_user_but_never_restate_the_family_value(tmp_path: Path) -> None:
    other = _clone(tmp_path / 'other', _host_channel('999'))
    _write(other, 'family.toml', FAMILY_CHANNELS)
    assert check_host(other / 'hosts/ws.toml', other / 'family.toml') == []
    rendered = tomllib.loads(devhost.render(other, 'ws', tomllib.loads(LOCAL)))
    assert devschema.declared_channels(rendered) == {'bridge-x': '999'}
    same = _clone(tmp_path / 'same', _host_channel('123456'))
    _write(same, 'family.toml', FAMILY_CHANNELS)
    found = check_host(same / 'hosts/ws.toml', same / 'family.toml')
    assert any('channels' in line and 'restates' in line for line in found), found


def test_the_channels_verb_prints_the_declaration_as_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    machine = tmp_path / 'machine.toml'
    machine.write_text(LOCAL + '\n[agent]\nchannels = { "bridge-x" = "123456" }\n', encoding='utf-8')
    assert devhost.main(['--machine', str(machine), 'channels', '--json']) == 0
    assert json.loads(capsys.readouterr().out) == {'bridge-x': '123456'}


def test_the_channels_verb_refuses_loud_when_nothing_is_declared(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable or empty declaration is never a silent ``{}``: a bridge would tag the user undeclared for life."""
    machine = tmp_path / 'machine.toml'
    machine.write_text(LOCAL, encoding='utf-8')
    for path in (machine, tmp_path / 'absent.toml'):
        assert devhost.main(['--machine', str(path), 'channels', '--json']) == 2
        captured = capsys.readouterr()
        assert captured.out == ''
        assert 'declares no session channel' in captured.err
        assert 'family.toml [profiles.<name>.dev.channels]' in captured.err, 'D234: the workstation profile'
        assert '[dev] channels' in captured.err
        assert 'devhost render' in captured.err


def test_the_channels_verb_refuses_a_malformed_declaration(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    machine = tmp_path / 'machine.toml'
    machine.write_text(LOCAL + '\n[agent]\nchannels = { "bridge-x" = 1 }\n', encoding='utf-8')
    assert devhost.main(['--machine', str(machine), 'channels', '--json']) == 2
    captured = capsys.readouterr()
    assert captured.out == ''
    assert 'channels' in captured.err


def test_a_relative_from_renders_an_absolute_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#556: ``--from .`` once rendered ``source = "."``, so the config source followed whatever the CWD was."""
    clone = _clone(tmp_path)
    monkeypatch.chdir(clone.parent)
    rendered = tomllib.loads(devhost.render(Path(clone.name), 'ws', tomllib.loads(LOCAL)))
    assert rendered['devhost']['source'] == clone.resolve().as_posix()


def test_the_config_source_refuses_a_relative_clone_and_names_the_door(tmp_path: Path) -> None:
    """#556: a relative ``[devhost] source`` resolves against the CWD; it is refused, never read from another clone."""
    with pytest.raises(ValueError, match=r'relative.*devhost render --host G --from <absolute clone> --write'):
        devsource.config_source({'devhost': {'host': 'G', 'source': '.'}})
    # the control: an absolute clone with an origin is its origin
    clone = _clone(tmp_path)
    git(tmp_path, 'init', '-q', str(clone))
    git(clone, 'remote', 'add', 'origin', 'https://forge.example/t/hc.git')
    assert (
        devsource.config_source({'devhost': {'host': 'G', 'source': clone.as_posix()}})
        == 'https://forge.example/t/hc.git'
    )


# An HPC ACCOUNT is the third host kind (user ruling 2026-11-15): `hosts/<cluster>-<user>.toml` holds only what is
# true of that account alone; its grant (role, slurm account) and its cluster stay in the family file.
ACCOUNT = """\
[deploy]
host = "login01"
root = "/scratch/u1"
python = "3.13"
repos = [{ name = "dev-lab", url = "https://forge.example/o/dev-lab.git", ref = "integrate/main" }]

[hpc.paging]
page_cpus = 8
page_mem = "20 GiB"

[capabilities.solverx]
"""


def _account(tmp_path: Path, text: str = ACCOUNT, name: str = 'c-u1') -> Path:
    clone = _clone(tmp_path)
    _write(clone, f'hosts/{name}.toml', text)
    return clone


def test_an_account_file_passes_and_renders_its_grant_role(tmp_path: Path) -> None:
    clone = _account(tmp_path)
    assert check_host(clone / 'hosts/c-u1.toml', clone / 'family.toml') == []
    rendered = devdeclared.layered(tomllib.loads(devhost.render(clone, 'c-u1', {})))
    assert rendered['deploy']['role'] == 'research', 'the role is the family grant, derived, never restated'
    assert rendered['hpc']['reach'] == ['research'], 'an account reaches its own grant: its role, derived'
    assert rendered['hpc']['paging'] == {'page_cpus': 8, 'page_mem': '20 GiB'}
    assert rendered['hpc']['grant'][0]['user'] == 'u1', 'the family grants ride along unchanged'


def test_an_account_seat_under_dev_vendors_renders_its_capability_row(tmp_path: Path) -> None:
    """D249 (4): an account declares seats as a development host does; the render writes [capabilities.<v>] seats.

    PLANTED CONTROL: the old ``[capabilities.<v>] seats`` spelling on an account is refused naming the move.
    """
    clone = _account(tmp_path, ACCOUNT + '\n[dev.vendors.solvery]\nseats = 2\n')
    assert check_host(clone / 'hosts/c-u1.toml', clone / 'family.toml') == []
    rendered = tomllib.loads(devhost.render(clone, 'c-u1', {}))
    assert rendered['capabilities']['solvery'] == {'seats': 2}
    assert rendered['deploy']['role'] == 'research', 'still an account: its grant role is derived'
    assert 'dev' not in rendered
    old = _account(tmp_path / 'old', ACCOUNT + 'seats = 2\n')
    found = check_host(old / 'hosts/c-u1.toml', old / 'family.toml')
    assert any('move it to [dev.vendors.solverx] seats' in line for line in found), found


def test_an_account_render_drops_a_stale_local_copy_of_an_account_table(tmp_path: Path) -> None:
    """User ruling 2026-12-02: an account table is its layer's, never local -- a research account renders no [schedule].

    Measured 2026-12-02: four research accounts kept a pre-ruling ``[schedule] tick_minutes`` as a "local" table and
    every deploy refused on it. PLANTED CONTROL: a truly local table (``[user]``) is still kept.
    """
    clone = _account(tmp_path)
    live = {'schedule': {'tick_minutes': 15}, 'user': {'editor': 'vi'}}
    rendered = tomllib.loads(devhost.render(clone, 'c-u1', live))
    assert 'schedule' not in rendered
    assert rendered['user'] == {'editor': 'vi'}


@pytest.mark.parametrize(
    ('name', 'text', 'named'),
    [
        ('c-u9', ACCOUNT, 'no family grant'),
        ('c-u1', ACCOUNT.replace('root = "/scratch/u1"', 'root = "/scratch/u1"\nrole = "research"'), 'deploy.role'),
        ('c-u1', ACCOUNT + '\n[[hpc.grant]]\nuser = "u1"\n', 'hpc.grant'),
        ('c-u1', ACCOUNT + '\n[consent]\nendpoint = "consent@forge.example"\n', 'restates'),
        ('c-u1', ACCOUNT + '\n[bogus]\nx = 1\n', 'bogus'),
        ('c-u1', ACCOUNT + '\n[schedule]\ntick = "15 min"\n', '[schedule] on a research account'),
        ('c-u1', ACCOUNT.replace('repos = [', 'repo = ['), 'deploy'),
    ],
)
def test_an_account_file_defect_is_refused_by_name(tmp_path: Path, name: str, text: str, named: str) -> None:
    clone = _account(tmp_path, text, name)
    found = check_host(clone / f'hosts/{name}.toml', clone / 'family.toml')
    assert any(named in line for line in found), found


def test_forge_credential_drift_is_part_of_drift_with_the_declared_dev(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict] = []
    monkeypatch.setattr(devhost.forgecredential, 'drift', lambda dev: seen.append(dev) or ['forge x: missing'])
    assert devhost.drift(_rendered_machine(tmp_path)) == ['forge x: missing']
    assert seen[0]['forges'] == {'forge.example': ['dev-user']}


def test_use_store_applies_only_for_a_host_declaring_the_store_helper(tmp_path: Path) -> None:
    dev = devdeclared.declared_by(_rendered_machine(tmp_path)['devhost'])
    applied: list[str] = []
    store = tmp_path / '.git-credentials'
    store.write_text('https://dev-user:x@forge.example\n', encoding='utf-8')
    assert devhost.forgecredential.use_declared(dev, 'not.declared', applied.append, store) == 2
    assert applied == []
    assert devhost.forgecredential.use_declared(dev, 'forge.example', applied.append, store) == 0
    assert applied == ['forge.example']


def test_use_store_refuses_by_name_while_the_store_lacks_a_declared_login(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: an empty store read alone cuts the host off the forge (2026-11-21), so the door refuses."""
    dev = devdeclared.declared_by(_rendered_machine(tmp_path)['devhost'])
    applied: list[str] = []
    assert devhost.forgecredential.use_declared(dev, 'forge.example', applied.append, tmp_path / 'absent') == 2
    assert applied == []
    said = capsys.readouterr()
    assert 'dev_lab.dev.devcredential --login dev-user' in said.out + said.err


# THE SERVERS ARE A RENDER (user ruling 2026-11-25): every registered workstation operates the family servers. The
# family names each server and its address once; the login and status card come from the server's own host card.
SERVER_CARD = """\
[target]
name = "box"

[ops]
home = "/var/lib/clones"
python = "/opt/dev-lab/.venv/bin/python"
repos = []

[ops.access]
account = "ops"

[ops.status]
file = "/var/lib/dev-lab/status.json"
site = "forge.example"
"""


def _served(tmp_path: Path) -> Path:
    clone = _clone(tmp_path)
    family = FAMILY.replace(
        'ref = "integrate/main"\n', 'ref = "integrate/main"\nservers = { box = { address = "198.51.100.7" } }\n'
    )
    _write(clone, 'family.toml', family)
    _write(clone, 'hosts/box.toml', SERVER_CARD)
    _write(clone, 'hosts/c-u1.toml', ACCOUNT)
    return clone


def test_a_workstation_renders_every_family_server_derived_from_its_card(tmp_path: Path) -> None:
    rendered = tomllib.loads(devhost.render(_served(tmp_path), 'ws', tomllib.loads(LOCAL)))
    assert rendered['server'] == [
        {'name': 'box', 'target': 'ops@198.51.100.7', 'status': 'https://forge.example/dev-lab/status.json'},
    ]
    assert set(opsserver.declared_servers(rendered)) == {'box'}, 'the ops door reads the rendered rows'


def test_an_hpc_account_renders_no_server(tmp_path: Path) -> None:
    rendered = tomllib.loads(devhost.render(_served(tmp_path), 'c-u1', {}))
    assert 'server' not in rendered, 'an account is no workstation: it operates no server'


@pytest.mark.usefixtures('_credentials_agree')
def test_a_hand_written_server_that_differs_is_drift_naming_the_family(tmp_path: Path) -> None:
    clone = _served(tmp_path)
    live = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    assert devhost.drift(live, clone) == [], 'the planted control: the render itself is no drift'
    live['server'] = [{'name': 'box', 'target': 'ops@203.0.113.9'}]
    edit = f'change it there through its pull request, then {devhost.RENDER_DOOR}'
    owner = 'family layer (family.toml [dev] servers, rendered)'
    assert devhost.drift(live, clone) == [f'[server] is not the render -- {owner}: {edit}']


def test_a_server_without_its_host_card_is_refused_by_name(tmp_path: Path) -> None:
    clone = _served(tmp_path)
    (clone / 'hosts/box.toml').unlink()
    with pytest.raises(ValueError, match=r"names 'box', but hosts/box\.toml declares no \[ops\.access\]"):
        devhost.render(clone, 'ws', {})
    assert any("names 'box'" in line for line in check_family(clone / 'family.toml'))


@pytest.mark.parametrize(
    ('servers', 'named'),
    [
        ('{ box = { address = "ops@198.51.100.7" } }', 'bare host'),
        ('{ box = { address = "198.51.100.7", target = "x" } }', 'only'),
    ],
)
def test_a_malformed_server_declaration_is_refused(tmp_path: Path, servers: str, named: str) -> None:
    clone = _served(tmp_path)
    family = FAMILY.replace('ref = "integrate/main"\n', f'ref = "integrate/main"\nservers = {servers}\n')
    _write(clone, 'family.toml', family)
    assert any(named in line for line in check_family(clone / 'family.toml'))


def test_servers_are_a_family_fact_never_a_host_one(tmp_path: Path) -> None:
    clone = _clone(tmp_path, HOST.replace('os = "windows"\n', 'os = "windows"\nservers = {}\n'))
    assert any('servers' in line for line in check_host(clone / 'hosts/ws.toml', clone / 'family.toml'))


def test_a_workstation_that_opts_out_renders_no_server(tmp_path: Path) -> None:
    clone = _served(tmp_path)
    _write(clone, 'hosts/ws.toml', HOST.replace('os = "windows"\n', 'os = "windows"\noperates_servers = false\n'))
    assert check_host(clone / 'hosts/ws.toml', clone / 'family.toml') == []
    rendered = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    assert 'server' not in rendered, 'a declared opt-out joins no server, not even its card'


def test_an_opt_out_that_also_declares_keys_is_refused(tmp_path: Path) -> None:
    key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA1dtjiBuQjg+mT4+rUmSfSrdgiwtUSw9TlircWVvVC0 u@ws'
    text = HOST.replace('os = "windows"\n', f'os = "windows"\noperates_servers = false\nclient_keys = ["{key}"]\n')
    clone = _clone(tmp_path, text)
    assert any('operates_servers' in line for line in check_host(clone / 'hosts/ws.toml', clone / 'family.toml'))


def _scan(tmp_path: Path) -> tuple[list[vendordetect.Found], list[str]]:
    return vendordetect.scan({}, tools=tmp_path / 'tools', drive=(tmp_path / 'C').as_posix())


def _kinds(found: list[vendordetect.Found]) -> list[tuple[str, str, bool]]:
    return [(hit.kind, hit.version, hit.retired) for hit in found]


MANAGED = 'tools/femm/installed.json'


@pytest.mark.parametrize(
    ('marker', 'kind', 'version'),
    [(MANAGED, 'FEMM 5 (managed)', '5.0.20261112'), ('C/femm-qt/bin/femm_headless.exe', 'FEMM 5 (Qt)', '')],
)
def test_detect_finds_each_live_femm_layout_with_its_kind(tmp_path: Path, marker: str, kind: str, version: str) -> None:
    _write(tmp_path, marker, '{"version": "5.0.20261112"}')
    assert _kinds(_scan(tmp_path)[0]) == [(kind, version, False)]


def test_the_managed_femm_home_wins_and_femm42_is_named_retired(tmp_path: Path) -> None:
    _write(tmp_path, MANAGED, '{"version": "5.0.20261112"}')
    _write(tmp_path, 'C/femm-qt/bin/femm_headless.exe', '')
    _write(tmp_path, 'C/femm42/bin/femm.exe', '')
    assert _kinds(_scan(tmp_path)[0]) == [('FEMM 5 (managed)', '5.0.20261112', False), ('FEMM 4.2', '', True)]


def test_femm42_alone_is_retired_and_never_a_home_row(tmp_path: Path) -> None:
    _write(tmp_path, 'C/femm42/bin/femm.exe', '')
    assert _kinds(_scan(tmp_path)[0]) == [('FEMM 4.2', '', True)]


def test_no_femm_install_finds_nothing_and_names_every_path_searched(tmp_path: Path) -> None:
    """PLANTED CONTROL: a bare femm42 directory without its exe is no install."""
    (tmp_path / 'C/femm42').mkdir(parents=True)
    found, searched = _scan(tmp_path)
    assert found == []
    assert [Path(path).relative_to(tmp_path).as_posix() for path in searched] == [
        MANAGED,
        'C/femm-qt/bin/femm_headless.exe',
        'C/femm42/bin/femm.exe',
    ]


def test_report_prints_the_row_or_names_the_searched_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vendordetect, 'LAYOUTS', {})
    pattern = (tmp_path / 'SolverX*').as_posix()
    _write(tmp_path, 'family.toml', f'[dev]\ndetect = {{ solverx = ["{pattern}"] }}\n')
    assert vendordetect.report(tmp_path) == 0
    assert f'searched: {pattern}' in capsys.readouterr().out
    (tmp_path / 'SolverX-1').mkdir()
    assert vendordetect.report(tmp_path) == 0
    assert '[dev.vendors.solverx]' in capsys.readouterr().out


def test_report_names_each_vendor_it_did_not_find_beside_the_ones_it_did(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One vendor found must not hide another one missing: each miss is named with the paths searched for it.

    PLANTED CONTROL: solverx is installed and reported; solvery has no install and is named as not found.
    """
    monkeypatch.setattr(vendordetect, 'LAYOUTS', {})
    found_at = (tmp_path / 'SolverX*').as_posix()
    missed_at = (tmp_path / 'SolverY*').as_posix()
    (tmp_path / 'SolverX-1').mkdir()
    _write(tmp_path, 'family.toml', f'[dev]\ndetect = {{ solverx = ["{found_at}"], solvery = ["{missed_at}"] }}\n')
    assert vendordetect.report(tmp_path) == 0
    out = capsys.readouterr().out
    assert '[dev.vendors.solverx]' in out
    assert f'# solvery: NOT FOUND on this machine; searched: {missed_at}' in out


def test_an_account_repo_row_renders_its_family_remote_and_branch(tmp_path: Path) -> None:
    """A ``[deploy] repos`` row naming a ``[family_repos]`` row renders whole: the deploy reads url and ref (#44).

    PLANTED CONTROL: the stated ``verify`` stays, and the row keeps its declared order.
    """
    clone = _account(tmp_path, ACCOUNT.replace(
        'repos = [{ name = "dev-lab", url = "https://forge.example/o/dev-lab.git", ref = "integrate/main" }]',
        'repos = [{ name = "dev-lab", verify = ["tests/*"] }]',
    ))  # fmt: skip
    family = clone / 'family.toml'
    row = '\n[family_repos]\ndev-lab = { remote = "https://forge.example/o/dev-lab.git", branch = "integrate/main" }\n'
    family.write_text(family.read_text(encoding='utf-8') + row, encoding='utf-8')
    rendered = tomllib.loads(devhost.render(clone, 'c-u1', {}))
    want = {
        'name': 'dev-lab',
        'url': 'https://forge.example/o/dev-lab.git',
        'ref': 'integrate/main',
        'verify': ['tests/*'],
    }
    assert rendered['deploy']['repos'] == [want]


@pytest.mark.parametrize(
    ('seats', 'defect'),
    [
        ('"unlimited"', None),
        ('3', None),
        ('0', None),
        ('"many"', 'declare a positive int'),
        ('-1', 'declare a positive int'),
    ],
)
def test_a_vendor_seat_count_is_a_positive_int_or_unlimited(tmp_path: Path, seats: str, defect: str | None) -> None:
    """A free tool states no license cap (seats = "unlimited", lab_commons.box.machine.UNLIMITED) and renders it."""
    clone = _clone(tmp_path, HOST + f'\n[dev.vendors.femm]\nseats = {seats}\nhome = "C:/femm"\n')
    found = check_host(clone / 'hosts/ws.toml', clone / 'family.toml')
    if defect is None:
        assert found == []
        rendered = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
        declared = tomllib.loads(f's = {seats}')['s']
        assert rendered.get('capabilities', {}).get('femm', {}).get('seats') == (declared or None)
    else:
        assert any('vendors.femm.seats' in line and defect in line for line in found), found


def _git_clone(tmp_path: Path) -> Path:
    """The config source as a real main clone: ``main`` checked out with one commit."""
    clone = _clone(tmp_path)
    git(clone, 'init', '-q', '-b', 'main')
    git(clone, 'add', '.')
    git(clone, '-c', 'user.name=t', '-c', 'user.email=t@example', 'commit', '-q', '-m', 'hosts')
    return clone


def test_render_refuses_a_worktree_source_naming_the_main_clone_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = _git_clone(tmp_path)
    worktree = tmp_path / 'wt'
    git(clone, 'worktree', 'add', '-q', '-b', 'side', str(worktree))
    machine = _write(tmp_path, 'machine/m.toml', LOCAL)
    before = machine.read_bytes()
    assert devhost.main(['--machine', str(machine), 'render', '--host', 'ws', '--from', str(worktree), '--write']) == 2
    said = capsys.readouterr().err
    assert 'is a worktree' in said
    assert 'main clone' in said
    assert machine.read_bytes() == before


def test_a_render_preview_reads_a_worktree_draft_and_says_it_is_not_main(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = _git_clone(tmp_path)
    worktree = tmp_path / 'wt'
    git(clone, 'worktree', 'add', '-q', '-b', 'draft', str(worktree))
    machine = _write(tmp_path, 'machine/m.toml', LOCAL)
    before = machine.read_bytes()
    assert devhost.main(['--machine', str(machine), 'render', '--host', 'ws', '--from', str(worktree)]) == 0
    out = capsys.readouterr()
    assert 'previewed draft' in out.err
    assert git(worktree, 'rev-parse', 'HEAD') in out.err
    assert 'NOT main' in out.err
    assert '[devhost]' in out.out
    assert machine.read_bytes() == before


def test_render_write_refuses_a_detached_source(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = _git_clone(tmp_path)
    git(clone, 'checkout', '-q', '--detach')
    machine = _write(tmp_path, 'machine/m.toml', LOCAL)
    argv = ['--machine', str(machine), 'render', '--host', 'ws', '--from', str(clone), '--write']
    assert devhost.main(argv) == 2
    said = capsys.readouterr().err
    assert 'detached HEAD' in said
    assert 'main checked out and fetched' in said


def test_a_render_preview_of_main_says_no_draft_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = _git_clone(tmp_path)
    machine = _write(tmp_path, 'machine/m.toml', LOCAL)
    assert devhost.main(['--machine', str(machine), 'render', '--host', 'ws', '--from', str(clone)]) == 0
    assert 'previewed draft' not in capsys.readouterr().err


def test_the_render_records_the_source_sha_it_was_rendered_from(tmp_path: Path) -> None:
    clone = _git_clone(tmp_path)
    head = git(clone, 'rev-parse', 'HEAD')
    rendered = tomllib.loads(devhost.render(clone, 'ws', tomllib.loads(LOCAL)))
    assert rendered['devhost']['source_sha'] == head
    assert devhost.drift(rendered) == []


def test_a_hosts_native_build_env_renders_into_its_machine_file(tmp_path: Path) -> None:
    """A light workstation: ``[dev] native_build_env`` renders to ``[devhost]``, where dep reads it."""
    host = HOST.replace(
        'os = "windows"\n', 'os = "windows"\nnative_build_env = { CARGO_PROFILE_RELEASE_LTO = "thin" }\n'
    )
    rendered = tomllib.loads(devhost.render(_clone(tmp_path, host), 'ws', tomllib.loads(LOCAL)))
    assert devdeclared.native_build_env(live=rendered) == {'CARGO_PROFILE_RELEASE_LTO': 'thin'}
