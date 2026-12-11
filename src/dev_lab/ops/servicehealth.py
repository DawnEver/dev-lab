"""THE DECLARED SERVICES' HEALTH, read without root: what a stalled service needs a person to see before a restart.

Gap 2026-12-11: forge-a1's Gitea stalled ~45 min (requests timing out at 30 s while Caddy answered in <0.3 s), and
nothing on the host said so or kept why. This module reads, never acts:

* :func:`declared_units` -- the units this host's config DECLARES or OWNS: ``[ops.gitea] service`` and every
  ``.service`` unit ``install`` renders (:func:`dev_lab.ops.install.files`). Only these may be restarted
  (:mod:`dev_lab.ops.servicerestart`); never an arbitrary unit.
* :func:`state` -- ``systemctl show -p`` :data:`PROPERTIES` of one unit.
* :func:`diagnosis` -- the journal tail, ``MemoryCurrent`` against the host's ``MemTotal``, the load average, the
  host's and the unit cgroup's memory pressure (PSI), and the latency of Gitea's local API (``[ops.gitea] api``).
* :func:`findings` -- the ``probe`` findings of the declared Gitea: not active, its API slow or failing
  (:data:`SLOW_S`), or its cgroup stalled on memory (:data:`STALLED_PCT`); each names the restart door.

Every read goes through an injected runner / reader / fetcher; an unreadable one is said, never guessed.
"""

from __future__ import annotations

import http.client
import subprocess
import time
import urllib.parse
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.ops.config import OpsConfig
from dev_lab.ops.install import files
from dev_lab.ops.probe import Finding

__all__ = [
    'PROPERTIES',
    'SLOW_S',
    'STALLED_PCT',
    'declared_units',
    'diagnosis',
    'fetch_latency',
    'findings',
    'read_text',
    'run',
    'shown',
    'state',
]

#: Runs an argv; its exit code and stdout.
type Runner = Callable[[Sequence[str]], tuple[int, str]]
#: Reads a file's text; raises ``OSError`` when it cannot.
type Reader = Callable[[str], str]
#: GETs a URL; ``(seconds taken, what answered or why not)``.
type Fetcher = Callable[[str], tuple[float, str]]

#: What a restart records before and after, and what a diagnosis reads first.
PROPERTIES: Final = ('ActiveState', 'MainPID', 'MemoryCurrent', 'NRestarts')
#: An API answer slower than this is a stalled service (Caddy answered in <0.3 s, Gitea timed out at 30 s).
SLOW_S: Final = 5.0
#: The unit cgroup's ``full avg60`` memory pressure (percent) above which it is stalled on memory.
STALLED_PCT: Final = 10.0
_JOURNAL_LINES: Final = 30
_TIMEOUT_S: Final = 30.0


def run(argv: Sequence[str]) -> tuple[int, str]:
    """Run *argv* read-only; its exit code and merged output (``127`` when the program is absent)."""
    try:
        done = _door.run(list(argv), check=False, capture_output=True, text=True, encoding='utf-8', timeout=60)
    except (OSError, subprocess.TimeoutExpired) as failed:
        return 127, str(failed)
    return done.returncode, done.stdout + done.stderr


def read_text(path: str) -> str:
    """The text of *path*."""
    return Path(path).read_text(encoding='utf-8')


def fetch_latency(url: str) -> tuple[float, str]:
    """GET *url*; ``(seconds, status or failure)``."""
    start = time.monotonic()
    parts = urllib.parse.urlsplit(url)
    kind = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
    connection = kind(parts.netloc, timeout=_TIMEOUT_S)
    try:
        connection.request('GET', parts.path or '/')
        said = str(connection.getresponse().status)
    except (OSError, http.client.HTTPException) as failed:
        said = f'failed: {failed}'
    finally:
        connection.close()
    return time.monotonic() - start, said


def declared_units(config: OpsConfig) -> tuple[str, ...]:
    """The units this host declares or owns (see the module docstring), sorted."""
    rendered = {path.rsplit('/', 1)[1] for path in files(config) if path.startswith('etc/systemd/system/')}
    owned = {unit for unit in rendered if unit.endswith('.service')}
    return tuple(sorted(owned | ({config.gitea.service} if config.gitea is not None else set())))


def state(unit: str, runner: Runner) -> dict[str, str]:
    """``systemctl show`` of *unit*: :data:`PROPERTIES` and its ``ControlGroup``; empty when unreadable."""
    code, out = runner(['systemctl', 'show', '-p', ','.join((*PROPERTIES, 'ControlGroup')), unit])
    if code != 0:
        return {}
    return dict(line.split('=', 1) for line in out.splitlines() if '=' in line)


def shown(found: dict[str, str]) -> str:
    """*found* as one line of :data:`PROPERTIES`; ``unreadable`` when empty."""
    return ' '.join(f'{key}={found.get(key, "?")}' for key in PROPERTIES) if found else 'unreadable'


def _kb(text: str, key: str) -> int | None:
    for line in text.splitlines():
        if line.startswith(f'{key}:'):
            return int(line.split()[1]) * 1024
    return None


def _full_avg60(text: str) -> float | None:
    for line in text.splitlines():
        if line.startswith('full '):
            fields = dict(word.split('=', 1) for word in line.split()[1:])
            return float(fields['avg60'])
    return None


def _read(reader: Reader, path: str) -> str:
    try:
        return reader(path)
    except OSError:
        return ''


def _api(config: OpsConfig) -> str:
    return f'{config.gitea.api.rstrip("/")}/api/v1/version' if config.gitea is not None and config.gitea.api else ''


def diagnosis(config: OpsConfig, unit: str, *, runner: Runner, reader: Reader, fetch: Fetcher) -> list[str]:
    """The read-only diagnosis of *unit* (see the module docstring), one fact per line."""
    found = state(unit, runner)
    lines = [f'state: {shown(found)}']
    total = _kb(_read(reader, '/proc/meminfo'), 'MemTotal')
    current = found.get('MemoryCurrent', '')
    if current.isdigit() and total:
        lines.append(f'memory {current} B of {total} B ({100 * int(current) // total}%)')
    else:
        lines.append(f'memory {current or "unreadable"} B of {total or "unreadable"} B')
    load = _read(reader, '/proc/loadavg').split()[:3]
    lines.append(f'load {" ".join(load) if load else "unreadable"}')
    for where, path in (('host', '/proc/pressure/memory'),
                        ('cgroup', f'/sys/fs/cgroup{found.get("ControlGroup", "")}/memory.pressure')):  # fmt: skip
        text = _read(reader, path) if where == 'host' or found.get('ControlGroup') else ''
        lines.append(f'{where} memory pressure: {" | ".join(text.split(chr(10))[:2]).strip() or "unreadable"}')
    if url := _api(config):
        seconds, said = fetch(url)
        lines.append(f'api {url}: {seconds:.2f} s ({said})')
    code, journal = runner(['journalctl', '-u', unit, '-n', str(_JOURNAL_LINES), '--no-pager', '-o', 'short-iso'])
    lines.append(f'journal (last {_JOURNAL_LINES} lines){"" if code == 0 else f", exit {code}"}:')
    return lines + [f'  {line}' for line in journal.splitlines()]


def findings(config: OpsConfig, *, run: Runner, read: Reader, fetch: Fetcher) -> list[Finding]:
    """The probe findings of the declared Gitea (see the module docstring); none without ``[ops.gitea]``."""
    if config.gitea is None:
        return []
    unit = config.gitea.service
    door = (f'restart it under one consent: `python -m dev_lab.ops --config {config.path} service restart --unit '
            f'{unit} --credential <ops.service.restart credential>`')  # fmt: skip
    found = state(unit, run)
    out: list[Finding] = []
    if found and found.get('ActiveState') != 'active':
        out.append(Finding(f'service|{unit}|state', found.get('ActiveState', '?'), f'{unit} is not active',
                           f'{shown(found)}; {door}'))  # fmt: skip
    if url := _api(config):
        seconds, said = fetch(url)
        if seconds > SLOW_S or not said.isdigit():
            out.append(Finding(f'service|{unit}|api', 'slow', f'{unit} API stalled',
                               f'{url} answered in {seconds:.2f} s ({said}); {door}'))  # fmt: skip
    pressure = _full_avg60(_read(read, f'/sys/fs/cgroup{found.get("ControlGroup", "")}/memory.pressure'))
    if found.get('ControlGroup') and pressure is not None and pressure > STALLED_PCT:
        out.append(Finding(f'service|{unit}|pressure', 'stalled', f'{unit} stalled on memory',
                           f'cgroup memory full avg60={pressure:.2f}% ({shown(found)}); {door}'))  # fmt: skip
    return out
