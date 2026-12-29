"""The ops verbs a host role runs: install, promote, relock, judge, probe, backup, access, breakglass and gitea show.

Split out of :mod:`dev_lab.ops.__main__` (the one door's parser and routing); each verb is that docstring's. Every
verb alerts through :func:`alert`, every ``[alerts]`` channel.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lab_commons import launch
from lab_commons.config import section
from lab_commons.log import emit

from dev_lab.dev.familymanifest import FAMILY_TABLE
from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgework import Client
from dev_lab.ops import (
    access,
    backup,
    breakglass,
    breakglassforge,
    caddy,
    consentverbs,
    enableunits,
    forgeaudit,
    install,
    judge,
    offsite,
    pgroles,
    probe,
    promote,
    relock,
    retireunits,
    servicehealth,
    sshkey,
    totp,
    upgrade,
)
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.issuer import Issuer
from dev_lab.ops.consentrole import Consent
from dev_lab.ops.forgewho import declared_logins
from dev_lab.ops.giteaadmin import ForgeRefused
from dev_lab.ops.giteaini import plan as gitea_plan
from dev_lab.ops.giteaini import restart as gitea_restart
from dev_lab.ops.giteaini import restart_step as gitea_restart_step
from dev_lab.ops.giteaini import show as gitea_show
from dev_lab.ops.installunits import UNIT
from dev_lab.ops.request import version_line
from dev_lab.ops.statelock import StateBusy
from dev_lab.supervise.alert import Notifier
from dev_lab.supervise.alertlevel import BACKUP_FAILED, RELOCK_STUCK, Router
from dev_lab.supervise.notice import Context, Notice, host_label

__all__ = [
    'OPS_EVENT',
    'access_verb',
    'alert',
    'alerting',
    'backup_verb',
    'breakglass_verb',
    'consent_alerting',
    'gitea_show_verb',
    'install_verb',
    'judge_verb',
    'probe_verb',
    'promote_verb',
    'relock_verb',
    'show',
]


#: The ``event`` of every ops alert line on stderr.
OPS_EVENT: Final = 'dev_lab.ops.alert'
#: Where a promotion pass's full output is: its service journal.
PROMOTE_LOG: Final = f'journalctl -u {UNIT}-promote.service'
#: Where a relock pass's full output is.
RELOCK_LOG: Final = f'journalctl -u {UNIT}-relock.service'


def alert(config: OpsConfig, kind: str, title: str, detail: str) -> bool:
    """Route one ops alert of *kind* by its level; whether it was taken (paged, or recorded for the digest).

    User ruling, toolchain ledger 2026-12-10 (:mod:`dev_lab.supervise.alertlevel`): an unsolicited consent lockout
    pages; every other ops alert -- relock, promote, judge, backup, config, upgrade, breakglass, probe -- waits for the
    one daily digest. Its structured line goes to stderr (the unit's journal) every time.
    """
    notice = Notice(
        title,
        host=host_label(config.merged.get('notify', {})),
        context=Context(service='dev_lab.ops'),
        findings=(detail,),
    )
    alerts = config.merged.get('alerts', {})
    said = Router(alerts, Notifier(config.merged).send).alert(kind, notice)
    taken = [one.channel for one in said if one.ok]
    emit(
        json.dumps({'event': OPS_EVENT, 'kind': kind, 'subject': title, 'detail': detail, 'delivered': taken}), err=True
    )
    return bool(taken)


def alerting(config: OpsConfig, kind: str) -> Callable[[str, str], bool]:
    """:func:`alert` of *kind*, as the ``(title, detail)`` callback a verb is handed."""
    return lambda title, detail: alert(config, kind, title, detail)


def consent_alerting(config: OpsConfig) -> consentverbs.Alert:
    """The consent issuer's ``(title, detail)`` callback; a lockout gets its own kind (:func:`consentverbs.routed`)."""
    return consentverbs.routed(config, lambda kind, title, detail: alert(config, kind, title, detail))


def _secret(path: str) -> str:
    """The stripped text of the secret file at *path*."""
    return Path(path).read_text(encoding='utf-8').strip()


def show(link: str, *, uri_only: bool) -> None:
    """The enrollment to the enrolling terminal only (stdout, never a log): a QR to scan, or the bare URI."""
    if uri_only:
        emit(link)
        return
    drawn = totp.qr(link)
    if drawn is None:
        emit(link)
        emit('[ops] no QR: install dev-lab[ops] (segno) to draw one; scan or type this URI, it is shown once', err=True)
        return
    emit(drawn)
    emit('[ops] scan this QR into the Authenticator; it is shown once (--uri prints the bare URI instead)', err=True)


def _as_root() -> bool:
    """Whether this process runs as POSIX root (never on Windows)."""
    if sys.platform == 'win32':
        return False
    return os.geteuid() == 0


def _retire_and_join(config: OpsConfig, root: Path, *, live: bool) -> tuple[str, ...]:
    """Retire ``[ops] retired_units`` and join ``[ops.access] groups``: done when *live*, else the operator's steps."""
    role = config.access
    groups = role.groups if role is not None else ()
    if not live:
        joins = tuple(f'usermod --append --groups {group} {role.account}' for group in groups if role)
        return retireunits.steps(config.retired_units) + joins
    steps: tuple[str, ...] = ()
    for unit, state in retireunits.retire(config.retired_units, root).items():
        emit(f'{state:9} {unit} (retired_units)')
        steps += (f'journalctl --no-pager -u {unit}  (it did not disable)',) * (state == 'FAILED')
    missed = access.ensure_groups(role) if role is not None else ()
    for group in groups:
        emit(f'{"FAILED" if group in missed else "ensured":9} {role.account if role else ""} in group {group}')
    return steps + tuple(f'usermod --append --groups {group} {role.account}' for group in missed if role)


def _run(argv: list[str]) -> int:
    return launch.run(argv, check=False).returncode


def install_verb(config: OpsConfig, root: Path) -> int:
    """``install``: render this host's role files (as root: owned as the role declares); 2 when refused."""
    as_root = _as_root()
    try:
        if config.gitea is not None and (diff := gitea_plan(config.gitea, root)):
            emit(f'[ops install] [ops.gitea] app.ini changes:\n{diff}')
        done = install.install(config, root, chown=shutil.chown if as_root else None)
    except ValueError as refused:
        emit(f'[ops install] refused: {refused}', err=True)
        return 2
    for path, state in done.paths.items():
        emit(f'{state:9} {path}')
    steps = done.next_steps
    if as_root and root == Path('/'):  # the live host: enable what was rendered (#557); the rest is the operator's
        units, steps = enableunits.split(steps)
        failed = enableunits.enable(units)
        for unit in units:
            emit(f'{"FAILED" if unit in failed else "enabled":9} {unit}')
        steps += tuple(f'journalctl --no-pager -u {unit}  (it did not enable)' for unit in failed)
        steps += _retire_and_join(config, root, live=True)
        if config.gitea is not None and (owed := gitea_restart_step(config.gitea)) in steps:
            restarted = gitea_restart(config.gitea, root, _run)
            emit(f'{"restarted" if restarted else "FAILED":9} {config.gitea.service} (app.ini or drop-in changed)')
            steps = tuple(step for step in steps if step != owed) if restarted else steps
        steps = caddy.loaded(config.caddy, root, steps, _run)
        if config.postgres is not None:  # declared roles: ensured, like the units, only from a consented config
            ensured = pgroles.ensure(config.postgres)
            roles = ', '.join(sorted(config.postgres.roles))
            emit(f'{"ensured" if ensured else "FAILED":9} [ops.postgres] roles {roles}')
            steps += () if ensured else (pgroles.step(config.postgres),)
    else:
        steps += _retire_and_join(config, root, live=False)
        if config.postgres is not None:
            steps += (pgroles.step(config.postgres),)
    if steps:
        emit('\n'.join(['next, on the live host:', *(f'  {step}' for step in steps)]))
    return 0


def gitea_show_verb(config: OpsConfig, root: Path) -> int:
    """``gitea show``: each declared ``[ops.gitea]`` app.ini key, live against declared; 2 when refused."""
    if config.gitea is None:
        emit(
            f'[ops] {config.path} declares no [ops.gitea]; declare [ops.gitea.app_ini.<section>] KEY = value', err=True
        )
        return 2
    try:
        lines = gitea_show(config.gitea, root)
    except (ValueError, OSError) as refused:
        emit(f'[ops gitea] refused: {refused}', err=True)
        return 2
    for line in lines:
        emit(line)
    return 0


def promote_verb(config: OpsConfig) -> int:
    """``promote``: one promotion pass; each failed, refused or passing-over repo alerted -- no refusal is quiet.

    A pass that RAISES is alerted too, naming the unit's journal (2026-11-29: the promote unit sat FAILED unseen).
    """
    try:
        outcomes = promote.run(config)
    except (OSError, ValueError, LookupError, RuntimeError, ImportError) as broke:
        alert(config, 'promote', 'promote FAILED', f'{type(broke).__name__}: {broke} -- the full output: {PROMOTE_LOG}')
        return 1
    for outcome in outcomes:
        if outcome.state in {'failed', 'refused'} or outcome.alarmed:
            alert(config, 'promote', f'promote {outcome.state.upper()} {outcome.repo}', outcome.detail)
    return 1 if any(o.state == 'failed' for o in outcomes) else 0


def relock_verb(config: OpsConfig) -> int:
    """``relock``: one relock pass over ``[ops.relock]`` repos (user ruling D139); each failed repo alerted.

    A pass that RAISES is alerted too, naming the unit's journal.
    """
    try:
        outcomes = relock.run(config, page=alerting(config, RELOCK_STUCK))
    except (OSError, ValueError, LookupError, RuntimeError, ImportError) as broke:
        alert(config, 'relock', 'relock FAILED', f'{type(broke).__name__}: {broke} -- the full output: {RELOCK_LOG}')
        return 1
    for outcome in outcomes:
        if outcome.state == 'failed':
            alert(config, 'relock', f'relock FAILED {outcome.repo}', outcome.detail)
    return 1 if any(o.state == 'failed' for o in outcomes) else 0


def judge_verb(config: OpsConfig) -> int:
    """``judge``: one judging pass over ``[ops.judge]`` repos; each failed repo alerted."""
    if config.judge is None:
        emit(f'[ops] {config.path} enables no [ops.judge]', err=True)
        return 2
    failed = [o for o in judge.run(config) if o.state == 'failed']
    for outcome in failed:
        alert(config, 'judge', f'judge FAILED {outcome.repo}', outcome.detail)
    return 1 if failed else 0


def _read_input(source: str) -> str:
    """A secret from a file, or stdin for ``-``: never an argument, which a process listing would show."""
    return sys.stdin.read() if source == '-' else Path(source).read_text(encoding='utf-8')


def access_verb(config: OpsConfig, action: str, *, force: bool, uri_only: bool, secret_from: str) -> int:
    """``access enroll|adopt``: the access second factor, shown only to the enrolling terminal."""
    if config.access is None:
        emit(f'[ops] {config.path} enables no [ops.access]', err=True)
        return 2
    try:
        if action == 'adopt':
            emit(access.adopt(config, _read_input(secret_from)))
        else:
            show(access.enroll(config, force=force), uri_only=uri_only)
    except (totp.TotpRefused, ValueError, OSError) as refused:
        emit(f'[ops access] refused: {refused}', err=True)
        return 2
    return 0


def _backup_said(config: OpsConfig, verb: str, failed: str) -> None:
    """Tell the backup's reading: a *failed* pass alerts, and pages when the night before failed too (D289)."""
    title = f'backup {verb} FAILED'
    if failed:
        alert(config, 'backup', title, failed)
    host = host_label(config.merged.get('notify', {}))
    notice = Notice(f'{title} on two nights', host=host, context=Context(service='dev_lab.ops'), findings=(failed,))
    router = Router(config.merged.get('alerts', {}), Notifier(config.merged).send)
    try:
        router.state(BACKUP_FAILED, notice, active=bool(failed), key=verb)
    except OSError as unsaid:  # the record beside the machine file: a backup that stands is never failed by it
        emit(f'[ops backup] its state was not recorded: {unsaid}', err=True)


def backup_verb(config: OpsConfig, verb: str) -> int:
    """``backup export|pull``: one backup pass; a failure alerted, a second night's paged (:func:`_backup_said`)."""
    role = config.backup
    if role is None or not (role.dumpers if verb == 'export' else role.source):
        emit(f'[ops] {config.path} declares no backup {verb} side', err=True)
        return 2
    try:
        if verb == 'export':
            backup.export(role, sys.stdout.buffer)
            _backup_said(config, verb, '')
            return 0
        kept = backup.pull(role, datetime.now(UTC))
        files = sorted(path for path in kept.iterdir())
        if role.offsite is not None:
            offsite.upload(role.offsite, offsite.AwsCli(role.offsite), kept.name, files)
        emit(f'[ops backup] kept {kept} ({len(files)} file(s))' + (', off-site copied' if role.offsite else ''))
    except (backup.BackupRefused, OSError, ValueError) as failed:
        emit(f'[ops backup] {failed}', err=True)
        _backup_said(config, verb, str(failed) or type(failed).__name__)
        return 1
    _backup_said(config, verb, '')
    return 0


def _issuer(config: OpsConfig, role: Consent) -> Issuer:
    """The consent issuer of *role*, alerting through this host's channels."""
    return consentverbs.issuer(role, alert=consent_alerting(config), ca=config.ssh_ca)


def breakglass_verb(config: OpsConfig, verb: str) -> int:
    """``breakglass serve|tick``: the break-glass wave server, or one tick of it; 0 done, 2 refused, 1 failed.

    A role lock another session held past its wait is said as ``busy: ...`` (exit 1, no traceback): nothing was
    done, and the client sends an idempotent request again (:func:`dev_lab.dev.forgebreakglass.retrying`).
    """
    role = config.breakglass
    if role is None:
        emit(f'[ops] {config.path} enables no [ops.breakglass]', err=True)
        return 2
    os.environ.update(install.family_env(role))  # its roles binding comes from the family layer install rendered
    try:
        verifier, register = consentverbs.ends(config, alert=consent_alerting(config))
    except ConsentRefused as refused:
        emit(f'refused: {refused}', err=True)
        return 2
    server = breakglass.Server(
        config,
        forge_for=lambda url: breakglassforge.client_forge(
            role, url, secret=_secret, declared=declared_logins(config.forge, 'breakglass')
        ),
        alert=alerting(config, 'breakglass'),
        now=time.time,
        consent_key=verifier,
        register=register,
        family=section(FAMILY_TABLE),  # the served repos derive from the family layer (user ruling 2026-12-06)
        key=sshkey.fingerprint(os.environ.get(sshkey.ENV, '')),
        version=upgrade.running_commit(),
    )
    try:
        said = server.tick() if verb == 'tick' else server.handle(sys.stdin.readline())
    except breakglass.BreakglassRefused as refused:
        emit(f'refused: {refused} [{version_line(server.version)}]', err=True)
        return 2
    except StateBusy as busy:
        emit(f'busy: {busy}; nothing was done: send it again', err=True)
        return 1
    emit(said)
    return 0


def probe_verb(config: OpsConfig) -> int:
    """``probe``: one probe pass, each line said; its findings (this host's token files too) alerted."""
    role = config.probe
    if role is None:
        emit(f'[ops] {config.path} enables no [ops.probe]', err=True)
        return 2
    try:
        said = probe.run(
            config,
            lambda url: Client(forge_of_url(url), _secret(role.token_file(url))),
            alerting(config, 'probe'),
            [
                *servicehealth.findings(
                    config, run=servicehealth.run, read=servicehealth.read_text, fetch=servicehealth.fetch_latency
                ),
                *forgeaudit.findings(config),  # every role's token file here: disabled or undeclared (#1936)
            ],
        )
    except ForgeRefused as refused:  # its roles are the placed family file's: none placed, nothing renders
        emit(f'refused: {refused}', err=True)
        return 2
    for line in said:
        emit(f'[ops probe] {line}')
    return 0
