"""A forge:request body is parsed as the serve host parses it BEFORE it is posted (consumer #1938)."""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev import _forgecli_args, forgeissuepr, forgepublish
from dev_lab.dev.forge import forge_transport
from dev_lab.dev.forgerequest import UndeclaredRequest

SHA = '0123456789abcdef0123456789abcdef01234567'
#: What PowerShell posted (consumer #1938): its argv dropped the TOML quotes, so the serve host read no producer.
STRIPPED = f'producer = femm_goldens\nsha = {SHA}\n'
QUOTED = f'producer = "femm_goldens"\nsha = "{SHA}"\n'
UNDECLARED = '0123456789ab declares no [tool.dev_lab.requests.femm_goldens]'


def _create(body: str) -> list[str]:
    return ['issue', 'create', '--title', 'request', '--kind', 'need', '--label', 'forge:request', '--body', body]


def test_a_request_body_that_lost_its_quotes_is_refused_before_the_post(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    forge = StateForge()
    monkeypatch.setattr(forgeissuepr, 'client_for', lambda *_a, **_k: forge)
    assert forgeissuepr.issue_and_pr(_create(STRIPPED), cwd=tmp_path, env={}) == 1
    said = capsys.readouterr().err
    assert 'REQUEST-BODY-PARSES' in said
    assert '--body-file' in said
    assert not forge.issues_by_number, 'an unparsable request was posted'


def test_a_body_naming_an_undeclared_producer_is_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    def undeclared(*_a: object) -> None:
        raise UndeclaredRequest(UNDECLARED)

    monkeypatch.setattr(forgepublish, 'declared_request', undeclared)
    said = forgepublish.body_refusal(Path(), QUOTED, ['forge:request'])
    assert said is not None
    assert UNDECLARED in said


def test_a_body_the_host_reads_and_any_other_issue_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgepublish, 'declared_request', lambda *_a: None)
    assert forgepublish.body_refusal(Path(), QUOTED, ['forge:request']) is None
    assert forgepublish.body_refusal(Path(), 'free text', ['toolchain']) is None


def test_an_unreadable_paths_list_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgepublish, 'declared_request', lambda *_a: None)
    said = forgepublish.body_refusal(Path(), f'{QUOTED}paths = [tests/test_a.py]\n', ['forge:request'])
    assert said is not None
    assert 'paths' in said


def test_the_check_runs_in_the_published_text_refusal(tmp_path: Path) -> None:
    parser = _forgecli_args.parser()
    args = parser.parse_args(_create(STRIPPED))
    said = _forgecli_args.refused(parser, args, tmp_path, {}, forge_transport)  # refused before any call
    assert said is not None
    assert 'REQUEST-BODY-PARSES' in said
