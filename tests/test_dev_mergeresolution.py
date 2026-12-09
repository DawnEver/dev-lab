"""MERGE-RESOLUTION-DECLARED: every conflicted file of a merge is declared once, ``<path>: <class> -- <why>``."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import mergeresolution
from dev_lab.dev.mergeresolution import CLASSES, GROUNDS, UNCLASSED, conflicted, undeclared, ungrounded
from dev_lab.dev.principles import PRINCIPLES, Principle

_GIT = shutil.which('git') or 'git'


def test_the_classes_are_the_resolution_principles() -> None:
    assert (
        frozenset(
            {
                'newer-structure',
                'simpler-side',
                'one-source',
                'deleted-as-baggage',
                'renamed-to-reality',
                'both-needed',
                'kept-capability',
            }
        )
        == CLASSES
    )


def test_every_class_is_grounded_in_a_principle_and_every_principle_is_placed() -> None:
    """The class->principle map is DATA: every grounded id is a family principle, every principle is placed."""
    assert set(GROUNDS) == CLASSES
    assert ungrounded() == ()


def test_a_moved_thing_and_a_detour_ground_their_classes() -> None:
    """2026-11-25: a resolution ports content to its owner (never a pointer back), and drops a hop adding nothing."""
    assert 'everything-in-its-place' in GROUNDS['newer-structure']
    assert 'no-detour' in GROUNDS['simpler-side']


def test_a_principle_no_class_or_reason_places_is_refused() -> None:
    """PLANTED CONTROLS: an unplaced principle, a ground naming no principle, a placement with no reason."""
    planted = (*PRINCIPLES, Principle('planted-principle', 'Planted', 'A principle nobody maps.'))
    assert ungrounded(principles=planted) == (
        'planted-principle: no resolution class is grounded in it and UNCLASSED gives no reason',
    )
    bad = {**GROUNDS, 'newer-structure': ('no-such-principle',)}
    assert 'newer-structure: grounded in unknown principle no-such-principle' in ungrounded(grounds=bad)
    empty = {**UNCLASSED, 'layered-decoupling': ' '}
    assert 'layered-decoupling: placed in UNCLASSED with no reason' in ungrounded(unclassed=empty)
    both = {**UNCLASSED, 'occams-razor': 'claimed twice'}
    assert 'occams-razor: both grounds a class and is UNCLASSED -- pick one' in ungrounded(unclassed=both)


def test_the_refusal_names_each_class_with_the_principle_that_decides_it() -> None:
    (line,) = undeclared(('src/a.py',), 'src/a.py: mine -- y\n')
    assert 'kept-capability (keep-valuable-options)' in line
    assert 'one-source (single-source-of-truth)' in line


def test_every_conflicted_file_declared_once_with_a_class_passes() -> None:
    message = (
        'chore(merge): lane into integrate/main\n\n'
        'src/a.py: newer-structure -- rows moved into the derived table\n'
        'src/b.py: one-source -- the two copies of the table are one\n'
        'Merged-Branch: lane\n'
    )
    assert undeclared(('src/a.py', 'src/b.py'), message) == ()
    assert undeclared((), 'chore(merge): clean\n\nMerged-Branch: lane\n') == ()


def test_each_way_a_declaration_fails_is_refused_by_name() -> None:
    """PLANTED CONTROLS: missing, twice, unknown class, any class without its why, and an over-claim."""
    missing = undeclared(('src/a.py',), 'merge\n')
    assert len(missing) == 1
    assert missing[0].startswith('src/a.py: not declared')
    twice = 'src/a.py: simpler-side -- x\nsrc/a.py: deleted-as-baggage -- y\n'
    assert any('declared 2 times' in line for line in undeclared(('src/a.py',), twice))
    assert any('not a resolution class' in line for line in undeclared(('src/a.py',), 'src/a.py: mine -- y\n'))
    for cls in sorted(CLASSES):
        assert any('needs its why' in line for line in undeclared(('src/a.py',), f'src/a.py: {cls}\n')), cls
        assert undeclared(('src/a.py',), f'src/a.py: {cls} -- the first-principles reason\n') == (), cls
    over = undeclared((), 'src/z.py: simpler-side -- claimed\n')
    assert over == ('src/z.py: declared, but the parents do not conflict on it -- delete the line',)


def _git(root: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=check)
    return done.stdout.strip()


def _commit(root: Path, files: dict[str, str], message: str) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding='utf-8')
    _git(root, 'add', *files)
    _git(root, 'commit', '-q', '-m', message)


@pytest.fixture
def conflicting(tmp_path: Path) -> Path:
    """A merge in progress whose parents conflict on ``src/a.py`` and merge ``src/c.py`` cleanly."""
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _commit(tmp_path, {'src/a.py': 'X = 1\n', 'src/c.py': 'C = 1\n'}, 'base')
    _git(tmp_path, 'checkout', '-q', '-b', 'lane')
    _commit(tmp_path, {'src/a.py': 'X = 2\n', 'src/c.py': 'C = 2\n'}, 'lane')
    _git(tmp_path, 'checkout', '-q', 'main')
    _commit(tmp_path, {'src/a.py': 'X = 3\n'}, 'main')
    _git(tmp_path, 'merge', '-q', '--no-commit', 'lane', check=False)
    (tmp_path / 'src/a.py').write_text('X = 3\n', encoding='utf-8')
    _git(tmp_path, 'add', 'src/a.py')
    return tmp_path


def test_the_conflicted_set_is_recomputed_from_the_parents_trees(conflicting: Path) -> None:
    assert conflicted(conflicting, ('HEAD', 'lane')) == ('src/a.py',)
    assert conflicted(conflicting, ('HEAD', 'HEAD~1')) == ()


def test_the_commit_msg_hook_refuses_an_undeclared_conflict_and_passes_a_declared_one(
    conflicting: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(conflicting)
    message = conflicting / 'MSG'
    message.write_text('merge lane\n\nsrc/c.py: simpler-side -- claimed, but c merged clean\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 1
    err = capsys.readouterr().err
    assert 'src/a.py: not declared' in err
    assert 'src/c.py: declared, but the parents do not conflict' in err
    message.write_text('merge lane\n\nsrc/a.py: simpler-side -- main holds the newer X\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 0, capsys.readouterr().err


def test_every_merge_a_head_adds_is_judged_and_only_the_undeclared_ones_are_named(conflicting: Path) -> None:
    """The range form: a plain commit and a declared merge pass; the undeclared merge is named by sha."""
    _git(conflicting, 'commit', '-q', '-m', 'merge lane\n\nsrc/a.py: simpler-side -- main holds the newer X')
    _commit(conflicting, {'src/d.py': 'D = 1\n'}, 'plain')
    _git(conflicting, 'checkout', '-q', 'lane')
    _commit(conflicting, {'src/a.py': 'X = 4\n'}, 'lane again')
    _git(conflicting, 'checkout', '-q', 'main')
    _git(conflicting, 'merge', '-q', '-s', 'ours', '-m', 'merge lane again', 'lane')
    head = _git(conflicting, 'rev-parse', 'HEAD')
    ((sha, problems),) = mergeresolution.unresolved(conflicting, 'main~3', 'HEAD')
    assert sha == head
    assert problems[0].startswith('src/a.py: not declared')
    assert mergeresolution.unresolved(conflicting, 'HEAD', 'HEAD') == ()


def test_a_retired_branches_own_merge_is_its_history_and_the_retire_is_still_judged(conflicting: Path) -> None:
    """A retired branch's own undeclared merge is exempt; the retire merge and a normal head are still judged.

    A retire (``-s ours``) must keep the retired head's sha, so a merge INSIDE that branch cannot be redone. The
    retire merge itself still declares, and the same merge reached as a normal head is refused (planted control).
    """
    _git(conflicting, 'merge', '--abort')
    _git(conflicting, 'checkout', '-q', '-b', 'old', 'lane')
    _git(conflicting, 'merge', '-q', '-s', 'ours', '-m', 'old merged main, undeclared', 'main')
    inner = _git(conflicting, 'rev-parse', 'HEAD')
    _git(conflicting, 'checkout', '-q', 'main')
    _commit(conflicting, {'src/a.py': 'X = 5\n'}, 'main moves')
    _git(conflicting, 'checkout', '-q', '-b', 'retire')
    declared = 'retire old\n\nsrc/a.py: deleted-as-baggage -- superseded by main'
    _git(conflicting, 'merge', '-q', '-s', 'ours', '-m', declared, 'old')
    assert mergeresolution.unresolved(conflicting, 'main', 'retire') == ()
    _git(conflicting, 'checkout', '-q', '-b', 'undeclared-retire', 'main')
    _git(conflicting, 'merge', '-q', '-s', 'ours', '-m', 'retire old, undeclared', 'old')
    ((sha, _),) = mergeresolution.unresolved(conflicting, 'main', 'undeclared-retire')
    assert sha == _git(conflicting, 'rev-parse', 'HEAD')
    ((sha, problems),) = mergeresolution.unresolved(conflicting, 'main', 'old')
    assert sha == inner
    assert problems[0].startswith('src/a.py: not declared')


def test_a_plain_commit_is_not_judged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _git(tmp_path, 'init', '-q', '-b', 'main')
    monkeypatch.chdir(tmp_path)
    message = tmp_path / 'MSG'
    message.write_text('feat: x\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 0


@pytest.mark.parametrize('strategy', [('-s', 'ours'), ('-X', 'ours'), ('-X', 'theirs')])
def test_a_strategy_that_picks_a_side_still_declares_the_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, strategy: tuple[str, str]
) -> None:
    """THE RECOMPUTATION IS STRATEGY-BLIND ON PURPOSE: ``-s ours`` and ``-X ours|theirs`` pick a side silently.

    That silent pick is the unreviewed resolution this rule exists for, so the parents' conflict is still
    declared even though the merge itself stopped on nothing.
    """
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _commit(tmp_path, {'src/a.py': 'X = 1\n'}, 'base')
    _git(tmp_path, 'checkout', '-q', '-b', 'lane')
    _commit(tmp_path, {'src/a.py': 'X = 2\n'}, 'lane')
    _git(tmp_path, 'checkout', '-q', 'main')
    _commit(tmp_path, {'src/a.py': 'X = 3\n'}, 'main')
    _git(tmp_path, 'merge', '-q', '--no-commit', *strategy, 'lane')
    monkeypatch.chdir(tmp_path)
    message = tmp_path / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 1
    message.write_text('merge lane\n\nsrc/a.py: simpler-side -- the strategy kept one side\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 0


def test_a_failure_to_compute_is_refused_under_its_own_header(
    conflicting: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A timeout is a refusal that says the set could not be computed, never 'not declared'."""

    def hang(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd=_GIT, timeout=1)

    monkeypatch.chdir(conflicting)
    monkeypatch.setattr(mergeresolution, 'conflicted', hang)
    message = conflicting / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 1
    err = capsys.readouterr().err
    assert 'could not compute' in err
    assert 'not declared' not in err


def test_an_ours_merge_of_an_unrelated_history_is_judged_by_its_declaration(tmp_path: Path) -> None:
    """A discard (``-s ours``) of a history with NO merge base is judged like any merge, never refused uncomputed.

    With no base every file both roots hold with different content is git's own add/add conflict, so that is the
    set the declaration answers; a file only the discarded side holds merges clean and is no conflict. Planted
    control: the same merge undeclared is refused naming the file, and an over-claimed clean file is refused too.
    """
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _commit(tmp_path, {'src/a.py': 'X = 1\n', 'src/same.py': 'S = 1\n'}, 'restarted main')
    _git(tmp_path, 'checkout', '-q', '--orphan', 'handover')
    _git(tmp_path, 'rm', '-rq', '--cached', '.')
    _commit(tmp_path, {'src/a.py': 'X = 0\n', 'src/same.py': 'S = 1\n', 'src/old.py': 'O = 1\n'}, 'pre-release')
    _git(tmp_path, 'checkout', '-q', '-f', 'main')
    base = _git(tmp_path, 'rev-parse', 'HEAD')
    assert conflicted(tmp_path, ('main', 'handover')) == ('src/a.py',)
    undeclared_msg = 'discard handover\n\nsrc/old.py: deleted-as-baggage -- retired on main'
    _git(tmp_path, 'merge', '-q', '-s', 'ours', '--allow-unrelated-histories', '-m', undeclared_msg, 'handover')
    ((_sha, problems),) = mergeresolution.unresolved(tmp_path, base, 'HEAD')
    assert problems[0].startswith('src/a.py: not declared')
    assert any(p.startswith('src/old.py: declared, but the parents do not conflict') for p in problems)
    _git(tmp_path, 'reset', '-q', '--hard', base)
    declared = 'discard handover\n\nsrc/a.py: deleted-as-baggage -- the pre-release X, superseded by main'
    _git(tmp_path, 'merge', '-q', '-s', 'ours', '--allow-unrelated-histories', '-m', declared, 'handover')
    assert mergeresolution.unresolved(tmp_path, base, 'HEAD') == ()


def test_the_refusal_ends_with_ready_to_paste_lines_that_pass_once_filled(
    conflicting: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(conflicting)
    message = conflicting / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 1
    err = capsys.readouterr().err
    _, marker, block = err.partition(mergeresolution.PASTE_HEADER)
    assert marker, err
    pasted = block.strip().splitlines()
    assert pasted == ['src/a.py: <class> -- <why>']
    filled = [line.replace('<class>', 'simpler-side').replace('<why>', 'main holds the newer X') for line in pasted]
    message.write_text('merge lane\n\n' + '\n'.join(filled) + '\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 0, capsys.readouterr().err


def test_the_refusal_line_a_summarizer_keeps_names_the_format_and_every_class(
    conflicting: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Netverb quotes only a hook's Remedy/Door lines; the class list lived on the problem lines and was dropped."""
    from dev_lab.dev import netverb  # noqa: PLC0415 -- the summarizer whose filter this pins

    monkeypatch.chdir(conflicting)
    message = conflicting / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 1
    kept = [line for line in capsys.readouterr().err.splitlines() if netverb._HOOK_LINE.match(line.strip())]
    assert kept, 'no line survives the summary'
    said = ' | '.join(kept)
    assert '<path>: <class> -- <why>' in said, said
    assert all(cls in said for cls in CLASSES), said


def test_the_remedy_keeps_the_lines_in_merge_msg_so_one_retry_command_survives_a_later_abort(
    conflicting: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """#1737 item 3: lines typed into ``-m`` are lost when a pre-commit row aborts; MERGE_MSG keeps them."""
    monkeypatch.chdir(conflicting)
    message = conflicting / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeresolution.main([str(message)]) == 1
    said = capsys.readouterr().err
    assert 'MERGE_MSG' in said
    assert 'git commit --no-edit' in said
