"""Checking a set before anything is posted."""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.deal import HandCounts, check_limits
from engine.decklist import Decklist, read_decklist
from engine.sideboard import Postboard, read_postboard

DEFAULT_HANDS = 8
MAX_VOTE_HOURS = 7 * 24
# A link and nothing else, also as `archidekt.com/decks/1` or `<https://...>`.
_LINK = re.compile(r"^\s*<?(?:https?://|www\.|(?:[\w-]+\.)+[a-z]{2,}/)\S+\s*$", re.IGNORECASE)
_TIME = re.compile(r"^(\d+)\s*(d|days?|h|hrs?|hours?)?$", re.IGNORECASE)
LINK_HELP = (
    "That's a link, and I can only read pasted lists. Open it, use the site's Export or Copy to "
    "clipboard, and paste the text."
)


@dataclass(frozen=True)
class Check:
    deck: Decklist
    postboard: Postboard | None  # None: no sideboarding given, or no deck to check it with
    problems: list[str]  # each of these stops the set
    warnings: list[str]


def check_setup(deck_text: str, board_text: str, pre: HandCounts, post: HandCounts) -> Check:
    deck = read_decklist(deck_text)
    problems, warnings = [], []
    if _LINK.match(deck_text):
        problems.append(LINK_HELP)
    elif not deck.can_deal:
        problems.append(f"The main deck has {deck.main_count} cards. A hand needs at least 7.")
        warnings += deck.warnings()[1:] if deck.main_count == 0 else deck.warnings()
    else:
        warnings += deck.warnings()
    problems += deck.over_limits()

    postboard = None
    if board_text.strip() and not deck.can_deal:
        pass  # every card in it would be a problem, and hide the real one
    elif board_text.strip():
        if _LINK.match(board_text):
            postboard = Postboard(problems=[LINK_HELP])
        else:
            postboard = read_postboard(deck, board_text)
        problems += [f"Sideboarding: {p}" for p in postboard.problems]
        warnings += [f"Postboard: {w}" for w in postboard.warnings]
    elif post.total:
        problems.append("Postboard hands need sideboarding: ins and outs, or a postboard list.")

    if problem := check_limits(pre.total + post.total):
        if pre.total and post.total:
            problem = problem.removesuffix(".") + ", preboard and postboard together."
        problems.append(problem)
    return Check(deck, postboard, problems, warnings)


def read_hours(text: str) -> int:
    """`3`, `3 days` or `12h`, as hours."""
    match = _TIME.match(text.strip())
    if not match:
        raise ValueError("Write the voting time as days or hours, such as `3 days` or `12 hours`.")
    hours = int(match[1]) * (1 if (match[2] or "d").lower().startswith("h") else 24)
    if not 1 <= hours <= MAX_VOTE_HOURS:
        raise ValueError("Voting can last from 1 hour to 7 days.")
    return hours


def describe_hours(hours: int) -> str:
    n, unit = (hours // 24, "day") if hours % 24 == 0 else (hours, "hour")
    return f"{n} {unit}{'s' if n != 1 else ''}"


def _read_count(text: str) -> int | None:
    """An empty box is 0. None if it can't be a number of hands."""
    try:
        number = int(text.strip() or 0)
    except ValueError:
        return None
    return number if number >= 0 else None


def read_counts(seven: str, six: str, five: str) -> HandCounts:
    numbers = [_read_count(text) for text in (seven, six, five)]
    if None in numbers:
        raise ValueError("Hand counts have to be whole numbers, and can't be negative.")
    return HandCounts(sum(numbers), *numbers[1:])


def read_counts_or_usual(seven: str, six: str, five: str) -> tuple[HandCounts, list[str]]:
    """Counts that can always be dealt, and what had to be replaced by the usual number."""
    numbers, problems = [], []
    for text, size, usual in ((seven, 7, DEFAULT_HANDS), (six, 6, 0), (five, 5, 0)):
        number = _read_count(text)
        if number is None:
            number = usual
            problems.append(
                f"“{text.strip()}” can't be a number of hands, so I put {usual} at {size} cards."
            )
        numbers.append(number)
    counts = HandCounts(sum(numbers), *numbers[1:])
    if problem := check_limits(counts.total):
        counts = HandCounts(DEFAULT_HANDS)
        problems.append(f"{problem} I put back {DEFAULT_HANDS} hands at 7 cards.")
    return counts, problems
