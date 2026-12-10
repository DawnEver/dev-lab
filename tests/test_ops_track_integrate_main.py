"""D82: every tool reads the registered integration branch; the family default lives once, in ``lanepolicy``."""

from __future__ import annotations

import importlib
import inspect

import pytest

from dev_lab.dev import lanepolicy
from dev_lab.ops import config, forgeprotection
from dev_lab.ops.config import Upgrade
from dev_lab.supervise.deploy import fetch


def test_an_upgrade_takes_the_family_integration_tip_by_default() -> None:
    assert Upgrade(source='https://example.invalid/dev-lab.git').ref == lanepolicy.FAMILY_INTEGRATION


def test_a_release_is_fetched_from_each_repository_registered_branch_by_default() -> None:
    """No literal default: ``None`` means each deployed repo's registered branch."""
    assert inspect.signature(fetch).parameters['branch'].default is None


def test_the_family_default_has_one_home() -> None:
    """No module keeps a copy of the family's integration branch beside :data:`lanepolicy.FAMILY_INTEGRATION`."""
    with pytest.raises(AttributeError):
        _ = importlib.import_module(config.__name__).INTEGRATION_REF
    with pytest.raises(AttributeError):
        _ = importlib.import_module(forgeprotection.__name__).DEFAULT_REF


def test_a_declared_ref_is_still_honored() -> None:
    """PLANTED CONTROL: a host that names another ref gets it."""
    assert Upgrade(source='https://example.invalid/dev-lab.git', ref='release').ref == 'release'
