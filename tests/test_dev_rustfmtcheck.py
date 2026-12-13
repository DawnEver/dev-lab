"""CARGO-FMT at the hooks (D218): the staged or pushed ``.rs`` files are rustfmt-checked under a PINNED style."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dev_lab.dev import rustfmtcheck

_HAS_RUSTFMT = shutil.which('rustfmt') is not None


def _workspace(root: Path, *, pin: str | None = 'style_edition = "2024"\n') -> Path:
    rust = root / 'rust'
    (rust / 'crates' / 'a' / 'src').mkdir(parents=True)
    (rust / 'Cargo.toml').write_text(
        '[workspace]\nmembers = ["crates/a"]\n\n[workspace.package]\nedition = "2024"\n', encoding='utf-8'
    )
    (rust / 'crates' / 'a' / 'Cargo.toml').write_text(
        '[package]\nname = "a"\nedition.workspace = true\n', encoding='utf-8'
    )
    if pin is not None:
        (rust / 'rustfmt.toml').write_text(pin, encoding='utf-8')
    return rust


def test_an_unpinned_rust_root_is_refused_naming_the_file_and_key_to_add(tmp_path: Path, capsys) -> None:
    """No rustfmt.toml carrying style_edition: a toolchain bump would re-flow the tree, so the check refuses."""
    _workspace(tmp_path, pin=None)
    (tmp_path / 'rust/crates/a/src/lib.rs').write_text('pub fn a() {}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, ['rust/crates/a/src/lib.rs']) == 1
    said = capsys.readouterr().out
    assert 'RUSTFMT-STYLE-PINNED' in said
    assert 'rust/rustfmt.toml' in said
    assert 'style_edition = "2024"' in said


def test_a_rustfmt_toml_without_style_edition_is_refused(tmp_path: Path, capsys) -> None:
    _workspace(tmp_path, pin='max_width = 100\n')
    (tmp_path / 'rust/crates/a/src/lib.rs').write_text('pub fn a() {}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, ['rust/crates/a/src/lib.rs']) == 1
    assert 'RUSTFMT-STYLE-PINNED' in capsys.readouterr().out


@pytest.mark.skipif(not _HAS_RUSTFMT, reason='rustfmt is not installed on this host')
def test_an_unformatted_file_is_refused_naming_the_door_and_a_formatted_one_passes(tmp_path: Path, capsys) -> None:
    """PLANTED CONTROL: the same file, formatted, passes."""
    _workspace(tmp_path)
    lib = tmp_path / 'rust/crates/a/src/lib.rs'
    lib.write_text('pub fn a( )->u8{1}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, ['rust/crates/a/src/lib.rs']) == 1
    said = capsys.readouterr().out
    assert 'CARGO-FMT' in said
    assert 'cargo fmt --manifest-path rust/Cargo.toml' in said
    lib.write_text('pub fn a() -> u8 {\n    1\n}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, ['rust/crates/a/src/lib.rs']) == 0


def test_files_outside_any_cargo_tree_or_deleted_are_not_judged(tmp_path: Path) -> None:
    (tmp_path / 'loose.rs').write_text('fn  x(){}\n', encoding='utf-8')
    assert rustfmtcheck.check(tmp_path, ['loose.rs', 'gone.rs', 'a.py']) == 0


def test_a_missing_rustfmt_is_refused_with_its_door(tmp_path: Path, capsys, monkeypatch) -> None:
    _workspace(tmp_path)
    (tmp_path / 'rust/crates/a/src/lib.rs').write_text('pub fn a() {}\n', encoding='utf-8')
    monkeypatch.setattr(rustfmtcheck.shutil, 'which', lambda _name: None)
    assert rustfmtcheck.check(tmp_path, ['rust/crates/a/src/lib.rs']) == 1
    assert 'rustup component add rustfmt' in capsys.readouterr().out
