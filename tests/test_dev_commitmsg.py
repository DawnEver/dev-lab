"""The family's conventional-commit message check (dev_lab.dev.commitmsg), with a planted negative per shape."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import commitmsg
from dev_lab.dev.commitmsg import DEFAULT_PREFIXES, TYPES, refusal


@pytest.mark.parametrize(
    'message',
    [
        'feat: add a thing',
        'fix(euclid): mend the ring',
        'refactor(dev)!: break the surface',
        'feat!: break it',
        'chore(merge): lane into integrate/main\n\nbody line\n\nClaude-Session: x',
        'docs: subject\n',
        *(f'{kind}: subject' for kind in TYPES),
    ],
)
def test_a_conventional_message_passes(message: str) -> None:
    assert refusal(message) is None


@pytest.mark.parametrize(
    'message',
    [
        'data(femm): not a type',
        'Feat: capitalized type',
        'feat:no space',
        'feat(): empty scope',
        'feat(a b): spaced scope',
        'feat: ',
        'add a thing',
        'wip: checkpoint',
        'wip',
        'rem(x): y',
        'data(x): y',
        'Pull request #3 from a web UI',
        'feat: subject\nbody glued to the subject',
    ],
)
def test_planted_an_off_format_message_is_REFUSED(message: str) -> None:
    """PLANTED CONTROL: the checker can say no, and names the expected shape when it does."""
    said = refusal(message)
    assert said is not None
    assert 'type(scope)!: subject' in said


def test_a_refused_prefix_lists_every_allowed_type_and_gives_an_example() -> None:
    """The wall teaches: every allowed type from TYPES, and a worked example built from the subject."""
    said = refusal('data(femm): add the stator table')
    assert said is not None
    assert all(kind in said for kind in TYPES)
    assert "e.g. 'feat(femm): add the stator table'" in said
    assert "e.g. 'feat(scope): add a thing'" in (refusal('add a thing') or '')


@pytest.mark.parametrize('subject', ['merge: sync origin/main into the lane', 'merge(lane): sync origin/main'])
def test_a_refused_merge_subject_gets_the_merge_commit_example(subject: str) -> None:
    """#1737 item 2: a hand-titled merge commit is shown the family's merge form, ``chore(merge): ...``."""
    said = refusal(subject)
    assert said is not None
    assert "e.g. 'chore(merge): sync origin/main" in said


@pytest.mark.parametrize(
    'message',
    ['Merge branch x into y', 'Revert "feat: x"', 'fixup! feat: x', 'squash! x', 'amend! x'],
)
def test_the_git_generated_prefixes_pass_whatever_follows(message: str) -> None:
    assert refusal(message) is None


def test_the_prefixes_are_only_what_git_itself_writes() -> None:
    assert DEFAULT_PREFIXES == ('Merge', 'Revert', 'fixup!', 'squash!', 'amend!')


def test_a_repo_CANNOT_add_a_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """User ruling 2026-11-05: the retired ``allowed_prefixes`` option is gone -- declaring it widens nothing."""
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.dev_lab.commit_msg]' + chr(10) + 'allowed_prefixes = ["wip", "rem(", "data("]' + chr(10),
        encoding='utf-8',
    )
    monkeypatch.chdir(tmp_path)
    with pytest.raises(AttributeError):
        _ = commitmsg.declared_prefixes  # the retired reader is gone
    for message in ('wip checkpoint', 'rem(x): y', 'data(x): y'):
        assert commitmsg.main(['--message', message]) == 1, message


def _file(tmp_path: Path, text: str) -> str:
    path = tmp_path / 'COMMIT_EDITMSG'
    path.write_text(text, encoding='utf-8')
    return str(path)


def test_a_commit_msg_file_ignores_comments_and_the_scissors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    text = '# a comment\nfeat: x\n# ------------------------ >8 ------------------------\nnot: judged at all\n'
    assert commitmsg.main(['--commit-msg-file', _file(tmp_path, text)]) == 0


@pytest.mark.parametrize('text', ['', '\n\n', '# only a comment\n'])
def test_an_EMPTY_message_is_refused_since_later_rows_stamp_trailers_onto_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    """Git's own abort never fires: the stamp rows after this one add trailers, so a trailers-only commit lands."""
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--commit-msg-file', _file(tmp_path, text)]) == 1
    assert 'no subject before the trailers' in capsys.readouterr().out


def test_a_TRAILERS_ONLY_message_is_refused() -> None:
    assert commitmsg.refusal('Forge-Host: host-a\nLab-Session: claude:x') is not None


def test_planted_an_off_format_file_fails_with_the_refusal_LAST(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The forge merge decision quotes the last line said, so the refusal is that line."""
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--commit-msg-file', _file(tmp_path, 'data(x): y\n')]) == 1
    said = capsys.readouterr()
    assert (said.out + said.err).strip().splitlines()[-1].startswith('[commit-msg] refused')


def test_message_flag_judges_one_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--message', 'feat: x']) == 0
    assert commitmsg.main(['--message', 'data(x): y']) == 1


_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=root, check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


def test_a_rev_range_judges_every_commit_and_names_the_bad_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'chore: seed')
    first = _git(tmp_path, 'rev-parse', 'HEAD')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'feat: good')
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--rev-range', f'{first}..HEAD']) == 0
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'data(x): bad')
    bad = _git(tmp_path, 'rev-parse', 'HEAD')
    capsys.readouterr()
    assert commitmsg.main(['--rev-range', f'{first}..HEAD']) == 1
    assert bad[:12] in capsys.readouterr().out


def test_published_skips_what_the_base_holds_and_judges_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'chore: seed')
    first = _git(tmp_path, 'rev-parse', 'HEAD')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'data(x): published')
    _git(tmp_path, 'branch', 'base')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'feat: new')
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--rev-range', f'{first}..HEAD', '--published', 'base']) == 0
    assert commitmsg.main(['--rev-range', f'{first}..HEAD']) == 1  # PLANTED: without it, the same range refuses
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'rem(x): new and off-format')
    capsys.readouterr()
    assert commitmsg.main(['--rev-range', f'{first}..HEAD', '--published', 'base']) == 1
    assert 'rem(x)' in capsys.readouterr().out


def test_a_merged_branches_history_is_not_judged_but_the_first_parent_chain_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Commits reached only through a merge's SECOND parent are another branch's history, judged at its own push."""
    _git(tmp_path, 'init', '-q', '-b', 'lane')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'chore: seed')
    first = _git(tmp_path, 'rev-parse', 'HEAD')
    _git(tmp_path, 'checkout', '-q', '-b', 'side')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'wip: side history')
    _git(tmp_path, 'checkout', '-q', 'lane')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'feat: lane work')
    _git(tmp_path, 'merge', '-q', '--no-ff', '--no-edit', 'side')
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--rev-range', f'{first}..HEAD']) == 0
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'wip: first-parent and off-format')
    capsys.readouterr()
    assert commitmsg.main(['--rev-range', f'{first}..HEAD']) == 1  # PLANTED: the lane's own commit is judged
    assert 'first-parent and off-format' in capsys.readouterr().out


def test_published_without_a_range_is_a_usage_error() -> None:
    with pytest.raises(SystemExit):
        commitmsg.main(['--message', 'feat: x', '--published', 'base'])


# --- a named lane's history (user ruling 2026-11-10) --------------------------------------------------------


def _lane(tmp_path: Path) -> tuple[str, str]:
    """A repo with a seed, an unpublished off-format lane ending at *through*; returns (seed, through)."""
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'chore: seed')
    seed = _git(tmp_path, 'rev-parse', 'HEAD')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'merge: the lane wrote this by hand')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'wip(x): before the 11-05 rule')
    return seed, _git(tmp_path, 'rev-parse', 'HEAD')


def _declare(tmp_path: Path, *entries: tuple[str, str]) -> None:
    rows = ', '.join(f'{{ head = "{head}", through = "{through}" }}' for head, through in entries)
    (tmp_path / 'pyproject.toml').write_text(f'[tool.dev_lab.commitmsg]\nhistory = [{rows}]\n', encoding='utf-8')


def test_a_declared_lane_history_is_published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed, through = _lane(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--rev-range', f'{seed}..HEAD']) == 1  # PLANTED: undeclared, the lane refuses
    _declare(tmp_path, ('pr/lane', through))
    assert commitmsg.main(['--rev-range', f'{seed}..HEAD']) == 0


def test_planted_an_off_format_commit_AFTER_through_is_still_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seed, through = _lane(tmp_path)
    _declare(tmp_path, ('pr/lane', through))
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'wip(x): after the line')
    monkeypatch.chdir(tmp_path)
    capsys.readouterr()
    assert commitmsg.main(['--rev-range', f'{seed}..HEAD']) == 1
    assert 'after the line' in capsys.readouterr().out


def test_the_history_ceiling_is_ONE_and_a_second_entry_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ESCAPE-HATCH-CEILING: one entry, and the ceiling only goes down."""
    assert commitmsg.HISTORY_CEILING <= 1
    seed, through = _lane(tmp_path)
    _declare(tmp_path, ('pr/lane', through), ('pr/other', seed))
    monkeypatch.chdir(tmp_path)
    assert commitmsg.main(['--rev-range', f'{seed}..HEAD']) == 1


def test_an_entry_the_base_already_holds_is_named_removable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seed, through = _lane(tmp_path)
    _git(tmp_path, 'branch', 'base')
    _declare(tmp_path, ('pr/lane', through))
    monkeypatch.chdir(tmp_path)
    capsys.readouterr()
    assert commitmsg.main(['--rev-range', f'{seed}..HEAD', '--published', 'base']) == 0
    assert 'removable' in capsys.readouterr().out


def test_a_message_file_not_in_utf8_is_judged_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An editor that saved the message in a legacy codepage crashed the reader, and the refusal named no form."""
    monkeypatch.chdir(tmp_path)
    message = tmp_path / 'MSG'
    message.write_bytes(b'r\xe9sum\xe9 off format\n')
    assert commitmsg.main(['--commit-msg-file', str(message)]) == 1
    assert commitmsg.EXPECTED in capsys.readouterr().out


def test_the_hook_runner_names_the_form_on_any_failure_of_the_row() -> None:
    """A row crash (a borrowed or half-built interpreter) prints no refusal line; the runner's door still names it."""
    from dev_lab.dev.githooks._rowdoor import door_lines  # noqa: PLC0415 -- the runner's door, not this module's
    from dev_lab.dev.githooks.table import Hook  # noqa: PLC0415

    hook = Hook(stage='commit-msg', id='conventional-commit', run=('python', '-m', 'dev_lab.dev.commitmsg'))
    door = door_lines('commit-msg', hook)
    assert 'type(scope)!: subject' in door
    assert all(kind in door for kind in TYPES)
