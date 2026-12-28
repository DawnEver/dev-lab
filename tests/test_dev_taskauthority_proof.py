"""A grant proves the harness: an agent piping a payload into the hook mints nothing (measured 2026-12-03).

The forged payload recorded grant ``6197eca2e022``; these tests plant that forgery and its variants, each beside the
control that a prompt the user typed to the harness still grants and is spent.
"""

from __future__ import annotations

import io
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from _task_ledger import plant_ledger, typed, typed_payload

from dev_lab.dev import taskauthority, taskgrantstore, taskproof


@pytest.fixture
def ledger() -> Path:
    return plant_ledger()


def _hook(payload: str) -> int:
    return taskauthority.main(['hook'], stdin=io.StringIO(payload))


def _granted(ledger: Path) -> list[dict[str, object]]:
    return [e for e in taskgrantstore.events(ledger) if e['event'] == 'granted']


def test_the_forged_payload_records_no_grant(ledger: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = taskauthority.request(ledger, [{'verb': 'seat', 'slug': 'gaps', 'seat': 'WS5-2'}])
    forged = {'prompt': f'approve {code}', 'session_id': 'probe-dryrun'}  # the 2026-12-03 payload: no transcript
    assert _hook(json.dumps(forged)) == 0
    assert 'no transcript_path' in capsys.readouterr().out
    elsewhere = Path(str(taskproof.harness_projects())).parent.parent / 'mine' / 'probe-dryrun.jsonl'
    assert _hook(json.dumps({**forged, 'transcript_path': str(elsewhere)})) == 0
    assert 'is not' in capsys.readouterr().out, 'a transcript outside the harness projects dir proves nothing'
    assert _granted(ledger) == []
    assert _hook(typed_payload(f'approve {code}', 'probe-dryrun')) == 0, 'planted control: the harness payload'
    assert len(_granted(ledger)) == 1


def test_a_grant_is_spent_only_when_its_transcript_shows_the_user_typed_it(ledger: Path) -> None:
    proof = typed('/task open x', 'sess-1', isSidechain=True)  # a subagent's line, not the user's
    taskauthority.grant_from_prompt(ledger, '/task open x', **proof)
    with pytest.raises(taskauthority.AuthorityRefused, match='cannot be spent here'):
        taskauthority.consume(ledger, 'open', 'x', session='sess-1')
    proof = typed('/task open y', 'sess-2', origin={'kind': 'agent'})
    taskauthority.grant_from_prompt(ledger, '/task open y', **proof)
    with pytest.raises(taskauthority.AuthorityRefused, match='holds no message the user typed'):
        taskauthority.consume(ledger, 'open', 'y', session='sess-2')
    proof = typed('/task open z', 'sess-3', at=time.time() - 3600)  # an old typed line, replayed
    taskauthority.grant_from_prompt(ledger, '/task open z', **proof)
    with pytest.raises(taskauthority.AuthorityRefused, match='holds no message the user typed'):
        taskauthority.consume(ledger, 'open', 'z', session='sess-3')
    proof = typed('/task open w', 'sess-4')
    proof['session'] = 'sess-5'  # another session's transcript: recordable at the prompt (a resume), never spent
    taskauthority.grant_from_prompt(ledger, '/task open w', **proof)
    with pytest.raises(taskauthority.AuthorityRefused, match='cannot be spent here'):
        taskauthority.consume(ledger, 'open', 'w', session='sess-5')
    grant = taskauthority.grant_from_prompt(ledger, '/task open v', **typed('/task open v', 'sess-6'))
    assert grant is not None
    assert taskauthority.consume(ledger, 'open', 'v', session='sess-6') == grant[0]['id'], 'planted control'


def test_a_grant_written_by_hand_is_never_spent(ledger: Path) -> None:
    taskgrantstore.fold(ledger, [json.dumps({'event': 'granted', 'id': 'aa', 'verb': 'open', 'slug': 'x',
                                            'session': 's', 'at': time.time()})])  # fmt: skip
    with pytest.raises(taskauthority.AuthorityRefused, match='records no prompt'):
        taskauthority.consume(ledger, 'open', 'x', session='s')


@pytest.mark.parametrize(
    'argv', [['--help'], ['hook', '--help'], ['approve', '--help'], ['approve'], ['hook', 'extra'], ['bogus'], []]
)
def test_usage_never_reads_stdin(ledger: Path, argv: list[str]) -> None:
    class _Untouchable(io.StringIO):
        def read(self, *_: object) -> str:
            msg = 'stdin was read'
            raise AssertionError(msg)

    taskauthority.main(argv, stdin=_Untouchable(typed_payload('/task open x')))
    assert _granted(ledger) == []


def test_a_revoked_grant_is_never_spent_and_is_flagged(ledger: Path, capsys: pytest.CaptureFixture[str]) -> None:
    grants = taskauthority.grant_from_prompt(ledger, '/task open x', **typed('/task open x'))
    assert grants is not None
    gid = str(grants[0]['id'])
    assert taskauthority.main(['revoke', 'feedfeedfeed', '--reason', 'r']) == 1
    assert 'nothing to revoke' in capsys.readouterr().out
    assert taskauthority.main(['revoke', gid, '--reason', 'forged by an agent']) == 0
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'open', 'x', session='s')
    taskgrantstore.fold(ledger, [json.dumps({'event': 'consumed', 'id': gid, 'verb': 'open', 'slug': 'x', 'at': 1})])
    flagged = taskauthority.problem(ledger, 'x', gid)
    assert flagged is not None
    assert flagged == ('error', f'authority {gid} was revoked: forged by an agent')


def test_a_grant_is_spent_only_by_the_session_it_was_granted_to(ledger: Path) -> None:
    """Measured 2026-12-03: `task apply` spent grant 6197eca2e022 of session probe-dryrun from another session."""
    code = taskauthority.request(ledger, [{'verb': 'seat', 'slug': 'gaps', 'seat': 'WS5-2'}])
    taskauthority.grant_from_prompt(ledger, f'approve {code}', **typed(f'approve {code}', 'probe-dryrun'))
    with pytest.raises(taskauthority.AuthorityRefused) as other:
        taskauthority.consume(ledger, 'seat', 'gaps', session='real-session')
    assert "granted to session 'probe-dryrun' (transcript " in str(other.value)
    assert "and session 'real-session' spends it" in str(other.value)
    with pytest.raises(taskauthority.AuthorityRefused, match='runs in no harness session'):
        taskauthority.consume(ledger, 'seat', 'gaps', session='')
    assert taskauthority.consume(ledger, 'seat', 'gaps', session='probe-dryrun'), 'planted control: its own session'


def _bash(code: str) -> str:
    """The harness's transcript text of the user's ``! python -m dev_lab.dev.taskauthority approve <code>``."""
    return f'<bash-input>python -m dev_lab.dev.taskauthority approve {code}</bash-input>'


def test_the_user_run_approve_door_grants_from_their_bash_input(ledger: Path) -> None:
    """D127: with hooks off, the user's `!` approve is proven by the session's own transcript and spent by it."""
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'g'}])
    typed(_bash(code).replace('<bash-input>', '<bash-input> '), 'sess-u')  # the harness may pad the input
    grants = taskauthority.approve(ledger, code, 'sess-u')
    assert [(g['verb'], g['slug'], g['code']) for g in grants] == [('open', 'x', code)]
    assert taskauthority.consume(ledger, 'open', 'x', session='sess-u') == grants[0]['id']


@pytest.mark.parametrize(
    'shell',
    [
        # hooks off: no bare python (the Store stub), so the user types the venv's
        '.venv/Scripts/python.exe -m dev_lab.dev.taskauthority approve {code}',
        'D:/work/checkout/.venv/Scripts/python.exe -m dev_lab.dev.taskauthority approve {code}',
        'uv run python -m dev_lab.dev.taskauthority approve {code}',
        (  # two approves in one input, the second `!`-led
            '.venv/Scripts/python.exe -m dev_lab.dev.taskauthority approve 0551fc\n! .venv/Scripts/python.exe -m '
            'dev_lab.dev.taskauthority approve {code}'
        ),
    ],
)
def test_the_approve_door_takes_any_interpreter_the_user_typed(ledger: Path, shell: str) -> None:
    """The proof is that the USER typed the approve line, not which interpreter path they typed (2026-12-04)."""
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'g'}])
    typed(f'<bash-input>{shell.format(code=code)}</bash-input>', 'sess-i')
    grants = taskauthority.approve(ledger, code, 'sess-i')
    assert [(g['verb'], g['slug'], g['code']) for g in grants] == [('open', 'x', code)]
    assert taskauthority.consume(ledger, 'open', 'x', session='sess-i') == grants[0]['id']


@pytest.mark.parametrize(
    'shell',
    [
        'echo python -m dev_lab.dev.taskauthority approve {code}',  # not the door: another command names it
        'python -m dev_lab.dev.taskauthority approve {code} && rm -rf x',  # the door plus more
        'python -m dev_lab.dev.taskauthority approve abcdef',  # another code
    ],
)
def test_the_approve_door_refuses_a_line_that_is_not_exactly_the_door(ledger: Path, shell: str) -> None:
    """PLANTED: only a line that IS the approve door for this code (any interpreter) proves the grant when spent."""
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'g'}])
    typed(f'<bash-input>{shell.format(code=code)}</bash-input>', 'sess-n')
    taskauthority.approve(ledger, code, 'sess-n')
    with pytest.raises(taskauthority.AuthorityRefused, match='holds no `!` input the user typed'):
        taskauthority.consume(ledger, 'open', 'x', session='sess-n')


def test_the_typed_line_the_harness_writes_after_approve_exits_proves_the_grant_at_spend(ledger: Path) -> None:
    """Measured 2026-12-04: the harness writes a `!` input to the transcript only AFTER its command exits.

    So the approve run sees no line yet: it records the grant pending its proof, and the spend proves it.
    """
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'g'}])
    typed('an earlier prompt', 'sess-late')  # the session's transcript exists; the approve line is not in it yet
    (grant,) = taskauthority.approve(ledger, code, 'sess-late')
    with pytest.raises(taskauthority.AuthorityRefused, match='holds no `!` input the user typed'):
        taskauthority.consume(ledger, 'open', 'x', session='sess-late', dry_run=True)
    typed(
        f'<bash-input> .venv/Scripts/python.exe -m dev_lab.dev.taskauthority approve {code}</bash-input>', 'sess-late'
    )
    assert taskauthority.consume(ledger, 'open', 'x', session='sess-late') == grant['id']


@pytest.mark.parametrize(
    ('line', 'why'),
    [
        ({'toolUseResult': {'stdout': ''}}, 'an agent tool-call line'),
        ({'type': 'assistant'}, 'an assistant line'),
        ({'isSidechain': True}, 'a subagent line'),
        ({'at': time.time() - 3600}, 'a stale line, replayed'),
    ],
)
def test_a_pending_approve_grant_is_never_spent_without_the_users_own_line(
    ledger: Path, line: dict[str, object], why: str
) -> None:
    """PLANTED: the pending grant spends only on a human main-thread `!` line within the slack of its time."""
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'g'}])
    fields = dict(line)
    at = cast('float | None', fields.pop('at', None))
    typed(_bash(code), 'sess-r', at=at, **fields)
    taskauthority.approve(ledger, code, 'sess-r')
    with pytest.raises(taskauthority.AuthorityRefused, match='holds no `!` input the user typed'):
        taskauthority.consume(ledger, 'open', 'x', session='sess-r')
    assert why


@pytest.mark.parametrize('session', [None, 'sess-other'])
def test_the_approve_door_refuses_a_session_with_no_transcript(
    ledger: Path, session: str | None, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'g'}])
    if session is not None:
        typed(_bash(code), session)
    with pytest.raises(taskauthority.AuthorityRefused, match='no transcript'):
        taskauthority.approve(ledger, code, 'sess-r')
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'sess-r')
    assert taskauthority.main(['approve', code]) == 1
    assert 'approve refused' in capsys.readouterr().out
    assert _granted(ledger) == []


def _resumed(prompt: str, old: str, new: str) -> str:
    """*prompt* typed MID-TURN in session *new*, resumed from *old*: the harness writes on ``<old>.jsonl``.

    The shape is read off a real transcript (2026-12-05): ``sessionId`` stays the old id, ``session_id`` is the new.
    """
    transcript = taskproof.harness_projects() / 'C--repo' / f'{old}.jsonl'
    transcript.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(time.time(), UTC).isoformat().replace('+00:00', 'Z')
    line = {'type': 'attachment', 'isSidechain': False, 'sessionId': old, 'session_id': new, 'timestamp': stamp,
            'attachment': {'type': 'queued_command', 'prompt': prompt, 'commandMode': 'prompt',
                           'origin': {'kind': 'human'}, 'humanTurn': True}}  # fmt: skip
    with transcript.open('a', encoding='utf-8') as out:
        out.write(json.dumps(line, separators=(',', ':')) + '\n')
    return str(transcript)


def test_a_session_resumed_under_a_new_id_grants_and_spends_from_its_first_transcript(ledger: Path) -> None:
    """Measured 2026-12-05: `approve` typed in session 1cbf808f, resumed from 141a77d8, was refused at apply."""
    code = taskauthority.request(ledger, [{'verb': 'seat', 'slug': 'gaps', 'seat': 'WS5-2'}])
    transcript = _resumed(f'approve {code}', 'old-141a', 'new-1cbf')
    assert taskproof.transcript_of('new-1cbf') == Path(transcript)
    assert taskproof.off_harness(transcript, 'new-1cbf') is None
    assert taskproof.off_harness(transcript, 'stranger') is not None, 'PLANTED CONTROL: another session'
    taskauthority.grant_from_prompt(ledger, f'approve {code}', 'new-1cbf', transcript=transcript)
    assert taskauthority.consume(ledger, 'seat', 'gaps', session='new-1cbf')


def test_the_first_prompt_after_a_resume_records_its_grant_before_its_line_lands(ledger: Path) -> None:
    """Seen 2026-12-05: `approve <code>` typed as the first prompt of a resumed session recorded no grant.

    At the UserPromptSubmit hook the old transcript holds no line of the new id yet (the harness writes the prompt
    around the hook); the recorder took that for a foreign transcript. The spend still proves the line.
    """
    code = taskauthority.request(ledger, [{'verb': 'seat', 'slug': 'gaps', 'seat': 'WS5-2'}])
    transcript = taskproof.harness_projects() / 'C--repo' / 'old-77aa.jsonl'
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text(json.dumps({'type': 'user', 'sessionId': 'old-77aa'}) + '\n', encoding='utf-8')
    payload = {'prompt': f'approve {code}', 'session_id': 'new-88bb', 'transcript_path': str(transcript)}
    assert _hook(json.dumps(payload)) == 0
    assert len(_granted(ledger)) == 1, 'the grant is recorded although no new-id line has landed yet'
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'seat', 'gaps', session='new-88bb', dry_run=True)
    _resumed(f'approve {code}', 'old-77aa', 'new-88bb')  # the line carrying both ids lands after the hook
    assert taskauthority.consume(ledger, 'seat', 'gaps', session='new-88bb')


def test_a_refusal_names_the_transcript_the_live_session_reads(ledger: Path) -> None:
    typed('hello', 'live-s')
    with pytest.raises(taskauthority.AuthorityRefused) as refused:
        taskauthority.consume(ledger, 'open', 'nothing', session='live-s')
    assert "the live session 'live-s' reads the transcript" in str(refused.value)
    assert 'live-s.jsonl' in str(refused.value)
    with pytest.raises(taskauthority.AuthorityRefused, match=r'reads the transcript none \(no .*ghost\.jsonl'):
        taskauthority.consume(ledger, 'open', 'nothing', session='ghost')


def test_a_lock_timeout_at_the_prompt_says_the_request_is_kept(
    ledger: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'g'}])

    def _stuck(*_: object, **__: object) -> None:
        msg = 'the authority store stayed locked 30 s; retry'
        raise TimeoutError(msg)

    monkeypatch.setattr(taskauthority, '_record', _stuck)
    assert _hook(typed_payload(f'approve {code}')) == 0
    said = capsys.readouterr().out
    assert 'still pending' in said
    assert 'types the same prompt again' in said
    assert taskauthority.requested(ledger, code), 'the request is kept'


def test_an_unanswered_request_says_a_mid_turn_approve_is_not_seen(ledger: Path) -> None:
    """A message typed while a turn runs reaches no UserPromptSubmit hook, so its `approve` never recorded a grant."""
    taskauthority.request(ledger, [{'verb': 'open', 'slug': 'midturn', 'goal': 'g'}])
    with pytest.raises(taskauthority.AuthorityRefused) as refused:
        taskauthority.consume(ledger, 'open', 'midturn', session='sess-mid')
    assert 'an approve sent while a turn runs is not seen' in str(refused.value)
    assert 'send it as a fresh prompt after the turn ends' in str(refused.value)


def test_an_approve_with_words_after_it_grants_even_holding_a_lone_surrogate(
    ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """B108, measured 2026-12-19 (code 431332): `approve <code>` followed by Chinese words granted nothing.

    The hook died writing the prompt: ``utf-8 codec can't encode character`` U+DC90 ``in position 50: surrogates not
    allowed`` -- the payload carried a lone surrogate after the code. The same code alone, later, granted.
    PLANTED CONTROL: the grant is spent, so the stored prompt still matches the transcript's line.
    """
    code = taskauthority.request(ledger, [{'verb': 'seat', 'slug': 'gaps', 'seat': 'WS5-2'}])
    prompt = f'approve {code} \u597d\u7684\uff0c\u7ee7\u7eed\udc90'
    assert _hook(typed_payload(prompt, 'sess-b108')) == 0
    assert 'not granted' not in capsys.readouterr().out
    assert len(_granted(ledger)) == 1
    assert taskauthority.consume(ledger, 'seat', 'gaps', session='sess-b108')


def test_a_new_approval_of_an_unspent_code_replaces_a_grant_that_cannot_be_proven(ledger: Path) -> None:
    """2026-12-27: a garbled first prompt left a grant no transcript proves, and the user's clean approval was lost."""
    code = taskauthority.request(ledger, [{'verb': 'seat', 'slug': 'gaps', 'seat': 'BOXSEAT-1'}])
    proof = typed(f'approve {code} \u540c\u610f', 'sess-1')
    garbled = f'approve {code} ' + '\u540c\u610f'.encode().decode('cp1252', 'replace')
    assert taskauthority.grant_from_prompt(ledger, garbled, **proof)
    with pytest.raises(taskauthority.AuthorityRefused, match='holds no message the user typed'):
        taskauthority.consume(ledger, 'seat', 'gaps', session='sess-1')
    clean = taskauthority.grant_from_prompt(ledger, f'approve {code}', **typed(f'approve {code}', 'sess-1'))
    assert clean, 'the second approval grants'
    assert taskauthority.consume(ledger, 'seat', 'gaps', session='sess-1') == clean[0]['id']


def test_one_code_spends_its_item_once_however_often_it_was_approved(ledger: Path) -> None:
    code = taskauthority.request(ledger, [{'verb': 'seat', 'slug': 'gaps', 'seat': 'BOXSEAT-1'}])
    line = f'approve {code}'
    for _ in range(2):
        assert taskauthority.grant_from_prompt(ledger, line, **typed(line, 'sess-1'))
    taskauthority.consume(ledger, 'seat', 'gaps', session='sess-1')
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'seat', 'gaps', session='sess-1')
    assert taskauthority.grant_from_prompt(ledger, line, **typed(line, 'sess-1')) is None, 'a spent code is dead'
