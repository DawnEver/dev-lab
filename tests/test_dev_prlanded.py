"""LANDED-PRS-CLOSE: an open PR whose head is on its base is closed and commented once; its branch is kept.

Real git (a bare ``origin`` and a clone) and the stateful fake forge for the PRs. PLANTED CONTROLS: beside the
contained PR that is closed (its branch left to the forge's prune), a PR with a commit of its own is untouched;
a second tick does nothing.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev import prlanded
from dev_lab.dev._forge_records import pull_of
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgework import PullRequest
from dev_lab.dev.prlanded import EVENT, close_landed

_MANIFEST = """[project]
name = "planted"
version = "0"

[tool.dev_lab.branchset]
trunk = "main"
sessions = ["integrate/main"]
ephemeral = ["pr/*"]

[tool.dev_lab.integrator]
integration = "integrate/main"
"""


def _on_origin(work: Path, branch: str) -> bool:
    return bool(git_out(work, 'ls-remote', '--heads', 'origin', branch))


def _setup(tmp_path: Path) -> tuple[Path, StateForge, int, int, str]:
    """A contained PR (``pr/done``, merged into integrate/main) and an uncontained one (``pr/open``)."""
    _, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    head = advance(work, 'pr/done', 'd.txt', 'd\n')
    run_git(work, 'checkout', '-q', '-B', 'tmp-int', 'origin/integrate/main')
    run_git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'merge', '-q', '--no-ff', '--no-verify', head)
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/integrate/main')
    run_git(work, 'fetch', '-q', 'origin')
    mine = advance(work, 'pr/open', 'o.txt', 'o\n')
    forge = StateForge()
    done = forge.add_pull('pr/done', 'integrate/main', sha=head)
    still = forge.add_pull('pr/open', 'integrate/main', sha=mine)
    return work, forge, done, still, head


def _tick(work: Path, forge: StateForge, numbers: tuple[int, ...] = ()) -> tuple[int, list[str]]:
    said: list[str] = []
    code = close_landed(work, forge, numbers, session='s', fetch=fetch_origin, say=said.append)
    return code, said


def test_a_contained_pr_is_closed_and_commented_its_branch_kept_and_an_uncontained_one_untouched(
    tmp_path: Path,
) -> None:
    work, forge, done, still, head = _setup(tmp_path)
    code, said = _tick(work, forge)
    assert code == 0
    assert forge.pulls[done]['state'] == 'closed'
    assert forge.pulls[still]['state'] == 'open', 'PLANTED: a head with a commit of its own is never touched'
    assert not forge.comments[still]
    (comment,) = forge.comments[done]
    merge = git_out(work, 'rev-parse', 'origin/integrate/main')
    assert f'landed: head {head[:12]} is on integrate/main (merged by {merge[:12]})' in comment['body']
    assert _on_origin(work, 'pr/done'), 'remote ref deletion is the prune_merged data, never this verb'
    assert _on_origin(work, 'pr/open')
    events = [json.loads(line) for line in said if line.startswith('{')]
    assert {(e['event'], e['pr']) for e in events if e['event'] == EVENT} == {(EVENT, done)}


def test_a_second_tick_does_nothing(tmp_path: Path) -> None:
    work, forge, done, _, _ = _setup(tmp_path)
    _tick(work, forge)
    code, said = _tick(work, forge)
    assert code == 0
    assert not said
    assert len(forge.comments[done]) == 1


def test_the_verb_refuses_a_named_pr_whose_head_is_not_contained(tmp_path: Path) -> None:
    work, forge, _, still, _ = _setup(tmp_path)
    code, said = _tick(work, forge, (still,))
    assert code == 1
    assert forge.pulls[still]['state'] == 'open'
    assert any(f'#{still}' in line and 'not on integrate/main' in line for line in said)


def test_the_verb_always_reports_what_it_closed(tmp_path: Path) -> None:
    work, forge, done, _, _ = _setup(tmp_path)
    said: list[str] = []
    close_landed(work, forge, session='s', fetch=fetch_origin, say=said.append, summarize=True)
    assert said[-1] == f'closed 1: #{done}'
    again: list[str] = []
    close_landed(work, forge, session='s', fetch=fetch_origin, say=again.append, summarize=True)
    assert again == ['none landed'], 'PLANTED: a pass that closes nothing still says so'


def test_the_serve_tick_stays_quiet_when_nothing_landed(tmp_path: Path) -> None:
    work, forge, _, _, _ = _setup(tmp_path)
    _tick(work, forge)
    _code, said = _tick(work, forge)
    assert said == []


def test_a_close_the_forge_did_not_apply_is_said_with_its_door_never_counted_closed(tmp_path: Path) -> None:
    """EVERY-WALL-TEACHES (v1 #295): a PATCH answered but not applied is NOT closed, and the verb says so."""
    work, forge, done, _, _ = _setup(tmp_path)
    answered = forge.call

    def unapplied(method: str, path: str, body: object = None, durable: object = None) -> object:
        got = answered(method, path, body, durable)
        if method == 'PATCH':
            forge.pulls[done]['state'] = 'open'
            return {**cast('dict[str, object]', got), 'state': 'open'}
        return got

    forge.call = unapplied
    said: list[str] = []
    code = close_landed(work, forge, (done,), session='s', fetch=fetch_origin, say=said.append, summarize=True)
    assert code == 1
    assert any(f'#{done}: NOT closed' in line and f'pr close {done}' in line for line in said)
    assert said[-1] == 'none landed'


def test_the_verb_says_an_unexpected_failure_by_name(tmp_path: Path, monkeypatch, capsys) -> None:
    work, forge, _, _, _ = _setup(tmp_path)
    monkeypatch.setattr(prlanded, 'client_for', lambda _root: forge)
    monkeypatch.setattr(prlanded, 'fetch_origin', lambda _root: None)
    monkeypatch.setattr(prlanded, 'pr_list', lambda _c: (_ for _ in ()).throw(KeyError('number')))
    assert prlanded.main([], cwd=work) == 2
    err = capsys.readouterr().err
    assert 'pr close-landed FAILED' in err
    assert "KeyError: 'number'" in err


def _moved(work: Path, forge: StateForge, done: int) -> tuple[str, list[PullRequest]]:
    """v1 #796: the listing still shows ``pr/done`` at its landed claim sha, but its head moved beyond it."""
    stale = list(prlanded.pr_list(forge))
    run_git(work, 'checkout', '-q', 'pr/done')
    moved = advance(work, 'pr/done', 'more.txt', 'real work\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{moved}:refs/heads/pr/done')
    forge.pulls[done]['head']['sha'] = moved
    return moved, stale


def test_a_pr_whose_current_head_moved_beyond_integration_is_refused_and_left_open(tmp_path: Path, monkeypatch) -> None:
    work, forge, done, _, _ = _setup(tmp_path)
    moved, stale = _moved(work, forge, done)
    monkeypatch.setattr(prlanded, 'pr_list', lambda _c: stale)
    code, said = _tick(work, forge, (done,))
    assert code == 1
    assert forge.pulls[done]['state'] == 'open', 'PLANTED: work integration lacks is never closed as landed'
    assert not forge.comments[done]
    line = next(one for one in said if f'#{done}' in one)
    assert moved[:12] in line
    assert 'integrate/main lacks' in line


def test_close_pr_rereads_the_current_head_before_closing(tmp_path: Path) -> None:
    work, forge, done, _, head = _setup(tmp_path)
    _moved(work, forge, done)
    pr = pull_of(forge.pulls[done] | {'head': {**forge.pulls[done]['head'], 'sha': head}})
    said: list[str] = []
    why = prlanded.close_pr(work, forge, pr, head=head, merged_by=head, session='s', say=said.append)
    assert f'#{done}' in why
    assert 'NOT closed' in why
    assert forge.pulls[done]['state'] == 'open'


def _rescue_setup(tmp_path: Path) -> tuple[Path, StateForge, int, str]:
    """``pr/done`` is landed and titled as D533's integrator rescue (a draft ``rescue: ... (D533)``)."""
    work, forge, done, _, head = _setup(tmp_path)
    forge.pulls[done]['title'] = 'WIP: [G-1] rescue: local-only work of done (D533)'
    return work, forge, done, head


def test_a_landed_rescue_pr_is_closed_naming_its_landing_and_recorded_for_the_users_d533_batch(
    tmp_path: Path,
) -> None:
    """D533: nothing rescued is discarded without the user, so a landed rescue is closed AND recorded, never silently.

    PLANTED CONTROL: the ordinary landed PR beside it is closed exactly as before and records nothing.
    """
    work, forge, done, head = _rescue_setup(tmp_path)
    recorded: list[tuple[str, str]] = []
    said: list[str] = []

    def record(pr: PullRequest, text: str) -> str:
        recorded.append((pr.head, text))
        return f'- progress: {text}'

    code = close_landed(work, forge, session='s', fetch=fetch_origin, say=said.append, record=record)
    assert code == 0
    assert forge.pulls[done]['state'] == 'closed'
    landing = git_out(work, 'rev-parse', 'origin/integrate/main')
    (comment,) = forge.comments[done]
    assert 'rescue (D533)' in comment['body']
    assert f'landed on integrate/main by {landing[:12]}' in comment['body']
    ((branch, text),) = recorded
    assert branch == 'pr/done'
    assert 'D533' in text
    assert f'#{done}' in text
    assert head[:12] in text
    assert landing[:12] in text
    assert any('D533' in line for line in said), 'never silently: the record is said too'


def test_a_rescue_pr_whose_record_fails_stays_open_naming_the_cause_and_door(tmp_path: Path) -> None:
    work, forge, done, _ = _rescue_setup(tmp_path)
    said: list[str] = []

    def record(_pr: PullRequest, _text: str) -> str:
        msg = 'no ledger here'
        raise LookupError(msg)

    code = close_landed(work, forge, session='s', fetch=fetch_origin, say=said.append, record=record)
    assert code == 1
    assert forge.pulls[done]['state'] == 'open', 'D533: an unrecorded rescue is never closed'
    assert any(f'#{done}' in line and 'no ledger here' in line and 'Door:' in line for line in said)


def test_rescue_marks_are_read_from_the_title() -> None:
    def pr(title: str) -> PullRequest:
        return PullRequest(1, title, 'open', '', 'u', 'a', 'pr/x/y', 'integrate/main')

    assert prlanded.rescued(pr('WIP: [G-1] rescue: local-only work of f2 (D533)'))
    assert prlanded.rescued(pr('Rescue: work of a seat'))
    assert not prlanded.rescued(pr('fix: rescue the parser from a crash')), 'PLANTED: the word alone is no mark'
