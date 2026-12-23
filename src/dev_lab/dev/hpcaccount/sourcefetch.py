"""HOW AN ACCOUNT FETCHES THE CONFIG SOURCE: the shell steps that clone or fast-forward its clone, read only.

One definition for the two that render an account's machine file from that clone: ``deploy-fleet``
(:func:`dev_lab.dev.hpcaccount.fleet.render_command`, written on the workstation) and the account's own tick
(:mod:`dev_lab.dev.hpcaccount.tickrender`, run where the clone is).
"""

from __future__ import annotations

import shlex
from urllib.parse import urlsplit

from dev_lab.dev.credstore import READER_STORE, STORE, move_reader_command, reader_git

__all__ = ['fetch_steps']


def fetch_steps(url: str, clone: str, *, account: str, reader: str = '', named: bool = False) -> list[str]:
    """The shell steps, to be joined by ``&&``, that bring *clone* to the tip of the config source *url*.

    The fetch uses the account's stored credential, refused naming the door that places one when none is stored for
    the forge (*account*: the ``<user>@<login host>`` that door takes). With *reader* (the login the role reads the
    config source as) the url names that login. *named* (a ``config_reader`` that is not the login the store's
    unnamed request is for, :meth:`~dev_lab.dev.hpcaccount.division.Division.named_reader`): its token is read from
    its OWN file through a get-only helper on these git calls alone (:func:`~dev_lab.dev.credstore.reader_git`), so
    nothing the fetch authenticates can write or reorder the shared store (measured 2026-11-22: git approved the
    reader after each pull and the ``store`` helper moved its line first, so the deploy's own check was answered by
    the read-only login). An account still holding the reader's line in the shared store has it MOVED first
    (:func:`~dev_lab.dev.credstore.move_reader_command`, once).
    """
    split = urlsplit(url)
    forge = split.hostname or ''
    held, store, git = f'@{forge}', STORE, 'git'
    if reader:
        url = split._replace(netloc=f'{reader}@{split.netloc}').geturl()
        held = f'://{reader}:[^@/]*@{forge}'
    if reader and named:
        store, git = READER_STORE, f'git {reader_git(forge)}'
    credential = (
        f"grep -qs '{held}' ~/{store} || {{ echo '[render] refused -- no stored reader credential for {forge} in "
        f'~/{store}: place one with python -m dev_lab.dev.hpcaccount credential {account} --login '
        f"{reader or '<reader>'} --host-config <config source clone>'; exit 2; }}"
    )
    origin, where = shlex.quote(url), shlex.quote(clone)
    fetch = (
        f'if [ -d {where}/.git ]; then git -C {where} remote set-url origin {origin} '
        f'&& {git} -C {where} pull -q --ff-only; '
        f'else {git} clone -q {origin} {where}; fi'
    )
    moved = [move_reader_command(forge, reader)] if reader and named else []
    return ['export GIT_TERMINAL_PROMPT=0', *moved, credential, fetch]


__provenance__ = ('original',)
