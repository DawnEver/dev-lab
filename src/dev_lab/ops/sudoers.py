"""A SUDOERS FILE IS READ BY ``visudo`` BEFORE IT IS PLACED: a line sudo cannot parse takes the operator's sudo away.

The install used to print ``visudo -cf`` as a step to run after it had written the file, when a bad line already stood
where sudo reads it (2026-12-30: a host whose only administrator is that operator). A host without ``visudo`` -- a
workstation rendering into a directory -- is not judged.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from lab_commons import launch
from lab_commons.temp import TEMP_PREFIX

__all__ = ['SUDOERS', 'refuse_unparsed']

#: Where sudo reads a host's own rows, relative to the root.
SUDOERS: Final = 'etc/sudoers.d/'


def refuse_unparsed(rendered: Mapping[str, str]) -> None:
    """Raise :class:`ValueError` naming the first file of *rendered* under :data:`SUDOERS` that ``visudo`` refuses."""
    visudo = shutil.which('visudo', path='/usr/sbin:/usr/bin:/sbin')
    if visudo is None:
        return
    for relative, content in rendered.items():
        if not relative.startswith(SUDOERS):
            continue
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
            candidate = Path(scratch) / 'sudoers'
            candidate.write_text(content, encoding='utf-8', newline='\n')
            candidate.chmod(0o440)
            done = launch.run([visudo, '-cf', str(candidate)], capture_output=True, text=True, check=False)
        if done.returncode != 0:
            said = (done.stdout + done.stderr).strip()
            msg = (
                f'visudo refuses {relative}, nothing was written: {said} -- the row comes from the host file ([ops.*] '
                'commands); correct it there and apply it again'
            )
            raise ValueError(msg)
