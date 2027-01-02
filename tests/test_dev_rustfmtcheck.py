"""CARGO-FMT at the hooks (D218, D219): the staged or pushed ``.rs`` files are rustfmt-checked under a pinned style.

The style is the Cargo edition plus the exact channel of ``rust-toolchain.toml`` (D219); a ``rustfmt.toml`` is
optional, and when present its edition must agree. The refusal's door, ``--write <Cargo.toml>``, formats what the
check judges, and neither hands rustfmt more files than one Windows command line holds (os error 206).
"""

from __future__ import annotations

import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from dev_lab.dev import rustfmtcheck

_LIB = ['rust/crates/a/src/lib.rs']
#: Windows' CreateProcess command-line cap: a longer line fails with os error 206.
_WINDOWS_LIMIT = 32_767
_GIT = shutil.which('git') or 'git'


def _workspace(root: Path, *, pin: str | None = None, channel: str | None = '1.100.0') -> Path:
    rust = root / 'rust'
    (rust / 'crates' / 'a' / 'src').mkdir(parents=True)
    (rust / 'Cargo.toml').write_text(
        '[workspace]\nmembers = ["crates/a"]\n\n[workspace.package]\nedition = "2024"\n', encoding='utf-8'
    )
    (rust / 'crates' / 'a' / 'Cargo.toml').write_text(
        '[package]\nname = "a"\nedition.workspace = true\n', encoding='utf-8'
    )
    if channel is not None:
        (rust / 'rust-toolchain.toml').write_text(f'[toolchain]\nchannel = "{channel}"\n', encoding='utf-8')
    if pin is not None:
        (rust / 'rustfmt.toml').write_text(pin, encoding='utf-8')
    (rust / 'crates/a/src/lib.rs').write_text('pub fn a() {}\n', encoding='utf-8')
    return rust


def _stub_rustfmt(monkeypatch: pytest.MonkeyPatch, seen: list[list[str]]) -> None:
    """The rustfmt contract, stubbed: ``--check`` exits 1 with a diff on an unformatted file, else it formats.

    Any other program (git, listing a tree) runs for real; every rustfmt line must fit Windows' command-line cap.
    """
    real = rustfmtcheck._door.run

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[0] != 'rustfmt':
            return real(argv, cwd=kwargs['cwd'], capture_output=True, text=True, encoding='utf-8', check=False)
        seen.append(argv)
        assert len(subprocess.list2cmdline(argv)) < _WINDOWS_LIMIT, 'a rustfmt line Windows refuses (os error 206)'
        cwd = Path(str(kwargs['cwd']))
        files = [cwd / one for one in argv if one.endswith('.rs')]
        if '--check' not in argv:
            for file in files:
                file.write_text(file.read_text(encoding='utf-8').replace('( )', '()'), encoding='utf-8')
            return subprocess.CompletedProcess(argv, 0, stdout='')
        bad = [one for one in files if '( )' in one.read_text(encoding='utf-8')]
        return subprocess.CompletedProcess(argv, 1 if bad else 0, stdout=''.join(f'Diff in {one}\n' for one in bad))

    monkeypatch.setattr(rustfmtcheck.shutil, 'which', lambda _name: 'rustfmt')
    monkeypatch.setattr(rustfmtcheck._door, 'run', run)


@pytest.mark.parametrize('channel', [None, 'stable', '1.100'])
def test_a_tree_whose_toolchain_pins_no_exact_channel_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], channel: str | None
) -> None:
    """D219: a floating toolchain re-flows the tree on a bump, so the check refuses naming the file to pin."""
    _workspace(tmp_path, channel=channel)
    assert rustfmtcheck.check(tmp_path, _LIB) == 1
    said = capsys.readouterr().out
    assert 'CARGO-FMT' in said
    assert 'rust/rust-toolchain.toml' in said


@pytest.mark.parametrize('pin', ['style_edition = "2021"\n', 'edition = "2021"\n'])
def test_a_rustfmt_toml_disagreeing_with_the_cargo_edition_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pin: str
) -> None:
    _workspace(tmp_path, pin=pin)
    assert rustfmtcheck.check(tmp_path, _LIB) == 1
    said = capsys.readouterr().out
    assert 'rust/rustfmt.toml' in said
    assert '"2024"' in said


@pytest.mark.parametrize('pin', [None, 'style_edition = "2024"\nedition = "2024"\n'])
def test_an_unformatted_file_is_refused_naming_the_door_and_a_formatted_one_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, pin: str | None
) -> None:
    """PLANTED CONTROL: the same file, formatted, passes -- with no rustfmt.toml, or one agreeing with the edition."""
    seen: list[list[str]] = []
    _stub_rustfmt(monkeypatch, seen)
    _workspace(tmp_path, pin=pin)
    lib = tmp_path / _LIB[0]
    lib.write_text('pub fn a( )->u8{1}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, _LIB) == 1
    said = capsys.readouterr().out
    assert 'CARGO-FMT' in said
    assert 'Door: python -m dev_lab.dev.rustfmtcheck --write rust/Cargo.toml' in said
    assert seen[0][:4] == ['rustfmt', '--check', '--edition', '2024'], 'the Cargo edition is the style (D219)'
    lib.write_text('pub fn a() -> u8 {\n    1\n}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, _LIB) == 0


def _many(rust: Path, members: int, files: int) -> list[str]:
    """*members* more crates of *files* long-named ``.rs`` files each, unformatted: their root-relative paths."""
    names = ['crates/a', *(f'crates/member_with_a_long_descriptive_name_{m:03}' for m in range(members))]
    (rust / 'Cargo.toml').write_text(
        f'[workspace]\nmembers = {names!r}\n\n[workspace.package]\nedition = "2024"\n'.replace("'", '"'),
        encoding='utf-8',
    )
    made: list[str] = []
    for m in range(members):
        crate = rust / names[m + 1]
        (crate / 'src').mkdir(parents=True)
        (crate / 'Cargo.toml').write_text(f'[package]\nname = "m{m}"\nedition.workspace = true\n', encoding='utf-8')
        for f in range(files):
            file = crate / 'src' / f'a_module_whose_name_is_long_enough_to_count_{f:03}.rs'
            file.write_text('pub fn a( ) {}\n', encoding='utf-8')
            made.append(file.relative_to(rust.parent).as_posix())
    return made


def test_batches_cover_every_file_exactly_once_and_each_line_fits_windows() -> None:
    """Windows error 206: rustfmt is never handed more files than one command line holds, and none is lost."""
    head = ['C:/toolchains/rust/cargo/bin/rustfmt.exe', '--check', '--edition', '2024']
    files = [f'crates/member_{m:03}/src/a module with spaces {f:03}.rs' for m in range(200) for f in range(40)]
    lines = rustfmtcheck.batches(head, files)
    assert len(lines) > 1, 'the planted workspace overflows one command line'
    assert all(line[: len(head)] == head for line in lines)
    assert all(len(subprocess.list2cmdline(line)) <= rustfmtcheck.COMMAND_LINE_BUDGET for line in lines)
    assert rustfmtcheck.COMMAND_LINE_BUDGET < _WINDOWS_LIMIT
    handed = Counter(one for line in lines for one in line[len(head) :])
    assert handed == Counter(files), 'every file exactly once, in order'
    assert [one for line in lines for one in line[len(head) :]] == files
    assert rustfmtcheck.batches(head, []) == [], 'no files, no rustfmt call'
    assert rustfmtcheck.batches(head, ['x' * 40_000]) == [[*head, 'x' * 40_000]], 'an over-long file still runs alone'


def test_a_large_workspace_is_checked_and_its_door_formats_it_within_the_windows_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal's door is one short command that works at any size, and the tree it formats then passes."""
    subprocess.run([_GIT, 'init', '-q', str(tmp_path)], check=True)
    seen: list[list[str]] = []
    _stub_rustfmt(monkeypatch, seen)
    rust = _workspace(tmp_path)
    made = _many(rust, members=120, files=12)
    (tmp_path / '.gitignore').write_text('target/\n', encoding='utf-8')
    (rust / 'target' / 'debug').mkdir(parents=True)
    (rust / 'target' / 'debug' / 'build.rs').write_text('fn  x( ){}\n', encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    assert rustfmtcheck.main(made) == 1
    said = capsys.readouterr().out
    door = said.rsplit('Door: ', 1)[1].strip()
    assert door == 'python -m dev_lab.dev.rustfmtcheck --write rust/Cargo.toml'
    assert len(door) < _WINDOWS_LIMIT
    checked = Counter(one for argv in seen for one in argv[4:])
    assert len(seen) > 1, 'the check batched the large staged set'
    assert set(checked.values()) == {1}, 'each staged file judged exactly once'

    seen.clear()
    assert rustfmtcheck.main(['--write', 'rust/Cargo.toml']) == 0, 'the door, as named above'
    written = Counter(one for argv in seen for one in argv[3:])
    assert len(seen) > 1, 'the door batched the large tree'
    assert set(written.values()) == {1}, 'each file of the tree formatted exactly once'
    assert set(written) == {one.removeprefix('rust/') for one in made} | {'crates/a/src/lib.rs'}
    assert '( )' in (rust / 'target' / 'debug' / 'build.rs').read_text(encoding='utf-8'), 'ignored files untouched'

    seen.clear()
    assert rustfmtcheck.main(made) == 0, 'the tree the door formatted passes the check'


def test_the_write_door_refuses_a_manifest_heading_no_tree_naming_its_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A member's manifest is no tree (its workspace is), so --write names the Cargo.toml the refusal gave."""
    _workspace(tmp_path)
    assert rustfmtcheck.write(tmp_path, 'rust/crates/a/Cargo.toml') == 1
    assert 'Door: python -m dev_lab.dev.rustfmtcheck --write' in capsys.readouterr().out


def test_files_outside_any_cargo_tree_or_deleted_are_not_judged(tmp_path: Path) -> None:
    (tmp_path / 'loose.rs').write_text('fn  x(){}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, ['loose.rs', 'gone.rs', 'a.py']) == 0


def test_a_missing_rustfmt_is_refused_with_its_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _workspace(tmp_path)
    monkeypatch.setattr(rustfmtcheck.shutil, 'which', lambda _name: None)
    assert rustfmtcheck.check(tmp_path, _LIB) == 1
    assert 'rustup component add rustfmt' in capsys.readouterr().out


def test_the_write_door_outside_a_git_checkout_is_refused_naming_its_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The door lists the tree through git; where git cannot list it, the refusal says where to run it."""
    monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path.parent))
    _workspace(tmp_path)
    assert rustfmtcheck.write(tmp_path, 'rust/Cargo.toml') == 1
    assert 'from the root of its git checkout' in capsys.readouterr().out


def test_a_call_that_names_no_file_judges_the_whole_checkout_and_says_how_many(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """2027-01-02: it judged nothing and ended clean without a word, beside two misformatted files."""
    _workspace(tmp_path)
    subprocess.run([_GIT, 'init', '-q', str(tmp_path)], check=True)
    _stub_rustfmt(monkeypatch, [])
    monkeypatch.chdir(tmp_path)
    assert rustfmtcheck.main([]) == 0
    assert '1 .rs file(s) judged, clean' in capsys.readouterr().out
    (tmp_path / _LIB[0]).write_text('pub fn a( ) {}\n', encoding='utf-8')
    assert rustfmtcheck.main([]) == 1
    assert 'rustfmtcheck --write rust/Cargo.toml' in capsys.readouterr().out
