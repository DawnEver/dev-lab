"""CONSENT CREDENTIALS: the user's per-action consent, signed by one issuer and verified anywhere.

User-approved design 2026-11-07. The ISSUER on the forge host alone holds the TOTP seed and an Ed25519 private key
(:mod:`.issuer`); verifiers hold only the public key; clients hold no secret (:mod:`.client`). A credential is JSON
signed over every field (:mod:`.credential`) for one action of the ONE registry (:mod:`.actions`). The user gives
the code and the agent grants with it (``python -m dev_lab.ops.consent grant <request.json>`` (it says READY: only
then ask for the code), user
ruling 2026-11-08) -- only through the ONE door that refuses, before the code, an issuer this client cannot redeem
with or a plan no green preflight offered (:mod:`.door`); an irreversible action registers
its use online (:func:`.client.redeem`). Break-glass waves open on ``breakglass.wave`` credentials
(:mod:`dev_lab.ops.breakglass`).
PROPOSED: a lone request may instead be approved by the user's Telegram press (:mod:`.tap` on the issuer,
:mod:`.tapgrant` on the client), TOTP staying the alternative. A waiting grant is announced on the session bridge and
the declared user's six-digit reply there is its code (:mod:`.relay`, user ruling 2026-12-09).
"""

__all__: list[str] = []
