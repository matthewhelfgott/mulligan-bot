import pytest
from hypothesis import given
from hypothesis import strategies as st

from engine.decklist import CardLine, count, read_decklist
from engine.sideboard import read_postboard

DECK = read_decklist(
    "Deck\n4 Momo, Friendly Flier\n3 Practiced Offense\n1 Get Lost\n2 Fire // Ice\n50 Plains\n\n"
    "Sideboard\n1 Practiced Offense\n1 Avatar's Wrath\n2 Seam Rip"
)


def qty(cards):
    return {c.name: c.quantity for c in cards}


@pytest.mark.parametrize(
    "text",
    [
        "-1 Get Lost\n-1 Fire // Ice\n+1 Practiced Offense\n+1 Avatar's Wrath",
        "−1 get lost\n–1x Fire\n+ 1 Practiced Offense\n+1 Avatar’s Wrath (TLA) 12",
        "Out:\n1 Get Lost\n1 Fire\n\nIn:\n1 Practiced Offense\n1 Avatar's Wrath",
        "OUT (2)\n- 1 Get Lost\n- 1 Fire\nIN (2)\n- 1 Practiced Offense\n- 1 Avatar's Wrath",
        "Out\n• Get Lost\n* 1 Fire\n---\nIn\n• Practiced Offense\n• 1 Avatar's Wrath",
        "Out: 1 Get Lost, 1 Fire\nIn: 1 Practiced Offense, 1 Avatar's Wrath",
        "-1 Get Lost, -1 Fire, +1 Practiced Offense, +1 Avatar's Wrath",
        "**Cards out:**\n1 Get Lost\n1 Fire\n**Cards in:**\n1 Practiced Offense\n1 Avatar's Wrath",
        "-Get Lost\n-Fire\n+Practiced Offense\n+Avatar's Wrath",
    ],
)
def test_ways_of_writing_ins_and_outs(text):
    post = read_postboard(DECK, text)
    assert post.problems == []
    main = qty(post.main)
    assert count(post.main) == 60 and "Get Lost" not in main
    assert (main["Practiced Offense"], main["Avatar's Wrath"], main["Fire // Ice"]) == (4, 1, 1)


def test_the_preboard_deck_is_not_changed():
    before = list(DECK.main)
    read_postboard(DECK, "-1 Get Lost\n+1 Seam Rip")
    assert DECK.main == before


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("-2 Get Lost\n+2 Seam Rip", "Can't take out 2 Get Lost: the main deck has 1."),
        ("-1 Get Lost\n+2 Avatar's Wrath", "Can't bring in 2 Avatar's Wrath: the sideboard has 1."),
        ("-1 Opt\n+1 Seam Rip", "Opt is not in the main deck."),
        ("-1 Seam Rip\n+1 Get Lost", "Seam Rip is in the sideboard, not the main deck."),
        ("-1 Get Lost\n+1 Opt", "Opt is not in the sideboard."),
        ("-1 Get Lost\n+2 Seam Rip", "2 cards in but 1 out."),
        ("-2 Plains\n+1 Seam Rip", "1 card in but 2 out."),
        ("-1 Get Lost", "0 cards in but 1 out."),
        ("In:", "There are no cards in or out."),
        ("-1 Get Lost\n+1 Seam Rip\nmaybe Opt?", "Not understood: maybe Opt?."),
        (
            "4 Momo, Friendly Flier\n5 Practiced Offense\n1 Fire\n50 Plains",
            "The postboard list has 1 more Practiced Offense than the main deck and "
            "sideboard together.",
        ),
        (
            "4 Momo, Friendly Flier\n4 Practised Offense\n2 Fire\n50 Plains",
            "Practised Offense is not in the main deck or sideboard. "
            "Did you mean Practiced Offense?",
        ),
        ("hello", "That is neither ins and outs (-1 Card, +1 Card) nor a full postboard list."),
    ],
)
def test_problems(text, problem):
    assert problem in read_postboard(DECK, text).problems


def test_quantities_split_over_two_lines_are_added_before_checking():
    assert not read_postboard(DECK, "-1 Get Lost\n-1 Get Lost\n+2 Seam Rip").ok


def test_without_a_sideboard_the_ins_are_taken_on_trust():
    deck = read_decklist("60 Plains")
    post = read_postboard(deck, "-1 Plains\n+1 Opt")
    assert post.ok and post.warnings and qty(post.main) == {"Plains": 59, "Opt": 1}


def test_a_full_list_gives_the_same_ins_and_outs():
    post = read_postboard(DECK, "4 Momo, Friendly Flier\n4 Practiced Offense\n2 Fire\n50 Plains")
    assert post.ok
    assert post.ins == [CardLine(1, "Practiced Offense")]
    assert post.outs == [CardLine(1, "Get Lost")]


@pytest.mark.parametrize("bullet", ["", "- ", "* "])
def test_a_full_list_with_rules_and_bullets(bullet):
    cards = ["4 Momo, Friendly Flier", "4 Practiced Offense", "2 Fire", "50 Plains"]
    text = "\n".join(bullet + c for c in cards) + "\n--- Sideboard ---\n1 Get Lost\n2 Seam Rip"
    post = read_postboard(DECK, text)
    assert post.ok and post.warnings == [] and count(post.main) == 60


def test_a_pasted_sideboard_is_not_a_postboard_deck():
    cards = "1 Practiced Offense\n14 Seam Rip"
    for text in (cards, "29 Plains", f"Sideboard\n{cards}", "SB: 14 Seam Rip"):
        post = read_postboard(DECK, text)
        assert post.warnings == []
        assert len(post.problems) == 1 and "A sideboard goes in the decklist" in post.problems[0]
    post = read_postboard(DECK, "19 Plains\nwhat is this")
    assert "what is this" in " ".join(post.warnings)
    [problem] = read_postboard(DECK, "Sideboard\n60 Plains").problems
    assert problem.startswith("These cards are under a Sideboard heading.")
    limited = read_decklist("40 Plains\nSideboard\n45 Opt")
    assert read_postboard(limited, "20 Plains\n20 Opt").ok


def test_a_full_list_carries_its_warnings():
    assert (
        "59 cards"
        in read_postboard(
            DECK, "4 Momo, Friendly Flier\n50 Plains\n2 Fire\n3 Practiced Offense"
        ).warnings[0]
    )
    same = read_postboard(DECK, DECK.text())
    assert same.ok and "same as the main deck" in same.warnings[0]


@given(st.text(max_size=200))
def test_reading_never_fails(text):
    read_postboard(DECK, text)


SHORT = read_decklist(
    "Deck\n4 Tasha Yar, Out of Time\n4 Momo, Friendly Flier\n2 Momo, Rambunctious Rascal\n"
    "4 Burst Lightning\n2 Bursting Star\n4 Fire // Ice\n40 Mountain\n\n"
    "Sideboard\n3 The Legend of Roku // Avatar Roku\n3 Avatar's Wrath\n2 Soul-Guide Lantern\n1 Opt"
)


@pytest.mark.parametrize(
    ("out", "into", "out_name", "in_name"),
    [
        ("Tasha Yar", "Lantern", "Tasha Yar, Out of Time", "Soul-Guide Lantern"),
        ("tasha", "legend of roku", "Tasha Yar, Out of Time", "The Legend of Roku // Avatar Roku"),
        ("Burst", "avatars wrath", "Burst Lightning", "Avatar's Wrath"),
        ("Momo Friendly", "soul guide", "Momo, Friendly Flier", "Soul-Guide Lantern"),
        ("momo rascal", "Wrath", "Momo, Rambunctious Rascal", "Avatar's Wrath"),
    ],
)
def test_short_names(out, into, out_name, in_name):
    post = read_postboard(SHORT, f"-1 {out}\n+1 {into}")
    assert post.problems == []
    assert (post.outs, post.ins) == ([CardLine(1, out_name)], [CardLine(1, in_name)])
    assert post.filled_in == [(out, out_name), (into, in_name)]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (
            "-1 Momo\n+1 Opt",
            "“Momo” could be Momo, Friendly Flier or Momo, Rambunctious Rascal. "
            "Write more of the name.",
        ),
        ("-1 Burts Lightning\n+1 Opt", "Did you mean Burst Lightning?"),
        ("-1 Tesha Yar\n+1 Opt", "Did you mean Tasha Yar, Out of Time?"),
        ("-1 Opt\n+1 Opt", "Opt is in the sideboard, not the main deck."),
        ("-1 Mount\n+1 Opt", "Did you mean Mountain?"),
        ("-1 Mommo\n+1 Opt", "Momo, Friendly Flier or Momo, Rambunctious Rascal?"),
        ("-1 of the\n+1 Opt", "of the is not in the main deck."),
        ("-1 Fire // Water\n+1 Opt", "Fire // Water is not in the main deck."),
        ("-1 Mountain / Tasha\n+1 Opt", "Mountain // Tasha is not in the main deck."),
        ("-1 Zzyzx\n-1 Tasha\n+2 Roku", "Zzyzx is not in the main deck."),
        ("-1 Mo\n+1 Opt", "Mo is not in the main deck."),
        ("-1 Tasha\n+1 Burst", "Burst Lightning is in the main deck, not the sideboard."),
        ("-1 Soul Guide\n+1 Opt", "Soul-Guide Lantern is in the sideboard, not the main deck."),
        ("-1 Avatar\n+1 Avatar", "“Avatar” could be The Legend of Roku // Avatar Roku or"),
    ],
)
def test_unclear_names_stop_the_set(text, problem):
    post = read_postboard(SHORT, text)
    assert not post.ok and problem in " ".join(post.problems)


def test_one_card_written_two_ways_is_added_up_before_checking():
    post = read_postboard(SHORT, "-3 Tasha\n-2 Tasha Yar, Out of Time\n+3 Roku\n+2 Wrath")
    assert "Can't take out 5 Tasha Yar, Out of Time: the main deck has 4." in post.problems


def test_full_names_are_not_mentioned():
    assert read_postboard(SHORT, "-1 Fire\n+1 The Legend of Roku").filled_in == []


def test_ins_match_the_sideboard_and_outs_match_the_main_deck():
    deck = read_decklist(
        "Deck\n4 Spell Snare\n4 Fire Magic\n4 Thunder Magic\n48 Plains\n\n"
        "Sideboard\n3 Spell Pierce\n2 Water Magic\n2 Fell Gravship"
    )
    post = read_postboard(deck, "-1 Spell\n+1 Spell")
    assert post.ok and post.outs == [CardLine(1, "Spell Snare")]
    assert post.ins == [CardLine(1, "Spell Pierce")]
    assert post.filled_in == [("Spell", "Spell Snare"), ("Spell", "Spell Pierce")]
    assert read_postboard(deck, "-1 Snare\n+1 Pierce").ins == [CardLine(1, "Spell Pierce")]
    assert read_postboard(deck, "-Spell\n+Pierce").outs == [CardLine(1, "Spell Snare")]
    assert read_postboard(deck, "- Spells (1) -\n-1 Snare\n+1 Pierce").ok
    assert read_postboard(deck, "-1 Spell\n+1 Magic").ins == [CardLine(1, "Water Magic")]
    assert "could be" in read_postboard(deck, "-1 Magic\n+1 Fell").problems[0]
    # Only the decklist matters: Fell is a card too, but it isn't in here.
    assert read_postboard(deck, "-1 Spell\n+1 Fell").ins == [CardLine(1, "Fell Gravship")]


def test_an_exact_name_wins_over_longer_ones():
    deck = read_decklist("Deck\n4 Fell\n56 Plains\n\nSideboard\n2 Fell Gravship")
    assert read_postboard(deck, "-1 Fell\n+1 Gravship").ok
    [problem] = read_postboard(deck, "-1 Plains\n+1 Fell").problems
    assert problem == "Fell is in the main deck, not the sideboard."


def test_short_names_are_not_guessed_without_a_sideboard():
    deck = read_decklist("4 Momo, Friendly Flier\n4 Get Lost\n52 Plains")
    [problem] = read_postboard(deck, "-1 Lost\n+1 Momo").problems
    assert problem.startswith("“Momo” could be Momo, Friendly Flier or a sideboard card")
    post = read_postboard(deck, "-1 Lost\n+1 Opt")
    assert post.ok and qty(post.main)["Opt"] == 1
    full = read_postboard(deck, "4 Momo, Friendly Flier\n3 Get Lost\n52 Plains\n1 Opt")
    assert full.ins == [CardLine(1, "Opt")] and full.outs == [CardLine(1, "Get Lost")]
    assert not read_postboard(deck, "4 Momo\n3 Get Lost\n53 Plains").ok


def test_a_full_list_with_unknown_names_gets_one_clear_problem_each():
    post = read_postboard(SHORT, "30 Zzyzx\n30 Qwerty")
    assert len(post.problems) == 2 and all("is not in the" in p for p in post.problems)


def test_problems_with_names_do_not_change_the_count():
    problems = read_postboard(SHORT, "-1 Zzyzx\n-1 Tasha\n+2 Roku").problems
    assert problems == ["Zzyzx is not in the main deck."]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("250 Plains\n1 Opt", "The postboard list has 251 cards. The limit is 250."),
        ("60 Opt\n300 Plains", "The postboard list has 360 cards. The limit is 250."),
        ("60 Plains\nSideboard\n101 Opt", "The sideboard has 101 cards. The limit is 100."),
        ("1 Zzyzx\n" * 201, "The postboard list has 201 lines. The limit is 200."),
    ],
)
@pytest.mark.parametrize("deck", [DECK, read_decklist("60 Plains")])
def test_a_full_list_has_the_same_limits(deck, text, problem):
    assert read_postboard(deck, text).problems == [problem]
