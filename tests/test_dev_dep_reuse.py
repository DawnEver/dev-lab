"""A VENV WHOSE LOCK IS IDENTICAL IS REUSED, NEVER REBUILT (v1 #442 item 4), and only that one.

Both directions on a planted environment: the same lock, extras and native build inputs reuse it; a moved lock,
another extra set, a moved native input or an environment never recorded rebuilds.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import _dep_local, _dep_reuse, buildidentity


@pytest.fixture
def planted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    root, live = tmp_path / 'repo', tmp_path / 'repo' / '.venvs' / 'one'
    live.mkdir(parents=True)
    (root / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    (root / 'uv.lock').write_text('version = 1\n', encoding='utf-8')
    natives = {'native': 'aaaa'}
    monkeypatch.setattr(buildidentity, 'declared', lambda _root: dict(natives))
    monkeypatch.setattr(buildidentity, 'installed', lambda _prefix: {'native': 'aaaa'})
    monkeypatch.setattr(buildidentity, 'stamp', lambda _prefix, _natives: None)
    monkeypatch.setattr(_dep_local, 'overlays_for', lambda _root, _local: ())
    return root, live


def test_an_environment_built_from_the_same_inputs_is_reused(planted: tuple[Path, Path]) -> None:
    root, live = planted
    never_recorded = _dep_reuse.reused(root, live, ('dev',), local=(), rebuild=False)
    assert never_recorded is None  # nothing says what it holds
    _dep_reuse.remember(live, root, ('dev',), {})
    line = _dep_reuse.reused(root, live, ('dev',), local=(), rebuild=False)
    assert line is not None
    assert line.startswith('REUSED')
    assert str(live) in line
    assert _dep_reuse.reused(root, live, ('dev',), local=(), rebuild=True) is None  # a relock or a dry run builds


def test_a_native_whose_inputs_moved_is_rebuilt_not_taken_from_the_wheel_cache(planted: tuple[Path, Path]) -> None:
    _root, live = planted
    assert _dep_reuse.reinstall(live, {'native': 'aaaa'}) == []
    assert _dep_reuse.reinstall(live, {'native': 'bbbb'}) == ['--reinstall-package=native']


def test_a_moved_lock_another_extra_set_or_a_moved_native_rebuilds(
    planted: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, live = planted
    _dep_reuse.remember(live, root, ('dev',), {})
    assert _dep_reuse.reused(root, live, ('dev', 'gpu'), local=(), rebuild=False) is None
    monkeypatch.setattr(buildidentity, 'declared', lambda _root: {'native': 'bbbb'})
    assert _dep_reuse.reused(root, live, ('dev',), local=(), rebuild=False) is None
    monkeypatch.setattr(buildidentity, 'declared', lambda _root: {'native': 'aaaa'})
    assert _dep_reuse.reused(root, live, ('dev',), local=(), rebuild=False) is not None
    (root / 'uv.lock').write_text('version = 2\n', encoding='utf-8')
    assert _dep_reuse.reused(root, live, ('dev',), local=(), rebuild=False) is None


def test_an_overlaid_environment_is_never_reused(planted: tuple[Path, Path]) -> None:
    """Dropping the overlay declaration is the revert: the live overlaid environment must be rebuilt."""
    root, live = planted
    _dep_reuse.remember(live, root, ('dev',), {})
    (live / _dep_local.STAMP_FILE).write_text('{}', encoding='utf-8')
    assert _dep_reuse.reused(root, live, ('dev',), local=(), rebuild=False) is None


def test_a_recorded_build_is_current_for_venvfollow(planted: tuple[Path, Path]) -> None:
    """v1 #1 65743: a branch switch at the same key rebuilt beside a complete env; dep's build stamps the key."""
    from dev_lab.dev.venvfollow import ENV_STAMP, env_key  # noqa: PLC0415 -- this one test's subject

    root, live = planted
    _dep_reuse.remember(live, root, ('dev',), {})
    assert (live / ENV_STAMP).read_text(encoding='utf-8') == env_key(root)


def test_sync_takes_its_checkout_like_bootstrap() -> None:
    """v1 #1 65813: `dep --sync <dir>` was an argparse error naming no door; the directory is its target."""
    from dev_lab.dev import _dep_cli  # noqa: PLC0415 -- this one test's subject

    args = _dep_cli.parser('').parse_args(['--sync', 'some/checkout'])
    assert args.sync == Path('some/checkout')
    assert _dep_cli.parser('').parse_args(['--sync']).sync is True
