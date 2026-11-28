"""Settings menu classes, methods, enums, and functions."""

from collections.abc import Callable
from enum import IntEnum, StrEnum, auto
from typing import Any, Self, cast

import discord
from discord import (
    ButtonStyle,
    ChannelType,
    ComponentType,
    SelectDefaultValue,
    SelectDefaultValueType,
    SelectOption,
)
from discord.ui import Button, Select, TextDisplay
from loguru import logger

import ui
from constants import PATREON, PATREON_PRICE, Theme
from ctx import AppCtx
from inconnu.character.display.trackmoji import (
    emojify_blood_potency,
    emojify_humanity,
    emojify_hunger,
    emojify_track,
)
from inconnu.vr.dicemoji import emojify
from models import ExpPerms, HiddenDicePerms, ResonanceMode, VGuild, VUser
from services.premium import is_supporter
from utils.permissions import is_admin


async def show(ctx: AppCtx, scope: str):
    """Present the settings menu."""
    if scope == "guild":
        if ctx.guild is None:
            await ui.embeds.error(ctx, "Server settings are not available in DMs.")
            return
        obj = await VGuild.get_or_fetch(ctx.guild)
    else:
        obj = await VUser.get_or_fetch(ctx.user.id)

    view = SettingsMenu(ctx, obj, is_admin(ctx.user), supporter=is_supporter(ctx.user.id))
    await ctx.respond(view=view, ephemeral=True)


def theme_preview(theme: Theme) -> str:
    """A sample roll and trackers in the theme, using every emoji."""
    dice = f"{emojify(theme, [10, 7, 3, 1], False)} {emojify(theme, [10, 6, 4, 1], True)}"
    return "\n".join(
        (
            f"**Dice**\n{dice}",
            f"**Health**\n{emojify_track(theme, 'x//....')}",
            f"**Humanity**\n{emojify_humanity(theme, 7, 2)}",
            emojify_humanity(theme, 7, 4),  # Degeneration
            f"**Blood Potency**\n{emojify_blood_potency(theme, 3)}",
            emojify_blood_potency(theme, 0),  # Unfilled
            f"**Hunger**\n{emojify_hunger(theme, 3)}",
        )
    )


class SettingsIDs(IntEnum):
    """Menu item IDs used for quick lookups.

    The order here doesn't matter, as the menu doesn't need stable IDs across
    invocations/processes."""

    EMOJIS = auto()
    AUTO_IMPAIRMENT = auto()
    OBLIVION = auto()
    RESONANCE = auto()
    EXPERIENCE = auto()
    UPDATES = auto()
    CHANGELOG = auto()
    DELETION = auto()
    MAX_HUNGER = auto()
    HIDDEN_DICE = auto()
    STORYTELLER_ROLE = auto()
    THEME = auto()
    THEME_PREVIEW = auto()


class OblivionOptions(StrEnum):
    RAW = "1 10"
    ONES = "1"
    TENS = "10"
    NONE = "0"

    @property
    def description(self) -> str:
        """Text representation of the option."""
        match self:
            case OblivionOptions.RAW:
                return "1s and 10s (RAW)"
            case OblivionOptions.ONES:
                return "1s only"
            case OblivionOptions.TENS:
                return "10s only"
            case OblivionOptions.NONE:
                return "Never"

    def to_list(self) -> list[int]:
        """The list value of the setting."""
        if self == OblivionOptions.NONE:
            return []
        return list(map(int, self.split()))

    @classmethod
    def from_list(cls, val: list[int]) -> Self:
        """Construct an OblivionOption from a list."""
        if not val:
            # NONE is stored as an empty list (see to_list())
            return cls(cls.NONE)
        str_val = " ".join(map(str, val))
        return cls(str_val)


class SettingsMenu(discord.ui.DesignerView):
    """The settings menu."""

    def __init__(self, ctx: AppCtx, scope: VGuild | VUser, admin: bool, *, supporter=False):
        super().__init__(timeout=300, disable_on_timeout=True)
        self.scope = scope
        self.ctx = ctx
        self.admin = admin
        self.supporter = supporter

        if isinstance(self.scope, VUser):
            title = "User Settings"
            description = "Update your personal settings. These follow you across servers."
        else:
            title = "Server Settings"
            description = f"Update settings for **{self.scope.name}**."

        container = discord.ui.Container(TextDisplay(f"# {title}\n{description}"))
        self.container = container
        self.add_item(container)
        container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacingSize.large))

        # Accessibility settings
        container.add_text("## Accessibility")
        button = Button(
            label="Yes" if self.scope.settings.use_emojis else "No",
            style=self.button_style(self.scope.settings.use_emojis),
            id=SettingsIDs.EMOJIS,
            disabled=isinstance(self.scope, VGuild) and not admin,
        )
        button.callback = self.toggle_emojis
        container.add_section(
            TextDisplay("### Use emojis?\nUse custom emojis for dice, damage, etc."),
            accessory=button,
        )

        if isinstance(self.scope, VUser):
            # APPEARANCE SETTINGS
            container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacingSize.large))
            self._add_theme_settings(container, self.scope, supporter)

            # GAMEPLAY SETTINGS
            container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacingSize.large))
            container.add_text("## Gameplay")

            auto_impairment = self.scope.settings.auto_impairment
            button = Button(
                label=self.button_label(auto_impairment),
                style=self.button_style(auto_impairment),
                id=SettingsIDs.AUTO_IMPAIRMENT,
            )
            button.callback = self.toggle_auto_impairment
            container.add_section(
                TextDisplay(
                    "### Automatically apply Impairment?\n"
                    "Subtract Impairment penalties from your rolls automatically. "
                    "Use `impairment_category` to change it for a single roll."
                ),
                accessory=button,
            )

        if isinstance(self.scope, VGuild):
            # STORYTELLER SETTINGS
            container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacingSize.large))

            select = Select(
                select_type=ComponentType.role_select,
                id=SettingsIDs.STORYTELLER_ROLE,
                min_values=0,
                disabled=not admin,
            )
            if (role_id := self.scope.settings.storyteller_role) is not None:
                select.add_default_value(id=role_id, type=SelectDefaultValueType.role)
            select.callback = self.set_storyteller_role
            container.add_text(
                "## Storytellers\n"
                "### Storyteller role\n"
                "Members with this role are Storytellers without being admins. "
                "Clear it to remove their Storyteller powers."
            )
            container.add_row(select)

            # GAMEPLAY SETTINGS
            container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacingSize.large))

            # Hidden dice
            options = [
                SelectOption(
                    label=perm.description,
                    value=perm,
                    default=self.scope.settings.hidden_dice_permissions == perm,
                )
                for perm in HiddenDicePerms
            ]
            select = Select(options=options, id=SettingsIDs.HIDDEN_DICE, disabled=not admin)
            select.callback = self.set_hidden_dice_permissions
            container.add_text(
                "## Gameplay\n"
                "### Hidden dice\n"
                "Who can use `dice:Hide` to show others only a roll's outcome and pool."
            )
            container.add_row(select)

            # Resonance mode
            current_resonance = self.scope.settings.resonance
            options = [
                SelectOption(label=opt.description, value=opt, default=opt == current_resonance)
                for opt in list(ResonanceMode)
            ]
            select = Select(
                select_type=ComponentType.string_select,
                options=options,
                id=SettingsIDs.RESONANCE,
                disabled=not admin,
            )
            select.callback = self.set_resonance_mode

            resonance_cmd = ctx.bot.cmd_mention("resonance")
            container.add_text(
                f"### Resonance mode\nChange Resonance probabilities in {resonance_cmd}."
            )
            container.add_row(select)

            # Oblivion stains settings
            current_oblivion = OblivionOptions.from_list(self.scope.settings.oblivion_stains)
            options = [
                SelectOption(label=opt.description, value=opt, default=opt == current_oblivion)
                for opt in list(OblivionOptions)
            ]
            select = Select(
                select_type=ComponentType.string_select,
                options=options,
                id=SettingsIDs.OBLIVION,
                disabled=not admin,
            )
            select.callback = self.set_oblivion_stains
            container.add_text(
                "### Oblivion stains\nWhen to apply Stains for Oblivion Rouse checks."
            )
            container.add_row(select)

            # Max hunger select
            current_max_hunger = str(self.scope.settings.max_hunger)
            options = [
                SelectOption(label="5 (RAW)", value="5", default=current_max_hunger == "5"),
                SelectOption(label="10", value="10", default=current_max_hunger == "10"),
            ]
            select = Select(options=options, id=SettingsIDs.MAX_HUNGER, disabled=not admin)
            select.callback = self.set_max_hunger
            container.add_text("### Max hunger\nOverride standard maximum Hunger rating.")
            container.add_row(select)

            # Experience permissions
            options = [
                SelectOption(
                    label=perm.description,
                    value=perm,
                    default=self.scope.settings.experience_permissions == perm,
                )
                for perm in ExpPerms
            ]
            select = Select(options=options, id=SettingsIDs.EXPERIENCE, disabled=not admin)
            select.callback = self.set_experience_permissions
            container.add_text("### Experience\nSet user permissions for adjusting XP.")
            container.add_row(select)

            # MONITORING SETTINGS
            container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacingSize.large))

            # Character updates channel
            self._add_channel_select(
                container,
                "## Monitoring\n"
                "### Character updates channel\nDisplay character updates across the server.",
                SettingsIDs.UPDATES,
                self.scope.settings.update_channel,
                self.set_update_channel,
                admin,
            )

            # Rolepost changelog channel
            self._add_channel_select(
                container,
                "### Rolepost changelog channel\nWhere to notify about Rolepost edits.",
                SettingsIDs.CHANGELOG,
                self.scope.settings.changelog_channel,
                self.set_changelog_channel,
                admin,
            )

            # Rolepost deletion channel
            self._add_channel_select(
                container,
                "### Rolepost deletion channel\nWhere to notify about Rolepost deletions.",
                SettingsIDs.DELETION,
                self.scope.settings.deletion_channel,
                self.set_deletion_channel,
                admin,
            )

    def _add_theme_settings(self, container: discord.ui.Container, vuser: VUser, supporter: bool):
        """Add the emoji theme select, with a preview for supporters and a
        Patreon link for everyone else. Users without emojis get a note instead."""
        heading = "## Appearance\n### Emoji theme\nRestyle dice and tracker emojis."
        if not vuser.settings.use_emojis:
            container.add_text(f"{heading}\n-# Disabled by the **Use emojis?** setting.")
            return

        container.add_text(heading)

        # Non-supporters get the standard theme, whatever they chose before.
        # Values are member names, since Discord rejects the standard
        # theme's empty value.
        current_theme = vuser.settings.theme if supporter else Theme.STANDARD
        options = [
            SelectOption(
                label=theme.human_name,
                value=theme.name,
                description=theme.description or None,
                default=theme == current_theme,
            )
            for theme in Theme
        ]
        select = Select(options=options, id=SettingsIDs.THEME, disabled=not supporter)
        select.callback = self.set_theme
        container.add_row(select)

        if supporter:
            container.add_item(
                TextDisplay(theme_preview(current_theme), id=SettingsIDs.THEME_PREVIEW)
            )
        else:
            patreon = Button(label="Patreon", url=PATREON)
            container.add_section(
                TextDisplay(f"Become a patron for only {PATREON_PRICE} to choose a theme!"),
                accessory=patreon,
            )

    @staticmethod
    def button_label(setting: bool) -> str:
        """The button label (Yes/No) for the setting."""
        return "Yes" if setting else "No"

    @staticmethod
    def button_style(setting: bool) -> ButtonStyle:
        """The button style based on the value for the current setting."""
        return ButtonStyle.primary if setting else ButtonStyle.secondary

    def _log_update(self, interaction: discord.Interaction, text: str, val: Any):
        """Log an update event."""
        if interaction.guild is None or interaction.user is None:
            logger.warning("Unable to log: {} -> {}", text, val)
        elif isinstance(self.scope, VGuild):
            logger.info(
                "{} ({}): {} -> {}", interaction.guild.name, interaction.user.name, text, val
            )
        else:
            logger.info("{}: {} -> {}", interaction.user.name, text, val)

    async def toggle_emojis(self, interaction: discord.Interaction):
        """Toggle emoji display (server/user)."""
        self.scope.settings.accessibility = not self.scope.settings.accessibility

        if isinstance(self.scope, VUser):
            # The theme settings depend on emojis, so rebuild the whole menu
            self.stop()
            menu = SettingsMenu(self.ctx, self.scope, self.admin, supporter=self.supporter)
            await interaction.edit(view=menu)
        else:
            button = cast(Button, self.get_item(SettingsIDs.EMOJIS))
            button.style = self.button_style(self.scope.settings.use_emojis)
            button.label = "Yes" if self.scope.settings.use_emojis else "No"
            await interaction.edit(view=self)

        await self.scope.save_changes()

        self._log_update(interaction, "Use emojis", not self.scope.settings.accessibility)

    async def toggle_auto_impairment(self, interaction: discord.Interaction):
        """Toggle automatic impairment penalties (user only)."""
        vuser = cast(VUser, self.scope)
        vuser.settings.auto_impairment = not vuser.settings.auto_impairment

        button = cast(Button, self.get_item(SettingsIDs.AUTO_IMPAIRMENT))
        button.style = self.button_style(vuser.settings.auto_impairment)
        button.label = self.button_label(vuser.settings.auto_impairment)

        await interaction.edit(view=self)
        await vuser.save_changes()

        self._log_update(interaction, "Auto impairment", vuser.settings.auto_impairment)

    async def set_theme(self, interaction: discord.Interaction):
        """Set the emoji theme (user only)."""
        select = cast(Select, self.get_item(SettingsIDs.THEME))
        name = cast(list[str], select.values)[0]
        self._update_select_default(select, name)

        vuser = cast(VUser, self.scope)
        vuser.settings.theme = Theme[name]

        preview = cast(TextDisplay, self.get_item(SettingsIDs.THEME_PREVIEW))
        preview.content = theme_preview(vuser.settings.theme)

        await interaction.edit(view=self)
        await vuser.save_changes()

        self._log_update(interaction, "Theme", vuser.settings.theme.human_name)

    async def set_hidden_dice_permissions(self, interaction: discord.Interaction):
        """Set who may hide their dice (server only)."""
        select = cast(Select, self.get_item(SettingsIDs.HIDDEN_DICE))
        perms = cast(list[str], select.values)[0]
        self._update_select_default(select, perms)

        vguild = cast(VGuild, self.scope)
        vguild.settings.hidden_dice_permissions = HiddenDicePerms(perms)

        await interaction.edit(view=self)
        await vguild.save_changes()

        self._log_update(interaction, "Hidden dice permissions", perms)

    async def set_oblivion_stains(self, interaction: discord.Interaction):
        """Set Oblivion stains mode."""
        select = cast(Select, self.get_item(SettingsIDs.OBLIVION))
        values = cast(list[str], select.values)
        self._update_select_default(select, values[0])

        stains = OblivionOptions(values[0]).to_list()
        vguild = cast(VGuild, self.scope)
        vguild.settings.oblivion_stains = stains

        await interaction.edit(view=self)
        await vguild.save_changes()

        self._log_update(interaction, "Oblivion stains", stains)

    async def set_resonance_mode(self, interaction: discord.Interaction):
        """Switch Resonance mode."""
        select = cast(Select, self.get_item(SettingsIDs.RESONANCE))
        resonance: str = cast(list[str], select.values)[0]
        self._update_select_default(select, resonance)

        vguild = cast(VGuild, self.scope)
        vguild.settings.resonance = ResonanceMode(resonance)

        await interaction.edit(view=self)
        await vguild.save_changes()

        self._log_update(interaction, "Add empty resonance", vguild.settings.add_empty_resonance)

    async def set_update_channel(self, interaction: discord.Interaction):
        """Set the update channel by calling the shared setter."""
        await self._set_channel(interaction, SettingsIDs.UPDATES, "update_channel")

    async def set_changelog_channel(self, interaction: discord.Interaction):
        """Set the rolepost changelog channel by calling the shared setter."""
        await self._set_channel(interaction, SettingsIDs.CHANGELOG, "changelog_channel")

    async def set_deletion_channel(self, interaction: discord.Interaction):
        """Set the rolepost deletion channel by calling the shared setter."""
        await self._set_channel(interaction, SettingsIDs.DELETION, "deletion_channel")

    async def set_storyteller_role(self, interaction: discord.Interaction):
        """Set or clear the server's Storyteller role."""
        select = cast(Select, self.get_item(SettingsIDs.STORYTELLER_ROLE))
        roles = cast(list[discord.Role], select.values)
        role = roles[0] if roles else None

        vguild = cast(VGuild, self.scope)
        vguild.settings.storyteller_role = role.id if role is not None else None
        select.default_values = (
            [SelectDefaultValue(id=role.id, type=SelectDefaultValueType.role)] if role else []
        )

        await interaction.edit(view=self)
        await vguild.save_changes()

        self._log_update(interaction, "Storyteller role", role.name if role else None)

    async def set_max_hunger(self, interaction: discord.Interaction):
        """Set the server's max Hunger rating."""
        select = cast(Select, self.get_item(SettingsIDs.MAX_HUNGER))
        values = cast(list[str], select.values)
        new_max_hunger = int(values[0])

        self._update_select_default(select, values[0])

        vguild = cast(VGuild, self.scope)
        vguild.settings.max_hunger = new_max_hunger

        await interaction.edit(view=self)
        await vguild.save_changes()

        self._log_update(interaction, "Max hunger", new_max_hunger)

    async def set_experience_permissions(self, interaction: discord.Interaction):
        """Set experience permissions."""
        select = cast(Select, self.get_item(SettingsIDs.EXPERIENCE))
        perms = cast(list[str], select.values)[0]
        self._update_select_default(select, perms)

        vguild = cast(VGuild, self.scope)
        vguild.settings.experience_permissions = ExpPerms(perms)

        await interaction.edit(view=self)
        await vguild.save_changes()

        self._log_update(interaction, "Experience permissions", perms)

    async def _set_channel(
        self,
        interaction: discord.Interaction,
        component: SettingsIDs,
        channel_key: str,
    ):
        """Set the channel and update the select to the new default."""
        if not isinstance(self.scope, VGuild):
            raise ValueError("Expected a VGuild")

        select = cast(Select, self.get_item(component))
        channel = cast(discord.TextChannel, cast(list[str], select.values)[0])

        setattr(self.scope.settings, channel_key, channel.id)
        select.default_values = [
            SelectDefaultValue(id=channel.id, type=SelectDefaultValueType.channel)
        ]

        await interaction.edit(view=self)
        await self.scope.save_changes()

        self._log_update(interaction, channel_key, f"#{channel.name}")

    @staticmethod
    def _update_select_default(select: Select, val: str):
        """Update a Select's default."""
        for option in select.options:
            option.default = option.value == val

    @staticmethod
    def _add_channel_select(
        container: discord.ui.Container,
        text: str,
        id: SettingsIDs,
        default: int | None,
        callback: Callable,
        admin: bool,
    ):
        """Add a channel select to the container."""
        select = Select(
            select_type=ComponentType.channel_select,
            channel_types=[ChannelType.text],
            id=id,
            disabled=not admin,
        )
        if default is not None:
            select.add_default_value(id=default, type=SelectDefaultValueType.channel)
        select.callback = callback

        container.add_text(text)
        container.add_row(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Check that the user is authorized for settings changes."""
        if isinstance(self.scope, VGuild):
            return is_admin(interaction.user)

        # Users can always change their settings
        return True
