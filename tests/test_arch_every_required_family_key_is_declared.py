"""FAMILY-KEY-DECLARED: every family key the locked lab-commons reads with no fallback is on hosts-config main.

dev-lab reads the family file through the locked lab-commons, so a relock that brings a new required key lands only
once hosts-config main declares it. The body is :mod:`dev_lab.dev.famtests.familykeys`.
"""

from __future__ import annotations

import pytest

from dev_lab.dev.famtests.familykeys import assert_family_keys_declared


@pytest.mark.hostsconfig
def test_every_required_family_key_is_declared_on_hosts_config_main() -> None:
    assert_family_keys_declared(clone=None)
