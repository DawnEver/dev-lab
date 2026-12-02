"""An issue gets an answer (v1, 198 silent issues): routed on open, listed while unanswered, escalated past its SLA.

Each test plants the case its check must say no to.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from _forge_state import StateForge
from test_dev_forgefeed import RepoForge, _hear, _row

from dev_lab.dev import _forgefeed_inbox, forgeissue, issuesla, sessionfeed
from dev_lab.dev.forgealarm import INTEGRATION
from dev_lab.dev.forgeorphan import LABEL as INTEGRATOR

#: The StateForge issues are created at 2026-10-12T12:00:00Z.
OPENED = datetime.fromisoformat('2026-10-12T12:00:00+00:00')
POLICY = issuesla.policy_of({})


def _late(forge: StateForge, hours: float) -> list[issuesla.Unanswered]:
    return issuesla.escalate(forge, POLICY, now=OPENED + timedelta(hours=hours))


def test_the_declaration_has_one_default_and_refuses_what_it_cannot_mean() -> None:
    assert POLICY.routes == {'wall': 'toolchain', 'question': 'integrator'}
    assert (POLICY.sla, POLICY.user_after) == (timedelta(hours=2), timedelta(hours=24))
    assert issuesla.policy_of({'sla': '30 min'}).sla == timedelta(minutes=30), 'the unit lives in the value'
    for bad in ({'sla': 2}, {'sla': '2 h', 'user_after': '1 h'}, {'routes': {'wall': ''}}, {'slaa': '2 h'}):
        with pytest.raises(ValueError, match=r'tool\.dev_lab\.issues'):
            issuesla.policy_of(bad)


def test_a_role_is_named_by_the_body_first_then_by_a_routed_label() -> None:
    assert POLICY.owner(('bug', 'wall'), 'a wall') == 'toolchain'
    assert POLICY.owner(('audit',), 'findings\nowner: models\n') == 'models', 'an audit names its owner'
    assert POLICY.owner(('wall',), 'owner: models') == 'models'
    assert POLICY.owner(('bug',), 'no owner here') == '', 'PLANTED CONTROL: nothing routes it'


def test_a_new_wall_wakes_the_toolchain_session_and_a_question_the_integrator() -> None:
    sessionfeed.subscribe('s-tool', tasks=('toolchain',))
    sessionfeed.subscribe('s-int', tasks=('integrator',))
    _hear(RepoForge([_row(8, '2026-12-02T10:00:00Z', ('wall',)), _row(9, '2026-12-02T10:01:00Z', ('question',))]))
    assert [line.split(' ')[0][-2:] for line in _forgefeed_inbox.take_unread('s-tool')] == ['#8']
    assert [line.split(' ')[0][-2:] for line in _forgefeed_inbox.take_unread('s-int')] == ['#9']
    sessionfeed.subscribe('s-other', tasks=('models',))
    _hear(RepoForge([_row(10, '2026-12-02T10:02:00Z', ('bug',))], name='q'))
    assert _forgefeed_inbox.take_unread('s-other') == [], 'PLANTED CONTROL: an unrouted label wakes nobody'


def test_unanswered_is_the_silent_open_issues_oldest_first_and_a_reply_by_another_answers() -> None:
    forge = StateForge()
    old = forge.add_issue('wall: the hook', 'it refuses', labels=[{'name': 'wall'}], created_at='2026-10-10T00:00:00Z')
    self_only = forge.add_issue('question: why', '[box · claude · pr/a/b]\nwhy?', labels=[{'name': 'question'}])
    forge.comments[self_only].append({'id': 1, 'body': '[box · claude · pr/a/b]\nbump', 'user': {'login': 'a'}})
    by_peer = forge.add_issue('question: how', '[box · claude · pr/a/b]\nhow?')
    forge.comments[by_peer].append({'id': 2, 'body': '[box · codex · pr/toolchain/x]\nlike so', 'user': {'login': 'a'}})
    other_login = forge.add_issue('ask', 'q')
    forge.comments[other_login].append({'id': 3, 'body': 'answered', 'user': {'login': 'b'}})
    forge.add_issue('closed one', state='closed')
    found = issuesla.unanswered(forge, POLICY, now=OPENED + timedelta(hours=3))
    assert [one.number for one in found] == [old, self_only], (
        'oldest first; the filer bumping its own thread is no answer, and PLANTED CONTROL: a peer session on the '
        'same login (another stamp) and another login both answer'
    )
    assert [one.owner for one in found] == ['toolchain', 'integrator']
    assert [one.number for one in issuesla.unanswered(forge, POLICY, now=OPENED, labels=['wall'])] == [old]
    waited = issuesla.unanswered(forge, POLICY, now=OPENED, older=timedelta(hours=1))
    assert [one.number for one in waited] == [old], 'PLANTED CONTROL: one opened now has not waited 1 h'


def test_escalation_names_the_owner_once_past_the_sla_and_lists_for_the_user_once_past_a_day() -> None:
    forge = StateForge()
    wall = forge.add_issue('wall: x', 'refused', labels=[{'name': 'wall'}])
    assert _late(forge, 1) == [], 'PLANTED CONTROL: inside the SLA nothing is written'
    assert forge.comments[wall] == []
    late = _late(forge, 3)
    assert [one.number for one in late] == [wall]
    assert len(forge.comments[wall]) == 1
    assert '`toolchain`, this is yours' in forge.comments[wall][0]['body']
    _late(forge, 4)
    assert len(forge.comments[wall]) == 1, 'idempotent: one comment, not one per tick'
    _late(forge, 25)
    assert len(forge.comments[wall]) == 2
    assert INTEGRATOR in [label['name'] for label in forge.labels if label['id'] in forge.issue_labels[wall]]
    _late(forge, 26)
    assert len(forge.comments[wall]) == 2, 'the user step is once too'
    forge.login = 'b'
    forge.issue_comment(wall, 'here is the answer')
    assert _late(forge, 27) == [], 'an answer ends it; PLANTED CONTROL: the escalations themselves never did'


def test_each_issue_past_its_sla_is_an_integration_alarm() -> None:
    forge = StateForge()
    number = forge.add_issue('question: y', 'why', labels=[{'name': 'question'}])
    raised: list[object] = []
    said: list[str] = []
    issuesla.serve_step(Path.cwd(), forge, 'o/r', now=OPENED + timedelta(hours=5), say=said.append, alarm=raised.append)
    assert [(a.kind, a.about) for a in raised] == [(INTEGRATION, f'unanswered-{number}')]  # type: ignore[attr-defined]
    assert said == ['[serve] unanswered: 1 issue(s) past their SLA']


def test_the_cli_lists_them_with_age_and_owner(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = StateForge()
    forge.add_issue('wall: z', 'refused', labels=[{'name': 'wall'}])
    monkeypatch.setattr(forgeissue, 'client_for', lambda *_a, **_k: forge)
    assert forgeissue.main(['unanswered', '--older', '30m', '--label', 'wall,question'], cwd=Path.cwd()) == 0
    out = capsys.readouterr().out
    assert 'owner toolchain [wall] -- wall: z' in out
    assert out.strip().endswith('1 unanswered issue(s)')
    assert forgeissue.main(['unanswered', '--json'], cwd=Path.cwd()) == 0
    assert json.loads(capsys.readouterr().out)[0]['owner'] == 'toolchain'
