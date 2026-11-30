"""The evidence record's producers: ``verify --post`` and ``forge evidence cargo``, each a status on the head.

Driven on a real git repository with a fake forge (:class:`StateForge`): nothing is posted anywhere real. The
planted controls are a dirty tree (no commit, nothing posted) and a failing cargo command (a red status), and the
closing test is the one the ready gate EVIDENCE-AT-HEAD reads: a posted ``evidence/verify`` success passes it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge
from _ops_fixtures import git
from lab_commons.outcomes import Conclusion

from dev_lab.dev import evidencestatus, heavybox
from dev_lab.dev.evidencestatus import CARGO_CONTEXT, VERIFY_CONTEXT, post_cargo, post_verify
from dev_lab.dev.forgedraft import mark_ready
from dev_lab.dev.forgegates import ready_walls
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.logref import LogRef
from dev_lab.dev.verdict import Proof, Result, Selector, Verdict

_SELECTOR = Selector(spec='verify', node_ids=('t::a', 't::b'))


def _repo(tmp_path: Path, *, cargo: bool = False) -> tuple[Path, str]:
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'config', 'user.email', 'a@b.c')
    git(root, 'config', 'user.name', 'a')
    (root / ('Cargo.toml' if cargo else 'README')).write_text('[workspace]\nmembers = []\n', encoding='utf-8')
    git(root, 'add', '.')
    git(root, 'commit', '-q', '-m', 'init')
    return root, git(root, 'rev-parse', 'HEAD')


def _verdict(tmp_path: Path, outcome: Conclusion) -> Verdict:
    log = tmp_path / 'verify.log'
    log.write_text('ran\n', encoding='utf-8')
    failures = ['t::b'] if outcome is Conclusion.FAIL else []
    result = Result.settled(proof=Proof.of(_SELECTOR, _SELECTOR.node_ids), failures=failures)
    return Verdict(tree='sha256:' + 'b' * 64, env='env:1', selector=_SELECTOR, result=result, log=LogRef.of(log))


@pytest.mark.parametrize(('outcome', 'state'), [(Conclusion.PASS, 'success'), (Conclusion.FAIL, 'failure')])
def test_verify_post_puts_the_verdict_counts_and_log_digest_on_the_commit(
    tmp_path: Path, outcome: Conclusion, state: str
) -> None:
    root, sha = _repo(tmp_path)
    forge, verdict = StateForge(), _verdict(tmp_path, outcome)
    line = post_verify(root, verdict, sha, client=forge)
    (posted,) = status_list(forge, sha)
    assert (posted.context, posted.state) == (VERIFY_CONTEXT, state)
    assert f'2 reported, {len(verdict.result.failures)} failed' in posted.description
    assert verdict.log.digest[:16] in posted.description
    assert VERIFY_CONTEXT in line


def test_verify_post_of_a_run_on_no_commit_posts_nothing_and_says_why(tmp_path: Path) -> None:
    """PLANTED CONTROL: a dirty tree or a moved HEAD (``verdict_commit`` None) is evidence of no commit."""
    root, sha = _repo(tmp_path)
    forge = StateForge()
    line = post_verify(root, _verdict(tmp_path, Conclusion.PASS), None, client=forge)
    assert 'nothing posted' in line
    assert 'commit, then re-run' in line
    assert status_list(forge, sha) == ()


def _undboxed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heavybox, 'boxed', lambda argv, _cmd, **_: (list(argv), None))


def test_forge_evidence_cargo_runs_test_and_clippy_per_workspace_and_posts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, sha = _repo(tmp_path, cargo=True)
    _undboxed(monkeypatch)
    ran: list[list[str]] = []
    forge = StateForge()
    commit, posted = post_cargo(root, forge, launch=lambda argv: ran.append(argv) or 0, cargo='cargo')
    assert commit == sha
    assert [argv[1] for argv in ran] == ['test', 'clippy']
    assert '-D' in ran[1], 'clippy runs with the declared deny'
    assert (posted.context, posted.state, posted.description) == (CARGO_CONTEXT, 'success', '2/2 passed')


def test_a_failing_cargo_command_posts_a_red_naming_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: clippy exits 101; the status is red and names the command."""
    root, _ = _repo(tmp_path, cargo=True)
    _undboxed(monkeypatch)
    _, posted = post_cargo(root, StateForge(), launch=lambda argv: 101 * (argv[1] == 'clippy'), cargo='cargo')
    assert posted.state == 'failure'
    assert 'failed: cargo clippy Cargo.toml' in posted.description


def test_cargo_evidence_without_a_workspace_or_on_a_dirty_tree_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, sha = _repo(tmp_path)
    _undboxed(monkeypatch)
    forge = StateForge()
    with pytest.raises(ValueError, match='tracks no cargo workspace'):
        post_cargo(root, forge, launch=lambda _argv: 0, cargo='cargo')
    (root / 'Cargo.toml').write_text('[workspace]\nmembers = []\n', encoding='utf-8')
    git(root, 'add', 'Cargo.toml')
    git(root, 'commit', '-qm', 'ws')
    (root / 'dirt.txt').write_text('x', encoding='utf-8')
    with pytest.raises(ValueError, match='nothing posted'):
        post_cargo(root, forge, launch=lambda _argv: 0, cargo='cargo')
    assert status_list(forge, sha) == ()


def test_forge_evidence_cargo_without_cargo_on_the_host_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(evidencestatus.shutil, 'which', lambda _name: None)
    assert evidencestatus.main(['cargo'], cwd=tmp_path) == 2
    assert 'no cargo on this host' in capsys.readouterr().err


def test_a_posted_verify_evidence_success_satisfies_the_evidence_at_head_gate(tmp_path: Path) -> None:
    """The producer and the gate meet: ``verify --post`` on the head makes EVIDENCE-AT-HEAD pass."""
    root, sha = _repo(tmp_path)
    (root / 'pyproject.toml').write_text('[tool.dev_lab.ready]\nevidence_at_head = true\n', encoding='utf-8')
    forge = StateForge()
    number = forge.add_pull('pr/v1/x', 'integrate/main', title='WIP: x', body='Refs #442', sha=sha)
    assert [wall.rule for wall in ready_walls(root, forge, forge.pr_view(number))] == ['EVIDENCE-AT-HEAD']
    post_verify(root, _verdict(tmp_path, Conclusion.PASS), sha, client=forge)
    assert ready_walls(root, forge, forge.pr_view(number)) == []
    assert not mark_ready(forge, number, root=root, judge=lambda *_: (), gates=ready_walls).draft
