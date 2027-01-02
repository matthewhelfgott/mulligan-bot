"""Reading pasted decklists.

Hands are dealt from the result, so cards must not end up in the wrong half of the deck. A blank
line only starts the sideboard when the card counts say it does, and headings such as
`Creatures (20)` are understood.

Reading never fails. Lines that were not understood are in `skipped`, for the user to see.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

MAX_LENGTH = 4000  # Discord's limit for a form's text field. A longer paste is cut off there.
_MAYBE_CUT = MAX_LENGTH - 10  # Discord may trim spaces after cutting
DECK_NAME_MAX = 100
HAND = 7
DECK_MIN = 60  # a commander counts too. Limited isn't supported
COMMANDERS_MAX = 2
LIMITED_DECK = 40
WHOLE_DECKS = (DECK_MIN, 80, 100)  # 80: Yorion, 100: Commander
SIDEBOARD_MAX = 15
MAIN_LIMIT = 250  # more than any real deck: Battle of Wits decks have about 240 cards
LINE_LIMIT = 200  # in the whole paste, without blank lines
_QUANTITY_MAX = 999  # "2026 Championship" is not 2026 copies of a card

# `4 Card`, `4x Card`, `4 x Card`, `(4) Card`, `- 4 Card`, and MTGO's `SB: 2 Card`.
_CARD = re.compile(
    r"^(?:[-*•]\s+)?(?P<sb>(?i:SB:)\s*)?(?:\((?P<pq>\d+)\)|(?P<q>\d+)\s*[xX]?)\s+(?P<name>\S.*)$"
)
# Extras that sites add after the name, removed one at a time from the end.
_TRAILING = (
    re.compile(r"\s+#.*$"),  # a note
    re.compile(r"\s+[$€£]\s?\d[\d.,]*$"),  # a price
    re.compile(r"\s+\([^()]*\)(?:\s+[^\s()]+(?:\s+[FE])?)?$"),  # (SET) 123, (SET), () 43, (F)
    re.compile(r"\s+\*[A-Za-z]+\*$"),  # *F* (foil), *E* (etched)
    re.compile(r"\s+\[[^\]]*\](?:\s+\d\S*)?$"),  # [SET] 123, [SET], [Category] (Archidekt)
    re.compile(r"\s+<[^<>]*>$"),  # <borderless> (MTGGoldfish)
    re.compile(r"\s+\^[^^]*\^$"),  # ^Tag,#colour^ (Archidekt)
)
_LONGEST_LINE = 500
_LEADING_SET = re.compile(r"^\[[^\]]*\]\s*(?=\S)")  # 4 [M10] Lightning Bolt
_TAG = re.compile(r"\[([^\]]*)\]")
# Slashes separate the faces of a card, except in these names.
_SLASH_IN_NAME = re.compile(r"\bSP//dr\b|\bChoco/Mog\b", re.IGNORECASE)
_FACES = re.compile(r"\s*/{1,2}\s*")
_DECORATION = " \t[]*_=-~>:#/\u2013\u2014"  # around headings: [Sideboard], --- Sideboard ---
_CARDS = r"(?:\s*cards?)?"
_COUNT_AFTER = re.compile(rf"\s*[-:]?\s*(?:\(\d+{_CARDS}\)|\[\d+{_CARDS}\]|\d+{_CARDS})$", re.I)
_COUNT_BEFORE = re.compile(rf"^\d+{_CARDS}\s+", re.I)  # "15 Sideboard", "15 cards Sideboard"
_ONLY_COUNT = re.compile(r"^\(?\d+\s+cards?\)?$", re.I)  # "60 cards"
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
_PLAIN = str.maketrans({"\u00a0": " ", "\u2018": "'", "\u2019": "'", "\u02bc": "'"})

_SECTIONS = {
    "deck": "main",
    "main": "main",
    "maindeck": "main",
    "main deck": "main",
    "mainboard": "main",
    "main board": "main",
    "preboard": "main",
    "postboard": "main",
    "sb": "sideboard",
    "side board": "sideboard",
    "sideboard": "sideboard",
    "side": "sideboard",
    "commander": "commander",
    "commanders": "commander",
    "companion": "companion",
}
# Group headings inside a section. They change nothing.
_GROUPS = frozenset(
    [
        "creature",
        "creatures",
        "instant",
        "instants",
        "sorcery",
        "sorceries",
        "artifact",
        "artifacts",
        "enchantment",
        "enchantments",
        "planeswalker",
        "planeswalkers",
        "battle",
        "battles",
        "land",
        "lands",
        "spell",
        "spells",
        "other",
    ]
) | {"instants and sorceries", "basic lands", "nonbasic lands"}
_LEFT_OUT = frozenset(
    {"maybeboard", "maybe", "considering", "tokens", "token", "attractions", "stickers"}
)


@dataclass(frozen=True)
class CardLine:
    quantity: int
    name: str


@dataclass
class Decklist:
    main: list[CardLine] = field(default_factory=list)
    sideboard: list[CardLine] = field(default_factory=list)
    commander: list[CardLine] = field(default_factory=list)
    companion: list[CardLine] = field(default_factory=list)
    name: str | None = None
    skipped: list[str] = field(default_factory=list)  # lines that were not understood
    left_out: list[str] = field(default_factory=list)  # headings of sections left out
    guessed_sideboard: bool = False  # split at a blank line, with no Sideboard heading
    cut_off: bool = False  # as long as a form allows, so the end may be missing
    main_after_side: str | None = None  # the type heading that was taken to start the main deck
    maybe_sideboard: bool = False  # read as all main, but the end could be a sideboard
    lines: int = 0  # in the paste, without blank ones

    @property
    def main_count(self) -> int:
        return count(self.main)

    @property
    def sideboard_count(self) -> int:
        return count(self.sideboard)

    @property
    def size(self) -> int:
        """What the rules count as the deck: 59 cards and a commander are 60. More than two
        commanders are a main deck without a heading, which isn't dealt."""
        commanders = count(self.commander)
        return self.main_count + (commanders if commanders <= COMMANDERS_MAX else 0)

    @property
    def can_deal(self) -> bool:
        return self.main_count >= HAND

    @property
    def too_big(self) -> bool:
        return bool(self.over_limits())

    def over_limits(self, main: str = "main deck", whole: str = "decklist") -> list[str]:
        """What there is too much of. Each of these stops a set."""
        sizes = (
            (f"The {whole} has {self.lines} lines", self.lines, LINE_LIMIT),
            (f"The {main} has {self.main_count} cards", self.main_count, MAIN_LIMIT),
        )
        return [f"{what}. The limit is {limit}." for what, size, limit in sizes if size > limit]

    def size_problems(self) -> list[str]:
        """What the rules don't allow. Each of these stops a new set."""
        problems = []
        if self.size < DECK_MIN:
            cards = f"{self.size} card{'s' if self.size != 1 else ''}"
            commanders = count(self.commander)
            hint = ""
            if commanders > COMMANDERS_MAX:
                hint = (
                    f" {commanders} cards were read as the commander. Put a line saying Deck "
                    "between the commander and the main deck."
                )
            elif commanders:
                cards += " with the commander"
            problems.append(f"The main deck has {cards}. It needs at least {DECK_MIN}.{hint}")
        if problem := self.sideboard_problem():
            problems.append(problem)
        return problems

    def sideboard_problem(self) -> str | None:
        if self.sideboard_count <= SIDEBOARD_MAX:
            return None
        text = f"The sideboard has {self.sideboard_count} cards. The limit is {SIDEBOARD_MAX}."
        if self.guessed_sideboard:
            deck = " and put a line saying Deck above it" if self.commander else ""
            text += (
                " There is no Sideboard heading, so the cards after a blank line were read as the "
                f"sideboard. If they are in the main deck, remove the blank lines in it{deck}. "
                "Otherwise, put a line saying Sideboard above the right cards."
            )
        elif self.size < DECK_MIN:
            text += " If some are in the main deck, put a line saying Deck above those."
        return text

    def warnings(self, *, sizes: bool = True) -> list[str]:
        """Things the user should look at before dealing. None of them stops a set. `sizes`: also
        say that the deck is large."""
        notes = []
        if self.cut_off:
            notes.append(
                f"The paste is about {MAX_LENGTH} characters, the most a form takes, so its "
                "end may be missing."
            )
        # A deck with a commander usually has 100 cards, so its size says nothing.
        if sizes and not self.commander and DECK_MIN < self.main_count <= MAIN_LIMIT:
            note = f"The main deck has {self.main_count} cards, more than {DECK_MIN}."
            if not self.sideboard and not self.maybe_sideboard:
                note += " If some are the sideboard, put a line saying Sideboard above them."
            notes.append(note)
        if self.guessed_sideboard and not self.sideboard_problem():  # that says it already
            notes.append(
                f"There is no Sideboard heading, so the last {self.sideboard_count} cards, "
                "after a blank line, were read as the sideboard."
            )
        if self.main_after_side:
            notes.append(
                f"There is no Deck heading, so the cards from {self.main_after_side} on were read "
                "as the main deck."
            )
        if self.maybe_sideboard:
            notes.append(
                f"There is no Sideboard heading, so all {self.main_count} cards were read as the "
                "main deck. If some are the sideboard, put a line saying Sideboard above them."
            )
        aside = [("commander", self.commander), ("companion", self.companion)]
        for what, cards in aside:
            if cards:
                names = ", ".join(f"{c.quantity} {c.name}" for c in cards)
                notes.append(f"Not dealt, because it is the {what}: {names}.")
        if self.skipped:
            notes.append("Not understood: " + "; ".join(self.skipped) + ".")
        if self.left_out:
            notes.append("Left out: " + ", ".join(self.left_out) + ".")
        return notes

    def text(self) -> str:
        """The tidied list. Reading it again gives the same deck."""
        parts = [f"About\nName {self.name}"] if self.name else []
        sections = (
            ("Commander", self.commander),
            ("Companion", self.companion),
            ("Deck", self.main),
            ("Sideboard", self.sideboard),
        )
        parts += [f"{title}\n{card_lines(cards)}" for title, cards in sections if cards]
        return "\n\n".join(parts)


def card_lines(cards: Iterable[CardLine]) -> str:
    return "\n".join(f"{c.quantity} {c.name}" for c in cards)


def count(cards: Iterable[CardLine]) -> int:
    return sum(c.quantity for c in cards)


def front_face(name: str) -> str:
    """`Fire // Ice` -> `Fire`. Card lookups need the front face alone."""
    return name.split(" // ")[0]


def card_key(name: str) -> str:
    """The same for every way of writing one card: case, accents, apostrophes, back face."""
    return fold(front_face(tidy_name(name)))


def fold(text: str) -> str:
    """Lower case, without accents."""
    plain = unicodedata.normalize("NFKD", text).replace("Æ", "Ae").replace("æ", "ae")
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def tidy_name(name: str) -> str:
    """The card's name without what a site added after it."""
    name = clean_line(name)
    before = None
    # No card's line is longer than this, and the patterns are slow on a very long one.
    while before != name and len(name) <= _LONGEST_LINE:
        before = name
        for pattern in _TRAILING:
            name = pattern.sub("", name)
    name = re.sub(r"\s+", " ", _LEADING_SET.sub("", name))
    if not _SLASH_IN_NAME.search(name):
        name = _FACES.sub(" // ", name)
    return name.strip()


def clean_line(line: str) -> str:
    # One space at most: long runs of them make the patterns above very slow.
    return " ".join(line.translate(_INVISIBLE).translate(_PLAIN).split())


def merge(cards: Iterable[CardLine]) -> list[CardLine]:
    """One line per card, in first-seen order, keeping the first spelling."""
    found: dict[str, CardLine] = {}
    for card in cards:
        key = card_key(card.name)
        same = found.get(key)
        found[key] = CardLine(same.quantity + card.quantity, same.name) if same else card
    return list(found.values())


def heading_of(line: str) -> str:
    """A line as a heading: lower case, without a count or decoration."""
    text = line.strip(_DECORATION)
    text = _COUNT_BEFORE.sub("", _COUNT_AFTER.sub("", text))
    return text.strip(_DECORATION).casefold()


def is_group_heading(line: str) -> bool:
    return heading_of(line) in _GROUPS


def is_section_heading(line: str) -> bool:
    heading = heading_of(line)
    return heading in _SECTIONS or heading in _LEFT_OUT


def _tagged_section(name: str) -> str | None:
    """The section that an Archidekt category puts a card in: `[Sideboard]`, or
    `[Maybeboard{noDeck}{noPrice}]`, which is "" for left out. None: no such category."""
    # Archidekt files a card under its first category. The others are only labels.
    first = next((tag.split(",")[0].strip() for tag in _TAG.findall(name)), "")
    category = first.split("{")[0].strip().casefold()
    if category in ("sideboard", "commander", "companion"):
        return category
    if category in ("maybeboard", "considering") or "{noDeck}" in first:
        return ""
    return None


def read_decklist(text: str) -> Decklist:
    deck = Decklist(cut_off=len(text) >= _MAYBE_CUT)
    sections: dict[str, list[CardLine]] = {key: [] for key in set(_SECTIONS.values())}
    blocks: list[list[CardLine]] = [[]]  # main deck cards, split at blank lines
    section: str | None = "main"  # None: inside a section that is left out
    explicit_sideboard = in_about = False
    aside_cards = False  # whether any card came under a heading other than the main deck's

    lines = [clean_line(raw) for raw in text.splitlines()]
    deck.lines = sum(map(bool, lines))
    has_main = any(_SECTIONS.get(heading_of(line)) == "main" for line in lines)

    for i, line in enumerate(lines):
        after_blank = i > 0 and not lines[i - 1]
        if not line:
            in_about = False
            blocks.append([])
            if section in ("commander", "companion") and sections[section]:
                section = "main"  # these are one or two cards; the deck follows
            continue
        heading = heading_of(line)
        if heading in _SECTIONS:
            section, in_about = _SECTIONS[heading], False
            explicit_sideboard |= section == "sideboard"
            continue
        if heading in _GROUPS:
            if section in ("commander", "companion"):
                section = "main"
            elif aside_cards and after_blank and not has_main and not any(blocks):
                # The sideboard or maybeboard came first, and nothing says where the deck starts.
                section, deck.main_after_side = "main", line
            continue
        if _ONLY_COUNT.match(line):
            continue
        if heading in _LEFT_OUT:
            section, in_about = None, False
            deck.left_out.append(line.strip(_DECORATION))
            continue
        if heading == "about":
            in_about = True
            continue
        if line.startswith(("//", "#")):
            continue  # a comment
        if line.lower().startswith("name ") and line[5:].strip():
            deck.name = deck.name or line[5:].strip()[:DECK_NAME_MAX]
            continue
        match = _CARD.match(line)
        if in_about and not match:
            continue
        in_about = False
        quantity = int(match["pq"] or match["q"]) if match else 0
        name = tidy_name(match["name"]) if match else ""
        if not name or not 1 <= quantity <= _QUANTITY_MAX:
            deck.skipped.append(line)
            continue
        card = CardLine(quantity, name)
        tagged = _tagged_section(match["name"])
        aside_cards = aside_cards or section != "main"
        if tagged == "":
            if "Maybeboard" not in deck.left_out:
                deck.left_out.append("Maybeboard")
        elif tagged:
            explicit_sideboard |= tagged == "sideboard"
            sections[tagged].append(card)
        elif match["sb"]:
            explicit_sideboard = True
            sections["sideboard"].append(card)
        elif section == "main":
            blocks[-1].append(card)
        elif section is not None:
            sections[section].append(card)

    blocks = [block for block in blocks if block]
    sizes = [count(block) for block in blocks]
    split = None if explicit_sideboard else _sideboard_start(sizes)
    if split is None and not explicit_sideboard and len(sizes) > 1:
        before = sum(sizes[:-1])
        deck.maybe_sideboard = sizes[-1] == SIDEBOARD_MAX or before == LIMITED_DECK
    if split is not None:
        deck.guessed_sideboard = True
        sections["sideboard"] = [card for block in blocks[split:] for card in block]
        blocks = blocks[:split]
    deck.main = merge(card for block in blocks for card in block)
    deck.sideboard = merge(sections["sideboard"])
    deck.commander = merge(sections["commander"])
    deck.companion = merge(sections["companion"])
    return deck


def _sideboard_start(sizes: list[int]) -> int | None:
    """Which block starts the sideboard, for a list with blank lines and no Sideboard heading.

    Blank lines also separate creatures, spells and lands, so a blank line alone proves nothing.
    It counts only where what comes before is a whole deck.
    """
    total = sum(sizes)
    if total in WHOLE_DECKS:
        return None  # the whole list is one deck
    before = {i: sum(sizes[:i]) for i in range(1, len(sizes))}
    fits = [i for i, n in before.items() if n >= DECK_MIN and total - n <= SIDEBOARD_MAX]
    exact = [i for i in fits if before[i] in WHOLE_DECKS]
    # With no legal sideboard in it, the list may still be a deck and too many other cards. New sets
    # can't have those, but the lists of earlier ones have to be read as they were.
    pools = [i for size in (DECK_MIN, LIMITED_DECK) for i, n in before.items() if n == size]
    return next(iter(exact + fits + pools), None)
