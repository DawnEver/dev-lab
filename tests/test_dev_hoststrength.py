"""A WEAK HOST takes no native-heavy item (user ruling 2026-12-06): strength from hosts-config's declared ``cores``.

conftest gives each test its own machine home; the hosts-config clone is planted under *tmp_path*.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import hoststrength
from dev_lab.dev._task_io import TaskRefused


@pytest.fixture
def hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    clone = tmp_path / 'hosts-config'
    (clone / 'hosts').mkdir(parents=True)
    for host, resources in {
        'weakhost': 'cores = 4\nlogical_cores = 8',
        'stronghost': 'cores = 24\nlogical_cores = 24',
        'vmhost': 'logical_cores = 20',
        'profiledhost': 'cores = 4\nlogical_cores = 8',
    }.items():
        (clone / 'hosts' / f'{host}.toml').write_text(f'[dev.resources]\n{resources}\n', encoding='utf-8')
    profile = '[dev]\nnative_build_env = { CARGO_PROFILE_RELEASE_LTO = "thin", CARGO_BUILD_JOBS = "1" }\n'
    hostfile = clone / 'hosts' / 'profiledhost.toml'
    hostfile.write_text(profile + hostfile.read_text(encoding='utf-8'), encoding='utf-8')
    monkeypatch.setattr(hoststrength, 'hosts_clone', lambda: clone)
    return clone


def test_the_host_of_a_seat_is_its_name_before_the_seat_number() -> None:
    assert hoststrength.host_of('weakhost-1') == 'weakhost'
    assert hoststrength.host_of('forge-a1') == 'forge-a1'
    assert hoststrength.host_of('G') == 'G'


@pytest.mark.usefixtures('hosts')
def test_below_eight_declared_cores_is_weak_and_a_missing_cores_is_not() -> None:
    assert hoststrength.WEAK_BELOW_CORES == 8
    assert hoststrength.strength('weakhost-1') == 'weak (4 cores)'
    assert hoststrength.strength('stronghost-4') == 'strong (24 cores)'
    assert hoststrength.strength('vmhost-1') == 'strong (no declared cores)'
    assert hoststrength.strength('nohost-1') == 'strong (no host file)'


def test_native_heavy_modules_are_rust_crates_and_vendor_runs() -> None:
    assert hoststrength.heavy(['rust/crates/solve/fem', 'src/x']) == ['rust/crates/solve/fem']
    assert hoststrength.heavy(['src/app/runtime/vendor/jmag']) == ['src/app/runtime/vendor/jmag']
    assert hoststrength.heavy(['src/dev_lab/dev', 'tests/unit']) == []


@pytest.mark.usefixtures('hosts')
def test_a_weak_seat_given_heavy_modules_is_refused_naming_the_strong_seats() -> None:
    with pytest.raises(TaskRefused) as refused:
        hoststrength.refuse_weak_heavy('weakhost-1', ['rust/crates/solve'], ['weakhost-1', 'stronghost-4', 'vmhost-1'])
    said = str(refused.value)
    assert 'weakhost-1' in said
    assert '4 cores' in said
    assert 'rust/crates/solve' in said
    assert 'Door' in said
    assert 'stronghost-4' in said
    assert 'vmhost-1' in said
    hoststrength.refuse_weak_heavy('weakhost-1', ['src/dev_lab/dev'], [])
    hoststrength.refuse_weak_heavy('stronghost-4', ['rust/crates/solve'], [])


@pytest.mark.usefixtures('hosts')
def test_weak_here_names_the_cause_and_the_strong_hosts() -> None:
    said = hoststrength.weak_here('weakhost')
    assert 'weak host: weakhost has 4 physical cores < 8' in said
    assert 'strong host: stronghost' in said
    assert 'vmhost' not in said.split('strong host:')[1]
    assert hoststrength.weak_here('stronghost') == ''
    assert hoststrength.weak_here('vmhost') == ''


def test_heavy_work_names_native_builds_long_solves_and_vendor_runs_case_insensitively() -> None:
    for title in ('Native build of the solver', 'cargo test', 'maturin develop', 'a LONG SOLVE sweep', 'JMAG run'):
        assert hoststrength.heavy_work(title), title
    assert not hoststrength.heavy_work('fix a docstring')


@pytest.mark.usefixtures('hosts')
def test_a_weak_host_declaring_a_build_profile_builds_and_one_without_is_refused_naming_the_row() -> None:
    assert hoststrength.is_weak('profiledhost-1')
    assert hoststrength.weak_here('profiledhost') == ''
    said = hoststrength.weak_here('weakhost')
    assert 'native_build_env' in said
    assert 'hosts/weakhost.toml' in said
