"""A HOOK ROW IS BYPASSED ONLY BY THE USER'S TOTP, ONE RULE, ONE TARGET, TIME-BOXED: the grant's subject and scope.

User ruling 2026-12-03: a wall that blocks a real diagnosis may be passed only after the user authorizes it with their
TOTP code, through the family's one consent store (:mod:`dev_lab.ops.consent`, action :data:`ACTION`). The grant's
subject is ``<RULE-ID>:<host-or-target>`` and its window the credential's ttl, at most :data:`MAX_HOURS`; there is no
renewal -- a new window is a new grant. This module is the PURE half, read by the consent client's preflight
(:data:`dev_lab.ops.consent.client.SUBJECTS`) and by the door (:mod:`dev_lab.dev.hookbypassdoor`):

* :func:`subject_problem` -- why a subject cannot be granted: an unknown rule, a rule that is not
  :attr:`~dev_lab.dev.hooks.DenyRule.bypassable` (publishing, merging, deleting or rewriting, credentials --
  :data:`~dev_lab.dev.hooks.NEVER_BYPASSED` -- or a row with its own judge), or no target;
* :func:`covers` -- whether a granted subject admits one refused command: the SAME rule, and the target named in the
  command as a whole word. Every other rule, and every other target, refuses as before.
"""

from __future__ import annotations

import re
from typing import Final

from dev_lab.dev.hooks import DENY_RULES, NEVER_BYPASSED, rules_by_id

__all__ = ['ACTION', 'MAX_HOURS', 'covers', 'parse', 'request_of', 'subject_problem']

#: The consent registry row a bypass is granted under (:data:`dev_lab.ops.consent.actions.ACTIONS`).
ACTION: Final = 'hook-bypass'
#: The longest window one grant opens (the registry row's ``max_ttl``).
MAX_HOURS: Final = 8.0
_HOUR_S: Final = 3600.0
#: A target is one shell word: a host, ``user@host``, a path or a name -- never whitespace or a quote.
_TARGET: Final = re.compile(r'[^\s\'"`;&|<>]+')


def parse(subject: str) -> tuple[str, str]:
    """``(rule id, target)`` of ``<RULE-ID>:<target>``; the target may itself hold ``:`` (a path on a host)."""
    rule, _, target = subject.strip().partition(':')
    return rule, target


def subject_problem(subject: str) -> str:
    """``''`` when *subject* may be granted, else why not and what to ask instead."""
    rule_id, target = parse(subject)
    rule = rules_by_id(DENY_RULES).get(rule_id)
    if rule is None:
        return f'{rule_id or subject!r} is no deny rule: the subject is <RULE-ID>:<host-or-target>'
    if rule_id in NEVER_BYPASSED:
        return (f'{rule_id} is never bypassable -- it {NEVER_BYPASSED[rule_id]} (user ruling 2026-12-03): '
                'follow its own door')  # fmt: skip
    if not rule.bypassable:
        return f'{rule_id} has its own judge (asks/when), whose refusal names its door: follow it'
    if not _TARGET.fullmatch(target):
        return f'{subject!r} names no target: the subject is {rule_id}:<host-or-target>, one shell word'
    return ''


def request_of(subject: str, hours: float) -> dict[str, object]:
    """The consent request granting *subject* for *hours*.

    Raises:
        ValueError: the subject cannot be granted (:func:`subject_problem`), or *hours* is not in (0, MAX_HOURS].

    """
    if problem := subject_problem(subject):
        raise ValueError(problem)
    if not 0 < hours <= MAX_HOURS:
        msg = f'--hours must be in (0, {MAX_HOURS:g}]; asked {hours:g} (a longer window is a new grant)'
        raise ValueError(msg)
    return {'action': ACTION, 'subject': subject.strip(), 'params': {}, 'ttl': hours * _HOUR_S}


def covers(subject: str, rule_id: str, command: str) -> bool:
    """Whether granted *subject* admits *command* refused by *rule_id*: the same bypassable rule, its target named."""
    granted, target = parse(subject)
    if granted != rule_id or subject_problem(subject):
        return False
    return re.search(rf'(?<![\w.@-]){re.escape(target)}(?![\w.-])', command) is not None


__provenance__ = ('original',)
