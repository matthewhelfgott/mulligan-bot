"""Helpers for buttons and forms."""

from __future__ import annotations

import logging

import discord

log = logging.getLogger(__name__)


async def reply(interaction: discord.Interaction, content: str | None, **kwargs: object) -> None:
    """A private reply, whether or not the interaction was already answered."""
    if interaction.response.is_done():
        await interaction.followup.send(content, ephemeral=True, **kwargs)
    else:
        await interaction.response.send_message(content, ephemeral=True, **kwargs)


async def report(interaction: discord.Interaction, error: Exception, where: str) -> None:
    log.error("%s failed", where, exc_info=error)
    try:
        await reply(interaction, "Something went wrong. The error has been logged.")
    except discord.HTTPException:
        log.info("Could not tell the user (the interaction expired?)")


def only_text(text: str, button: discord.ui.Item | None = None, *, layout: bool) -> dict:
    """What to edit a private message with, so that only this is left. `layout`: it is a setup
    message, or was one. Those use Discord's newer layout, and then a message can't have normal
    text or embeds again."""
    if not layout:
        view = discord.ui.View(timeout=None).add_item(button) if button else None
        return {"content": text, "embed": None, "view": view}
    view = discord.ui.LayoutView(timeout=None).add_item(discord.ui.TextDisplay(text))
    if button:
        view.add_item(discord.ui.ActionRow(button))
    return {"content": None, "embed": None, "view": view}


class Pressable:
    """Mixin for persistent components. discord.py only logs an error in one of these, and the
    user sees "This interaction failed", so report it here."""

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            await self.pressed(interaction)
        except Exception as error:
            await report(interaction, error, type(self).__name__)

    async def pressed(self, interaction: discord.Interaction) -> None:
        raise NotImplementedError


FORM_LIFE_S = 3600  # discord.py keeps a form in memory until then if it is closed unsent


class Form(discord.ui.Modal):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(timeout=FORM_LIFE_S, **kwargs)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await report(interaction, error, type(self).__name__)
