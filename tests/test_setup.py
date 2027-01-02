import pytest

from engine.deal import HandCounts
from engine.setup import (
    check_setup,
    describe_hours,
    read_counts,
    read_counts_or_usual,
    read_hours,
)

SIXTY = "60 Plains\nSideboard\n2 Opt"


def check(deck=SIXTY, board="", pre=8, post=0):
    return check_setup(deck, board, HandCounts(pre), HandCounts(post))


def test_a_good_setup():
    c = check(board="-1 Plains\n+1 Opt", post=8)
    assert c.problems == [] and c.warnings == [] and c.postboard.ok


@pytest.mark.parametrize(
    ("kw", "words"),
    [
        ({"deck": "https://archidekt.com/decks/1"}, "That's a link"),
        ({"deck": "www.archidekt.com/decks/1"}, "That's a link"),
        ({"deck": "archidekt.com/decks/1/my_deck?x=1#y"}, "That's a link"),
        ({"deck": " <https://archidekt.com/decks/1>\n"}, "That's a link"),
        ({"deck": "hello"}, "0 cards"),
        ({"deck": "Fire/Ice"}, "0 cards"),
        ({"deck": "6 Opt"}, "6 cards. It needs at least 60."),
        ({"deck": "59 Opt"}, "The main deck has 59 cards. It needs at least 60."),
        ({"deck": "Commander\n1 Jace\nDeck\n58 Opt"}, "59 cards with the commander. It needs"),
        ({"deck": "60 Plains\nSideboard\n16 Opt"}, "The sideboard has 16 cards. The limit is 15."),
        ({"deck": "40 Plains\n\n41 Opt"}, "remove the blank lines in it. Otherwise"),
        (
            {"deck": "Commander\n1 Boss\n99 Opt"},
            "0 cards. It needs at least 60. 100 cards were read",
        ),
        ({"deck": "Commander\n1 Boss\n9 Opt\n\n55 Plains"}, "55 cards. It needs at least 60. 10"),
        ({"deck": "Commander\n1 Boss\n\n60 Opt\n\n39 Plains"}, "saying Deck above it"),
        ({"deck": "15 Plains\nSideboard\n60 Opt"}, "put a line saying Deck above those"),
        ({"board": "-1 Plains"}, "Sideboarding: 59 cards after sideboarding: 0 in, 1 out. "),
        ({"deck": "250 Plains\n1 Opt"}, "The main deck has 251 cards. The limit is 250."),
        ({"deck": "60 Plains\nSideboard\n101 Opt"}, "The sideboard has 101 cards."),
        ({"deck": "huh\n" * 201}, "201 lines"),
        ({"board": "250 Plains\n1 Opt"}, "Sideboarding: The postboard list has 251 cards."),
        ({"board": "-1 Opt"}, "Sideboarding: "),
        ({"board": "https://x.com/1"}, "That's a link"),
        ({"board": "x.com/1"}, "That's a link"),
        ({"post": 1}, "need sideboarding"),
        ({"pre": 0}, "at least one hand"),
        (
            {"pre": 20, "board": "-1 Plains\n+1 Opt", "post": 11},
            "preboard and postboard together.",
        ),
        ({"pre": 31}, "The most is 30."),
        ({"board": "9 Opt\n6 Duress", "post": 8}, "Sideboarding: That is only 15 cards, and"),
    ],
)
def test_problems(kw, words):
    assert words in " ".join(check(**kw).problems)


@pytest.mark.parametrize(
    ("kw", "warnings"),
    [
        ({"deck": "60 Plains\nSideboard\n15 Opt"}, []),
        ({"deck": "61 Plains\nSideboard\n9 Opt"}, ["The main deck has 61 cards, more than 60."]),
        (
            {"deck": "75 Plains"},
            [
                "The main deck has 75 cards, more than 60. If some are the sideboard, put a line "
                "saying Sideboard above them."
            ],
        ),
        (
            {"board": "-1 Plains\n+2 Opt"},
            ["Postboard: 61 cards after sideboarding: 2 in, 1 out."],
        ),
        (
            {"deck": "61 Plains\nSideboard\n9 Opt", "board": "-2 Plains\n+1 Opt"},  # back to 60
            ["The main deck has 61 cards, more than 60."],
        ),
        (
            {"deck": "61 Plains\nSideboard\n9 Opt", "board": "-1 Plains\n+1 Opt"},
            ["The main deck has 61 cards, more than 60."],
        ),
        (
            {"deck": "Commander\n1 Jace\n\nDeck\n99 Plains"},  # its size says nothing
            ["Not dealt, because it is the commander: 1 Jace."],
        ),
        (
            {"deck": "Commander\n1 Jace\n\nDeck\n59 Plains"},
            ["Not dealt, because it is the commander: 1 Jace."],
        ),
    ],
)
def test_sizes_that_do_not_stop_a_set(kw, warnings):
    c = check(**kw)
    assert c.problems == [] and c.warnings == warnings


def test_the_advice_for_a_commander_deck_in_groups_works():
    assert check(deck="Commander\n1 Boss\n\nDeck\n60 Opt\n39 Plains").problems == []


def test_what_was_not_understood_is_shown_even_with_no_cards():
    assert "Not understood: hello." in check(deck="hello").warnings


@pytest.mark.parametrize(
    ("text", "hours"), [("3", 72), ("3 days", 72), ("1 Day", 24), ("12h", 12), ("36 hours", 36)]
)
def test_voting_time(text, hours):
    assert read_hours(text) == hours
    assert read_hours(describe_hours(hours)) == hours


@pytest.mark.parametrize("text", ["", "soon", "0", "8", "169h", "-1"])
def test_bad_voting_time(text):
    with pytest.raises(ValueError):
        read_hours(text)


def test_sideboarding_is_not_checked_without_a_deck():
    c = check(deck="hello", board="-1 Plains\n+1 Opt", post=8)
    assert c.postboard is None and len(c.problems) == 1 and "0 cards" in c.problems[0]


def test_counts():
    assert read_counts("8", "", " 2 ") == HandCounts(10, 0, 2)
    for bad in ("eight", "-1", "1.5"):
        with pytest.raises(ValueError):
            read_counts("8", bad, "")


@pytest.mark.parametrize(
    ("typed", "counts", "words"),
    [
        (("6", "2", ""), HandCounts(8, 2), []),
        (("30", "", ""), HandCounts(30), []),
        (("6", "two", "1"), HandCounts(7, 0, 1), ["“two” can't be", "I put 0 at 6 cards"]),
        (("x", "2", "-1"), HandCounts(10, 2), ["I put 8 at 7 cards", "I put 0 at 5 cards"]),
        (("x", "25", ""), HandCounts(8), ["“x” can't be", "too many at once"]),
        (("0", "", "0"), HandCounts(8), ["at least one hand", "I put back 8 hands at 7"]),
        (("20", "11", "0"), HandCounts(8), ["31 hands is too many", "I put back 8 hands at 7"]),
    ],
)
def test_counts_that_cannot_be_used_are_replaced(typed, counts, words):
    found, problems = read_counts_or_usual(*typed)
    assert found == counts and bool(problems) == bool(words)
    assert all(w in " ".join(problems) for w in words)
