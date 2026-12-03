"""Tests for inconnu/roll/roll.py's state round-trip."""

from unittest.mock import patch

import pytest

from inconnu.roll import Roll
from models import Impairment


def make_roll(pool_str: str | None) -> Roll:
    """A rerolled, impaired roll with known dice."""
    roll = Roll(
        5,
        2,
        3,
        pool_str=pool_str,
        syntax="strength + brawl 2 3",
        impairment_penalty=Impairment.PHYSICAL,
        base_pool=7,
    )
    roll.normal.dice = [2, 6, 10]
    roll.hunger.dice = [1, 10]
    with patch("inconnu.d10", return_value=8):
        roll.reroll("reroll_failures")
    return roll


@pytest.mark.parametrize("pool_str", ["Strength + Brawl", "Potence", None])
def test_round_trip(pool_str: str | None):
    """A rebuilt roll matches the original without rolling dice."""
    roll = make_roll(pool_str)

    with patch("inconnu.d10") as mock_d10:
        rebuilt = Roll.from_state(roll.id, roll.to_state())

    mock_d10.assert_not_called()
    assert rebuilt.id == roll.id
    assert vars(rebuilt).keys() == vars(roll).keys()
    for name in ("impairment_penalty", "base_pool", "hunger_rating", "difficulty"):
        assert getattr(rebuilt, name) == getattr(roll, name)
    for name in ("strategy", "descriptor", "pool_str", "syntax", "can_reroll"):
        assert getattr(rebuilt, name) == getattr(roll, name)
    assert rebuilt.normal.dice == [8, 6, 10]
    assert rebuilt.hunger.dice == [1, 10]
    assert rebuilt.main_takeaway == roll.main_takeaway


def test_rebuilt_dice_are_copies():
    """Rerolling a rebuilt roll leaves the saved state alone."""
    state = make_roll(None).to_state()
    rebuilt = Roll.from_state(make_roll(None).id, state)

    with patch("inconnu.d10", return_value=9):
        rebuilt.reroll("avoid_messy")

    assert state.normal == [8, 6, 10]
