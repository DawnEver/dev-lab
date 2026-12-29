"""``[ops.gitea] app_ini``: declared Gitea app.ini keys merged by the install door (user approval 2026-12-05)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dev_lab.ops import giteaini
from dev_lab.ops.__main__ import main
from dev_lab.ops.config import load
from dev_lab.ops.giteaini import Gitea, merged, plan, restart, restart_step, show
from dev_lab.ops.install import install

_INI = """APP_NAME = Forge
RUN_USER = git

[server]
ROOT_URL = https://gitea.example/
; a comment kept

[git.timeout]
DEFAULT = 360
MIGRATE = 600

[security]
SECRET_KEY = s3cret
"""

_TABLE = """
[ops.gitea]
file = "/var/lib/gitea/custom/conf/app.ini"
[ops.gitea.app_ini."git.timeout"]
DEFAULT = 900
GC = 3600
[ops.gitea.app_ini."git.config"]
"core.commitGraph" = true
[ops.gitea.app_ini."cron.git_gc_repos"]
ENABLED = true
SCHEDULE = "30 3 * * *"
"""


def _config(tmp_path: Path, table: str = _TABLE) -> Path:
    path = tmp_path / 'supervise.toml'
    path.write_text(f'[ops]\nhome = "/h"\npython = "/opt/ops/bin/python"\nrepos = []\n{table}', encoding='utf-8')
    return path


def _root(tmp_path: Path, text: str = _INI) -> tuple[Path, Path]:
    root = tmp_path / 'root'
    live = root / 'var/lib/gitea/custom/conf/app.ini'
    live.parent.mkdir(parents=True)
    live.write_text(text, encoding='utf-8', newline='\n')
    return root, live


def test_merge_moves_only_the_declared_keys() -> None:
    out = merged(_INI, {'git.timeout': {'DEFAULT': '900', 'GC': '3600'}, 'cron.x': {'ENABLED': 'true'}})
    assert 'DEFAULT = 900\nMIGRATE = 600\nGC = 3600\n\n[security]' in out
    assert out.endswith('SECRET_KEY = s3cret\n\n[cron.x]\nENABLED = true\n')
    expected = _INI.replace('DEFAULT = 360\n', 'DEFAULT = 900\n')
    expected = expected.replace('MIGRATE = 600\n', 'MIGRATE = 600\nGC = 3600\n')
    assert out == f'{expected}\n[cron.x]\nENABLED = true\n', 'every unrelated byte kept'
    assert merged(out, {'git.timeout': {'DEFAULT': '900', 'GC': '3600'}, 'cron.x': {'ENABLED': 'true'}}) == out


def test_unknown_or_unplain_keys_under_the_table_are_refused(tmp_path: Path) -> None:
    """PLANTED CONTROLS: an unknown [ops.gitea] key, a nested table, a key that could widen the file, a line break."""
    with pytest.raises(ValueError, match=r"\[ops.gitea\] has unknown keys \['restart'\]"):
        load(_config(tmp_path, '[ops.gitea]\nrestart = true\n[ops.gitea.app_ini.server]\nX = 1\n'))
    with pytest.raises(ValueError, match='string, number or boolean'):
        load(_config(tmp_path, '[ops.gitea.app_ini.server.nested]\nX = 1\n'))
    with pytest.raises(ValueError, match='not plain'):
        load(_config(tmp_path, '[ops.gitea.app_ini.server]\n"X]\\n[evil" = 1\n'))
    with pytest.raises(ValueError, match='line break'):
        load(_config(tmp_path, '[ops.gitea.app_ini.server]\nX = "a\\nB = c"\n'))
    with pytest.raises(ValueError, match='declares no section'):
        load(_config(tmp_path, '[ops.gitea]\nservice = "gitea"\n'))


def test_a_changed_file_is_backed_up_and_restarted_once(tmp_path: Path) -> None:
    config = load(_config(tmp_path))
    assert config.gitea is not None
    root, live = _root(tmp_path)
    assert '+GC = 3600' in plan(config.gitea, root)
    done = install(config, root)
    assert done.paths['var/lib/gitea/custom/conf/app.ini'] == 'written'
    assert live.with_name('app.ini.bak-dev-lab').read_text(encoding='utf-8') == _INI
    assert 'core.commitGraph = true' in live.read_text(encoding='utf-8')
    assert done.next_steps.count(restart_step(config.gitea)) == 1
    calls: list[list[str]] = []
    assert restart(config.gitea, root, lambda argv: calls.append(argv) or 0)
    assert calls == [['systemctl', 'daemon-reload'], ['systemctl', 'restart', 'gitea']]
    # unchanged and the restart stamped: no write, no restart owed
    again = install(config, root)
    assert again.paths['var/lib/gitea/custom/conf/app.ini'] == 'unchanged'
    assert restart_step(config.gitea) not in again.next_steps
    assert not plan(config.gitea, root)


def test_an_unchanged_file_owes_no_restart_once_stamped_and_a_missing_file_is_refused(tmp_path: Path) -> None:
    config = load(_config(tmp_path))
    assert config.gitea is not None
    root, live = _root(tmp_path)
    install(config, root)
    held = live.read_text(encoding='utf-8')
    # the write's restart never ran: the next install names it again (an unchanged FILE is not a live config)
    assert install(config, root).next_steps.count(restart_step(config.gitea)) == 1
    # a failed restart stamps nothing
    assert not restart(config.gitea, root, lambda _argv: 1)
    assert restart_step(config.gitea) in install(config, root).next_steps
    assert live.read_text(encoding='utf-8') == held
    live.unlink()
    with pytest.raises(ValueError, match=r'\[ops.gitea\] file .* does not exist'):
        install(config, root)


def test_show_reports_each_declared_key_live_and_whether_it_holds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``gitea show``: each declared key's live value and verdict; a secret-named key is masked, never printed."""
    root, _ = _root(tmp_path, _INI.replace('ROOT_URL', 'INTERNAL_TOKEN = t0ken\nROOT_URL'))
    table = (
        _TABLE
        + '[ops.gitea.app_ini.security]\nSECRET_KEY = "s3cret"\n[ops.gitea.app_ini.server]\nINTERNAL_TOKEN = "x"\n'
    )
    assert main(['--config', str(_config(tmp_path, table)), 'gitea', 'show', '--root', str(root)]) == 0
    out = capsys.readouterr().out
    assert '[git.timeout] DEFAULT: live 360, declared 900 -- DIFFERS' in out
    assert '[git.timeout] GC: absent, declared 3600 -- ABSENT' in out
    assert '[cron.git_gc_repos] ENABLED: absent, declared true -- ABSENT' in out
    assert '[security] SECRET_KEY: live ***, declared *** -- holds' in out
    assert '[server] INTERNAL_TOKEN: live ***, declared *** -- DIFFERS' in out
    assert 's3cret' not in out, 'a secret value is never printed'
    assert 't0ken' not in out, 'a secret value is never printed'


def test_show_of_a_file_holding_every_key_says_so(tmp_path: Path) -> None:
    role = Gitea(app_ini={'git.timeout': {'DEFAULT': 900}})
    root, live = _root(tmp_path)
    live.write_text(merged(_INI, role.lines()), encoding='utf-8')
    assert show(role, root) == ['[git.timeout] DEFAULT: live 900, declared 900 -- holds']


_DROPIN = 'etc/systemd/system/gitea.service.d/dev-lab-memory.conf'


def test_declared_memory_renders_a_drop_in_and_one_restart_for_both(tmp_path: Path) -> None:
    """D201: ``memory_high``/``memory_max`` render a systemd drop-in; app.ini and drop-in share ONE restart."""
    table = _TABLE.replace('[ops.gitea]\n', '[ops.gitea]\nmemory_high = "6G"\nmemory_max = "8G"\n')
    config = load(_config(tmp_path, table))
    assert config.gitea is not None
    assert (config.gitea.memory_high, config.gitea.memory_max) == ('6G', '8G')
    root, _live = _root(tmp_path)
    done = install(config, root)
    dropin = root / _DROPIN
    assert dropin.read_text(encoding='utf-8') == '[Service]\nMemoryHigh=6G\nMemoryMax=8G\n'
    assert done.paths[_DROPIN] == 'written'
    assert done.next_steps.count(restart_step(config.gitea)) == 1
    assert restart_step(config.gitea).startswith('systemctl daemon-reload && systemctl restart gitea')
    assert restart(config.gitea, root, lambda _argv: 0)
    assert restart_step(config.gitea) not in install(config, root).next_steps
    # only the drop-in changed: still exactly one restart owed
    dropin.write_text('[Service]\nMemoryMax=2G\n', encoding='utf-8')
    again = install(config, root)
    assert again.paths[_DROPIN] == 'written'
    assert again.paths['var/lib/gitea/custom/conf/app.ini'] == 'unchanged'
    assert again.next_steps.count(restart_step(config.gitea)) == 1


def test_no_memory_declared_renders_no_drop_in_and_a_bad_size_is_refused(tmp_path: Path) -> None:
    config = load(_config(tmp_path))
    assert config.gitea is not None
    root, _live = _root(tmp_path)
    done = install(config, root)
    assert not (root / _DROPIN).exists()
    assert _DROPIN not in done.paths
    with pytest.raises(ValueError, match='memory_max'):
        load(_config(tmp_path, '[ops.gitea]\nmemory_max = "8G\\nExecStart=/bin/sh"\n[ops.gitea.app_ini.server]\nX=1\n'))


def test_the_backup_takes_the_owner_of_the_live_file_at_the_copy_and_at_the_dump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root-owned copy beside app.ini failed ``gitea dump``, so every nightly backup of a host, for weeks."""
    config = load(_config(tmp_path))
    root, live = _root(tmp_path)
    owners = {live.name: (990, 991)}
    monkeypatch.setattr(giteaini, '_owner', lambda path: owners.get(path.name, (0, 0)))
    given: list[tuple[str, int, int]] = []

    def chown(path: Path, user: int, group: int, *, follow_symlinks: bool) -> None:
        assert not follow_symlinks
        given.append((path.name, user, group))
        owners[path.name] = (user, group)

    monkeypatch.setattr(shutil, 'chown', chown)
    giteaini.own_backup(live)
    assert given == [], 'no copy, nothing to own'
    install(config, root)
    assert given == [('app.ini.bak-dev-lab', 990, 991)]
    giteaini.own_backup(live)
    assert len(given) == 1, 'a copy already owned is left alone'
    owners['app.ini.bak-dev-lab'] = (0, 0)
    giteaini.own_backup(live)
    assert len(given) == 2, 'an earlier copy is given back'
