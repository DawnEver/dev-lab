"""THE USER'S WORDS STAY WHOLE: a ruling in Chinese verifies as typed, and a mangled reason is refused, never stored.

Measured 2026-12-06 (toolchain D137, v1-migration D561-D564): ``--reason "类型错误上限按平台分别记录"`` failed against a
prompt holding exactly that, because a CJK run with no spaces counted as ONE word (so it verified only as a whole
prompt) and the word-character boundary refused a phrase inside a CJK sentence. The ``"????"`` seen on the console was
the cp1252 VIEW of the line (``lab_commons.log.emit`` replaces), not the journal. Words are compared after NFKC
(full-width forms) and whitespace collapse on both sides; a CJK run counts one word per two characters; a reason
carrying U+FFFD or a ``??`` run the transcript lacks refuses, naming ``--reason-file``.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger, typed

from dev_lab.dev import task, taskproof
from dev_lab.dev._task_io import TaskRefused

_DAY = '2026-12-06'
_AT = datetime(2026, 12, 6, 11, 0, tzinfo=UTC).timestamp()
_SLUG = 'toolchain'
_PROMPT = '我重复过无数遍了\uff01 类型错误上限按平台分别记录 10 同意'


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ('GIT_AUTHOR_NAME', 'GIT_COMMITTER_NAME'):
        monkeypatch.setenv(key, 't')
    for key in ('GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_EMAIL'):
        monkeypatch.setenv(key, 't@x')
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'sess')
    root = plant_ledger()
    open_task(root, _SLUG)
    (root / _SLUG / 'JOURNAL.md').write_text(
        '- 2026-12-06 D1: the types ratchet counts per platform\n', encoding='utf-8'
    )
    return root


def _journal(root: Path) -> str:
    return (root / _SLUG / 'JOURNAL.md').read_text(encoding='utf-8')


def test_a_cjk_phrase_of_a_longer_prompt_verifies(ledger: Path) -> None:
    typed(_PROMPT, 'sess', at=_AT)
    assert 'D1 ratified' in task.ratify(_SLUG, 1, reason='类型错误上限按平台分别记录', session='sess', date=_DAY)
    assert 'user words: "类型错误上限按平台分别记录"' in _journal(ledger)


@pytest.mark.parametrize('words', ['同意', '1 同意', '批准'])
def test_a_short_cjk_reason_still_verifies_only_as_a_whole_prompt(ledger: Path, words: str) -> None:
    del ledger
    typed('我不同意\uff0c1 同意吗\uff1f不批准', 'sess', at=_AT)
    with pytest.raises(taskproof.Unsaid, match='verify only as a whole prompt'):
        taskproof.user_said(words)
    typed(words, 'sess', at=_AT)
    assert taskproof.user_said(words).session == 'sess'


def test_full_width_forms_and_spacing_compare_alike_on_both_sides(ledger: Path) -> None:
    del ledger
    typed('同意\uff0c按 A 方案\uff08推荐\uff09执行\u3000即可', 'sess', at=_AT)
    assert taskproof.user_said('同意,按 A 方案(推荐)执行 即可').session == 'sess'
    typed('\uff2f\uff2b \uff47\uff4f \uff41\uff48\uff45\uff41\uff44 now', 'sess', at=_AT)
    assert taskproof.user_said('OK go ahead').session == 'sess'


def test_a_latin_phrase_keeps_its_word_boundary(ledger: Path) -> None:
    del ledger
    typed('take option AB over the rest', 'sess', at=_AT)
    with pytest.raises(taskproof.Unsaid):
        taskproof.user_said('take option A')


@pytest.mark.parametrize('mangled', ['????? ?? ???', '2 ?? ???????', 'ok �� go ahead'])
def test_a_mangled_reason_is_refused_naming_the_file_door(ledger: Path, mangled: str) -> None:
    typed('2 可以 加这个功能看看', 'sess', at=_AT)
    before = _journal(ledger)
    with pytest.raises(TaskRefused, match='--reason-file'):
        task.decide(_SLUG, 'a landing pause flag', reason=mangled, date=_DAY)
    with pytest.raises(TaskRefused, match='--reason-file'):
        task.ratify(_SLUG, 1, reason=mangled, session='sess', date=_DAY)
    assert _journal(ledger) == before


def test_question_marks_the_user_typed_are_their_words(ledger: Path) -> None:
    typed('really?? fine, ship it today', 'sess', at=_AT)
    line = task.decide(_SLUG, 'ship', reason='really?? fine, ship it', date=_DAY)
    assert '(user, 2026-12-06, session sess)' in line
    assert 'D2' in _journal(ledger)


def test_the_cli_reads_the_reason_from_a_utf8_file_or_stdin(
    ledger: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    typed(_PROMPT, 'sess', at=_AT)
    work = tmp_path / 'work'
    work.mkdir()
    words = tmp_path / 'words.txt'
    words.write_text('类型错误上限按平台分别记录\n', encoding='utf-8')
    argv = ['--task', _SLUG, 'ratify', 'D1', '--reason-file', str(words), '--session', 'sess']
    assert task.main(argv, cwd=work) == 0
    assert 'user words: "类型错误上限按平台分别记录"' in _journal(ledger)
    monkeypatch.setattr('sys.stdin', io.TextIOWrapper(io.BytesIO('我重复过无数遍了'.encode()), encoding='utf-8'))
    assert task.main(['--task', _SLUG, 'decide', 'per platform', '--reason-file', '-'], cwd=work) == 0
    assert 'user words: "我重复过无数遍了"' in _journal(ledger)


def test_reason_and_reason_file_together_are_refused(ledger: Path, tmp_path: Path) -> None:
    del ledger
    words = tmp_path / 'w.txt'
    words.write_text('x', encoding='utf-8')
    with pytest.raises(SystemExit):
        task.main(['--task', _SLUG, 'decide', 'x', '--reason', 'x', '--reason-file', str(words)], cwd=tmp_path)
