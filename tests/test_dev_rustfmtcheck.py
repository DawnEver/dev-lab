"""CARGO-FMT at the hooks (D218, D219): the staged or pushed ``.rs`` files are rustfmt-checked under a pinned style.

The style is the Cargo edition plus the exact channel of ``rust-toolchain.toml`` (D219); a ``rustfmt.toml`` is
optional, and when present its edition must agree.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import rustfmtcheck

_LIB = ['rust/crates/a/src/lib.rs']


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
    """The rustfmt contract, stubbed: exit 1 with a diff when a handed file is unformatted."""

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        bad = [one for one in argv if one.endswith('.rs') and '( )' in Path(one).read_text(encoding='utf-8')]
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
    assert 'cargo fmt --manifest-path rust/Cargo.toml' in said
    assert seen[0][:4] == ['rustfmt', '--check', '--edition', '2024'], 'the Cargo edition is the style (D219)'
    lib.write_text('pub fn a() -> u8 {\n    1\n}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, _LIB) == 0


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
