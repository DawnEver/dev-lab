"""A worktree borrows a built environment of its key: an overlay runs ITS source over the donor's packages."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import venv
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_lab.dev import _dep_bootstrap, nativeprebuilt, venvcurrent, venvfollow, venvpointer, venvprune, venvshare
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
    (env / venvpointer.BORROWED).write_text('elsewhere', encoding='utf-8')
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
    assert (prefix / venvpointer.BORROWED).read_text(encoding='utf-8') == str(env.resolve())


def test_reclaim_keeps_an_environment_an_overlay_borrows(tmp_path: Path) -> None:
    root = tmp_path / 'repo'
    lent = root / venvpointer.HOME / 'a-lent'
    venv.EnvBuilder(with_pip=False).create(lent)
    live = root / venvpointer.HOME / 'b-live'
    venv.EnvBuilder(with_pip=False).create(live)
    venvcurrent.publish(root, live, census=list)
    overlay = root / venvpointer.HOME / 'c-overlay'
    overlay.mkdir()
    (overlay / venvpointer.BORROWED).write_text(str(lent.resolve()), encoding='utf-8')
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
    code = _dep_bootstrap.borrow(here, run=lambda *_a, **_k: SimpleNamespace(returncode=0), census=list)
    assert code == 0
    published = venvpointer.named(here)
    assert published is not None
    assert (published / venvpointer.BORROWED).is_file()
    assert venvfollow.stale(here) is None


def test_the_main_checkout_builds_its_own_and_never_borrows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    here = tmp_path / 'main'
    here.mkdir()
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(here)], check=True)
    asked: list[object] = []
    monkeypatch.setattr(venvfollow, 'env_key', lambda _checkout: KEY)
    monkeypatch.setattr(venvshare, 'donor', lambda *a, **_k: asked.append(a))
    assert _dep_bootstrap.borrow(here, run=lambda *_a, **_k: None, census=list) is None
    assert asked == []


def test_no_donor_means_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(venvshare, 'donor', lambda *_a, **_k: None)
    assert _dep_bootstrap.borrow(tmp_path, run=lambda *_a, **_k: None, census=list) is None


def test_prune_keeps_an_environment_an_overlay_borrows(tmp_path: Path) -> None:
    root = tmp_path / 'repo'
    lent = root / venvpointer.HOME / 'a-20260101T000000Z'
    venv.EnvBuilder(with_pip=False).create(lent)
    live = root / venvpointer.HOME / 'b-20260102T000000Z'
    venv.EnvBuilder(with_pip=False).create(live)
    venvcurrent.publish(root, live, census=list)
    overlay = root / venvpointer.HOME / 'c-overlay'
    overlay.mkdir()
    (overlay / venvpointer.BORROWED).write_text(str(lent.resolve()), encoding='utf-8')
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


def _borrowing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root, env = _donor(tmp_path)
    here = tmp_path / 'wt'
    (here / 'src').mkdir(parents=True)
    monkeypatch.setattr(venvfollow, 'env_key', lambda _checkout: KEY)
    monkeypatch.setattr(venvshare, 'donor', lambda *_a, **_k: (root, env))
    monkeypatch.setattr(_dep_bootstrap, 'after_sync', lambda *_a, **_k: 0)
    return here


def test_a_native_repo_borrows_and_builds_only_its_natives_into_the_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D142: the dependency layer is shared; only this worktree's native module is built, into its own overlay."""
    here = _borrowing(tmp_path, monkeypatch)
    built: list[Path] = []
    code = _dep_bootstrap.borrow(
        here, run=lambda *_a, **_k: SimpleNamespace(returncode=0), census=list,
        natives=lambda prefix: built.append(prefix) or 0,
    )  # fmt: skip
    assert code == 0
    published = venvpointer.named(here)
    assert published is not None
    assert built == [published]
    assert (published / venvpointer.BORROWED).is_file()


def test_a_failed_native_build_drops_the_overlay_and_builds_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = _borrowing(tmp_path, monkeypatch)
    code = _dep_bootstrap.borrow(
        here, run=lambda *_a, **_k: SimpleNamespace(returncode=0), census=list, natives=lambda _prefix: 1
    )
    assert code is None
    assert venvpointer.named(here) is None


def test_a_lane_that_builds_no_native_fetches_it_into_the_overlay_or_hears_that_none_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """2027-01-02: a source-only lane borrowed an environment, and heard neither a wheel nor that there is none."""
    monkeypatch.setattr(nativeprebuilt, 'enabled', lambda _root: False)
    monkeypatch.setattr(_dep_bootstrap.nativelane, 'asks_native', lambda *_a: False)

    def chosen(*names: str) -> Callable[[Path], int] | None:
        return _dep_bootstrap.overlay_natives(tmp_path, dict.fromkeys(names, 'id1'), build, print, {})

    def build(_prefix: Path) -> int:
        pytest.fail('a lane that builds no native built one')

    assert chosen('nat') is None, 'PLANTED CONTROL: the switch is off'
    monkeypatch.setattr(nativeprebuilt, 'enabled', lambda _root: True)
    fetch = chosen('nat')
    assert fetch is not None
    assert chosen() is None
    monkeypatch.setattr(nativeprebuilt, 'resolved', lambda *_a: None)
    assert fetch(tmp_path / 'env') == 0, 'the Python overlay stands without it'
    said = capsys.readouterr()
    assert 'NATIVE-PREBUILT-ABSENT' in said.out + said.err
    wheel, steps = tmp_path / 'nat.whl', []
    monkeypatch.setattr(nativeprebuilt, 'resolved', lambda *_a: {'nat': wheel})
    monkeypatch.setattr(_dep_bootstrap.buildidentity, 'stamped', lambda _then, *_a: lambda: steps.append('stamp') or 0)
    monkeypatch.setattr(nativeprebuilt, 'installing', lambda then, **kw: lambda: steps.append(kw['wheels']) or then())
    assert fetch(tmp_path / 'env') == 0
    assert steps == [{'nat': wheel}, 'stamp']
    monkeypatch.setattr(_dep_bootstrap.nativelane, 'asks_native', lambda *_a: True)
    assert chosen('nat') is build, 'PLANTED CONTROL: a lane that builds its native builds it'


def test_the_native_build_installs_only_the_natives_editable_from_this_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dev_lab.dev import buildidentity, dep  # noqa: PLC0415

    monkeypatch.setattr(buildidentity, 'sources', lambda _root: {'nat': (tmp_path / 'rust' / 'nat', 'id1')})
    seen: dict[str, object] = {}

    def change(argv: list[str], **kw: object) -> SimpleNamespace:
        seen.update(argv=argv, prefix=kw['prefix'])
        return SimpleNamespace(returncode=0, render=lambda: 'ok')

    monkeypatch.setattr(dep, '_change', change)
    build = dep._native_build(tmp_path, {'nat': 'id1'}, environment={}, run=lambda *_a, **_k: None, census=list)
    assert build(tmp_path / 'overlay') == 0
    argv = seen['argv']
    assert isinstance(argv, list)
    assert argv[1:3] == ['pip', 'install']
    assert '--no-deps' in argv
    assert argv[-2:] == ['-e', str(tmp_path / 'rust' / 'nat')]
    assert seen['prefix'] == str(tmp_path / 'overlay')


def _pin_kit(env: Path, commit: str) -> None:
    """*env* holds ``dev-lab`` installed from git at *commit* (PEP 610)."""
    site = venvshare.site_packages(env)
    assert site is not None
    info = site / 'dev_lab-1.0.dist-info'
    info.mkdir()
    (info / 'METADATA').write_text('Metadata-Version: 2.1\nName: dev-lab\nVersion: 1.0\n', encoding='utf-8')
    url = json.dumps({'url': 'https://x/dev-lab', 'vcs_info': {'vcs': 'git', 'commit_id': commit}})
    (info / 'direct_url.json').write_text(url, encoding='utf-8')


def _lock(root: Path, commit: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'uv.lock').write_text(
        f'[[package]]\nname = "dev-lab"\nversion = "1.0"\nsource = {{ git = "https://x/dev-lab?rev=main#{commit}" }}\n',
        encoding='utf-8',
    )


def test_a_donor_stamped_at_the_key_but_holding_an_old_pin_is_passed_over(tmp_path: Path) -> None:
    """Consumer v1 2026-12-11: an env stamped at the relocked key still held the old dev-lab; overlays imported it."""
    root, env = _donor(tmp_path)
    _pin_kit(env, 'a' * 40)
    here = tmp_path / 'wt'
    _lock(here, 'b' * 40)
    assert 'dev-lab installed aaaaaaaaaaaa, lock pins bbbbbbbbbbbb' in venvshare.unpinned(env, here / 'uv.lock')
    assert venvshare.donor(here, KEY, stamp=venvfollow.ENV_STAMP, checkouts=(root,)) is None
    _lock(here, 'a' * 40)
    assert venvshare.donor(here, KEY, stamp=venvfollow.ENV_STAMP, checkouts=(root,)) == (root, env)


def test_an_env_holding_other_pins_than_its_lock_is_never_stamped(tmp_path: Path) -> None:
    root, env = _donor(tmp_path)
    (env / venvfollow.ENV_STAMP).unlink()
    _pin_kit(env, 'a' * 40)
    _lock(root, 'b' * 40)
    said = venvfollow.stamp(root, KEY)
    assert 'REFUSED to stamp' in said
    assert f'dep --sync --root {root.as_posix()}' in said
    assert not (env / venvfollow.ENV_STAMP).exists()
    _lock(root, 'a' * 40)
    assert venvfollow.stamp(root, KEY) == ''
    assert (env / venvfollow.ENV_STAMP).read_text(encoding='utf-8') == KEY


def test_an_overlay_is_judged_by_the_pins_of_the_env_it_borrows(tmp_path: Path) -> None:
    root, env = _donor(tmp_path)
    _pin_kit(env, 'a' * 40)
    here = tmp_path / 'wt'
    (here / 'src').mkdir(parents=True)
    _lock(here, 'b' * 40)
    prefix = here / venvpointer.HOME / 'abc-2'
    venvshare.lay_overlay(here, prefix, root, env)
    assert 'dev-lab installed aaaaaaaaaaaa' in venvshare.unpinned(prefix, here / 'uv.lock')


def test_verify_under_an_overlay_whose_lender_is_gone_meets_the_named_wall_not_a_traceback(tmp_path: Path) -> None:
    """Live 2026-12-17: verify under such an overlay crashed on ``ModuleNotFoundError: lab_commons``, no door."""
    tree = tmp_path / 'borrower'
    overlay = tree / venvpointer.HOME / 'k-2'
    venv.EnvBuilder(with_pip=False).create(overlay)
    site = venvshare.site_packages(overlay)
    assert site is not None
    (site / '_editable_impl_dev_lab.pth').write_text(f'{Path(venvshare.__file__).parents[2]}\n', encoding='utf-8')
    lent = tmp_path / 'lender' / venvpointer.HOME / 'k-1'
    (overlay / venvpointer.BORROWED).write_text(str(lent), encoding='utf-8')
    python = overlay.joinpath(*VENV_LAYOUTS[os.name][1:])
    env = {k: v for k, v in os.environ.items() if k not in {'PYTHONPATH', 'VIRTUAL_ENV', 'PYTHONHOME'}}
    ran = subprocess.run(
        [str(python), '-m', 'dev_lab.dev.verify', '--', 'tests'],
        cwd=tree,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=120,
    )
    assert ran.returncode == 2, ran.stderr
    assert 'Traceback' not in ran.stderr, ran.stderr
    assert f'borrowing {lent}, which is gone' in ran.stderr, ran.stderr
    assert f'-m dev_lab.dev.dep --bootstrap {tree}' in ran.stderr, ran.stderr


def _project(here: Path, *, scripts: bool) -> None:
    table = '[project.scripts]\nproj = "proj:main"\n' if scripts else ''
    (here / 'pyproject.toml').write_text(f'[project]\nname = "proj"\nversion = "0"\n{table}', encoding='utf-8')


def _recorded() -> tuple[list[list[str]], Callable[..., SimpleNamespace]]:
    calls: list[list[str]] = []

    def run(argv: list[str], **_kw: object) -> SimpleNamespace:
        calls.append(list(argv))
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    return calls, run


def _installs(calls: list[list[str]]) -> list[list[str]]:
    return [argv for argv in calls if argv[1:3] == ['pip', 'install']]


def test_a_borrowed_overlay_installs_the_projects_own_entry_points(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh worktree's ``.venv`` had python.exe but not ``<project>.exe`` until a second ``dep --sync``."""
    here = _borrowing(tmp_path, monkeypatch)
    _project(here, scripts=True)
    calls, run = _recorded()
    assert _dep_bootstrap.borrow(here, run=run, census=list) == 0
    published = venvpointer.named(here)
    assert published is not None
    python = str(published.joinpath(*VENV_LAYOUTS[os.name][1:]))
    [install] = _installs(calls)
    assert install[3:] == ['--python', python, '--no-deps', '--reinstall', '-e', str(here)]


def test_planted_a_project_without_entry_points_installs_nothing_over_the_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = _borrowing(tmp_path, monkeypatch)
    _project(here, scripts=False)
    calls, run = _recorded()
    assert _dep_bootstrap.borrow(here, run=run, census=list) == 0
    assert not _installs(calls)


def test_a_failed_entry_point_install_drops_the_overlay_and_builds_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    here = _borrowing(tmp_path, monkeypatch)
    _project(here, scripts=True)
    failed = SimpleNamespace(returncode=2, stdout='error: Failed to build `proj @ editable`', stderr='')  # no retry
    assert _dep_bootstrap.borrow(here, run=lambda *_a, **_k: failed, census=list) is None
    assert venvpointer.named(here) is None
    assert 'entry points' in capsys.readouterr().out
