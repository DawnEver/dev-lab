"""THE MACHINE'S OWN HOOKS: session self-checks run from the machine's dev-lab environment, not a checkout's kit.

Measured 2026-11-29: a frozen checkout's rendered hooks ran its own, older kit, so a session there started deaf --
every handler the dispatcher runs is the one its checkout's environment carries. This row is a TRAMPOLINE: the
checkout's dispatcher runs ``python -m dev_lab.dev.machinehooks <event>`` (detached), which hands the payload to
``<stable python> -m dev_lab.dev.machinehooks run <event>``, the CURRENT environment of the machine's declared
``[repos] dev-lab`` (:func:`dev_lab.dev.forgefeedstatus.stable_python`), and relays what it says. So a check added
here reaches every session whose checkout carries this one row, however old the rest of its kit.

The checks (:func:`run`): both events -- the process REAPER (:mod:`dev_lab.dev.reap`, D496), which judges every
session's processes and so must be the machine's one kit: measured 2027-01-02, a lane's three-week-old reaper stopped
live runs the current one spares. A kit that is not the machine's only reports. ``SessionStart`` --
:mod:`dev_lab.dev.sessioncheck`; ``Stop`` -- :mod:`dev_lab.dev.sessionlanes`, then the machine's reclaim CLOCK
(:func:`dev_lab.dev.machinereclaim.detach`: a bounded background pass over every ``[repos]`` checkout, at most once per
interval; user ruling 2026-12-07).
Without a stable environment the checks run in-process and say why. A stable
environment that cannot run them (a stale kit: measured, an old ``lab-commons`` failing an import) is said by name --
its last error line and the door that refreshes the kit (``KIT-IMPORTS-OR-SAYS-SO``) -- then the checks run here.
Always 0.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

import lab_commons.launch as _door
from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ['EVENTS', 'main', 'run']

#: The events this row answers.
EVENTS: Final = ('SessionStart', 'Stop')
#: The bound of the stable interpreter's run (the row is detached: this bounds its background run).
_RUN_S: Final = 60


def run(event: str, payload: Mapping[str, object], *, out: TextIO, machine_kit: bool = True) -> None:
    """Say every line of *event*'s machine checks for *payload* on *out*, one per line.

    *machine_kit* off: this interpreter is a checkout's, standing in for the machine's, so the reaper stops nothing.
    """
    from dev_lab.dev import reap  # noqa: PLC0415 -- run-time only: the trampoline itself stays light

    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    out.writelines(line + '\n' for line in reap.lines(cwd, apply=machine_kit))
    if event == 'SessionStart':
        from dev_lab.dev import sessioncheck  # noqa: PLC0415 -- each event loads only its own checks

        said = sessioncheck.lines(cwd)
    else:
        from dev_lab.dev import sessionlanes  # noqa: PLC0415

        transcript = payload.get('transcript_path')
        said = sessionlanes.lines(
            cwd,
            Path(transcript) if isinstance(transcript, str) and transcript else None,
            str(payload.get('session_id') or ''),
        )
        said = [*said, *_reclaim()]
    out.writelines(line + '\n' for line in said)


def _reclaim() -> list[str]:
    """Start the machine's reclaim pass; nothing to say unless it could not start (said, never raised)."""
    from dev_lab.dev import machinereclaim  # noqa: PLC0415 -- Stop's own pass, loaded only on Stop

    try:
        machinereclaim.detach()
    except OSError as exc:
        return [f'reclaim did not start: {exc}; door: python -m dev_lab.dev.machinereclaim']
    return []


def _stable() -> str:
    from dev_lab.dev.forgefeedstatus import stable_python  # noqa: PLC0415 -- its imports are the forge's, run-time only

    return str(stable_python()[1])


def _spawn(argv: list[str], payload: str) -> str:
    """*argv*'s stdout; a run that failed raises :class:`subprocess.CalledProcessError` carrying its stderr."""
    done = _door.run(argv, input=payload, capture_output=True, text=True, encoding='utf-8', check=False, timeout=_RUN_S)
    if done.returncode:
        raise subprocess.CalledProcessError(done.returncode, argv, done.stdout, done.stderr)
    return str(done.stdout)


def _failed(python: str, failed: Exception) -> str:
    """The named line for a machine environment that did not run its checks: its last error and the kit's door."""
    from dev_lab.dev.forgefeedstatus import KIT_RULE, refresh_door  # noqa: PLC0415 -- run-time only, as _stable

    said_err = isinstance(failed, (subprocess.CalledProcessError, subprocess.TimeoutExpired))
    err = str(failed.stderr or '') if said_err else ''
    said = next((line.strip() for line in reversed(err.splitlines()) if line.strip()), str(failed))
    return (
        f'{KIT_RULE}: dev_lab.dev.machinehooks did not run in the machine environment {python} -- {said}. '
        f'Door: refresh the kit: {refresh_door()}; checking here'
    )


def main(
    argv: list[str] | None = None, *, stdin: TextIO | None = None, out: TextIO | None = None,
    stable: Callable[[], str] = _stable, spawn: Callable[[list[str], str], str] = _spawn,
) -> int:  # fmt: skip
    """``<event>``: the trampoline; ``run <event>``: the checks themselves, in this interpreter."""
    words = list(sys.argv[1:] if argv is None else argv)
    sink = out or sys.stdout
    local = words[:1] == ['run']
    event = words[1 if local else 0] if len(words) > int(local) else ''
    if event not in EVENTS:
        emit(f'usage: python -m dev_lab.dev.machinehooks [run] {{{"|".join(EVENTS)}}}', err=True)
        return 0
    text = (stdin or sys.stdin).read()
    try:
        loaded: object = json.loads(text or '{}')
    except ValueError:
        loaded = {}
    payload = cast('dict[str, object]', loaded) if isinstance(loaded, dict) else {}
    try:
        python = '' if local else stable()
    except LookupError as missing:
        sink.write(f'{missing}\n')  # said, then the checks run here: a session is never left without them
        run(event, payload, out=sink, machine_kit=False)
        return 0
    if not python or Path(python).resolve() == Path(sys.executable).resolve():
        run(event, payload, out=sink)
        return 0
    try:
        sink.write(spawn([python, '-m', 'dev_lab.dev.machinehooks', 'run', event], json.dumps(payload)))
    except (OSError, subprocess.SubprocessError) as failed:
        sink.write(_failed(python, failed) + '\n')
        run(event, payload, out=sink, machine_kit=False)
    return 0


if __name__ == '__main__':
    sys.exit(main())
