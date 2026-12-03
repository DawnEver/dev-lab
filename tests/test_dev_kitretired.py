"""The kit removes the hook files its earlier layouts wrote, and only those (consumer v1 #1829)."""

from __future__ import annotations

from pathlib import Path

from dev_lab.dev import kitretired
from dev_lab.dev.agent_wiring import KIT_INSTALLED
from dev_lab.dev.checkout import git_out
from dev_lab.dev.codeplace import admits
from dev_lab.dev.layout import RETIRED_CAUSE, scan_refusal


def _repo(tmp_path: Path) -> Path:
    git_out(tmp_path, 'init', '-q')
    hooks = tmp_path / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    for rel in (*kitretired.RETIRED, '.claude/hooks/mine.js'):
        (tmp_path / rel).write_text('//\n', encoding='utf-8')
    return tmp_path


def test_the_follow_deletes_the_retired_kit_files_and_never_an_unknown_one(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    said = kitretired.retire(root)
    assert all(rel in said for rel in kitretired.RETIRED), said
    assert kitretired.leftovers(root) == ()
    assert (root / '.claude/hooks/mine.js').is_file(), 'PLANTED CONTROL: a file no kit layout wrote is never touched'
    assert kitretired.retire(root) == '', 'nothing left: nothing said'


def test_a_tracked_retired_file_is_kept_for_a_commit(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    git_out(root, 'add', '-f', '.claude/hooks/py.js')
    said = kitretired.retire(root)
    assert (root / '.claude/hooks/py.js').is_file()
    assert 'tracked, kept for a commit to remove: .claude/hooks/py.js' in said
    assert not (root / '.claude/hooks/deny-commands.js').exists()


def test_declared_layout_names_the_follow_as_the_door(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    homes = ''.join(f"'{home}' = []\n" for home in ('docs-src', 'output', 'scratch', 'src', 'tests'))
    (root / 'layout.toml').write_text(
        "[layout]\n'.' = ['.toml']\n'.claude' = []\n'.claude/hooks' = ['.js']\n" + homes, encoding='utf-8'
    )
    refusal = scan_refusal(root) or ''
    assert RETIRED_CAUSE in refusal, refusal
    assert kitretired.door(root) in refusal
    assert 'mine.js' not in refusal, 'PLANTED CONTROL: a declared format is still admitted'


def test_a_kit_installed_file_is_admitted_by_the_placement_and_a_retired_one_is_not() -> None:
    assert all(admits(rel, ('src/',)) for rel in KIT_INSTALLED)
    assert not any(admits(rel, ('src/',)) for rel in kitretired.RETIRED)
