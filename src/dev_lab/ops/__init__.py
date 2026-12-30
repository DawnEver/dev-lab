"""FORGE HOST ROLES: the jobs a forge host runs unattended, and the one door that runs and installs them.

Every role is generic; a deployment is the ``[ops]`` table of the host's supervise configuration
(:mod:`dev_lab.ops.config`), whose ``[alerts]`` are the roles' alert channel too. The roles:

* :mod:`dev_lab.ops.promote` -- fast-forward each repo's trunk when ``integrate promote`` admits it;
* :mod:`dev_lab.ops.relock` -- relock each repo the family binds ``relock`` to this host onto its rolling
  ``pr/relock``, GitHub and Gitea alike (user rulings D139, 2026-12-09: the ONE relock producer);
* :mod:`dev_lab.ops.breakglass` -- merge PRs past the forge's protection inside a WAVE (:mod:`dev_lab.ops.wave`)
  opened by a ``breakglass.wave`` consent credential; its client is ``forge breakglass`` /
  ``forge pr breakglass`` (:mod:`dev_lab.dev.forgebreakglass`); the forge it reaches is
  :mod:`dev_lab.ops.breakglassforge`; what a merge says on its PR (``merged`` only once the re-read branch holds the
  head) is :mod:`dev_lab.ops.breakglassrecord`; its tick also alarms a served repo whose relock stopped carrying
  its lock past ``lock/lag`` (:mod:`dev_lab.ops.relockwatch`, PROPOSED) and one whose relock PR stands red past
  that window (:mod:`dev_lab.ops.relockred`, PROPOSED);
* :mod:`dev_lab.ops.consent` -- the consent ISSUER (TOTP seed, Ed25519 key, ledger) and its verifiers: the user
  grants a signed per-action credential (``python -m dev_lab.ops.consent grant``);
* :mod:`dev_lab.ops.probe` -- per declared repo on either forge, protection drift (``forge protect check``) and a
  failed scheduled or integration CI run, each alerted once;
* :mod:`dev_lab.ops.mailserve` -- the server mailbox and presence (``[ops.mail]``, PROPOSED): one append-only log
  (:mod:`dev_lab.ops.mailstore`), forge-token auth, ingest of the Gitea fallback on recovery;
* :mod:`dev_lab.ops.install` -- render the systemd units, sshd drop-in and sudoers line the config asks for.
* :mod:`dev_lab.ops.configbounds` -- which keys of a host`s config are the security boundary; taking away is routine.
* :mod:`dev_lab.ops.sudoers` -- ``visudo`` reads every sudoers file before an install places it.
* :mod:`dev_lab.ops.configdoor` -- ``config apply``: the ONE way the host's config changes; routine keys on the
  operator's word, the security boundary only with an ``ops.config`` consent credential for exactly that file.
* :mod:`dev_lab.ops.familykeys` -- FAMILY-KEY-DECLARED, the retiring side: a family file keeps every key the
  locked lab-commons reads (run by :mod:`dev_lab.ops.configcheck`).
* :mod:`dev_lab.ops.forgewrite` -- a forge ``write`` account covers every forge repo or withholds it by name (run
  by :mod:`dev_lab.ops.configcheck`).

The design and its follow-ups: ``.claude/memory/2026/11/03/PLAN-forge-host-roles-are-one-configured-mechanism.md``.
"""

__all__: list[str] = []
