"""A landing loses no test to an undeclared merge (:mod:`dev_lab.dev.mergeloss`), Python and Rust alike."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _branch_repos import commit
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev import forgelanding, mergeaudit
from dev_lab.dev.forgelanding import breakglass_landing  # the real door: conftest stubs the module attribute
from dev_lab.dev.mergeaudit import LOST, Deviation
from dev_lab.dev.mergeloss import said, undeclared_losses
from dev_lab.dev.testsource import read_tests

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

ROOTS = ('tests',)
KEPT = '#[test]\nfn kept() {}\n'
DROPPED = '\n/// Doc.\n#[test]\n#[ignore = "slow"]\n// why\nasync fn dropped() {}\n'
CODE = 'rust/m/src/flow.rs'


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """The trunk gains ``dropped``; the lane's sync merge then takes its own side of the file."""
    run_git(tmp_path, 'init', '-q', '-b', 'main')
    run_git(tmp_path, 'config', 'user.email', 't@t')
    run_git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'tests').mkdir()
    (tmp_path / CODE).parent.mkdir(parents=True)
    commit(tmp_path, 'tests/test_a.py', 'def test_a():\n    assert True\n')
    commit(tmp_path, CODE, KEPT)
    run_git(tmp_path, 'checkout', '-q', '-b', 'lane')
    commit(tmp_path, 'lane.txt', 'lane\n')
    run_git(tmp_path, 'checkout', '-q', 'main')
    commit(tmp_path, CODE, KEPT + DROPPED)
    run_git(tmp_path, 'checkout', '-q', 'lane')
    return tmp_path


def _sync(repo: Path, message: str, *, keep: bool = False) -> str:
    run_git(repo, 'merge', '-q', '--no-commit', '--no-ff', 'main')
    if not keep:
        (repo / CODE).write_text(KEPT, encoding='utf-8')
    run_git(repo, 'add', '-A')
    run_git(repo, 'commit', '-q', '-m', message)
    return git_out(repo, 'rev-parse', 'HEAD')


def _lost(repo: Path) -> list[tuple[str, str]]:
    found = undeclared_losses(repo, 'main', 'lane', 'lane', roots=ROOTS)
    return [(one.test, one.merge) for one in found]


def test_a_rust_test_a_merge_dropped_is_lost_at_commit_and_named_at_landing(repo: Path) -> None:
    """Measured 2026-12-22: reviewed Rust tests vanished in a sync merge and every audit read Python alone.

    A later clean merge does not hide it: that one's own parent already lacks the test.
    """
    merge = _sync(repo, 'sync')
    assert mergeaudit.audit(repo, merge, roots=ROOTS) == (Deviation(LOST, 'dropped'),)
    run_git(repo, 'checkout', '-q', 'main')
    commit(repo, 'more.txt', 'x\n')
    run_git(repo, 'checkout', '-q', 'lane')
    later = _sync(repo, 'sync again', keep=True)
    assert mergeaudit.audit(repo, later, roots=ROOTS) == ()
    assert _lost(repo) == [('dropped', merge)]


def test_a_clean_sync_loses_nothing(repo: Path) -> None:
    """PLANTED CONTROL."""
    merge = _sync(repo, 'sync', keep=True)
    assert mergeaudit.audit(repo, merge, roots=ROOTS) == ()
    assert _lost(repo) == []


def test_an_ordinary_commit_that_removes_a_test_is_its_own_decision(repo: Path) -> None:
    _sync(repo, 'sync', keep=True)
    commit(repo, CODE, KEPT)
    assert _lost(repo) == []


@pytest.mark.parametrize(('reason', 'held'), [(' -- replaced by kept', 0), ('', 1)])
def test_the_loss_is_named_by_the_merge_or_by_a_later_commit_with_a_reason(repo: Path, reason: str, held: int) -> None:
    _sync(repo, 'sync')
    run_git(repo, 'commit', '-q', '--allow-empty', '-m', f'docs: name it\n\nMerge-Audit: LOST dropped{reason}')
    assert len(_lost(repo)) == held


def test_a_restored_test_holds_nothing(repo: Path) -> None:
    _sync(repo, 'sync')
    commit(repo, CODE, KEPT + DROPPED)
    assert _lost(repo) == []


def test_a_repository_that_cannot_be_read_is_said_never_raised(tmp_path: Path) -> None:
    """A landing door reads these lines: an audit that raised would end its whole pass."""
    (line,) = said(tmp_path, 'refs/remotes/origin/main', 'b' * 40)
    assert 'cannot be audited' in line


@pytest.mark.parametrize(
    ('repair', 'held'), [('', 1), ('docs: name it\n\nMerge-Audit: LOST dropped -- kept covers it', 0)]
)
def test_break_glass_holds_a_lost_test_until_a_commit_names_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch, repair: str, held: int
) -> None:
    """User ruling D269. PLANTED CONTROL: the named loss lands."""
    _sync(repo, 'sync')
    if repair:
        run_git(repo, 'commit', '-q', '--allow-empty', '-m', repair)
    run_git(repo, 'update-ref', 'refs/remotes/origin/integrate/main', 'main')
    assert len(_break_glass(repo, monkeypatch, git_out(repo, 'rev-parse', 'lane'))) == held


def test_an_audit_break_glass_cannot_read_is_said_and_lands(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _break_glass(repo, monkeypatch, 'b' * 40) == []
    assert 'cannot be audited' in capsys.readouterr().err


def _break_glass(repo: Path, monkeypatch: pytest.MonkeyPatch, head: str) -> Sequence[str]:
    """The rules break-glass refuses *head* by when nothing but the audit has anything to say."""
    (repo / 'pyproject.toml').write_text(
        "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\ntest_roots = ['tests']\n", encoding='utf-8'
    )
    monkeypatch.setattr(forgelanding, 'landing_walls', lambda *_a, **_k: [])
    forge = StateForge()
    pull = forge.pr_view(forge.add_pull('pr/t/integration', 'integrate/main', sha=head))
    walls = breakglass_landing(repo, forge, pull)
    assert all('LOST dropped' in wall.cause for wall in walls), 'the refusal says what to write'
    return [wall.rule for wall in walls]


def test_every_shape_of_a_rust_test_is_read_and_a_helper_is_not() -> None:
    source = (
        b'#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn plain() {}\n\n'
        b'    #[tokio::test(flavor = "x")]\n    async fn waits() {}\n\n'
        b'    #[test]\n    #[should_panic(expected = "a {b}")]\n    pub(crate) fn panics() {}\n\n'
        b'    fn helper() {}\n}\n'
    )
    assert read_tests({'c/src/a.rs': source}) == dict.fromkeys(('plain', 'waits', 'panics'), 'present')
