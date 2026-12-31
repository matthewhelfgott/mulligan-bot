from collections import Counter
from math import comb

import pytest
from hypothesis import given
from hypothesis import strategies as st

from engine.deal import Board, HandCounts, check_limits, deal, in_order, land_count
from engine.decklist import CardLine

DECK = [CardLine(4, f"Spell {i}") for i in range(9)] + [CardLine(24, "Plains")]


@given(st.integers(0, 30), st.integers(0, 30), st.integers(0, 30), st.integers())
def test_deals_exactly_what_was_asked(seven, six, five, seed):
    counts = HandCounts(seven + six + five, six, five)
    hands = deal(DECK, counts, board=Board.PRE, seed=seed)
    assert Counter(h.size for h in hands) == Counter({7: seven, 6: six, 5: five})
    plays = sum(h.on_play for h in hands)
    assert abs(plays - (len(hands) - plays)) <= 1
    have = {c.name: c.quantity for c in DECK}
    for hand in hands:
        assert len(hand.cards) == 7
        assert all(n <= have[name] for name, n in Counter(hand.cards).items())


def test_the_seed_repeats_a_batch_and_later_batches_differ():
    def go(**kw):
        return deal(DECK, HandCounts(8), **({"board": Board.PRE, "seed": 1} | kw))

    assert go() == go()
    cards = [
        [h.cards for h in go(**kw)] for kw in ({}, {"seed": 2}, {"board": Board.POST}, {"first": 9})
    ]
    assert all(a != b for i, a in enumerate(cards) for b in cards[:i])
    assert [h.number for h in go(first=17)][:2] == [17, 18]


def test_hands_follow_the_odds():
    hands = deal(DECK, HandCounts(20_000), board=Board.PRE, seed=7)
    lands = Counter(h.cards.count("Plains") for h in hands)
    for n in range(8):  # exact chance of n lands from 24 in 60; no-land hands are 2.2%
        chance = comb(24, n) * comb(36, 7 - n) / comb(60, 7)
        assert lands[n] / len(hands) == pytest.approx(chance, abs=0.012 if n else 0.005)


def test_no_hands_without_lands_or_with_nothing_else():
    lands = {"plains": True} | {f"spell {i}": False for i in range(9)}
    hands = deal(DECK, HandCounts(20_000), board=Board.PRE, seed=7, lands=lands)
    dealt = Counter(h.cards.count("Plains") for h in hands)
    assert set(dealt) == set(range(1, 7))
    ways = {n: comb(24, n) * comb(36, 7 - n) for n in range(1, 7)}
    for n in ways:  # the rest keep their odds relative to each other
        assert dealt[n] / len(hands) == pytest.approx(ways[n] / sum(ways.values()), abs=0.012)


@pytest.mark.parametrize("lands", [{"plains": True}, {"opt": False}, {}])
def test_hands_with_an_unknown_card_are_kept(lands):
    deck = [CardLine(30, "Plains"), CardLine(30, "Opt")]
    args = {"board": Board.PRE, "seed": 1}
    hands = deal(deck, HandCounts(2000), lands=lands, **args)
    kinds = {h.cards.count("Plains") for h in hands}
    assert (7 in kinds) == ("plains" not in lands)
    assert (0 in kinds) == ("opt" not in lands)


@pytest.mark.parametrize("land", [True, False])
def test_a_deck_of_only_lands_or_only_spells_is_still_dealt(land):
    deck = [CardLine(60, "Card")]
    assert len(deal(deck, HandCounts(5), board=Board.PRE, seed=1, lands={"card": land})) == 5


def test_a_huge_deck_with_one_land_does_not_hold_up_the_bot():
    deck = [CardLine(120_000, "Opt"), CardLine(1, "Plains")]
    lands = {"opt": False, "plains": True}
    assert len(deal(deck, HandCounts(30), board=Board.PRE, seed=1, lands=lands)) == 30


def test_sizes_and_play_or_draw_come_in_random_order():
    hands = [deal(DECK, HandCounts(12, 4, 4), board=Board.PRE, seed=s) for s in range(20)]
    assert len({tuple(h.size for h in batch) for batch in hands}) > 15
    assert len({tuple(h.on_play for h in batch) for batch in hands}) > 15


def test_counts_describe_themselves():
    assert HandCounts(8, 2, 1).describe() == "8 hands: 5 at 7, 2 at 6, 1 at 5"
    assert HandCounts(8).describe() == "8 hands: 8 at 7"
    assert HandCounts(1, 1).describe() == "1 hand: 1 at 6"
    assert HandCounts(0).describe() == "No hands"


@pytest.mark.parametrize("args", [(2, 2, 1), (-1, 0, 0), (3, -1, 0)])
def test_impossible_counts(args):
    with pytest.raises(ValueError):
        HandCounts(*args)


def test_limits():
    assert check_limits(30) is None and check_limits(30, 30) is None
    assert check_limits(0) and check_limits(31) and check_limits(5, 56)


def test_a_deck_under_seven_cards():
    with pytest.raises(ValueError):
        deal([CardLine(6, "Opt")], HandCounts(1), board=Board.PRE, seed=1)


def test_order_and_land_count():
    lands = {"plains": True, "island": True, "opt": False, "fire": False}
    hand = ["Opt", "Plains", "Fire // Ice", "Island"]
    assert in_order(hand, lands) == ["Island", "Plains", "Fire // Ice", "Opt"]
    assert land_count(hand, lands) == 2
    assert in_order(hand, {}) == ["Fire // Ice", "Island", "Opt", "Plains"]
    assert land_count(hand, {"plains": True}) is None
