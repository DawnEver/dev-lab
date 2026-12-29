"""``ops backup export|pull``: one backup pass, and what is said of it (D289).

A failed pass is one line of the daily digest; failing on a second consecutive night is a CONDITION that pages once
(:data:`dev_lab.supervise.alertlevel.BACKUP_FAILED`), and once more when a pass succeeds again.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

from lab_commons.log import emit

from dev_lab.ops import backup, offsite
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.hostverbs import alert
from dev_lab.supervise.alert import Notifier
from dev_lab.supervise.alertlevel import BACKUP_FAILED, Router
from dev_lab.supervise.notice import Context, Notice, host_label

__all__ = ['backup_verb']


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
