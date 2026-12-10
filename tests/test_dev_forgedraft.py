"""DRAFT-UNTIL-READY (D53, user ruling 2026-11-01): a PR opens as a draft; only a ready PR is reviewed or merged.

The stateful fake forge (Gitea's shape) and a recording GitHub client: the evidence is what each forge was asked to
write. Every refusal has its planted control.
"""

from __future__ import annotations

import argparse
import dataclasses
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from _forge_state import StateForge
from test_dev_forgemerge_ready import _merge_ready, _pr
from test_dev_forgereview import _DECLARED, FakeCommand, _can, _forge, _work

from dev_lab.dev import forgedraft
from dev_lab.dev._forgecli_args import declared_body
from dev_lab.dev._ready_approval import declares_approval
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgedraft import (
    READY_WHEN,
    STACKED_ON,
    STALE_DRAFT,
    NotReady,
    alarms,
    mark_draft,
    mark_ready,
    opened_line,
    ready_when_current,
    upper_ready,
)  # fmt: skip
from dev_lab.dev.forgemergeready import READY, ready
from dev_lab.dev.forgemessages import MESSAGES_NOT_DECLARED
from dev_lab.dev.forgereview_command import Runner
from dev_lab.dev.forgereview_job import review_run
from dev_lab.dev.forgework import ACTIONS_BOT, Client

if TYPE_CHECKING:
    from dev_lab.dev.forgework import PullRequest

_NOW = datetime(2026, 11, 1, 12, tzinfo=UTC)


def _current(_root: object, _client: object, _pull: object) -> tuple[str, ...]:
    """A head the ready judgment finds nothing against (the judgment itself: ``test_dev_prcurrent``)."""
    return ()


class _Hub(Client):
    """A GitHub client recording every call and answering from *answers*."""

    def __init__(self, answers: dict[str, Any]) -> None:
        super().__init__(Forge('github.com', 'o', 'r'), 'T', sleep=lambda _s: None)
        self.answers, self.sent = answers, []

    def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
        del durable
        self.sent.append((method, path, body))
        return self.answers[f'{method} {path}']


def test_on_gitea_a_draft_is_the_wip_title_and_the_doors_move_it_both_ways() -> None:
    """Gitea 1.27 has no draft field: the door writes the prefix it reads. PLANTED CONTROL: ready reads ready."""
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', title='add x', sha='a' * 40)
    assert mark_draft(forge, number).draft
    assert forge.pulls[number]['title'] == 'WIP: add x'
    assert mark_draft(forge, number).title == 'WIP: add x', 'one prefix, never two'
    pull = mark_ready(forge, number, root=Path(), judge=_current)
    assert (pull.draft, pull.title) == (False, 'add x')


def test_on_github_the_doors_are_the_graphql_mutations_on_the_prs_node() -> None:
    hub = _Hub({'GET /repos/o/r/pulls/7': {'node_id': 'PR_n7'}, 'POST /graphql': {'data': {}}})
    # what was asked is the evidence; the PR reads back as GitHub answers it after the mutation: no WIP, not a draft
    hub.pr_view = lambda n: cast('PullRequest', argparse.Namespace(number=n, title='add x', draft=False))
    mark_ready(hub, 7, root=Path(), judge=_current)
    mark_draft(hub, 7)
    queries = [body['query'] for method, path, body in hub.sent if (method, path) == ('POST', '/graphql')]
    assert ['markPullRequestReadyForReview' in queries[0], 'convertPullRequestToDraft' in queries[1]] == [True, True]
    assert {body['variables']['id'] for _, path, body in hub.sent if path == '/graphql'} == {'PR_n7'}


def test_pr_create_says_the_exact_next_step_for_a_draft() -> None:
    """PLANTED CONTROL: a PR opened ready says so, and names no door."""
    forge = StateForge()
    draft = forge.pr_create('add x', '', head='pr/x', base='integrate/main', draft=True)
    assert draft.draft
    assert opened_line(draft) == (
        f'opened #{draft.number} as a DRAFT: nothing reviews or merges it until '
        f'`python -m dev_lab.dev.forge pr ready {draft.number}`'
    )
    opened = forge.pr_create('add y', '', head='pr/y', base='integrate/main', draft=False)
    assert not opened.draft
    assert 'pr ready' not in opened_line(opened)


def test_merge_ready_refuses_a_draft_with_every_other_status_green(tmp_path: Path) -> None:
    """The draft's head shows WHY it waits (pending, naming the door). PLANTED CONTROL: marked ready, it is ready."""
    work, forge, number, head = _pr(tmp_path)
    mark_draft(forge, number)
    ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    assert state == 'pending'
    assert description.startswith(f'draft: mark ready with `python -m dev_lab.dev.forge pr ready {number}`')
    mark_ready(forge, number, root=Path(), judge=_current)
    ready(work, forge, number)
    assert _merge_ready(forge, head) == ('success', f'{READY} ({MESSAGES_NOT_DECLARED})')  # no message row declared


def test_the_review_job_skips_a_draft_and_marking_ready_reviews_it(tmp_path: Path) -> None:
    """The Actions path (``review run``); the serve path is ``test_a_draft_is_skipped``. PLANTED CONTROL: ready runs."""
    work, head = _work(tmp_path)
    forge, number = _forge(head, draft=True)
    forge.login = ACTIONS_BOT  # a workflow job writes as the Actions bot: the forge itself
    command = FakeCommand()
    runner = Runner('runner-1', run=command, ready=_can)
    assert 'not reviewed' in review_run(work, forge, _DECLARED, number, base='integrate/main', runner=runner)
    assert command.ran == []
    forge.pulls[number]['draft'] = False  # what `forge pr ready` does on GitHub; its event re-runs this job
    review_run(work, forge, _DECLARED, number, base='integrate/main', runner=runner)
    assert len(command.ran) == 1


def _drafted(monkeypatch, age: timedelta) -> tuple[StateForge, int]:
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha='a' * 40)
    monkeypatch.setattr(forgedraft, 'pushed', lambda _client, _sha: _NOW - age)
    return forge, number


def test_a_stale_draft_raises_one_integration_alarm_and_a_fresh_one_none(tmp_path: Path, monkeypatch) -> None:
    """PLANTED CONTROLS: a fresh draft raises nothing; the stale one pages once, not twice; a ready PR never."""
    forge, number = _drafted(monkeypatch, STALE_DRAFT - timedelta(minutes=1))
    assert alarms(tmp_path, forge, 'integrate/main', 'o/r', now=_NOW) == []
    forge, number = _drafted(monkeypatch, STALE_DRAFT + timedelta(minutes=1))
    (found,) = alarms(tmp_path, forge, 'integrate/main', 'o/r', now=_NOW)
    assert f'#{number}' in found.subject
    assert f'pr ready {number}' in found.body
    assert 'by a ' in found.body, 'names its author'
    again = alarms(tmp_path, forge, 'integrate/main', 'o/r', now=_NOW)
    assert [one.subject for one in again] == [found.subject], 'one subject per tick: the card dedupes'
    mark_ready(forge, number, root=Path(), judge=_current)
    assert alarms(tmp_path, forge, 'integrate/main', 'o/r', now=_NOW) == []


def test_ready_is_refused_naming_the_failed_condition_and_the_pr_stays_a_draft() -> None:
    """User ruling 2026-11-07: no override. PLANTED CONTROL: the same PR, judged current, is marked ready."""
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha='a' * 40)
    seen: list[str] = []

    def behind(_root: object, _client: object, pull: object) -> tuple[str, ...]:
        seen.append(pull.head_sha)
        return ('PR-HEAD-IS-CURRENT: aaaa does not contain origin/integrate/main',)

    with pytest.raises(NotReady, match='does not contain origin/integrate/main'):
        mark_ready(forge, number, root=Path(), judge=behind)
    assert seen == ['a' * 40], 'judged on the head the forge holds'
    assert forge.pr_view(number).draft
    assert not mark_ready(forge, number, root=Path(), judge=_current).draft


def test_the_ready_door_exits_one_and_says_why(capsys) -> None:
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha='a' * 40)
    code = forgedraft.main(['ready', str(number)], judge=lambda *_: ('the lock is stale',), cwd=Path(), client=forge)
    assert code == 1
    assert capsys.readouterr().out.strip() == f'#{number} stays a DRAFT: pr ready refused: the lock is stale'
    assert forgedraft.main(['ready', str(number)], judge=_current, cwd=Path(), client=forge) == 0
    assert capsys.readouterr().out.startswith(f'#{number} is ready for review'), 'PLANTED CONTROL'


def test_a_multi_line_refusal_is_one_stdout_line_naming_the_outcome_never_only_its_tail(capsys) -> None:
    """The 11-12 defect: a refusal ending in a ``git status`` line printed as just `` M uv.lock``."""
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha='a' * 40)
    tail = ('the head is stale:\n M uv.lock',)
    code = forgedraft.main(['ready', str(number)], judge=lambda *_: tail, cwd=Path(), client=forge)
    (line,) = capsys.readouterr().out.splitlines()
    assert code == 1
    assert line == f'#{number} stays a DRAFT: pr ready refused: the head is stale: M uv.lock'


def test_a_git_failure_in_the_judgment_exits_one_and_never_raises(capsys) -> None:
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha='a' * 40)

    def broken(*_: object) -> tuple[str, ...]:
        raise subprocess.CalledProcessError(128, ['git', 'fetch'])

    assert forgedraft.main(['ready', str(number)], judge=broken, cwd=Path(), client=forge) == 1
    assert 'stays a DRAFT' in capsys.readouterr().out
    assert forge.pr_view(number).draft


def test_a_draft_declaring_ready_when_current_is_readied_once_current_and_an_undeclared_one_never() -> None:
    """User ruling 2026-11-13: ready at the right time. PLANTED CONTROLS: stale held; undeclared untouched."""
    forge = StateForge()
    declared = forge.add_pull('pr/x', 'integrate/main', title='WIP: x', body=f'why\n\n{READY_WHEN}', sha='a' * 40)
    silent = forge.add_pull('pr/y', 'integrate/main', title='WIP: y', body='why', sha='b' * 40)
    stale = ready_when_current(Path(), forge, 'integrate/main', judge=lambda *_: ('behind integration',))
    assert stale == [f'#{declared} stays a DRAFT until current: behind integration']
    assert forge.pr_view(declared).draft
    (line,) = ready_when_current(Path(), forge, 'integrate/main', judge=_current)
    assert line.startswith(f'#{declared} is ready for review')
    assert not forge.pr_view(declared).draft
    assert forge.pr_view(silent).draft, 'a draft without the declaration waits on its author'
    assert ready_when_current(Path(), forge, 'integrate/main', judge=_current) == [], 'a ready PR is not re-readied'


def test_pr_create_ready_when_current_writes_the_declaration_line() -> None:
    args = argparse.Namespace(body='what and why', ready_when_current=True, stacked_on=[])
    assert declared_body(args).splitlines()[-1] == READY_WHEN
    assert declared_body(argparse.Namespace(body='b', ready_when_current=False, stacked_on=[])) == 'b', (
        'PLANTED CONTROL'
    )


def _declaring(tmp_path: Path, value: str = 'true') -> Path:
    (tmp_path / 'pyproject.toml').write_text(f'[tool.dev_lab.ready]\napproval_at_head = {value}\n', encoding='utf-8')
    return tmp_path


def test_d299_on_gitea_ready_needs_the_approval_at_the_current_head(tmp_path: Path) -> None:
    """PLANTED CONTROLS: an approval at an OLDER head refuses; the line at the head passes; undeclared never asks."""
    forge = StateForge()
    head = 'b' * 40
    number = forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha=head)
    root = _declaring(tmp_path)
    forge.comments[number].append({'id': 1, 'body': 'Integrator review: approved at ' + 'a' * 12, 'user': {}})
    with pytest.raises(NotReady, match=r'D299: head bbbbbbbbbbbb .*`Integrator review: approved at bbbbbbbbbbbb`'):
        mark_ready(forge, number, root=root, judge=_current)
    assert forge.pulls[number]['title'] == 'WIP: add x', 'a refused ready writes nothing'
    forge.comments[number].append({'id': 2, 'body': 'ok\nIntegrator review: approved at `bbbbbbb`', 'user': {}})
    assert not mark_ready(forge, number, root=root, judge=_current).draft
    assert mark_draft(forge, number).draft, 'the inverse door: a fix push re-drafts it'
    other = forge.add_pull('pr/y', 'integrate/main', title='WIP: y', sha='c' * 40)
    assert not mark_ready(forge, other, root=tmp_path / 'undeclared', judge=_current).draft


class _HeadHub(_Hub):
    """A :class:`_Hub` whose every PR is #N at head ``d...d``: the guard reads the number and the head only."""

    def pr_view(self, number: int) -> PullRequest:
        return cast('PullRequest', argparse.Namespace(number=number, head_sha='d' * 40, title='add x', draft=False))


def test_d299_on_github_the_guard_reads_the_prs_comments_before_the_mutation(tmp_path: Path) -> None:
    hub = _HeadHub({'GET /repos/o/r/issues/7/comments?per_page=100': [{'body': 'lgtm'}]})
    with pytest.raises(NotReady, match='D299'):
        mark_ready(hub, 7, root=_declaring(tmp_path), judge=_current)
    assert all(path != '/graphql' for _, path, _ in hub.sent), 'refused before any mutation'
    hub.answers['GET /repos/o/r/issues/7/comments?per_page=100'] = [{'body': 'Integrator review: approved at ddddddd'}]
    hub.answers |= {'GET /repos/o/r/pulls/7': {'node_id': 'PR_n7'}, 'POST /graphql': {'data': {}}}
    mark_ready(hub, 7, root=tmp_path, judge=_current)
    assert hub.sent[-1][1] == '/graphql'


def test_d299_a_declaration_that_is_not_a_boolean_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='approval_at_head'):
        declares_approval(_declaring(tmp_path, '"yes"'))


def test_upper_ready_readies_and_retargets_the_pr_stacked_on_a_landed_one() -> None:
    """User 2026-11-26: the lower layer lands, the upper is ready at once.

    PLANTED CONTROLS: a lower still open holds it; an undeclared one and an already-ready one are untouched.
    """
    forge = StateForge()
    lower = forge.add_pull('pr/t/low', 'integrate/main', title='low', sha='a' * 40)
    upper = forge.add_pull(
        'pr/t/up', 'pr/t/low', title='WIP: up', body=f'why\n\n{STACKED_ON.format(n=lower)}', sha='b' * 40
    )
    silent = forge.add_pull('pr/t/other', 'pr/t/low', title='WIP: other', body='why', sha='c' * 40)
    assert upper_ready(Path(), forge, 'integrate/main', judge=_current) == [], 'the lower is still open'
    assert forge.pr_view(upper).draft
    forge.pulls[lower] |= {'state': 'closed', 'merged': True, 'merge_commit_sha': 'e' * 40}
    (line,) = upper_ready(Path(), forge, 'integrate/main', judge=_current)
    assert line.startswith(f'#{upper} is ready for review: its predecessor #{lower} landed')
    pull = forge.pr_view(upper)
    assert (pull.draft, pull.base) == (False, 'integrate/main')
    assert any(f'#{lower} landed' in c['body'] and 'ready' in c['body'] for c in forge.comments[upper]), 'audit'
    assert forge.pr_view(silent).draft, 'a PR declaring no predecessor waits on its author'
    assert upper_ready(Path(), forge, 'integrate/main', judge=_current) == [], 'a ready PR is not re-readied'


def test_upper_ready_holds_a_pr_whose_predecessor_closed_unmerged_or_whose_ready_is_refused() -> None:
    forge = StateForge()
    lower = forge.add_pull('pr/t/low', 'integrate/main', title='low', sha='a' * 40)
    upper = forge.add_pull('pr/t/up', 'integrate/main', title='WIP: up', body=STACKED_ON.format(n=lower), sha='b' * 40)
    forge.pulls[lower] |= {'state': 'closed', 'merged': False}
    (held,) = upper_ready(Path(), forge, 'integrate/main', judge=_current)
    assert held == f'#{upper} stays a DRAFT: its predecessor #{lower} closed unmerged'
    forge.pulls[lower] |= {'merged': True, 'merge_commit_sha': 'e' * 40}
    (refused,) = upper_ready(Path(), forge, 'integrate/main', judge=lambda *_: ('unfetchable head',))
    assert refused == f'#{upper} stays a DRAFT after #{lower} landed: unfetchable head'
    assert forge.pr_view(upper).draft


def test_pr_create_stacked_on_writes_the_predecessor_line() -> None:
    args = argparse.Namespace(body='b', ready_when_current=False, stacked_on=[7])
    assert declared_body(args).splitlines()[-1] == STACKED_ON.format(n=7)
    assert declared_body(argparse.Namespace(body='b', ready_when_current=False, stacked_on=[])) == 'b'


def test_a_ready_move_the_forge_did_not_make_is_refused_never_reported() -> None:
    """A sibling PR: `pr ready` said ready, the PR read back a draft. PLANTED CONTROL: a forge that applies it."""

    class Ignoring(StateForge):
        def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
            if method == 'PATCH' and '/pulls/' in path:
                return dataclasses.asdict(self.pr_view(int(path.rsplit('/', 1)[1])))
            return super().call(method, path, body, durable)

    stuck = Ignoring()
    number = stuck.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha='a' * 40)
    with pytest.raises(NotReady, match='still reads as a draft'):
        mark_ready(stuck, number, root=Path(), judge=_current)
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha='a' * 40)
    assert not mark_ready(forge, number, root=Path(), judge=_current).draft
