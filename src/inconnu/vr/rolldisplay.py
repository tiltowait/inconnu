"""rolldisplay.py - A View for displaying roll outcomes and handling rerolls."""

import asyncio
import contextlib
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Self, cast

import discord
from beanie import PydanticObjectId
from discord.ui import Button
from loguru import logger
from pymongo.errors import PyMongoError

import inconnu
import services
from ctx import AppCtx, AppInteraction, AppInvocation
from inconnu.character.impairment import impairment_reminder, incapacitation_reminder
from inconnu.roll import Roll, Strategy
from inconnu.vr import dicemoji
from models import IMPAIRMENT_DICE, ImpairmentCategory, RollCategory, RollDisplayState, VChar
from models.pool import pool_traits
from models.rolldisplaystate import ROLL_DISPLAY_TIMEOUT, MessageRef, Surge
from ui.views.ephemeralsafeview import EphemeralSafeView
from utils import get_avatar, get_message
from utils.urls import web_asset

type RerollListener = Callable[[AppInteraction, VChar | None, Roll], Awaitable[None]]
type TimeoutHandler = Callable[[Roll], Awaitable[None]]
type AnyMessage = discord.Message | discord.PartialMessage

CUSTOM_ID_PREFIX = "roll:"
PRIMARY = discord.ButtonStyle.primary
SECONDARY = discord.ButtonStyle.secondary
DANGER = discord.ButtonStyle.danger


class RollDisplay(EphemeralSafeView):
    """Display and manipulate roll outcomes. Provides buttons for rerolls, WP, and Rouse.

    The view renders a RollDisplayState, which it saves after every press, so
    a restart can rebuild it (see restore.py). Buttons are named after the
    roll's ID for the same reason."""

    def __init__(
        self,
        state: RollDisplayState,
        *,
        guild: discord.Guild | None,
        owner: discord.Member | discord.User,
        character: VChar | None,
        listener: RerollListener | None = None,
        timeout_handler: TimeoutHandler | None = None,
        outcome: Roll | None = None,
    ):
        """Show a roll from its state. The owner and character are the
        state's, already looked up. A new roll passes its outcome, which
        listeners may hold."""
        super().__init__(timeout=ROLL_DISPLAY_TIMEOUT)
        if state.id is None:
            raise ValueError("The state needs the roll's ID")
        self.state = state
        self.outcome = outcome or Roll.from_state(state.id, state.roll)
        self.guild = guild
        self.owner = owner
        self.character = character
        self.listener = listener
        self.timeout_handler = timeout_handler
        self.ctx: AppCtx | None = None  # New rolls only; display() needs it
        self.public_message: AnyMessage | None = None  # Guild rolls only
        self.redacted_message: discord.PartialMessage | None = None  # Hidden rolls only
        self.report_message: AnyMessage | None = None

        self._render_buttons()
        self._stop_if_done()

    @classmethod
    def new(
        cls,
        ctx: AppCtx,
        outcome: Roll,
        comment: str | None,
        character: VChar | None,
        owner: discord.Member | discord.User,
        listener: RerollListener | None,
        timeout: TimeoutHandler | None,
        *,
        impairment_category: ImpairmentCategory | None = None,
        hide_dice=False,
        hunt=False,
    ) -> Self:
        """Prepare a new roll for display()."""
        state = RollDisplayState(
            id=PydanticObjectId(outcome.id),
            roll=outcome.to_state(),
            original_outcome=f"{outcome.main_takeaway} ({outcome.total_successes})",
            comment=comment,
            impairment_category=impairment_category,
            hide_dice=hide_dice,
            hunt=hunt,
            guild=ctx.guild.id if ctx.guild is not None else None,
            owner=owner.id,
            roller=ctx.user.id,
            character=character.id if character is not None else None,
        )
        view = cls(
            state,
            guild=ctx.guild,
            owner=owner,
            character=character,
            listener=listener,
            timeout_handler=timeout,
            outcome=outcome,
        )
        view.ctx = ctx
        view.state.icon = view._current_icon()
        return view

    @property
    def hide_dice(self) -> bool:
        """Whether others see only the outcome."""
        return self.state.hide_dice

    async def display(self):
        """Send the roll."""
        if self.ctx is None:
            raise RuntimeError("Only new rolls can be displayed")
        ctx = self.ctx

        self.state.use_emoji = await services.settings.can_emoji(ctx)
        if self.state.use_emoji:
            self.state.theme = await services.settings.theme(ctx)
        if self.character is not None:
            # Only needed to word the Impairment reminder, which requires a character
            self.state.auto_impairment = await services.settings.auto_impairment(ctx)
        if self.hide_dice:
            # Everyone sees the redacted roll. The roller privately gets the
            # full roll and the buttons.
            public = await ctx.respond(embed=self.redacted_embed)
            self.message = await ctx.respond(embed=self.full_embed, view=self, ephemeral=True)
        else:
            public = await ctx.respond(embed=self.full_embed, view=self)
            self.message = public

        # Logging the message ID lets the roll be toggled for statistics
        # purposes. DM rolls aren't tracked, so they don't need it.
        message_id = None
        if ctx.guild is not None:
            public_message = await get_message(public)
            self.public_message = public_message
            message_id = public_message.id
            self.state.public = MessageRef(channel=public_message.channel.id, message=message_id)
            if self.hide_dice:
                # Edited through the channel, because the command's token
                # expires after 15 minutes, but presses keep the buttons alive
                # Hidden rolls are guild-only; threads and voice channels have
                # the same method
                channel = cast(discord.TextChannel, public_message.channel)
                self.redacted_message = channel.get_partial_message(message_id)
                await self._report(ctx, public_message)
        await self._save()
        await self._log_roll(ctx, message_id)

    def restore_messages(self, client: discord.Client):
        """Refer to a rebuilt roll's other messages by their IDs."""
        if (ref := self.state.public) is not None:
            channel = client.get_partial_messageable(ref.channel)
            self.public_message = channel.get_partial_message(ref.message)
            if self.hide_dice:
                self.redacted_message = self.public_message
        if (ref := self.state.report) is not None:
            channel = client.get_partial_messageable(ref.channel)
            self.report_message = channel.get_partial_message(ref.message)

    def button(self, custom_id: str) -> Button | None:
        """The shown button with the given custom ID, if any."""
        for child in self.children:
            if isinstance(child, Button) and child.custom_id == custom_id:
                return child
        return None

    # Button actions

    async def reroll_failures(self, interaction: AppInteraction):
        """Re-roll up to three failing dice."""
        await self._reroll(interaction, Strategy.REROLL_FAILURES)

    async def maximize_criticals(self, interaction: AppInteraction):
        """Re-roll up to three non-critical dice."""
        await self._reroll(interaction, Strategy.MAXIMIZE_CRITICALS)

    async def avoid_messy(self, interaction: AppInteraction):
        """Re-roll up to three critical dice."""
        await self._reroll(interaction, Strategy.AVOID_MESSY)

    async def risky_avoid_messy(self, interaction: AppInteraction):
        """Re-roll up to three critical dice plus failures."""
        await self._reroll(interaction, Strategy.RISKY)

    async def mark_wp(self, interaction: AppInteraction):
        """Mark Superficial Willpower damage for the reroll."""

        def mark():
            """Mark the button."""
            self.state.buttons.wp_marked = True

        await self._apply(interaction, mark)

        if self.character is not None:
            self.character.set_superficial_wp(self.character.superficial_wp + 1)
            await asyncio.gather(
                inconnu.character.display(
                    interaction,
                    self.character,
                    title="Willpower Spent",
                    owner=cast(discord.Member, self.owner),  # Characters only exist in guilds
                    fields=[("New WP", inconnu.character.DisplayField.WILLPOWER)],
                    ephemeral=self.hide_dice,
                ),
                self.character.save_changes(),
            )
            await services.post_update(
                ctx=interaction,
                character=self.character,
                title="Willpower Spent",
                message=f"**{self.character.name}** spent Willpower on a reroll.",
                msg=self.public_message,
            )

    async def rouse(self, interaction: AppInteraction):
        """Make the surge's Rouse check."""
        await self._surge(interaction, False)

    async def rouse_with_reroll(self, interaction: AppInteraction):
        """Make the surge's Rouse check, rolling two dice and keeping the higher."""
        await self._surge(interaction, True)

    async def _reroll(self, interaction: AppInteraction, strategy: Strategy):
        """Reroll the outcome with the given strategy."""

        def reroll():
            """Reroll the dice."""
            self.outcome.reroll(strategy.value)
            self.state.roll = self.outcome.to_state()
            self.state.buttons.strategy = strategy

        await self._apply(interaction, reroll)
        await self._log_roll(interaction, None)

        if self.listener:
            await self.listener(interaction, self.character, self.outcome)

    async def _surge(self, interaction: AppInteraction, reroll: bool):
        """Mark the surge as used and make the Rouse check."""
        if self.character is None:
            # Surge buttons only appear for characters
            return

        character = self.character
        buttons = self.state.buttons

        def surge():
            """Mark the surge used."""
            buttons.surge = Surge.AFTER_REROLL if buttons.rerolled else Surge.BEFORE_REROLL
            buttons.surge_reroll = reroll

        await self._apply(interaction, surge)
        character.log.surges += 1  # perform_rouse() saves it
        await inconnu.misc.perform_rouse(
            interaction, character, 1, "Surge", reroll, ephemeral=self.hide_dice
        )

    async def _report(self, ctx: AppCtx, public: discord.Message):
        """Send a hidden roll's full outcome to the update channel, if the
        guild has one, so the ST can see the dice."""
        report = await services.post_update(
            ctx=ctx,
            character=self.character,
            title="Hidden roll",
            message=f"Hidden roll: {public.jump_url}",
            embed=self.full_embed,
        )
        self.report_message = report
        if report is not None:
            self.state.report = MessageRef(channel=report.channel.id, message=report.id)

    async def _update_copies(self):
        """Bring a hidden roll's public message and update channel report up to
        date. Either may have been deleted."""
        if self.redacted_message is not None:
            with contextlib.suppress(discord.NotFound, discord.Forbidden):
                await self.redacted_message.edit(embed=self.redacted_embed)
        if self.report_message is not None:
            with contextlib.suppress(discord.NotFound, discord.Forbidden):
                await self.report_message.edit(embed=self.full_embed)

    async def _apply(self, interaction: AppInteraction, change: Callable[[], None]):
        """Change the state and show it, then save it and bring the roll's
        copies up to date. If showing it fails, the change is undone, so the
        state always matches what the user sees. A failed save is only logged,
        since the user already sees the change."""
        snapshot = self.state.model_copy(deep=True)
        change()
        self._render_buttons()
        try:
            await interaction.response.edit_message(embed=self.full_embed, view=self)
        except Exception:
            self.state = snapshot
            self.outcome = Roll.from_state(self.outcome.id, snapshot.roll)
            self._render_buttons()
            raise

        self._stop_if_done()
        await self._save()
        await self._update_copies()

    async def _save(self):
        """Save the state, logging failure. Saving counts as a press for the
        state's expiry."""
        self.state.last_pressed = datetime.now(UTC)
        try:
            await self.state.save()
        except PyMongoError:
            logger.exception("Couldn't save roll {}; it won't survive a restart", self.state.id)

    async def _log_roll(self, source: AppInvocation, message_id: int | None):
        """Log the roll for statistics. Rerolls are logged without a message ID."""
        if source.guild is not None and source.channel is not None:
            guild_id, channel_id = source.guild.id, source.channel.id
        else:
            guild_id = channel_id = None

        await inconnu.stats.log_roll(
            guild_id,
            channel_id,
            self.owner.id,
            message_id,
            self.character,
            self.outcome,
            self.comment,
            hidden=self.hide_dice,
        )

    # View hooks

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Only the roll's owner and the user who made the roll may press its
        buttons. They differ when a Storyteller rolls for a player, and a hidden
        roll's buttons are only shown to the user who made it."""
        if interaction.user is None:
            return False
        return interaction.user.id in (self.state.owner, self.state.roller)

    async def on_check_failure(self, interaction: discord.Interaction):
        """Tell the presser the buttons aren't theirs."""
        await interaction.response.send_message(
            "This button doesn't belong to you!", ephemeral=True
        )

    async def on_timeout(self):
        """Disable the buttons and inform the timeout handler."""
        self.state.buttons.timed_out = True
        self._render_buttons()
        self._stop_if_done()

        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException as err:
                # Deleted, or a hidden roll's interaction token expired. Either
                # way, the timeout handler must still run.
                logger.debug("Couldn't disable the roll buttons: {}", err)

        if self.timeout_handler is not None:
            await self.timeout_handler(self.outcome)

    # Buttons

    def _render_buttons(self):
        """Rebuild the buttons from the current state."""
        self.clear_items()
        for button in self._buttons():
            if self.state.buttons.timed_out:
                button.disabled = True
            self.add_item(button)

    def _stop_if_done(self):
        """Stop listening if nothing can be pressed. Not before a press is
        shown, since a failed response undoes it."""
        if all(child.disabled for child in self.children):  # type: ignore[attr-defined]
            self.stop()

    def _buttons(self) -> list[Button]:
        """The buttons for the current state."""
        state = self.state.buttons
        if not state.rerolled:
            buttons = self._reroll_buttons()
            if self.surging:
                used = state.surge != Surge.UNUSED
                buttons.extend(self._surge_buttons(used, row=1))
            return buttons

        if self.character is None:
            # Without a character, there's nothing to do after a reroll
            return self._reroll_buttons()

        marked = state.wp_marked
        style = SECONDARY if marked else PRIMARY
        buttons = [self._button("Mark WP Use", "wp", style, marked, self.mark_wp)]
        if self.surging and state.surge != Surge.BEFORE_REROLL:
            used = state.surge == Surge.AFTER_REROLL
            buttons.extend(self._surge_buttons(used))
        return buttons

    def _reroll_buttons(self) -> list[Button]:
        """The Willpower reroll buttons. After a reroll, they're all disabled."""
        if not self.outcome.can_reroll:
            # None of the supplied Traits are Attributes. (This never fires if
            # no Traits are given.)
            return [self._button("WP Unavailable (p.158)", "unavailable", SECONDARY, True)]

        strategies = [
            (
                "Re-Roll Failures",
                Strategy.REROLL_FAILURES,
                self.outcome.can_reroll_failures,
                self.reroll_failures,
            ),
            (
                "Max Crits",
                Strategy.MAXIMIZE_CRITICALS,
                self.outcome.can_maximize_criticals,
                self.maximize_criticals,
            ),
            (
                "Avoid Messy",
                Strategy.AVOID_MESSY,
                self.outcome.can_avoid_messy_critical,
                self.avoid_messy,
            ),
            (
                "Risky Avoid",
                Strategy.RISKY,
                self.outcome.can_risky_messy_critical,
                self.risky_avoid_messy,
            ),
        ]

        buttons = []
        state = self.state.buttons
        for label, strategy, available, callback in strategies:
            if state.rerolled:
                style = SECONDARY if strategy == state.strategy else PRIMARY
                buttons.append(self._button(label, strategy, style, True, callback))
            else:
                buttons.append(self._button(label, strategy, PRIMARY, not available, callback))
        return buttons

    def _surge_buttons(self, used: bool, row: int | None = None) -> list[Button]:
        """The Rouse buttons for a Blood Surge."""
        style = SECONDARY if used else DANGER
        return [
            self._button("Rouse", "rouse", style, used, self.rouse, row),
            self._button(
                "Rouse w/ Reroll", "rouse-reroll", style, used, self.rouse_with_reroll, row
            ),
        ]

    def _button(
        self,
        label: str,
        action: str,
        style: discord.ButtonStyle,
        disabled: bool,
        callback: Callable[[AppInteraction], Awaitable[None]] | None = None,
        row: int | None = None,
    ) -> Button:
        """Create a button with the given callback. Its custom ID names the
        roll and the action, so a rebuilt view's buttons match the message's."""
        custom_id = f"{CUSTOM_ID_PREFIX}{self.state.id}:{action}"
        button = Button(label=label, style=style, disabled=disabled, row=row, custom_id=custom_id)
        if callback is not None:
            button.callback = callback  # type: ignore[method-assign]
        return button

    # Embed

    @property
    def full_embed(self) -> discord.Embed:
        """An embed that shows the roll's entire outcome: total successes,
        margin, and the number of dice and their results."""
        return self._embed(hidden=False)

    @property
    def redacted_embed(self) -> discord.Embed:
        """An embed that shows only the roll's total successes and margin."""
        return self._embed(hidden=True)

    def _embed(self, hidden: bool) -> discord.Embed:
        """Build the embed, with or without the dice."""
        title = self.outcome.main_takeaway.upper() + "!"
        if not self.outcome.is_total_failure and not self.outcome.is_bestial:
            title += f" ({self.outcome.total_successes})"

        embed = discord.Embed(title=title, colour=self.outcome.embed_color)

        # Author line
        author_field = self.character_name
        if self.outcome.difficulty > 0:
            author_field += f" • DC {self.outcome.difficulty}"

        embed.set_author(name=author_field, icon_url=self.icon)
        embed.set_thumbnail(url=self.thumbnail_url)

        if hidden:
            embed.description = (
                f"**Margin:** {self.outcome.margin}\n**Difficulty:** {self.outcome.difficulty}"
            )
            # A number-only pool would reveal its size, and an Impairment
            # penalty would reveal the character's condition
            embed.add_field(name="Pool", value=self.outcome.pool_str or "`Hidden`")
        else:
            self._add_dice_fields(embed)

        if updates := self.updates:
            embed.add_field(name="Updates", value=updates, inline=False)

        # Impairment notes would also reveal the character's condition
        footer = self.state.comment if hidden else self.comment
        if footer is not None:
            embed.set_footer(text=footer)

        return embed

    def _add_dice_fields(self, embed: discord.Embed):
        """Add the dice, pool size, Hunger, Difficulty, and pool string fields."""
        if self.outcome.pool <= 30 and self.state.use_emoji:
            theme = self.state.theme
            normalmoji = dicemoji.emojify(theme, self.outcome.normal.dice, False)
            hungermoji = dicemoji.emojify(theme, self.outcome.hunger.dice, True)
            embed.add_field(
                name=f"Margin: {self.outcome.margin}",
                value=f"{normalmoji} {hungermoji}",
                inline=False,
            )
        else:
            lines = []
            if self.outcome.normal.count > 0:
                dice = sorted(self.outcome.normal.dice, reverse=True)
                lines.append("**Normal Dice:** " + ", ".join(map(str, dice)))
            if self.outcome.hunger.count > 0:
                dice = sorted(self.outcome.hunger.dice, reverse=True)
                lines.append("**Hunger Dice:** " + ", ".join(map(str, dice)))
            else:
                lines.append("**Hunger:** None")

            embed.add_field(
                name=f"Margin: {self.outcome.margin}", value="\n".join(lines), inline=False
            )

        embed.add_field(name="Dice", value=str(self.outcome.pool))
        embed.add_field(name="Hunger", value=self.hunger)
        embed.add_field(name="Difficulty", value=str(self.outcome.difficulty))

        if pool_str := self.pool_str:
            embed.add_field(name="Pool", value=pool_str)

    @property
    def character_name(self) -> str:
        """The character's display name. Either the character name or the player name."""
        if self.character is not None:
            return self.character.name
        return self.owner.display_name

    @property
    def hunger(self) -> str:
        """
        The Hunger for the roll. This uses the character's Hunger if possible and
        falls back to the hunger dice count if unavailable.
        """
        if self.character is not None:
            if self.character.is_vampire:
                if self.character.hunger == 0 and self.outcome.hunger.count == 0:
                    # Vampires are rarely at Hunger 0, so it can raise a few
                    # eyebrows when STs see a 0 here. Often, it means the player
                    # forgot to input Hunger. Saying "sated" when Hunger is
                    # actually 0 helps to assure onlookers that a Hunger rating of
                    # zero is correct.
                    return "*Sated*"
                elif self.character.hunger == self.outcome.hunger_rating:
                    return f"{self.outcome.hunger_rating} (Current)"
            else:
                return "*Mortal*"

        # We were given a specific Hunger (or implicit 0), a character wasn't
        # given, or possibly both.
        return str(self.outcome.hunger_rating)

    @property
    def pool_str(self) -> str | None:
        """The pool plus any impairment penalty. A penalized number-only pool
        shows its pre-penalty size."""
        penalty = None
        if self.outcome.impairment_penalty:
            impairment = self.outcome.impairment_penalty.description
            penalty = f"- {IMPAIRMENT_DICE} ({impairment} impairment)"

        pool_str = self.outcome.pool_str
        if not pool_str:
            return f"{self.outcome.base_pool} {penalty}" if penalty else None

        return f"{pool_str} {penalty}" if penalty else pool_str

    @property
    def comment(self) -> str | None:
        """The original comment, plus any impairment note."""
        comment = self.state.comment
        if self.impairment_note is not None:
            prefix = (comment + "\n") if comment else ""
            return prefix + self.impairment_note
        return comment

    @property
    def impairment_note(self) -> str | None:
        """
        The Impairment line for the comment, if any, in order of priority:

        1. Torpor or death
        2. An override notice, if the user's Impairment category changed whether
           the character's Impairment applies to this roll
        3. Nothing, if the penalty was applied (it's shown in the Pool field)
        4. A reminder, if the character is impaired, worded for the user's
           auto-impairment setting so auto users aren't told to subtract dice
        """
        if self.character is None:
            return None
        if self.character.incapacitated:
            return incapacitation_reminder(self.character)
        override = self.impairment_override
        if override is ImpairmentCategory.IGNORE:
            return "Override: Impairment ignored"
        if override is not None:
            return f"Override: {override.label} roll"
        if self.outcome.impairment_penalty:
            return None

        return impairment_reminder(self.character, automatic=self.state.auto_impairment)

    @property
    def impairment_override(self) -> ImpairmentCategory | None:
        """The user's Impairment category, if it changed whether the character's
        Impairment applies to this roll. The user's setting doesn't factor in."""
        category = self.state.impairment_category
        if self.character is None or category is None:
            return None

        impairment = self.character.impairment_state
        detected = impairment.penalizes(RollCategory.from_pool(self.outcome.pool_str))
        chosen = impairment.penalizes(category.roll_category)
        return category if detected != chosen else None

    @property
    def icon(self) -> str:
        """The embed author's icon, as it was when the roll was shown. A rebuilt
        roll may only have a partial guild, without its icon."""
        if self.state.icon is None:
            return self._current_icon()
        return self.state.icon

    def _current_icon(self) -> str:
        """
        The embed author's icon. Normally, this is the roller's avatar.

        SPCs are owned by the bot rather than a player, so showing the avatar
        of whichever Storyteller rolled for one would be misleading. Instead,
        SPC rolls use the guild's icon (or no icon, if the guild doesn't have
        one). SPCs only exist in guilds; the guild check is for the type
        checker.

        Character profile images aren't used, because they're unreadable at
        author-icon size.
        """
        if self.character is not None and not self.character.is_pc and self.guild is not None:
            return str(self.guild.icon or "")
        return str(get_avatar(self.owner))

    @property
    def thumbnail_url(self) -> str:
        """The URL for the embed thumbnail."""
        if self.outcome.is_critical:
            return web_asset("dice/crit.webp")
        if self.outcome.is_messy:
            return web_asset("dice/messy.webp")
        if self.outcome.is_successful:
            return web_asset("dice/success.webp")
        if self.outcome.is_failure:
            return web_asset("dice/fail.webp")
        if self.outcome.is_total_failure:
            return web_asset("dice/total-fail.webp")

        return web_asset("dice/bestial.webp")

    @property
    def updates(self) -> str | None:
        """The roll's Surge, reroll, and Willpower status, one line each, if
        any apply. What hasn't been done yet is bolded."""
        lines = []
        state = self.state.buttons
        if self.surging:
            if state.surge == Surge.UNUSED:
                status = "**No Rouse**"
            elif state.surge_reroll:
                status = "Rouse Made w/ Re-roll"
            else:
                status = "Rouse Made"
            lines.append(f"`Surge:` {status}")

        if state.rerolled:
            original = self.state.original_outcome
            lines.append(f"`Reroll:` {self.outcome.descriptor} from `{original}`")
            if self.character is not None:
                # Only characters have Willpower to mark
                lines.append("`WP:` Marked" if state.wp_marked else "`WP:` **Not Marked**")

        return "\n".join(lines) or None

    @property
    def surging(self) -> bool:
        """Whether the roll uses a Blood Surge."""
        if self.character is None or self.character.splat == "mortal":
            return False

        # A pool surges only by naming the Surge trait itself; multiword names
        # such as "Surge Strike" or "Brawl (Power Surge)" don't count
        if self.outcome.pool_str and any(
            trait.casefold() == "surge" for trait in pool_traits(self.outcome.pool_str)
        ):
            return True
        return re.search(r"\bsurge\b", self.comment or "", re.IGNORECASE) is not None
