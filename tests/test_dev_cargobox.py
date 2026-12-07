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
    ]  # the agent's own `-j 2` gives way to the claim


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


def test_a_refused_cargo_test_teaches_that_tests_belong_to_the_forge() -> None:
    """c161233: four seats posted BLOCKED on a local memory/disk refusal of ``cargo test``; it is not a block (D632)."""
    taught = cargobox.taught(['test', '-p', 'mesh-core', '--lib'], ('NOT RUN -- the box did not admit it',))
    assert taught[-1] == heavybox.forge_door('mesh-core')
    assert 'tests run on the forge' in taught[-1]
    assert '`cargo check -p mesh-core --tests`' in taught[-1]
    assert '(D632)' in taught[-1]
    assert '`cargo check -p <crate> --tests`' in heavybox.forge_door(None)
    assert cargobox.taught(['build', '-p', 'mesh-core'], ('cut',)) == ('cut',)
