"""How a hand looks: its title, its cards and who voted, above the buttons.

Each card's name folds open to the whole card, for whoever taps it. Discord does that without the
bot. It needs Discord's newer message format, which can't be mixed with embeds.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TypeVar

import discord

from bot.text import COLORS, cut_name
from engine.deal import Hand, Lands, in_order
from engine.decklist import card_key
from engine.titles import hand_title

log = logging.getLogger(__name__)
T = TypeVar("T")

NO_PICTURE = "I don't have a picture of this card."
_COLLAPSIBLE, _GALLERY, _TEXT = 24, 12, 10  # Discord's numbers for components
_MARKDOWN = re.compile(r"([\\*_~`|<>\[\]@:]|^[#+-])")


def inert(text: str) -> str:
    """Names that people chose, shown as they are. More than `plain`: in this format, mentions,
    times and links in them would work too."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


class HandView(discord.ui.LayoutView):
    def __init__(
        self,
        hand: Hand,
        opponent: str,
        lands: Lands,
        pictures: Mapping[str, str],
        votes: str,
        buttons: Sequence[discord.ui.Item],
        *,
        folds: bool,
    ) -> None:
        super().__init__(timeout=None)
        self.names = in_order(hand.cards, lands)
        self.pictures, self.folds = pictures, folds
        parts = [f"**{inert(hand_title(hand, opponent))}**", votes]
        if not folds:
            parts.insert(1, "\n".join(f"- {inert(name)}" for name in self.names))
        texts = [discord.ui.TextDisplay(part) for part in parts]
        self.add_item(discord.ui.Container(*texts, accent_color=COLORS[hand.size]))
        self.add_item(discord.ui.ActionRow(*buttons))

    def to_components(self) -> list[dict]:
        """What is sent. discord.py 2.7.1 doesn't know the part that folds, so it is added here,
        below the title. When it reads such a message, discord.py leaves that part out."""
        components = super().to_components()
        if self.folds:
            cards = {"type": _COLLAPSIBLE, "items": [self._fold(name) for name in self.names]}
            components[0]["components"].insert(1, cards)
        return components

    def _fold(self, name: str) -> dict:
        label = cut_name(name)  # shown as it is, without formatting
        if url := self.pictures.get(card_key(name)):
            picture = {"media": {"url": url}, "description": label}
            inside = {"type": _GALLERY, "items": [picture]}
        else:
            inside = {"type": _TEXT, "content": NO_PICTURE}
        return {"label": label, "components": [inside]}


async def show(view: Callable[[bool], HandView], send: Callable[[HandView], Awaitable[T]]) -> T:
    """Send or edit a hand. If Discord refuses the cards that fold, such as for a picture's link,
    show only their names."""
    try:
        return await send(view(True))
    except discord.HTTPException as exc:
        if exc.status != 400:
            raise
        log.warning("Discord refused a hand with cards that fold: %r", exc)
        return await send(view(False))
