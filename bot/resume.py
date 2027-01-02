"""The button that goes on with a set whose posting was paused."""

from __future__ import annotations

import discord

from bot.panel import answer_then_post
from bot.permissions import may_add_hands
from bot.ui import Pressable, reply


class ResumeButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:resume:(?P<id>[0-9]+)",
):
    def __init__(self, set_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Resume",
                style=discord.ButtonStyle.primary,
                custom_id=f"mull:resume:{set_id}",
            )
        )
        self.set_id = set_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        s = interaction.client.store.get(self.set_id)
        if s is None:
            await reply(interaction, "I don't have this set any more.")
        elif s.owner_id != interaction.user.id and not may_add_hands(interaction, s.channel_id):
            await reply(interaction, "You don't have permission to resume this.")
        elif interaction.client.poster.resume(self.set_id):
            layout = interaction.message.flags.components_v2  # on a setup message
            await answer_then_post(interaction, self.set_id, "Resuming…", layout=layout)
        else:
            await reply(interaction, "This set isn't paused.")


def resume_view(set_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ResumeButton(set_id))
    return view


async def offer_resume(interaction: discord.Interaction, set_id: int) -> None:
    await reply(
        interaction,
        "Posting stopped part-way. Check that I can still post in this thread, then press Resume.",
        view=resume_view(set_id),
    )
