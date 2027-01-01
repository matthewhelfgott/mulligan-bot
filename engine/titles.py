"""Names for threads and hands, within Discord's limits."""

from __future__ import annotations

from collections.abc import Container
from datetime import date
from itertools import count

from engine.deal import Hand

THREAD_NAME_MAX = 100
NAME_MAX = 60  # a deck name, so that a hand's title stays well under Discord's 256 for an embed
MARKS = {7: "🟩", 6: "🟨", 5: "🟥"}


def thread_name(deck: str, opponent: str, day: date, used: Container[str] = ()) -> str:
    """`UW Momo v GW Offense - 2026-12-29`, with ` (2)` or higher after it if that name is used.
    Long deck names are cut, never the ending."""
    for number in count(1):
        ending = f" - {day.isoformat()}" + (f" ({number})" if number > 1 else "")
        name = matchup(deck, opponent, THREAD_NAME_MAX - len(ending)) + ending
        if name not in used:
            return name


def matchup(deck: str, opponent: str, room: int) -> str:
    """`UW Momo v GW Offense`, with long names cut to fit in `room` characters."""
    room -= len(" v ")
    deck, opponent = " ".join(deck.split()), " ".join(opponent.split())
    # A short name leaves its unused room to the other one.
    half = room // 2
    deck_room = max(half, room - len(opponent))
    deck = _cut(deck, deck_room)
    return f"{deck} v {_cut(opponent, room - len(deck))}"


def hand_title(hand: Hand, opponent: str) -> str:
    """`🟨 6-CARD · (Pre) Hand 04: vs. GW Offense · on the play`"""
    opponent = _cut(" ".join(opponent.split()), NAME_MAX)
    turn = "play" if hand.on_play else "draw"
    return (
        f"{MARKS[hand.size]} {hand.size}-CARD · ({hand.board.value.title()}) "
        f"Hand {hand.number:02d}: vs. {opponent} · on the {turn}"
    )


def short_title(hand: Hand) -> str:
    """`(Pre) Hand 04`"""
    return f"({hand.board.value.title()}) Hand {hand.number:02d}"


def _cut(text: str, room: int) -> str:
    return text if len(text) <= room else text[: room - 1].rstrip() + "…"
