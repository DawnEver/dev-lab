"""An integration tip verified INCREMENTALLY (user ruling D141): its base, the delta's tests, the posted part."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace

from _forge_fake import git_out, run_git
from lab_commons.outcomes import Conclusion

from dev_lab.dev import increment
from dev_lab.dev.forgerunstate import Run
from dev_lab.dev.forgescope import AWAITING, awaiting_of, longest_of, scoped_files
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.partfacts import Part, parsed

PYPROJECT = '[tool.dev_lab.parts]\noutput = "output/logs"\n'
TEST_A = 'from a import x\n\n\ndef test_x():\n    assert x == 1\n'
TEST_C = 'from c import y\n\n\ndef test_y():\n    assert y == 1\n'


def _commit(root: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding='utf-8')
        run_git(root, 'add', name)
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m', message)
    return git_out(root, 'rev-parse', 'HEAD')


def _history(root: Path) -> tuple[str, str]:
    """A repo of two test files over two modules; ``(the base sha, a tip moving only src/a.py)``."""
    run_git(root, 'init', '-q')
    files = {'pyproject.toml': PYPROJECT, 'src/a.py': 'x = 1\n', 'src/c.py': 'y = 1\n'}
    base = _commit(root, {**files, 'tests/test_a.py': TEST_A, 'tests/test_c.py': TEST_C}, 'base')
    return base, _commit(root, {'src/a.py': 'x = 1  # moved\n'}, 'tip')


def test_the_delta_since_the_base_selects_only_the_tests_it_reaches(tmp_path: Path) -> None:
    """The affected set is the test files whose footprint meets ``git diff base tip``.

    PLANTED CONTROLS: a change to an input in every footprint (``pyproject.toml``) widens to FULL (``None``), and so
    does a base that is no ancestor.
    """
    base, tip = _history(tmp_path)
    assert increment.affected(tmp_path, base, tip) == frozenset({'tests/test_a.py'})
    widened = _commit(tmp_path, {'pyproject.toml': PYPROJECT + '# toolchain moved\n'}, 'pyproject')
    assert increment.affected(tmp_path, tip, widened) is None, 'CONTROL: an everything input runs the full suite'
    assert increment.affected(tmp_path, tip, base) is None, 'CONTROL: no ancestry is doubt'


def test_the_base_is_the_nearest_first_parent_that_stands_pass(tmp_path: Path) -> None:
    """PLANTED CONTROL: with no first parent standing PASS there is no base, so the tip runs FULL."""
    base, tip = _history(tmp_path)
    middle = _commit(tmp_path, {'src/c.py': 'y = 1  # moved\n'}, 'middle')
    head = _commit(tmp_path, {'src/a.py': 'x = 1  # again\n'}, 'head')
    passing = {base, tip}
    judge = lambda sha: increment.Verdict(Conclusion.PASS if sha in passing else Conclusion.INCONCLUSIVE)  # noqa: E731
    assert increment.base_of(tmp_path, None, head, judge=judge) == tip  # type: ignore[arg-type]
    assert middle not in passing
    assert increment.base_of(tmp_path, None, head, judge=lambda _: increment.Verdict(Conclusion.FAIL)) is None  # type: ignore[arg-type]


def test_an_integration_run_naming_a_base_submits_only_the_delta(tmp_path: Path) -> None:
    """``scoped_files`` of a run with a base is the delta's reach. PLANTED CONTROL: no base, a FULL run: everything."""
    base, tip = _history(tmp_path)
    run = SimpleNamespace(sha=tip, base=base, scope='full')
    assert scoped_files(tmp_path, run) == frozenset({'tests/test_a.py'})  # type: ignore[arg-type]
    assert scoped_files(tmp_path, SimpleNamespace(sha=tip, base='', scope='full')) is None  # type: ignore[arg-type]


def test_the_posted_part_cites_its_base_and_reads_back() -> None:
    """The description names ``base=<sha12>`` beside the count it ran; a part without one reads back without."""
    part = Part(platform='base', scope='incremental', result=Conclusion.PASS, ran=7, env='0123abcd', base='a' * 40)
    said = part.description()
    assert said == 'scope=incremental ran=7 hands=- env=0123abcd base=aaaaaaaaaaaa'
    back = parsed(CommitStatus(context='tests/base', state='success', description=said, url=''))
    assert back is not None
    assert (back.base, back.scope, back.ran) == ('a' * 12, 'incremental', 7)
    plain = Part(platform='base', scope='full', result=Conclusion.PASS, ran=7).description()
    assert parsed(CommitStatus(context='tests/base', state='success', description=plain, url='')).base == ''  # type: ignore[union-attr]


def test_only_a_pr_heads_run_sets_the_long_tests_aside() -> None:
    def run(scope: str) -> Run:
        return Run(repo_url='u', sha='a' * 40, ref='r', collect='', output='', owner='', scope=scope)

    assert awaiting_of(run('incremental')) == AWAITING
    assert awaiting_of(run('full')) == (), 'what a promotion reads, a full request and the full label run them'
    assert longest_of(run('incremental')) == 900, 'no test of a PR head runs longer than the ones it leaves out'
    assert longest_of(run('full')) is None, 'PLANTED CONTROL: a full run keeps the declared ceiling'
    assert longest_of(dataclasses.replace(run('incremental'), platform='cargo')) is None, 'a crate is no one test'


def test_a_part_with_tests_left_awaiting_never_stands_for_a_promotion() -> None:
    part = Part(platform='base', scope='full', result=Conclusion.PASS, ran=7, env='0123abcd', awaiting=21)
    said = part.description()
    assert said == 'scope=full ran=7 hands=- env=0123abcd awaiting=21'
    assert parsed(CommitStatus('tests/base', 'success', said, 'u')) == part
    why = increment._unasked('a' * 40, part)
    assert '21 long test(s) without an answer' in why
    assert 'forge request full' in why
