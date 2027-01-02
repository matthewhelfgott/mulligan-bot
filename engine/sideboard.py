"""Going from the preboard deck to the postboard one: ins and outs, or a full postboard list."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from engine.decklist import (
    DECK_MIN,
    HAND,
    MAIN_LIMIT,
    SIDEBOARD_MAX,
    CardLine,
    Decklist,
    card_key,
    clean_line,
    count,
    heading_of,
    is_group_heading,
    is_section_heading,
    merge,
    read_decklist,
    tidy_name,
)
from engine.names import close_to, exact, find

# `-1 Card`, `- 1x Card`, `-Card`, with any of the dashes that phones and sites produce.
_SIGNED = re.compile(
    r"^(?P<sign>[-+\u2010-\u2015\u2212\uff0b])\s*(?:(?P<q>\d+)\s*[xX]?\s+)?(?P<name>\S.*)$"
)
_DASHED = re.compile(r"^[-\u2010-\u2015\u2212]\s*\w(?:.*\w)?$")  # one dash, only in front
_PLAIN = re.compile(r"^(?:(?P<q>\d+)\s*[xX]?\s+)?(?P<name>\S.*)$")
_IN = frozenset({"in", "ins", "cards in", "bring in", "board in", "side in"})
_OUT = frozenset({"out", "outs", "cards out", "take out", "board out", "side out"})
_ONE_LINE = re.compile(r"^(?P<heading>[^:\d]+):\s*(?P<cards>\S.*)$")  # Out: 1 Card, 2 Card
_BULLET = re.compile(r"^[•*]\s+")
_RULE = re.compile(r"^[-=_*~\u2013\u2014\s]+$")  # a line of dashes
_COMMA = re.compile(r",\s*(?=[-+\u2212]\s*\d)|,\s+(?=\d+\s*[xX]?\s)")
_LIST_SIZE = 40  # this many "- 4 Card" lines are a bulleted decklist, not cards to take out

_UNCHECKED = "The decklist has no sideboard, so the cards in were not checked."


@dataclass
class Postboard:
    main: list[CardLine] = field(default_factory=list)
    ins: list[CardLine] = field(default_factory=list)
    outs: list[CardLine] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # each of these stops the set
    # What the rules don't allow. These stop a new set, but not one that was posted before.
    size_problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    filled_in: list[tuple[str, str]] = field(default_factory=list)  # short names, full names

    @property
    def ok(self) -> bool:
        """Whether `main` is what was meant. Its size may still be wrong."""
        return not self.problems


def read_postboard(deck: Decklist, text: str) -> Postboard:
    """Read either form. Text with no signs and no In or Out headings is a full list."""
    post = _read(deck, text)
    if post.ok:
        _check_sizes(deck, post)
    return post


def _check_sizes(deck: Decklist, post: Postboard) -> None:
    """The rules for after sideboarding. They don't say that as many cards go in as out."""
    came, went = count(post.ins), count(post.outs)
    size, swaps = deck.size + came - went, f"{came} in, {went} out."
    after = f"{size} card{'s' if size != 1 else ''} after sideboarding: {swaps}"
    if count(post.main) > MAIN_LIMIT and came > went:
        post.problems.append(f"{after} The limit is {MAIN_LIMIT}.")
    elif count(post.main) < HAND:
        post.problems.append(f"{after} A hand needs at least {HAND}.")
    elif post.size_problems:
        pass  # the list's sideboard is too large, so these numbers are likely wrong too
    elif size < DECK_MIN <= deck.size:
        post.size_problems.append(f"{after} The main deck needs at least {DECK_MIN}.")
    elif came != went and (size > DECK_MIN or deck.size < DECK_MIN):
        # As many in as out changes nothing, and the deck's own size was already pointed out.
        post.warnings.insert(0, after)
    side = deck.sideboard_count + went - came
    # Not as well as another size: that is usually the same mistake.
    if not post.size_problems and 0 < deck.sideboard_count <= SIDEBOARD_MAX < side:
        post.size_problems.append(
            f"The sideboard has {side} cards after sideboarding: {swaps} The limit is "
            f"{SIDEBOARD_MAX}."
        )


def _read(deck: Decklist, text: str) -> Postboard:
    swaps = _read_swaps(text)
    if swaps is not None:
        return _apply(deck, *swaps)
    full = read_decklist(text)
    post = Postboard(warnings=full.warnings(sizes=False))
    # If the decklist's own sideboard is too large, that was already said, or the set is an old one.
    if deck.sideboard_count <= SIDEBOARD_MAX and (problem := full.sideboard_problem()):
        post.size_problems.append(problem)
    if full.too_big:
        post.main = full.main
        post.problems += full.over_limits("postboard list", "postboard list")
        return post
    sideboard_only = not full.can_deal and full.sideboard
    if sideboard_only or (full.can_deal and full.main_count * 2 < deck.main_count):
        size = full.main_count + (full.sideboard_count if sideboard_only else 0)
        post.main = full.main
        post.size_problems.clear()  # all of it is in the wrong box
        if size * 2 < deck.main_count:
            reason = f"That is only {size} card{'s' if size != 1 else ''}, and the main deck has "
            reason += f"{deck.main_count}."
        else:
            reason = "These cards are under a Sideboard heading."
        post.problems.append(
            f"{reason} Type the cards that go out and in (-1 Card, +1 Card), or the full "
            "postboard list. A sideboard goes in the decklist, not here."
        )
        return post
    if not full.can_deal:
        post.main = full.main
        post.problems.append(
            "That is neither ins and outs (-1 Card, +1 Card) nor a full postboard list."
        )
        return post
    known = merge(deck.main + deck.sideboard)
    if deck.sideboard:
        post.main = _resolve(full.main, known, "main deck or sideboard", post)
    else:
        post.main = _resolve(full.main, known, None, post)
    post.outs, post.ins = _missing(deck.main, post.main), _missing(post.main, deck.main)
    if post.problems:
        return post
    if not post.ins and not post.outs:
        post.warnings.append("The postboard list is the same as the main deck.")
    elif deck.sideboard:
        for card in _missing(post.main, known):
            post.problems.append(
                f"The postboard list has {card.quantity} more {card.name} than the main deck and "
                "sideboard together."
            )
    elif post.ins:
        post.warnings.append(_UNCHECKED)
    return post


def _read_swaps(text: str) -> tuple[list[CardLine], list[CardLine], list[str]] | None:
    """Cards in, cards out, and lines not understood. None if the text isn't ins and outs."""
    ins: list[CardLine] = []
    outs: list[CardLine] = []
    skipped: list[str] = []
    into: list[CardLine] | None = None  # the list that an In or Out heading opened
    pieces: list[str] = []
    lines = [_BULLET.sub("", clean_line(raw)) for raw in text.splitlines()]
    # Next to a "+" line, "-1 Spell" is a short card name, not a heading like "- Spells (9) -".
    has_plus = any(line.startswith(("+", "\uff0b")) for line in lines)
    for line in lines:
        if not line or _RULE.match(line):
            continue
        if is_group_heading(line) and not (has_plus and _DASHED.match(line)):
            continue
        one = _ONE_LINE.match(line)
        if one and not _RULE.match(one["cards"]) and heading_of(one["heading"]) in _IN | _OUT:
            pieces.append(one["heading"])
            line = one["cards"]
        pieces += _COMMA.split(line)

    signs = headings = False
    for line in pieces:
        heading = heading_of(line)
        if heading in _IN or heading in _OUT:
            into, headings = (ins if heading in _IN else outs), True
            continue
        if is_section_heading(line):
            skipped.append(line)  # part of a full list, not of ins and outs
            continue
        if signed := _SIGNED.match(line):
            signs = True
            # Under a heading, "- 2 Card" is a bullet point.
            bullet = into is not None and signed["sign"] not in "+\uff0b"
            target = into if bullet else ins if signed["sign"] in "+\uff0b" else outs
            match = signed
        else:
            target, match = into, _PLAIN.match(line)
        quantity = int(match["q"] or 1) if match else 0
        name = tidy_name(match["name"]) if match else ""
        if target is None or quantity < 1 or not name:
            skipped.append(line)
        else:
            target.append(CardLine(quantity, name))
    if not headings and (not signs or (not ins and count(outs) >= _LIST_SIZE)):
        return None
    return merge(ins), merge(outs), skipped


def _apply(
    deck: Decklist, ins: list[CardLine], outs: list[CardLine], skipped: list[str]
) -> Postboard:
    post = Postboard()
    if skipped:
        post.problems.append("Not understood: " + "; ".join(skipped) + ".")
    elif not ins and not outs:
        post.problems.append("There are no cards in or out.")
    main = {card_key(c.name): c for c in deck.main}
    side = {card_key(c.name): c for c in deck.sideboard}

    outs = _resolve(outs, deck.main, "main deck", post, elsewhere=("sideboard", deck.sideboard))
    if side:
        ins = _resolve(ins, deck.sideboard, "sideboard", post, elsewhere=("main deck", deck.main))
    else:
        ins = _resolve(ins, deck.main, None, post)

    for card in outs:
        key = card_key(card.name)
        have = main[key]
        post.outs.append(CardLine(card.quantity, have.name))
        if card.quantity > have.quantity:
            post.problems.append(
                f"Can't take out {card.quantity} {have.name}: the main deck has {have.quantity}."
            )
            continue
        main[key] = CardLine(have.quantity - card.quantity, have.name)

    for card in ins:
        key = card_key(card.name)
        spare = side.get(key)
        if spare is not None and card.quantity > spare.quantity:
            post.problems.append(
                f"Can't bring in {card.quantity} {spare.name}: the sideboard has {spare.quantity}."
            )
        have = main.get(key)
        name = have.name if have else spare.name if spare else card.name
        post.ins.append(CardLine(card.quantity, name))
        main[key] = CardLine((have.quantity if have else 0) + card.quantity, name)

    if not side and ins:
        post.warnings.append(_UNCHECKED)
    post.main = [c for c in main.values() if c.quantity]
    return post


def _resolve(
    cards: Sequence[CardLine],
    known: Sequence[CardLine],
    where: str | None,
    post: Postboard,
    elsewhere: tuple[str, Sequence[CardLine]] = ("", ()),
) -> list[CardLine]:
    """The cards with their full names. Anything unclear becomes a problem, never a guess.

    A short name has to fit only one card in `known`, which `where` names. None: the decklist has no
    sideboard, so a card that isn't in `known` is taken as typed. `elsewhere` is the other half of
    the decklist. The exact name of a card in there was put on the wrong side.
    """
    names = [c.name for c in known]
    other, others = elsewhere[0], [c.name for c in elsewhere[1]]
    found = []
    for card in cards:
        typed = card.name
        if name := exact(typed, names):
            found.append(CardLine(card.quantity, name))
            continue
        if name := exact(typed, others):
            post.problems.append(f"{name} is in the {other}, not the {where}.")
            continue
        matches = find(typed, names)
        if len(matches) > 1:
            more = "." if where else ", or add the sideboard to the decklist."
            post.problems.append(
                f"“{typed}” could be {' or '.join(matches)}. Write more of the name{more}"
            )
        elif where is None:
            if matches:
                post.problems.append(
                    f"“{typed}” could be {matches[0]} or a sideboard card that isn't in the "
                    "decklist. Write the full name, or add the sideboard to the decklist."
                )
            else:
                found.append(card)
        elif not matches:
            misplaced = find(typed, others)
            if len(misplaced) == 1:
                post.problems.append(f"{misplaced[0]} is in the {other}, not the {where}.")
                continue
            guesses = close_to(typed, names)
            hint = f" Did you mean {' or '.join(guesses)}?" if guesses else ""
            post.problems.append(f"{typed} is not in the {where}.{hint}")
        else:
            post.filled_in.append((typed, matches[0]))
            found.append(CardLine(card.quantity, matches[0]))
    return merge(found)


def _missing(cards: list[CardLine], other: list[CardLine]) -> list[CardLine]:
    """What `cards` has beyond `other`."""
    have = {card_key(c.name): c.quantity for c in other}
    extra = [CardLine(c.quantity - have.get(card_key(c.name), 0), c.name) for c in cards]
    return [c for c in extra if c.quantity > 0]
