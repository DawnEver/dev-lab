"""HEAVY NATIVE WORK TAKES THE BOX (part E, 2026-11-29): a cargo build claims a declared cost; a light one does not."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from lab_commons.box import GB, Capacity, ProcessEnd, Refused, hold
from lab_commons.box.ledger import BOX_ENV, INSIDE_ENV

from dev_lab.dev import cargostep, heavybox
from tests._box_fake import ended, quiet, record

_CARGO_TEST = ['cargo', 'test', '--manifest-path', 'Cargo.toml', '--workspace', '--locked']


@pytest.fixture
def outside_a_claim(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A session's own shell: no enclosing claim, an enforced platform, a ledger of the test's own."""
    monkeypatch.delenv(INSIDE_ENV, raising=False)
    monkeypatch.setenv(BOX_ENV, str(tmp_path / 'box.sqlite'))
    monkeypatch.setattr(sys, 'platform', 'win32')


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


def test_a_native_sync_declares_one_crate_build_at_the_cores_it_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A dep sync's maturin build is ONE crate, not a workspace's test binaries (2026-12-01: 8 GB asked, 5.2 free).

    It claims :data:`heavybox.SYNC_JOBS` cores at the cargo per-core memory, and runs cargo at exactly those cores.
    """
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    cost = heavybox.build_cost(native=True)
    per_core = heavybox.CARGO_MEM_GB / heavybox.CARGO_CPUS
    assert cost == {'cpu': heavybox.SYNC_JOBS, 'mem_gb': heavybox.SYNC_JOBS * per_core}
    assert cost['mem_gb'] < 5.2, 'admitted on the box this wall was measured on'
    assert heavybox.build_env(cost) == {'CARGO_BUILD_JOBS': str(heavybox.SYNC_JOBS)}  # declared == used
    assert heavybox.build_cost(native=False) == {}
    assert heavybox.build_env({}) == {}, 'PLANTED CONTROL: a pure-Python sync bounds nothing'


@pytest.mark.usefixtures('outside_a_claim')
def test_a_light_cargo_command_is_never_boxed(tmp_path: Path) -> None:
    """PLANTED CONTROL: ``cargo fmt`` compiles nothing, so it claims nothing and runs as spelled."""
    fmt = cargostep.argv('cargo', 'Cargo.toml', 'fmt')
    assert heavybox.boxed(fmt, 'fmt', root=tmp_path, queue_s=60, outcome=tmp_path / 'o.json') == (fmt, None)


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
