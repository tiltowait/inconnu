"""A shown roll's state, saved so its buttons survive a restart."""

from datetime import UTC, datetime, timedelta
from enum import StrEnum

from beanie import Document, PydanticObjectId
from pydantic import BaseModel, Field, field_validator
from pymongo import IndexModel

from constants import Theme
from models.impairment import Impairment, ImpairmentCategory

# How long a roll's buttons listen after the last press
ROLL_DISPLAY_TIMEOUT = 600


class Surge(StrEnum):
    """When the Blood Surge was used, if at all."""

    UNUSED = "unused"
    BEFORE_REROLL = "before_reroll"
    AFTER_REROLL = "after_reroll"


# TODO: Remove RollState, make Roll a BaseModel subclass, and move rolls, dice,
# and d10() out of the inconnu package. RollState only exists now to avoid a
# circular import but represents annoying boilerplate and unnecessary
# indirection.


class RollState(BaseModel):
    """A roll's dice and parameters, enough to rebuild it."""

    normal: list[int]
    hunger: list[int]
    hunger_rating: int
    difficulty: int
    pool_str: str | None = None
    syntax: str | None = None
    impairment_penalty: Impairment = Impairment.NONE
    base_pool: int
    strategy: str | None = None  # The reroll's log name, such as "failures"
    descriptor: str | None = None


class ButtonState(BaseModel):
    """The owner's progress through the roll's buttons."""

    strategy: str | None = None  # A Strategy value; models can't import inconnu
    wp_marked: bool = False
    surge: Surge = Surge.UNUSED
    surge_reroll: bool = False  # Whether the surge's Rouse check rerolled a failure
    timed_out: bool = False

    @property
    def rerolled(self) -> bool:
        """Whether a Willpower reroll has been made."""
        return self.strategy is not None


class MessageRef(BaseModel):
    """A message's location."""

    channel: int
    message: int


class RollDisplayState(Document):
    """A shown roll and its buttons. The ID is the roll's, as in the rolls log.

    Discord IDs stand in for the objects RollDisplay uses, and settings are the
    ones looked up when the roll was shown. Expires ROLL_DISPLAY_TIMEOUT after
    the last press, like the buttons."""

    roll: RollState
    buttons: ButtonState = Field(default_factory=ButtonState)
    original_outcome: str
    comment: str | None = None
    impairment_category: ImpairmentCategory | None = None
    hide_dice: bool = False
    hunt: bool = False  # A hunting macro, whose reroll may change the Slake menu
    use_emoji: bool = True
    theme: Theme = Theme.STANDARD
    auto_impairment: bool = False
    icon: str | None = None  # The embed author's icon URL; "" for none
    guild: int | None = None
    owner: int
    roller: int  # Differs from the owner when a Storyteller rolls for a player
    character: PydanticObjectId | None = None
    public: MessageRef | None = None  # Guild rolls only. Hidden rolls' redacted copy
    report: MessageRef | None = None  # A hidden roll's update channel report
    last_pressed: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "roll_displays"
        indexes = [IndexModel("last_pressed", expireAfterSeconds=ROLL_DISPLAY_TIMEOUT)]

    @field_validator("last_pressed")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        """MongoDB returns naive UTC datetimes."""
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

    @property
    def expired(self) -> bool:
        """Whether the buttons have stopped listening. MongoDB's TTL sweep can
        lag by a minute or so, so a loaded state may have expired."""
        expiry = self.last_pressed + timedelta(seconds=ROLL_DISPLAY_TIMEOUT)
        return datetime.now(UTC) >= expiry
