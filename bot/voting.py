"""The buttons under each hand, and the votes shown on it."""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

import aiohttp
import discord

from bot.hand import HandView, show
from bot.text import (
    bottom_line,
    by_choice,
    by_name,
    cards_line,
    cut_name,
    inert,
    voter_names,
)
from bot.ui import Form, Pressable, reply
from engine.deal import Hand, Lands, in_order
from engine.decklist import HAND
from engine.titles import short_title
from storage.store import Ballot, MulliganSet

if TYPE_CHECKING:
    from bot.client import MulliganBot

log = logging.getLogger(__name__)

_FOOTER_MAX = 2000  # of Discord's 2,048 characters
_FIELD_MAX = 1000  # of Discord's 1,024 characters
_VOTED_MAX = 2000  # of the 4,000 characters for all text on a hand
_POP_UP_MAX = 3900  # of the 4,000 characters a pop-up's text can have, with room for headings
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


def vote_id(hand_id: int, keep: bool) -> str:
    return f"mull:vote:{hand_id}:{'keep' if keep else 'mull'}"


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
                custom_id=vote_id(hand_id, keep),
            )
        )
        self.hand_id, self.keep = hand_id, keep

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["hand"]), match["vote"] == "keep")

    async def pressed(self, interaction: discord.Interaction) -> None:
        s = await _open_set(interaction, self.hand_id)
        if s is None:
            return
        store = interaction.client.store
        hand = store.hand(self.hand_id)
        if self.keep and hand.size < HAND:
            lands = interaction.client.cards.lands(hand.cards)
            earlier = store.ballot(self.hand_id, interaction.user.id)
            form = BottomForm(self.hand_id, hand, lands, earlier.bottom if earlier else ())
            await interaction.response.send_modal(form)
        else:
            await _vote(interaction, s, self.hand_id, self.keep)


async def _open_set(interaction: discord.Interaction, hand_id: int) -> MulliganSet | None:
    """The set of a hand that can be voted on now. Otherwise says why not."""
    s = interaction.client.store.set_of_hand(hand_id)
    # The thread check stops buttons from an older database voting on another set's hand.
    if s is None or s.thread_id != interaction.channel_id:
        await reply(interaction, "I don't have this hand any more.")
    elif not is_open(s, int(time.time())):
        await reply(interaction, "Voting has ended.")
    else:
        return s
    return None


async def _vote(
    interaction: discord.Interaction,
    s: MulliganSet,
    hand_id: int,
    keep: bool,
    bottom: Sequence[str] = (),
) -> None:
    store, user = interaction.client.store, interaction.user
    before = store.vote(hand_id, user.id, user.display_name, keep, int(time.time()), bottom)
    choice = "Keep" if keep else "Mulligan"
    await interaction.response.defer()  # nothing visible, and then there is time to edit
    if not await update_hand(interaction, s, hand_id):
        await reply(
            interaction,
            f"Saved your vote: **{choice}**. I couldn't show it on the hand, but Who voted "
            "what has it.",
        )
    elif before is None:
        return
    elif (before.keep, before.bottom) == (keep, tuple(sorted(bottom))):
        await reply(interaction, f"Your vote is already **{choice}**.")
    elif store.votes_shown(hand_id):
        return  # the hand itself shows the change
    elif before.keep != keep:
        await reply(interaction, f"Changed your vote to **{choice}**.")
    else:
        await reply(interaction, "Changed what you bottom.")


class BottomForm(Form):
    """Asks which cards go on the bottom. The vote only counts once this is submitted."""

    def __init__(self, hand_id: int, hand: Hand, lands: Lands, earlier: Sequence[str]) -> None:
        super().__init__(title=f"Keep {short_title(hand)}")
        self.hand_id, self.cards = hand_id, in_order(hand.cards, lands)
        self.wanted = HAND - hand.size
        kind = discord.RadioGroupOption if self.wanted == 1 else discord.CheckboxGroupOption
        options, left = [], list(earlier)
        for i, name in enumerate(self.cards):  # by place, since copies have the same name
            if chosen := name in left:
                left.remove(name)
            options.append(kind(label=cut_name(name), value=str(i), default=chosen))
        if self.wanted == 1:
            self.choice = discord.ui.RadioGroup(options=options)
        else:
            self.choice = discord.ui.CheckboxGroup(
                options=options, min_values=self.wanted, max_values=self.wanted
            )
        cards = "1 card" if self.wanted == 1 else f"{self.wanted} cards"
        self.add_item(discord.ui.Label(text=f"Put {cards} on the bottom", component=self.choice))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        # Voting may have ended while this was open.
        s = await _open_set(interaction, self.hand_id)
        if s is None:
            return
        chosen = [self.choice.value] if self.wanted == 1 else self.choice.values
        if None in chosen or len(chosen) != self.wanted:
            await reply(
                interaction, f"Your vote wasn't saved. Choose exactly {self.wanted} to bottom."
            )
            return
        await _vote(interaction, s, self.hand_id, True, [self.cards[int(i)] for i in chosen])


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
        hand = store.hand(self.hand_id)
        lands = interaction.client.cards.lands(hand.cards)
        votes = _votes_on(self.hand_id, store.ballots(s.id), lands)
        title = f"**{short_title(hand)}** · {hand.size} cards"
        parts = [PEEK_NOTE, f"{title}\n{cards_line(hand.cards, lands)}"]
        room = (_POP_UP_MAX - sum(map(len, parts))) // len(CHOICES)
        for keep, label in CHOICES:
            voters = votes[keep]
            parts.append(f"**{label} ({len(voters)})**\n{_fit(voters, room)}")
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
    message = interaction.message
    if message is None or not (message.flags.components_v2 or message.embeds):
        return False  # someone removed it
    updates = _updates.setdefault(hand_id, _Updates())
    updates.asked += 1
    mine = updates.asked
    async with updates.lock:
        if updates.done >= mine:
            return True
        covers = updates.asked
        bot, edit = interaction.client, interaction.edit_original_response
        hand = bot.store.hand(hand_id)
        if hand is None:
            return False  # the set was just deleted
        if message.flags.components_v2:
            change = show(partial(draw_hand, bot, s, hand_id, hand), lambda v: edit(view=v))
        else:  # posted before cards folded open. It keeps its look
            embed = _with_votes(message.embeds[0], bot, s, hand_id)
            change = edit(embed=embed, view=vote_view(hand_id, bot.store.votes_shown(hand_id)))
        try:
            await asyncio.wait_for(change, _EDIT_TIMEOUT_S)
        except (discord.HTTPException, aiohttp.ClientError, OSError, TimeoutError) as exc:
            log.warning("Could not update hand %d: %s", hand_id, repr(exc))
            return False
        updates.done = covers
        return True


def draw_hand(bot: MulliganBot, s: MulliganSet, hand_id: int, hand: Hand, folds: bool) -> HandView:
    """A hand's message as it should be now."""
    ballots, shown = bot.store.ballots(s.id), bot.store.votes_shown(hand_id)
    lands = bot.cards.lands(hand.cards)
    if shown:
        voters_by_choice = _votes_on(hand_id, ballots, lands)
        votes = "\n".join(
            f"**{label} ({len(voters)})**\n{_fit(voters, _FIELD_MAX)}"
            for keep, label in CHOICES
            for voters in [voters_by_choice[keep]]
        )
    else:
        names = [inert(name) for name in _voters(hand_id, ballots)]
        # Also without votes: the line would move what people are reading when it appears.
        votes = f"-# Voted ({len(names)})"
        if names:
            votes += ": " + _fit(names, _VOTED_MAX, ", ")
    pictures = bot.cards.pictures(hand.cards)
    buttons = vote_buttons(hand_id, shown)
    return HandView(hand, s.opponent, lands, pictures, votes, buttons, folds=folds)


def _voters(hand_id: int, ballots: list[Ballot]) -> list[str]:
    """Who voted on a hand. By name, so that the order says nothing about how anyone voted."""
    votes = by_choice(ballots, voter_names(ballots))
    return sorted(votes[hand_id, True] + votes[hand_id, False], key=str.casefold)


def _with_votes(
    old: discord.Embed, bot: MulliganBot, s: MulliganSet, hand_id: int
) -> discord.Embed:
    """The same for a hand in the older format, which is an embed."""
    ballots = bot.store.ballots(s.id)
    new = copy.deepcopy(old)  # Embed.copy() shares its fields
    new.clear_fields()
    new.remove_footer()
    if bot.store.votes_shown(hand_id):
        lands = bot.cards.lands(bot.store.hand(hand_id).cards)
        voters_by_choice = _votes_on(hand_id, ballots, lands)
        # Side by side, unless the lines are long.
        narrow = not any(b.bottom for b in ballots if b.hand_id == hand_id)
        for keep, label in CHOICES:
            voters = voters_by_choice[keep]
            name = f"{label} ({len(voters)})"
            new.add_field(name=name, value=_fit(voters, _FIELD_MAX), inline=narrow)
    elif voters := _voters(hand_id, ballots):
        new.set_footer(text=voted_line(voters))
    return new


def _votes_on(hand_id: int, ballots: list[Ballot], lands: Lands) -> dict[bool, list[str]]:
    """By whether they kept: everyone's name, with what they bottom on the line below."""
    names = voter_names(ballots)
    found = {True: [], False: []}
    for b in by_name(ballots, names):
        if b.hand_id == hand_id:
            bottomed = f"\n{bottom_line(b.bottom, lands)}" if b.bottom else ""
            found[b.keep].append(inert(names[b.user_id]) + bottomed)
    return found


def _fit(voters: list[str], room: int, between: str = "\n") -> str:
    """As many voters as fit, and how many more there are."""
    text = between.join(voters) or "Nobody"
    shown = len(voters)
    while len(text) > room:
        shown -= 1
        text = between.join([*voters[:shown], f"…and {len(voters) - shown} more"])
    return text


def voted_line(names: list[str]) -> str:
    """`Voted (2): Ann, Bob`, for the bottom of a hand. Which way they voted isn't shown."""
    line = f"Voted ({len(names)}): " + ", ".join(names)
    return line if len(line) <= _FOOTER_MAX else line[: _FOOTER_MAX - 1] + "…"


def vote_buttons(hand_id: int, shown: bool = False) -> list[discord.ui.Item]:
    peek = [] if shown else [PeekButton(hand_id)]
    votes = [VoteButton(hand_id, True), VoteButton(hand_id, False)]
    return [*votes, *peek, ShowVotesButton(hand_id, not shown)]


def vote_view(hand_id: int, shown: bool = False) -> discord.ui.View:
    """For a hand in the older format."""
    view = discord.ui.View(timeout=None)
    for button in vote_buttons(hand_id, shown):
        view.add_item(button)
    return view
