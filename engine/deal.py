"""Dealing opening hands. Under the London mulligan every hand is seven cards, whatever its size:
the size is how many would be kept."""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from engine.decklist import HAND, CardLine, card_key, count

MAX_PER_BATCH = 30
MAX_PER_THREAD = 60
MAX_DRAWS = 200  # for one hand. Only a deck with almost no lands, or almost all, gets there


class Board(StrEnum):
    PRE = "pre"
    POST = "post"


class Turns(StrEnum):
    SPLIT = "split"
    PLAY = "play"
    DRAW = "draw"


@dataclass(frozen=True)
class HandCounts:
    """How many hands of each size. What isn't at 6 or 5 is at 7."""

    total: int
    six: int = 0
    five: int = 0

    def __post_init__(self) -> None:
        if min(self.total, self.six, self.five) < 0:
            raise ValueError("Hand counts can't be negative.")
        if self.six + self.five > self.total:
            raise ValueError(
                f"{self.six} at 6 and {self.five} at 5 is more than {self.total} in total."
            )

    @property
    def seven(self) -> int:
        return self.total - self.six - self.five

    def sizes(self) -> list[int]:
        return [7] * self.seven + [6] * self.six + [5] * self.five

    def describe(self) -> str:
        """`8 hands: 5 at 7, 2 at 6, 1 at 5`"""
        if not self.total:
            return "No hands"
        by_size = ((self.seven, 7), (self.six, 6), (self.five, 5))
        parts = ", ".join(f"{n} at {size}" for n, size in by_size if n)
        return f"{self.total} hand{'s' if self.total != 1 else ''}: {parts}"


@dataclass(frozen=True)
class Hand:
    board: Board
    number: int
    size: int
    on_play: bool
    cards: tuple[str, ...]


def check_limits(new: int, already: int = 0) -> str | None:
    """Why this many more hands can't be dealt, or None if they can."""
    if new < 1:
        return "Ask for at least one hand."
    if new > MAX_PER_BATCH:
        return f"{new} hands is too many at once. The most is {MAX_PER_BATCH}."
    if already + new > MAX_PER_THREAD:
        return f"This thread has {already} of {MAX_PER_THREAD} hands, so {new} more won't fit."
    return None


def deal(
    deck: Sequence[CardLine],
    counts: HandCounts,
    *,
    board: Board,
    seed: int,
    first: int = 1,
    turns: Turns = Turns.SPLIT,
    lands: Lands | None = None,
) -> list[Hand]:
    """Deal `counts.total` hands, each from its own full shuffle.

    Sizes come in random order. Play and draw are split evenly, with an odd hand out going
    either way, unless `turns` asks for one of them.
    Hands with no lands or all lands are dealt again: they are always mulligans, so there is
    nothing to discuss. That needs `lands`, and a deck that has both.
    The same deck, counts, board, seed and lands always give the same hands.
    """
    if count(deck) < HAND:
        raise ValueError(f"A deck needs at least {HAND} cards to deal a hand.")
    rng = random.Random(f"{seed}:{board.value}:{first}")
    cards = [card.name for card in deck for _ in range(card.quantity)]
    sizes = counts.sizes()
    rng.shuffle(sizes)
    half = counts.total // 2
    plays = [True] * half + [False] * half + [rng.random() < 0.5] * (counts.total % 2)
    rng.shuffle(plays)
    if turns is not Turns.SPLIT:
        plays = [turns is Turns.PLAY] * counts.total
    lands = lands or {}

    def draw() -> tuple[str, ...]:
        for _ in range(MAX_DRAWS):
            hand = tuple(rng.sample(cards, HAND))
            if land_count(hand, lands) not in (0, HAND):
                break
        return hand

    return [
        Hand(board, first + i, size, on_play, draw())
        for i, (size, on_play) in enumerate(zip(sizes, plays, strict=True))
    ]


# Whether each card is a land, by `card_key`. A card that couldn't be looked up is missing.
Lands = Mapping[str, bool]


def in_order(cards: Sequence[str], lands: Lands) -> list[str]:
    """Lands first, then the rest, each alphabetically."""
    return sorted(cards, key=lambda name: (not lands.get(card_key(name), False), card_key(name)))


def land_count(cards: Sequence[str], lands: Lands) -> int | None:
    """Lands in a hand, or None if any card in it is unknown."""
    known = [lands.get(card_key(name)) for name in cards]
    return None if None in known else sum(known)
