"""Which cards are lands, from Scryfall, remembered so each card is asked about once."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable

import aiohttp

from engine.decklist import card_key, front_face
from storage.store import Store

log = logging.getLogger(__name__)
URL = "https://api.scryfall.com/cards/collection"
NAMED_URL = "https://api.scryfall.com/cards/named"
HEADERS = {"User-Agent": "mulligan-bot/0.2.0", "Accept": "application/json"}
PER_REQUEST = 75  # Scryfall's limit
MAX_SINGLE = 15  # names looked up one by one, at most, in one go
GAP_S = 0.5  # between requests
ASK_AGAIN_S = 24 * 3600  # for names Scryfall didn't know: new cards appear


class Cards:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._lock = asyncio.Lock()

    async def learn(self, names: Iterable[str]) -> bool:
        """Look up the cards that aren't known yet. False if Scryfall couldn't be reached."""
        by_key = {card_key(name): front_face(name) for name in names}
        async with self._lock:
            now = int(time.time())
            known = self.store.card_rows(by_key)
            ask = {
                key: name
                for key, name in by_key.items()
                if key not in known or _ask_again(known[key], now)
            }
            try:
                for i in range(0, len(ask), PER_REQUEST):
                    if i:
                        await asyncio.sleep(GAP_S)
                    part = dict(list(ask.items())[i : i + PER_REQUEST])
                    cards = match_up(part, await self._fetch(part.values()))
                    missing = [key for key, faces in cards.items() if faces is None]
                    for key in missing[:MAX_SINGLE]:
                        await asyncio.sleep(GAP_S)
                        cards[key] = other_name(key, await self._fetch_named(part[key]))
                    self.store.save_cards(cards, now)
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as exc:
                log.warning("Scryfall lookup failed: %r", exc)
                return False
        return True

    async def _fetch(self, names: Iterable[str]) -> dict:
        timeout = aiohttp.ClientTimeout(total=10)
        body = {"identifiers": [{"name": name} for name in names]}
        async with (
            aiohttp.ClientSession(headers=HEADERS, timeout=timeout) as session,
            session.post(URL, json=body) as response,
        ):
            response.raise_for_status()
            return await response.json()

    async def _fetch_named(self, name: str) -> dict | None:
        """The card closest to this name. Arena prints some cards under names of its own, which
        only this search knows."""
        timeout = aiohttp.ClientTimeout(total=10)
        async with (
            aiohttp.ClientSession(headers=HEADERS, timeout=timeout) as session,
            session.get(NAMED_URL, params={"fuzzy": name}) as response,
        ):
            if response.status == 404:
                return None
            response.raise_for_status()
            return await response.json()

    def lands(self, names: Iterable[str]) -> dict[str, bool]:
        """By `card_key`. Cards nothing is known about are missing."""
        found = self.store.lands(card_key(name) for name in names)
        return {key: land for key, land in found.items() if land is not None}

    def lands_to_deal(self, names: Iterable[str]) -> dict[str, bool]:
        """Like `lands`, but without spells that can be played as a land. A hand with one isn't
        sure to be a mulligan, so it is dealt like a hand with an unknown card."""
        rows = self.store.card_rows(card_key(name) for name in names)
        return {
            key: row["land"]
            for key, row in rows.items()
            if row["land"] is not None and not row["land_back"]
        }

    def unknown(self, names: Iterable[str]) -> list[str]:
        """The names that Scryfall was asked about and doesn't know."""
        names = list(names)
        found = self.store.lands(card_key(name) for name in names)
        return [name for name in names if found.get(card_key(name), True) is None]


def _ask_again(row: dict, now: int) -> bool:
    if row["land"] is None:
        return row["checked_at"] < now - ASK_AGAIN_S
    return row["land_back"] is None  # saved before the bot asked about backs


Faces = tuple[bool, bool]  # whether the card is a land, and whether its back can be played as one


def match_up(asked: dict[str, str], reply: dict) -> dict[str, Faces | None]:
    """Scryfall's reply by key. None: not found."""
    missing = {item.get("name") for item in reply["not_found"]}
    found = [key for key, name in asked.items() if name not in missing]
    cards: dict[str, Faces | None] = {key: None for key in asked if key not in found}
    # Cards come back in the order asked. That also covers a card found by another of its names.
    if len(found) == len(reply["data"]):
        pairs = zip(found, reply["data"], strict=True)
    else:
        pairs = ((card_key(card["name"]), card) for card in reply["data"])
    for key, card in pairs:
        if key in asked:
            cards[key] = faces(card)
    return cards


def other_name(key: str, card: dict | None) -> Faces | None:
    """The card's faces, if the card really has this name. A near miss is a typo, not a match."""
    if card is None:
        return None
    names = [
        face.get(field)
        for face in (card, *card.get("card_faces", ()))
        for field in ("name", "printed_name", "flavor_name")
    ]
    return faces(card) if key in {card_key(name) for name in names if name} else None


def faces(card: dict) -> Faces:
    """A back that the card only turns into, instead of being played as, doesn't count."""
    front, _, back = card["type_line"].partition(" // ")
    is_land = "Land" in front.split()
    return is_land, not is_land and card.get("layout") == "modal_dfc" and "Land" in back.split()
