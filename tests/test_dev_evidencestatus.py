"""The evidence record's producer, ``verify --post``: ``evidence/verify`` on the head a clean run measured (D320).

Driven on a real git repository with a fake forge (:class:`StateForge`): nothing is posted anywhere real. The
closing tests meet the ready gate EVIDENCE-AT-HEAD: it is green only once a produced ``evidence/verify`` success
stands on the head; a run on no commit (planted dirt) and a status on a foreign sha are both refused.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge
from _ops_fixtures import git
from lab_commons.outcomes import Conclusion

from dev_lab.dev.evidencestatus import VERIFY_CONTEXT, post_verify
from dev_lab.dev.forgedraft import mark_ready
from dev_lab.dev.forgegates import EVIDENCE, ready_walls
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.logref import LogRef
from dev_lab.dev.verdict import Proof, Result, Selector, Verdict

_SELECTOR = Selector(spec='verify', node_ids=('t::a', 't::b'))


def _repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'config', 'user.email', 'a@b.c')
    git(root, 'config', 'user.name', 'a')
    (root / 'pyproject.toml').write_text('[tool.dev_lab.ready]\nevidence_at_head = true\n', encoding='utf-8')
    git(root, 'add', '.')
    git(root, 'commit', '-q', '--no-verify', '-m', 'init')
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


def _pull(forge: StateForge, sha: str) -> int:
    return forge.add_pull('pr/v1/x', 'integrate/main', title='WIP: x', body='Refs #442', sha=sha)


def test_the_gate_is_green_only_once_a_produced_evidence_status_stands_on_the_head(tmp_path: Path) -> None:
    """The producer and the gate meet: ``verify --post`` on the head makes EVIDENCE-AT-HEAD pass."""
    root, sha = _repo(tmp_path)
    forge = StateForge()
    number = _pull(forge, sha)
    assert [wall.rule for wall in ready_walls(root, forge, forge.pr_view(number))] == [EVIDENCE]
    post_verify(root, _verdict(tmp_path, Conclusion.PASS), sha, client=forge)
    assert ready_walls(root, forge, forge.pr_view(number)) == []
    assert not mark_ready(forge, number, root=root, judge=lambda *_: (), gates=ready_walls).draft


@pytest.mark.parametrize('planted', ['missing', 'foreign', 'red'])
def test_a_missing_foreign_sha_or_red_evidence_is_refused(tmp_path: Path, planted: str) -> None:
    """PLANTED CONTROLS: no post, a post on another commit, a failing post: the head carries no evidence."""
    root, head = _repo(tmp_path)
    git(root, 'commit', '-q', '--no-verify', '--allow-empty', '-m', 'next')
    newer = git(root, 'rev-parse', 'HEAD')
    forge = StateForge()
    number = _pull(forge, newer)
    if planted == 'foreign':
        post_verify(root, _verdict(tmp_path, Conclusion.PASS), head, client=forge)
    if planted == 'red':
        post_verify(root, _verdict(tmp_path, Conclusion.FAIL), newer, client=forge)
    (wall,) = ready_walls(root, forge, forge.pr_view(number))
    assert wall.rule == EVIDENCE
    assert newer[:12] in wall.cause
