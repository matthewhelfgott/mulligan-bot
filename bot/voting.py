"""The Keep and Mulligan buttons under each hand."""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from weakref import WeakValueDictionary

import aiohttp
import discord

from bot.text import by_choice, plain, voter_names
from bot.ui import Form, Pressable, reply
from storage.store import Ballot, MulliganSet

log = logging.getLogger(__name__)

_FOOTER_MAX = 2000  # of Discord's 2,048 characters
_FIELD_MAX = 1000  # of Discord's 1,024 characters
_PEEK_MAX = 1800  # for each choice: a pop-up's text can have 4,000 characters in all
_EDIT_TIMEOUT_S = 20
# Discord puts a notice above it that the form will be submitted to the bot.
PEEK_NOTE = "This only shows the votes. There is nothing to submit."
CHOICES = ((True, "Keep"), (False, "Mulligan"))
_updates: WeakValueDictionary[int, _Updates] = WeakValueDictionary()  # by hand


def is_open(s: MulliganSet, now: int) -> bool:
    """Whether votes count. The clock only runs once everything is posted."""
    if s.closed_at is not None:
        return False
    return s.status in ("posting", "paused") or (s.status == "voting" and now < s.ends_at)


class VoteButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:vote:(?P<hand>[0-9]+):(?P<vote>keep|mull)",
):
    def __init__(self, hand_id: int, keep: bool) -> None:
        super().__init__(
            discord.ui.Button(
                label="Keep" if keep else "Mulligan",
                style=discord.ButtonStyle.secondary,
                custom_id=f"mull:vote:{hand_id}:{'keep' if keep else 'mull'}",
            )
        )
        self.hand_id, self.keep = hand_id, keep

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["hand"]), match["vote"] == "keep")

    async def pressed(self, interaction: discord.Interaction) -> None:
        store = interaction.client.store
        s = store.set_of_hand(self.hand_id)
        # The thread check stops buttons from an older database voting on another set's hand.
        if s is None or s.thread_id != interaction.channel_id:
            await reply(interaction, "I don't have this hand any more.")
            return
        now = int(time.time())
        if not is_open(s, now):
            await reply(interaction, "Voting has ended.")
            return
        user = interaction.user
        before = store.vote(self.hand_id, user.id, user.display_name, self.keep, now)
        choice = "Keep" if self.keep else "Mulligan"
        await interaction.response.defer()  # nothing visible, and then there is time to edit
        if not await update_hand(interaction, s, self.hand_id):
            await reply(
                interaction,
                f"Saved your vote: **{choice}**. I couldn't show it on the hand, but Who voted "
                "what has it.",
            )
        elif before == self.keep:
            await reply(interaction, f"Your vote is already **{choice}**.")
        elif before is not None and not store.votes_shown(self.hand_id):
            await reply(interaction, f"Changed your vote to **{choice}**.")


class PeekButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:peek:(?P<hand>[0-9]+)",
):
    """Shows one person who voted what on a hand, and changes nothing for anyone else."""

    def __init__(self, hand_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Peek",
                style=discord.ButtonStyle.primary,
                custom_id=f"mull:peek:{hand_id}",
            )
        )
        self.hand_id = hand_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["hand"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        store = interaction.client.store
        s = store.set_of_hand(self.hand_id)
        if s is None or s.thread_id != interaction.channel_id:
            await reply(interaction, "I don't have this hand any more.")
            return
        title = interaction.message.embeds[0].title if interaction.message.embeds else "This hand"
        ballots = store.ballots(s.id)
        votes = by_choice(ballots, voter_names(ballots))
        parts = [PEEK_NOTE, f"**{title}**"]
        for keep, label in CHOICES:
            voters = votes[self.hand_id, keep]
            parts.append(f"**{label} ({len(voters)})**\n{_names(voters, _PEEK_MAX)}")
        await interaction.response.send_modal(PeekPopUp("\n\n".join(parts)))


class PeekPopUp(Form, title="Votes on this hand"):
    """Only text. Discord adds Submit and Cancel to every pop-up, and here both just close it."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.add_item(discord.ui.TextDisplay(text))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()  # nothing visible


class ShowVotesButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:votes:(?P<hand>[0-9]+):(?P<do>show|hide)",
):
    """Shows or hides who voted what on the hand itself, for everyone, to talk it over."""

    def __init__(self, hand_id: int, show: bool) -> None:
        super().__init__(
            discord.ui.Button(
                label="Show everyone" if show else "Hide votes",
                style=discord.ButtonStyle.primary,
                custom_id=f"mull:votes:{hand_id}:{'show' if show else 'hide'}",
            )
        )
        self.hand_id, self.show = hand_id, show

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["hand"]), match["do"] == "show")

    async def pressed(self, interaction: discord.Interaction) -> None:
        store = interaction.client.store
        s = store.set_of_hand(self.hand_id)
        if s is None or s.thread_id != interaction.channel_id:
            await reply(interaction, "I don't have this hand any more.")
            return
        before = store.votes_shown(self.hand_id)
        store.show_votes(self.hand_id, self.show)
        await interaction.response.defer()
        if not await update_hand(interaction, s, self.hand_id):
            store.show_votes(self.hand_id, before)  # or the next vote would reveal everyone's
            await reply(interaction, "I can't change this hand. Try Who voted what instead.")


class _Updates:
    """The edits of one hand's message. Kept only while someone is waiting for one."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.asked = 0  # presses so far
        self.done = 0  # how many of those the message shows


async def update_hand(interaction: discord.Interaction, s: MulliganSet, hand_id: int) -> bool:
    """Bring the votes on a hand's message up to date. False if that failed.

    One edit shows everything saved by then, so when several people press at once, those it
    covers need no edit of their own. After a failed edit, the next in line tries.
    """
    if not interaction.message.embeds:
        return False  # someone removed it
    updates = _updates.setdefault(hand_id, _Updates())
    updates.asked += 1
    mine = updates.asked
    async with updates.lock:
        if updates.done >= mine:
            return True
        covers = updates.asked
        store = interaction.client.store
        shown = store.votes_shown(hand_id)
        embed = _with_votes(interaction.message.embeds[0], hand_id, store.ballots(s.id), shown)
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(embed=embed, view=vote_view(hand_id, shown)),
                _EDIT_TIMEOUT_S,
            )
        except (discord.HTTPException, aiohttp.ClientError, OSError, TimeoutError) as exc:
            log.warning("Could not update hand %d: %s", hand_id, repr(exc))
            return False
        updates.done = covers
        return True


def _with_votes(
    old: discord.Embed, hand_id: int, ballots: list[Ballot], shown: bool
) -> discord.Embed:
    votes = by_choice(ballots, voter_names(ballots))
    new = copy.deepcopy(old)  # Embed.copy() shares its fields
    new.clear_fields()
    new.remove_footer()
    if shown:
        _add_votes(new, hand_id, ballots)
    elif voters := votes[hand_id, True] + votes[hand_id, False]:
        # By name, so that the order says nothing about how anyone voted.
        new.set_footer(text=voted_line(sorted(voters, key=str.casefold)))
    return new


def _add_votes(embed: discord.Embed, hand_id: int, ballots: list[Ballot]) -> None:
    votes = by_choice(ballots, voter_names(ballots))
    for keep, label in CHOICES:
        voters = votes[hand_id, keep]
        embed.add_field(name=f"{label} ({len(voters)})", value=_names(voters, _FIELD_MAX))


def _names(voters: list[str], room: int) -> str:
    text = "\n".join(plain(name) for name in voters) or "Nobody"
    # Without a backslash whose character was cut off.
    return text if len(text) <= room else text[: room - 1].rstrip("\\") + "…"


def voted_line(names: list[str]) -> str:
    """`Voted (2): Ann, Bob`, for the bottom of a hand. Which way they voted isn't shown."""
    line = f"Voted ({len(names)}): " + ", ".join(names)
    return line if len(line) <= _FOOTER_MAX else line[: _FOOTER_MAX - 1] + "…"


def vote_view(hand_id: int, shown: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(VoteButton(hand_id, True))
    view.add_item(VoteButton(hand_id, False))
    if not shown:
        view.add_item(PeekButton(hand_id))
    view.add_item(ShowVotesButton(hand_id, not shown))
    return view
