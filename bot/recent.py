"""Decks that were used on the server lately, to pick from in `/mulligan new`.

They are read from the sets that are still saved. Nothing else is kept for it, so a deck is no
longer offered once its set is deleted.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import discord

from bot.permissions import missing
from bot.text import cut
from engine.decklist import MAX_LENGTH, Decklist, card_key, read_decklist
from storage.store import UsedSet

if TYPE_CHECKING:
    from bot.client import MulliganBot

RECENT_DAYS = 30  # since the deck's last hands. Sets are only kept for 45 days after voting ends
MAX_DECKS = 25  # Discord's limit for a menu
_OPTION_MAX = 100  # Discord's limit for each line of an option


@dataclass(frozen=True)
class RecentDeck:
    set_id: int
    name: str
    opponent: str
    starter: str | None  # known only if they voted in that set
    used_at: int
    text: str  # only the cards, tidied

    def option(self) -> discord.SelectOption:
        day = datetime.fromtimestamp(self.used_at)
        rest = [" ".join(self.starter.split())] if self.starter else []
        end = " · ".join(["", *rest, f"{day:%b} {day.day}"])
        about = cut(f"v {self.opponent}", _OPTION_MAX - len(end)) + end
        return discord.SelectOption(
            label=cut(self.name, _OPTION_MAX), value=str(self.set_id), description=about
        )


def recent_decks(
    bot: MulliganBot, member: discord.Member, now: int, name: str = ""
) -> list[RecentDeck]:
    """What this person can be offered: decks called `name` first, then the ones used last."""
    wanted = _plain_name(name)
    found: dict[object, RecentDeck] = {}
    texts = set()  # reading a list is slow on a small machine, and decks are often used again
    for used in bot.store.used_sets(member.guild.id, _since(now)):
        # Before leaving out doubles: a deck that can't be seen must not hide one that can.
        if not _may_see(member, used) or used.set.deck_text in texts:
            continue
        if len(found) >= MAX_DECKS and _plain_name(used.set.deck_name) != wanted:
            continue  # it would be cut off anyway
        texts.add(used.set.deck_text)
        deck = read_decklist(used.set.deck_text)
        if offered := _offer(used, deck):
            found.setdefault(_cards(deck), offered)
    decks = sorted(found.values(), key=lambda d: _plain_name(d.name) != wanted)
    return decks[:MAX_DECKS]


def find_deck(bot: MulliganBot, member: discord.Member, now: int, set_id: int) -> RecentDeck | None:
    """A deck that was picked, if it is still there and this person can still see it."""
    used = next(iter(bot.store.used_sets(member.guild.id, _since(now), set_id)), None)
    if used is None or not _may_see(member, used):
        return None
    return _offer(used, read_decklist(used.set.deck_text))


def _since(now: int) -> int:
    return now - RECENT_DAYS * 24 * 3600


def _may_see(member: discord.Member, used: UsedSet) -> bool:
    """Whether this person can see the channel or forum the set is in. Its thread is public there:
    the bot makes no private ones."""
    channel = member.guild.get_channel(used.set.channel_id)
    return channel is not None and not missing(channel.permissions_for(member), ("view_channel",))


def _offer(used: UsedSet, deck: Decklist) -> RecentDeck | None:
    # Not as it was pasted: that can have notes, which were never posted.
    text = dataclasses.replace(deck, name=None).text()
    if not deck.can_deal or len(text) > MAX_LENGTH:
        return None
    s = used.set
    return RecentDeck(s.id, s.deck_name, s.opponent, used.starter, used.used_at, text)


def _cards(deck: Decklist) -> object:
    """The same for two lists of the same cards, in any order."""
    parts = (deck.main, deck.sideboard, deck.commander, deck.companion)
    return tuple(frozenset((card_key(c.name), c.quantity) for c in part) for part in parts)


def _plain_name(name: str) -> str:
    return " ".join(name.split()).casefold()
