"""A request is no issue (user ruling D525): an issue labeled the request label is refused before the post."""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev import _forgecli_args, forgecli, forgepublish
from dev_lab.dev.forge import forge_transport

SHA = '0123456789abcdef0123456789abcdef01234567'
BODY = f'producer = "femm_goldens"\nsha = "{SHA}"\n'


def _create(label: str) -> list[str]:
    return ['issue', 'create', '--title', 'request', '--kind', 'need', '--label', label, '--body', BODY]


def test_a_request_issue_is_refused_before_the_post_naming_the_status_door(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    forge = StateForge()
    monkeypatch.setattr(forgecli, 'client_for', lambda *_a, **_k: forge)
    assert forgecli.issue_and_pr(_create('forge:request'), cwd=tmp_path, env={}) == 1
    said = capsys.readouterr().err
    assert 'REQUEST-IS-A-STATUS' in said
    assert 'forge try <paths>' in said
    assert not forge.issues_by_number, 'a request issue was posted'


def test_any_other_issue_passes() -> None:
    """PLANTED CONTROL: an issue without the request label is never refused by this rule."""
    assert forgepublish.issue_refusal(Path(), ['toolchain']) is None
    assert forgepublish.issue_refusal(Path(), ['forge:request']) is not None


def test_the_check_runs_in_the_published_text_refusal(tmp_path: Path) -> None:
    parser = _forgecli_args.parser()
    args = parser.parse_args(_create('forge:request'))
    said = _forgecli_args.refused(parser, args, tmp_path, {}, forge_transport)  # refused before any call
    assert said is not None
    assert 'REQUEST-IS-A-STATUS' in said
