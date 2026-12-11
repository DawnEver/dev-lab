"""The base's per-file checks: each convicts its planted defect, passes a clean file, and rewrites nothing.

ONE invocation runs every check (``all``) over the paths once; each check stays selectable, skippable and
excludable by name, because a repo narrows one check without restating the rest.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev.filechecks import CHECKS, main
from dev_lab.dev.githooks.table import base_rows

_DEFECTS: dict[str, tuple[str, bytes, bytes]] = {
    'ast': ('m.py', b'def f(:\n', b'def f():\n    pass\n'),
    'json': ('d.json', b'{"a": }\n', b'{"a": 1}\n'),
    'jsonl': ('r.jsonl', b'{"a": 1}\n[1]\n', b'{"a": 1}\n{"b": 2}\n'),
    'toml': ('c.toml', b'a = \n', b'a = 1\n'),
    'merge-conflict': ('t.txt', b'<<<<<<< HEAD\na\n=======\nb\n>>>>>>> x\n', b'a\n=======\n'),
    'debug-statements': ('m.py', b'import pdb\nbreakpoint()\n', b'import os\n'),
    'end-of-file': ('t.txt', b'a', b'a\n'),
    'mixed-line-ending': ('t.txt', b'a\r\nb\n', b'a\r\nb\r\n'),
    'trailing-whitespace': ('t.txt', b'a \nb\n', b'a\nb\n'),
}


@pytest.mark.parametrize('check', sorted(_DEFECTS))
def test_each_check_convicts_its_defect_and_rewrites_nothing(check: str, tmp_path: Path) -> None:
    name, bad, good = _DEFECTS[check]
    path = tmp_path / name
    path.write_bytes(bad)
    assert main([check, str(path)]) == 1
    assert path.read_bytes() == bad, 'a check reports; it never rewrites'
    path.write_bytes(good)
    assert main([check, str(path)]) == 0


@pytest.mark.parametrize(
    ('line', 'why'), [(b'{"a": 1} {"b": 2}', 'not one JSON value'), (b'', 'empty line'), (b'"x"', 'not a JSON object')]
)
def test_a_jsonl_finding_names_its_file_line_and_fix(line: bytes, why: str, tmp_path: Path, capsys) -> None:
    path = tmp_path / 'r.jsonl'
    path.write_bytes(b'{"a": 1}\n' + line + b'\n')
    assert main(['jsonl', str(path)]) == 1
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert f'{path}:2: {why}' in out
    assert 'exactly one JSON object per line' in out


def test_blank_lines_at_the_end_are_a_finding(tmp_path: Path) -> None:
    path = tmp_path / 't.txt'
    path.write_bytes(b'a\n\n')
    assert main(['end-of-file', str(path)]) == 1


def test_a_binary_file_is_skipped_by_the_text_checks(tmp_path: Path) -> None:
    path = tmp_path / 'b.bin'
    path.write_bytes(b'\0 \r\nx \n')
    for check in ('trailing-whitespace', 'mixed-line-ending', 'end-of-file', 'merge-conflict'):
        assert main([check, str(path)]) == 0


def test_a_large_file_is_measured_against_the_declared_threshold(tmp_path: Path) -> None:
    path = tmp_path / 'big.bin'
    path.write_bytes(b'x' * 3 * 1024)
    assert main(['large-files', '--max-kb', '2', str(path)]) == 1
    assert main(['large-files', '--max-kb', '4', str(path)]) == 0


def test_a_tracked_large_file_may_be_edited_without_growing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Consumer #705: an edit SHRINKING a large file tracked before the check was refused.

    PLANTED: a 3 KB file committed, then edited to 2.5 KB, against a 2 KB threshold. CONTROLS: growing it past its
    committed size is refused, and an untracked file of the same size is refused.
    """
    git = shutil.which('git') or 'git'
    who = ['-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false']
    subprocess.run([git, 'init', '-q', str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    tracked = tmp_path / 'fixture.rs'
    tracked.write_bytes(b'x' * 3072)
    subprocess.run([git, 'add', 'fixture.rs'], check=True)
    subprocess.run([git, *who, 'commit', '-q', '-m', 'c'], check=True)
    tracked.write_bytes(b'x' * 2560)
    assert main(['large-files', '--max-kb', '2', 'fixture.rs']) == 0
    tracked.write_bytes(b'x' * 4096)
    assert main(['large-files', '--max-kb', '2', 'fixture.rs']) == 1
    (tmp_path / 'new.rs').write_bytes(b'x' * 2560)
    assert main(['large-files', '--max-kb', '2', 'new.rs']) == 1


def test_a_large_file_finding_names_its_doors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """EVERY-WALL-TEACHES: a numerics-lab fixture (1.4 MB) was refused with a size and no door (2026-11-20)."""
    path = tmp_path / 'fixture.json'
    path.write_bytes(b'x' * 3 * 1024)
    assert main(['large-files', '--max-kb', '2', str(path)]) == 1
    said = capsys.readouterr().out
    assert '--exclude large-files=' in said, said
    assert '--max-kb' in said, said
    assert '[[tool.dev_lab.hooks.pre-commit]]' in said, said
    assert 'split it into cards' in said, 'dev-lab #1703: a curated data card is no recorded baseline'
    assert 'user receipt' in said, said


def test_a_case_conflict_with_a_tracked_path_is_a_finding(tmp_path: Path, monkeypatch) -> None:
    git = shutil.which('git') or 'git'
    subprocess.run([git, 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    (tmp_path / 'Readme.md').write_text('a\n', encoding='utf-8')
    subprocess.run([git, '-C', str(tmp_path), 'add', 'Readme.md'], check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)
    other = tmp_path / 'sub'
    other.mkdir()
    (other / 'x.md').write_text('a\n', encoding='utf-8')
    assert main(['case-conflict', 'sub/x.md']) == 0
    # On a case-insensitive filesystem this writes Readme.md again; the PATH SET still holds both names.
    (tmp_path / 'README.md').write_text('a\n', encoding='utf-8')
    assert main(['case-conflict', 'README.md']) == 1


def test_the_base_runs_every_check_in_one_row() -> None:
    rows = [row for row in base_rows()['pre-commit'] if row['run'][1:3] == ['-m', 'dev_lab.dev.filechecks']]
    assert [row['run'][3:] for row in rows] == [['all']]


def test_all_reports_every_check_a_file_fails_each_under_its_own_name(tmp_path: Path, capsys) -> None:
    """PLANTED: one file failing several checks reports each by name; a clean sibling reports nothing."""
    bad, good = tmp_path / 'bad.py', tmp_path / 'good.py'
    bad.write_bytes(b'x = 1  \nimport pdb')
    good.write_bytes(b'x = 1\n')
    assert main(['all', str(bad), str(good)]) == 1
    said = capsys.readouterr().out
    assert {line.split(']')[0] + ']' for line in said.splitlines()} == {
        '[trailing-whitespace]',
        '[end-of-file]',
        '[debug-statements]',
    }
    assert 'good.py' not in said


def test_a_check_reads_only_the_paths_its_kind_selects(tmp_path: Path) -> None:
    """``ast`` judges Python only: a .txt that would not parse is no finding; PLANTED the same bytes in .py are."""
    (tmp_path / 'notes.txt').write_bytes(b'def f(:\n')
    (tmp_path / 'm.py').write_bytes(b'def f(:\n')
    assert main(['all', str(tmp_path / 'notes.txt')]) == 0
    assert main(['all', str(tmp_path / 'm.py')]) == 1


def test_a_skipped_check_is_not_run_and_the_rest_still_are(tmp_path: Path, capsys) -> None:
    path = tmp_path / 't.txt'
    path.write_bytes(b'a \nb')
    assert main(['all', '--skip', 'trailing-whitespace', str(path)]) == 1
    said = capsys.readouterr().out
    assert '[trailing-whitespace]' not in said
    assert '[end-of-file]' in said, 'PLANTED CONTROL: the check not skipped still reports'
    assert main(['all', '--skip', 'trailing-whitespace', '--skip', 'end-of-file', str(path)]) == 0


def test_an_exclude_narrows_one_check_and_no_other(tmp_path: Path, capsys) -> None:
    path = tmp_path / 'data.tsv'
    path.write_bytes(b'a\t\nb')
    assert main(['all', '--exclude', r'trailing-whitespace=\.tsv$', str(path)]) == 1
    said = capsys.readouterr().out
    assert '[trailing-whitespace]' not in said
    assert '[end-of-file]' in said, 'PLANTED CONTROL: the exclude is that one check`s'


def test_every_check_stays_selectable_by_name(tmp_path: Path) -> None:
    path = tmp_path / 'clean.txt'
    path.write_bytes(b'a\n')
    assert all(main([check, str(path)]) == 0 for check in CHECKS)


@pytest.mark.parametrize(
    'argv',
    [
        ['nope', 'x'],
        ['all', '--skip', 'nope'],
        ['all', '--exclude', 'nope=x'],
        ['all', '--exclude', 'ast=('],
        ['all', '--exclude', 'ast'],
    ],
)
def test_a_check_name_or_regex_that_does_not_exist_is_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(argv)
    assert stop.value.code == 2


@pytest.mark.parametrize('check', sorted(_DEFECTS))
def test_every_finding_kind_ends_with_its_door(check: str, tmp_path: Path, capsys) -> None:
    """EVERY-WALL-TEACHES (#1264): the findings print, then one door line per kind that had any."""
    name, bad, _good = _DEFECTS[check]
    path = tmp_path / name
    path.write_bytes(bad)
    assert main([check, str(path)]) == 1
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last.startswith(f'[{check}] door: '), last


def test_line_ending_and_eof_doors_name_a_normalize_command(tmp_path: Path, capsys) -> None:
    for check in ('mixed-line-ending', 'end-of-file'):
        name, bad, _good = _DEFECTS[check]
        (tmp_path / name).write_bytes(bad)
        main([check, str(tmp_path / name)])
        said = capsys.readouterr().out
        assert ' -c "import sys,pathlib;' in said, said
        assert f'{(tmp_path / name).as_posix()}`' in said, 'the command names the failing path'


def test_a_mixed_line_ending_door_names_the_declared_eol_and_the_renormalize_add(tmp_path: Path, capsys) -> None:
    """v1 2026-12-06: a mixed-CRLF .toml refused at pre-commit; the door names its declared EOL and git's own door."""
    git = shutil.which('git')
    assert git is not None, 'git is a dev-lab prerequisite: install git and put it on PATH'
    subprocess.run([git, 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    (tmp_path / '.gitattributes').write_text('* text=auto eol=lf\n*.bat text eol=crlf\n', encoding='utf-8')
    for name, eol in (('c.toml', 'lf'), ('run.bat', 'crlf')):
        path = tmp_path / name
        path.write_bytes(b'a = 1\r\nb = 2\n')
        assert main(['mixed-line-ending', str(path)]) == 1
        door = capsys.readouterr().out.strip().splitlines()[-1]
        assert f'declared EOL {eol}' in door, door
        assert f'git add --renormalize {path.as_posix()}' in door, door


def test_the_large_file_door_names_where_the_data_goes(tmp_path: Path, capsys) -> None:
    path = tmp_path / 'big.bin'
    path.write_bytes(b'x' * 3 * 1024)
    main(['large-files', '--max-kb', '2', str(path)])
    said = capsys.readouterr().out
    assert 'dev_lab.dev.baselines put' in said, said


def test_an_ast_finding_under_an_interpreter_the_project_refuses_names_the_bootstrap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """#1253: a 3.13 hook refused 3.14 syntax a ==3.14.* project requires; the finding named no door."""
    (tmp_path / 'pyproject.toml').write_text('[project]\nrequires-python = ">=99.0"\n', encoding='utf-8')
    (tmp_path / 'm.py').write_bytes(b'def f(:\n')
    monkeypatch.chdir(tmp_path)
    assert main(['ast', 'm.py']) == 1
    said = capsys.readouterr().out
    assert 'requires-python >=99.0' in said, said
    assert '-m dev_lab.dev.dep --bootstrap' in said, said


def test_ast_parses_at_the_floor_the_project_declares(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#1253: the check judges the project's target Python, not whichever interpreter runs it."""
    (tmp_path / 'm.py').write_bytes(b'match x:\n    case 1:\n        pass\n')
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'pyproject.toml').write_text('[project]\nrequires-python = ">=3.9"\n', encoding='utf-8')
    assert main(['ast', 'm.py']) == 1, 'match is 3.10 syntax: a >=3.9 project refuses it'
    (tmp_path / 'pyproject.toml').write_text('[project]\nrequires-python = ">=3.10"\n', encoding='utf-8')
    assert main(['ast', 'm.py']) == 0


def test_a_memory_entry_without_frontmatter_is_refused_at_commit_naming_its_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#1737 item 4: the push-time MEMORY-SHAPE wall is met at commit, with the frontmatter to add and the door."""
    entry = tmp_path / '.claude' / 'memory' / '2026' / '12' / '07' / 'note.md'
    entry.parent.mkdir(parents=True)
    entry.write_bytes(b'a finding\n')
    assert main(['memory-shape', str(entry)]) == 1
    said = capsys.readouterr().out
    assert 'name' in said
    assert 'description' in said
    assert f'git add {entry.as_posix()}' in said
    entry.write_bytes(b'---\nname: note\ndescription: a finding\n---\n\na finding\n')
    assert main(['memory-shape', str(entry)]) == 0
    other = tmp_path / 'docs' / 'note.md'
    other.parent.mkdir()
    other.write_bytes(b'a finding\n')
    assert main(['memory-shape', str(other)]) == 0, 'only memory entries are judged'
