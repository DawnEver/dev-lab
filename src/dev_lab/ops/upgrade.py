"""``upgrade``: install dev-lab into ``[ops] python``'s environment at the tip of the CONFIGURED ref and source.

Its bare form takes no argument, so an operator allowed exactly this command (sudo) installs only the configured
integration tip -- never a sha or URL of their choosing. Every input is ``[ops.upgrade]``
(:class:`dev_lab.ops.config.Upgrade`).

The ref may be red or carry break-glassed untested code, and this host runs break-glass -- the tool that repairs a bad
tip -- from this very install (user ruling 2026-11-06). So an upgrade PROVES ITSELF OR ROLLS BACK: it records the
installed commit first (refusing to install when none is recordable), installs the tip, then self-checks in a fresh
``[ops] python`` (:func:`checks`); a failed check reinstalls the recorded commit from the same source.

THE LOCK IS THE ONE SOURCE OF THE FAMILY'S REVISIONS (2026-11-08). dev-lab is installed at the exact commit the ref
names, together with every git package dev-lab's own ``uv.lock`` pins AT THAT COMMIT (lab-commons, ai-lab), passed as
uv overrides derived from the lock (:func:`locked_family`). A hand-written override file was a second source: the
hosts pinned an old lab-commons the upgraded dev-lab could not import, and the judge died. A rollback reinstalls the
old commit with the old commit's lock.

AN UPGRADE IS A PLAN STEP (2026-11-13: it needed a held session of its own, so a second code). ``upgrade --sha S
--credential F`` (:func:`planned`) redeems one :data:`ACTION` credential whose subject is S, so the user approves the
exact revision in the plan's digest; ``upgrade --subject`` prints the declared ref's tip (:func:`subject`). The host
installs S only when S IS that tip -- an older or foreign sha is refused before the credential is spent, so the
consented form installs nothing the bare verb could not -- and an S already installed is done again without
spending it (idempotent: a resumed plan re-runs the step harmlessly). The bare ``upgrade`` stays the operator's
argument-less sudo door.

THE TARGET NAMES ITS PYTHON (2026-11-29): when ``[ops] python`` cannot satisfy the target's ``requires-python``, the
upgrade rebuilds that venv in place on a fitting interpreter first (:mod:`dev_lab.ops.upgraderebuild`); a failure
there restores the old venv instead of reinstalling the old commit. :data:`REBUILDS` says so to a preflight.
"""

from __future__ import annotations

import importlib.metadata
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import boxmigrate
from dev_lab.dev._dep_project import follow_pin
from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.netverb import run_network_verb
from dev_lab.ops import configdoor, upgradegate, upgraderebuild
from dev_lab.ops.config import OpsConfig, Upgrade

__all__ = [
    'ACTION',
    'REBUILDS',
    'checks',
    'command',
    'commit',
    'failed_check',
    'fetch_lock',
    'gate',
    'install_locked',
    'locked_family',
    'planned',
    'run',
    'run_check',
    'running_commit',
    'subject',
    'upgrade_role',
]

#: Runs a command line; its exit code and stdout.
type Runner = Callable[[Sequence[str]], tuple[int, str]]

#: ``(source, ref)`` -> the commit the ref names and dev-lab's ``uv.lock`` text at that commit.
type Fetcher = Callable[[str, str], tuple[str, str]]

#: The consent action of one ``upgrade --sha`` (:mod:`dev_lab.ops.consent.actions`).
ACTION: Final = 'ops.upgrade'

#: This upgrade rebuilds ``[ops] python`` on the target's Python; a preflight reads it off the installed module.
REBUILDS: Final = True

#: Redeems a credential on one subject (:func:`dev_lab.ops.consent.client.redeem`); raises when it does not.
type Redeem = Callable[[object, str], object]

#: Seconds one self-check may take before it counts as failed.
CHECK_TIMEOUT = 120

#: The judge's reviewer package; a judge host installs it, pinned by dev-lab's lock (:func:`locked_family`).
REVIEWER = 'ai-lab'

#: The package this upgrade installs itself; every OTHER git package of its lock is pinned by override.
_SELF = 'dev-lab'
_GIT = re.compile(r'^(?P<url>[^?#]+)(?:\?[^#]*)?#(?P<sha>[0-9a-f]{40})$')

_COMMIT = (
    'import importlib.metadata as m, json\n'
    "try: d = m.distribution('dev-lab').read_text('direct_url.json')\n"
    'except m.PackageNotFoundError: d = None\n'
    "print(json.loads(d).get('vcs_info', {}).get('commit_id', '') if d else '')"
)
_LOADS = (
    'import sys\nfrom pathlib import Path\nimport dev_lab.ops\nfrom dev_lab.ops.config import load\n'
    'load(Path(sys.argv[1]))'
)


def locked_family(lock: str) -> list[str]:
    """The ``name[extras] @ git+url@sha`` override lines for every git-sourced package of *lock* but dev-lab itself.

    An override REPLACES the requirement it overrides, extras and all, so each line names every extra the lock's
    packages ask of it. Measured 2026-12-31 on a host rebuilt from nothing: ``lab-commons`` came without its ``paths``
    and the self-check died on its import; older hosts still held the package from before the overrides.
    """
    packages: list[dict[str, Any]] = tomllib.loads(lock).get('package', [])
    asked: dict[str, set[str]] = {}
    for needed in (one for package in packages for one in _needs(package)):
        asked.setdefault(needed['name'], set()).update(needed.get('extra', ()))
    lines: list[str] = []
    for package in packages:
        git = package.get('source', {}).get('git', '')
        if package.get('name') == _SELF or not (found := _GIT.match(git)):
            continue
        extras = ','.join(sorted(asked.get(package['name'], ())))
        lines.append(f'{package["name"]}{f"[{extras}]" if extras else ""} @ git+{found["url"]}@{found["sha"]}')
    return sorted(lines)


def _needs(package: dict[str, Any]) -> list[dict[str, Any]]:
    """What the locked *package* depends on, its optional parts' needs among them."""
    return [*package.get('dependencies', ()), *chain.from_iterable(package.get('optional-dependencies', {}).values())]


def fetch_lock(source: str, ref: str) -> tuple[str, str]:
    """The commit *ref* names in *source* and dev-lab's ``uv.lock`` there: a shallow fetch into a scratch repo."""
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}upgrade-') as scratch:
        git = ['git', '-C', scratch]
        env = unlocated()
        _door.run([*git, 'init', '-q'], check=True, capture_output=True, env=env)
        report = run_network_verb([*git, 'fetch', '-q', '--depth', '1', source, ref], env=env)
        if not report.ok:
            raise ValueError(report.remedy)
        sha = _door.run(
            [*git, 'rev-parse', 'FETCH_HEAD'], check=True, capture_output=True, text=True, encoding='utf-8', env=env
        ).stdout.strip()
        lock = _door.run(
            [*git, 'show', 'FETCH_HEAD:uv.lock'], check=True, capture_output=True, text=True, encoding='utf-8', env=env
        ).stdout
    return sha, lock


def command(config: OpsConfig, ref: str | None = None, override: Path | None = None) -> list[str]:
    """The exact ``uv pip install`` line ``[ops.upgrade]`` declares, at ``ref`` (default: the configured ref).

    *override* is the uv override file holding the lock's family pins (:func:`locked_family`). Refuses a config
    with no such table.
    """
    role = config.upgrade
    if role is None:
        msg = f'{config.path} enables no [ops.upgrade]'
        raise ValueError(msg)
    uv = role.uv or shutil.which('uv') or 'uv'
    extras = f'[{",".join(role.extras)}]' if role.extras else ''
    line = [uv, 'pip', 'install', '--python', config.python, '--reinstall-package', 'dev-lab']
    line += ['--override', str(override)] if override is not None else []
    return [*line, f'dev-lab{extras} @ git+{role.source}@{ref or role.ref}', *role.packages, *_reviewer(config)]


def _reviewer(config: OpsConfig) -> list[str]:
    """``ai-lab`` on a judge host that names no reviewer itself: the judge role implies it, the lock pins its rev."""
    packages = config.upgrade.packages if config.upgrade is not None else ()
    named = any(package.split('@')[0].split('[')[0].strip() == REVIEWER for package in packages)
    return [REVIEWER] if config.judge is not None and not named else []


def checks(config: OpsConfig, file: Path | None = None) -> dict[str, list[str]]:
    """The self-check, by name: each runs in a fresh ``[ops] python`` and must exit 0.

    ``loads`` imports ``dev_lab.ops`` and loads this host's own config, so every role it declares parses;
    ``breakglass`` runs the break-glass verb's ``--help`` -- the repair tool's door, with no side effect.
    """
    path = str(file or config.path)
    return {
        'loads': [config.python, '-c', _LOADS, path],
        'breakglass': [config.python, '-m', 'dev_lab.ops', '--config', path, 'breakglass', '--help'],
    }


def run_check(argv: Sequence[str]) -> tuple[int, str]:
    """Run one self-check *argv* in a fresh process; its exit code (124 on timeout) and stdout."""
    try:
        done = _door.run(
            list(argv), check=False, capture_output=True, text=True, encoding='utf-8', timeout=CHECK_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return 124, f'timed out after {CHECK_TIMEOUT} s'
    said = done.stdout if done.returncode == 0 else f'{done.stdout}{done.stderr}'  # a failure names its cause
    return done.returncode, said


def _install(argv: Sequence[str]) -> tuple[int, str]:
    report = run_network_verb(argv)
    return report.returncode, report.attempts[-1].output if report.attempts else ''


#: Prints the uv pin of the dev-lab the ``[ops] python`` imports -- the NEW one, right after an install.
PIN_PROBE: Final = 'from dev_lab.dev.lockcheck import uv_version; print(uv_version())'


def follow_uv(config: OpsConfig, probe: Runner = run_check) -> str:
    """Move the host's uv to the pin of the dev-lab just installed (:func:`~dev_lab.dev._dep_project.follow_pin`).

    ``''`` once it is there; else why it is not -- the upgrade stands, and the line says the uv did not follow.
    """
    code, out = probe([config.python, '-c', PIN_PROBE])
    if code != 0 or not out.strip():
        return 'the new pin is unreadable; uv left as it is'
    role = config.upgrade
    uv = (role.uv if role is not None else '') or shutil.which('uv')
    return follow_pin(uv, out.strip()) if uv else 'this host has no uv on PATH'


def running_commit() -> str:
    """The vcs commit of the dev-lab THIS interpreter runs (its ``direct_url.json``); empty when none is recordable.

    The in-process twin of :func:`commit`'s probe (``_COMMIT`` runs the same read in ``[ops] python``): a server
    names the version it answers with by it.
    """
    try:
        found = importlib.metadata.distribution(_SELF).read_text('direct_url.json')
    except importlib.metadata.PackageNotFoundError:
        return ''
    return str(json.loads(found).get('vcs_info', {}).get('commit_id', '')) if found else ''


def commit(config: OpsConfig, probe: Runner = run_check) -> str:
    """The installed dev-lab's vcs commit (its ``direct_url.json``); empty when none is recordable."""
    code, out = probe([config.python, '-c', _COMMIT])
    return out.strip() if code == 0 else ''


def failed_check(config: OpsConfig, probe: Runner, file: Path | None = None) -> str:
    """The first self-check that fails on *file* (default the live one), with its last line (the refused key)."""
    for name, argv in checks(config, file).items():
        code, said = probe(argv)
        if code != 0:
            last = said.strip().splitlines()[-1:] if said.strip() else []
            return f'{name} ({last[0][:300]})' if last else name
    return ''


def reviewed_candidate(config: OpsConfig) -> str | None:
    """The text of the reviewed config the host will run next (``[ops.config]``'s source), else ``None``."""
    if config.config_source is None:
        return None
    return configdoor.fetch(config.config_source, run=configdoor.git_with_env).host


def _candidate_loads(config: OpsConfig, probe: Runner, candidate: Callable[[OpsConfig], str | None]) -> str:
    """``''`` when the reviewed candidate passes every self-check under the tip; else why not (``none``: none)."""
    try:
        text = candidate(config)
    except configdoor.ConfigRefused as refused:
        return f'unread ({refused})'
    if text is None:
        return 'none'
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}candidate-') as scratch:
        file = Path(scratch) / config.path.name
        file.write_text(text, encoding='utf-8')
        return failed_check(config, probe, file)


def install_locked(config: OpsConfig, ref: str, install: Runner | None, fetch: Fetcher) -> tuple[int, str]:
    """Install dev-lab at the commit *ref* names, with that commit's locked family as overrides, then migrate.

    *install* defaults to uv's.

    LEDGER-MIGRATES-ON-INSTALL: the installed lab-commons refuses an unmigrated box ledger, so it is migrated
    (:func:`dev_lab.dev.boxmigrate.migrate`) before anything -- the supervisor's next cycle -- opens it; a failed
    migration fails the install (2026-12-07: the forge supervisor refused every cycle for 10.8 days).
    """
    if config.upgrade is None:
        msg = f'{config.path} enables no [ops.upgrade]'
        raise ValueError(msg)
    sha, lock = fetch(config.upgrade.source, ref)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}overrides-') as scratch:
        override = Path(scratch) / 'family.txt'
        override.write_text(''.join(f'{line}\n' for line in locked_family(lock)), encoding='utf-8')
        code, out = (install or _install)(command(config, sha, override))
    if code != 0:
        return code, out
    if rc := boxmigrate.migrate(config.python):
        rerun = ' '.join(boxmigrate.command(config.python))
        return rc, f'{out}\nbox ledger migration FAILED (exit {rc}); every cycle is refused until it succeeds: {rerun}'
    return code, out


def run(
    config: OpsConfig,
    *,
    install: Runner | None = None,
    probe: Runner = run_check,
    fetch: Fetcher = fetch_lock,
    follow: Callable[[OpsConfig, Runner], str] | None = None,
    candidate: Callable[[OpsConfig], str | None] | None = None,
    stage: upgradegate.Stager = upgradegate.staged,
    gated: str | None = None,
) -> tuple[int, str]:
    """Install the tip, self-check it, roll back to the recorded commit on failure; the exit code and what happened.

    The release gate goes first (:func:`gate`) unless the caller ran it (*gated*, its unchecked note). When ``[ops]
    python`` cannot satisfy the tip's ``requires-python``, its venv is rebuilt in place first and a failure restores
    the old venv (:func:`dev_lab.ops.upgraderebuild.rebuild`).
    """
    role = upgrade_role(config)
    old = commit(config, probe)
    if not old:
        return 2, 'refused: no installed dev-lab commit is recordable (direct_url.json), so no rollback is possible'
    tip, lock = fetch(role.source, role.ref)

    def pinned(source: str, ref: str) -> tuple[str, str]:  # the tip read IS the tip installed
        return (tip, lock) if ref == role.ref else fetch(source, ref)

    reviewed = candidate or reviewed_candidate
    if gated is None:
        refusal, gated = gate(config, tip, probe=probe, candidate=reviewed, stage=stage)
        if refusal:
            return 2, refusal
    install = install or _install
    attempt = _Attempt(config, old, install, probe, pinned, follow or follow_uv, reviewed, gated)
    if spec := upgraderebuild.unmet(config, lock, probe):
        return upgraderebuild.rebuild(config, spec, run=install, onto=lambda: attempt.onto(rollback=False))
    return attempt.onto(rollback=True)


def gate(
    config: OpsConfig,
    tip: str,
    *,
    probe: Runner,
    candidate: Callable[[OpsConfig], str | None],
    stage: upgradegate.Stager,
) -> tuple[str, str]:
    """``(refusal, unchecked)``: whether *tip* may be carried to this host (:func:`dev_lab.ops.upgradegate.weigh`)."""
    tree = stage(upgrade_role(config).source, tip)
    return upgradegate.weigh(config.python, config.path, lambda: candidate(config), target=tip, tree=tree, probe=probe)


@dataclass(frozen=True)
class _Attempt:
    """One install of the configured ref onto the recorded commit *old*, with what it runs through."""

    config: OpsConfig
    old: str
    install: Runner
    probe: Runner
    fetch: Fetcher
    follow: Callable[[OpsConfig, Runner], str]
    candidate: Callable[[OpsConfig], str | None]
    #: What the release gate could not check, said once in the line (``''``: it checked).
    note: str = ''

    def onto(self, *, rollback: bool) -> tuple[int, str]:
        """:meth:`landed`, with the release gate's note when it could not check."""
        code, said = self.landed(rollback=rollback)
        return code, f'{said}; {self.note}' if self.note else said

    def landed(self, *, rollback: bool) -> tuple[int, str]:
        """Install and self-check the tip; on a failed check reinstall *old* when *rollback*, else only report it."""
        config, probe = self.config, self.probe
        code, out = install_locked(config, upgrade_role(config).ref, self.install, self.fetch)
        if code != 0:
            return code, out.strip()
        new = commit(config, probe) or 'unknown'
        failed = failed_check(config, probe)
        if not failed:
            lagging = self.follow(config, probe)
            return 0, f'dev-lab {self.old} -> {new}' + (f'; {lagging}' if lagging else '')
        if not (pending := _candidate_loads(config, probe, self.candidate)):
            lagging = self.follow(config, probe)
            said = (f'dev-lab {self.old} -> {new}; config apply pending: the live file does not load under the tip '
                    f'({failed}); run config apply --credential <consent> now')  # fmt: skip
            return 0, said + (f'; {lagging}' if lagging else '')
        failed = f'{failed}; candidate {pending}' if pending != 'none' else failed
        if not rollback:
            return 1, f'self-check {failed} FAILED on tip {new}'
        code, out = install_locked(config, self.old, self.install, self.fetch)
        again = failed_check(config, probe) if code == 0 else 'reinstall'
        if again:
            return 1, (f'self-check {failed} FAILED on tip {new}; rollback to {self.old} ALSO FAILED ({again}): '
                       f'{out.strip()}')  # fmt: skip
        return 1, f'self-check {failed} FAILED on tip {new}; restored {self.old}'


def upgrade_role(config: OpsConfig) -> Upgrade:
    """*config*'s ``[ops.upgrade]``; refuses a config enabling none."""
    if config.upgrade is None:
        msg = f'{config.path} enables no [ops.upgrade]'
        raise ValueError(msg)
    return config.upgrade


def subject(config: OpsConfig, *, fetch: Fetcher = fetch_lock) -> str:
    """The :data:`ACTION` subject a plan grants: the sha the declared ``[ops.upgrade] ref`` names now."""
    role = upgrade_role(config)
    return fetch(role.source, role.ref)[0]


def planned(
    config: OpsConfig,
    sha: str,
    *,
    redeem: Redeem,
    credential: object,
    install: Runner = _install,
    probe: Runner = run_check,
    fetch: Fetcher = fetch_lock,
    candidate: Callable[[OpsConfig], str | None] = reviewed_candidate,
    stage: upgradegate.Stager = upgradegate.staged,
) -> tuple[int, str]:
    """Install *sha* as one consented plan step (see the module docstring); the exit code and what happened.

    The release gate (:func:`gate`) runs before the credential is redeemed: a refused tip spends nothing.

    Raises:
        ConsentRefused: the credential does not consent to *sha* (nothing is installed).

    """
    role = upgrade_role(config)
    if commit(config, probe) == sha:
        return 0, f'dev-lab already at {sha}; credential not spent'
    tip, lock = fetch(role.source, role.ref)
    if sha != tip:
        return 2, f'refused: {sha} is not the tip of [ops.upgrade] ref {role.ref} ({tip}); nothing spent'
    refusal, unchecked = gate(config, sha, probe=probe, candidate=candidate, stage=stage)
    if refusal:
        return 2, f'{refusal}; credential not spent'
    redeem(credential, sha)

    def pinned(source: str, ref: str) -> tuple[str, str]:  # the tip checked IS the tip installed
        return (tip, lock) if ref == role.ref else fetch(source, ref)

    return run(config, install=install, probe=probe, fetch=pinned, candidate=candidate, gated=unchecked)
