"""What the bot posts in a thread."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from itertools import zip_longest

import discord

from engine.deal import Board, HandCounts, Lands, in_order
from engine.decklist import CardLine, Decklist, card_key, card_lines, count
from engine.setup import Check
from storage.store import Ballot, MulliganSet

_MARKDOWN = re.compile(r"([\\*_~`|<>\[\]@:.]|^[#+-])")  # the dot: "7. Bob" is a list
COLORS = {7: 0x78B159, 6: 0xFDCB58, 5: 0xDD2E44}
EMBED_TEXT_MAX = 4096
CARD_NAME_MAX = 100  # Discord's limit for a line to choose in a form. Real names are shorter
# Characters in a code block line of a form. An iPhone 402 points wide fits 40, one of 375 about 37.
FORM_LINE = 36
BOARDS = {Board.PRE: "Preboard", Board.POST: "Postboard"}


def inert(text: str) -> str:
    """Names that people chose, shown as they are. `plain` leaves mentions, times and
    links, which work in most places."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def plain(text: str) -> str:
    """User text without formatting. Links and mentions can still show, but nobody is pinged."""
    return discord.utils.escape_markdown(" ".join(text.split()))


def block(text: str, room: int = EMBED_TEXT_MAX) -> str:
    """User text in a code block it can't break out of."""
    text = text.replace("```", "'''")
    room -= len("```\n\n```")
    if len(text) > room:
        text = text[: room - 1] + "…"
    return f"```\n{text}\n```"


def form_list(deck: Decklist, lands: Lands, room: int) -> str:
    """The decklist in two columns, for a form. Says how many cards don't fit."""
    side = _columns("Sideboard", deck.sideboard, {}, room // 2)
    main = _columns("Main deck", deck.main, lands, room - len(side) - 1)
    return "\n".join(part for part in (main, side) if part)


def _columns(title: str, cards: Sequence[CardLine], lands: Lands, room: int) -> str:
    """Spells and lands next to each other, each alphabetically. With only one of those, or if no
    lands are known, the cards go on in the second column. Forms have no real columns, so spaces in
    a code block line them up."""
    if not cards:
        return ""
    total = count(cards)
    rows = (room - 70) // (FORM_LINE + 1)  # 70: the title, the code block and the line below it
    cards = sorted(cards, key=lambda c: card_key(c.name))
    sides: list[list[CardLine]] = [[], []]
    for card in cards:
        sides[lands.get(card_key(card.name), False)].append(card)
    heads: list[str] = []
    if all(sides):
        heads = [f"Spells ({count(sides[0])})", f"Lands ({count(sides[1])})"]
        sides = [side[: rows - 1] for side in sides]
    else:
        cards = cards[: rows * 2]
        half = (len(cards) + 1) // 2
        sides = [cards[:half], cards[half:]]
    width = (FORM_LINE - 2) // 2
    left, right = ([_cut(f"{c.quantity} {c.name}", width) for c in side] for side in sides)
    if heads:
        left, right = [heads[0], *left], [heads[1], *right]
    lines = [f"{a:<{width}}  {b}".rstrip() for a, b in zip_longest(left, right, fillvalue="")]
    text = f"**{title} ({total})**\n" + block("\n".join(lines))
    if hidden := total - sum(map(count, sides)):
        text += f"\n…and {hidden} more, not shown"
    return text


def _cut(text: str, room: int) -> str:
    return text if len(text) <= room else text[: room - 1].rstrip() + "…"


def intro_embed(s: MulliganSet, counts: dict[Board, HandCounts]) -> discord.Embed:
    parts = [f"**{BOARDS[board]}:** {n.describe()}" for board, n in counts.items()]
    if s.closed_at:
        when = f"Voting ended <t:{s.closed_at}:F>."
    else:
        when = f"Voting ends <t:{s.ends_at}:F> (<t:{s.ends_at}:R>)."
    return discord.Embed(
        title=f"{plain(s.deck_name)} v {plain(s.opponent)}",
        description=(
            f"Started by <@{s.owner_id}>. {when}\n\n"
            + "\n".join(parts)
            + "\n\nPress **Keep** or **Mulligan** on each hand. You can change your vote until "
            "voting ends. **Peek** shows you who chose what, and **Show everyone** puts it on the "
            "hand to talk it over. If you post your reasoning before that, please hide it: "
            "`||like this||`.\n\n🟩 7 cards · 🟨 6 cards · 🟥 5 cards"
        ),
    )


def pre_list_embed(check: Check) -> discord.Embed:
    deck = check.deck
    text = card_lines(deck.main)
    if deck.sideboard:
        text += f"\n\nSideboard\n{card_lines(deck.sideboard)}"
    return discord.Embed(title=f"Preboard list ({deck.main_count})", description=block(text))


def post_list_embed(check: Check) -> discord.Embed:
    post = check.postboard
    changes = swap_lines(post.outs, post.ins)
    total = sum(c.quantity for c in post.main)
    text = f"{changes}\n\n{card_lines(post.main)}" if changes else card_lines(post.main)
    return discord.Embed(title=f"Postboard list ({total})", description=block(text))


def swap_lines(outs: Iterable[CardLine], ins: Iterable[CardLine]) -> str:
    return "\n".join(
        [f"-{c.quantity} {c.name}" for c in outs] + [f"+{c.quantity} {c.name}" for c in ins]
    )


def cut_name(name: str) -> str:
    return _cut(name, CARD_NAME_MAX)


def cards_line(cards: Iterable[str], lands: Lands) -> str:
    """`Gleaming Bastion ×2 · Practiced Offense`. Not with commas: some names have those."""
    copies = Counter(in_order(list(cards), lands))
    return " · ".join(
        inert(cut_name(name)) + (f" ×{n}" if n > 1 else "") for name, n in copies.items()
    )


def bottom_line(cards: Iterable[str], lands: Lands) -> str:
    return f"⬇️ {cards_line(cards, lands)}"


def voter_names(ballots: Iterable[Ballot]) -> dict[int, str]:
    """Everyone's latest name by user ID, with part of the ID if two people share a name."""
    latest = {b.user_id: b.name for b in sorted(ballots, key=lambda b: b.voted_at)}
    shared = Counter(latest.values())
    return {
        user: " ".join(name.split()) + (f" #{user % 10_000:04d}" if shared[name] > 1 else "")
        for user, name in latest.items()
    }


def by_name(ballots: Iterable[Ballot], names: dict[int, str]) -> list[Ballot]:
    return sorted(ballots, key=lambda b: (names[b.user_id].casefold(), b.user_id))


def by_choice(
    ballots: Iterable[Ballot], names: dict[int, str]
) -> dict[tuple[int, bool], list[str]]:
    """Names in alphabetical order, by hand and by whether they kept."""
    found: dict[tuple[int, bool], list[str]] = defaultdict(list)
    for b in by_name(ballots, names):
        found[b.hand_id, b.keep].append(names[b.user_id])
    return found
