"""NO-STACKED-PRS ADVISES, driven on a REAL repository with real ``origin/*`` refs.

A second head of the SAME session hears nothing: ownership is per branch (ONE-BRANCH-ONE-OWNER, user design
2026-11-29), and its planted control is the stacked head below, which is told. A head holding another open
head's unmerged commit is told it is stacked, the same commit once in integration is not a stack.
Nothing here refuses (user ruling 2026-10-25).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest

from dev_lab.dev import pradmit, trialmerge
from dev_lab.dev.forgework import Client, PullRequest
from dev_lab.dev.labsession import TRAILER
from dev_lab.dev.trialmerge import shares_unmerged

_GIT = shutil.which('git') or 'git'
_TIP = 'refs/remotes/origin/integrate/main'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, '-c', 'user.email=t@t', '-c', 'user.name=t', *args],
        cwd=root, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


def _commit(root: Path, subject: str, session: str = '') -> str:
    message = f'{subject}\n\n{TRAILER}: {session}' if session else subject
    _git(root, 'commit', '-q', '--allow-empty', '-m', message)
    return _git(root, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / 'r'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'integrate/main')
    _git(root, 'update-ref', _TIP, _commit(root, 'base'))
    return root


def _head(root: Path, name: str, *subjects: tuple[str, str], start: str = _TIP) -> str:
    """A branch *name* cut from *start* with one commit per ``(subject, session)``, published as origin/*name*."""
    _git(root, 'checkout', '-q', '-B', name, start)
    sha = ''
    for subject, session in subjects:
        sha = _commit(root, subject, session)
    _git(root, 'update-ref', f'refs/remotes/origin/{name}', sha)
    return sha


def _open(number: int, branch: str, sha: str) -> PullRequest:
    return PullRequest(number, branch, 'open', '', f'u/{number}', 'a', branch, 'integrate/main', head_sha=sha)


def test_a_second_head_of_one_session_on_another_branch_hears_nothing(repo: Path) -> None:
    """One session, two branches, two PRs: no advice (the retired one-PR-per-session admission said one here)."""
    first = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    second = _head(repo, 'pr/second', ('feat: b', 'session-one'))
    assert pradmit.advice(repo, head=second, tip=_TIP, others=[_open(7, 'pr/first', first)]) == ()


def test_a_head_of_another_session_hears_nothing(repo: Path) -> None:
    first = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    second = _head(repo, 'pr/second', ('feat: b', 'session-two'), ('feat: c (a human)', ''))
    assert pradmit.advice(repo, head=second, tip=_TIP, others=[_open(7, 'pr/first', first)]) == ()


def test_heads_whose_commits_carry_no_session_are_not_judged(repo: Path) -> None:
    """User ruling 2026-10-21: a commit with no id is not judged; the planted control is the advice above."""
    first = _head(repo, 'pr/first', ('feat: a', ''))
    second = _head(repo, 'pr/second', ('feat: b', ''))
    assert pradmit.advice(repo, head=second, tip=_TIP, others=[_open(7, 'pr/first', first)]) == ()


def test_a_head_stacked_on_another_open_head_is_told_so(repo: Path) -> None:
    first = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    stacked = _head(repo, 'pr/stacked', ('feat: b', 'session-two'), start='pr/first')
    grown = _head(repo, 'pr/first', ('feat: a2', 'session-one'), start=first)  # it moved on after the cut
    (said,) = pradmit.advice(repo, head=stacked, tip=_TIP, others=[_open(7, 'pr/first', grown)])
    assert 'stacked' in said
    assert '#7' in said


def test_the_same_commit_once_in_integration_is_not_a_stack(repo: Path) -> None:
    first = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    _git(repo, 'update-ref', _TIP, first)  # integration took pr/first; its PR is still listed open
    later = _head(repo, 'pr/later', ('feat: b', 'session-two'))
    assert not shares_unmerged(repo, later, first, _TIP)
    assert pradmit.advice(repo, head=later, tip=_TIP, others=[_open(7, 'pr/first', first)]) == ()


def test_a_head_that_moved_past_the_shared_commit_is_still_a_stack(repo: Path) -> None:
    """The other head grew after the cut: the stack is the SHARED commit, not the other head's tip."""
    first = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    stacked = _head(repo, 'pr/stacked', ('feat: b', 'session-two'), start='pr/first')
    grown = _head(repo, 'pr/first', ('feat: a2', 'session-one'), start=first)
    assert shares_unmerged(repo, stacked, grown, _TIP)


def test_the_head_itself_is_never_its_own_other(repo: Path) -> None:
    head = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    assert pradmit.advice(repo, head=head, tip=_TIP, others=[_open(7, 'pr/first', head)]) == ()


def test_create_advice_reads_the_forges_open_prs(repo: Path, monkeypatch) -> None:
    _head(repo, 'pr/first', ('feat: a', 'session-one'))
    _head(repo, 'pr/stacked', ('feat: b', 'session-two'), start='pr/first')
    grown = _head(repo, 'pr/first', ('feat: a2', 'session-one'), start='pr/first')
    listed = [_open(7, 'pr/first', grown)]
    monkeypatch.setattr(pradmit, 'pr_list', lambda _client: listed)
    (said,) = pradmit.create_advice(repo, object(), head='pr/stacked', base='integrate/main')
    assert 'pr/first' in said
    listed[:] = []  # PLANTED CONTROL: with no other open PR the same head hears nothing
    assert pradmit.create_advice(repo, object(), head='pr/stacked', base='integrate/main') == ()


def test_an_open_head_not_fetched_is_named_unjudged_and_never_refuses(repo: Path, monkeypatch) -> None:
    _head(repo, 'pr/second', ('feat: b', 'session-one'))
    monkeypatch.setattr(pradmit, 'pr_list', lambda _client: [_open(7, 'pr/first', 'f' * 40)])
    (said,) = pradmit.create_advice(repo, object(), head='pr/second', base='integrate/main')
    assert 'fetch' in said
    assert '#7' in said


def test_a_head_carrying_another_open_head_whole_is_told_it_lands_it(repo: Path) -> None:
    """A milestone that merges an open PR whole carries it; PLANTED CONTROL: a partial share is a stack."""
    first = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    carrier = _head(repo, 'pr/milestone', ('merge: first', 'session-two'), start='pr/first')
    (said,) = pradmit.advice(repo, head=carrier, tip=_TIP, others=[_open(7, 'pr/first', first)])
    assert 'carries open PR #7' in said
    grown = _head(repo, 'pr/first', ('feat: a2', 'session-one'), start=first)
    (said,) = pradmit.advice(repo, head=carrier, tip=_TIP, others=[_open(7, 'pr/first', grown)])
    assert 'stacked' in said


def test_advice_spawns_a_bounded_number_of_git_processes_however_many_prs_are_open(repo: Path, monkeypatch) -> None:
    """#1196: one git walk per open PR (each seconds on a big Windows repo) ate the 900 s verb deadline.

    The advice reads the unmerged subgraph of every open head in ONE walk, so the spawn count is flat in the
    number of open PRs. PLANTED CONTROL: the stacked head among them is still told.
    """
    first = _head(repo, 'pr/first', ('feat: a', 'session-one'))
    stacked = _head(repo, 'pr/stacked', ('feat: b', 'session-two'), start='pr/first')
    others = [_open(7, 'pr/first', first)]
    others += [_open(n, f'pr/o{n}', _head(repo, f'pr/o{n}', (f'feat: {n}', 's'))) for n in range(8, 28)]
    spawned: list[tuple[str, ...]] = []
    real = trialmerge._git
    monkeypatch.setattr(trialmerge, '_git', lambda root, *args, **kw: spawned.append(args) or real(root, *args, **kw))
    (said,) = pradmit.advice(repo, head=stacked, tip=_TIP, others=others)
    assert '#7' in said
    assert len(spawned) <= 2, spawned


def test_a_trial_merge_past_its_own_bound_is_not_judged_and_the_create_proceeds(repo: Path, monkeypatch) -> None:
    """Consumer #1923: a 14-17 s local walk must not spend the verb's deadline, nor fail the create."""
    first = _head(repo, 'pr/first', ('feat: a', 's'))
    _head(repo, 'pr/stacked', ('feat: b', 's'), start=first)
    monkeypatch.setattr(pradmit, 'pr_list', lambda _client: [_open(7, 'pr/first', first)])
    real = trialmerge._git
    bounds: list[float] = []

    def slow(root: Path, *args: str, stdin: str | None = None, timeout_s: float = 0.0) -> subprocess.CompletedProcess:
        bounds.append(timeout_s)
        if args[0] == 'rev-list':
            raise subprocess.TimeoutExpired(list(args), timeout_s)
        return real(root, *args, stdin=stdin, timeout_s=timeout_s)

    monkeypatch.setattr(trialmerge, '_git', slow)
    client = cast('Client', object())  # pr_list is replaced above: the client is never asked
    said = pradmit.create_advice(repo, client, head='pr/stacked', base='integrate/main', budget_s=5.0)
    assert said == ('trial merge not judged (timed out after 5 s)',)
    assert bounds
    assert max(bounds) <= 5.0


def test_one_walk_names_every_heads_fork_as_git_merge_base_does(repo: Path) -> None:
    """A consumer 2026-12-03: ``forge queue`` asked one ``merge-base`` per open PR (seconds each on Windows).

    PLANTED CONTROL, every shape against git's own answer: a head on an older integration tip, a head integration
    already holds, and a head that merged integration in between (several edges: left to git, so absent).
    """
    old = _git(repo, 'rev-parse', _TIP)
    plain = _head(repo, 'pr/a', ('a', ''))
    _git(repo, 'checkout', '-q', 'integrate/main')
    _git(repo, 'update-ref', _TIP, _commit(repo, 'moved on'))
    held = old
    _head(repo, 'pr/b', ('b1', ''), start=old)
    _git(repo, 'merge', '-q', '--no-ff', '-m', 'sync', _TIP)
    synced = _commit(repo, 'b2')
    found = trialmerge.forks(repo, [plain, held, synced], _TIP)
    assert found[plain] == _git(repo, 'merge-base', _TIP, plain) == old
    assert found[held] == held
    assert synced not in found, 'two edges into integration: git names the best, the caller asks it alone'
