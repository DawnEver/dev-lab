"""THE JUDGE LEARNS FROM ITS MISSED LENSES (user ruling D171): a recorded miss leads the judge's next prompt.

The loop the retired seat first review ran with its verdict's missed lens, moved to the judge: ``forge review missed``
records the lens on the PR, every judge run reads the recorded misses, and its principles payload carries the
family lenses with each missed one first.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from _forge_state import StateForge

from dev_lab.dev import forgereview_bundle, judgelenses
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgereview_declared import Review
from dev_lab.dev.judgelenses import main, record_missed, taught
from dev_lab.dev.principles import payload
from dev_lab.dev.reviewbundle import Bundle
from dev_lab.dev.reviewlenses import MISSED, judge_payload, lenses

NEW = 'NEW LENS: Does it read the lock it writes under? -- taught by #41'


def _pull(forge: StateForge) -> int:
    return forge.add_pull('pr/t/integration', 'integrate/main', sha='a' * 40)


def test_a_recorded_miss_is_read_back_and_recording_it_twice_keeps_one() -> None:
    forge = StateForge()
    number = _pull(forge)
    lens = lenses()[1].name
    assert 'created' in record_missed(forge, number, lens=lens, shown_by='#77')
    assert 'unchanged' in record_missed(forge, number, lens=lens, shown_by='#77')
    record_missed(forge, number, lens=NEW, shown_by='B4')
    assert taught(forge, now=datetime.now(UTC)) == (NEW, lens)  # newest first


def test_a_lens_neither_in_the_table_nor_a_new_lens_line_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    forge = StateForge()
    number = _pull(forge)
    with pytest.raises(ValueError, match='neither a family lens nor a NEW LENS line'):
        record_missed(forge, number, lens='vibes', shown_by='#1')
    assert main(['missed', str(number), '--lens', 'vibes', '--shown-by', '#1'], client=forge) == 2
    assert 'refused' in capsys.readouterr().err


def test_the_judge_payload_carries_every_lens_with_the_missed_ones_first() -> None:
    table = lenses()
    given = judge_payload((table[2].name, NEW))
    rows = given['principles']
    family = payload()['principles']
    assert rows[: len(family)] == family
    lens_rows = rows[len(family) :]
    assert lens_rows[0]['id'] == f'lens/{table[2].name}'
    assert MISSED in lens_rows[0]['statement']
    assert 'read the lock it writes under' in lens_rows[1]['statement']
    assert MISSED in lens_rows[1]['statement']
    assert len(lens_rows) == len(table) + 1  # every table lens once, the new one beside them
    assert all(MISSED not in row['statement'] for row in judge_payload()['principles'])  # PLANTED: none missed


def test_where_the_forge_vets_authors_a_new_lens_text_never_reaches_the_prompt() -> None:
    """GitHub: any account may comment, so only a table lens's NAME is fed to the judge, never free text."""
    forge = StateForge(Forge('github.com', 'o', 'r'))
    number = _pull(forge)
    record_missed(forge, number, lens=NEW, shown_by='#41')
    record_missed(forge, number, lens=lenses()[0].name, shown_by='#41')
    assert taught(forge) == (lenses()[0].name,)


def test_the_judge_run_hands_the_recorded_misses_to_every_judgment(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = _pull(forge)
    record_missed(forge, number, lens=lenses()[0].name, shown_by='#9')
    seen: list[tuple[str, ...]] = []

    def judged(*_a: object, taught: tuple[str, ...] = (), **_k: object) -> str:
        seen.append(tuple(taught))
        return 'nothing to post'

    monkeypatch.setattr(forgereview_bundle, 'forge_integration', lambda _client: 'integrate/main')
    monkeypatch.setattr(forgereview_bundle, 'forge_review', lambda _client, _branch: object())
    monkeypatch.setattr(forgereview_bundle, '_not_the_judge', lambda *_a: None)
    monkeypatch.setattr(forgereview_bundle, '_called_due', lambda *_a: True)
    monkeypatch.setattr(forgereview_bundle, 'reviewed_by', lambda *_a: False)
    monkeypatch.setattr(forgereview_bundle, 'judge_one', judged)
    assert forgereview_bundle.judge_pending(forge, runtimes={}, fetch=lambda _pull, where: where) == ['nothing to post']
    assert seen == [(lenses()[0].name,)]


def test_the_judge_prompt_file_holds_the_judge_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    """The judge's gather is handed :func:`judge_payload` of its misses, the file the review method reads."""
    handed: list[object] = []

    def gather(*_a: object, principles: object = None, **_k: object) -> str:
        handed.append(principles)
        msg = 'stop here'
        raise OSError(msg)

    monkeypatch.setattr(forgereview_bundle, 'gather', gather)
    monkeypatch.setattr(forgereview_bundle, 'command_for', lambda *_a, **_k: ['x'])
    monkeypatch.setattr(forgereview_bundle, 'batch_args', lambda *_a: ())
    monkeypatch.setattr(forgereview_bundle, 'wait_of', lambda _review: timedelta(seconds=1))
    forge = StateForge()
    pull = forge.pr_view(_pull(forge))
    bundle = type('B', (), {'base_sha': 'b' * 40, 'head_sha': pull.head_sha})()
    out = forgereview_bundle._reviewed(
        forge,
        cast('Review', object()),
        pull,
        cast('Bundle', bundle),
        diff='',
        runtimes={},
        run=lambda *_a: '',
        where=Path(),
        taught=(lenses()[3].name,),
    )
    assert 'retried next run' in str(out)
    assert handed == [judge_payload((lenses()[3].name,))]


def test_lenses_new_lists_the_recorded_new_lenses(capsys: pytest.CaptureFixture[str]) -> None:
    forge = StateForge()
    record_missed(forge, _pull(forge), lens=NEW, shown_by='#41')
    assert main(['lenses', '--new'], client=forge) == 0
    assert capsys.readouterr().out.strip() == 'Does it read the lock it writes under? -- taught by #41'
    assert {'missed', 'lenses'} == judgelenses.VERBS
