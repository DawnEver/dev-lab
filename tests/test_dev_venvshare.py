"""A worktree borrows a built environment of its key: an overlay runs ITS source over the donor's packages."""

from __future__ import annotations

import json
import os
import subprocess
import venv
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_lab.dev import (
    _dep_bootstrap,
    buildidentity,
    nativelane,
    venvcurrent,
    venvfollow,
    venvpointer,
    venvprune,
    venvshare,
)
from dev_lab.dev.venvpath import VENV_LAYOUTS

KEY = 'k' * 64


def _donor(tmp_path: Path, *, key: str = KEY) -> tuple[Path, Path]:
    """A donor checkout with a published real env: a third-party ``thirdparty`` and an editable ``.pth`` to its src."""
    root = tmp_path / 'donor'
    env = root / venvpointer.HOME / 'abc-1'
    venv.EnvBuilder(with_pip=False).create(env)
    venvcurrent.publish(root, env, census=list)
    site = venvshare.site_packages(env)
    assert site is not None
    (site / 'thirdparty.py').write_text('X = 1\n', encoding='utf-8')
    (root / 'src').mkdir()
    (site / '_editable_impl_proj.pth').write_text(f'{root / "src"}\n', encoding='utf-8')
    (env / venvfollow.ENV_STAMP).write_text(key, encoding='utf-8')
    return root, env


def test_a_donor_is_another_checkouts_published_env_stamped_at_the_key(tmp_path: Path) -> None:
    root, env = _donor(tmp_path)
    here = tmp_path / 'wt'
    found = venvshare.donor(here, KEY, stamp=venvfollow.ENV_STAMP, checkouts=(root, here))
    assert found == (root, env)
    assert venvshare.donor(here, 'other', stamp=venvfollow.ENV_STAMP, checkouts=(root,)) is None
    assert venvshare.donor(root, KEY, stamp=venvfollow.ENV_STAMP, checkouts=(root,)) is None  # never itself


def test_an_overlay_never_donates(tmp_path: Path) -> None:
    root, env = _donor(tmp_path)
    (env / venvshare.BORROWED).write_text('elsewhere', encoding='utf-8')
    assert venvshare.donor(tmp_path / 'wt', KEY, stamp=venvfollow.ENV_STAMP, checkouts=(root,)) is None


def test_the_overlay_runs_its_own_source_over_the_donors_packages(tmp_path: Path) -> None:
    root, env = _donor(tmp_path)
    here = tmp_path / 'wt'
    (here / 'src').mkdir(parents=True)
    prefix = here / venvpointer.HOME / 'abc-2'
    venvshare.lay_overlay(here, prefix, root, env)
    python = prefix.joinpath(*VENV_LAYOUTS[os.name][1:])
    out = subprocess.run(
        [str(python), '-c', 'import sys, thirdparty; print("\\n".join(sys.path))'],
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
    ).stdout.splitlines()
    mine, theirs = str((here / 'src').resolve()), str((root / 'src').resolve())
    assert mine in out
    assert theirs not in out or out.index(mine) < out.index(theirs)
    assert (prefix / venvshare.BORROWED).read_text(encoding='utf-8') == str(env.resolve())


def test_reclaim_keeps_an_environment_an_overlay_borrows(tmp_path: Path) -> None:
    root = tmp_path / 'repo'
    lent = root / venvpointer.HOME / 'a-lent'
    venv.EnvBuilder(with_pip=False).create(lent)
    live = root / venvpointer.HOME / 'b-live'
    venv.EnvBuilder(with_pip=False).create(live)
    venvcurrent.publish(root, live, census=list)
    overlay = root / venvpointer.HOME / 'c-overlay'
    overlay.mkdir()
    (overlay / venvshare.BORROWED).write_text(str(lent.resolve()), encoding='utf-8')
    assert venvshare.borrowers(lent, checkouts=(root,)) == (overlay,)
    lines = venvcurrent.reclaim(root, census=list)
    assert lent.is_dir(), lines
    assert any('lent' in line and str(lent) in line for line in lines)


def test_a_bootstrap_borrows_and_publishes_instead_of_building(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, env = _donor(tmp_path)
    here = tmp_path / 'wt'
    (here / 'src').mkdir(parents=True)
    monkeypatch.setattr(venvfollow, 'env_key', lambda _checkout: KEY)
    monkeypatch.setattr(venvshare, 'donor', lambda *_a, **_k: (root, env))
    monkeypatch.setattr(_dep_bootstrap, 'after_sync', lambda *_a, **_k: 0)
    code = _dep_bootstrap.borrow(
        here, {}, run=lambda *_a, **_k: SimpleNamespace(returncode=0), census=list, environment={}
    )
    assert code == 0
    published = venvpointer.named(here)
    assert published is not None
    assert (published / venvshare.BORROWED).is_file()
    assert venvfollow.stale(here) is None


def test_no_donor_means_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(venvshare, 'donor', lambda *_a, **_k: None)
    assert _dep_bootstrap.borrow(tmp_path, {}, run=lambda *_a, **_k: None, census=list, environment={}) is None


def test_prune_keeps_an_environment_an_overlay_borrows(tmp_path: Path) -> None:
    root = tmp_path / 'repo'
    lent = root / venvpointer.HOME / 'a-20260101T000000Z'
    venv.EnvBuilder(with_pip=False).create(lent)
    live = root / venvpointer.HOME / 'b-20260102T000000Z'
    venv.EnvBuilder(with_pip=False).create(live)
    venvcurrent.publish(root, live, census=list)
    overlay = root / venvpointer.HOME / 'c-overlay'
    overlay.mkdir()
    (overlay / venvshare.BORROWED).write_text(str(lent.resolve()), encoding='utf-8')
    rows = {row.env.name: row.keep for row in venvprune.plan(root, census=list)}
    assert rows['a-20260101T000000Z'].startswith('lent')


def test_the_overlay_carries_native_executables_but_no_console_shims(tmp_path: Path) -> None:
    root, env = _donor(tmp_path)
    site = venvshare.site_packages(env)
    assert site is not None
    info = site / 'proj-1.dist-info'
    info.mkdir()
    (info / 'entry_points.txt').write_text('[console_scripts]\nproj = proj:main\n', encoding='utf-8')
    scripts = env.joinpath(*VENV_LAYOUTS[os.name][1:]).parent
    suffix = '.exe' if os.name == 'nt' else ''
    (scripts / f'ruff{suffix}').write_bytes(b'native')
    (scripts / f'proj{suffix}').write_bytes(b'shim')
    prefix = tmp_path / 'wt' / venvpointer.HOME / 'abc-2'
    venvshare.lay_overlay(tmp_path / 'wt', prefix, root, env)
    own = prefix.joinpath(*VENV_LAYOUTS[os.name][1:]).parent
    assert (own / f'ruff{suffix}').read_bytes() == b'native'
    assert not (own / f'proj{suffix}').exists()


def _native_repo(here: Path) -> None:
    """A worktree declaring one editable native path source, ``pkg_native`` at ``rust/pkg_native``."""
    crate = here / 'rust' / 'pkg_native'
    crate.mkdir(parents=True)
    (crate / 'Cargo.toml').write_text('[package]\nname = "pkg_native"\n', encoding='utf-8')
    (here / 'pyproject.toml').write_text(
        '[project]\nname = "proj"\n[tool.uv]\npackage = false\n'
        '[tool.uv.sources]\npkg_native = { path = "rust/pkg_native", editable = true }\n',
        encoding='utf-8',
    )


def test_native_sources_name_each_declared_crate_path(tmp_path: Path) -> None:
    _native_repo(tmp_path)
    assert buildidentity.sources(tmp_path) == {'pkg-native': tmp_path / 'rust' / 'pkg_native'}


def _fake_build(prefix: Path, calls: list[list[str]]):  # noqa: ANN202
    """A build step that installs ``pkg_native`` (marking whose it is) into the overlay's own site-packages."""

    def build(argv: list[str], **_kw: object) -> SimpleNamespace:
        calls.append(list(argv))
        site = venvshare.site_packages(prefix)
        assert site is not None
        (site / 'pkg_native').mkdir()
        (site / 'pkg_native' / '__init__.py').write_text('WHOSE = "own"\n', encoding='utf-8')
        info = site / 'pkg_native-0.0.0.dist-info'
        info.mkdir()
        (info / 'METADATA').write_text('Metadata-Version: 2.1\nName: pkg_native\nVersion: 0.0.0\n', encoding='utf-8')
        url = (prefix.parents[1] / 'rust' / 'pkg_native').resolve().as_uri()
        (info / 'direct_url.json').write_text(
            json.dumps({'url': url, 'dir_info': {'editable': True}}), encoding='utf-8'
        )
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    return build


def test_a_natives_overlay_builds_only_its_own_native_which_shadows_the_donors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, env = _donor(tmp_path)
    lent = venvshare.site_packages(env)
    assert lent is not None
    (lent / 'pkg_native').mkdir()
    (lent / 'pkg_native' / '__init__.py').write_text('WHOSE = "donor"\n', encoding='utf-8')
    here = tmp_path / 'wt'
    (here / 'src').mkdir(parents=True)
    _native_repo(here)
    natives = buildidentity.declared(here)
    assert natives
    prefix = here / venvpointer.HOME / 'abc-2'
    venvshare.lay_overlay(here, prefix, root, env)
    calls: list[list[str]] = []
    monkeypatch.setattr(_dep_bootstrap.shutil, 'which', lambda _name: 'uv')
    why = _dep_bootstrap.build_natives(here, prefix, natives, run=_fake_build(prefix, calls), environment={})
    assert why is None
    assert len(calls) == 1
    argv = calls[0]
    assert argv[:3] == ['uv', 'pip', 'install']
    assert '--no-deps' in argv
    assert str(here / 'rust' / 'pkg_native') in argv
    assert str(prefix.joinpath(*VENV_LAYOUTS[os.name][1:])) in argv
    assert buildidentity.installed(prefix) == natives  # stamped: verify judges it current
    python = prefix.joinpath(*VENV_LAYOUTS[os.name][1:])
    out = subprocess.run(
        [str(python), '-c', 'import pkg_native, thirdparty; print(pkg_native.WHOSE)'],
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
    ).stdout.strip()
    assert out == 'own'


def test_a_natives_bootstrap_borrows_then_builds_its_natives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, env = _donor(tmp_path)
    here = tmp_path / 'wt'
    (here / 'src').mkdir(parents=True)
    _native_repo(here)
    natives = buildidentity.declared(here)
    built: list[Path] = []

    def build(_root: Path, prefix: Path, wanted: dict[str, str], **_kw: object) -> None:
        assert wanted == natives
        built.append(prefix)

    monkeypatch.setattr(venvfollow, 'env_key', lambda _checkout: KEY)
    monkeypatch.setattr(venvshare, 'donor', lambda *_a, **_k: (root, env))
    monkeypatch.setattr(_dep_bootstrap, 'after_sync', lambda *_a, **_k: 0)
    monkeypatch.setattr(_dep_bootstrap, 'build_natives', build)
    monkeypatch.setattr(nativelane, 'held_back', lambda _root: '')
    code = _dep_bootstrap.borrow(here, natives, run=lambda *_a, **_k: None, census=list, environment={})
    assert code == 0
    published = venvpointer.named(here)
    assert published is not None
    assert built == [published]


def test_a_failed_native_build_drops_the_overlay_and_builds_in_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, env = _donor(tmp_path)
    here = tmp_path / 'wt'
    (here / 'src').mkdir(parents=True)
    _native_repo(here)
    monkeypatch.setattr(venvfollow, 'env_key', lambda _checkout: KEY)
    monkeypatch.setattr(venvshare, 'donor', lambda *_a, **_k: (root, env))
    monkeypatch.setattr(_dep_bootstrap, 'build_natives', lambda *_a, **_k: 'cargo failed')
    monkeypatch.setattr(nativelane, 'held_back', lambda _root: '')
    natives = buildidentity.declared(here)
    assert _dep_bootstrap.borrow(here, natives, run=lambda *_a, **_k: None, census=list, environment={}) is None
    assert venvpointer.named(here) is None
    assert not any((here / venvpointer.HOME).iterdir())


def test_a_stale_native_on_an_overlay_reborrows_and_rebuilds_only_the_native(tmp_path: Path) -> None:
    live = tmp_path / 'live'
    live.mkdir()
    natives = {'pkg-native': 'new'}
    assert not _dep_bootstrap.reborrows(live, natives)  # a built env syncs as before
    (live / venvshare.BORROWED).write_text('donor', encoding='utf-8')
    assert _dep_bootstrap.reborrows(live, natives)  # an overlay whose native is stale lays a fresh one
    assert not _dep_bootstrap.reborrows(live, {})
