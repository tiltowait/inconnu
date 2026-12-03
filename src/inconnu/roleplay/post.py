"""Tupperbox-style character posting."""

import asyncio
import re
from typing import TYPE_CHECKING, Any, cast

import discord
from beanie import PydanticObjectId
from loguru import logger
from pymongo.errors import PyMongoError

import errors
import inconnu
import services
import ui
from ctx import AppCtx
from models import HeaderSubdoc, RolepostState, RPPost, VChar
from services.haven import haven
from services.webhooks import UNKNOWN_WEBHOOK
from utils import get_avatar, re_paginate
from utils.text import collapse_text, pull_mentions
from utils.text import diff as text_diff
from utils.urls import docs_url, post_url

if TYPE_CHECKING:
    from bot import InconnuBot

__HELP_URL = docs_url("premium/roleposting")
POST_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True)

# Modal custom IDs, followed by the RolepostState's or RPPost's ID, so a
# submission after a restart can rebuild its modal
NEW_POST_PREFIX = "rolepost:"
EDIT_POST_PREFIX = "rolepost-edit:"


class PostModal(discord.ui.Modal):
    """A modal for getting post details. New posts keep their settings in a
    RolepostState (rebuilt from one with state=), saved once the modal opens."""

    SECTIONS = 2

    def __init__(self, character: VChar, bot: InconnuBot, *args: Any, **kwargs: Any):
        self.character = character
        self.bot = bot  # Used for webhook management
        self.post_to_edit = kwargs.pop("rp_post", None)
        self.message = kwargs.pop("message", None)
        mentions = " ".join(pull_mentions(kwargs.pop("mentions", "")))
        show_header = kwargs.pop("show_header", True)
        header_params = {
            param: kwargs.pop(param, None)
            for param in ("blush", "location", "merits", "flaws", "temp", "hunger")
        }
        state: RolepostState | None = kwargs.pop("state", None)

        self.state: RolepostState | None = None
        if self.post_to_edit is None:
            if state is None:
                state = RolepostState(
                    id=PydanticObjectId(),
                    header=HeaderSubdoc.create(character, **header_params),
                    mentions=mentions,
                    show_header=show_header,
                )
            self.state = state
            self.header = state.header
            self.mentions = state.mentions
            self.show_header = state.show_header
            kwargs["custom_id"] = f"{NEW_POST_PREFIX}{state.id}"
            starting_value = ""
            starting_title = ""
            starting_tags = ""
        else:
            self.header = self.post_to_edit.header
            self.mentions = ""
            self.show_header = True
            kwargs["custom_id"] = f"{EDIT_POST_PREFIX}{self.post_to_edit.id}"
            starting_value = self.post_to_edit.content
            starting_title = self.post_to_edit.title
            starting_tags = "; ".join(self.post_to_edit.tags)

        # Populate the modal
        post_len = 2000 if self.post_to_edit else 4000
        super().__init__(*args, **kwargs)
        # Fixed custom IDs, which submissions use to fill a rebuilt modal
        self.add_item(
            discord.ui.InputText(
                custom_id="message",
                label="Message",
                placeholder="Enter your post here.",
                value=starting_value,
                min_length=1,
                max_length=post_len,
                style=discord.InputTextStyle.long,
            )
        )
        if self.post_to_edit is None:
            for section in range(1, PostModal.SECTIONS):
                self.add_item(
                    discord.ui.InputText(
                        custom_id=f"message-{section}",
                        label="Message (cont)",
                        placeholder="Use if your post is too long to fit the first textbox.",
                        value=starting_value,
                        max_length=post_len,
                        required=False,
                        style=discord.InputTextStyle.long,
                    )
                )
        self.add_item(
            discord.ui.InputText(
                custom_id="title",
                label="Bookmark title",
                placeholder="(Optional) A title for easy bookmarking",
                value=starting_title,
                max_length=128,
                style=discord.InputTextStyle.short,
                required=False,
            )
        )
        self.add_item(
            discord.ui.InputText(
                custom_id="tags",
                label="Tags",
                placeholder="(Optional) Separate with ;",
                value=starting_tags,
                max_length=128,
                style=discord.InputTextStyle.short,
                required=False,
            )
        )

    def _clean_post_content(self) -> str | list[str]:
        """Clean and attempt to normalize the post content."""
        if self.post_to_edit is None:
            contents = [
                child.value for child in self.children[0 : PostModal.SECTIONS] if child.value
            ]
            return re_paginate(contents)
        # The modal limits edits to one message, so there's nothing to paginate
        return (self.children[0].value or "").strip()

    def _clean_title(self) -> str:
        """Clean the title."""
        return collapse_text(self.children[-2].value or "")

    def _clean_tags(self) -> list[str]:
        """Clean and separate the tags."""
        raw_tags = (self.children[-1].value or "").lower().replace(",", ";")
        tags = re.sub(r"[^\w\s;\(\)]+", "", raw_tags)
        tags = tags.split(";")

        cleaned_tags = []
        for tag in tags:
            if cleaned := collapse_text(tag):
                cleaned_tags.append(cleaned[: RPPost.MAX_TAG_LEN].strip())

        return sorted(set(cleaned_tags))  # Make sure the tags are unique

    async def callback(self, interaction: discord.Interaction):
        """Set the Rolepost content."""
        if self.post_to_edit is None:
            await self._new_rp_post(interaction)
        else:
            await self._edit_rp_post(interaction)

    async def _edit_rp_post(self, interaction: discord.Interaction):
        """Edit an existing post."""
        new_content = self._clean_post_content()
        assert isinstance(new_content, str)  # Always str when editing
        if not new_content:
            await ui.embeds.error(
                interaction,
                "To remove your post, use `Post: Delete`.",
                title="Your post can't be empty",
            )
            return

        # The post may have been deleted or edited elsewhere since the modal
        # opened. Saving the modal's stale copy would undo that.
        current = await RPPost.get(self.post_to_edit.id)
        if current is None or current.deleted:
            await ui.embeds.error(
                interaction,
                "The post was deleted while you were editing it.",
                title="Unable to edit post",
            )
            return
        self.post_to_edit = current

        post_to_changelog = False

        if new_content != self.post_to_edit.content:
            post_to_changelog = True
            # Only the webhook that sent the message can edit it. Looking it up
            # (rather than preparing one) never creates a webhook.
            webhook = await self.bot.matching_webhook(interaction.channel, self.message.author.id)
            edited = False
            if webhook is not None:
                try:
                    await webhook.edit_message(self.message.id, content=new_content)
                    edited = True
                except discord.NotFound as err:
                    logger.info("Unable to edit Rolepost {}: {}", self.message.id, err)
                    if err.code == UNKNOWN_WEBHOOK:
                        # Stop using it; the next post makes a new one
                        self.bot.webhook_cache.forget(webhook.webhook)

            if edited:
                self.post_to_edit.edit_post(new_content)
            else:
                await ui.embeds.error(
                    interaction,
                    (
                        "The message wasn't found. Either someone deleted it while you "
                        "were editing, or else the webhook that created it was deleted."
                    ),
                    title="Unable to edit message",
                )
                return

        # Finish updating the post and inform the user
        self.post_to_edit.title = self._clean_title() or None
        self.post_to_edit.tags = self._clean_tags()
        await self.post_to_edit.save_changes()

        await interaction.response.send_message("Post updated!", ephemeral=True, delete_after=3)
        logger.info("POST: {} edited a post ({})", self.character.name, self.message.id)

        if post_to_changelog:
            await self._post_to_changelog(interaction)

    async def _new_rp_post(self, interaction: discord.Interaction):
        """Make a new Rolepost."""
        # Only edits return a single string
        contents = cast(list[str], self._clean_post_content())
        if not contents:
            await ui.embeds.error(interaction, "Your post can't be empty.", title="Nothing to post")
            return

        # We need an interaction response, but the user doesn't need to see one.
        # It overlaps with sending the post. Errors must wait for it, so the
        # reporter knows the interaction was already answered.
        ack = asyncio.create_task(interaction.response.defer())
        try:
            await self._send_rp_post(interaction, contents)
        finally:
            await ack
        await self.forget_state()

    async def save_state(self):
        """Save a new post's settings, so a submission after a restart can
        still post. A failure only costs that."""
        if self.state is None:
            return
        try:
            await self.state.insert()
            logger.debug("Saved {}'s Rolepost state", self.character.name)
        except PyMongoError:
            logger.exception("Couldn't save Rolepost state {}", self.state.id)

    async def forget_state(self):
        """Delete a new post's saved settings, now that it's posted. Ones left
        behind expire."""
        if self.state is None:
            return
        try:
            await self.state.delete()
        except PyMongoError:
            logger.exception("Couldn't delete Rolepost state {}", self.state.id)

    async def _send_rp_post(self, interaction: discord.Interaction, contents: list[str]):
        """Send the Rolepost's messages and register them."""
        assert interaction.user is not None
        webhook_avatar = self.character.profile_image_url or get_avatar(interaction.user)
        identity = {"username": self.character.name, "avatar_url": webhook_avatar}

        # The Rolepost's messages, in order: header, pages, mentions
        messages: list[dict[str, discord.Embed | str | discord.AllowedMentions]] = []
        if self.show_header:
            # We take a regular header embed as a base, then modify it ... a lot
            header_embed = inconnu.header.embed(self.header, self.character, True)
            header_embed.description = (
                header_embed.description or ""
            ) + f"\n*Author: {interaction.user.mention}*"
            messages.append({"embed": header_embed})
        messages.extend({"content": page, "allowed_mentions": POST_MENTIONS} for page in contents)
        if self.mentions:
            messages.append({"content": self.mentions, "allowed_mentions": POST_MENTIONS})

        webhook, first = await self.bot.webhook_send(interaction.channel, **identity, **messages[0])
        sent = [first]
        for message in messages[1:]:
            sent.append(await webhook.send(**identity, **message))

        # Every page's record has the whole chain, not just its own ID
        id_chain = [message.id for message in sent]
        header_message = sent[0] if self.show_header else None
        start = 1 if self.show_header else 0
        post_messages = sent[start : start + len(contents)]

        # Register the messages
        if header_message is not None:
            await inconnu.header.register(interaction, header_message, self.character)
            logger.info("POST: {} registered header", self.character.name)

        # Extract the user mentions as pure ints
        mention_ids = []
        for mention in self.mentions.split():
            if match := re.search(r"<@!?(\d+)>", mention):
                try:
                    mention_ids.append(int(match.group(1)))
                except ValueError:
                    # This shouldn't ever happen, but just in case
                    continue

        # Register the Rolepost
        title = self._clean_title() or None
        tags = self._clean_tags()
        for content, message in zip(contents, post_messages):
            db_rp_post = RPPost.new(
                interaction=interaction,
                character=self.character,
                header=self.header,
                content=content,
                message=message,
                mentions=mention_ids,
                title=title,
                tags=tags,
            )
            db_rp_post.id_chain = id_chain
            await db_rp_post.insert()

            # We only want to save the tags and bookmark for the first post
            title = None
            tags = []

        logger.info("POST: {} registered post", self.character.name)

    async def _post_to_changelog(self, interaction: discord.Interaction):
        """Post the edited message to the RP changelog."""
        assert interaction.guild is not None
        assert interaction.user is not None
        if changelog_id := await services.settings.changelog_channel(interaction.guild):
            # Prep the diff
            post = self.post_to_edit
            if post.id is None:
                raise ValueError("Rolepost has not been saved")
            diff = text_diff(post.history[0].content, post.content)

            # Prep the embed
            description = (
                f"{interaction.user.mention} edited a post in <#{post.location}>.\n"
                f"```diff\n{diff}\n"
            )
            description = description[:3996] + "```"  # Ensure we don't overflow

            embed = discord.Embed(
                title="Rolepost Edited",
                description=description,
                url=post_url(post.id),
            )
            embed.set_author(name=post.header.char_name, icon_url=get_avatar(interaction.user))
            embed.set_thumbnail(url=self.character.profile_image_url)
            embed.add_field(name=" ", value=str(post.url))
            embed.timestamp = self.post_to_edit.utc_date

            # Prep the channel and send
            changelog = interaction.client.get_partial_messageable(changelog_id)
            try:
                await changelog.send(embed=embed)
                logger.info("POST: Sent changelog to {}: {}", interaction.guild.name, changelog_id)
            except discord.Forbidden:
                logger.info(
                    "POST: Unable to post changelog in {}: {}",
                    interaction.guild.name,
                    changelog_id,
                )
            except discord.HTTPException as err:
                logger.info(
                    "Unable to post changelog in {}: {} ({})",
                    interaction.guild.name,
                    changelog_id,
                    err,
                )
        else:
            logger.debug("POST: Changelog channel not set: {}", interaction.guild.name)


@haven(__HELP_URL)
async def create_post(ctx: AppCtx, character: VChar, **kwargs: Any):
    """Create a modal that sends a Rolepost."""
    if ctx.bot.can_webhook(ctx.channel):
        modal = PostModal(character, ctx.bot, title=f"{character.name}'s Post", **kwargs)
        await ctx.send_modal(modal)
        await modal.save_state()
    else:
        await ui.embeds.error(
            ctx,
            "This feature requires `Manage Webhooks` permission.",
            title="Missing permissions",
        )


async def edit_post(ctx: AppCtx, message: discord.Message):
    """Edit a Rolepost."""
    rp_post = await RPPost.find_one({"message_id": message.id})

    # Need to perform some checks to ensure we can edit the post
    if rp_post is None:
        await ui.embeds.error(ctx, "This isn't a Rolepost!", help=__HELP_URL)
    elif ctx.user.id != rp_post.user:
        await ui.embeds.error(ctx, "You can only edit your own posts!", help=__HELP_URL)
    else:
        # It's a valid post, but we can only work our magic if the character
        # still exists. Otherwise, spit out an error.
        try:
            assert ctx.guild is not None
            character = await services.char_mgr.fetchone(
                ctx.guild,
                cast(discord.Member, ctx.user),
                str(rp_post.header.charid),
            )
            modal = PostModal(
                character,
                ctx.bot,
                title=f"Edit {rp_post.header.char_name}'s Post",
                rp_post=rp_post,
                message=message,
            )
            await ctx.send_modal(modal)

        except errors.CharacterNotFoundError:
            await ui.embeds.error(
                ctx,
                "You can't edit the post of a deleted character!",
                help=__HELP_URL,
            )
        except (errors.WrongGuild, errors.WrongOwner) as err:
            await ui.embeds.error(ctx, err, help=__HELP_URL)
