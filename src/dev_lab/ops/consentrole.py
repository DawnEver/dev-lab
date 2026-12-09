"""The ``[ops]`` roles that hold the cluster's TOTP: the consent issuer, a host's client of it, the access account.

Plain declarations read by :func:`dev_lab.ops.config.load`; each states its fields once, as
:mod:`dev_lab.ops.backuprole` does for the backup roles.
"""

from __future__ import annotations

from dataclasses import dataclass

from dev_lab.dev.tablequantity import quantity
from dev_lab.ops.httpsdoor import HttpsDoor

__all__ = ['Access', 'Consent', 'ConsentClient', 'SshCa']


@dataclass(frozen=True)
class Consent(HttpsDoor):
    """The consent ISSUER (:mod:`dev_lab.ops.consent.issuer`): the cluster's TOTP seed, its signing key, its ledger.

    ``account`` is the restricted ssh account whose ForceCommand is ``consent serve``, ``keys`` its ssh keys; ``totp``
    the cluster's ONE TOTP secret (base32, root 600); ``key`` the Ed25519 private key (PEM, root 600); ``state`` the
    directory of the append-only ledger, the last accepted TOTP step and the lockout. ``issuer`` names it in each
    credential and labels the Authenticator entry; ``lockout_after`` consecutive wrong codes refuse every code for
    ``lockout`` (a duration, ``"15 min"``, held in seconds; :mod:`dev_lab.ops.lockout`). ``max_grants`` is the most
    grants one plan's code may buy: the user approves a plan by the digest of ALL of it, so its length is a declared
    host value, not a safety constant.
    The ``telegram_*`` keys declare its Telegram TAP door (:mod:`dev_lab.ops.consent.tap`, PROPOSED): the user
    approves a request by a press instead of a code. ``telegram_token_file`` holds the bot token (root 600, on this
    host only; empty: no tap door), ``telegram_chat`` the chat the Approve/Deny message goes to, ``telegram_user`` the
    ONE numeric user id whose press counts, ``telegram_window`` how long a request waits for its press (a duration,
    ``"5 min"``).
    The ``https_*`` keys declare its HTTPS door (:class:`~dev_lab.ops.httpsdoor.HttpsDoor`): the same serve, signed by
    the same ``keys``.
    """

    account: str
    totp: str
    key: str
    state: str
    keys: tuple[str, ...] = ()
    issuer: str = 'forge consent'
    lockout_after: int = 5
    lockout: float = quantity('duration', 15 * 60.0, retired=('lockout_minutes', 'min'))
    max_grants: int = 16
    telegram_token_file: str = ''
    telegram_chat: str = ''
    telegram_user: int = 0
    telegram_window: float = quantity('duration', 5 * 60.0)

    def __post_init__(self) -> None:
        """Refuse a tap door that lies: a token file with no chat, or no numeric user id whose press counts."""
        super().__post_init__()
        if self.telegram_token_file and not (self.telegram_chat and self.telegram_user > 0):
            msg = '[ops.consent] telegram_token_file needs telegram_chat and a positive numeric telegram_user'
            raise ValueError(msg)


@dataclass(frozen=True)
class ConsentClient:
    """Where a host that is NOT the issuer verifies and registers a consent (:mod:`dev_lab.ops.consent.client`).

    ``endpoint`` is the issuer's ``<account>@<host>`` (its ForceCommand ``consent serve``), ``identity`` the ssh key
    this host's root signs in with (empty: ssh's default), ``known_hosts`` the file the issuer's host key is checked
    against strictly (empty: ssh's default) -- both may live in the ops user's home, made by that user and readable
    by root, since root keeps no ``~/.ssh`` -- and ``public_key`` the issuer's (empty: the packaged ``issuer.pub``).
    Read from THIS file, never root's machine file: an ops verb runs as root under ``sudo``.
    """

    endpoint: str
    public_key: str = ''
    identity: str = ''
    known_hosts: str = ''

    def table(self) -> dict[str, str]:
        """The client table :func:`~dev_lab.ops.consent.client.public_key` and ``remote_register`` read."""
        return {
            'endpoint': self.endpoint,
            'public_key': self.public_key,
            'identity': self.identity,
            'known_hosts': self.known_hosts,
        }


@dataclass(frozen=True)
class Access:
    """The troubleshooting account: ssh key AND a TOTP code (pam_oath), sudo limited to declared commands.

    ``keys`` are its ssh keys, ``oath`` the root-only pam_oath users file, ``commands`` what sudo may run (each a full
    command line, ``*`` as sudoers reads it), ``issuer`` the Authenticator's label. ``permit_open`` is the
    ``host:port`` targets the account may forward to (``ssh -J`` through this host); empty, it forwards nothing.
    ``totp`` is the host's ONE TOTP secret (base32, root 600); empty, the consent issuer's ``totp`` is it. ``oath``
    is DERIVED from it at install, never a second secret. ``groups`` are supplementary groups the account joins
    (``systemd-journal`` reads the journal without sudo); a live install ensures them, it never removes one.
    """

    account: str
    keys: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    permit_open: tuple[str, ...] = ()
    totp: str = ''
    oath: str = '/etc/dev-lab/ops/users.oath'
    issuer: str = 'forge ops'


@dataclass(frozen=True)
class SshCa:
    """The ssh user CA (:mod:`dev_lab.ops.sshca`, #1058): ONE row every host the family administers renders.

    ``public_key`` is the CA's ``ssh-ed25519 <base64>`` line (sshd ``TrustedUserCAKeys``); ``principals`` the accounts
    a certificate may name (shared cluster accounts are never among them: their sshd is not ours); ``revoked`` the
    KRL row, certificate key ids (the credential id each is named by); ``accept_keys`` true is N-1 (each account's
    listed keys still open it), false is N (only a certificate does); ``ttl`` the longest certificate (a duration,
    ``"1 h"``, held in seconds; the credential it rides on bounds it too). ``key`` is the CA private key (PEM, root
    600), on the issuer's host only.
    """

    public_key: str
    principals: tuple[str, ...]
    revoked: tuple[str, ...] = ()
    accept_keys: bool = True
    ttl: float = quantity('duration', 3600.0)
    key: str = ''

    def authorized(self, account: str, listed: str) -> str:
        """*account*'s ``AuthorizedKeysFile``: its *listed* keys, or ``none`` once N closes them for a principal."""
        return 'none' if not self.accept_keys and account in self.principals else listed
