"""A host's CLASS is derived from its declared resources (D243, D247): light below 10 cores or 12 GiB, else strong.

conftest gives each test its own machine home; the hosts-config clone is planted under *tmp_path*.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import hostclass
from dev_lab.dev._task_io import TaskRefused


@pytest.fixture
def hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    clone = tmp_path / 'hosts-config'
    (clone / 'hosts').mkdir(parents=True)
    (clone / 'family.toml').write_text(
        '[profiles.slim.dev]\nnative_build_env = { CARGO_BUILD_JOBS = "1" }\n', encoding='utf-8'
    )
    for host, body in {
        'lighthost': '[dev.resources]\ncores = 4\nlogical_cores = 8\n',
        'stronghost': '[dev.resources]\ncores = 24\nmemory = "64 GiB"\n',
        'vmhost': '[dev.resources]\nlogical_cores = 20\n',
        'profiledhost': 'profile = "slim"\n\n[dev.resources]\ncores = 4\n',
        'ownprofilehost': '[dev]\nnative_build_env = { CARGO_BUILD_JOBS = "1" }\n\n[dev.resources]\ncores = 4\n',
    }.items():
        (clone / 'hosts' / f'{host}.toml').write_text(body, encoding='utf-8')
    monkeypatch.setattr(hostclass, 'hosts_clone', lambda: clone)
    return clone


@pytest.mark.parametrize(
    ('resources', 'expected'),
    [
        ({'cores': 9, 'memory': '64 GiB'}, 'light'),
        ({'cores': 10, 'memory': '64 GiB'}, 'strong'),
        ({'cores': 24, 'memory': '11 GiB'}, 'light'),
        ({'cores': 24, 'memory': '12 GiB'}, 'strong'),
        ({'cores': 9}, 'light'),
        ({'memory': '11 GiB'}, 'light'),
        ({}, 'strong'),
    ],
)
def test_the_class_derives_from_cores_and_memory_at_the_d247_thresholds(resources: dict, expected: str) -> None:
    assert hostclass.LIGHT_BELOW_CORES == 10
    assert hostclass.LIGHT_BELOW_MEMORY == '12 GiB'
    assert hostclass.derive(resources)[0] == expected


def test_a_strong_host_may_be_demoted_to_light() -> None:
    cls, why = hostclass.derive({'cores': 24, 'memory': '64 GiB', 'class': 'light'})
    assert cls == 'light'
    assert 'declared light' in why
    assert hostclass.class_defects({'cores': 24, 'class': 'light'}) == []


@pytest.mark.parametrize('promoted', ['strong', 'heavy'])
def test_a_promotion_is_refused_with_its_door(promoted: str) -> None:
    resources = {'cores': 4, 'class': promoted}
    with pytest.raises(hostclass.PromotionRefused) as refused:
        hostclass.derive(resources)
    said = str(refused.value)
    assert 'never promoted' in said
    assert 'Door:' in said
    assert hostclass.class_defects(resources) == [said]


def test_the_host_of_a_seat_is_its_name_before_the_seat_number() -> None:
    assert hostclass.host_of('lighthost-1') == 'lighthost'
    assert hostclass.host_of('forge-a1') == 'forge-a1'
    assert hostclass.host_of('G') == 'G'


@pytest.mark.usefixtures('hosts')
def test_a_host_file_derives_its_class_and_an_unknown_one_is_strong() -> None:
    assert hostclass.host_class('lighthost') == 'light'
    assert hostclass.describe('lighthost-1') == 'light (4 cores)'
    assert hostclass.describe('stronghost-4') == 'strong (24 cores, 64 GiB)'
    assert hostclass.describe('vmhost-1') == 'strong (no declared cores or memory)'
    assert hostclass.describe('nohost-1') == 'strong (no host file)'


def test_a_host_file_that_cannot_be_read_is_light_and_says_why(hosts: Path) -> None:
    """A second ``profile =`` line is no TOML; read as strong it lifted the limits its four cores set (2026-12-23)."""
    (hosts / 'hosts' / 'lighthost.toml').write_text(
        'profile = "slim"\nprofile = "slim"\n[dev.resources]\ncores = 4\n', encoding='utf-8'
    )
    cls, why = hostclass.class_of('lighthost')
    assert cls == 'light'
    assert why.startswith('unreadable host file')
    assert hostclass.class_of('nosuchhost')[0] == 'strong', 'PLANTED CONTROL: no file at all stays unknown'


def test_a_seat_row_keeps_how_many_one_job_may_run_at_once() -> None:
    dev = {'vendors': {'ansys': {'fluent': {'seats': 1, 'max_parallel': 4}, 'mapdl': {'seats': 1}}}}
    rows = hostclass.capability_rows(dev)
    assert rows['fluent'] == {'seats': 1, 'max_parallel': 4}
    assert rows['mapdl'] == {'seats': 1}


def test_native_heavy_modules_are_rust_crates_and_vendor_runs() -> None:
    assert hostclass.heavy(['rust/crates/solve/fem', 'src/x']) == ['rust/crates/solve/fem']
    assert hostclass.heavy(['src/app/runtime/vendor/jmag']) == ['src/app/runtime/vendor/jmag']
    assert hostclass.heavy(['src/dev_lab/dev', 'tests/unit']) == []


@pytest.mark.usefixtures('hosts')
def test_a_light_seat_given_heavy_modules_is_refused_naming_the_strong_seats() -> None:
    with pytest.raises(TaskRefused) as refused:
        hostclass.refuse_light_heavy('lighthost-1', ['rust/crates/solve'], ['lighthost-1', 'stronghost-4', 'vmhost-1'])
    said = str(refused.value)
    assert 'lighthost-1' in said
    assert '4 cores' in said
    assert 'rust/crates/solve' in said
    assert 'Door' in said
    assert 'stronghost-4' in said
    hostclass.refuse_light_heavy('lighthost-1', ['src/dev_lab/dev'], [])
    hostclass.refuse_light_heavy('stronghost-4', ['rust/crates/solve'], [])


@pytest.mark.usefixtures('hosts')
def test_light_here_names_the_cause_and_the_strong_hosts() -> None:
    said = hostclass.light_here('lighthost')
    assert 'light host: lighthost (4 cores) is light' in said
    assert 'strong host: stronghost' in said
    assert 'vmhost' not in said.split('strong host:')[1]
    assert hostclass.light_here('stronghost') == ''
    assert hostclass.light_here('vmhost') == ''


def test_heavy_work_names_native_builds_long_solves_and_vendor_runs_case_insensitively() -> None:
    for title in ('Native build of the solver', 'cargo test', 'maturin develop', 'a LONG SOLVE sweep', 'JMAG run'):
        assert hostclass.heavy_work(title), title
    assert not hostclass.heavy_work('fix a docstring')


@pytest.mark.usefixtures('hosts')
def test_a_light_host_builds_native_under_its_build_profile_in_its_profile_or_host_file() -> None:
    # A light host MAY build native under its low-memory profile (D2 2026-12-08; D243: it may live in a profile);
    # it is only not assigned heavy items.
    assert hostclass.native_build_held('profiledhost') == ''
    assert hostclass.native_build_held('ownprofilehost') == ''
    assert 'light host: lighthost' in hostclass.native_build_held('lighthost')
    assert 'native_build_env' in hostclass.native_build_held('lighthost')
    assert 'hosts/lighthost.toml' in hostclass.native_build_held('lighthost')
    assert hostclass.native_build_held('stronghost') == ''
    assert hostclass.light_here('profiledhost') != ''  # task next still skips heavy items there


@pytest.mark.usefixtures('hosts')
def test_heavy_compute_follows_the_class_strong_runs_it_light_and_unknown_never() -> None:
    """D249: the 2026-11-26 no-heavy rule is lifted for a strong host only; an unknown figure is not strong enough.

    PLANTED CONTROL: before the ruling no workstation ran heavy compute, whatever its class.
    """
    assert hostclass.runs_heavy('stronghost')
    assert not hostclass.runs_heavy('lighthost')
    assert not hostclass.runs_heavy('vmhost'), 'no declared cores or memory: never heavy'
    assert not hostclass.runs_heavy('nohost')
    assert hostclass.runs_heavy_resources({'cores': 24, 'memory': '64 GiB'})
    assert not hostclass.runs_heavy_resources({'cores': 24, 'memory': '64 GiB', 'class': 'light'}), 'demoted'
    assert not hostclass.runs_heavy_resources({'cores': 4, 'class': 'strong'}), 'a refused promotion runs none'


def test_a_host_file_declaring_heavy_compute_is_refused_with_its_door() -> None:
    """D249: ``[capabilities.heavy_compute]`` is derived from the class; a declared one is refused by name."""
    (line,) = hostclass.heavy_capability_defects({'capabilities': {'heavy_compute': {}}})
    assert 'derived from the host class' in line
    assert 'Door:' in line
    assert hostclass.heavy_capability_defects({'capabilities': {'workstation': {}}}) == []
