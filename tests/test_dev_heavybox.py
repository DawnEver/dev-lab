"""HEAVY NATIVE WORK TAKES THE BOX (part E, 2026-11-29): a cargo build claims a declared cost; a light one does not."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from lab_commons.box import GB, Capacity, Holding, ProcessEnd, Refused, hold, write_ended
from lab_commons.box.ledger import BOX_ENV, INSIDE_ENV
from lab_commons.compute import learned

from dev_lab.dev import cargoargv, cargostep, heavybox
from tests._box_fake import ended, quiet, record

_CARGO_TEST = ['cargo', 'test', '--manifest-path', 'Cargo.toml', '--workspace', '--locked']


@pytest.fixture
def outside_a_claim(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A session's own shell: no enclosing claim, an enforced platform, a ledger of the test's own."""
    monkeypatch.delenv(INSIDE_ENV, raising=False)
    monkeypatch.setenv(BOX_ENV, str(tmp_path / 'box.sqlite'))
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())  # enforced here; sys.platform stays real
    monkeypatch.setattr(heavybox, 'usable_mem_gb', lambda: 64.0)  # a box larger than every claim here (CI: 7 GB macOS)


@pytest.mark.usefixtures('outside_a_claim')
def test_a_cargo_build_runs_through_the_box_at_its_declared_cost(tmp_path: Path) -> None:
    outcome = tmp_path / 'outcome.json'
    spelled, kept = heavybox.boxed(_CARGO_TEST, 'test', root=tmp_path, queue_s=60, outcome=outcome)
    cores = str(heavybox.jobs())
    assert kept == outcome
    assert spelled[1:4] == ['-m', 'lab_commons.box', 'run']
    assert spelled[spelled.index('--cpu') + 1] == cores
    assert spelled[spelled.index('--mem-gb') + 1] == f'{heavybox.CARGO_MEM_GB:g}'
    assert spelled[spelled.index('--wall') + 1] == str(heavybox.CARGO_WALL_S)
    assert spelled[spelled.index('--what') + 1].startswith('cargo test:')
    child = spelled[spelled.index('--') + 1 :]
    assert child == ['cargo', 'test', '-j', cores, *_CARGO_TEST[2:]]  # declared == used


def test_a_cargo_build_claims_no_more_cores_than_the_box_can_admit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hosted runner's 4 cores less the box margin are 3 usable: a 4-core claim was never admitted (v1 #1276).

    Leave room for activity outside the claim ledger if the desired job width would occupy the entire usable partition.
    """
    monkeypatch.setattr(heavybox.os, 'cpu_count', lambda: 4)
    monkeypatch.setattr(heavybox, 'section', lambda name: {'cpu_margin': 1} if name == 'reserve' else {})
    assert heavybox.usable_cpus() == 3.0
    assert heavybox.jobs() == 2, 'the hosted runner had 2.99803 cores free after external activity'
    with monkeypatch.context() as fractional:
        fractional.setattr(heavybox, 'usable_cpus', lambda: 3.5)
        assert heavybox.jobs() == 3, 'an already fractional remainder leaves headroom without removing another worker'
    monkeypatch.setattr(heavybox.os, 'cpu_count', lambda: 8)
    monkeypatch.setattr(heavybox, 'section', lambda _name: {'cpu_margin': 0})
    assert heavybox.jobs() == heavybox.CARGO_CPUS, 'PLANTED CONTROL: no margin, the declared need'
    monkeypatch.setattr(heavybox.os, 'cpu_count', lambda: 1)
    monkeypatch.setattr(heavybox, 'section', lambda _name: {'cpu_margin': 1, 'cpu_margin_share': 0.5})
    assert heavybox.jobs() == heavybox.CARGO_FLOOR_CPUS


@pytest.mark.usefixtures('outside_a_claim')
def test_a_cargo_step_runs_at_exactly_the_cores_its_cost_claims(tmp_path: Path) -> None:
    """v1 #1278: declared == used -- the ``-j`` is the claim's cpu, whatever cost the step was priced at."""
    cost = {'cpu': 2, 'mem_gb': 3.0}
    spelled, _ = heavybox.boxed(_CARGO_TEST, 'test', root=tmp_path, queue_s=60, outcome=tmp_path / 'o.json', cost=cost)
    child = spelled[spelled.index('--') + 1 :]
    assert spelled[spelled.index('--cpu') + 1] == '2'
    assert child[child.index('-j') + 1] == '2'


def test_a_native_sync_declares_one_crate_build_at_the_cores_it_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A dep sync's maturin build is ONE crate, not a workspace's test binaries (2026-12-01: 8 GB asked, 5.2 free).

    It claims :data:`heavybox.SYNC_JOBS` cores, and runs cargo at exactly those cores.
    """
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    cost = heavybox.build_cost(native=True, repo='', source='s')
    assert cost['cpu'] == heavybox.SYNC_JOBS
    assert cost['mem_gb'] < 5.2, 'admitted on the box this wall was measured on'
    assert heavybox.build_env(cost) == {'CARGO_BUILD_JOBS': str(heavybox.SYNC_JOBS)}  # declared == used
    assert heavybox.build_cost(native=False, repo='', source='s') == {}
    assert heavybox.build_env({}) == {}, 'PLANTED CONTROL: a pure-Python sync bounds nothing'


@pytest.mark.usefixtures('outside_a_claim')
def test_a_light_cargo_command_is_never_boxed(tmp_path: Path) -> None:
    """PLANTED CONTROL: ``cargo fmt`` compiles nothing, so it claims nothing and runs as spelled."""
    fmt = cargoargv.argv('cargo', 'Cargo.toml', 'fmt')
    assert heavybox.boxed(fmt, 'fmt', root=tmp_path, queue_s=60, outcome=tmp_path / 'o.json') == (fmt, None)


@pytest.mark.usefixtures('outside_a_claim')
def test_cargo_clean_carries_no_jobs_and_claims_nothing(tmp_path: Path) -> None:
    """``cargo clean`` rejects ``-j``: boxed, ``cargobox -- cargo clean`` always failed (the disk floor's door)."""
    clean = ['cargo', 'clean', '--manifest-path', 'Cargo.toml']
    argv, record = heavybox.boxed(clean, 'clean', root=tmp_path, queue_s=60, outcome=tmp_path / 'o.json')
    assert (argv, record) == (clean, None)
    assert '-j' not in argv


def test_a_tree_the_box_already_holds_is_not_boxed_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: True)
    assert heavybox.boxed(_CARGO_TEST, 'test', root=tmp_path, queue_s=60, outcome=tmp_path / 'o.json') == (
        _CARGO_TEST,
        None,
    )


@pytest.mark.usefixtures('outside_a_claim')
def test_the_cargo_step_spawns_the_box_and_a_refusal_names_the_holder(tmp_path: Path) -> None:
    """Through the real verify step: the box argv is what runs, and the box's refusal is a truncation by name."""
    seen: list[list[str]] = []

    def tee(answer: ProcessEnd | Refused) -> Callable[..., int]:
        def run(argv: list[str], *, cwd: Path, handle: io.StringIO) -> int:
            del cwd, handle
            seen.append(argv)
            record(argv, answer)
            return 0

        return run

    green = cargostep.step(tmp_path, 'Cargo.toml', 'test', handle=io.StringIO(), tee=tee(ended(0)), cargo='cargo')
    assert '--outcome' in seen[0]
    assert (green.reported, green.truncated) == ((green.name,), ())
    holder = Refused('cargo test: no room -- cargo test:/other/session (pid 7) holds 4 until 2026-11-29T18:00:00')
    held = cargostep.step(tmp_path, 'Cargo.toml', 'test', handle=io.StringIO(), tee=tee(holder), cargo='cargo')
    assert held.reported == ()
    assert 'cargo test:/other/session (pid 7)' in held.truncated[0]


#: Another session's cargo build: holds the cargo cost on the box of *argv[1]*'s size until its stdin closes.
_FIRST_SESSION = """
import json, sys
from lab_commons.box import Capacity, hold
from tests._box_fake import quiet
from dev_lab.dev import heavybox
size = Capacity(**json.loads(sys.argv[1]))
with hold(heavybox.CARGO_COST, 600, 'cargo test:/session/one', 0, key='one', capacity=size, read=quiet(size)):
    print('held', flush=True)
    sys.stdin.read()
"""


@pytest.mark.usefixtures('outside_a_claim')
@pytest.mark.parametrize('builds', [1, 2], ids=['room-for-one', 'room-for-two'])
def test_a_second_heavy_claim_queues_naming_the_first(builds: int) -> None:
    """Two sessions' cargo builds on one box: the second waits out its queue ceiling and names the first's run.

    PLANTED CONTROL: on a box with room for both, the second is admitted -- the cost decides, not the asking.
    """
    cpu, mem_gb = heavybox.CARGO_COST['cpu'], heavybox.CARGO_COST['mem_gb']
    size = Capacity(cpu=builds * cpu, mem_bytes=int((builds + 0.5) * mem_gb * GB), seats={})
    spelled = json.dumps({'cpu': size.cpu, 'mem_bytes': size.mem_bytes, 'seats': {}})
    with subprocess.Popen(
        [sys.executable, '-c', _FIRST_SESSION, spelled],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding='utf-8',
        cwd=Path(__file__).resolve().parents[1],
    ) as first:
        assert first.stdout is not None
        assert first.stdin is not None
        assert first.stdout.readline().strip() == 'held'
        second = hold(
            heavybox.CARGO_COST, 60, 'cargo test:/session/two', 0.2, key='two', capacity=size, read=quiet(size)
        )
        try:
            with second:
                why_refused = ''
        except Refused as refused:
            why_refused = str(refused)
        first.stdin.close()
    if builds == 1:
        assert 'cargo test:/session/one' in why_refused
    else:
        assert not why_refused


@pytest.mark.usefixtures('outside_a_claim')
def test_a_native_dependency_sync_holds_the_build_cost_and_a_pure_one_none() -> None:
    """LIVE 2026-11-29 (v1 #1, host G): a relock's sync asked the 8 GB of a cargo TEST link and was refused at once.

    One cdylib built by maturin links no test binaries: it declares its own, smaller cost.
    """
    assert heavybox.build_cost(native=True, repo='', source='s') == dict(heavybox.BUILD_COST)
    assert heavybox.BUILD_COST['mem_gb'] < heavybox.CARGO_COST['mem_gb']
    assert heavybox.build_cost(native=False, repo='', source='s') == {}


@pytest.fixture
def learned_here(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A learned table of the test's own."""
    monkeypatch.setattr(learned, 'directory', lambda: tmp_path / 'learned')


V1 = 'https://g/v1.git'


def _built(tmp_path: Path, source: str, end: ProcessEnd) -> str | None:
    outcome = tmp_path / 'build.json'
    record(['--outcome', str(outcome)], end)
    return heavybox.learn_build(V1, outcome, source)


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_native_build_claims_its_measured_peak_and_the_declared_estimate_until_one_exists(tmp_path: Path) -> None:
    """v1 #442 item 4: the claim is the box's record of this repo's builds, the declared 4 GB only before one."""
    assert heavybox.build_cost(native=True, repo=V1, source='a')['mem_gb'] == heavybox.BUILD_MEM_GB
    _built(tmp_path, 'a', ProcessEnd(0, 'exit', 6 * GB, 60.0, 30.0, 'fake', 'k', None))
    cold = heavybox.build_cost(native=True, repo=V1, source='b')
    assert cold['mem_gb'] == pytest.approx(6.0 * learned.BOX_HEADROOM, abs=1e-9)
    assert heavybox.build_cost(native=True, repo='https://g/other.git', source='a')['mem_gb'] == heavybox.BUILD_MEM_GB


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_warm_runs_tiny_peak_never_lowers_the_claim_of_a_changed_source(tmp_path: Path) -> None:
    """v1 forge #1 73371: a warm no-rebuild run taught 0.134 GiB and a real cold rebuild was killed past it.

    The same source re-run claims its own measure; a changed source claims at least the cold floor.
    """
    _built(tmp_path, 'a', ProcessEnd(0, 'exit', int(0.1 * GB), 1.0, 1.0, 'fake', 'k', None))
    same = heavybox.build_cost(native=True, repo=V1, source='a')['mem_gb']
    assert same == pytest.approx(0.1 * learned.BOX_HEADROOM, abs=1e-3)
    assert heavybox.build_cost(native=True, repo=V1, source='b')['mem_gb'] >= heavybox.BUILD_MEM_GB


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_build_killed_at_its_claim_retries_at_least_the_cold_floor(tmp_path: Path) -> None:
    """v1 forge #1 73445: the retry after a memory kill repeated the same tiny claim three times."""
    _built(tmp_path, 'a', ProcessEnd(0, 'exit', int(0.1 * GB), 1.0, 1.0, 'fake', 'k', None))
    assert _built(tmp_path, 'a', ProcessEnd(-1, 'memory', int(0.2 * GB), 1.0, 1.0, 'fake', 'k', None))
    assert heavybox.build_cost(native=True, repo=V1, source='a')['mem_gb'] >= heavybox.BUILD_MEM_GB


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_build_killed_for_memory_is_a_guess_the_first_completed_one_replaces(tmp_path: Path) -> None:
    """2026-12-27: one kill after 11 s priced every later build at 8 GB; ninety under 2.3 GB could not lower it."""
    assert _built(tmp_path, 'a', ProcessEnd(-1, 'memory', int(0.3 * GB), 5.0, 11.0, 'fake', 'k', None))
    assert heavybox.build_cost(native=True, repo=V1, source='b')['mem_gb'] == heavybox.BUILD_MEM_GB, 'not doubled'
    assert _built(tmp_path, 'a', ProcessEnd(-1, 'memory', 4 * GB, 5.0, 11.0, 'fake', 'k', None))
    guess = heavybox.build_cost(native=True, repo=V1, source='b')['mem_gb']
    assert guess == pytest.approx(4.0 * learned.OOM_GROWTH * learned.BOX_HEADROOM), 'a kill at a claim still grows it'
    _built(tmp_path, 'a', ProcessEnd(101, 'exit', GB, 5.0, 11.0, 'fake', 'k', None))
    assert heavybox.build_cost(native=True, repo=V1, source='b')['mem_gb'] == guess, 'a failed compile measured nothing'
    _built(tmp_path, 'c', ProcessEnd(0, 'exit', 3 * GB, 900.0, 600.0, 'fake', 'k', None))
    measured = heavybox.build_cost(native=True, repo=V1, source='b')['mem_gb']
    assert measured == pytest.approx(3.0 * learned.BOX_HEADROOM), 'a completed build is the measure'


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_refused_build_says_that_its_claim_is_a_guess_and_how_to_drop_it(tmp_path: Path) -> None:
    outcome = tmp_path / 'refused.json'
    never = Refused(f'dep build: {heavybox.OUT_OF_REACH}, needs 12 GB')
    record(['--outcome', str(outcome)], never)
    plain = heavybox.learn_build(V1, outcome, 'b')
    assert plain is not None
    assert 'forget' not in plain, 'PLANTED CONTROL: no kill was learned'
    _built(tmp_path, 'a', ProcessEnd(-1, 'memory', 4 * GB, 5.0, 11.0, 'fake', 'k', None))
    told = heavybox.learn_build(V1, outcome, 'b')
    assert told is not None
    assert f'forget --repo {V1} --row "dep:native-build|"' in told


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_native_build_runs_in_the_box_and_its_peak_is_learned(tmp_path: Path) -> None:
    """The build is admitted within BUILD_WAIT_S and measured; the measure is what the next claim reads."""
    outcome = tmp_path / 'build.json'
    argv = heavybox.build_boxed(
        ['uv', 'sync'], {'cpu': 2, 'mem_gb': 4.0}, root=tmp_path, outcome=outcome, wall_s=heavybox.BUILD_WALL_S
    )
    assert argv[-3:] == ['--', 'uv', 'sync']
    assert argv[argv.index('--queue-s') + 1] == f'{heavybox.BUILD_WAIT_S:g}'
    record(argv, ProcessEnd(0, 'exit', 3 * GB, 120.0, 60.0, 'fake', 'k', None))
    assert heavybox.learn_build('https://g/v1.git', outcome, 'a') is None
    ran = learned.run_of('https://g/v1.git', heavybox.BUILD_PRODUCER, ('a',))
    assert ran is not None
    assert ran.peak_mem_gb == pytest.approx(3.0, abs=1e-9)


@pytest.mark.usefixtures('learned_here')
@pytest.mark.parametrize(
    'said',
    [
        'dep build:/w/ga: not admitted -- OUT OF REACH -- needs 8.0 GB; this box has at most 7.5 GB free',
        'dep build:/w/ga: refused -- the claim is larger than this box',
    ],
)
def test_a_native_build_this_box_can_never_hold_names_the_forge_part_and_cc_door(tmp_path: Path, said: str) -> None:
    # v1 #705 c162294: "OUT OF REACH" ended at "re-issue when it drains", a door that never opens on a small box.
    outcome = tmp_path / 'build.json'
    record(['--outcome', str(outcome)], Refused(said))
    why = heavybox.learn_build('https://g/v1.git', outcome, 'a')
    assert why is not None
    assert said in why
    assert 're-issue when it drains' not in why
    assert 'tests/rust' in why
    assert 'D632' in why
    assert 'dev_lab.dev.nativelane off' in why


@pytest.mark.usefixtures('learned_here')
def test_a_native_build_the_box_did_not_admit_or_killed_is_named(tmp_path: Path) -> None:
    outcome = tmp_path / 'build.json'
    record(['--outcome', str(outcome)], Refused('dep build: not admitted -- lacking mem_gb (4 asked, 3 free)'))
    why = heavybox.learn_build('https://g/v1.git', outcome, 'a')
    assert why is not None
    assert f'{heavybox.BUILD_WAIT_S:.0f} s' in why
    assert 'lacking mem_gb' in why
    assert 'python -m lab_commons.box claims' in why
    record(['--outcome', str(outcome)], ProcessEnd(-1, 'memory', 4 * GB, 1.0, 1.0, 'fake', 'k', None))
    killed = heavybox.learn_build('https://g/v1.git', outcome, 'a')
    assert killed is not None
    assert 'memory' in killed
    assert 'next sync' in killed


def test_a_native_dependency_sync_waits_a_bounded_time_in_the_queue() -> None:
    """Short memory is a wait, not an instant refusal: longer than a targeted measure's, and finite."""
    assert heavybox.MEASURE_WAIT_S < heavybox.BUILD_WAIT_S <= heavybox.WAIT_S


CRATE = 'rust/crates/solve/Cargo.toml'


def _tested(tmp_path: Path, crate: str, source: str, end: ProcessEnd) -> None:
    outcome = tmp_path / 'cargo.json'
    record(['--outcome', str(outcome)], end)
    heavybox.learn_cargo(V1, outcome, crate, source)


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_crate_test_claims_its_measured_peak_keyed_by_crate_and_source(tmp_path: Path) -> None:
    """v1 forge #1 76467: the fixed 8 GB never admitted on a host whose unqueued use left less free, 5 tries in 50 min.

    An unknown crate claims the declared cold default; a measured one claims its peak times the headroom, at least
    the floor; a changed source of that crate claims at least the crate's largest measure (a rebuild).
    """
    assert heavybox.cargo_cost(repo=V1, crate=CRATE, source='a')['mem_gb'] == heavybox.CARGO_MEM_GB
    _tested(tmp_path, CRATE, 'a', ProcessEnd(0, 'exit', 2 * GB, 60.0, 30.0, 'fake', 'k', None))
    warm = heavybox.cargo_cost(repo=V1, crate=CRATE, source='a')
    assert warm['mem_gb'] == pytest.approx(2.0 * learned.BOX_HEADROOM, abs=1e-9)
    assert warm['cpu'] == heavybox.jobs()
    _tested(tmp_path, CRATE, 'b', ProcessEnd(0, 'exit', int(0.1 * GB), 1.0, 1.0, 'fake', 'k', None))
    assert heavybox.cargo_cost(repo=V1, crate=CRATE, source='b')['mem_gb'] == heavybox.CARGO_FLOOR_GB
    changed = heavybox.cargo_cost(repo=V1, crate=CRATE, source='c')['mem_gb']
    assert changed == pytest.approx(2.0 * learned.BOX_HEADROOM, abs=1e-9), 'a warm tiny peak never prices a rebuild'
    other = heavybox.cargo_cost(repo=V1, crate='rust/crates/other/Cargo.toml', source='a')['mem_gb']
    assert other == heavybox.CARGO_MEM_GB, 'PLANTED CONTROL: another crate is still unknown'


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_crate_test_killed_at_its_claim_retries_above_it(tmp_path: Path) -> None:
    _tested(tmp_path, CRATE, 'a', ProcessEnd(0, 'exit', 1 * GB, 1.0, 1.0, 'fake', 'k', None))
    _tested(tmp_path, CRATE, 'a', ProcessEnd(-1, 'memory', int(1.5 * GB), 1.0, 1.0, 'fake', 'k', None))
    assert heavybox.cargo_cost(repo=V1, crate=CRATE, source='a')['mem_gb'] > 1.5


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_the_crate_step_claims_the_learned_price_learns_its_run_and_names_what_holds_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the real targeted step: the claim is the measure, the run teaches it, a refusal names the memory."""
    monkeypatch.setattr(cargostep, 'origin_url', lambda _root: V1)
    monkeypatch.setattr(cargostep.buildidentity, 'identity', lambda _root: 'src1')
    asked: list[str] = []

    def tee(answer: ProcessEnd | Refused) -> Callable[..., int]:
        def run(argv: list[str], *, cwd: Path, handle: io.StringIO) -> int:
            del cwd, handle
            asked.append(argv[argv.index('--mem-gb') + 1])
            record(argv, answer)
            return 0

        return run

    peak = ProcessEnd(0, 'exit', 2 * GB, 60.0, 30.0, 'fake', 'k', None)
    cargostep.crate_step(tmp_path, CRATE, handle=io.StringIO(), tee=tee(peak), cargo='cargo')
    account = (
        'cargo test: not admitted -- lacking mem_gb (3 asked, 1 free); cargo test:/other (pid 7) holds 2 until '
        '2026-12-01T18:00:00; memory: 32 GB total -- processes not on the ledger 20 GB (largest: Code.exe x9 9 GB)'
    )
    held = cargostep.crate_step(tmp_path, CRATE, handle=io.StringIO(), tee=tee(Refused(account)), cargo='cargo')
    assert asked == [f'{heavybox.CARGO_MEM_GB:g}', f'{2.0 * learned.BOX_HEADROOM:g}']
    assert 'Code.exe x9 9 GB' in held.truncated[0]
    assert 'cargo test:/other (pid 7)' in held.truncated[0]
    assert 'python -m lab_commons.box claims' in held.truncated[0]


def _answering(answers: list[ProcessEnd], asked: list[float]) -> Callable[..., int]:
    """A tee standing in for the box: each run records the next of *answers* and its claim lands in *asked*."""

    def run(argv: list[str], *, cwd: Path, handle: io.StringIO) -> int:
        del cwd, handle
        asked.append(float(argv[argv.index('--mem-gb') + 1]))
        record(argv, answers.pop(0))
        return 0

    return run


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_crate_step_killed_at_its_claim_retries_once_at_the_learned_higher_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 #734 (2026-12-02): a memory kill left the targeted verdict inconclusive; the learned retry is automatic."""
    monkeypatch.setattr(cargostep, 'origin_url', lambda _root: V1)
    monkeypatch.setattr(cargostep.buildidentity, 'identity', lambda _root: 'src1')
    asked: list[float] = []
    killed = ProcessEnd(-1, 'memory', int(heavybox.CARGO_MEM_GB * GB), 60.0, 30.0, 'fake', 'k', None)
    passed = ProcessEnd(0, 'exit', 9 * GB, 60.0, 30.0, 'fake', 'k', None)
    step = cargostep.crate_step(
        tmp_path, CRATE, handle=io.StringIO(), tee=_answering([killed, passed], asked), cargo='cargo'
    )
    assert len(asked) == 2
    assert asked[1] >= heavybox.CARGO_MEM_GB * learned.BOX_HEADROOM, 'the retry claims the learned price above the kill'
    assert not step.truncated
    assert step.reported


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_crate_step_killed_twice_is_cut_once_naming_the_memory_holders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cargostep, 'origin_url', lambda _root: V1)
    monkeypatch.setattr(cargostep.buildidentity, 'identity', lambda _root: 'src1')
    other = Holding('verify:/other', 7, 4, 6 * GB, {}, 0.0)
    monkeypatch.setattr(heavybox, 'holdings', lambda: [other])
    asked: list[float] = []
    kill = ProcessEnd(-1, 'memory', int(heavybox.CARGO_MEM_GB * GB), 60.0, 30.0, 'fake', 'k', None)
    step = cargostep.crate_step(
        tmp_path, CRATE, handle=io.StringIO(), tee=_answering([kill, kill, kill], asked), cargo='cargo'
    )
    assert len(asked) == 2, 'one retry, never a loop'
    (why,) = step.truncated
    assert 'memory' in why
    assert 'verify:/other (pid 7) holds 6.0 GB' in why
    assert 'python -m lab_commons.box claims' in why


def test_an_out_of_reach_refusal_names_the_existing_doors(tmp_path: Path) -> None:
    """dev-lab #1381: a crate the box can never admit cold is told the doors that exist, never an invented table."""
    outcome = tmp_path / 'o.json'
    record(['--outcome', str(outcome)], Refused('cargo: not admitted -- OUT OF REACH -- needs 8.0 GB'))
    (why,) = heavybox.refused(outcome)
    assert '-p <crate> --lib' in why
    assert 'verify -- <paths>' in why
    assert '[tool.dev_lab.requests.<name>]' in why
    assert 'mem = "<n> GiB"' in why
    record(['--outcome', str(outcome)], Refused('cargo: not admitted -- no room within the queue limit'))
    assert 'tool.dev_lab.requests' not in heavybox.refused(outcome)[0], 'PLANTED CONTROL: a room refusal'


def test_a_claim_larger_than_the_box_is_told_a_retry_cannot_help(tmp_path: Path) -> None:
    """dev-lab #1468: a claim the box can never admit names its size and the doors, never 'wait for it to drain'."""
    outcome = tmp_path / 'o.json'
    said = 'cargo clippy:/r: larger than this box, refused at once -- cpu: 4 asked, 3 is all this box has'
    record(['--outcome', str(outcome)], Refused(said))
    (why,) = heavybox.refused(outcome)
    assert '4 asked, 3 is all this box has' in why
    assert 'drains' not in why
    assert 'retry cannot' in why
    assert 'heavybox.jobs' in why
    assert heavybox.never_fits(why)
    record(['--outcome', str(outcome)], Refused('cargo: not admitted -- no room within the queue limit'))
    assert not heavybox.never_fits(heavybox.refused(outcome)[0]), 'PLANTED CONTROL: a room refusal'


def test_a_build_profile_is_named_by_a_stable_hash_of_its_env_and_the_default_by_nothing() -> None:
    """A host's ``[dev] native_build_env`` is the build's profile; key order never moves its identity."""
    assert heavybox.profile_id({}) == ''
    thin = heavybox.profile_id({'CARGO_PROFILE_RELEASE_LTO': 'thin', 'CARGO_BUILD_JOBS': '1'})
    assert thin == heavybox.profile_id({'CARGO_BUILD_JOBS': '1', 'CARGO_PROFILE_RELEASE_LTO': 'thin'})
    assert thin
    assert thin != heavybox.profile_id({'CARGO_PROFILE_RELEASE_LTO': 'off'})


THIN = {'CARGO_PROFILE_RELEASE_LTO': 'thin', 'CARGO_BUILD_JOBS': '1'}


def _host_declares(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    monkeypatch.setattr(heavybox.devdeclared, 'native_build_env', lambda: dict(env))


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_host_declared_profile_is_fitted_and_priced_by_its_own_measure_never_the_fat_lto_peak(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """2026-12-08: one fat-LTO build pinned every cold claim at ~8 GB, OUT OF REACH; a thin build fits in 4.

    :func:`heavybox.fit_build` alone reads the host's ``native_build_env``: it is the build's env, its cores are the
    claim's, and its own measures price it. PLANTED CONTROL: the default profile keeps the fat measure.
    """
    _built(tmp_path, 'a', ProcessEnd(0, 'exit', 6 * GB, 60.0, 30.0, 'fake', 'k', None))
    _host_declares(monkeypatch, THIN)
    default = heavybox.build_cost(native=True, repo=V1, source='a')
    claim, profile, env, note = heavybox.fit_build(default, repo=V1, source='a', reach_gb=1.0)
    assert (profile, env, note) == (heavybox.profile_id(THIN), THIN, ''), 'the host profile, never the lean one'
    assert claim == {'cpu': 1.0, 'mem_gb': heavybox.BUILD_MEM_GB}
    assert heavybox.build_env(claim) == {'CARGO_BUILD_JOBS': '1'}
    assert heavybox.fit_build({}, repo=V1, source='a', reach_gb=1.0) == ({}, profile, THIN, ''), 'inside a claim'
    outcome = tmp_path / 'thin.json'
    record(['--outcome', str(outcome)], ProcessEnd(0, 'exit', 3 * GB, 60.0, 30.0, 'fake', 'k', None))
    assert heavybox.learn_build(V1, outcome, 'a', profile=profile) is None
    warm, *_ = heavybox.fit_build(default, repo=V1, source='a', reach_gb=1.0)
    assert warm['mem_gb'] == pytest.approx(3.0 * learned.BOX_HEADROOM, abs=1e-9)
    cold, *_ = heavybox.fit_build(default, repo=V1, source='b', reach_gb=1.0)
    assert cold['mem_gb'] == pytest.approx(3.0 * learned.BOX_HEADROOM, abs=1e-9), "the profile's own cold floor"
    fat = heavybox.build_cost(native=True, repo=V1, source='b')['mem_gb']
    assert fat == pytest.approx(6.0 * learned.BOX_HEADROOM, abs=1e-9), 'PLANTED: the default keeps its own measure'


@pytest.mark.usefixtures('learned_here')
def test_a_native_build_the_box_cannot_reach_builds_lean_at_a_scaled_claim(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """v1 #705 c163711/c163931: the build declared 8.0 GB on a box with at most 7.5 GB reach, refused forever.

    Past the reach a host that declares no profile builds LEAN -- ``-j 1``, no LTO, fewer codegen units -- at a
    claim scaled to match, learned under its own profile so a lean measure never prices the default build. PLANTED
    CONTROL: a claim within the reach is kept as is, with no lean env and no note.
    """
    _host_declares(monkeypatch, {})
    default = {'cpu': 2.0, 'mem_gb': 8.0}
    kept = heavybox.fit_build(default, repo=V1, source='s', reach_gb=12.0)
    assert kept == (default, '', {}, ''), 'PLANTED: a reachable claim stays the default build'
    cost, profile, env, note = heavybox.fit_build(default, repo=V1, source='s', reach_gb=7.5)
    assert cost['cpu'] == 1
    assert cost['mem_gb'] == pytest.approx(8.0 * heavybox.LEAN_SHARE, abs=1e-9)
    assert cost['mem_gb'] <= 7.5
    assert profile == heavybox.LEAN_PROFILE
    assert env == heavybox.LEAN_ENV
    assert env['CARGO_PROFILE_RELEASE_LTO'] == 'off'
    assert int(env['CARGO_PROFILE_RELEASE_CODEGEN_UNITS']) < 16
    assert '7.5' in note
    assert 'lean' in note
    assert heavybox.build_env(cost) == {'CARGO_BUILD_JOBS': '1'}
    outcome = tmp_path / 'lean.json'
    record(['--outcome', str(outcome)], ProcessEnd(0, 'exit', 2 * GB, 60.0, 30.0, 'fake', 'k', None))
    assert heavybox.learn_build(V1, outcome, 's', profile=profile) is None
    warm, *_ = heavybox.fit_build(default, repo=V1, source='s', reach_gb=7.5)
    assert warm['mem_gb'] == pytest.approx(2.0 * learned.BOX_HEADROOM, abs=1e-9)  # the lean build's own measure


def test_a_native_build_out_of_reach_names_the_prebuilt_wheel_door() -> None:
    """The refusal of a build no box here can admit names the prebuilt wheel switch (dev-lab #1774)."""
    assert '[tool.dev_lab.native] prebuilt = true' in heavybox.NO_NATIVE_HERE_DOOR


def test_an_unenforced_platform_runs_cargo_bare(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An unenforced platform (darwin) has no box: the argv runs as is and no record is read."""
    monkeypatch.delenv(INSIDE_ENV, raising=False)
    monkeypatch.setattr(heavybox.sys, 'platform', 'darwin')
    spelled, kept = heavybox.boxed(_CARGO_TEST, 'test', root=tmp_path, queue_s=60, outcome=tmp_path / 'o.json')
    assert (spelled, kept) == (_CARGO_TEST, None)


def test_the_reach_counts_memory_held_outside_the_ledger(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reach is free now plus every claim's own use, less the reserve: 22.7 GB held by editors is not reachable."""
    reading = SimpleNamespace(available_bytes=int(30.0 * GB), usage={7: SimpleNamespace(resident_bytes=int(11.1 * GB))})

    one = Holding('cargo', 7, 4, int(12 * GB), {}, 0.0)
    monkeypatch.setattr(heavybox, 'holdings', lambda: [one])
    monkeypatch.setattr(heavybox.Reading, 'now', staticmethod(lambda _pids: reading))
    monkeypatch.setattr(heavybox, 'usable_mem_gb', lambda: 57.3)
    monkeypatch.setattr(heavybox, 'reserve_mem_gb', lambda: 6.4)
    assert heavybox.reach_mem_gb() == pytest.approx(30.0 + 11.1 - 6.4, abs=1e-6)  # GB: byte rounding of int(x * GB)


def test_a_memory_kill_names_the_crash_it_prints_as_the_box_cap(tmp_path: Path) -> None:
    """2026-12-15: rustc died at the job's commit cap printing a bus error, read as a toolchain crash."""
    path = tmp_path / 'outcome.json'
    write_ended(path, ProcessEnd(-1, 'memory', 3 * GB, 1.0, 1.0, 'fake', 'k', None))
    said = ' '.join(heavybox.refused(path))
    assert 'bus error' in said
    assert 'not a toolchain' in said


def _learned_at(tmp_path: Path, jobs: float, peak_gb: float) -> None:
    outcome = tmp_path / 'cargo.json'
    record(['--outcome', str(outcome)], ProcessEnd(0, 'exit', int(peak_gb * GB), 60.0, 30.0, 'fake', 'k', None))
    heavybox.learn_cargo(V1, outcome, CRATE, 'a', jobs=jobs)


def _claimed_gb() -> float:
    return heavybox.cargo_cost(repo=V1, crate=CRATE, source='a', cap_gb=float('inf'))['mem_gb'] / learned.BOX_HEADROOM


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_peak_learned_at_two_jobs_is_claimed_at_four_by_the_per_job_share(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 3 GB peak at -j 2 is the 1 GB base plus 1 GB a job: a four-job box claims 5 GB, whatever box learned it."""
    monkeypatch.setitem(heavybox.CARGO_COST, 'cpu', 2.0)
    _learned_at(tmp_path, 2.0, 3.0)
    monkeypatch.setitem(heavybox.CARGO_COST, 'cpu', 4.0)
    assert _claimed_gb() == pytest.approx(5.0, abs=1e-3)


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_peak_learned_at_four_jobs_is_claimed_at_two_scaled_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(heavybox.CARGO_COST, 'cpu', 4.0)
    _learned_at(tmp_path, 4.0, 5.0)
    monkeypatch.setitem(heavybox.CARGO_COST, 'cpu', 2.0)
    assert _claimed_gb() == pytest.approx(3.0, abs=1e-3)


@pytest.mark.usefixtures('outside_a_claim', 'learned_here')
def test_a_peak_kept_by_the_old_code_is_read_at_this_box_jobs_and_rewritten(monkeypatch: pytest.MonkeyPatch) -> None:
    """The old code kept a peak at the box's jobs(), a pure function of its cores and reserve: recoverable here."""
    monkeypatch.setitem(heavybox.CARGO_COST, 'cpu', 2.0)
    learned.record_run(V1, 'verify:cargo', (CRATE, 'a'), learned.Run(3.0, 1.0, 1.0), ended=learned.EXITED)
    assert _claimed_gb() == pytest.approx(3.0, abs=1e-3)
    kept = learned.run_of(V1, heavybox.CARGO_PRODUCER, (CRATE, 'a'))
    assert kept is not None
    assert kept.peak_mem_gb == pytest.approx(5.0, abs=1e-3), 'rewritten at CARGO_CPUS jobs'
