"""FORMATS-MIGRATE-ONCE for the journal: ``task migrate --propose`` then ``--apply <file>`` on a FIXTURE journal.

conftest gives each test its own machine home, so the ledger planted here is never the machine's.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskjournal
from dev_lab.dev._task_io import TaskRefused

_SLUG = 'v1-migration'
_OLD = (
    '- 2026-10-01 opened: move v1 (authority a1)\n'
    '- 2026-10-01 D1: Oracle storage: one bucket per family (user ruling)\n'
    '- 2026-10-02 progress: a note\n'
    '- 2026-10-03 D2 [standing]: Trains: one train per wave\n'
    '- 2026-10-04 D3: Oracle storage: two buckets; this supersedes D1\n'
    '- 2026-10-05 O1 open: an item\n'
)


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ('GIT_AUTHOR_NAME', 'GIT_COMMITTER_NAME'):
        monkeypatch.setenv(key, 't')
    for key in ('GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_EMAIL'):
        monkeypatch.setenv(key, 't@x')
    root = plant_ledger()
    open_task(root, _SLUG)
    (root / _SLUG / 'JOURNAL.md').write_text(_OLD, encoding='utf-8')
    return root


def test_an_old_journal_refuses_a_write_naming_the_migration_door(ledger: Path) -> None:
    with pytest.raises(taskjournal.Unshaped, match='migrate --propose'):
        task.append(_SLUG, 'log', 'x')
    assert (ledger / _SLUG / 'JOURNAL.md').read_text(encoding='utf-8') == _OLD


def test_propose_then_apply_tags_every_row_once(ledger: Path, tmp_path: Path) -> None:
    out = tmp_path / 'proposal.toml'
    said = task.migrate_propose(_SLUG, out)
    assert 'migrate --apply' in said
    proposal = tomllib.loads(out.read_text(encoding='utf-8'))
    assert proposal['D1'] == {'subject': ['oracle_storage'], 'authority': 'user', 'supersedes': [],
                              'text': 'Oracle storage: one bucket per family (user ruling)'}  # fmt: skip
    assert proposal['D3']['supersedes'] == ['D1'], 'a prose supersession is proposed as a link'
    assert proposal['D3']['authority'] == 'integrator'
    assert sorted(proposal['subjects']) == ['oracle_storage', 'trains']
    assert (ledger / _SLUG / 'JOURNAL.md').read_text(encoding='utf-8') == _OLD, 'propose writes no ledger'
    # the integrator reviews: D3 is the user's too, else an integrator row could not supersede D1
    out.write_text(
        out.read_text(encoding='utf-8').replace(
            'authority = "integrator"\nsupersedes = ["D1"]', 'authority = "user"\nsupersedes = ["D1"]'
        ),
        encoding='utf-8',
    )
    task.migrate_apply(_SLUG, out)
    text = (ledger / _SLUG / 'JOURNAL.md').read_text(encoding='utf-8')
    assert '- 2026-10-01 D1 [subject oracle_storage; authority user]: Oracle storage: one bucket' in text
    assert '- 2026-10-03 D2 [subject trains; authority integrator; standing]: Trains:' in text
    assert '- 2026-10-02 progress: a note' in text
    journal = taskjournal.parse(text)
    assert taskjournal.statuses(journal)[1] == 'superseded'
    assert (ledger / _SLUG / 'subjects' / 'oracle_storage.md').is_file()
    with pytest.raises(TaskRefused, match='already in the layered shape'):
        task.migrate_apply(_SLUG, out)


def test_apply_refuses_an_integrator_row_over_a_user_row(ledger: Path, tmp_path: Path) -> None:
    out = tmp_path / 'proposal.toml'
    task.migrate_propose(_SLUG, out)
    with pytest.raises(TaskRefused, match=r'(?s)D3.*D1 is a user ruling.*Door: ask the user'):
        task.migrate_apply(_SLUG, out)
    assert (ledger / _SLUG / 'JOURNAL.md').read_text(encoding='utf-8') == _OLD


@pytest.mark.usefixtures('ledger')
def test_apply_refuses_a_stale_or_incomplete_proposal(tmp_path: Path) -> None:
    out = tmp_path / 'proposal.toml'
    task.migrate_propose(_SLUG, out)
    body = out.read_text(encoding='utf-8')
    out.write_text(body.replace('one bucket per family (user ruling)', 'changed'), encoding='utf-8')
    with pytest.raises(TaskRefused, match='D1 text differs from the journal'):
        task.migrate_apply(_SLUG, out)
    out.write_text(body.split('[D2]')[0], encoding='utf-8')
    with pytest.raises(TaskRefused, match='proposal tags no D2'):
        task.migrate_apply(_SLUG, out)
