"""``forge issue create --help`` prints at once, makes no forge call, and names every kind with its meaning."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import forgecli
from dev_lab.dev.issuekind import KIND_MEANINGS

if TYPE_CHECKING:
    from pathlib import Path


def test_issue_create_help_names_each_kind_and_makes_no_forge_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_forge(*_args: object, **_kwargs: object) -> object:
        msg = '--help made a forge call'
        raise AssertionError(msg)

    monkeypatch.setattr(forgecli, 'client_for', no_forge)
    with pytest.raises(SystemExit) as done:
        forgecli.issue_and_pr(['issue', 'create', '--help'], cwd=tmp_path, transport=no_forge)
    assert done.value.code == 0
    said = ' '.join(capsys.readouterr().out.split())
    for kind, meaning in KIND_MEANINGS.items():
        assert f'{kind}: {" ".join(meaning.split())}' in said
