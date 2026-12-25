"""D213: a frozen change that drops, replaces or re-rules waits for the user; a pure addition or a text is told."""

from __future__ import annotations

import pytest

from dev_lab.dev._frozen_level import must_confirm

TERMS = """
[terms.torque]
meaning = "the band torque"
status = "proposed"

[terms.flux]   # RULED D7
meaning = "the linkage"
bar = 0.001

[[views]]
name = "accuracy"
columns = ["a", "b"]
"""


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        ('', '\n[terms.speed]\nmeaning = "rad/s"\nbar = 2\n'),
        ('the band torque', 'the torque on the band'),
        ('status = "proposed"', 'status = "proposed"\nlabel = "T"'),
        ('[[views]]', '[[views]]\nname = "coverage"\n\n[[views]]'),
        ('\n[terms.torque]', '\n# a comment\n[terms.torque]'),
    ],
)
def test_a_pure_addition_or_a_text_is_a_notice(old: str, new: str) -> None:
    changed = TERMS.replace(old, new, 1) if old else TERMS + new
    assert changed != TERMS
    assert must_confirm('p/terms.toml', TERMS, changed) == []


@pytest.mark.parametrize(
    ('old', 'new', 'named'),
    [
        ('bar = 0.001', 'bar = 0.01', 'terms.flux.bar was 0.001, is 0.01'),
        ('[terms.torque]', '[terms.moment]', 'terms.torque is gone'),
        ('status = "proposed"', 'status = "ruled"', 'terms.torque.status'),
        ('status = "proposed"', 'status = "proposed"\noptional = true', 'terms.torque.optional is added to a row'),
        ('"a", "b"', '"a", "b", "c"', 'views[accuracy].columns'),
        ('"a", "b"', '"a"', 'views[accuracy].columns'),
        ('name = "accuracy"', 'name = "precision"', "views 'accuracy' is changed or gone"),
        ('the linkage', 'the leakage', 'is RULED'),
        ('   # RULED D7', '', 'is RULED'),
        ('[terms.torque]', '[terms.torque]   # RULED D9', 'is promoted to RULED'),
    ],
)
def test_a_loss_a_replacement_or_a_moved_ruling_is_confirmed(old: str, new: str, named: str) -> None:
    """An addition beside it hides nothing: each case also adds a row, as a renamed row or an edited bar would."""
    changed = TERMS.replace(old, new, 1) + '\n[terms.speed]\nmeaning = "rad/s"\n'
    found = must_confirm('p/terms.toml', TERMS, changed)
    assert any(named in one for one in found), found


def test_what_cannot_be_compared_is_confirmed() -> None:
    assert must_confirm('dependencies.toml', 'a = 1\n', 'a = 1\n[b]\n')
    assert must_confirm('sub/layout.toml', None, '')
    assert must_confirm('CLAUDE.md', 'a', 'a\nb')
    assert must_confirm('p/terms.toml', TERMS, None)
    assert must_confirm('p/terms.toml', TERMS, '[broken')
    assert must_confirm('p/new.toml', None, TERMS) == []
