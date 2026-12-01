"""The ssh-certificate exchange: a held, live consent credential becomes a short-lived ssh user certificate.

Split from :mod:`dev_lab.ops.consent.client` at the module-size band (#1058): the client grants credentials, this
module trades one for the certificate the issuer signs (:mod:`dev_lab.ops.sshca`).
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dev_lab.dev.consentguard import state_dir
from dev_lab.ops.consent.client import endpoint_of
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.door import CERT_SUFFIX, Send, endpoint_send
from dev_lab.ops.sshca import CertRefused, admits
from dev_lab.ops.totp import write_private

__all__ = ['certify']


def certify(
    credential_file: Path,
    principals: Sequence[str],
    *,
    public_key_file: Path,
    table: Mapping[str, Any] | None = None,
    send: Send = endpoint_send,
    home: Path | None = None,
    now: float | None = None,
) -> Path:
    """Exchange the held credential *credential_file* for an ssh user certificate over *public_key_file*.

    The issuer signs it (:meth:`~dev_lab.ops.consent.issuer.Issuer.certify`: no code, the credential is the proof);
    it is checked here as sshd will check it (:func:`dev_lab.ops.sshca.admits`) for every principal asked, and kept
    beside the credential as ``<id>-cert.pub``, where :func:`.door.live_certificate` finds it for the next ssh call.

    Raises:
        ConsentRefused: the issuer refused, or answered a certificate that does not admit a principal asked.

    """
    found = endpoint_of(table)
    credential = json.loads(credential_file.read_text(encoding='utf-8'))
    public = public_key_file.read_text(encoding='utf-8').strip()
    payload = {'verb': 'ssh-cert', 'credential': credential, 'public_key': public, 'principals': list(principals)}
    status, said = send(found, payload)
    if status != 0:
        raise ConsentRefused(said)
    cert = said.strip().splitlines()[-1] if said.strip() else ''
    clock = time.time() if now is None else now
    try:
        for principal in principals:
            admits(cert, ca_public=None, account=principal, now=clock)
    except CertRefused as refused:
        msg = f'the issuer answered a certificate sshd would refuse: {refused}'
        raise ConsentRefused(msg) from refused
    target = state_dir(home) / f'{credential["id"]}{CERT_SUFFIX}'
    write_private(target, cert + '\n')
    return target
