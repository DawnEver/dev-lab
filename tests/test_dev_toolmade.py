"""A tool's own untracked files keep no worktree (2026-12-31: 10 of 12 landed ones were kept for them)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_lab.dev import vscodesettings
from dev_lab.dev.toolmade import tool_made

SETTINGS = '.vscode/settings.json'


def test_an_installs_metadata_is_no_work(tmp_path: Path) -> None:
    assert tool_made(tmp_path, 'src/some_lab.egg-info/PKG-INFO')
    assert tool_made(tmp_path, '.coverage')
    assert not tool_made(tmp_path, 'src/some_lab/notes.txt'), 'PLANTED CONTROL'
    assert not tool_made(tmp_path, 'notes.egg-info'), "a file so named is somebody's"


@pytest.mark.parametrize(
    ('change', 'made'),
    [({}, True), ({'editor.fontSize': 14}, False), ({'search.followSymlinks': True}, False)],
    ids=['as-rendered', 'a-key-of-a-person', 'a-value-of-a-person'],
)
def test_editor_settings_are_the_kits_only_while_they_hold_nothing_else(
    tmp_path: Path, change: dict[str, object], *, made: bool
) -> None:
    vscodesettings.render(tmp_path)
    path = tmp_path / SETTINGS
    path.write_text(json.dumps(json.loads(path.read_text(encoding='utf-8')) | change), encoding='utf-8')
    assert tool_made(tmp_path, SETTINGS) is made
    path.write_text('{ // mine', encoding='utf-8')
    assert not tool_made(tmp_path, SETTINGS)
