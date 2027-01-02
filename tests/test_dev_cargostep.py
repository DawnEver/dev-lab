"""CARGO RUNS NATIVELY BESIDE PYTEST (T8, 2026-11-24): its own step, its own result, never a pytest wrapper."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import lab_commons.launch as _door
import pytest
from _cargo_probe import usable_cargo
from lab_commons.box import Refused
from lab_commons.compute.measured import Measured
from lab_commons.hpc.builds import INCREMENTAL, Builds
from lab_commons.hpc.config import Cost, Policy

from dev_lab.dev import _cargo_failures, cargoargv, cargoshared, cargostep, cargowall, heavybox, localpart, verify
from dev_lab.dev._famconfig_cargo_rows import (
    ALLOWED_PEDANTIC,
    CARGO_SECTION_ROWS,
    CLIPPY_LINTS,
    DENIED_PEDANTIC,
    RUST_LINTS,
    WARNED_PEDANTIC,
    clippy_flags,
    denied_lints,
    unknown_lints,
    warn_by_default,
)
from dev_lab.dev._verify_native import native_steps
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.producer import OUTCOME_VAR, PRODUCING_VAR, ProducerExit, producing
from dev_lab.dev.rusttoolchain import CHANNEL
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


def test_a_cargo_item_is_planned_at_its_cold_wall_however_little_was_learned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B93: an unmeasured cargo item was priced at the 60 s prior and Slurm cut its cold build at 1-2 min.

    The part's cold walls reach the plan as priced floors keyed by item id (a file key: no ``::``), so the estimate
    of a never-measured item is at least its cold wall; with no floors it falls back to the prior (planted control).
    """
    # the items as the part lists them, never a copy: 2026-12-26 a new kind of item had no wall here, and no cargo part
    # of any head was submitted for an evening
    whole, split = 'rust/Cargo.toml', 'other/Cargo.toml'
    monkeypatch.setattr(cargostep, 'workspaces_at', lambda _root, _sha: (whole, split))
    monkeypatch.setattr(cargoshared, 'unpack', lambda *_: None)
    monkeypatch.setattr(
        cargoshared, 'tested_crates', lambda _root, one: ('other/a/Cargo.toml',) if one == split else ()
    )
    rows = cargostep.items(tmp_path, 'f' * 40)
    assert {row['command'] for row in rows} == {*cargostep.COMMANDS, cargostep.CRATE_TEST}
    assert set(cargowall.COLD_WALL_S) == {*cargostep.COMMANDS, cargostep.CRATE_TEST}
    floors = cargowall.cold_priced(cargostep.PART, Builds(), tmp_path, 'f' * 40).priced_floors
    assert set(floors) == {row['node'] for row in rows}
    assert cargowall.cold_priced('base', Builds(), tmp_path, 'f' * 40).priced_floors == {}, 'a pytest part is as it was'
    ids = [[row['node']] for row in rows]
    cold = [cargowall.COLD_WALL_S[row['command']] for row in rows]
    unmeasured, _ = Measured.of({}).estimate(ids, Cost())
    assert all(seconds < wall for seconds, wall in zip(unmeasured, cold, strict=True)), 'planted control'
    floored, _ = Measured.of({}).floored(floors).estimate(ids, Cost())
    assert all(seconds >= wall for seconds, wall in zip(floored, cold, strict=True))
    policy = Policy()
    crates = [[row['node']] for row in rows if row['command'] == cargostep.CRATE_TEST]
    needed = cargowall.COLD_MEM_GB[cargostep.CRATE_TEST]
    assert crates, 'the planted workspace has a tested crate'
    for ask in crates:
        assert Measured.of({}).item_gb(ask, Cost(), policy) < needed, 'planted control: the prior is killed in rustc'
        assert Measured.of({}).floored(floors).item_gb(ask, Cost(), policy) >= needed * policy.safety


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


def _produced(run: Callable[[list[str]], int], output: str = '') -> Callable[[list[str]], tuple[int, str]]:
    """*run* as :func:`cargostep.produce` launches: ``(exit code, captured output)``."""
    return lambda argv: (run(argv), output)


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
    assert argv_seen[0][-4:] == ['rust/Cargo.toml', '--workspace', '--locked', '--no-fail-fast']
    for command in ('clippy', 'doc'):
        assert '--keep-going' in cargoargv.argv('cargo', 'm', command), 'one broken crate hides no finding of another'


def test_rustfmt_and_clippy_are_steps_of_their_own_beside_cargo_test() -> None:
    """dev-lab#1033: formatting and lint drift is a named red, never a later child's re-format."""
    assert cargostep.COMMANDS == ('fmt', 'clippy', 'doc', 'test')
    assert cargoargv.argv('cargo', 'Cargo.toml', 'fmt') == [
        'cargo', 'fmt', '--manifest-path', 'Cargo.toml', '--all', '--', '--check'
    ]  # fmt: skip
    clippy = cargoargv.argv('cargo', 'Cargo.toml', 'clippy')
    assert clippy[:10] == [
        'cargo', 'clippy', '--manifest-path', 'Cargo.toml', '--workspace', '--all-targets', '--locked',
        '--keep-going', '--message-format=json', '--',
    ]  # fmt: skip
    assert clippy[10:] == clippy_flags()


def test_clippy_denies_exactly_the_rows_default_groups_and_named_pedantic_lints() -> None:
    """The family's rule: the named pedantic set is declared once in the lint rows and the step derives from it."""
    _, exact, _ = CARGO_SECTION_ROWS[CLIPPY_LINTS]
    assert exact['pedantic'] == {'level': 'warn', 'priority': -1}
    assert all(exact[lint] == 'deny' for lint in DENIED_PEDANTIC)
    denied = denied_lints()
    assert 'clippy::all' in denied
    assert {f'clippy::{lint}' for lint in DENIED_PEDANTIC} <= set(denied)


def test_the_pedantic_table_is_the_ruled_2040_table() -> None:
    """Toolchain D243 (dev-lab #2040): 33 deny, 25 warn, 11 allow over a ``pedantic`` base that stays warn."""
    _, exact, _ = CARGO_SECTION_ROWS[CLIPPY_LINTS]
    assert exact['pedantic'] == {'level': 'warn', 'priority': -1}, 'the base stays warn (D46)'
    sets = {'deny': set(DENIED_PEDANTIC), 'warn': set(WARNED_PEDANTIC), 'allow': set(ALLOWED_PEDANTIC)}
    assert {level: len(lints) for level, lints in sets.items()} == {'deny': 33, 'warn': 25, 'allow': 11}
    assert not sets['deny'] & sets['warn']
    assert not sets['deny'] & sets['allow']
    assert not sets['warn'] & sets['allow']
    assert sets['deny'] == {
        'assert_is_empty', 'assigning_clones', 'bool_to_int_with_if', 'borrow_as_ptr',
        'case_sensitive_file_extension_comparisons', 'cast_lossless', 'cast_possible_truncation', 'cast_sign_loss',
        'checked_conversions', 'elidable_lifetime_names', 'explicit_iter_loop', 'ignored_unit_patterns',
        'implicit_clone', 'inconsistent_struct_constructor', 'manual_assert', 'manual_assert_eq', 'manual_bit_width',
        'manual_ilog2', 'map_unwrap_or', 'match_wildcard_for_single_variants', 'must_use_candidate',
        'needless_continue', 'range_minus_one', 'range_plus_one', 'redundant_closure_for_method_calls',
        'semicolon_if_nothing_returned', 'single_char_pattern', 'stable_sort_primitive', 'uninlined_format_args',
        'unnecessary_trailing_comma', 'unnested_or_patterns', 'used_underscore_binding', 'verbose_bit_mask',
    }  # fmt: skip
    assert sets['warn'] == {
        'cast_possible_wrap', 'cast_precision_loss', 'doc_markdown', 'fn_params_excessive_bools', 'format_collect',
        'format_push_string', 'index_refutable_slice', 'large_stack_arrays', 'large_types_passed_by_value',
        'manual_let_else', 'manual_midpoint', 'match_same_arms', 'missing_errors_doc', 'missing_panics_doc',
        'needless_for_each', 'needless_pass_by_value', 'nonminimal_bool', 'option_option', 'struct_excessive_bools',
        'too_many_lines', 'trivially_copy_pass_by_ref', 'unnecessary_wraps', 'unused_self', 'wildcard_imports',
        'zero_sized_map_values',
    }  # fmt: skip
    assert sets['allow'] == {
        'comparison_chain', 'default_trait_access', 'float_cmp', 'if_not_else', 'implicit_hasher',
        'items_after_statements', 'many_single_char_names', 'similar_names', 'single_match_else',
        'struct_field_names', 'unreadable_literal',
    }  # fmt: skip
    for level, lints in sets.items():
        assert all(exact[lint] == level for lint in lints), level
    assert exact['cast_possible_truncation'] == exact['cast_sign_loss'] == 'deny'
    assert exact['cast_precision_loss'] == 'warn', 'demoted from deny by D243'


def test_a_pedantic_warning_outside_the_named_set_never_fails_the_step() -> None:
    """machine-application-cli D46: pedantic WARNS workspace-wide; no flag escalates a warning the rows leave warn."""
    flags = clippy_flags()
    pairs = list(zip(flags[::2], flags[1::2], strict=True))
    assert ('-D', 'warnings') not in pairs, 'escalates pedantic, the rows say warn (D46)'
    assert ('-A', 'clippy::pedantic') not in pairs, 'silences pedantic, the rows say warn (D46)'
    named = min(pairs.index(('-D', f'clippy::{lint}')) for lint in DENIED_PEDANTIC)
    assert pairs.index(('-W', 'clippy::pedantic')) < named, 'last flag wins: the named denies after the group'
    assert ('-D', 'clippy::doc_markdown') not in pairs, 'a pedantic lint outside the deny set'


def test_clippy_flags_restate_every_row_and_nothing_else() -> None:
    """The rendered ``[workspace.lints]`` is the one source: each flag is one row's level, group rows first."""
    levels = {'deny': '-D', 'warn': '-W', 'allow': '-A', 'forbid': '-F'}
    expected = set()
    for table, prefix in ((CLIPPY_LINTS, 'clippy::'), (RUST_LINTS, '')):
        for lint, value in CARGO_SECTION_ROWS[table][1].items():
            level = cast('dict[str, str]', value)['level'] if isinstance(value, dict) else cast('str', value)
            expected.add((levels[level], f'{prefix}{lint}'))
    flags = clippy_flags()
    assert set(zip(flags[::2], flags[1::2], strict=True)) == expected
    assert flags[:4] == ['-D', 'clippy::all', '-W', 'clippy::pedantic'], 'priority -1 groups before single lints'


def test_rustdoc_is_a_step_of_its_own_denying_warnings() -> None:
    """dev-lab#1082: a broken intra-doc link or bare URL is a named red, ``cargo doc <manifest>``."""
    assert cargostep.node('Cargo.toml', 'doc') == 'cargo doc Cargo.toml'
    assert cargoargv.argv('cargo', 'Cargo.toml', 'doc') == [
        'cargo', 'doc', '--manifest-path', 'Cargo.toml', '--workspace', '--no-deps', '--locked',
        '--keep-going', '--message-format=json',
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
        _repo(tmp_path / 'doc'), run=_produced(_boxed(lambda argv: code if argv[1] == 'doc' else 0)), cargo='cargo'
    )
    assert doc_only == exit_code, 'a red rustdoc alone reds the part'
    assert posted.pop()['cells']['cargo doc rust/Cargo.toml']['status'] == status
    fmt_only = cargostep.produce(
        _repo(tmp_path / 'fmt'), run=_produced(_boxed(lambda argv: code if argv[1] == 'fmt' else 0)), cargo='cargo'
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

    assert cargostep.produce(_repo(tmp_path / 'repo'), run=_produced(run), cargo='cargo') == ProducerExit.UNREACHABLE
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
    assert cargostep.produce(_repo(tmp_path), run=lambda _argv: (0, ''), cargo='cargo') == ProducerExit.USAGE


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
        ['cargo', 'test', '--manifest-path', crate, '--locked', '--no-fail-fast']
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
    assert [argv[-3:] for argv in seen] == [[crate, '--locked', '--no-fail-fast']]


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

    assert cargostep.produce(_repo(tmp_path / 'repo'), run=_produced(run), cargo='cargo') == ProducerExit.UNREACHABLE
    said = outcome.read_text(encoding='utf-8')
    assert 'class=environment' in said
    assert '4 asked, 3 is all this box has' in said


_PARENT = 'cargo test rust/Cargo.toml'
_RUNNING = '     Running tests/expm_is_scipy.rs (target/debug/deps/expm_is_scipy-0a1b2c3d)'
_COMPILE_ERROR = (
    '   Compiling numerics v0.1.0\n'
    'error[E0308]: mismatched types\n --> crates/numerics/src/lib.rs:3:5\n'
    'error[E0425]: cannot find value `x` in this scope\n'
    'error: could not compile `numerics` (lib) due to 2 previous errors\n'
)


def _cargo_output(tests: list[tuple[str, str]]) -> str:
    """One test binary's planted ``cargo test`` output; *tests* are ``(name, panic location)``, ``''`` an ok."""
    failed = [(name, at) for name, at in tests if at]
    lines = ['   Compiling numerics v0.1.0', _RUNNING, '', f'running {len(tests)} tests']
    lines += [f'test {name} ... {"FAILED" if at else "ok"}' for name, at in tests]
    if failed:
        lines += ['', 'failures:', '']
        for name, at in failed:
            lines += [f'---- {name} stdout ----', '', f"thread '{name}' panicked at {at}:"]
            lines += [f'{name} diverged from scipy', 'note: run with `RUST_BACKTRACE=1`', '']
        lines += ['failures:', *(f'    {name}' for name, _ in failed), '']
    word = 'FAILED' if failed else 'ok'
    lines += [f'test result: {word}. {len(tests) - len(failed)} passed; {len(failed)} failed']
    return '\n'.join(lines) + '\n'


def _produce_test_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, output: str) -> tuple[int, Any]:
    """Produce the part with ``cargo test`` exiting *code* after printing *output*; ``(exit, posted cells)``."""
    posted: list[dict[str, Any]] = []
    _producing(monkeypatch, posted)
    run = _boxed(lambda argv: code if argv[1] == 'test' else 0)
    exited = cargostep.produce(
        _repo(tmp_path), run=lambda argv: (run(argv), output if 'test' in argv else ''), cargo='cargo'
    )
    (record,) = posted
    return exited, record['cells']


@pytest.mark.parametrize(
    ('tests', 'named'),
    [
        ([('a', ''), ('every_fixture', 'crates/numerics/tests/expm_is_scipy.rs:98:5')], ['every_fixture']),
        ([('m::one', 'tests/x.rs:1:2'), ('two', 'tests/x.rs:3:4'), ('ok', '')], ['m::one', 'two']),
        ([('a', ''), ('b', '')], []),
    ],
    ids=['one-failing', 'two-failing', 'all-green'],
)
def test_a_red_cargo_test_cell_names_each_failing_test_with_its_panic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tests: list[tuple[str, str]], named: list[str]
) -> None:
    """numerics-lab #206: the record said only ``cargo test Cargo.toml exited 101``; the test lived in the CI log."""
    exited, cells = _produce_test_output(tmp_path, monkeypatch, 101 if named else 0, _cargo_output(tests))
    children = {one: cell for one, cell in cells.items() if one.startswith(f'{_PARENT}::')}
    assert sorted(children) == [f'{_PARENT}::expm_is_scipy::{name}' for name in named]
    if not named:
        assert (exited, cells[_PARENT]['status']) == (ProducerExit.PASS, 'ok')
        return
    assert (exited, cells[_PARENT]['status']) == (ProducerExit.FAIL, 'rejected')
    listed = ', '.join(f'expm_is_scipy::{name}' for name in named)
    assert cells[_PARENT]['reason']['text'].endswith(f'exited 101: {len(named)} failing test(s): {listed}')
    at = dict(tests)
    for name in named:
        reason = children[f'{_PARENT}::expm_is_scipy::{name}']['reason']
        assert (reason['kind'], reason['text']) == ('assertion', f'panicked at {at[name]}: {name} diverged from scipy')


def test_a_panic_line_with_a_thread_id_keeps_its_message_and_both_sides() -> None:
    """Rust 1.91 prints ``thread 'x' (3155689) panicked``: every reason was the location alone (consumer 2026-12-26)."""
    output = """\
     Running unittests src/lib.rs (/t/deps/mesh-0a1b2c)
test band::same ... FAILED
failures:
---- band::same stdout ----
thread 'band::same' (3155689) panicked at src/band.rs:285:5:
assertion `left == right` failed: one input, one mesh
  left: (120, 204)
 right: (121, 206)
note: run with `RUST_BACKTRACE=1`
"""
    said = 'assertion `left == right` failed: one input, one mesh; left: (120, 204); right: (121, 206)'
    assert _cargo_failures.failures(output) == ([('mesh::band::same', f'panicked at src/band.rs:285:5: {said}')], '')


def test_a_compile_error_is_its_own_reason_naming_the_first_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test ran: the cell says the build broke, naming the first ``error[...]`` line, never a test assertion."""
    exited, cells = _produce_test_output(tmp_path, monkeypatch, 101, _COMPILE_ERROR)
    assert exited == ProducerExit.FAIL
    assert [one for one in cells if '::' in one] == []
    cell = cells[_PARENT]
    assert (cell['status'], cell['reason']['kind']) == ('rejected', 'compile')
    assert cell['reason']['text'].endswith('exited 101 before any test ran: error[E0308]: mismatched types')


def test_a_killed_compiler_says_how_it_ended_behind_its_long_command() -> None:
    command = '/r/bin/rustc --crate-name contracts ' + '--deny=some_lint ' * 400
    output = (
        'error: could not compile `contracts` (lib)\n\nCaused by:\n'
        f"  process didn't exit successfully: `{command}` (signal: 9, SIGKILL: kill)\n"
    )
    said = _cargo_failures.item_result('cargo doc', 'doc', 101, output)['reason']['text']
    assert "process didn't exit successfully: `/r/bin/rustc ...` (signal: 9, SIGKILL: kill)" in said


def test_a_failing_tests_reason_is_bounded() -> None:
    long = _cargo_output([('t', 'x.rs:1:1')]).replace('t diverged from scipy', 'y' * 1000)
    ((name, why),), compile_error = _cargo_failures.failures(long)
    assert (name, compile_error) == ('expm_is_scipy::t', '')
    assert len(why) == _cargo_failures.REASON_CHARS
    assert why.endswith('...')


def _spawned(code: int, output: str) -> Callable[..., tuple[int, str]]:
    """A planted :func:`spawn_captured`: ``(code, output)`` whatever it runs."""

    def spawn(argv: list[str], *, cwd: Path, keep: Path, wall_s: float) -> tuple[int, str]:
        del argv, cwd, keep, wall_s
        return code, output

    return spawn


def test_what_a_cluster_item_says_is_kept_in_the_tree_line_by_line(tmp_path: Path) -> None:
    """2026-12-27: a crate cut at its limit on three commits left nothing; its output now outlives the task."""
    log = _cargo_failures.kept_log(tmp_path, _PARENT)
    assert log == tmp_path / '.lab-ci' / 'cargo-test-rust-Cargo-toml.log'
    said = 'import sys; print("     Running unittests src/lib.rs"); print("test a::b ... ok"); sys.exit(3)'
    for _attempt in range(2):
        code, output = _cargo_failures.spawn_captured([sys.executable, '-c', said], cwd=tmp_path, keep=log)
        assert (code, len(output.splitlines())) == (3, 2)
    assert log.read_text(encoding='utf-8').count('test a::b ... ok') == 2, 'a second attempt follows the first'


_ONE_THREAD = 'say("test m::quick ... ok\\n"); say("test m::endless ... ")'
_MANY_THREADS = (
    'say("test m::endless has been running for over 60 seconds\\n"); '
    'say("test m::late has been running for over 60 seconds\\ntest m::late ... ok\\n")'
)


@pytest.mark.parametrize('spoken', [_ONE_THREAD, _MANY_THREADS])
def test_a_test_that_does_not_return_is_ended_by_name_and_the_next_binary_runs(tmp_path: Path, spoken: str) -> None:
    """2026-12-29: one crate was silent for 4 h in a test no log named; its item had no verdict on six commits."""
    log = _cargo_failures.kept_log(tmp_path, _PARENT)
    head = 'import sys, time, subprocess\ndef say(text): sys.stdout.write(text); sys.stdout.flush()\n'
    binary = tmp_path / 'binary.py'
    binary.write_text(f'{head}{spoken}\ntime.sleep(600)\n', encoding='utf-8')
    cargo = (
        f'{head}say("     Running unittests src/lib.rs (deps/a-1f)\\n")\n'
        f'subprocess.run([sys.executable, {str(binary)!r}])\n'
        'say("     Running tests/b.rs (deps/b-1f)\\ntest after ... ok\\n"); sys.exit(101)'
    )
    code, output = _cargo_failures.spawn_captured([sys.executable, '-c', cargo], cwd=tmp_path, keep=log, wall_s=3)
    found = _cargo_failures.item_result(_PARENT, 'test', code, output)
    assert list(found['failures']) == [f'{_PARENT}::a::m::endless']
    assert 'did not return within 0.05 min' in found['failures'][f'{_PARENT}::a::m::endless']
    assert 'test after ... ok' in output
    assert 'test m::endless ... FAILED' in log.read_text(encoding='utf-8')


def test_silence_while_no_test_runs_ends_nothing(tmp_path: Path) -> None:
    link = 'import time; print("   Compiling a v0.1.0", flush=True); time.sleep(1.5); print("done", end="")'
    code, output = _cargo_failures.spawn_captured([sys.executable, '-c', link], cwd=tmp_path, wall_s=0.3)
    assert (code, output.splitlines()) == (0, ['   Compiling a v0.1.0', 'done'])


def test_a_red_cluster_item_carries_its_failing_tests_back_in_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cluster path said only ``exited 101``: the item's returned reason and failures now name the test."""
    planted = _cargo_output([('a', ''), ('every_fixture', 'tests/expm_is_scipy.rs:98:5')])
    monkeypatch.setattr(cargostep.shutil, 'which', lambda _name: 'cargo')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cargostep, 'spawn_captured', _spawned(101, planted))
    item = {'manifest': 'rust/Cargo.toml', 'command': 'test', 'node': _PARENT}
    failed = cargostep.run_item(item)
    first, *below = str(failed['reason']['text']).splitlines()
    assert first.endswith('exited 101: 1 failing test(s): expm_is_scipy::every_fixture')
    assert below == [
        'expm_is_scipy::every_fixture -- panicked at tests/expm_is_scipy.rs:98:5: every_fixture diverged from scipy'
    ]
    assert {k: failed[k] for k in ('exit', 'node', 'failures')} == {
        'exit': 101,
        'node': _PARENT,
        'failures': {
            f'{_PARENT}::expm_is_scipy::every_fixture': 'panicked at tests/expm_is_scipy.rs:98:5: '
            'every_fixture diverged from scipy'
        },
    }
    monkeypatch.setattr(cargostep, 'spawn_captured', _spawned(101, _COMPILE_ERROR))
    broken = cargostep.run_item(item)
    assert broken['reason']['kind'] == _cargo_failures.COMPILE
    monkeypatch.setattr(cargostep, 'spawn_captured', _spawned(0, planted))
    assert cargostep.run_item(item) == {'exit': 0, 'node': _PARENT}


def test_the_record_lists_every_failing_test_under_its_own_binary_and_the_slowest_binaries() -> None:
    """The first full cluster run, 2026-12-22: unit tests read under the binary before theirs, and the list was cut."""
    many = [(f'kernels::a_rather_long_module_name::case_{n}', f'src/k.rs:{n}:1') for n in range(1, 31)]
    unit = '     Running unittests src/lib.rs (target/debug/deps/compile_assemble-0a1b2c3d)'
    output = (
        _cargo_output([('a', '')]).rstrip() + '; finished in 2.10s\n'
        + _cargo_output(many).replace(_RUNNING, unit).rstrip() + '; finished in 900.40s\n'
    )  # fmt: skip
    said = _cargo_failures.item_result(_PARENT, 'test', 101, output)
    first, *below = said['reason']['text'].splitlines()
    assert len(first) <= _cargo_failures.REASON_CHARS
    named = [line.split(' -- ')[0] for line in below[:-1]]
    assert named == [f'compile_assemble::{name}' for name, _ in many], 'all of them, none under expm_is_scipy'
    assert below[-1] == 'slowest test binaries: compile_assemble 900 s, expm_is_scipy 2 s'


def test_a_cargo_refusal_with_no_diagnostic_names_its_error_line_in_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measured 2026-12-19: three cluster items read only ``exit 101`` -- one died in 8 s, before any compile.

    Those items ran a dev-lab pinned before the item named its finding; an array task's output has no read door on the
    account, so the record is all a reader gets. Cargo's own ``error:`` line is carried, and with no error line at all
    (a killed child) the last line it said.
    """
    refusal = (
        '    Updating crates.io index\n'
        'error: the lock file /t/Cargo.lock needs to be updated but --locked was passed to prevent this\n'
        'If you want to try to generate the lock file without accessing the network, remove the --locked flag\n'
    )
    monkeypatch.setattr(cargostep.shutil, 'which', lambda _name: 'cargo')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cargostep, 'spawn_captured', _spawned(101, refusal))
    item = {'manifest': 'rust/Cargo.toml', 'command': 'clippy', 'node': 'cargo clippy rust/Cargo.toml'}
    failed = cargostep.run_item(item)
    assert failed['reason']['text'].splitlines()[0] == (
        'cargo clippy rust/Cargo.toml exited 101: error: the lock file /t/Cargo.lock needs to be updated but '
        '--locked was passed to prevent this'
    )
    monkeypatch.setattr(cargostep, 'spawn_captured', _spawned(101, 'Killed\n'))
    killed = cargostep.run_item(item)
    assert (
        killed['reason']['text'].splitlines()[0]
        == 'cargo clippy rust/Cargo.toml exited 101 with no parsable finding; it last said: Killed'
    )


def test_the_crates_are_unpacked_once_before_any_task_and_a_failed_fetch_stops_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Three tasks on three nodes unpacked one crate into one ``~/.cargo``, whose lock stops no other node."""
    ran: list[list[str]] = []

    def fetch(line: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        ran.append(line)
        return subprocess.CompletedProcess(line, 101, '', 'no network')

    monkeypatch.setattr(cargoshared.shutil, 'which', lambda _name: 'cargo')
    monkeypatch.setattr(cargoshared._door, 'run', fetch)
    monkeypatch.setattr(cargostep, 'workspaces_at', lambda _root, _sha: ('rust/Cargo.toml',))
    listed = cargostep.items(tmp_path, 'a' * 40)
    assert [one['command'] for one in listed] == list(cargostep.COMMANDS)
    assert [line[1] for line in ran] == ['fetch', 'metadata'], 'one fetch; the crates it cannot list stay one command'
    assert 'no network' in capsys.readouterr().err


def test_each_crate_with_a_test_is_an_item_of_its_own_and_runs_that_crate_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-25: one ``cargo test`` of a workspace was ended at four hours on every round, and answered nothing."""

    def crate(name: str, *, tested: bool) -> dict[str, object]:
        return {'manifest_path': str(tmp_path.resolve() / 'rust' / name / 'Cargo.toml'), 'targets': [{'test': tested}]}

    said = json.dumps({'packages': [crate('b', tested=True), crate('a', tested=True), crate('tool', tested=False)]})
    monkeypatch.setattr(cargoshared.shutil, 'which', lambda _name: 'cargo')
    monkeypatch.setattr(cargoshared._door, 'run', lambda line, **_k: subprocess.CompletedProcess(line, 0, said, ''))
    monkeypatch.setattr(cargostep, 'workspaces_at', lambda _root, _sha: ('rust/Cargo.toml',))
    listed = cargostep.items(tmp_path, 'a' * 40)
    assert [one['node'] for one in listed] == [
        'cargo fmt rust/Cargo.toml', 'cargo clippy rust/Cargo.toml', 'cargo doc rust/Cargo.toml',
        'cargo test rust/a/Cargo.toml', 'cargo test rust/b/Cargo.toml',
    ]  # fmt: skip
    ran: list[list[str]] = []
    monkeypatch.setattr(cargostep, 'spawn_captured', lambda line, **_k: ran.append(line) or (0, ''))
    assert cargostep.run_item(listed[-1]) == {'exit': 0, 'node': 'cargo test rust/b/Cargo.toml'}
    assert '--workspace' not in ran[0]
    assert ran[0][ran[0].index('--manifest-path') + 1] == 'rust/b/Cargo.toml'


def test_a_broken_build_scripts_own_words_reach_the_record() -> None:
    output = (
        '   Compiling tract-linalg v0.23.11\n'
        'warning: unused variable: `x`\n'
        'warning: tract-linalg@0.23.11: a.S:4: Error: bad debug line\n'
        'error: failed to run custom build command for `tract-linalg v0.23.11`\n\nCaused by:\n'
        "  process didn't exit successfully (exit status: 1)\n  --- stdout\n"
        + '  cargo:rerun-if-changed=x\n' * 200
        + '  --- stderr\n  Error: no such instruction: `tdpbssd`\n'
    )
    text = _cargo_failures.item_result('cargo clippy m', 'clippy', 101, output)['reason']['text']
    assert text.splitlines()[0].endswith('error: failed to run custom build command for `tract-linalg v0.23.11`')
    assert 'no such instruction' in text
    assert 'rerun-if-changed' not in text
    assert 'a.S:4: Error: bad debug line' in text, 'cargo prints the compiler above the error'
    assert 'unused variable' not in text


def test_a_red_targeted_crate_step_names_each_failing_test(tmp_path: Path) -> None:
    """Verify's targeted crate run named only ``cargo test <manifest>``; it now names the failing test too."""
    crate = 'rust/crates/a/Cargo.toml'
    planted = _cargo_output([('a', ''), ('every_fixture', 'tests/expm_is_scipy.rs:98:5')])

    def tee(argv: list[str], *, cwd: Path, handle: io.StringIO) -> int:
        del cwd
        handle.write(planted)
        return _boxed(lambda _child: 101)(argv)

    log = io.StringIO()
    red = cargostep.crate_step(tmp_path, crate, handle=log, tee=tee, cargo='cargo')
    parent = f'cargo test {crate}'
    assert red.failures == (parent, f'{parent}::expm_is_scipy::every_fixture')
    assert red.reported == red.failures
    assert planted in log.getvalue(), 'the tap writes through to the log'


_UNUSED = 'pub fn f() -> u8 {\n    let unused = 1;\n    2\n}\n'
_RECURSION = 'pub fn f(x: u8) -> u8 {\n    f(x)\n}\n'
_PEDANTIC = '/// One.\n#[must_use]\npub fn f(x: u8) -> i8 {\n    x as i8\n}\n'
_MANIFEST = '[package]\nname = "planted"\nversion = "0.1.0"\nedition = "2021"\n'


@pytest.mark.parametrize(
    ('source', 'fails', 'lint'),
    [
        (_UNUSED, True, 'unused_variables'),
        (_RECURSION, True, 'unconditional_recursion'),
        (_PEDANTIC, False, 'cast_possible_wrap'),
    ],
)
def test_a_plain_rustc_warning_fails_the_clippy_step_and_a_pedantic_one_only_warns(
    tmp_path: Path, source: str, lint: str, *, fails: bool
) -> None:
    """Toolchain 2026-12-14: with no ``-D warnings``, the rows' rustc warn-by-default denies keep a warning fatal.

    PLANTED CONTROL: a pedantic lint the table keeps warn (``cast_possible_wrap``) warns and the step passes
    (machine-application-cli D46).
    """
    cargo, unusable = usable_cargo()
    if cargo is None:
        pytest.xfail(f'no usable cargo on this host ({unusable}): clippy cannot run here')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'lib.rs').write_text(source, encoding='utf-8')
    manifest = tmp_path / 'Cargo.toml'
    manifest.write_text(_MANIFEST, encoding='utf-8')
    # the family toolchain, as a repo's rendered rust-toolchain.toml selects it: its lint names are the rows'
    env = {**os.environ, 'CARGO_TARGET_DIR': str(tmp_path / 'target'), 'RUSTUP_TOOLCHAIN': CHANNEL}
    # CI tests/base 2026-12-15: a cargo on PATH without the family toolchain (or its clippy) failed all three cases
    # instead of naming the absence -- rustup's refusal is no lint verdict.
    clippy = _door.run(
        [cargo, 'clippy', '--version'], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace',
        check=False,
    )  # fmt: skip
    wanted = f'clippy 0.1.{CHANNEL.split(".")[1]}'  # clippy versions as 0.1.<rustc minor>
    if clippy.returncode != 0 or not clippy.stdout.startswith(wanted):
        pytest.xfail(
            f'no clippy of the family toolchain {CHANNEL} here (rustup toolchain install {CHANNEL} '
            f'--component clippy): {(clippy.stdout + clippy.stderr).strip()[-300:]}'
        )
    lock = [cargo, 'generate-lockfile', '--offline', '--manifest-path', str(manifest)]
    assert _door.run(lock, env=env, check=False).returncode == 0
    argv = cargoargv.argv(cargo, str(manifest), 'clippy')
    done = _door.run(argv, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False)
    assert (done.returncode != 0) is fails, done.stderr[-2000:]
    named = {lint, lint.replace('_', '-')}
    shown = done.stdout + done.stderr  # clippy's JSON diagnostics are on stdout
    assert any(one in shown for one in named), f'{lint} is named: an error, or (pedantic) a visible warning'
    assert 'unknown lint' not in done.stderr, 'every row is a lint of the family toolchain'


_PLANTED_HELP = (
    '    dead-code  warn  meaning\n    warnings  warn  all\n    box-pointers  allow  x\n'
    'Lint groups provided by rustc:\n    unused  warn  y\n'
)


def test_the_denied_rustc_lints_are_exactly_the_pinned_toolchains_warn_by_default_set(tmp_path: Path) -> None:
    """A toolchain bump cannot silently reopen the gap: the committed set is re-read from the pinned rustc.

    PLANTED CONTROL: the parser reads a lint row's level, never a group row nor ``warnings`` itself.
    """
    assert warn_by_default(_PLANTED_HELP) == ('dead_code',)
    assert unknown_lints('warning: unknown lint: `tail_call_track_caller`') == {'tail_call_track_caller'}
    rustup = shutil.which('rustup')
    if rustup is None:
        pytest.xfail('no rustup on this host: the pinned rustc cannot be read here')
    argv = [rustup, 'run', CHANNEL, 'rustc', '-W', 'help']
    done = _door.run(argv, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False)
    if done.returncode != 0:
        pytest.xfail(f'rustc {CHANNEL} cannot run here (rustup toolchain install {CHANNEL}): {done.stderr[-300:]}')
    listed = warn_by_default(done.stdout)
    (tmp_path / 'probe.rs').write_text('', encoding='utf-8')
    deny = [flag for lint in listed for flag in ('-D', lint)]
    probe = [rustup, 'run', CHANNEL, 'rustc', '--crate-type', 'lib', '--emit', 'metadata', '--out-dir', str(tmp_path)]
    tried = _door.run(
        [*probe, *deny, str(tmp_path / 'probe.rs')],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
    )
    pinned = set(listed) - unknown_lints(tried.stderr)
    _, exact, _ = CARGO_SECTION_ROWS[RUST_LINTS]
    committed = {lint for lint, value in exact.items() if isinstance(value, dict)}
    paste = ''.join(f"    '{lint}',\n" for lint in sorted(pinned))
    assert committed == pinned, (
        f'rustc {CHANNEL} warn-by-default drifted: new {sorted(pinned - committed)}, '
        f'gone {sorted(committed - pinned)}; regenerate _RUSTC_WARN_BY_DEFAULT in '
        f'dev_lab.dev._famconfig_cargo_rows with:\n{paste}'
    )


_CLIPPY = 'cargo clippy rust/Cargo.toml'


def _diagnostic(code: str, file: str, line: int, *, level: str = 'error', message: str = 'planted finding') -> str:
    """One planted ``--message-format=json`` compiler message: *code* at *file*:*line*, rendered as rustc does."""
    rendered = f'{level}: {message}\n --> {file}:{line}:5\n  |\n'
    span = {'file_name': file, 'line_start': line, 'column_start': 5, 'is_primary': True}
    body = {'level': level, 'message': message, 'code': {'code': code}, 'spans': [span], 'rendered': rendered}
    return json.dumps({'reason': 'compiler-message', 'message': body})


def _json_run(*diagnostics: str) -> str:
    """A planted JSON cargo run: a progress line, the *diagnostics*, a non-message record and cargo's error."""
    finished = json.dumps({'reason': 'build-finished', 'success': False})
    lines = ['    Checking numerics v0.1.0', *diagnostics, finished, 'error: could not compile `numerics` (lib)']
    return '\n'.join(lines) + '\n'


def _ids(command: str, output: str) -> list[str]:
    return sorted(_cargo_failures.cells(f'cargo {command} rust/Cargo.toml', command, 101, output))


def test_each_clippy_error_is_a_child_cell_whose_id_survives_a_shifted_line() -> None:
    """D107 (1): a red clippy cell named nothing below the command; each error-level lint is now its own cell.

    The id is ``<lint>@<file>`` (k-th repeat ``#k``), never the line: an edit above a finding keeps its id.
    """
    base = _json_run(
        _diagnostic('clippy::needless_return', 'crates/a/src/lib.rs', 10),
        _diagnostic('clippy::needless_return', 'crates/a/src/lib.rs', 30),
        _diagnostic('clippy::cast_lossless', 'crates/a/src/lib.rs', 12, level='warning'),
        _diagnostic('clippy::unwrap_used', 'crates\\b\\src\\x.rs', 4),
    )
    found = _cargo_failures.cells(_CLIPPY, 'clippy', 101, base)
    assert sorted(found) == [
        _CLIPPY,
        f'{_CLIPPY}::clippy::needless_return@crates/a/src/lib.rs',
        f'{_CLIPPY}::clippy::needless_return@crates/a/src/lib.rs#2',
        f'{_CLIPPY}::clippy::unwrap_used@crates/b/src/x.rs',
    ], 'a warning is no finding; a Windows path reads as posix'
    child = found[f'{_CLIPPY}::clippy::unwrap_used@crates/b/src/x.rs'].cell.reason
    assert child is not None
    assert (child.kind, child.text) == ('assertion', 'error: planted finding\n --> crates\\b\\src\\x.rs:4:5\n  |')
    parent = found[_CLIPPY].cell.reason
    assert parent is not None
    assert parent.text.startswith(f'{_CLIPPY} exited 101: 3 finding(s): clippy::needless_return@crates/a/src/lib.rs')
    shifted = _json_run(
        _diagnostic('clippy::needless_return', 'crates/a/src/lib.rs', 14),
        _diagnostic('clippy::needless_return', 'crates/a/src/lib.rs', 34),
        _diagnostic('clippy::unwrap_used', 'crates/b/src/x.rs', 9),
    )
    assert _ids('clippy', shifted) == sorted(found), 'a shifted line keeps every id'


def test_each_rustdoc_warning_or_error_is_a_child_cell() -> None:
    output = _json_run(
        _diagnostic('rustdoc::broken_intra_doc_links', 'src/lib.rs', 3, level='warning'),
        _diagnostic('rustdoc::bare_urls', 'src/lib.rs', 8),
    )
    assert _ids('doc', output) == [
        'cargo doc rust/Cargo.toml',
        'cargo doc rust/Cargo.toml::rustdoc::bare_urls@src/lib.rs',
        'cargo doc rust/Cargo.toml::rustdoc::broken_intra_doc_links@src/lib.rs',
    ]


@pytest.mark.parametrize(
    ('output', 'kind', 'tail'),
    [
        (_json_run(_diagnostic('E0308', 'src/lib.rs', 3, message='mismatched types')), 'compile', 'mismatched types'),
        (
            '    Checking numerics v0.1.0\nerror: could not compile `numerics`\n',
            'compile',
            'could not compile `numerics`',
        ),
        ('error: toolchain 1.92 is not installed\n', 'compile', 'not installed'),
        ('', 'environment', 'exited 101 with no parsable finding'),
    ],
    ids=['rustc-coded-error', 'no-diagnostic', 'toolchain-refusal', 'nothing-parsable'],
)
def test_a_lint_run_with_no_parsable_finding_keeps_one_cell_naming_why(output: str, kind: str, tail: str) -> None:
    """PLANTED CONTROL: a build break or an empty run makes no child, so the gate's command-only refusal says why."""
    for command in ('clippy', 'doc'):
        found = _cargo_failures.cells(f'cargo {command} rust/Cargo.toml', command, 101, output)
        ((name, cell),) = found.items()
        assert name == f'cargo {command} rust/Cargo.toml'
        assert cell.cell.reason is not None
        assert (cell.cell.reason.kind, cell.cell.reason.text.endswith(tail)) == (kind, True)


def test_a_red_clippy_cluster_item_and_verify_step_name_each_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cluster item (run_item) and verify's boxed step (_boxed_tee) read the same findings as the producer."""
    planted = _json_run(_diagnostic('clippy::unwrap_used', 'src/lib.rs', 4))
    finding = f'{_CLIPPY}::clippy::unwrap_used@src/lib.rs'
    monkeypatch.setattr(cargostep.shutil, 'which', lambda _name: 'cargo')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cargostep, 'spawn_captured', _spawned(101, planted))
    failed = cargostep.run_item({'manifest': 'rust/Cargo.toml', 'command': 'clippy', 'node': _CLIPPY})
    assert list(cast('dict[str, Any]', failed['failures'])) == [finding]

    def tee(argv: list[str], *, cwd: Path, handle: io.StringIO) -> int:
        del cwd
        handle.write(planted[:40])  # a write split mid-record still renders whole lines
        handle.write(planted[40:])
        return _boxed(lambda _child: 101)(argv)

    log = io.StringIO()
    red = cargostep.step(tmp_path, 'rust/Cargo.toml', 'clippy', handle=log, tee=tee, cargo='cargo')
    assert red.failures == (_CLIPPY, finding)
    shown = log.getvalue()
    assert 'error: planted finding\n --> src/lib.rs:4:5' in shown, 'the log shows the rendered diagnostic'
    assert '"reason"' not in shown, 'no raw JSON record reaches the log'
    assert '    Checking numerics v0.1.0\n' in shown


def test_clippy_and_doc_speak_json_and_test_does_not() -> None:
    for command, json_format in (('clippy', True), ('doc', True), ('test', False), ('check', False)):
        assert ('--message-format=json' in cargoargv.argv('cargo', 'Cargo.toml', command)) is json_format
