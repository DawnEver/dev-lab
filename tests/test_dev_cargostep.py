"""CARGO RUNS NATIVELY BESIDE PYTEST (T8, 2026-11-24): its own step, its own result, never a pytest wrapper."""

from __future__ import annotations

import io
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from lab_commons.box import Refused
from lab_commons.hpc.builds import INCREMENTAL

from dev_lab.dev import cargostep, heavybox, localpart, verify
from dev_lab.dev._famconfig_cargo_rows import CARGO_SECTION_ROWS, CLIPPY_LINTS, DENIED_PEDANTIC, denied_lints
from dev_lab.dev._verify_native import native_steps
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.producer import OUTCOME_VAR, PRODUCING_VAR, ProducerExit, producing
from tests._box_fake import ended, record


@pytest.fixture(autouse=True)
def _enforced_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """A platform the box enforces, outside any claim, whatever this OS is (CI tests/base@macos runs bare)."""
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)


def _plant(root: Path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding='utf-8')
    return sorted(files)


def test_the_workspaces_are_the_manifests_declaring_one_and_a_root_package(tmp_path: Path) -> None:
    tracked = _plant(
        tmp_path,
        {
            'rust/Cargo.toml': '[workspace]\nmembers = ["crates/a"]\n',
            'rust/crates/a/Cargo.toml': '[package]\nname = "a"\n',
            'tests/planted_failing_crate/Cargo.toml': '[package]\nname = "planted"\n',
            'pyproject.toml': '',
        },
    )
    assert cargostep.workspaces(tmp_path, tracked) == ('rust/Cargo.toml',)
    root_package = _plant(tmp_path / 'other', {'Cargo.toml': '[package]\nname = "solo"\n'})
    assert cargostep.workspaces(tmp_path / 'other', root_package) == ('Cargo.toml',)


def test_a_repo_without_rust_has_no_cargo_step(tmp_path: Path) -> None:
    assert cargostep.workspaces(tmp_path, _plant(tmp_path, {'pyproject.toml': ''})) == ()


@pytest.mark.parametrize(
    ('part', 'paths', 'admitted'),
    [
        ('', ('src/lib.rs',), True),
        ('', ('src/lib.rs', 'tests/test_native.py'), False),
        ('', ('src/lib.rs', '--unknown-option'), False),
        ('', (), False),
        ('base', ('src/lib.rs',), False),
    ],
)
def test_only_a_crate_only_measure_needs_no_python_native(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part: str, paths: tuple[str, ...], *, admitted: bool
) -> None:
    _plant(tmp_path, {'Cargo.toml': '[package]\nname = "demo"\n', 'src/lib.rs': '', 'tests/test_native.py': ''})
    pending = 'Python native build is pending'
    monkeypatch.setattr(verify.nativescope, 'gate', lambda *_args, **_kwargs: pending)
    assert verify._env_refusal(tmp_path, part, paths, targeted=bool(paths)) == (None if admitted else pending)


def _boxed(code_of: Callable[[list[str]], int]) -> Callable[[list[str]], int]:
    """A process runner standing in for the box CLI too: *code_of* the cargo child, recorded as the box would."""

    def run(argv: list[str]) -> int:
        child = argv[argv.index('--') + 1 :] if '--outcome' in argv else argv
        code = code_of(child)
        if '--outcome' in argv:
            record(argv, ended(code))
        return code

    return run


def test_a_failing_cargo_run_is_its_own_named_red_and_a_passing_one_its_own_green(tmp_path: Path) -> None:
    """PLANTED CONTROL, both sides, through the real step with the process runner planted."""
    argv_seen: list[list[str]] = []

    def run(code: int) -> Callable[..., int]:
        def tee(argv: list[str], *, cwd: Path, handle: io.StringIO) -> int:
            del cwd, handle
            return _boxed(lambda child: argv_seen.append(child) or code)(argv)

        return tee

    green = cargostep.step(tmp_path, 'rust/Cargo.toml', 'test', handle=io.StringIO(), tee=run(0), cargo='cargo')
    red = cargostep.step(tmp_path, 'rust/Cargo.toml', 'test', handle=io.StringIO(), tee=run(101), cargo='cargo')
    assert green.name == red.name == 'cargo test rust/Cargo.toml'
    assert (green.reported, green.failures) == ((green.name,), ())
    assert (red.reported, red.failures) == ((red.name,), (red.name,))
    assert argv_seen[0][:2] == ['cargo', 'test']
    assert argv_seen[0][-4:] == ['--manifest-path', 'rust/Cargo.toml', '--workspace', '--locked']


def test_rustfmt_and_clippy_are_steps_of_their_own_beside_cargo_test() -> None:
    """dev-lab#1033: formatting and lint drift is a named red, never a later child's re-format."""
    assert cargostep.COMMANDS == ('fmt', 'clippy', 'doc', 'test')
    assert cargostep.argv('cargo', 'Cargo.toml', 'fmt') == [
        'cargo', 'fmt', '--manifest-path', 'Cargo.toml', '--all', '--', '--check'
    ]  # fmt: skip
    clippy = cargostep.argv('cargo', 'Cargo.toml', 'clippy')
    assert clippy[:8] == [
        'cargo', 'clippy', '--manifest-path', 'Cargo.toml', '--workspace', '--all-targets', '--locked', '--',
    ]  # fmt: skip
    assert clippy[8:12] == ['-D', 'warnings', '-A', 'clippy::pedantic']
    assert clippy[12::2] == ['-D'] * len(denied_lints())
    assert tuple(clippy[13::2]) == denied_lints()


def test_clippy_denies_exactly_the_rows_default_groups_and_named_pedantic_lints() -> None:
    """The family's rule: the named pedantic set is declared once in the lint rows and the step derives from it."""
    _, exact, _ = CARGO_SECTION_ROWS[CLIPPY_LINTS]
    assert exact['pedantic'] == {'level': 'warn', 'priority': -1}
    assert all(exact[lint] == 'deny' for lint in DENIED_PEDANTIC)
    denied = denied_lints()
    assert 'clippy::all' in denied
    assert {f'clippy::{lint}' for lint in DENIED_PEDANTIC} <= set(denied)
    assert set(DENIED_PEDANTIC) == {'cast_possible_truncation', 'cast_sign_loss', 'cast_precision_loss'}


def test_a_pedantic_warning_outside_the_named_set_never_fails_the_step() -> None:
    """``-A clippy::pedantic`` after ``-D warnings`` (last flag wins), then the named denies: the rest never fails."""
    flags = cargostep.argv('cargo', 'Cargo.toml', 'clippy')
    pairs = list(zip(flags[flags.index('--') + 1 :][::2], flags[flags.index('--') + 1 :][1::2], strict=True))
    assert pairs.index(('-D', 'warnings')) < pairs.index(('-A', 'clippy::pedantic')), 'last flag wins: allow after'
    after = pairs[pairs.index(('-A', 'clippy::pedantic')) + 1 :]
    assert {f'clippy::{lint}' for lint in DENIED_PEDANTIC} <= {lint for level, lint in after if level == '-D'}
    assert ('-D', 'clippy::doc_markdown') not in pairs, 'a pedantic lint outside the named set'
    assert ('-D', 'clippy::pedantic') not in pairs


def test_rustdoc_is_a_step_of_its_own_denying_warnings() -> None:
    """dev-lab#1082: a broken intra-doc link or bare URL is a named red, ``cargo doc <manifest>``."""
    assert cargostep.node('Cargo.toml', 'doc') == 'cargo doc Cargo.toml'
    assert cargostep.argv('cargo', 'Cargo.toml', 'doc') == [
        'cargo', 'doc', '--manifest-path', 'Cargo.toml', '--workspace', '--no-deps', '--locked',
        '--config', 'build.rustdocflags=["-D", "warnings"]',
    ]  # fmt: skip


def test_no_cargo_on_the_host_is_inconclusive_naming_the_door(tmp_path: Path) -> None:
    report = cargostep.step(tmp_path, 'rust/Cargo.toml', 'test', handle=io.StringIO(), tee=None, cargo=None)
    assert report.reported == ()
    assert any('cargo' in line and 'rust-toolchain' in line for line in report.truncated)


def _repo(tmp_path: Path) -> Path:
    git = shutil.which('git') or 'git'
    _plant(tmp_path, {'rust/Cargo.toml': '[workspace]\nmembers = []\n', 'pyproject.toml': ''})
    for args in (['init', '-q'], ['add', '-A'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x']):
        subprocess.run([git, '-C', str(tmp_path), *args], check=True, capture_output=True, timeout=60)
    return tmp_path


def _producing(monkeypatch: pytest.MonkeyPatch, posted: list[dict[str, Any]]) -> None:
    monkeypatch.setenv(PRODUCING_VAR, producing(part_context(cargostep.PART), 'a' * 40)[PRODUCING_VAR])
    monkeypatch.setattr(localpart, 'post_local', lambda _root, record, _dir: posted.append(record) or 'posted')
    monkeypatch.setattr(cargostep, 'record_directory', lambda root, _sha: root)


@pytest.mark.parametrize(
    ('code', 'status', 'exit_code'), [(0, 'ok', ProducerExit.PASS), (101, 'rejected', ProducerExit.FAIL)]
)
def test_the_cargo_part_posts_one_cell_per_workspace_as_tests_cargo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, status: str, exit_code: int
) -> None:
    """PLANTED CONTROL, both sides: the part is red exactly when cargo is, and it is tests/cargo's own record."""
    posted: list[dict[str, Any]] = []
    _producing(monkeypatch, posted)
    doc_only = cargostep.produce(
        _repo(tmp_path / 'doc'), run=_boxed(lambda argv: code if argv[1] == 'doc' else 0), cargo='cargo'
    )
    assert doc_only == exit_code, 'a red rustdoc alone reds the part'
    assert posted.pop()['cells']['cargo doc rust/Cargo.toml']['status'] == status
    fmt_only = cargostep.produce(
        _repo(tmp_path / 'fmt'), run=_boxed(lambda argv: code if argv[1] == 'fmt' else 0), cargo='cargo'
    )
    assert fmt_only == exit_code, 'an unformatted file alone reds the part'
    (record,) = posted
    assert record['platform'] == 'cargo'
    assert record['cells']['cargo fmt rust/Cargo.toml']['status'] == status
    assert record['cells']['cargo clippy rust/Cargo.toml']['status'] == 'ok'
    assert record['cells']['cargo doc rust/Cargo.toml']['status'] == 'ok'
    assert record['cells']['cargo test rust/Cargo.toml']['status'] == 'ok'


@pytest.mark.parametrize('fmt_code', [0, 101])
def test_box_refusals_leave_a_diagnostic_record_but_no_full_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fmt_code: int
) -> None:
    posted: list[dict[str, Any]] = []
    captured: list[dict[str, Any]] = []
    _producing(monkeypatch, posted)
    outcome = tmp_path / 'producer.outcome'
    monkeypatch.setenv(OUTCOME_VAR, str(outcome))
    monkeypatch.setattr(cargostep, 'write_record', lambda record, path: captured.append(record) or path, raising=False)
    reason = 'cargo: not admitted -- lacking cpu (4 asked, 3 free)'

    def run(argv: list[str]) -> int:
        child = argv[argv.index('--') + 1 :] if '--outcome' in argv else argv
        if child[1] == 'fmt':
            return _boxed(lambda _child: fmt_code)(argv)
        record(argv, Refused(reason))
        return 1

    assert cargostep.produce(_repo(tmp_path / 'repo'), run=run, cargo='cargo') == ProducerExit.UNREACHABLE
    assert not posted
    (diagnostic,) = captured
    assert diagnostic['scope'] == INCREMENTAL
    cells = diagnostic['cells']
    assert cells['cargo fmt rust/Cargo.toml']['status'] == ('ok' if fmt_code == 0 else 'rejected')
    for command in ('clippy', 'doc', 'test'):
        cell = cells[f'cargo {command} rust/Cargo.toml']
        assert cell['status'] == 'infra'
        assert reason in cell['reason']['text']
    assert 'class=scheduling' in outcome.read_text(encoding='utf-8')
    assert 'lacking cpu' in outcome.read_text(encoding='utf-8')


def test_the_cargo_part_is_refused_outside_its_producer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PRODUCING_VAR, raising=False)
    assert cargostep.produce(_repo(tmp_path), run=lambda _argv: 0, cargo='cargo') == ProducerExit.USAGE


def test_a_pytest_part_hands_each_workspace_to_the_cargo_part(tmp_path: Path) -> None:
    """How the forge DISCOVERS tests/cargo: the base part's record hands it the workspace cells."""
    tracked = _plant(tmp_path, {'rust/Cargo.toml': '[workspace]\n'})
    assert cargostep.handed(tmp_path, tracked) == {
        f'cargo {command} rust/Cargo.toml': 'cargo' for command in ('fmt', 'clippy', 'doc', 'test')
    }
    assert cargostep.handed(tmp_path, []) == {}


def test_a_rs_selection_runs_its_crates_cargo_test_and_a_py_selection_runs_none(tmp_path: Path) -> None:
    """PLANTED CASE + CONTROL: a ``.rs`` file or crate dir selects its owning crate; a ``.py`` selects no cargo."""
    _plant(
        tmp_path,
        {
            'rust/Cargo.toml': '[workspace]\nmembers = ["crates/a", "crates/b"]\n',
            'rust/crates/a/Cargo.toml': '[package]\nname = "a"\n',
            'rust/crates/a/src/deep/lib.rs': '',
            'rust/crates/b/Cargo.toml': '[package]\nname = "b"\n',
            'tests/test_x.py': '',
        },
    )
    rest, crates = cargostep.crate_paths(tmp_path, ('rust/crates/a/src/deep/lib.rs', 'rust/crates/b', '-q'))
    assert (rest, crates) == (('-q',), ('rust/crates/a/Cargo.toml', 'rust/crates/b/Cargo.toml'))
    assert cargostep.crate_paths(tmp_path, ('tests/test_x.py',)) == (('tests/test_x.py',), ())
    assert cargostep.crate_paths(tmp_path, ('rust',)) == (('rust',), ())  # a workspace root is no crate


def test_a_selected_crate_runs_cargo_test_through_the_verify_native_steps(tmp_path: Path) -> None:
    """The targeted verify path: a crate's ``cargo test`` runs, red by name; a ``.py``-only selection runs none."""
    seen: list[list[str]] = []

    boxes: list[list[str]] = []

    def tee(argv: list[str], *, cwd: Path, handle: io.StringIO) -> int:
        del cwd, handle
        boxes.append(argv)
        return _boxed(lambda child: seen.append(child) or 101)(argv)

    crate = 'rust/crates/a/Cargo.toml'
    red = cargostep.crate_step(tmp_path, crate, handle=io.StringIO(), tee=tee, cargo='cargo')
    assert [child[:2] + child[4:] if child[2:3] == ['-j'] else child for child in seen] == [
        ['cargo', 'test', '--manifest-path', crate, '--locked']
    ], 'the Box may only add its job bound'
    assert '--outcome' in boxes[0], 'v1 #1: the targeted crate run goes through the Box, as the workspace step does'
    assert (red.name, red.failures) == (f'cargo test {crate}', (f'cargo test {crate}',))
    missing = cargostep.crate_step(tmp_path, crate, handle=io.StringIO(), tee=tee, cargo=None)
    assert 'no cargo on this host' in missing.truncated[0]
    seen.clear()
    _plant(tmp_path, {'tests/test_x.py': ''})
    assert native_steps(tmp_path, ('tests/test_x.py',), (), (), handle=io.StringIO(), cargo=True, tee=tee) == []
    assert seen == []
    stepped = native_steps(tmp_path, (), (), (crate,), handle=io.StringIO(), cargo=False, tee=tee)
    assert [one.name for one in stepped] == [f'cargo test {crate}']
    assert [argv[-3:] for argv in seen] == [['--manifest-path', crate, '--locked']]


def test_a_claim_larger_than_the_box_is_an_environment_outage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """dev-lab #1468: waiting never admits an oversized claim, so it is the producer's environment, not scheduling."""
    posted: list[dict[str, Any]] = []
    _producing(monkeypatch, posted)
    outcome = tmp_path / 'producer.outcome'
    monkeypatch.setenv(OUTCOME_VAR, str(outcome))
    monkeypatch.setattr(cargostep, 'write_record', lambda _record, path: path, raising=False)
    reason = 'cargo: larger than this box, refused at once -- cpu: 4 asked, 3 is all this box has'

    def run(argv: list[str]) -> int:
        child = argv[argv.index('--') + 1 :] if '--outcome' in argv else argv
        if child[1] == 'fmt':
            return _boxed(lambda _child: 0)(argv)
        record(argv, Refused(reason))
        return 1

    assert cargostep.produce(_repo(tmp_path / 'repo'), run=run, cargo='cargo') == ProducerExit.UNREACHABLE
    said = outcome.read_text(encoding='utf-8')
    assert 'class=environment' in said
    assert '4 asked, 3 is all this box has' in said
