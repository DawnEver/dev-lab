"""A key comment is no longer checked (user ruling 2026-12-06): ``hostname`` stays, ``key_account`` is retired.

``hostname`` is still read: :func:`dev_lab.dev.machineroutes.identities` knows a machine by it.
"""

from __future__ import annotations

import pytest

from dev_lab.dev import devschema

KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA1dtjiBuQjg+mT4+rUmSfSrdgiwtUSw9TlircWVvVC0'
FAMILY = {'dev': {'ref': 'main'}}


@pytest.mark.parametrize('comment', ['acct@box1', 'mislabel', 'other@BOX1'])
def test_any_key_comment_is_admitted(comment: str) -> None:
    """PLANTED CONTROL: before the ruling each comment but acct@box1 was refused."""
    host = {'dev': {'client_keys': [f'{KEY} {comment}'], 'hostname': 'box1'}}
    assert devschema.check(host, FAMILY) == []


def test_a_keyed_host_needs_no_hostname() -> None:
    assert devschema.check({'dev': {'client_keys': [f'{KEY} acct@box1']}}, FAMILY) == []


def test_key_account_is_a_retired_key_naming_its_remedy() -> None:
    found = devschema.check({'dev': {'key_account': 'acct'}}, FAMILY)
    assert [line for line in found if '`[dev] key_account` is retired' in line and 'delete the key' in line], found


def test_the_hostname_is_a_host_fact_and_a_name_holds_no_at() -> None:
    assert [line for line in devschema.check_family({'dev': {'hostname': 'box1'}}) if 'hostname' in line]
    assert [line for line in devschema.check({'dev': {'hostname': 'x@y'}}, FAMILY) if 'hostname must' in line]
