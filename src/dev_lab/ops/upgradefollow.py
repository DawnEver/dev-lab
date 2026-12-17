"""``upgrade --follow``: a host upgrades ITSELF to the tip of the branch ``[ops.upgrade] follow`` declares.

User ruling 2026-11-13: a forge host should not need a consent code per dev-lab upgrade. The DECLARATION is the
authorization: ``follow`` is a boundary key (:mod:`dev_lab.ops.configdoor`), so it is set only by a consented
``config apply``, and from then on the ``schedule`` timer (rendered by :mod:`dev_lab.ops.install`) runs this verb.
No ``follow`` -- today's behavior: upgrades are the consented plan step or the operator's bare verb only.

One tick reads the branch into a persistent bare cache (``<home>/upgrade-follow/source.git``, so a tick fetches
only what moved) and judges the step from the installed sha to the branch tip:

* the tip IS the installed sha, or is behind it (the host runs a newer line): nothing to do, nothing recorded;
* the installed sha is not an ancestor of the tip (a rewritten or foreign branch): REFUSED -- not a fast-forward;
* the installed sha is an ancestor but not on the tip's FIRST-PARENT line (it reached the branch only through a
  merged side branch): REFUSED -- the host never stood on this branch's line;
* otherwise the tip is installed by THE SAME PATH every upgrade takes (:func:`dev_lab.ops.upgrade.run`): the lock's
  family pins, the self-check, and on a failed check the rollback to the installed sha.

Every attempt that is not a no-op is ONE audit line (``from``, ``to``, ``result``, ``detail``, ``at``) in
``<home>/upgrade-follow/audit.jsonl``, and a refusal or a failure is alerted -- once while it stands: a tick that
would repeat the last line exactly records and alerts nothing -- unless that line's alert reached no channel, so an
undelivered alert is sent again next tick (``alerted``). NO FAILURE IS QUIET (2026-11-29: the timer sat FAILED for
days, nobody told): a tick that RAISES -- an unreadable branch, a dead fetch -- is a ``failed`` line and an alert as
well, and every failed detail names its door (:func:`door`): the interpreter mismatch names the rebuild
(:mod:`dev_lab.ops.upgraderebuild`), anything else the unit's journal.

AN INSTALL IS PROVEN BY THE SUPERVISOR'S FIRST CYCLE ON IT, OR ROLLED BACK (2026-12-07: forge-a1's supervisor never
cycled again after its own upgrade 15ce72ae -> d3f10b39, and the self-check -- a fresh import -- had passed). The
running supervisor exits after the cycle that sees its code moved and systemd starts it on the new code, so the
upgrader cannot wait for that inline; the NEXT follow tick judges it, before anything else, from the host's status
card (``[ops.status]``, :mod:`dev_lab.supervise.card`). A card written AND started after the ``installed`` line
proves it (a ``proven`` line, no alert). Short of that within :func:`~dev_lab.supervise.daemon.watchdog_seconds`
of the install, the tick reinstalls the ``from`` commit by the same locked path, restarts the supervisor unit
(:data:`~dev_lab.ops.installunits.SUPERVISE`: the dead one may sit in systemd's start limit) and records an
``unproven`` line, alerted; that tip is then refused until the branch moves. A host declaring no card cannot be
proven here: its install stands, and only the other hosts' watch of the card (:mod:`dev_lab.dev.forgefleet`) and the
unit's own watchdog stand behind it. A tip so broken the follow tick itself cannot import cannot roll back either
-- the same watch is what says so.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.netverb import run_network_verb
from dev_lab.ops import upgrade, upgradegate, upgraderebuild
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.statelock import exclusive
from dev_lab.supervise import card as status_card
from dev_lab.supervise.daemon import watchdog_seconds

__all__ = ['AUDIT', 'LOG', 'PROVEN', 'TIMER', 'UNPROVEN', 'Line', 'LineReader', 'door', 'follow', 'read_line']

#: The audit file, under ``[ops] home``.
AUDIT: Final = 'upgrade-follow/audit.jsonl'
_CACHE: Final = 'upgrade-follow/source.git'
#: The follow timer's unit name, after the ops unit prefix (:mod:`dev_lab.ops.installunits` renders it).
TIMER: Final = 'upgrade-follow'
#: Where a tick's full output is: the follow timer's service journal.
LOG: Final = f"journalctl -u '*-{TIMER}.service'"
#: The audit result of an install whose supervisor then cycled on the new code.
PROVEN: Final = 'proven'
#: The audit result of an install whose supervisor did not cycle on it in time: the ``from`` commit was restored.
UNPROVEN: Final = 'unproven'
_QUIET: Final = frozenset({'installed', PROVEN})

#: The host's status card as its supervisor last wrote it, or None when there is none to read.
type CardReader = Callable[[], dict[str, object] | None]


@dataclass(frozen=True)
class Line:
    """The followed branch as seen from the installed sha: its tip, dev-lab's lock there, and how the two relate."""

    tip: str
    lock: str
    behind: bool
    fast_forward: bool
    on_line: bool


#: ``(source, branch, installed sha) -> Line``.
type LineReader = Callable[[str, str, str], Line]


def _git(repo: Path, *args: str) -> tuple[int, str]:
    done = _door.run(['git', '-C', str(repo), *args], check=False, capture_output=True, text=True, encoding='utf-8',
                     env=unlocated())  # fmt: skip
    return done.returncode, done.stdout


def read_line(source: str, branch: str, installed: str, *, cache: Path | None = None) -> Line:
    """Fetch *branch* of *source* into *cache* (a scratch repo when ``None``) and relate its tip to *installed*."""
    if cache is None:
        with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}follow-') as scratch:
            return read_line(source, branch, installed, cache=Path(scratch) / 'source.git')
    if not (cache / 'HEAD').is_file():
        cache.mkdir(parents=True, exist_ok=True)
        _git(cache, 'init', '-q', '--bare')
    ref = f'refs/follow/{branch}'
    report = run_network_verb(['git', '-C', str(cache), 'fetch', '-q', '--no-tags', source, f'+{branch}:{ref}'],
                              env=unlocated())  # fmt: skip
    if not report.ok:
        raise ValueError(report.remedy)
    tip = _git(cache, 'rev-parse', ref)[1].strip()
    code, lock = _git(cache, 'show', f'{tip}:uv.lock')
    if code != 0:
        msg = f'{branch} at {tip} holds no uv.lock'
        raise ValueError(msg)
    known = _git(cache, 'cat-file', '-e', f'{installed}^{{commit}}')[0] == 0
    ancestor = known and _git(cache, 'merge-base', '--is-ancestor', installed, tip)[0] == 0
    behind = known and _git(cache, 'merge-base', '--is-ancestor', tip, installed)[0] == 0
    on_line = ancestor and installed in _git(cache, 'rev-list', '--first-parent', tip)[1].split()
    return Line(tip=tip, lock=lock, behind=behind, fast_forward=ancestor, on_line=on_line)


def _last(path: Path) -> dict[str, str]:
    try:
        rows = path.read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return {}
    return json.loads(rows[-1]) if rows else {}


def door(config: OpsConfig, detail: str) -> str:
    """*detail* with its door: the rebuild for an interpreter the target refuses, else the unit's journal."""
    refused = upgraderebuild.mismatch(detail)
    if refused is None or config.upgrade is None:
        return f'{detail} -- the full output: {LOG}'
    version, spec = refused
    role = config.upgrade
    return (
        f'{detail} -- [ops] python is Python {version} and the target requires {spec}: an upgrade rebuilds the venv '
        f'on a fitting Python (dev_lab.ops.upgraderebuild), so this installed dev-lab predates it; bootstrap once: '
        f'{upgraderebuild.bootstrap_door(role.source, role.follow or role.ref, str(config.path), spec)}'
    )


def _record(config: OpsConfig, alert: Callable[[str, str], bool], row: dict[str, str]) -> None:
    """Append *row* and alert a non-install -- unless the last line already says exactly this AND was delivered."""
    path = config.home / AUDIT
    last = _last(path)
    said = {key: value for key, value in last.items() if key not in {'at', 'alerted'}}
    if said == row and last.get('alerted') != 'no':
        return
    title = f'upgrade --follow {row["result"].upper()}: {row["to"][:12] or "no tip"}'
    alerted = row['result'] in _QUIET or alert(title, row['detail'])
    with path.open('a', encoding='utf-8') as audit:
        stamp = datetime.now(UTC).isoformat(timespec='seconds')
        audit.write(json.dumps({**row, 'at': stamp, **({} if alerted else {'alerted': 'no'})}) + '\n')


def follow(
    config: OpsConfig,
    *,
    alert: Callable[[str, str], bool],
    line: LineReader | None = None,
    install: upgrade.Runner | None = None,
    probe: upgrade.Runner = upgrade.run_check,
    fetch: upgrade.Fetcher = upgrade.fetch_lock,
    candidate: Callable[[OpsConfig], str | None] | None = None,
    stage: upgradegate.Stager = upgradegate.staged,
    card: CardReader | None = None,
    restart: upgrade.Runner = upgrade.run_check,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[int, str]:
    """One tick (see the module docstring); the exit code (0 done or nothing to do, 1 rolled back, 2 refused).

    *card* reads the host's status card (default: ``[ops.status] file``; none declared, no proof is asked);
    *restart* runs the supervisor unit's restart after a rollback.
    """
    role = config.upgrade
    if role is None or not role.follow:
        return 2, f'refused: {config.path} declares no follow in [ops.upgrade]; upgrades stay consented'
    old = upgrade.commit(config, probe)
    state = config.home / AUDIT
    with exclusive(state.parent, what='upgrade follow'):
        if not old:  # [ops] python itself is broken or foreign: as loud as a failed install
            why = 'refused: no installed dev-lab commit is recordable (direct_url.json), so no rollback is possible'
            _record(config, alert, {'from': '', 'to': '', 'result': 'refused', 'detail': door(config, why)})
            return 2, why
        reader = card if card is not None else _card_file(config)
        if reader is not None and (said := _prove(config, old, reader, clock(), alert=alert, install=install,
                                                  fetch=fetch, probe=probe, restart=restart)):  # fmt: skip
            return said
        try:
            return _tick(config, old, alert=alert, line=line, install=install, probe=probe, fetch=fetch,
                         candidate=candidate, stage=stage)  # fmt: skip
        except (OSError, ValueError) as broke:
            said = door(config, f'failed: the tick raised {type(broke).__name__}: {broke}')
            _record(config, alert, {'from': old, 'to': '', 'result': 'failed', 'detail': said})
            return 1, said


def _card_file(config: OpsConfig) -> CardReader | None:
    """The reader of ``[ops.status] file``, or None when the host declares no card."""
    if config.status is None:
        return None
    path = Path(config.status.file)
    return lambda: status_card.read(path)


def _prove(
    config: OpsConfig,
    old: str,
    card: CardReader,
    now: datetime,
    *,
    alert: Callable[[str, str], bool],
    install: upgrade.Runner | None,
    fetch: upgrade.Fetcher,
    probe: upgrade.Runner,
    restart: upgrade.Runner,
) -> tuple[int, str] | None:
    """The pending install's proof (the module docstring): None once nothing is pending, else this tick's answer."""
    last = _last(config.home / AUDIT)
    if last.get('result') != 'installed' or last.get('to') != old:
        return None
    since = datetime.fromisoformat(last['at'])
    found = card() or {}
    row = {'from': last['from'], 'to': old}

    def after(key: str) -> bool:
        return bool(found.get(key)) and datetime.fromisoformat(str(found[key])) > since

    if after('at') and after('started'):
        _record(config, alert, {**row, 'result': PROVEN, 'detail': f'the supervisor cycled on {old} at {found["at"]}'})
        return None
    bound = timedelta(seconds=watchdog_seconds(config.merged))
    if now - since <= bound:
        return 0, f"awaiting the supervisor's first cycle on {old} (installed {last['at']}, bound {bound})"
    seen = f'last cycle {found.get("at") or "none"}, started {found.get("started") or "unknown"}'
    code, out = upgrade.install_locked(config, last['from'], install, fetch)
    if code != 0 or upgrade.commit(config, probe) != last['from']:
        said = f'{out.strip()[-300:]}' if code != 0 else 'the reinstall left another commit installed'
        why = (f'failed: the supervisor wrote no cycle on {old} within {bound} of its install at {last["at"]} '
               f'({seen}), and restoring {last["from"]} FAILED ({said})')  # fmt: skip
        _record(config, alert, {**row, 'result': 'failed', 'detail': door(config, why)})
        return 1, why
    from dev_lab.ops.installunits import SUPERVISE  # noqa: PLC0415 -- installunits imports this module

    unit = f'{SUPERVISE}.service'
    restarted, said = restart(['systemctl', 'restart', unit])
    restart_said = f'restarted {unit}' if restarted == 0 else f'restarting {unit} FAILED ({said.strip()[-200:]})'
    why = (f'unproven: the supervisor wrote no cycle on {old} within {bound} of its install at {last["at"]} '
           f'({seen}); restored {last["from"]} and {restart_said}; {old} is refused until the branch moves -- '
           f'the old journal: journalctl -u {unit}')  # fmt: skip
    _record(config, alert, {**row, 'result': UNPROVEN, 'detail': why})
    return 1, why


def _tick(
    config: OpsConfig,
    old: str,
    *,
    alert: Callable[[str, str], bool],
    line: LineReader | None,
    install: upgrade.Runner | None,
    probe: upgrade.Runner,
    fetch: upgrade.Fetcher,
    candidate: Callable[[OpsConfig], str | None] | None,
    stage: upgradegate.Stager,
) -> tuple[int, str]:
    """The tick under the state lock, from the installed *old* (see the module docstring)."""
    role = upgrade.upgrade_role(config)
    seen = (line or partial(read_line, cache=config.home / _CACHE))(role.source, role.follow, old)
    if seen.tip == old or seen.behind:
        return 0, f'nothing to do: dev-lab {old} is at or ahead of {role.follow} ({seen.tip})'
    row = {'from': old, 'to': seen.tip}
    if (last := _last(config.home / AUDIT)).get('result') == UNPROVEN and last.get('to') == seen.tip:
        return 2, f'refused: {seen.tip} already failed its first-cycle proof ({last["at"]}); waiting for a new tip'
    if not seen.fast_forward:
        why = f'refused: {seen.tip} ({role.follow}) is not a fast-forward from the installed {old}'
        _record(config, alert, {**row, 'result': 'refused', 'detail': why})
        return 2, why
    if not seen.on_line:
        why = f'refused: the installed {old} is not on the first-parent line of {role.follow} at {seen.tip}'
        _record(config, alert, {**row, 'result': 'refused', 'detail': why})
        return 2, why

    def pinned(source: str, ref: str) -> tuple[str, str]:  # the tip judged IS the tip installed
        return (seen.tip, seen.lock) if ref == role.ref else fetch(source, ref)

    code, said = upgrade.run(config, install=install, probe=probe, fetch=pinned, candidate=candidate, stage=stage)
    result = 'installed' if code == 0 else 'rolled-back' if 'restored' in said else 'failed'
    said = said if code == 0 else door(config, said)
    _record(config, alert, {**row, 'result': result, 'detail': said})
    return (0 if code == 0 else 1), said
