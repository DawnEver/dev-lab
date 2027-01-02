"""A bare cargo build in a family checkout is refused toward the boxed door, which claims the box (consumer #705)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from lab_commons.box import GB, ProcessEnd, Refused

from dev_lab.dev import agenthooks, cargobox, heavybox
from dev_lab.dev._deny_cargo_row import BOXED_CARGO
from dev_lab.dev.hook_adoption import HookAdoption, render
from dev_lab.dev.venvpath import DOOR_SLOT, PYTHON_SLOT
from tests._box_fake import record

#: The LIVE command (consumer #705 comment 101384): it held 17.6 GB outside the box ledger.
LIVE = 'cargo test -j 2 --release -p mesh-core --lib -- planar --test-threads=1'


@pytest.fixture(scope='module')
def rules(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp('rules') / 'deny-rules.json'
    path.write_text(render(HookAdoption(app_name='suite', remedies={})), encoding='utf-8')
    return path


def test_the_live_bare_cargo_test_is_refused_naming_the_boxed_door(rules: Path) -> None:
    reason = agenthooks.decide(LIVE, rules)
    assert reason is not None, 'the live 17.6 GB cargo test ran outside the box unrefused'
    assert 'BOXED-CARGO' in reason
    assert 'dev_lab.dev.cargobox' in reason


@pytest.mark.parametrize(
    'command',
    ['cargo build --release', 'cargo clippy --all-targets', 'cargo bench', 'cargo run -p x', 'cargo +nightly test'],
)
def test_every_compiling_cargo_verb_is_refused(rules: Path, command: str) -> None:
    assert agenthooks.decide(command, rules) is not None


@pytest.mark.parametrize(
    'command',
    ['cargo fmt --check', f'.venv/Scripts/python.exe -m dev_lab.dev.cargobox -- {LIVE}', 'git commit -m "cargo test"'],
)
def test_light_cargo_and_the_door_itself_stay_open(rules: Path, command: str) -> None:
    assert agenthooks.decide(command, rules) is None


@pytest.fixture
def enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())


@pytest.mark.usefixtures('enforced')
def test_the_door_runs_the_live_command_in_the_box_at_the_crate_cost(tmp_path: Path) -> None:
    (tmp_path / 'Cargo.toml').write_text('[workspace]\n', encoding='utf-8')
    cost = {'cpu': 3.0, 'mem_gb': 20.0}
    spelled, record = cargobox.spelled(LIVE.split()[1:], root=tmp_path, cost=cost, outcome=tmp_path / 'o.json')
    assert record == tmp_path / 'o.json'
    assert spelled[spelled.index('--mem-gb') + 1] == '20'
    child = spelled[spelled.index('--') + 1 :]
    assert child == [
        'cargo',
        'test',
        '-j',
        '3',
        '--release',
        '-p',
        'mesh-core',
        '--lib',
        '--',
        'planar',
        '--test-threads=1',
    ]  # one -j, the claim's: main sets the claim's cpu to the caller's own -j (fitted)


@pytest.mark.parametrize('jobs', [['-j', '2'], ['-j2'], ['--jobs', '2'], ['--jobs=2']])
def test_every_spelling_of_jobs_gives_way_to_the_claim(jobs: list[str]) -> None:
    assert cargobox.unjobbed(['build', *jobs, '--', '-j', 'x']) == ['build', '--', '-j', 'x']


def test_the_manifest_is_the_named_one_else_the_nearest(tmp_path: Path) -> None:
    (tmp_path / 'Cargo.toml').write_text('[workspace]\n', encoding='utf-8')
    (tmp_path / 'rust' / 'a').mkdir(parents=True)
    (tmp_path / 'rust' / 'Cargo.toml').write_text('[workspace]\n', encoding='utf-8')
    assert cargobox.manifest(['test'], root=tmp_path, cwd=tmp_path / 'rust' / 'a') == 'rust/Cargo.toml'
    assert cargobox.manifest(['test', '--manifest-path', 'x/Cargo.toml'], root=tmp_path, cwd=tmp_path) == 'x/Cargo.toml'


def test_a_door_line_with_no_cargo_verb_is_refused_by_name(capsys: pytest.CaptureFixture[str]) -> None:
    assert cargobox.main(['--']) == 2
    assert 'cargobox: refused' in capsys.readouterr().err


def test_the_boxed_cargo_door_names_the_kit_that_refused_not_the_target_venv() -> None:
    """Consumer #2077: the door spelled with the TARGET's interpreter named a module an older lane venv lacked.

    The family door carries ``{door}`` (the kit that rendered the refusal); ``{python}`` would be the lane's own.
    """
    remedy = str(BOXED_CARGO['remedy'])
    assert f'{DOOR_SLOT} -m dev_lab.dev.cargobox' in remedy
    assert f'{PYTHON_SLOT} -m dev_lab.dev.cargobox' not in remedy, 'PLANTED CONTROL: the target-venv spelling'


def _door_ends(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, what: ProcessEnd | Refused | None) -> None:
    """The box run ends with exit 0 after writing *what* (``None``: no record) -- the code alone never decides."""
    (tmp_path / 'Cargo.toml').write_text('[workspace]\n', encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cargobox, 'origin_url', lambda _root: '')
    monkeypatch.setattr(cargobox.buildidentity, 'identity', lambda _folder: 'src')
    monkeypatch.setattr(heavybox, 'reach_mem_gb', lambda: 64.0)

    def ran(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        record(argv, what)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(cargobox._door, 'run', ran)


@pytest.mark.usefixtures('enforced')
@pytest.mark.parametrize(
    ('what', 'said'),
    [
        (Refused('cargo: not admitted -- OUT OF REACH -- needs 8.0 GB'), 'NOT RUN'),
        # v1 gap D: a STUCK AT THE HEAD wait that then left the queue never ran cargo -- NOT RUN, never 0
        (Refused('cargo: not admitted -- no room within the queue limit -- 8 cores held'), 'NOT RUN'),
        (None, 'the box crashed'),
    ],
)
def test_a_refusal_or_a_missing_record_exits_nonzero_even_when_the_box_exits_0(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    what: Refused | None,
    said: str,
) -> None:
    """dev-lab #1381: a refused (OUT OF REACH) or record-less box run exited 0 through the door."""
    _door_ends(monkeypatch, tmp_path, what)
    assert cargobox.main(['--', 'cargo', 'test', '-p', 'mesh-core']) != 0
    assert said in capsys.readouterr().err


@pytest.mark.usefixtures('enforced')
def test_a_clean_box_run_exits_0(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """PLANTED CONTROL: the box ran cargo to its end and recorded it -- the door passes its 0 on."""
    _door_ends(monkeypatch, tmp_path, ProcessEnd(0, 'exit', GB, 1.0, 1.0, 'fake', 'k', None))
    assert cargobox.main(['--', 'cargo', 'test', '-p', 'mesh-core']) == 0


#: The WS5 deadlock (2026-12-08): a 13.15 GB claim learned at -j 4 on a box with 12 GB usable waited forever.
WS5 = {'cpu': 4.0, 'mem_gb': 13.15}
BOX_GB = 12.0


@pytest.mark.parametrize('jobs', [['-j', '1'], ['-j1'], ['--jobs', '1'], ['--jobs=1']])
def test_the_callers_own_jobs_is_read_never_stripped(jobs: list[str]) -> None:
    assert cargobox.asked_jobs(['test', *jobs, '--', '-j', '9']) == 1
    assert cargobox.asked_jobs(['test', '--', '-j', '9']) is None


def test_the_claim_scales_with_the_job_count() -> None:
    assert cargobox.scaled(WS5, 4)['mem_gb'] == pytest.approx(13.15, abs=1e-9)
    one = cargobox.scaled(WS5, 1)
    assert one == {'cpu': 1.0, 'mem_gb': pytest.approx(1.0 + 12.15 / 4, abs=1e-3)}


def test_an_explicit_j1_is_kept_and_fits_the_ws5_box() -> None:
    claim, said = cargobox.fitted(WS5, 1, BOX_GB)
    assert claim is not None
    assert claim['cpu'] == 1
    assert claim['mem_gb'] <= BOX_GB
    assert not said


def test_the_default_jobs_lowers_to_the_largest_that_fits_and_says_so() -> None:
    claim, said = cargobox.fitted(WS5, None, BOX_GB)
    assert claim is not None
    assert claim['cpu'] == 3  # 1 + 3 * 3.0375 = 10.11 GB fits; -j 4 (13.15 GB) does not
    assert 'lowered from 4 to 3' in said


def test_an_explicit_jobs_that_cannot_fit_is_refused_naming_one_that_does() -> None:
    claim, said = cargobox.fitted(WS5, 4, BOX_GB)
    assert claim is None
    assert 'ask -j 3' in said


def test_when_even_j1_cannot_fit_it_refuses_naming_the_cause_and_the_doors() -> None:
    claim, said = cargobox.fitted(WS5, None, 3.0)
    assert claim is None
    assert 'even -j 1' in said
    assert 'tests/rust' in said
    assert 'D632' in said


def test_the_usable_memory_is_the_total_less_the_reserve() -> None:
    assert 0 < heavybox.usable_mem_gb() < float('inf')


def test_a_learned_claim_is_capped_at_the_box(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heavybox, 'usable_mem_gb', lambda: BOX_GB)
    monkeypatch.setitem(heavybox.CARGO_COST, 'cpu', float(heavybox.CARGO_CPUS))
    measured = heavybox.learned.Run(13.15 / heavybox.learned.BOX_HEADROOM, 1.0, 1.0)
    monkeypatch.setattr(heavybox.learned, 'run_of', lambda _r, producer, _n: measured if '@' in producer else None)
    assert heavybox.cargo_cost(repo='r', crate='c', source='s')['mem_gb'] == BOX_GB
    raw = heavybox.cargo_cost(repo='r', crate='c', source='s', cap_gb=float('inf'))
    assert raw['mem_gb'] == pytest.approx(13.15, abs=1e-9)


@pytest.mark.usefixtures('enforced')
def test_the_door_runs_the_ws5_case_at_the_callers_j1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """End to end: the deadlocked WS5 line now runs, at -j 1 and a claim within the box."""
    _door_ends(monkeypatch, tmp_path, ProcessEnd(0, 'exit', GB, 1.0, 1.0, 'fake', 'k', None))
    monkeypatch.setattr(heavybox, 'reach_mem_gb', lambda: BOX_GB)
    monkeypatch.setattr(heavybox, 'cargo_cost', lambda **_k: dict(WS5))
    seen: list[list[str]] = []
    ran = cargobox._door.run
    monkeypatch.setattr(cargobox._door, 'run', lambda argv, **kw: (seen.append(argv), ran(argv, **kw))[1])
    assert cargobox.main(['--', 'cargo', 'test', '-j', '1', '-p', 'mesh-core']) == 0
    child = seen[0][seen[0].index('--') + 1 :]
    assert child[:4] == ['cargo', 'test', '-j', '1']
    assert float(seen[0][seen[0].index('--mem-gb') + 1]) <= BOX_GB


@pytest.mark.parametrize(
    ('args', 'key'),
    [
        (['check', '-p', 'native_core', '--tests'], 'Cargo.toml#check -p native_core'),
        (['test', '--package=b', '-p', 'a', '--', '-p', 'x'], 'Cargo.toml#test -p a -p b'),
        (['check', '-pa'], 'Cargo.toml#check -p a'),
        (['test', '--workspace', '-p', 'a'], 'Cargo.toml'),
        (['test', '--tests'], 'Cargo.toml'),
        (['check', '--workspace', '-p', 'a'], 'Cargo.toml#check'),
        (['clippy'], 'Cargo.toml#clippy'),
    ],
)
def test_a_package_selection_is_learned_under_its_own_key(args: list[str], key: str) -> None:
    """v1 c165803: the key names the selected packages and the verb; a whole linked build keeps the manifest."""
    assert cargobox.priced_as(args, 'Cargo.toml') == key


def test_a_package_check_is_priced_for_the_package_not_the_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    """v1 c165803: `check -p <crate>` asked the workspace's 10.7 GB; unmeasured, it claims the package cold.

    The width is pinned at :data:`~dev_lab.dev.heavybox.CARGO_CPUS`, where a measure is kept, so a runner of other
    cores claims it as measured; the table is this one, under the current producer only (no old row to rewrite).
    """
    monkeypatch.setitem(heavybox.CARGO_COST, 'cpu', float(heavybox.CARGO_CPUS))
    learned: dict[tuple[str, ...], heavybox.learned.Run] = {
        ('Cargo.toml',): heavybox.learned.Run(10.7 / heavybox.learned.BOX_HEADROOM, 1.0, 1.0)
    }
    monkeypatch.setattr(
        heavybox.learned,
        'run_of',
        lambda _r, producer, key: learned.get(tuple(key)) if producer == heavybox.CARGO_PRODUCER else None,
    )
    whole = cargobox.priced('Cargo.toml', 'Cargo.toml', repo='r', source='s')
    assert whole['mem_gb'] == pytest.approx(10.7, abs=1e-9), 'PLANTED CONTROL: the workspace keeps its own measure'
    one = cargobox.priced_as(['check', '-p', 'native_core'], 'Cargo.toml')
    cold = cargobox.priced(one, 'Cargo.toml', repo='r', source='s')
    assert cold['mem_gb'] == pytest.approx(heavybox.CARGO_PACKAGE_MEM_GB, abs=1e-9)
    assert cold['mem_gb'] < heavybox.CARGO_MEM_GB
    learned[(one,)] = heavybox.learned.Run(2.0 / heavybox.learned.BOX_HEADROOM, 1.0, 1.0)
    measured = cargobox.priced(one, 'Cargo.toml', repo='r', source='s')
    assert measured['mem_gb'] == pytest.approx(2.0, abs=1e-9), 'its own learned measure, once it has one'


#: The crate peak whose claim (times the headroom) lowered to -j 1 asks exactly 3.0 GB: the 2026-12-11 kill.
_AT_3GB_J1 = (heavybox.CARGO_FLOOR_GB + 2.0 * heavybox.CARGO_COST['cpu']) / heavybox.learned.BOX_HEADROOM


@pytest.mark.usefixtures('enforced')
def test_a_kill_at_a_lowered_jobs_raises_the_next_claim_and_names_the_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Windows box (2026-12-11): -j lowered to fit 3.x GB usable, killed at 3.0 GB three times, the claim never rose.

    The kill at -j 1 was learned as if measured at the full ``-j`` (``heavybox.jobs``), below the crate's known
    measure, so nothing grew; it is learned at the jobs it ran at, and the kill names the cap that lowered it.
    """
    monkeypatch.setattr(heavybox.learned, 'directory', lambda: tmp_path / 'learned')
    _door_ends(monkeypatch, tmp_path, ProcessEnd(-1, 'memory', 3 * GB, 9.0, 9.0, 'fake', 'k', None))
    monkeypatch.setattr(cargobox, 'origin_url', lambda _root: 'https://g/v1.git')
    monkeypatch.setattr(heavybox, 'reach_mem_gb', lambda: 3.2)
    args = ['--', 'cargo', 'test', '-p', 'compile_discretize']
    key = cargobox.priced_as(args[2:], 'Cargo.toml')
    heavybox.learned.record_run(
        'https://g/v1.git', heavybox.CARGO_PRODUCER, (key,), heavybox.learned.Run(_AT_3GB_J1, 1.0, 1.0), ended='exit'
    )
    before, _ = cargobox.fitted(cargobox.priced(key, 'Cargo.toml', repo='https://g/v1.git', source='src'), None, 9e9)
    assert cargobox.main(args) != 0
    err = capsys.readouterr().err
    assert 'usable 3.2 GB' in err
    assert '[reserve]' in err
    assert 'CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0' in err
    after, _ = cargobox.fitted(cargobox.priced(key, 'Cargo.toml', repo='https://g/v1.git', source='src'), None, 9e9)
    assert before is not None
    assert after is not None
    assert (
        cargobox.scaled(after, 1)['mem_gb'] > 3.0 * heavybox.learned.BOX_HEADROOM > cargobox.scaled(before, 1)['mem_gb']
    )


def test_a_refused_cargo_test_teaches_that_tests_belong_to_the_forge() -> None:
    """c161233: four seats posted BLOCKED on a local memory/disk refusal of ``cargo test``; it is not a block (D632)."""
    taught = cargobox.taught(['test', '-p', 'mesh-core', '--lib'], ('NOT RUN -- the box did not admit it',))
    assert taught[-1] == heavybox.forge_door('mesh-core')
    assert 'tests run on the forge' in taught[-1]
    assert '`cargo check -p mesh-core --tests`' in taught[-1]
    assert '(D632)' in taught[-1]
    assert '`cargo check -p <crate> --tests`' in heavybox.forge_door(None)
    assert cargobox.taught(['nextest', 'run', '--package=mesh-core'], ('cut',))[-1] == heavybox.forge_door('mesh-core')


def test_a_refused_build_keeps_its_cut_unchanged() -> None:
    """PLANTED CONTROL: a refused ``cargo build`` is no test run -- no forge door is appended."""
    assert cargobox.taught(['build', '-p', 'mesh-core'], ('cut',)) == ('cut',)


#: The live litz_winding ask (a consumer, 2026-12-11): 36.132 GB learned at -j 4; the 63.7 GB box reaches ~34.7 GB.
LITZ = {'cpu': 4.0, 'mem_gb': 36.132}
LITZ_REACH_GB = 34.7


def test_the_cargo_build_jobs_variable_is_the_callers_jobs() -> None:
    """(c) ``CARGO_BUILD_JOBS`` lowers the ask like ``-j``; an explicit ``-j`` wins over it."""
    assert cargobox.asked_jobs(['test'], env={'CARGO_BUILD_JOBS': '2'}) == 2
    assert cargobox.asked_jobs(['test', '-j', '3'], env={'CARGO_BUILD_JOBS': '2'}) == 3
    assert cargobox.asked_jobs(['test'], env={'CARGO_BUILD_JOBS': 'default'}) is None
    assert cargobox.asked_jobs(['test'], env={}) is None


def test_a_smaller_job_count_lowers_the_live_ask() -> None:
    # GB: float rounding only
    assert cargobox.scaled(LITZ, 2)['mem_gb'] < cargobox.scaled(LITZ, 4)['mem_gb'] == pytest.approx(36.132, abs=1e-9)


def test_an_ask_past_the_reach_is_refused_at_once_as_exceeding_usable_memory() -> None:
    """(a) the live -j 4 ask can never be free: refused now naming the cause and doors, never "wait for drain"."""
    claim, said = cargobox.fitted(LITZ, 4, LITZ_REACH_GB)
    assert claim is None
    assert 'exceeds usable memory' in said
    assert 'outside the box ledger' in said
    assert 'ask -j 3' in said
    assert 'drain' not in said


def test_the_default_jobs_is_capped_at_the_reach() -> None:
    claim, said = cargobox.fitted(LITZ, None, LITZ_REACH_GB)
    assert claim is not None
    assert claim['mem_gb'] <= LITZ_REACH_GB
    assert 'lowered from 4 to 3' in said


@pytest.mark.usefixtures('enforced')
def test_the_door_fits_the_claim_to_the_reach_not_the_total(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The door reads the reach (memory held outside the ledger counts), never the bare total less the reserve."""
    _door_ends(monkeypatch, tmp_path, None)
    monkeypatch.setattr(heavybox, 'usable_mem_gb', lambda: 57.3)
    monkeypatch.setattr(heavybox, 'reach_mem_gb', lambda: LITZ_REACH_GB)
    monkeypatch.setattr(heavybox, 'cargo_cost', lambda **_k: dict(LITZ))
    assert cargobox.main(['--', 'cargo', 'test', '-j', '4', '--release', '-p', 'x']) == 2


def _door_ends_in_turn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ends: list[ProcessEnd | Refused | None], reach_gb: float
) -> list[list[str]]:
    """The box run ends with each of *ends* in turn at *reach_gb*; the box argvs it was handed, in order."""
    _door_ends(monkeypatch, tmp_path, None)
    monkeypatch.setattr(heavybox, 'reach_mem_gb', lambda: reach_gb)
    seen: list[list[str]] = []

    def ran(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        seen.append(list(argv))
        record(argv, ends[len(seen) - 1])
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(cargobox._door, 'run', ran)
    return seen


def _jobs_of(argv: list[str]) -> int:
    return int(argv[argv.index('-j') + 1])


#: The box's refusal of a claim the free memory moved under (2026-12-15: 10.7 GB asked, 10.6 GB free at admission).
_MOVED = Refused(
    'cargo clippy:x: not admitted -- OUT OF REACH -- needs 10.7 GB; this box has at most 10.6 GB free outside the '
    'ledger, so it cannot start even once every claim ends'
)
_CLEAN = ProcessEnd(0, 'exit', GB, 1.0, 1.0, 'fake', 'k', None)


@pytest.mark.usefixtures('enforced')
def test_an_admission_out_of_reach_lowers_the_default_jobs_and_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The reach read before admission (10.74 GB) passed a claim the box found 0.1 GB short: refit, not refuse."""
    seen = _door_ends_in_turn(monkeypatch, tmp_path, [_MOVED, _CLEAN], 10.74)
    monkeypatch.setattr(heavybox, 'cargo_cost', lambda **_k: {'cpu': 4.0, 'mem_gb': 10.738})
    assert cargobox.main(['--', 'cargo', 'clippy', '--workspace']) == 0
    assert len(seen) == 2
    assert _jobs_of(seen[1]) < _jobs_of(seen[0])
    assert 'admission found less memory' in capsys.readouterr().err


@pytest.mark.usefixtures('enforced')
def test_an_admission_out_of_reach_keeps_an_asked_jobs_and_names_the_doors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: the caller's own -j is never lowered; the refusal names the door past it."""
    seen = _door_ends_in_turn(monkeypatch, tmp_path, [_MOVED, _CLEAN], 10.74)
    monkeypatch.setattr(heavybox, 'cargo_cost', lambda **_k: {'cpu': 4.0, 'mem_gb': 10.738})
    assert cargobox.main(['--', 'cargo', 'clippy', '-j', '4', '--workspace']) != 0
    assert len(seen) == 1
    err = capsys.readouterr().err
    assert 'NOT RUN' in err
    assert '-p <crate>' in err


@pytest.mark.usefixtures('enforced')
def test_a_memory_kill_retries_once_at_the_claim_it_learned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """2026-12-15: ``clippy -p <pyo3 crate>`` died at its 3.0 GB cap, printing a crash; the box retries it at more."""
    monkeypatch.setattr(heavybox.learned, 'directory', lambda: tmp_path / 'learned')
    killed = ProcessEnd(-1, 'memory', 3 * GB, 9.0, 9.0, 'fake', 'k', None)
    seen = _door_ends_in_turn(monkeypatch, tmp_path, [killed, _CLEAN], 32.0)
    monkeypatch.setattr(cargobox, 'origin_url', lambda _root: 'https://g/v1.git')
    assert cargobox.main(['--', 'cargo', 'clippy', '-p', 'native']) == 0
    assert len(seen) == 2
    err = capsys.readouterr().err
    assert 'retrying once' in err
    assert 'bus error' in err


@pytest.mark.usefixtures('enforced')
def test_a_second_memory_kill_is_refused_naming_the_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: one retry, never a loop; the second kill exits nonzero naming the box's cap."""
    monkeypatch.setattr(heavybox.learned, 'directory', lambda: tmp_path / 'learned')
    killed = ProcessEnd(-1, 'memory', 3 * GB, 9.0, 9.0, 'fake', 'k', None)
    seen = _door_ends_in_turn(monkeypatch, tmp_path, [killed, killed, _CLEAN], 32.0)
    monkeypatch.setattr(cargobox, 'origin_url', lambda _root: 'https://g/v1.git')
    assert cargobox.main(['--', 'cargo', 'clippy', '-p', 'native']) != 0
    assert len(seen) == 2
    assert 'the box killed cargo at its declared memory claim' in capsys.readouterr().err


def test_the_hosts_declared_compile_jobs_hold_where_the_caller_says_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """2027-01-02: a host ruled to one compile job ran a ``cargo check`` at two, for only its builds read the rule."""
    monkeypatch.setattr(cargobox, 'native_build_env', lambda: {'CARGO_BUILD_JOBS': '1'})
    assert cargobox.asked_jobs(['check'], {}) == 1
    assert cargobox.asked_jobs(['check', '-j', '3'], {}) == 3, 'PLANTED CONTROL: the caller says it'
    assert cargobox.asked_jobs(['check'], {'CARGO_BUILD_JOBS': '2'}) == 2
    monkeypatch.setattr(cargobox, 'native_build_env', dict)
    assert cargobox.asked_jobs(['check'], {}) is None
