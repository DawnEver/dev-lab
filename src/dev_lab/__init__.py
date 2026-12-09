"""dev-lab: the family development system (forge, hooks, gate, verify).

Importing it pins this process to the environment it started in (:func:`dev_lab.dev.venvpointer.pin_started_env`):
every ``python -m dev_lab...`` -- hooks, verify, forge serve, the hearer -- imports it first.
"""

from dev_lab.dev.venvpointer import pin_started_env as _pin_started_env

__all__: list[str] = []

_pin_started_env()
