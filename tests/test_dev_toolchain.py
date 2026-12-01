"""The toolchain diagnosis names each gap the target checkout needs, and nothing it does not."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_lab.dev.toolchain import Gap, diagnose, probe_linker, unchosen_toolchain

if TYPE_CHECKING:
    from pathlib import Path


def _checkout(root: Path, *, rust: bool) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'pyproject.toml').write_text('[project]\nname = "x"\nrequires-python = ">=3.13"\n', encoding='utf-8')
    if rust:
        (root / 'rust').mkdir()
        (root / 'rust' / 'Cargo.toml').write_text('[workspace]\n', encoding='utf-8')
    return root


def test_a_bare_host_is_told_every_gap_at_once(tmp_path: Path) -> None:
    root = _checkout(tmp_path / 'c', rust=True)
    root_home = tmp_path / 'home'
    gaps = diagnose(root, which=lambda _t: None, home=root_home, python_found=lambda _uv, _s: False)
    assert [gap.tool for gap in gaps] == ['git', 'uv', 'cargo']


def test_the_python_asked_for_is_the_targets_requires_python(tmp_path: Path) -> None:
    root = _checkout(tmp_path, rust=False)
    asked: list[str] = []
    gaps = diagnose(root, which=lambda t: f'/bin/{t}', python_found=lambda _uv, spec: asked.append(spec) or False)
    assert asked == ['>=3.13']
    assert [gap.tool for gap in gaps] == ['python >=3.13']


def test_a_complete_host_and_a_checkout_without_rust_have_no_gap(tmp_path: Path) -> None:
    """Planted control: the diagnosis must be able to say nothing is missing."""
    root = _checkout(tmp_path, rust=False)
    assert diagnose(root, which=lambda _t: None if _t == 'cargo' else '/bin/x', python_found=lambda *_: True) == []


def test_rustups_own_bin_counts_as_cargo(tmp_path: Path) -> None:
    root = _checkout(tmp_path / 'c', rust=True)
    home = tmp_path / 'home'
    (home / '.cargo' / 'bin').mkdir(parents=True)
    for name in ('cargo', 'cargo.exe'):
        (home / '.cargo' / 'bin' / name).write_text('', encoding='utf-8')
    found = diagnose(root, which=lambda t: None if t == 'cargo' else '/bin/x', home=home, python_found=lambda *_: True)
    assert found == []


def test_the_linker_probe_carries_the_pin_and_names_the_failure(tmp_path: Path) -> None:
    root = _checkout(tmp_path / 'c', rust=True)
    (root / 'rust-toolchain.toml').write_text('[toolchain]\nchannel = "1.90"\n', encoding='utf-8')
    work = tmp_path / 'work'
    seen: list[bool] = []

    def failing(_argv: list[str]) -> tuple[int, str]:
        seen.append((work / 'linker_probe' / 'rust-toolchain.toml').is_file())
        return 1, 'error: linker `link.exe` not found\n'

    gap = probe_linker(root, 'cargo', run=failing, work=work)
    assert seen == [True]
    assert gap is not None
    assert 'link.exe' in gap.why
    assert probe_linker(root, 'cargo', run=lambda _argv: (0, ''), work=work) is None


def test_the_python_remedy_goes_through_the_network_door(tmp_path: Path) -> None:
    """2026-11-27: the remedy was a bare `uv python install`, a network verb the agent guard refuses as printed."""
    root = _checkout(tmp_path, rust=False)
    (gap,) = diagnose(root, which=lambda t: f'/bin/{t}', python_found=lambda *_: False)
    assert ' -m dev_lab.dev.netverb -- /bin/uv python install ">=3.13"' in gap.remedy


def _rustup(home: Path, settings: str | None) -> dict[str, str]:
    """A PLANTED rustup: its proxies on a bin directory and its home holding *settings*; the build's environment."""
    for name in ('cargo', 'cargo.exe', 'rustup', 'rustup.exe'):
        (home / '.cargo' / 'bin').mkdir(parents=True, exist_ok=True)
        (home / '.cargo' / 'bin' / name).write_text('', encoding='utf-8')
    (home / '.rustup' / 'toolchains' / 'stable-x86_64-unknown-linux-gnu').mkdir(parents=True)
    if settings is not None:
        (home / '.rustup' / 'settings.toml').write_text(settings, encoding='utf-8')
    return {'RUSTUP_HOME': str(home / '.rustup')}


_NO_DEFAULT = 'version = "12"\nprofile = "default"\n\n[overrides]\n'
_MATURIN = '[project]\nname = "native"\n[build-system]\nrequires = ["maturin"]\nbuild-backend = "maturin"\n'


def _native(root: Path) -> Path:
    """A checkout whose sync builds ``rust/pybind/native`` with maturin, through a ``[tool.uv.sources]`` path."""
    build = root / 'rust' / 'pybind' / 'native'
    build.mkdir(parents=True)
    (build / 'pyproject.toml').write_text(_MATURIN, encoding='utf-8')
    (build / 'Cargo.toml').write_text('[package]\nname = "native"\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text(
        '[project]\nname = "x"\n[tool.uv.sources]\nnative = { path = "rust/pybind/native", editable = true }\n'
        'other = { index = "vendor" }\n',
        encoding='utf-8',
    )
    return build


def _unchosen(root: Path, home: Path, environ: dict[str, str]) -> Gap | None:
    return unchosen_toolchain(root, environ, which=lambda _tool: None, home=home)


def test_a_rustup_with_no_default_and_no_declared_toolchain_is_a_named_gap(tmp_path: Path) -> None:
    """Measured 2026-11-30 (a consumer): a toolchain installed, no default in a non-login process, none declared."""
    build = _native(tmp_path / 'c')
    home = tmp_path / 'home'
    gap = _unchosen(tmp_path / 'c', home, _rustup(home, _NO_DEFAULT))
    assert gap is not None
    line = gap.line()
    assert str(build) in line, 'the cause names the build'
    assert 'no default toolchain' in line
    assert 'dev_lab.dev.rusttoolchain render' in line, 'the door: declare it, which the kit renders'
    assert 'rustup default' in line, 'the other door: a host default'


def test_a_rustup_that_was_never_configured_has_no_default_either(tmp_path: Path) -> None:
    _native(tmp_path / 'c')
    home = tmp_path / 'home'
    assert _unchosen(tmp_path / 'c', home, _rustup(home, None)) is not None


@pytest.mark.parametrize(
    'pin', ['rust-toolchain.toml', 'rust/rust-toolchain.toml', 'rust/pybind/native/rust-toolchain']
)
def test_a_declared_toolchain_reaches_the_build_from_anywhere_above_it(tmp_path: Path, pin: str) -> None:
    """Rustup reads the pin from the build's directory UP, so the repo's root file needs no default on the host."""
    root = tmp_path / 'c'
    _native(root)
    home = tmp_path / 'home'
    environ = _rustup(home, _NO_DEFAULT)
    assert _unchosen(root, home, environ) is not None, 'PLANTED CONTROL: undeclared, it is a gap'
    (root / pin).write_text('[toolchain]\nchannel = "1.90.0"\n', encoding='utf-8')
    assert _unchosen(root, home, environ) is None


def test_a_pin_beside_the_build_does_not_reach_it(tmp_path: Path) -> None:
    """PLANTED CONTROL: a pin in a SIBLING directory is not above the build, so rustup never reads it."""
    root = tmp_path / 'c'
    _native(root)
    home = tmp_path / 'home'
    (root / 'docs').mkdir()
    (root / 'docs' / 'rust-toolchain.toml').write_text('[toolchain]\nchannel = "1.90.0"\n', encoding='utf-8')
    assert _unchosen(root, home, _rustup(home, _NO_DEFAULT)) is not None


def test_whatever_else_chooses_the_toolchain_is_no_gap(tmp_path: Path) -> None:
    """A default, the process's ``RUSTUP_TOOLCHAIN``, a directory override: each is rustup's own answer."""
    root = tmp_path / 'c'
    _native(root)
    home = tmp_path / 'home'
    environ = _rustup(home, _NO_DEFAULT)
    assert _unchosen(root, home, {**environ, 'RUSTUP_TOOLCHAIN': 'stable'}) is None
    settings = home / '.rustup' / 'settings.toml'
    settings.write_text(f'[overrides]\n\'{root.resolve()}\' = "stable"\n', encoding='utf-8')
    assert _unchosen(root, home, environ) is None, 'an override on the checkout'
    settings.write_text(f'[overrides]\n\'{(tmp_path / "elsewhere").resolve()}\' = "stable"\n', encoding='utf-8')
    assert _unchosen(root, home, environ) is not None, 'PLANTED CONTROL: an override on another directory'
    settings.write_text('default_toolchain = "stable-x86_64-unknown-linux-gnu"\n', encoding='utf-8')
    assert _unchosen(root, home, environ) is None, 'a default'


def test_only_a_rustup_that_builds_this_checkout_is_judged(tmp_path: Path) -> None:
    """No maturin build, a cargo that is not rustup's, a settings file nobody can read: never refused."""
    root = tmp_path / 'c'
    build = _native(root)
    home = tmp_path / 'home'
    environ = _rustup(home, _NO_DEFAULT)
    plain = _checkout(tmp_path / 'plain', rust=True)
    assert _unchosen(plain, home, environ) is None, 'a Rust workspace no sync builds'
    for name in ('rustup', 'rustup.exe'):
        (home / '.cargo' / 'bin' / name).unlink()
    assert _unchosen(root, home, environ) is None, 'a cargo with no rustup beside it chooses nothing'
    home = tmp_path / 'other'
    environ = _rustup(home, 'default_toolchain = [unreadable')
    assert _unchosen(root, home, environ) is None, 'what cannot be read is not proof'
    assert build.is_dir()
