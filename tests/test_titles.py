from datetime import date

import pytest

from engine.deal import Board, Hand
from engine.titles import hand_title, matchup, thread_name

DAY = date(2026, 12, 29)


def test_thread_name():
    assert thread_name("UW Momo", "GW  Offense", DAY) == "UW Momo v GW Offense - 2026-12-29"


@pytest.mark.parametrize(("a", "b"), [("x" * 200, "y" * 200), ("x" * 200, "GW"), ("UW", "y" * 200)])
def test_long_names_are_cut_but_the_date_stays(a, b):
    name = thread_name(a, b, DAY)
    assert len(name) == 100 and name.endswith(" - 2026-12-29") and " v " in name


def test_a_used_name_gets_the_next_number():
    name = "UW Momo v GW Offense - 2026-12-29"
    assert thread_name("UW Momo", "GW Offense", DAY, {name}) == f"{name} (2)"
    assert thread_name("UW Momo", "GW Offense", DAY, {name, f"{name} (2)"}) == f"{name} (3)"
    assert thread_name("UW Momo", "GW Offense", DAY, {f"{name} (2)"}) == name


def test_a_numbered_long_name_still_fits():
    used = {thread_name("x" * 60, "y" * 60, DAY)}
    name = thread_name("x" * 60, "y" * 60, DAY, used)
    assert len(name) == 100 and name.endswith("… - 2026-12-29 (2)")


def test_a_matchup_fits_its_room():
    assert matchup("UW  Momo", "GW Offense", 20) == "UW Momo v GW Offense"
    assert matchup("UW Momo", "GW Offense", 19) == "UW Momo v GW Offen…"
    assert len(matchup("x" * 60, "y" * 60, 57)) == 57


def test_hand_titles():
    def title(size, play, board=Board.PRE, n=4):
        return hand_title(Hand(board, n, size, play, ()), "GW Offense")

    assert title(6, True) == "🟨 6-CARD · (Pre) Hand 04: vs. GW Offense · on the play"
    assert title(5, False, Board.POST, 12) == (
        "🟥 5-CARD · (Post) Hand 12: vs. GW Offense · on the draw"
    )
    assert title(7, True).startswith("🟩 7-CARD")
    assert len(hand_title(Hand(Board.POST, 60, 5, True, ()), "z" * 500)) < 256
