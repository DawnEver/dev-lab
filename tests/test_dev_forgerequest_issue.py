"""A request is no issue (user ruling D525): an issue labeled the request label is refused before the post."""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev import _forgecli_args, forgeissuepr, forgepublish, forgerequest, roles
from dev_lab.dev.forge import forge_transport

SHA = '0123456789abcdef0123456789abcdef01234567'
BODY = f'producer = "femm_goldens"\nsha = "{SHA}"\n'


def _create(label: str) -> list[str]:
    return ['issue', 'create', '--title', 'request', '--kind', 'need', '--label', label, '--body', BODY]


def test_a_request_issue_is_refused_before_the_post_naming_the_status_door(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    forge = StateForge()
    monkeypatch.setattr(forgeissuepr, 'client_for', lambda *_a, **_k: forge)
    assert forgeissuepr.issue_and_pr(_create('forge:request'), cwd=tmp_path, env={}) == 1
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


def _tests_role(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    kinds = dict.fromkeys(roles.ROLES, roles.CI) | {roles.TESTS: kind}
    monkeypatch.setattr(roles, 'roles_at', lambda _root: roles.Roles.of_kinds(**kinds))


def test_a_ci_tested_repo_offers_push_never_a_request(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """User ruling 2026-12-05: a repo whose CI is Actions is verified by Actions, never by a host request."""
    _tests_role(monkeypatch, roles.CI)
    offer = forgerequest.offer_line(tmp_path, 'b' * 40, ('tests/test_a.py',))
    assert 'push; the CI produces the verdict' in offer
    assert 'forge request' not in offer


def test_planted_an_hpc_tested_repo_still_offers_the_request(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    monkeypatch.setattr(forgerequest, 'status_paths', lambda _root: ())
    _tests_role(monkeypatch, roles.HPC)
    assert 'forge request tests' in forgerequest.offer_line(tmp_path, 'b' * 40, ('tests/test_a.py',))


def test_a_tests_request_on_a_ci_tested_repo_is_refused_and_posts_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    forge = StateForge()
    _tests_role(monkeypatch, roles.CI)
    with pytest.raises(forgepublish.RequestRefused, match='push; the CI produces the verdict'):
        forgepublish.publish(tmp_path, forge, forgerequest.TESTS, SHA)
    assert not forge.issues_by_number, 'a request issue was posted'


def test_a_request_never_creates_an_issue(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """D525 and the 2026-12-05 ruling: publish posts ONE status; no forge issue is ever opened for it."""
    posted: list[str] = []
    for name in ('declared_request', 'unserved', 'unreproducible'):
        monkeypatch.setattr(forgepublish, name, lambda *_a, **_k: None)
    monkeypatch.setattr(forgepublish, 'ci_tests_door', lambda _root: '')
    monkeypatch.setattr(forgepublish, 'served_number', lambda *_a: 3)
    monkeypatch.setattr(forgepublish, 'status_post', lambda _c, _sha, *, context, **_k: posted.append(context))

    class NoIssues:
        def whoami(self) -> str:
            return 'bob'

        def issue_create(self, *_a: object) -> None:
            msg = 'a request opened an issue'
            raise AssertionError(msg)

    forgepublish.publish(tmp_path, NoIssues(), forgerequest.TESTS, SHA)  # type: ignore[arg-type]
    assert posted == ['request/tests']
