"""THE PER-USER HOST'S DECLARATION (PROPOSED; docs-src/dev/devlab-host.md, stages 0-1): Python declares, Rust executes.

``devlab-host`` (``rust/crates/dev/host``) supervises the child services this module declares and answers
``GET /health`` on loopback :data:`HOST_PORT` with the per-user bearer token the resident hook service already uses
(:func:`dev_lab.dev.hookserve.token`). It declares ONE child, the resident hook service itself
(:data:`~dev_lab.dev.agent_wiring.SERVICE_PORT`), warmed on the checkout. Stage 1 adds the POLICY: the host answers
``POST /hook/PreToolUse/...`` in-process over the checkout's ``deny-rules.json`` and hands a call a row fires on to
that child's engine (``/hook/PreToolUse?engine-only=1``); a checkout opts in with
``agent_guard --install --transport host``. Stage 2 (opt-in, ``--forge`` on ``serve``/``start``) adds the ``forge``
child, the machine's ONE forge reader (:mod:`dev_lab.dev.forgefeedhost`), and the host relays ``GET /forge/...`` to it:
``forgefeed await`` subscribes there instead of polling its inbox while the host serves it.

The declaration is rendered to :func:`config_path` (``~/.config/dev-lab/host.json``) on every verb, so the binary
always reads the current one and never parses Python. Verbs::

    python -m dev_lab.dev.devlabhost config   # render, print the path
    python -m dev_lab.dev.devlabhost serve [--forge]  # render, run the host in the foreground
    python -m dev_lab.dev.devlabhost start [--forge]  # render, start it detached unless it answers, wait for /health
    python -m dev_lab.dev.devlabhost status   # the running host's /health
    python -m dev_lab.dev.devlabhost stop     # stop the host and its children

The binary is cargo's release build of the workspace (``cargobox -- cargo build --release -p devlab-host``), found
under the machine's bound ``build`` root, else the checkout's ``target``; an absent binary is refused naming that door.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Final

from dev_lab.dev import storage
from dev_lab.dev._guard_repair import REPAIR_PATTERN, REPAIR_SEQUENCE
from dev_lab.dev.agent_wiring import HOST_PORT, HOST_START, RULES_REL, SERVICE_PORT
from dev_lab.dev.datedlog import dated_base, declared_output

__all__ = ['BUILD', 'HOST_PORT', 'binary', 'config_path', 'declaration', 'main', 'render']

#: The door that builds the binary; an absent binary names it.
BUILD: Final = 'python -m dev_lab.dev.cargobox -- cargo build --release -p devlab-host'
_CONFIG: Final = ('.config', 'dev-lab', 'host.json')
#: Restart backoff: the first delay, its cap, and how long a run counts as stable (the delay resets).
_BACKOFF_INITIAL_MS: Final = 500
_BACKOFF_MAX_MS: Final = 30_000
_STABLE_AFTER_MS: Final = 60_000
_START_WAIT_S: Final = 10.0
#: How long a fired call waits for the engine child to accept (a cold child is warming), and the engine's own budget:
#: both inside the row's five seconds (``HOOK_TIMEOUT_S``).
_ENGINE_WAIT_MS: Final = 1_500
_ENGINE_TIMEOUT_MS: Final = 3_000


def config_path(home: Path | None = None) -> Path:
    """Where the rendered declaration lives: ``~/.config/dev-lab/host.json``."""
    return (Path.home() if home is None else home).joinpath(*_CONFIG)


def binary(root: Path) -> Path:
    """The release ``devlab-host`` of *root*'s workspace: under the bound ``build`` root, else ``root/target``."""
    target = storage.bound_root('build', root) or root / 'target'
    return target / 'release' / ('devlab-host.exe' if sys.platform == 'win32' else 'devlab-host')


def declaration(root: Path, python: str, home: Path | None = None, *, forge: bool = False) -> dict[str, object]:
    """The host's config for checkout *root*: its port, token, dated log base and children, run by *python*.

    *forge* (stage 2, opt-in) adds the ``forge`` child, the machine's one forge reader, and the relay's ``forge`` block.
    """
    from dev_lab.dev.forgefeedhost import FORGE_PORT, WAIT_MAX_S  # noqa: PLC0415
    from dev_lab.dev.hookserve import state_path, token  # noqa: PLC0415 -- the token is made on first use

    token(home)
    offset = dt.datetime.now().astimezone().utcoffset() or dt.timedelta(0)
    hookserve = [python, '-m', 'dev_lab.dev.hookserve', 'serve', '--port', str(SERVICE_PORT), '--warm', str(root)]
    children = [{'name': 'hookserve', 'argv': hookserve, 'cwd': str(root)}]
    if forge:
        reader = [python, '-m', 'dev_lab.dev.forgefeedhost', 'serve', '--port', str(FORGE_PORT)]
        children.append({'name': 'forge', 'argv': reader, 'cwd': str(root)})
    return {
        'port': HOST_PORT,
        'token_file': str(state_path(home)),
        'log_base': str(dated_base(root, declared_output(root))),
        'utc_offset_s': int(offset.total_seconds()),
        'backoff_initial_ms': _BACKOFF_INITIAL_MS,
        'backoff_max_ms': _BACKOFF_MAX_MS,
        'stable_after_ms': _STABLE_AFTER_MS,
        'children': children,
        'forge': {'port': FORGE_PORT, 'wait_max_ms': int(WAIT_MAX_S * 1000)} if forge else None,
        'policy': {
            'rules_rel': RULES_REL,
            'engine_port': SERVICE_PORT,
            'engine_wait_ms': _ENGINE_WAIT_MS,
            'engine_timeout_ms': _ENGINE_TIMEOUT_MS,
            'repair_pattern': REPAIR_PATTERN,
            'repair_door': REPAIR_SEQUENCE,
            'host_door': HOST_START,
        },
    }


def render(root: Path, home: Path | None = None, *, forge: bool = False) -> Path:
    """Write *root*'s declaration (with the forge reader when *forge*) to :func:`config_path`; the path."""
    from dev_lab.dev.venvpointer import current_interpreter  # noqa: PLC0415

    path = config_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(declaration(root, current_interpreter(), home, forge=forge), indent=2) + '\n', encoding='utf-8'
    )
    return path


def _run(root: Path, verb: str, *, forge: bool = False) -> int:
    import lab_commons.launch as _door  # noqa: PLC0415

    exe = binary(root)
    if not exe.is_file():
        from lab_commons.log import emit  # noqa: PLC0415

        emit(f'[devlab-host] no binary at {exe.as_posix()} -- door: {BUILD}', err=True)
        return 2
    config = render(root, forge=forge) if verb in {'serve', 'start'} else config_path()
    if verb != 'start':
        return _door.run([str(exe), verb, str(config)], check=False).returncode
    if _door.run([str(exe), 'status', str(config)], check=False, capture_output=True).returncode == 0:
        return 0
    from dev_lab.dev.backgroundrun import detach_argv  # noqa: PLC0415

    detach_argv(root, ['serve', str(config)], python=exe)
    began = time.monotonic()
    while time.monotonic() - began < _START_WAIT_S:
        said = _door.run([str(exe), 'status', str(config)], check=False, capture_output=True, text=True)
        if said.returncode == 0:
            sys.stdout.write(said.stdout)
            return 0
        time.sleep(0.05)
    return _door.run([str(exe), 'status', str(config)], check=False).returncode


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.devlabhost config | serve|start [--forge] | status|stop``."""
    from dev_lab.dev.gitdirs import checkout_of  # noqa: PLC0415

    args = list(sys.argv[1:] if argv is None else argv)
    root = checkout_of(Path.cwd()) or Path.cwd()
    match args:
        case ['config']:
            sys.stdout.write(f'{render(root)}\n')
            return 0
        case [('serve' | 'start') as verb, '--forge']:
            return _run(root, verb, forge=True)
        case [('serve' | 'start' | 'status' | 'stop') as verb]:
            return _run(root, verb)
        case _:
            sys.stderr.write('usage: python -m dev_lab.dev.devlabhost config | serve|start [--forge] | status|stop\n')
            return 2


if __name__ == '__main__':
    raise SystemExit(main())
