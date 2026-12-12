"""D178 (A): a pull request runs Linux alone unless it touches a DECLARED platform-sensitive path."""

from __future__ import annotations

from pathlib import Path

import lab_commons.launch as _door
import pytest

from dev_lab.dev import ostiers


def test_a_family_sensitive_path_widens_a_pull_request_to_every_os_and_any_other_keeps_linux() -> None:
    globs = ostiers.platform_paths('')
    assert ostiers.touches_platform(['src/dev_lab/dev/heavybox.py'], globs)
    assert ostiers.touches_platform(['.claude/settings.json'], globs)
    assert ostiers.touches_platform(['.github/workflows/ci.yml'], globs)
    assert ostiers.touches_platform(['src/dev_lab/dev/ci_base.toml'], globs)
    assert ostiers.touches_platform(['src/dev_lab/dev/hpcaccount/deploy.py'], globs)
    assert not ostiers.touches_platform(['docs-src/dev/integration.md', 'src/dev_lab/dev/issuekind.py'], globs), (
        'PLANTED CONTROL: a path no glob names keeps the pull request on linux'
    )
    assert ostiers.pull_request_systems(platform=False) == ('linux',)
    assert ostiers.pull_request_systems(platform=True) == ('linux', 'macos', 'windows')


def test_unknown_changes_are_platform_sensitive_never_a_silent_linux_only() -> None:
    assert ostiers.touches_platform(None, ostiers.platform_paths(''))


def test_a_repo_replaces_the_family_paths_and_a_malformed_table_is_refused_naming_its_key() -> None:
    own = '[tool.dev_lab.parts]\nplatform_paths = ["native/*"]\n'
    assert ostiers.platform_paths(own) == ('native/*',)
    assert not ostiers.touches_platform(['.github/workflows/ci.yml'], ostiers.platform_paths(own))
    with pytest.raises(ValueError, match=r'\[tool.dev_lab.parts\] platform_paths'):
        ostiers.platform_paths('[tool.dev_lab.parts]\nplatform_paths = "native/*"\n')


def test_shard_counts_default_per_os_and_a_repo_overrides_one() -> None:
    assert ostiers.shard_counts('') == {'linux': 1, 'macos': 4, 'windows': 4}
    own = '[tool.dev_lab.parts]\nshards = { windows = 2 }\n'
    assert ostiers.shard_counts(own) == {'linux': 1, 'macos': 4, 'windows': 2}
    with pytest.raises(ValueError, match=r'\[tool.dev_lab.parts\] shards'):
        ostiers.shard_counts('[tool.dev_lab.parts]\nshards = { solaris = 2 }\n')
    with pytest.raises(ValueError, match=r'\[tool.dev_lab.parts\] shards'):
        ostiers.shard_counts('[tool.dev_lab.parts]\nshards = { windows = 0 }\n')


def _git(root: Path, *args: str) -> None:
    _door.run(['git', '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8')


def test_changed_paths_are_read_from_the_merge_base_and_an_unknown_base_is_none(tmp_path: Path) -> None:
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@example.invalid')
    _git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'a.txt').write_text('a', encoding='utf-8')
    _git(tmp_path, 'add', 'a.txt')
    _git(tmp_path, 'commit', '-q', '-m', 'a')
    _git(tmp_path, 'tag', 'base')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'heavybox.py').write_text('x', encoding='utf-8')
    _git(tmp_path, 'add', 'src/heavybox.py')
    _git(tmp_path, 'commit', '-q', '-m', 'b')
    assert ostiers.changed_paths(tmp_path, 'base') == ('src/heavybox.py',)
    assert ostiers.changed_paths(tmp_path, 'no-such-ref') is None
    assert ostiers.changed_paths(tmp_path, '') is None
