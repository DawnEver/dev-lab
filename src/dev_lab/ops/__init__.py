"""FORGE HOST ROLES: the jobs a forge host runs unattended, and the one door that runs and installs them.

Every role is generic; a deployment is the ``[ops]`` table of the host's supervise configuration
(:mod:`dev_lab.ops.config`), whose ``[alerts]`` are the roles' alert channel too. The roles:

* :mod:`dev_lab.ops.promote` -- fast-forward each repo's trunk when ``integrate promote`` admits it;
* :mod:`dev_lab.ops.relock` -- relock each repo the family binds ``relock`` to this host onto its rolling
  ``pr/relock`` (user ruling D139: a Gitea repo carries no relock workflow);
* :mod:`dev_lab.ops.breakglass` -- merge PRs past the forge's protection inside a WAVE (:mod:`dev_lab.ops.wave`)
  opened by a ``breakglass.wave`` consent credential; its client is ``forge breakglass`` /
  ``forge pr breakglass`` (:mod:`dev_lab.dev.forgebreakglass`); the forge it reaches is
  :mod:`dev_lab.ops.breakglassforge`; what a merge says on its PR (``merged`` only once the re-read branch holds the
  head) is :mod:`dev_lab.ops.breakglassrecord`; its tick also runs the LAND tick (:mod:`dev_lab.ops.landtick`):
  every served PR that is ready, has a verdict and is marked LAND merges, and a landing health line is posted;
  head) is :mod:`dev_lab.ops.breakglassrecord`; its tick also alarms a served repo whose relock stopped carrying
  its lock past ``lock/lag`` and dispatches a stalled GitHub relock once (:mod:`dev_lab.ops.relockwatch`, PROPOSED);
* :mod:`dev_lab.ops.consent` -- the consent ISSUER (TOTP seed, Ed25519 key, ledger) and its verifiers: the user
  grants a signed per-action credential (``python -m dev_lab.ops.consent grant``);
* :mod:`dev_lab.ops.probe` -- per declared repo on either forge, protection drift (``forge protect check``) and a
  failed scheduled or integration CI run, each alerted once;
* :mod:`dev_lab.ops.install` -- render the systemd units, sshd drop-in and sudoers line the config asks for.
* :mod:`dev_lab.ops.configdoor` -- ``config apply``: the ONE way the host's config changes; routine keys on the
  operator's word, the security boundary only with an ``ops.config`` consent credential for exactly that file.

The design and its follow-ups: ``.claude/memory/2026/11/03/PLAN-forge-host-roles-are-one-configured-mechanism.md``.
"""

__all__: list[str] = []
