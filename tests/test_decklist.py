import time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from engine.decklist import CardLine, card_key, front_face, read_decklist
from tests import deck_exports

CREATURES = "4 Sage\n4 Shepherd\n4 Scholar\n4 Riddler\n4 Momo"  # 20
SPELLS = "4 Daydream\n4 Drum\n4 Offense\n4 Erode\n1 Get Lost"  # 17
LANDS = "19 Plains\n4 Hallowed Fountain"  # 23
SIDE = "4 Seam Rip\n4 Negate\n4 Duress\n3 Avatar's Wrath"  # 15


def counts(text):
    deck = read_decklist(text)
    return deck.main_count, deck.sideboard_count


@pytest.mark.parametrize("site", sorted(deck_exports.ALL))
def test_every_site_export_reads_whole(site):
    deck = read_decklist(deck_exports.ALL[site])
    assert (deck.main_count, deck.sideboard_count, deck.skipped) == (60, 15, [])


@pytest.mark.parametrize("site", sorted(deck_exports.ALL))
def test_exports_survive_windows_newlines_and_odd_spaces(site):
    text = deck_exports.ALL[site].replace(" ", "\u00a0").replace("\n", "\r\n")
    deck = read_decklist("\ufeff" + text)
    assert (deck.main_count, deck.sideboard_count, deck.skipped) == (60, 15, [])


@pytest.mark.parametrize(
    "text",
    [
        f"{CREATURES}\n\n{SPELLS}\n\n{LANDS}\n\nSideboard\n{SIDE}",
        f"Creatures (20)\n{CREATURES}\n\nSpells (17)\n{SPELLS}\n\nLands (23)\n{LANDS}\n\n"
        f"Sideboard (15)\n{SIDE}",
        f"Creatures\n\n{CREATURES}\n\nSpells\n\n{SPELLS}\n\nLands\n\n{LANDS}\n\nSideboard\n\n{SIDE}",
        f"// 60 Maindeck\n// 20 Creature\n{CREATURES}\n\n// 17 Instant\n{SPELLS}\n\n"
        f"// 23 Land\n{LANDS}\n\n// 15 Sideboard\n{SIDE}",
        f"{CREATURES}\n\n{SPELLS}\n\n{LANDS}\n\n"
        + SIDE.replace("4 ", "SB: 4 ").replace("3 ", "SB: 3 "),
    ],
)
def test_blank_lines_between_groups_do_not_start_the_sideboard(text):
    deck = read_decklist(text)
    assert (deck.main_count, deck.sideboard_count) == (60, 15)
    assert deck.skipped == [] and not deck.guessed_sideboard


def test_without_a_heading_the_counts_decide():
    whole = f"{CREATURES}\n{SPELLS}\n{LANDS}"
    assert counts(f"{whole}\n\n{SIDE}") == (60, 15)
    assert counts(f"{CREATURES}\n\n{SPELLS}\n\n{LANDS}\n\n{SIDE}") == (60, 15)
    assert counts(f"{whole}\n1 Opt\n\n{SIDE}") == (61, 15)
    assert read_decklist(f"{whole}\n\n{SIDE}").guessed_sideboard


def test_groups_without_any_sideboard_are_all_main():
    deck = read_decklist(f"{CREATURES}\n\n{SPELLS}\n\n{LANDS}")
    assert (deck.main_count, deck.sideboard_count) == (60, 0)
    assert deck.warnings() == []


def test_an_undecidable_list_stays_in_main_and_warns():
    deck = read_decklist(f"{CREATURES}\n\n{SPELLS}\n\n{SIDE}")  # 52: no whole deck in it
    assert (deck.main_count, deck.sideboard_count) == (52, 0)
    assert "52 cards" in deck.warnings()[0]


@pytest.mark.parametrize(
    ("sizes", "expected"),
    [
        ((32, 28, 20, 15), (80, 15)),
        ((32, 28, 20), (80, 0)),
        ((60, 8, 7), (60, 15)),
        ((61, 15), (61, 15)),
        ((40, 41), (40, 41)),
        ((85, 15), (100, 0)),
        ((37, 24), (61, 0)),
    ],
)
def test_where_the_sideboard_starts(sizes, expected):
    assert counts("\n\n".join(f"{n} Card{i}" for i, n in enumerate(sizes))) == expected


@pytest.mark.parametrize("sizes", [(45, 15), (40, 20)])
def test_a_60_that_could_include_a_sideboard_warns(sizes):
    deck = read_decklist("\n\n".join(f"{n} Card{i}" for i, n in enumerate(sizes)))
    assert deck.main_count == 60 and "all 60 cards" in deck.warnings()[0]


@pytest.mark.parametrize(
    "text",
    [
        "Companion\n1 Yorion\n\n60 Plains\n\nSideboard\n15 Opt",
        "Companion\n1 Yorion\nLands (60)\n60 Plains\nSideboard\n15 Opt",
        "Sideboard\n15 Opt\n\nLands\n60 Plains",
        "Maybeboard\n4 Karn\n\nLands\n60 Plains\n\nSideboard\n15 Opt",
        "About\nName Burn\n60 Plains\nSideboard\n15 Opt",
        "Deck\n60 Plains\n\nSideboard\nCreatures\n8 Opt\n\nInstants\n7 Shock",
    ],
)
def test_other_sections_do_not_swallow_the_deck(text):
    assert counts(text) == (60, 15)


def test_cards_set_aside_are_mentioned():
    warnings = read_decklist("Companion\n1 Yorion\n\n60 Plains\nhuh").warnings()
    assert "Not dealt, because it is the companion: 1 Yorion." in warnings
    assert "Not understood: huh." in warnings


def test_archidekt_categories_choose_the_section():
    deck = read_decklist(
        "60x Plains (abc) 1 [Land]\n3x Duress (abc) 2 [Sideboard] ^Have,#37d67a^\n"
        "1x Opt (abc) 3 [Maybeboard{noDeck}{noPrice},Instant]\n1x Atraxa [Commander{top}]"
    )
    assert (deck.main_count, deck.sideboard) == (60, [CardLine(3, "Duress")])
    assert deck.left_out == ["Maybeboard"] and deck.commander == [CardLine(1, "Atraxa")]


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("4 SP//dr, Piloted by Peni (SPM) 147", "SP//dr, Piloted by Peni"),
        ("4 Summon: Choco/Mog (FIN) 26", "Summon: Choco/Mog"),
        ("4 Fire/Ice", "Fire // Ice"),
        ("4 Borrowing 100,000 Arrows", "Borrowing 100,000 Arrows"),
    ],
)
def test_names_with_slashes_and_digits(line, name):
    assert read_decklist(line).main == [CardLine(4, name)]


def test_the_tidied_text_reads_back_the_same():
    for text in deck_exports.ALL.values():
        deck = read_decklist(text)
        again = read_decklist(deck.text())
        assert (again.main, again.sideboard, again.name) == (deck.main, deck.sideboard, deck.name)


def test_limited_decks():
    assert counts("17 Island\n23 Opt\n\n1 Negate\n40 Duress") == (40, 41)


@pytest.mark.parametrize(
    "line",
    [
        "4 Lightning Bolt",
        "4x Lightning Bolt",
        "(4) Lightning Bolt",
        "- 4 Lightning Bolt",
        "4\tLightning Bolt",
        "4 Lightning Bolt (2X2) 117",
        "4 Lightning Bolt (PLST) MH1-12 *F*",
        "4 Lightning Bolt [Removal]",
        "4 Lightning Bolt [M21] 159",
        "4 [M10] Lightning Bolt",
        "4 Lightning Bolt (M21) 159 F",
        "4 Lightning Bolt\t$2.00",
        "4 Lightning Bolt # burn",
        "4 Lightning Bolt <borderless> [STA] (F)",
        "4 Lightning Bolt ^Have,#37d67a^",
    ],
)
def test_ways_of_writing_a_card(line):
    assert read_decklist(line).main == [CardLine(4, "Lightning Bolt")]


@pytest.mark.parametrize(
    "heading",
    [
        "Sideboard",
        "SIDEBOARD:",
        "Side",
        "Sideboard (15)",
        "Sideboard: 15",
        "15 Sideboard",
        "SB:",
        "Side Board",
        "[Sideboard]",
        "**Sideboard**",
        "--- Sideboard ---",
        "SIDEBOARD (15 cards):",
        "15 cards Sideboard",
        "== Sideboard: 15 cards ==",
    ],
)
def test_sideboard_headings(heading):
    assert counts(f"Deck\n4 Shock\n{heading}\n2 Negate") == (4, 2)


def test_counts_on_their_own_line_and_lower_case_sb():
    assert counts("60 Cards\n60 Plains\nsb: 3 Duress") == (60, 3)


def test_commander_and_companion_are_not_dealt():
    deck = read_decklist("Commander\n1 Atraxa\n\nCompanion\n1 Jegantha\n\nDeck\n99 Plains")
    assert (deck.main_count, len(deck.commander), len(deck.companion)) == (99, 1, 1)


def test_name_maybeboard_and_unreadable_lines():
    deck = read_decklist(
        "About\nName Burn\n\nDeck\n4 Shock\nwhat is this\n0 Opt\n2026 Championship\n"
        "Maybeboard\n4 Karn\n\nSideboard\n1 Negate"
    )
    assert deck.name == "Burn" and (deck.main_count, deck.sideboard_count) == (4, 1)
    assert deck.skipped == ["what is this", "0 Opt", "2026 Championship"]
    assert deck.left_out == ["Maybeboard"]


def test_the_same_card_listed_twice_is_added_up():
    assert read_decklist("2 Shock (M21) 159\n2 shock").main == [CardLine(4, "Shock")]


def test_card_keys_ignore_how_a_name_was_typed():
    assert card_key("Fire // Ice") == card_key("fire/Ice") == card_key("Fire") == "fire"
    assert card_key("Avatar’s Wrath") == card_key("Avatar's Wrath (TLA) 12")
    assert card_key("Æther Vial") == card_key("Aether Vial")
    assert card_key("Lórien Revealed") == card_key("Lorien Revealed")
    assert front_face("Bonecrusher Giant // Stomp") == "Bonecrusher Giant"


@pytest.mark.parametrize("text", ["", "\n \n", "hello", "4 Opt\n2 Shock"])
def test_too_few_cards_cannot_be_dealt(text):
    assert not read_decklist(text).can_deal


@given(st.text(max_size=300))
def test_reading_never_fails(text):
    read_decklist(text)


def test_no_paste_takes_long():
    for text in (
        " " * 3000,
        "4 " + " " * 3900 + "x",
        "(a)" * 1000,
        "4 x" + " (a)" * 900,
        "=" * 3999,
    ):
        start = time.perf_counter()
        read_decklist(f"4 Opt\nSide{text}x\n4 Shock")
        read_decklist(text)
        assert time.perf_counter() - start < 1


def test_a_sideboard_first_with_types_and_a_deck_heading():
    deck = read_decklist("Sideboard\nCreatures\n4 Bear\n\nInstants\n4 Duress\n\nDeck\n60 Island")
    assert (deck.main_count, deck.sideboard_count, deck.warnings()) == (60, 8, [])


def test_a_sideboard_first_without_a_deck_heading_says_what_it_did():
    deck = read_decklist("Sideboard\n4 Bear\n4 Duress\n\nLands\n60 Island")
    assert (deck.main_count, deck.sideboard_count) == (60, 8)
    assert "from Lands on" in deck.warnings()[0]


def test_only_the_first_archidekt_category_counts():
    deck = read_decklist("59x Plains [Land,Sideboard]\n1x Jace [Planeswalker,Maybeboard{noDeck}]")
    assert (deck.main_count, deck.sideboard_count, deck.left_out) == (60, 0, [])


def test_a_paste_at_the_forms_limit_warns():
    assert "may be missing" in read_decklist("60 Plains\n" + "x" * 3985).warnings()[0]


@pytest.mark.parametrize(
    ("text", "problems"),
    [
        ("250 Plains\nSideboard\n100 Opt", []),
        ("249 Plains\n2 Opt", ["The main deck has 251 cards. The limit is 250."]),
        ("251 Plains", ["The main deck has 251 cards. The limit is 250."]),
        ("60 Opt\n300 Plains", ["The main deck has 360 cards. The limit is 250."]),
        ("60 Opt\n999 Plains", ["The main deck has 1059 cards. The limit is 250."]),
        ("60 Plains\nSideboard\n101 Opt", ["The sideboard has 101 cards. The limit is 100."]),
        ("60 Plains\nSB: 101 Opt", ["The sideboard has 101 cards. The limit is 100."]),
        ("60 Plains\n\n150 Opt", ["The sideboard has 150 cards. The limit is 100."]),
        ("\n\n".join(["1 Opt"] * 200), []),  # blank lines don't count
        ("\n".join(["1 Opt"] * 201), ["The decklist has 201 lines. The limit is 200."]),
        ("60 Plains\n" + "huh\n" * 200, ["The decklist has 201 lines. The limit is 200."]),
    ],
)
def test_limits(text, problems):
    deck = read_decklist(text)
    assert deck.over_limits() == problems and deck.too_big == bool(problems)


def test_a_size_over_the_limit_is_not_also_a_warning():
    assert read_decklist("200 Plains\n200 Opt\nSideboard\n200 Shock").warnings() == []
