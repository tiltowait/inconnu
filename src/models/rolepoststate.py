"""An open Rolepost modal's settings, saved so it survives a restart."""

from datetime import UTC, datetime

from beanie import Document
from pydantic import Field
from pymongo import IndexModel

from models.rpheader import HeaderSubdoc

# How long a Rolepost modal can be restored after it opens. Discord sets no
# limit on how long a modal stays open.
ROLEPOST_STATE_TTL = 24 * 60 * 60


class RolepostState(Document):
    """A new Rolepost's settings from when its modal opened. The submission
    carries the text. The character is the header's. Made with an ID, which
    the modal's custom ID needs before the state is saved."""

    header: HeaderSubdoc
    mentions: str = ""
    show_header: bool = True
    opened: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "rolepost_states"
        indexes = [IndexModel("opened", expireAfterSeconds=ROLEPOST_STATE_TTL)]
