"""`dev_lab.dev.judges`: a targeted verify adds the structural tests that judge the changed paths."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import judges, verify

ROOT = Path(__file__).resolve().parents[1]


def test_a_pinned_src_module_adds_size_alarm_supersede_and_surface() -> None:
    added = judges.judged_by(ROOT, ['src/dev_lab/dev/verify.py'])
    for test in ('test_arch_module_size_alarm.py', 'test_dev_supersede.py', 'test_arch_public_surface.py'):
        assert f'tests/{test}' in added


def test_a_test_file_alone_adds_only_the_suppression_and_encoding_scans() -> None:
    added = judges.judged_by(ROOT, ['tests/test_dev_verify.py'])
    assert set(added) == {
        'tests/test_arch_suppressions_are_a_named_set.py',
        'tests/test_arch_text_subprocess_declares_encoding.py',
    }


def test_a_test_already_named_is_not_added_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(judges, 'changed_paths', lambda _root, _range: ['tests/test_dev_verify.py'])
    added = judges.judging(ROOT, ('tests/test_arch_suppressions_are_a_named_set.py::test_x',))
    assert added == ('tests/test_arch_text_subprocess_declares_encoding.py',)


def test_every_declared_judge_exists() -> None:
    assert [test for test, _ in judges.JUDGES if not (ROOT / test).is_file()] == []


@pytest.mark.parametrize(('only', 'expected'), [(False, True), (True, False)])
def test_only_adds_nothing(monkeypatch: pytest.MonkeyPatch, *, only: bool, expected: bool) -> None:
    seen: list[tuple[str, ...]] = []

    def stop(_root: Path, _part: str, arguments: tuple[str, ...], **_: object) -> tuple[str, dict[str, str]]:
        seen.append(arguments)
        raise SystemExit(0)

    monkeypatch.setattr(judges, 'judging', lambda _root, _asked: ('tests/test_arch_public_surface.py',))
    monkeypatch.setattr(verify, '_outside', stop)
    with pytest.raises(SystemExit):
        verify._main([*(['--only'] if only else []), '--', 'tests/test_dev_judges.py'])
    assert ('tests/test_arch_public_surface.py' in seen[0]) is expected
