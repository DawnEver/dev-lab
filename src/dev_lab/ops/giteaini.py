"""``[ops.gitea]``: declared keys of Gitea's ``app.ini``, merged by the install door (user approval 2026-12-05).

Gitea's ``app.ini`` was hand-edited by root, and after the lockdown no account holds root -- so the keys a host
needs (server-side git maintenance: ``[git.config]`` commit-graph and bitmaps, ``[git.timeout]``, the ``[cron.*]``
schedules) are declared once under ``[ops.gitea.app_ini.<section>]`` and reach the file through ``config apply``,
which renders through ``install``.

ONLY THE DECLARED KEYS MOVE: :func:`merged` replaces a declared key's line in its section, appends a declared key
the section lacks after the section's last line, and appends a declared section the file lacks at its end; every
other byte (comments, order, other sections, the secrets the file holds) stays as it was. Undeclaring a key leaves
its line alone -- the table says what must hold, never what must vanish.

A CHANGED FILE IS BACKED UP AND GITEA RESTARTED ONCE: the old file is copied (mode and owner kept: ``gitea dump``
reads the whole folder as the Gitea user, and one copy it could not read failed every backup of the host; the export
gives an earlier copy its owner back, :func:`own_backup`) to ``<file>.bak-dev-lab``,
the new text written in place (its owner and mode kept: the file holds Gitea's secrets, it is never widened), and
the restart named as a step that stamps the digest it restarted on (``<file>.restarted-sha256``), as the Caddy
reload does (:func:`dev_lab.ops.caddy.install_caddy`): an unchanged file whose stamp matches owes nothing, and a
write whose restart never ran is named again. On the live host ``install`` runs that restart itself
(:func:`restart`).

DECLARED MEMORY LIMITS RIDE THE SAME RESTART (D201): ``memory_high`` / ``memory_max`` (systemd sizes, ``6G``) render
the drop-in ``/etc/systemd/system/<service>.service.d/dev-lab-memory.conf`` (``[Service] MemoryHigh=``/``MemoryMax=``);
the stamp holds the digest of the app.ini AND the drop-in, so a change to either owes ONE ``daemon-reload`` plus
restart. Both empty renders no drop-in and removes one dev-lab left (the unit's own limits then hold).

``gitea show`` READS WITHOUT A GRANT (:func:`show`): each declared key's live value beside its declaration, and
whether it holds -- ``holds``, ``DIFFERS`` or ``ABSENT``. A key whose name carries a secret word (:data:`SECRET_KEY`:
``TOKEN``, ``SECRET``, ``KEY``, ``PASSW``) is masked on both sides, its verdict still said; no other key is read.

A section, key or value that could widen the file it lands in -- a newline, a bracket in a key, an ``=`` in a key --
is refused at load, as is a non-scalar value.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

__all__ = [
    'SECRET_KEY',
    'Gitea',
    'add_parser',
    'install_gitea',
    'live_values',
    'merged',
    'own_backup',
    'plan',
    'restart',
    'restart_step',
    'show',
]

#: A section or key name that lands in ``app.ini``: plain characters only (``cron.git_gc_repos``, ``core.commitGraph``).
_NAME: Final = re.compile(r'[A-Za-z0-9_.-]+')
#: Beside the file: ``sha256sum``'s line for the file the last restart loaded.
_STAMP: Final = '.restarted-sha256'
_BACKUP: Final = '.bak-dev-lab'
#: A systemd size a drop-in may carry: bytes with an optional K/M/G/T suffix, a percentage, or ``infinity``.
_SIZE: Final = re.compile(r'[0-9]+[KMGT]?|[0-9]+%|infinity')
#: A key whose value ``show`` never prints: its name carries a secret word (``SECRET_KEY``, ``PASSWD``).
SECRET_KEY: Final = re.compile(r'TOKEN|SECRET|KEY|PASSW', re.IGNORECASE)
_MASK: Final = '***'

type Runner = Callable[[list[str]], int]


def _value(value: object, where: str) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float, str)):
        text = str(value)
        if '\n' in text or '\r' in text:
            msg = f'{where} holds a line break; an app.ini value is one line'
            raise ValueError(msg)
        return text
    msg = f'{where} is a {type(value).__name__}; an app.ini value is a string, number or boolean'
    raise ValueError(msg)


@dataclass(frozen=True)
class Gitea:
    """The host's Gitea ``app.ini`` keys (:mod:`dev_lab.ops.giteaini`).

    ``app_ini`` is ``{section: {key: value}}``, each merged into ``file``; ``service`` is the systemd unit restarted
    when the file changes and the unit ``service restart`` may restart (:mod:`dev_lab.ops.servicerestart`); ``api``
    is Gitea's local base URL (``http://127.0.0.1:3000``) whose ``/api/v1/version`` latency the probe measures
    (:mod:`dev_lab.ops.servicehealth`) -- empty, it is not measured; ``memory_high`` / ``memory_max`` are the unit's
    ``MemoryHigh=`` / ``MemoryMax=`` through a dev-lab drop-in (empty: none).
    """

    app_ini: Mapping[str, Mapping[str, Any]] = field(default_factory=dict[str, Mapping[str, Any]])
    file: str = '/var/lib/gitea/custom/conf/app.ini'
    service: str = 'gitea'
    api: str = ''
    memory_high: str = ''
    memory_max: str = ''

    def __post_init__(self) -> None:
        """Refuse a section, key or value that is not plain (see the module docstring)."""
        for name, size in (('memory_high', self.memory_high), ('memory_max', self.memory_max)):
            if size and not _SIZE.fullmatch(size):
                msg = f'[ops.gitea] {name} = {size!r} is not a systemd size ({_SIZE.pattern}), e.g. "6G"'
                raise ValueError(msg)
        if not self.app_ini:
            msg = '[ops.gitea] app_ini declares no section; declare [ops.gitea.app_ini.<section>] KEY = value'
            raise ValueError(msg)
        for section, keys in self.app_ini.items():
            where = f'[ops.gitea.app_ini.{section}]'
            if not _NAME.fullmatch(section):
                msg = f'{where}: the section name is not plain ({_NAME.pattern})'
                raise ValueError(msg)
            if not isinstance(cast(object, keys), Mapping) or not keys:  # a TOML load can hand any value
                msg = f'{where} must be a table of KEY = value lines'
                raise ValueError(msg)
            for key, value in keys.items():
                if not _NAME.fullmatch(key):
                    msg = f'{where} {key!r}: the key is not plain ({_NAME.pattern})'
                    raise ValueError(msg)
                _value(value, f'{where} {key}')

    def dropin(self) -> str:
        """The memory drop-in's path (absolute); its text is :meth:`dropin_text`."""
        unit = self.service if self.service.endswith('.service') else f'{self.service}.service'
        return f'/etc/systemd/system/{unit}.d/dev-lab-memory.conf'

    def dropin_text(self) -> str:
        """The drop-in's text; empty when no limit is declared (no drop-in)."""
        limits = [f'MemoryHigh={self.memory_high}'] * bool(self.memory_high)
        limits += [f'MemoryMax={self.memory_max}'] * bool(self.memory_max)
        return '[Service]\n' + ''.join(f'{line}\n' for line in limits) if limits else ''

    def lines(self) -> dict[str, dict[str, str]]:
        """``{section: {key: rendered value}}``."""
        return {s: {k: _value(v, f'{s}.{k}') for k, v in keys.items()} for s, keys in self.app_ini.items()}


def _header(line: str) -> str | None:
    stripped = line.strip()
    return stripped[1:-1].strip() if stripped.startswith('[') and stripped.endswith(']') else None


def _key(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(('#', ';')) or '=' not in stripped:
        return None
    return stripped.split('=', 1)[0].strip()


def merged(text: str, declared: Mapping[str, Mapping[str, str]]) -> str:
    """*text* with every declared ``key = value`` holding in its section; every other byte kept."""
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(('\n', '\r')):
        lines[-1] += newline
    starts = [(i, name) for i, line in enumerate(lines) if (name := _header(line)) is not None]
    out = list(lines)
    inserts: dict[int, list[str]] = {}
    missing: list[str] = []
    for section, keys in declared.items():
        spans = [(i, starts[n + 1][0] if n + 1 < len(starts) else len(lines))
                 for n, (i, name) in enumerate(starts) if name == section]  # fmt: skip
        if not spans:
            missing.append(section)
            continue
        begin, end = spans[0]
        for key, value in keys.items():
            found = next((j for j in range(begin + 1, end) if _key(lines[j]) == key), None)
            if found is not None:
                out[found] = f'{key} = {value}{newline}'
                continue
            last = max([j for j in range(begin, end) if lines[j].strip()], default=begin)
            inserts.setdefault(last, []).append(f'{key} = {value}{newline}')
    text_out = ''.join(line + ''.join(inserts.get(i, [])) for i, line in enumerate(out))
    for section in missing:
        block = ''.join(f'{key} = {value}{newline}' for key, value in declared[section].items())
        text_out += f'{newline if text_out.strip() else ""}[{section}]{newline}{block}'
    return text_out if lines or missing else text


def _live(role: Gitea, root: Path) -> Path:
    live = _under(root, role.file)
    if not live.is_file():
        msg = f'[ops.gitea] file {role.file} does not exist; declare the app.ini Gitea runs on (its --config)'
        raise ValueError(msg)
    return live


def plan(role: Gitea, root: Path) -> str:
    """The unified diff :func:`install_gitea` would write; empty when the file already holds every declared key."""
    live = _live(role, root)
    old = live.read_text(encoding='utf-8')
    new = merged(old, role.lines())
    return ''.join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        f'{role.file} (live)', f'{role.file} (declared)'))  # fmt: skip


def restart_step(role: Gitea) -> str:
    """The step that restarts Gitea and stamps the digest it restarted on."""
    files = ' '.join([role.file, *([role.dropin()] * bool(role.dropin_text()))])
    return f'systemctl daemon-reload && systemctl restart {role.service} && sha256sum {files} > {role.file}{_STAMP}'


def _digests(role: Gitea, root: Path) -> str:
    """``sha256sum``'s lines for what a restart loads: the app.ini, then the drop-in when one is declared."""
    files = [role.file, *([role.dropin()] * bool(role.dropin_text()))]
    return ''.join(f'{hashlib.sha256(_under(root, name).read_bytes()).hexdigest()}  {name}\n' for name in files)


def _under(root: Path, name: str) -> Path:
    """*name* (absolute on the host) under *root*."""
    return root / Path(name).relative_to(Path(name).anchor)


def _restarted(role: Gitea, root: Path) -> bool:
    stamp = _under(root, f'{role.file}{_STAMP}')
    return stamp.is_file() and stamp.read_text(encoding='utf-8').split() == _digests(role, root).split()


def _install_dropin(role: Gitea, root: Path, done: dict[str, str]) -> bool:
    """Write (or remove) the memory drop-in, record it in *done*; whether it changed."""
    path = _under(root, role.dropin())
    text = role.dropin_text()
    relative = path.relative_to(root).as_posix()
    if not text:
        if not path.is_file():
            return False
        path.unlink()
        done[relative] = 'removed'
        return True
    if path.is_file() and path.read_text(encoding='utf-8') == text:
        done[relative] = 'unchanged'
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')
    done[relative] = 'written'
    return True


def _owner(path: Path) -> tuple[int, int]:
    """The user and group ids *path* belongs to."""
    held = path.stat()
    return held.st_uid, held.st_gid


def own_backup(live: Path) -> None:
    """Give *live*'s backup the owner of *live*, so whoever reads the one reads the other; a link is never followed."""
    backup = live.with_name(f'{live.name}{_BACKUP}')
    if backup.is_file() and not backup.is_symlink() and _owner(backup) != (owner := _owner(live)):
        shutil.chown(backup, *owner, follow_symlinks=False)


def install_gitea(role: Gitea | None, root: Path, done: dict[str, str]) -> list[str]:
    """Merge the declared keys (backup first) and the memory drop-in into *done*; the one restart owed, if any."""
    if role is None:
        return []
    live = _live(role, root)
    old = live.read_bytes().decode('utf-8')
    new = merged(old, role.lines())
    relative = live.relative_to(root).as_posix()
    if new != old:
        shutil.copy2(live, live.with_name(f'{live.name}{_BACKUP}'))
        with live.open('w', encoding='utf-8', newline='') as handle:  # in place: owner and mode kept
            handle.write(new)
        done[relative] = 'written'
    else:
        done[relative] = 'unchanged'
    own_backup(live)
    changed = _install_dropin(role, root, done) or new != old
    return [] if not changed and _restarted(role, root) else [restart_step(role)]


def restart(role: Gitea, root: Path, run: Runner) -> bool:
    """Reload units, restart the declared service and stamp the digests it loaded (the live :func:`restart_step`)."""
    if run(['systemctl', 'daemon-reload']) != 0 or run(['systemctl', 'restart', role.service]) != 0:
        return False
    _live(role, root)
    _under(root, f'{role.file}{_STAMP}').write_text(_digests(role, root), encoding='utf-8')
    return True


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    """``gitea show [--root <dir>]``, through *add* (the verbs' ``add_parser``)."""
    gitea = add('gitea', help='read the declared [ops.gitea] app.ini keys, live against declared')
    gitea.add_argument('action', choices=('show',))
    gitea.add_argument('--root', type=Path, default=Path('/'), help='read the app.ini under this root (a test root)')


def live_values(text: str, declared: Mapping[str, Mapping[str, str]]) -> dict[str, dict[str, str | None]]:
    """``{section: {key: live value or None}}`` for every declared key, read from the section's first span."""
    lines = text.splitlines()
    starts = [(i, name) for i, line in enumerate(lines) if (name := _header(line)) is not None]
    out: dict[str, dict[str, str | None]] = {}
    for section, keys in declared.items():
        span = next(((i, starts[n + 1][0] if n + 1 < len(starts) else len(lines))
                     for n, (i, name) in enumerate(starts) if name == section), None)  # fmt: skip
        found = {} if span is None else {
            key: lines[j].split('=', 1)[1].strip() for j in range(span[0] + 1, span[1]) if (key := _key(lines[j]))
        }  # fmt: skip
        out[section] = {key: found.get(key) for key in keys}
    return out


def show(role: Gitea, root: Path) -> list[str]:
    """One line per declared key: its live value, its declaration and whether it holds; secret values masked."""
    declared = role.lines()
    lines: list[str] = []
    for section, keys in live_values(_live(role, root).read_text(encoding='utf-8'), declared).items():
        for key, live in keys.items():
            want = declared[section][key]
            verdict = 'ABSENT' if live is None else 'holds' if live == want else 'DIFFERS'
            masked = SECRET_KEY.search(key) is not None
            said = 'absent' if live is None else f'live {_MASK if masked else live}'
            lines.append(f'[{section}] {key}: {said}, declared {_MASK if masked else want} -- {verdict}')
    return lines
