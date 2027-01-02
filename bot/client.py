"""The Discord client."""

from __future__ import annotations

import logging
import sqlite3

import discord
from discord import app_commands

from bot.cards import Cards
from bot.closer import Closer
from bot.config import Config
from bot.help import help_embed
from bot.more import DealButton, SideboardingButton, open_more_form
from bot.paging import PageButton, PagePicker
from bot.panel import (
    ChannelPicker,
    DeckPicker,
    NewSetForm,
    PanelButton,
    PlacePicker,
    TurnsPicker,
)
from bot.poster import Poster
from bot.remover import Remover
from bot.results import MAX_CHOICES, ThreadButton, ask_to_delete, choose_set_view, may_manage
from bot.resume import ResumeButton
from bot.ui import reply, report
from bot.voting import PeekButton, ShowVotesButton, VoteButton
from storage.store import Store

log = logging.getLogger(__name__)

mulligan = app_commands.Group(
    name="mulligan", description="Deal opening hands and vote on them", guild_only=True
)


@mulligan.command(name="new", description="Deal opening hands into a thread to vote on")
async def new(interaction: discord.Interaction) -> None:
    await interaction.response.send_modal(NewSetForm())


@mulligan.command(name="more", description="Deal more hands into this thread")
async def more(interaction: discord.Interaction) -> None:
    sets = interaction.client.store.in_thread(interaction.channel_id)
    if not sets:
        await reply(interaction, "Use this in a thread where I posted hands with `/mulligan new`.")
    elif len(sets) == 1:
        await open_more_form(interaction, sets[0])
    else:
        text = "Which set gets more hands?"
        if len(sets) > MAX_CHOICES:
            text += (
                f" These are the {MAX_CHOICES} newest. For an older one, press **Deal more hands** "
                "under its hands."
            )
        await reply(interaction, text, view=choose_set_view(sets, "more"))


@mulligan.command(name="delete", description="Delete a set of hands, with its votes and messages")
async def delete(interaction: discord.Interaction) -> None:
    sets = interaction.client.store.in_thread(interaction.channel_id)
    # With none of their own, asking about the newest says who can delete it.
    sets = [s for s in sets if may_manage(interaction, s)] or sets[:1]
    if not sets and interaction.client.store.messages_to_remove(interaction.channel_id):
        await reply(interaction, "The set is deleted. I'm still removing its messages.")
    elif not sets and isinstance(interaction.channel, discord.Thread):
        await reply(
            interaction,
            "No set is saved in this thread. Messages left from an old one can be removed by hand.",
        )
    elif not sets:
        await reply(interaction, "Use this in the thread that has the hands.")
    elif len(sets) == 1:
        await ask_to_delete(interaction, sets[0])
    else:
        text = "Which set do you want to delete?"
        if len(sets) > MAX_CHOICES:
            text += f" These are the {MAX_CHOICES} newest."
        await reply(interaction, text, view=choose_set_view(sets, "delete"))


@mulligan.command(name="help", description="What the commands and buttons do")
async def show_help(interaction: discord.Interaction) -> None:
    await reply(interaction, None, embed=help_embed())


class MulliganBot(discord.Client):
    def __init__(self, config: Config, conn: sqlite3.Connection) -> None:
        # Only servers, channels and threads: no messages, no members, and nothing kept in memory
        # that isn't used. User text must never mention anyone.
        super().__init__(
            intents=discord.Intents(guilds=True),
            allowed_mentions=discord.AllowedMentions.none(),
            member_cache_flags=discord.MemberCacheFlags.none(),
            chunk_guilds_at_startup=False,
            max_messages=None,
        )
        self.config = config
        self.store = Store(conn)
        self.cards = Cards(self.store)
        self.poster = Poster(self)
        self.closer = Closer(self)
        self.remover = Remover(self)
        self.tree = app_commands.CommandTree(self)
        self.tree.on_error = self.on_command_error

    def register(self) -> None:
        """Commands, and the buttons that keep working after a restart. No network."""
        self.tree.add_command(mulligan)
        self.add_dynamic_items(
            VoteButton,
            PeekButton,
            ShowVotesButton,
            DeckPicker,
            ChannelPicker,
            PlacePicker,
            PanelButton,
            TurnsPicker,
            ResumeButton,
            ThreadButton,
            DealButton,
            SideboardingButton,
            PageButton,
            PagePicker,
        )

    async def setup_hook(self) -> None:
        self.register()
        self.closer.delete_old()
        guild = None
        if self.config.dev_guild_id:
            guild = discord.Object(id=self.config.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
        try:
            synced = await self.tree.sync(guild=guild)
        except discord.Forbidden:
            if guild is None:
                raise
            log.error("Not in the DEV_GUILD_ID server. Install the bot there, then restart it")
            return
        log.info("Registered %d commands %s", len(synced), "on the test server" if guild else "")

    async def on_ready(self) -> None:
        log.info("Connected as %s", self.user)
        self.poster.start()
        self.closer.schedule()
        self.remover.start()

    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        self.store.forget_thread(payload.thread_id)

    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        self.store.forget_channel(channel.id)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        """Not called for a server that is only unavailable for a while."""
        log.info("Removed from a server. Deleted its %d sets", self.store.forget_guild(guild.id))

    async def on_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        await report(interaction, error, "A command")

    async def close(self) -> None:
        self.closer.stop()
        await self.poster.stop()
        await self.remover.stop()
        await super().close()
