"""CONFIG IS ACCESS, A TASK IS ALLOCATION (CONFIG-IS-ACCESS-TASK-IS-ALLOCATION, user ruling 2026-12-07)."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

import pytest

from dev_lab.dev import allocation, devschema

FAMILY = """\
[[hpc.grant]]
user = "u1"
cluster = "ada"
role = "research"

[[hpc.grant]]
user = "u2"
cluster = "ada"
role = "verification"
"""
WS = """\
[dev]
hpc = ["research"]
hpc_reach = { ada = "direct" }
ref = "integrate/main"
forges = { "forge.example" = ["bot"] }

[dev.vendors.jmag]
seats = 1

[dev.vendors.femm]
seats = 0
"""


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    (tmp_path / 'hosts').mkdir()
    (tmp_path / 'family.toml').write_text(FAMILY, encoding='utf-8')
    (tmp_path / 'hosts' / 'WS.toml').write_text(WS, encoding='utf-8')
    (tmp_path / 'hosts' / 'ada-u1.toml').write_text('[deploy]\nhost = "login"\n', encoding='utf-8')
    return tmp_path


@pytest.mark.parametrize('key', ['use', 'uses', 'for', 'allocate', 'allocation', 'scenario', 'assigned', 'task'])
def test_an_allocation_shaped_key_is_refused_naming_the_rule_and_the_door(key: str) -> None:
    lines = allocation.key_refusals({'dev': {'vendors': {'jmag': {key: 'x'}}}})
    assert len(lines) == 1
    assert f'dev.vendors.jmag.{key}' in lines[0]
    assert allocation.RULE in lines[0]
    assert 'python -m dev_lab.dev.task allocate <task> <host> <account|software>' in lines[0]


def test_an_allocation_table_is_refused_once_and_an_access_word_inside_a_key_is_not() -> None:
    """PLANTED CONTROL: ``in_use`` and ``use_tls`` are access facts measured in hosts-config; ``tasks`` the ledger."""
    assert len(allocation.key_refusals({'allocation': {'WS': {'task': 't'}}})) == 1
    assert allocation.key_refusals({'capabilities': {'jmag': {'in_use': True}}, 'tasks': {'remote': 'r'}}) == []
    assert allocation.key_refusals({'alerts': {'email': {'use_tls': True}}}) == []


def test_devschema_names_the_door_instead_of_an_undeclared_key() -> None:
    lines = devschema.check({'dev': {'ref': 'main', 'hpc': [], 'use': 'jmag'}})
    assert [line for line in lines if 'use' in line] == [allocation.key_refusals({'dev': {'use': 'jmag'}})[0]]
    assert not [line for line in lines if 'not a declared key' in line]
    family = devschema.check_family({'dev': {'scenario': 'a'}})
    assert any(allocation.RULE in line for line in family)


def test_a_value_naming_an_open_task_is_refused_and_a_one_word_slug_is_not_judged() -> None:
    parsed = {'dev': {'note': 'kept for wdg-optimization runs'}, 'components': {'x': {'owner': 'integrator'}}}
    lines = allocation.slug_refusals(parsed, ['wdg-optimization', 'integrator'])
    assert len(lines) == 1
    assert "dev.note names the open task 'wdg-optimization'" in lines[0]
    assert allocation.slug_refusals({'a': 'wdg-optimization-old'}, ['wdg-optimization']) == []


def test_reach_is_what_hosts_config_records(clone: Path) -> None:
    assert allocation.reachable(clone, 'WS') == {'ada-u1', 'bot', 'forge.example/bot', 'jmag'}
    assert allocation.reachable(clone, 'ada-u1') == {'ada-u1'}
    assert allocation.reach_refusal(clone, 'WS', 'jmag') is None
    assert allocation.reach_refusal(clone, 'WS', 'ada-u1') is None


def test_a_vendor_sub_feature_and_an_accounts_vendor_seats_are_reached(clone: Path) -> None:
    """D243, D249: software seats moved under ``[dev.vendors]``; each stays allocatable by its capability name."""
    seats = '\n[dev.vendors.ansys]\nhome = "C:/A"\n\n[dev.vendors.ansys.mapdl]\nseats = 1\n'
    for host in ('WS', 'ada-u1'):
        file = clone / 'hosts' / f'{host}.toml'
        assert allocation.reach_refusal(clone, host, 'mapdl'), 'PLANTED CONTROL: undeclared, it is refused'
        file.write_text(file.read_text(encoding='utf-8') + seats, encoding='utf-8')
        assert allocation.reach_refusal(clone, host, 'mapdl') is None
        assert 'ansys' not in allocation.reachable(clone, host), 'a vendor with no seats of its own'


def test_an_unreached_account_or_software_is_refused_naming_the_reach_row(clone: Path) -> None:
    account = allocation.reach_refusal(clone, 'WS', 'ada-u2')
    assert account is not None
    assert 'hosts/WS.toml [dev] hpc lists "verification" and [dev.hpc_reach] ada' in account
    software = allocation.reach_refusal(clone, 'WS', 'femm')
    assert software is not None
    assert 'hosts/WS.toml [dev.vendors.femm] seats = <n>' in software
    missing = allocation.reach_refusal(clone, 'nobody', 'jmag')
    assert missing is not None
    assert 'no hosts-config file' in missing


def _hint(path: str, tool: str = 'Edit') -> str:
    out = io.StringIO()
    payload = json.dumps({'tool_name': tool, 'tool_input': {'file_path': path}})
    with contextlib.redirect_stdout(out):
        assert allocation.main([], stdin=io.StringIO(payload)) == 0
    return out.getvalue()


def test_an_edit_of_a_host_file_is_reminded_of_the_rule() -> None:
    said = _hint(r'D:\x\hosts-config\hosts\boxa.toml')
    assert json.loads(said)['hookSpecificOutput']['additionalContext'] == allocation.HINT
    assert _hint('D:/x/hosts-config/family.toml') == ''
    assert _hint('src/dev_lab/dev/allocation.py') == ''
    assert _hint('D:/x/hosts/boxa.toml', tool='Read') == ''
