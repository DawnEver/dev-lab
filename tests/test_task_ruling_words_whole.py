"""THE USER'S WORDS STAY WHOLE: a ruling in Chinese verifies as typed, and a mangled reason is refused, never stored.

Measured 2026-12-06 (toolchain D137, v1-migration D561-D564): a ``--reason`` of twelve CJK characters (the
``_REASON`` below) failed against a prompt holding exactly that, because a CJK run with no spaces counted as ONE
word (so it verified only as a whole prompt) and the word-character boundary refused a phrase inside a CJK
sentence. The ``"????"`` seen on the console was the cp1252 VIEW of the line (``lab_commons.log.emit``
replaces), not the journal. Words are compared after NFKC (full-width forms) and whitespace collapse on both sides;
a CJK run counts one word per two characters; a reason carrying U+FFFD or a ``??`` run the transcript lacks refuses,
naming ``--reason-file``.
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
#: The ruling's reason, written as escapes (NO-CJK-IN-TRACKED-SOURCE).
_REASON = '\u7c7b\u578b\u9519\u8bef\u4e0a\u9650\u6309\u5e73\u53f0\u5206\u522b\u8bb0\u5f55'
_PROMPT = '\u6211\u91cd\u590d\u8fc7\u65e0\u6570\u904d\u4e86\uff01 ' + _REASON + ' 10 \u540c\u610f'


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
    assert 'D1 ratified' in task.ratify(
        _SLUG,
        1,
        reason='\u7c7b\u578b\u9519\u8bef\u4e0a\u9650\u6309\u5e73\u53f0\u5206\u522b\u8bb0\u5f55',
        session='sess',
        date=_DAY,
    )
    assert 'user words: "\u7c7b\u578b\u9519\u8bef\u4e0a\u9650\u6309\u5e73\u53f0\u5206\u522b\u8bb0\u5f55"' in _journal(
        ledger
    )


@pytest.mark.parametrize('words', ['\u540c\u610f', '1 \u540c\u610f', '\u6279\u51c6'])
def test_a_short_cjk_reason_still_verifies_only_as_a_whole_prompt(ledger: Path, words: str) -> None:
    del ledger
    typed('\u6211\u4e0d\u540c\u610f\uff0c1 \u540c\u610f\u5417\uff1f\u4e0d\u6279\u51c6', 'sess', at=_AT)
    with pytest.raises(taskproof.Unsaid, match='verify only as a whole prompt'):
        taskproof.user_said(words)
    typed(words, 'sess', at=_AT)
    assert taskproof.user_said(words).session == 'sess'


def test_full_width_forms_and_spacing_compare_alike_on_both_sides(ledger: Path) -> None:
    del ledger
    typed(
        '\u540c\u610f\uff0c\u6309 A \u65b9\u6848\uff08\u63a8\u8350\uff09\u6267\u884c\u3000\u5373\u53ef', 'sess', at=_AT
    )
    assert (
        taskproof.user_said('\u540c\u610f,\u6309 A \u65b9\u6848(\u63a8\u8350)\u6267\u884c \u5373\u53ef').session
        == 'sess'
    )
    typed('\uff2f\uff2b \uff47\uff4f \uff41\uff48\uff45\uff41\uff44 now', 'sess', at=_AT)
    assert taskproof.user_said('OK go ahead').session == 'sess'


def test_a_latin_phrase_keeps_its_word_boundary(ledger: Path) -> None:
    del ledger
    typed('take option AB over the rest', 'sess', at=_AT)
    with pytest.raises(taskproof.Unsaid):
        taskproof.user_said('take option A')


@pytest.mark.parametrize('mangled', ['????? ?? ???', '2 ?? ???????', 'ok �� go ahead'])
def test_a_mangled_reason_is_refused_naming_the_file_door(ledger: Path, mangled: str) -> None:
    typed('2 \u53ef\u4ee5 \u52a0\u8fd9\u4e2a\u529f\u80fd\u770b\u770b', 'sess', at=_AT)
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
    words.write_text(
        '\u7c7b\u578b\u9519\u8bef\u4e0a\u9650\u6309\u5e73\u53f0\u5206\u522b\u8bb0\u5f55\n', encoding='utf-8'
    )
    argv = ['--task', _SLUG, 'ratify', 'D1', '--reason-file', str(words), '--session', 'sess']
    assert task.main(argv, cwd=work) == 0
    assert 'user words: "\u7c7b\u578b\u9519\u8bef\u4e0a\u9650\u6309\u5e73\u53f0\u5206\u522b\u8bb0\u5f55"' in _journal(
        ledger
    )
    monkeypatch.setattr(
        'sys.stdin',
        io.TextIOWrapper(io.BytesIO('\u6211\u91cd\u590d\u8fc7\u65e0\u6570\u904d\u4e86'.encode()), encoding='utf-8'),
    )
    assert task.main(['--task', _SLUG, 'decide', 'per platform', '--reason-file', '-'], cwd=work) == 0
    assert 'user words: "\u6211\u91cd\u590d\u8fc7\u65e0\u6570\u904d\u4e86"' in _journal(ledger)


def test_reason_and_reason_file_together_are_refused(ledger: Path, tmp_path: Path) -> None:
    del ledger
    words = tmp_path / 'w.txt'
    words.write_text('x', encoding='utf-8')
    with pytest.raises(SystemExit):
        task.main(['--task', _SLUG, 'decide', 'x', '--reason', 'x', '--reason-file', str(words)], cwd=tmp_path)
