"""A tick renders its machine file again when the running kit refuses it, else alarms (B177): REAL git and bash.

Measured 2026-12-23: a landing retired a ``[deploy] repos`` key the config source had already dropped; the serving
accounts took the new kit by themselves, kept the old render, and refused every tick with no alarm.
"""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from _hpcaccount_fakes import FAMILY, HOST, LAYER
from lab_commons.config import CONFIG_ENV

from dev_lab.dev import devhost, forgealarm, hpcaccount
from dev_lab.dev.credstore import READER_STORE, STORE
from dev_lab.dev.forgealarm import FLEET, Alarm
from dev_lab.dev.hpcaccount import tick, tickrender
from dev_lab.dev.hpcaccount.spec import load
from dev_lab.dev.hpcaccount.steps import Tools

_BASH: Final = shutil.which('bash') or 'bash'
_GIT: Final = shutil.which('git') or 'git'
_URL: Final = 'https://forge.example/team/config-source.git'
_ORIGIN: Final = _URL.replace('://', '://server-reader@')
#: The reader's stored line, assembled from parts so no fixture reads as an email address.
_LINE: Final = 'https://server-reader:reader-TOKEN' + '@forge.example\n'
#: A table only the account holds.
_LOCAL: Final = '\n[alerts]\nrepeat = "3 h"\n'


def _git(cwd: Path, *args: str) -> str:
    ident = ('-c', 'user.name=t', '-c', 'user.email=t', '-c', 'init.defaultBranch=main')
    done = subprocess.run([_GIT, *ident, *args], cwd=cwd, check=True, capture_output=True, encoding='utf-8')
    return done.stdout.strip()


@dataclass
class _Account:
    """One account: its home, the config source upstream, its clone of it, its machine file and what it alarmed."""

    home: Path
    upstream: Path
    clone: Path
    machine: Path
    layer: str
    alarms: list[Alarm] = field(default_factory=list[Alarm])

    def push(self, layer: str) -> None:
        """Land *layer* as the account's host file in the config source."""
        (self.upstream / devhost.host_file(HOST)).write_text(layer, encoding='utf-8')
        _git(self.upstream, 'add', '--', '.')
        _git(self.upstream, 'commit', '-q', '--allow-empty', '-m', 'layer')

    def readable(self) -> bool:
        tools = Tools(sh=(_BASH, '-lc'))
        return tickrender.readable(
            home=self.home, who='alice', config=self.machine, tools=tools, alarm=self.alarms.append
        )

    def backups(self) -> list[bytes]:
        return [path.read_bytes() for path in (self.home / '.cache').rglob('*') if path.is_file()]


def _claiming(layer: str) -> str:
    """*layer* whose repos row still declares the key the kit retired."""
    assert 'ref = "trunk"' in layer
    return layer.replace('ref = "trunk"', 'ref = "trunk", claims = ["pr/*"]')


@pytest.fixture
def account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Account:
    """An account rendered from a source declaring the retired key, which its upstream has since dropped."""
    home, upstream, clone = tmp_path / 'home', tmp_path / 'upstream', tmp_path / 'root' / 'repos' / 'config-source'
    (upstream / 'hosts').mkdir(parents=True)
    home.mkdir()
    clone.parent.mkdir(parents=True)
    monkeypatch.setenv('HOME', home.as_posix())
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', (home / '.gitconfig').as_posix())  # never the machine's global config
    # The forge without a network: only the fetch's own bash rewrites the origin, so the tick reads the https url.
    forge, shell = home / 'forge.gitconfig', home / 'forge.sh'
    _git(home, 'config', '--file', forge.as_posix(), f'url.{upstream.as_posix()}.insteadOf', _ORIGIN)
    shell.write_text(f"export GIT_CONFIG_GLOBAL='{forge.as_posix()}'\n", encoding='utf-8', newline='\n')
    monkeypatch.setenv('BASH_ENV', shell.as_posix())
    (home / STORE).write_text(_LINE, encoding='utf-8', newline='\n')
    _git(upstream, 'init', '-q')
    (upstream / 'family.toml').write_text(FAMILY, encoding='utf-8')
    layer, machine = LAYER.format(root=(tmp_path / 'root').as_posix()), tmp_path / 'machine.toml'
    made = _Account(home, upstream, clone, machine, layer)
    made.push(_claiming(layer))
    _git(home, 'clone', '-q', upstream.as_posix(), clone.as_posix())
    _git(clone, 'remote', 'set-url', 'origin', _ORIGIN)
    machine.write_text(devhost.render(clone, HOST, {}) + _LOCAL, encoding='utf-8')
    made.push(layer)
    return made


def test_a_refused_render_is_rendered_again_with_a_backup_and_the_tick_goes_on(account: _Account) -> None:
    before = account.machine.read_bytes()
    with pytest.raises(ValueError, match='declare claims'):
        load(account.machine)
    assert account.readable()
    spec = load(account.machine)
    assert spec is not None
    assert [repo.name for repo in spec.repos] == ['dev-lab']
    assert 'repeat = "3 h"' in account.machine.read_text(encoding='utf-8'), 'the table only the account holds is kept'
    assert account.backups() == [before]
    assert account.alarms == []


def test_planted_control_a_readable_file_is_not_rendered_though_its_source_moved(account: _Account) -> None:
    assert account.readable()
    held, head, kept = account.machine.read_bytes(), _git(account.clone, 'rev-parse', 'HEAD'), account.backups()
    account.push(account.layer + 'python = "3.99"\n')
    assert account.readable()
    assert account.machine.read_bytes() == held
    assert _git(account.clone, 'rev-parse', 'HEAD') == head, 'a tick that reads its file fetches nothing for it'
    assert account.backups() == kept


def test_a_source_still_declaring_the_key_alarms_naming_it_and_writes_nothing(account: _Account) -> None:
    account.push(_claiming(account.layer))
    before = account.machine.read_bytes()
    assert not account.readable()
    assert not account.readable()
    first, second = account.alarms
    assert (first.kind, first.repo) == (FLEET, _URL)
    assert 'alice serves nothing' in first.subject
    assert 'declare claims' in first.subject
    assert f'the render of {devhost.host_file(HOST)}' in first.body
    assert first.about == second.about, 'one cause has one dedupe key'
    assert account.machine.read_bytes() == before
    assert account.backups() == [], 'a tick that cures nothing leaves no backup every 15 minutes'


def test_an_account_the_source_no_longer_declares_is_alarmed_and_keeps_its_file(account: _Account) -> None:
    (account.upstream / 'family.toml').write_text(FAMILY + '[dev.default]\nos = "linux"\n', encoding='utf-8')
    _git(account.upstream, 'rm', '-q', '-f', '--', devhost.host_file(HOST))
    _git(account.upstream, 'commit', '-q', '-a', '-m', 'gone')
    before = account.machine.read_bytes()
    assert not account.readable()
    assert account.machine.read_bytes() == before
    assert len(account.alarms) == 1


def test_a_file_that_is_no_render_is_only_alarmed(account: _Account) -> None:
    account.machine.write_text(_claiming(account.layer), encoding='utf-8')
    before, head = account.machine.read_bytes(), _git(account.clone, 'rev-parse', 'HEAD')
    assert not account.readable()
    [alarm] = account.alarms
    assert 'declare claims' in alarm.subject
    assert 'it is not a render' in alarm.body
    assert account.machine.read_bytes() == before
    assert _git(account.clone, 'rev-parse', 'HEAD') == head
    assert account.backups() == []


def test_no_stored_credential_is_alarmed_naming_its_door(account: _Account) -> None:
    (account.home / STORE).unlink()
    before = account.machine.read_bytes()
    assert not account.readable()
    [alarm] = account.alarms
    assert 'python -m dev_lab.dev.hpcaccount credential alice@' in alarm.body
    assert '--login server-reader' in alarm.body
    assert 'reader-TOKEN' not in alarm.body
    assert account.machine.read_bytes() == before


def test_a_named_reader_is_found_in_its_own_file_and_the_shared_store_is_untouched(account: _Account) -> None:
    """The reader file holds the login the clone's origin names: the fetch reads it there, never the writer's store."""
    writer = _LINE.replace('server-reader:reader', 'forge-ci:writer')
    (account.home / STORE).write_text(writer, encoding='utf-8', newline='\n')
    (account.home / READER_STORE).write_text(_LINE, encoding='utf-8', newline='\n')
    assert account.readable(), account.alarms
    assert (account.home / STORE).read_text(encoding='utf-8') == writer
    assert _git(account.clone, 'remote', 'get-url', 'origin') == _ORIGIN


def _verb(account: _Account, monkeypatch: pytest.MonkeyPatch) -> tuple[int, list[str]]:
    """``tick app`` through the CLI on *account*: its exit and what ran after the machine file was judged."""
    ran: list[str] = []
    monkeypatch.setenv(CONFIG_ENV, str(account.machine))
    monkeypatch.setattr(Path, 'home', lambda: account.home)
    monkeypatch.setattr(tick, 'account', lambda: 'alice')
    monkeypatch.setattr(tick, 'skipped', lambda *_a, **_kw: '')
    monkeypatch.setattr(tick, 'refresh_kit', lambda *_a, **_kw: ran.append('kit') or 0)
    monkeypatch.setattr(tick, 'tick', lambda name, **_kw: ran.append(name) or 0)
    monkeypatch.setattr(tickrender, 'sound', account.alarms.append)
    # Windows starts System32's bash for a bare name; the account's own tick runs where `bash` is the shell.
    monkeypatch.setattr(tickrender, 'Tools', lambda: Tools(sh=(_BASH, '-lc')))
    return hpcaccount.main(['tick', 'app']), ran


def test_the_tick_verb_heals_and_goes_on_in_the_same_tick(account: _Account, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _verb(account, monkeypatch) == (0, ['kit', 'app'])
    assert account.alarms == []


def test_the_tick_verb_exits_2_after_the_alarm_when_it_cannot_heal(
    account: _Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    account.push(_claiming(account.layer))
    assert _verb(account, monkeypatch) == (2, [])
    assert len(account.alarms) == 1


def test_a_file_that_is_not_toml_still_alarms_once_and_never_spends_the_digest(
    account: _Account, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The broken file is also where ``[alerts]`` lives: the alarm waits in the digest, whose lines all stay.

    Both ticks run past the digest's hour, when a flush to no channel would have emptied it.
    """
    noon = datetime(2026, 12, 23, 12, tzinfo=UTC)
    monkeypatch.setenv(CONFIG_ENV, str(account.machine))
    monkeypatch.setattr(tickrender, 'sound', functools.partial(forgealarm.sound, now=noon, root=account.home))
    account.machine.write_text('[deploy\n', encoding='utf-8')
    digest = account.machine.parent / 'alert-digest.jsonl'
    waiting = json.dumps({'at': '2026-12-22T09:00:00+00:00', 'kind': 'run', 'subject': 'earlier'})
    digest.write_text(waiting + '\n', encoding='utf-8')
    for _tick in range(2):
        assert not tickrender.readable(home=account.home, who='alice', config=account.machine)
    kinds = [json.loads(line)['kind'] for line in digest.read_text(encoding='utf-8').splitlines()]
    assert kinds == ['run', FLEET], 'delivered once inside the repeat window, and the earlier line is still there'
    said = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith('{"event"')]
    assert [line['repeat'] for line in said] == [False, True], 'the structured line is written every tick'
