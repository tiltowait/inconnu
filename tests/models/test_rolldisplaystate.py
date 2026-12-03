"""Tests for models/rolldisplaystate.py."""

from datetime import UTC, datetime, timedelta

import pytest

from models import RollDisplayState
from models.rolldisplaystate import ROLL_DISPLAY_TIMEOUT, RollState


def make_state(last_pressed: datetime) -> RollDisplayState:
    """A state last pressed at the given time."""
    roll = RollState(normal=[6], hunger=[], hunger_rating=0, difficulty=0, base_pool=1)
    return RollDisplayState(
        roll=roll, original_outcome="Success (1)", owner=1, roller=1, last_pressed=last_pressed
    )


@pytest.mark.parametrize(
    "age,expired",
    [(0, False), (ROLL_DISPLAY_TIMEOUT - 5, False), (ROLL_DISPLAY_TIMEOUT, True)],
)
def test_expired(age: int, expired: bool):
    """The state expires with the buttons, a timeout after the last press."""
    state = make_state(datetime.now(UTC) - timedelta(seconds=age))
    assert state.expired is expired


def test_naive_time_is_utc():
    """MongoDB's naive datetimes are read as UTC."""
    naive = datetime.now(UTC).replace(tzinfo=None)
    state = make_state(naive)

    assert state.last_pressed == naive.replace(tzinfo=UTC)
    assert not state.expired
