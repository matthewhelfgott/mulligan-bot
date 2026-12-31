"""What the bot posts in a thread."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable

import discord

from engine.deal import Board, Hand, HandCounts, Lands, in_order
from engine.decklist import CardLine, Decklist, card_lines, count
from engine.setup import Check
from engine.titles import hand_title
from storage.store import Ballot, MulliganSet

COLORS = {7: 0x78B159, 6: 0xFDCB58, 5: 0xDD2E44}
EMBED_TEXT_MAX = 4096
CARD_NAME_MAX = 100  # Discord's limit for a line to choose in a form. Real names are shorter
BOARDS = {Board.PRE: "Preboard", Board.POST: "Postboard"}


def plain(text: str) -> str:
    """User text without formatting. Mentions never work: the bot allows none."""
    return discord.utils.escape_markdown(" ".join(text.split()))


def block(text: str, room: int = EMBED_TEXT_MAX) -> str:
    """User text in a code block it can't break out of."""
    text = text.replace("```", "'''")
    room -= len("```\n\n```")
    if len(text) > room:
        text = text[: room - 1] + "…"
    return f"```\n{text}\n```"


def short_list(deck: Decklist, room: int) -> str:
    """The decklist in two paragraphs, for a form. Says how many cards don't fit."""
    parts = []
    for title, cards in (("Main deck", deck.main), ("Sideboard", deck.sideboard)):
        if not cards:
            continue
        text, left = f"**{title} ({count(cards)}):** ", count(cards)
        for i, card in enumerate(cards):
            # A non-breaking space keeps the number on the same line as its card.
            piece = f"{' · ' if i else ''}{card.quantity}\u00a0{plain(card.name)}"
            if len(text) + len(piece) > room // 2 - 40:  # leaves room for the line below
                text = f"{text.rstrip()} …and {left} more, not shown"
                break
            text += piece
            left -= card.quantity
        parts.append(text)
    return "\n\n".join(parts)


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


def hand_embed(hand: Hand, opponent: str, lands: Lands) -> discord.Embed:
    cards = "\n".join(f"- {plain(name)}" for name in in_order(hand.cards, lands))
    return discord.Embed(
        title=plain(hand_title(hand, opponent)), description=cards, color=COLORS[hand.size]
    )


def cut_name(name: str) -> str:
    return name if len(name) <= CARD_NAME_MAX else name[: CARD_NAME_MAX - 1].rstrip() + "…"


def cards_line(cards: Iterable[str], lands: Lands) -> str:
    """`Gleaming Bastion ×2 · Practiced Offense`. Not with commas: some names have those."""
    copies = Counter(in_order(list(cards), lands))
    return " · ".join(
        plain(cut_name(name)) + (f" ×{n}" if n > 1 else "") for name, n in copies.items()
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
