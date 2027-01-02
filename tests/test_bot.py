import asyncio
import copy
import dataclasses
import gc
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import discord
import pytest

from bot import client as bot_client
from bot import more, panel
from bot import voting as voting_module
from bot.client import MulliganBot
from bot.config import Config
from bot.more import DealButton, MoreForm, MoreSideboardingForm, SideboardingButton
from bot.panel import (
    ChannelPicker,
    NewSetForm,
    PanelButton,
    PlacePicker,
    TurnsPicker,
    form_for,
    name_for,
    recent_posts,
    render,
)
from bot.permissions import missing
from bot.poster import Poster
from bot.results import ThreadButton, closing_view, summary_view
from bot.resume import ResumeButton
from bot.text import FORM_LINE, form_list
from bot.ui import only_text
from bot.voting import PeekButton, ShowVotesButton, VoteButton, vote_view, voted_line
from engine.deal import HandCounts
from engine.decklist import card_key, read_decklist
from engine.setup import read_counts_or_usual
from engine.sideboard import Postboard
from tests.fakes import (
    CHANNEL,
    DECK,
    GUILD,
    OWNER,
    SWAPS,
    FakeBot,
    FakeThread,
    error,
    make_forum,
    press,
    said,
    title_of,
)


def draft(bot, deck=DECK, **values):
    set_id = bot.store.new_draft(
        guild_id=GUILD,
        owner_id=OWNER,
        channel_id=CHANNEL,
        deck_name="UW Momo",
        opponent="GW Offense",
        deck_text=deck,
        now=int(time.time()),
    )
    if values:
        bot.store.edit_draft(set_id, **values)
    return bot.store.get(set_id)


def button(action, set_id):
    raw = discord.ui.Button(custom_id=f"mull:panel:{action}:{set_id}")
    return PanelButton(raw, action, set_id)


async def fill(form, it, **values):
    for name, value in values.items():
        getattr(form, name).component._value = value
    await form.on_submit(it)


async def start(bot, it, deck="A", opponent="B", cards=DECK, swaps="", **sizes):
    """Both pages of /mulligan new. Returns what the message shows after the second."""
    sizes = {"seven": "8", "six": "0", "five": "0"} | sizes
    await fill(NewSetForm(), it, deck=deck, opponent=opponent, **sizes)
    set_id = bot.conn.execute("SELECT MAX(id) FROM sets").fetchone()[0]
    it = press(bot)
    await fill(form_for("second", bot.store.get(set_id)), it, cards=cards, swaps=swaps)
    return it.edit_original_response.call_args.kwargs


def parts(view):
    """The buttons and menus, also those inside a box or row."""
    return [i for i in view.walk_children() if isinstance(i, discord.ui.DynamicItem)]


def labels(view):
    return [i.item.label for i in parts(view) if isinstance(i.item, discord.ui.Button)]


def text_of(view):
    """All the text of a message in the newer layout."""
    return "\n".join(
        i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay)
    )


def rows(view):
    """The panel's texts by their headings, without the number of hands."""
    found = {}
    for item in view.walk_children():
        if isinstance(item, discord.ui.TextDisplay) and item.content.startswith("**"):
            title, text = item.content.removeprefix("**").split("**\n", 1)
            found[title.split(":")[0]] = text
    return found


async def created(bot, **values):
    """Three preboard hands, at 7, 7 and 6, and two postboard hands, at 7 and 5."""
    s = draft(bot, board_text=SWAPS, pre_total=3, pre_six=1, post_total=2, post_five=1, **values)
    it = press(bot)
    await button("create", s.id).callback(it)
    # Dealt in random order.
    bot.conn.execute("UPDATE hands SET size = 7")
    bot.conn.execute("UPDATE hands SET size = 6 WHERE board = 'pre' AND number = 3")
    bot.conn.execute("UPDATE hands SET size = 5 WHERE board = 'post' AND number = 2")
    return s.id, it


def peeked(it):
    """The text of the pop-up, which has nothing else in it."""
    form = it.response.send_modal.call_args.args[0].to_dict()
    assert len(form["title"]) <= 45
    (text,) = form["components"]
    assert text["type"] == discord.ComponentType.text_display.value
    assert len(text["content"]) <= 4000
    note, votes = text["content"].split("\n\n", 1)
    assert note == "This only shows the votes. There is nothing to submit."
    return votes


def fields(embed):
    return {f.name: f.value for f in embed.fields}


# ------------------------------------------------------------------------------------- setup


async def test_the_form_makes_a_draft_and_shows_the_panel(bot):
    shown = await start(bot, press(bot), "UW  Momo", "GW Offense")
    s = bot.store.get(1)
    assert (s.status, s.deck_name, s.channel_id, s.pre_total) == ("draft", "UW Momo", CHANNEL, 8)
    assert rows(shown["view"])["Deck"] == "60 cards + 3 sideboard"
    assert s.post_total == 0
    bot.channel.create_thread.assert_not_called()


async def test_the_first_page_leads_to_the_second_and_back(bot):
    it = press(bot)
    await fill(NewSetForm(), it, deck="UW Momo", opponent="B", seven="6", six="2", five="")
    shown = it.edit_original_response.call_args.kwargs
    assert text_of(shown["view"]).startswith("-# UW Momo v B\n### Next: your decklist\n")
    assert "6 at 7 cards, 2 at 6, 0 at 5" in text_of(shown["view"])
    assert labels(shown["view"]) == ["Add decklist", "Back", "Cancel"]
    it = press(bot)
    await parts(shown["view"])[1].callback(it)
    back = it.response.send_modal.call_args.args[0]
    assert back.title == "New set: page 1 of 2"
    boxes = (back.deck, back.opponent, back.seven, back.six, back.five)
    assert [b.component.default for b in boxes] == ["UW Momo", "B", "6", "2", "0"]
    it = press(bot)
    await fill(back, it, deck="UW Momo", opponent="C", seven="3", six="2", five="1")
    assert "### Next: your decklist" in text_of(it.edit_original_response.call_args.kwargs["view"])
    s = bot.store.get(1)
    assert (s.opponent, s.pre, s.post_total) == ("C", HandCounts(6, 2, 1), 0)
    assert bot.conn.execute("SELECT COUNT(*) FROM sets").fetchone()[0] == 1
    it = press(bot)
    await button("second", 1).callback(it)
    form = it.response.send_modal.call_args.args[0]
    assert form.title == "New set: page 2 of 2"
    it = press(bot)
    await fill(form, it, cards=DECK, swaps=SWAPS)
    assert not create_disabled(it.edit_original_response.call_args.kwargs["view"])
    s = bot.store.get(1)
    assert s.pre == s.post == HandCounts(6, 2, 1)


async def test_a_bad_number_on_the_first_page_is_replaced_and_can_be_fixed(bot):
    it = press(bot)
    await fill(NewSetForm(), it, deck="A", opponent="B", seven="6", six="*two*", five="1")
    shown = it.edit_original_response.call_args.kwargs
    text = text_of(shown["view"])
    assert "### ⛔ Check your hand sizes\n" in text and "I put 0 at 6 cards" in text
    assert "\\*two\\*" in text
    assert labels(shown["view"]) == ["Fix page 1", "Cancel"]
    assert bot.store.get(1).pre == HandCounts(7, 0, 1)
    it = press(bot)
    await parts(shown["view"])[0].callback(it)
    it2 = press(bot)
    await fill(
        it.response.send_modal.call_args.args[0],
        it2,
        six="2",
        **{"deck": "A", "opponent": "B", "seven": "6", "five": "1"},
    )
    assert "### Next: your decklist" in text_of(it2.edit_original_response.call_args.kwargs["view"])


async def test_a_first_page_left_open_changes_both_boards(bot):
    await start(bot, press(bot), swaps=SWAPS)
    it = press(bot)
    form = form_for("first", bot.store.get(1))
    await fill(form, it, deck="A", opponent="B", seven="2", six="1", five="0")
    assert "Preboard" in rows(it.edit_original_response.call_args.kwargs["view"])
    s = bot.store.get(1)
    assert s.pre == s.post == HandCounts(3, 1)


@pytest.mark.parametrize("six", ["0", "", "two"])  # a bad number is replaced by 0, as it was
async def test_a_new_name_on_the_first_page_keeps_the_postboard_hands(bot, six):
    await start(bot, press(bot), swaps=SWAPS)
    await fill(form_for("post", bot.store.get(1)), press(bot), seven="2", six="1", five="")
    sizes = {"seven": "8", "six": six, "five": ""}
    await fill(form_for("first", bot.store.get(1)), press(bot), deck="New", opponent="C", **sizes)
    s = bot.store.get(1)
    assert (s.deck_name, s.opponent) == ("New", "C")
    assert (s.pre, s.post) == (HandCounts(8), HandCounts(3, 1))
    sizes = {"seven": "4", "six": "1", "five": ""}
    await fill(form_for("first", s), press(bot), deck="New", opponent="C", **sizes)
    s = bot.store.get(1)
    assert s.pre == s.post == HandCounts(5, 1)


async def test_a_name_from_an_old_first_page_keeps_the_postboard_hands(bot):
    await start(bot, press(bot), swaps=SWAPS)
    form = form_for("first", bot.store.get(1))  # open while the panel is used
    for board, seven in (("pre", "5"), ("post", "3")):
        await fill(form_for(board, bot.store.get(1)), press(bot), seven=seven, six="", five="")
    await fill(form, press(bot), deck="New", opponent="C", seven="8", six="0", five="0")
    s = bot.store.get(1)
    assert (s.deck_name, s.pre, s.post) == ("New", HandCounts(5), HandCounts(3))


async def test_a_new_name_keeps_having_no_preboard_hands(bot):
    await start(bot, press(bot), swaps=SWAPS)
    for board, seven in (("pre", "0"), ("post", "3")):
        await fill(form_for(board, bot.store.get(1)), press(bot), seven=seven, six="", five="")
    it = press(bot)
    form = form_for("first", bot.store.get(1))
    await fill(form, it, deck="New", opponent="C", seven="0", six="", five="0")
    assert "Preboard" in rows(it.edit_original_response.call_args.kwargs["view"])
    s = bot.store.get(1)
    assert (s.deck_name, s.pre, s.post) == ("New", HandCounts(0), HandCounts(3))


async def test_an_unfinished_first_page_can_be_cancelled_but_not_by_others(bot):
    await fill(NewSetForm(), press(bot), deck="A", opponent="B", seven="8", six="", five="")
    it = press(bot, user_id=501)
    await button("second", 1).callback(it)
    assert "expired" in said(it)
    form = form_for("second", bot.store.get(1))
    await button("cancel", 1).callback(press(bot))
    assert bot.store.get(1) is None
    it = press(bot)
    await fill(form, it, cards=DECK, swaps="")
    assert "expired" in said(it)


async def test_nothing_is_created_before_the_second_page(bot):
    await fill(NewSetForm(), press(bot), deck="A", opponent="B", seven="8", six="", five="")
    it = press(bot)
    await button("create", 1).callback(it)
    assert "### Next: your decklist" in text_of(it.edit_original_response.call_args.kwargs["view"])
    assert bot.store.get(1).status == "draft"


async def test_mistakes_on_the_second_page_are_shown_on_the_panel(bot):
    shown = await start(bot, press(bot), cards="https://moxfield.com/decks/x", swaps=SWAPS)
    shown_fields = rows(shown["view"])
    assert shown_fields["Deck"] == "Needs fixing" and "Kept" in shown_fields["Sideboarding"]
    assert shown_fields["⛔ Fix before posting"].count("- ") == 1  # only the link
    shown = await start(bot, press(bot), swaps="9 Plains\n6 Get Lost")
    assert "only 15 cards" in rows(shown["view"])["⛔ Fix before posting"]
    assert create_disabled(shown["view"])
    shown = await start(bot, press(bot), swaps=SWAPS, seven="16")
    assert "32 hands is too many" in rows(shown["view"])["⛔ Fix before posting"]
    assert create_disabled(shown["view"])


async def test_a_bad_paste_is_kept_and_can_be_fixed(bot):
    shown = await start(bot, press(bot), cards="https://moxfield.com/decks/x")
    assert "That's a link" in rows(shown["view"])["⛔ Fix before posting"]
    assert create_disabled(shown["view"])
    it = press(bot)
    await fill(form_for("deck", bot.store.get(1)), it, cards=DECK)
    shown = it.edit_original_response.call_args.kwargs
    assert "⛔ Fix before posting" not in rows(shown["view"])
    assert not create_disabled(shown["view"])


def create_disabled(view):
    return next(i.item.disabled for i in parts(view) if "create" in i.custom_id)


async def test_sideboarding_turns_postboard_hands_on_and_off(bot):
    s = draft(bot, pre_total=6, pre_six=2)
    await fill(form_for("board", s), press(bot), cards=SWAPS)
    assert bot.store.get(s.id).post == HandCounts(6, 2)  # the same as preboard
    await fill(form_for("post", bot.store.get(s.id)), press(bot), seven="13", six="3", five="")
    assert bot.store.get(s.id).post.describe() == "16 hands: 13 at 7, 3 at 6"
    await fill(
        form_for("board", bot.store.get(s.id)), press(bot), cards="-1 Get Lost\n+1 Seam Rip "
    )
    assert bot.store.get(s.id).post_total == 16  # editing keeps the count
    await fill(form_for("board", bot.store.get(s.id)), press(bot), cards="")
    assert bot.store.get(s.id).post_total == 0


def texts(form):
    return [c["content"] for c in form.to_dict()["components"] if c["type"] == 10]


async def test_the_sideboarding_form_shows_the_matchup_and_the_deck(bot):
    form = form_for("board", draft(bot, deck_name="UW *Momo*", opponent="GW_Offense_"))
    # The box has to be first: with anything above it, Discord doesn't put the cursor in it.
    assert [c["type"] for c in form.to_dict()["components"]] == [18, 10]  # box, text
    assert form.cards.description == "UW *Momo* v GW_Offense_"
    (cards,) = texts(form)
    assert cards == (  # nothing is known about the cards, so they aren't split
        "**Main deck (60)**\n```\n"
        "1 Get Lost         52 Plains\n"
        "4 Momo, Friendly…  3 Practiced Offe…\n"
        "```\n**Sideboard (3)**\n```\n"
        "1 Practiced Offe…  2 Seam Rip\n"
        "```"
    )


async def test_the_sideboarding_form_has_spells_and_lands_in_columns(bot):
    bot.store.save_cards({"plains": (True, False, ""), "get lost": None}, 0)
    expected = (
        "**Main deck (60)**\n```\n"
        "Spells (8)         Lands (52)\n"
        "1 Get Lost         52 Plains\n"  # an unknown card is with the spells
        "4 Momo, Friendly…\n"
        "3 Practiced Offe…\n"
        "```"
    )
    s, it = draft(bot), press(bot)
    await button("board", s.id).callback(it)
    (cards,) = texts(it.response.send_modal.call_args.args[0])
    assert cards.startswith(expected)
    it, _ = await ask_more(bot, await preboard_only(bot), "post", "1")
    (cards,) = texts(await board_form(bot, it))
    assert cards.startswith(expected)
    bot.closer.stop()


@pytest.mark.parametrize("deck", ["https://moxfield.com/decks/x", "nothing here"])
async def test_without_a_readable_deck_the_form_only_shows_the_matchup(bot, deck):
    form = form_for("board", draft(bot, deck=deck))
    assert texts(form) == [] and form.cards.description == "UW Momo v GW Offense"


async def test_a_long_deck_is_cut_in_the_sideboarding_form(bot):
    main = "\n".join(f"1 *_~ Long Card Name {i} ~_*" for i in range(90))
    side = "\n".join(f"2 *_~ Other Card {i} ~_*" for i in range(90))
    long = {"deck_name": "*" * 60, "opponent": "_" * 60}
    form = form_for("board", draft(bot, deck=f"{main}\nSideboard\n{side}", **long))
    assert len(form.cards.description) == 100  # Discord's limit
    (cards,) = texts(form)
    assert len(cards) <= 3000
    main, side = cards.split("\n**Sideboard")
    assert "1 *_~ Long Card…" in main  # code blocks show formatting characters as they are
    shown = main.count("1 *_~ Long")
    assert 0 < shown < 90 and main.endswith(f"```\n…and {90 - shown} more, not shown")
    shown = side.count("2 *_~ Other")
    assert 0 < shown < 90 and side.endswith(f"```\n…and {180 - 2 * shown} more, not shown")


@pytest.mark.parametrize("lands_known", [False, True])
def test_a_list_for_a_form_keeps_to_its_room(lands_known):
    deck = read_decklist("\n".join(f"1 Card {i:03} with a long name" for i in range(250)))
    lands = {card_key(c.name): True for c in deck.main[:20]} if lands_known else {}
    text = form_list(deck, lands, 1500)
    shown = text.count(" Card ")
    assert 0 < shown < 250 and text.endswith(f"…and {250 - shown} more, not shown")
    assert len(text) <= 1500
    assert all(len(line) <= FORM_LINE for line in text.splitlines())


async def test_more_hands_ask_for_sideboarding_in_the_same_form_as_the_panel(bot):
    s = draft(bot)
    assert len(MoreForm(s).to_dict()["components"]) == 4  # no box for sideboarding
    mine, panels = MoreSideboardingForm(s, {}, HandCounts(3)), form_for("board", s)
    assert mine.title == panels.title == "Sideboarding"
    for ours, theirs in zip(mine.children, panels.children, strict=True):
        ours, theirs = ours.to_component_dict(), theirs.to_component_dict()
        for part in (ours, theirs):
            part.get("component", {}).pop("custom_id", None)  # random
        assert ours == theirs


async def test_sideboarding_without_preboard_hands_still_gives_postboard_hands(bot):
    s = draft(bot, pre_total=0)
    await fill(form_for("board", s), press(bot), cards=SWAPS)
    assert bot.store.get(s.id).post == HandCounts(8)


async def test_a_short_postboard_list_from_an_older_version_cannot_get_more_hands(bot):
    set_id, _ = await created(bot)
    await bot.poster.post(set_id)
    bot.store.update(set_id, board_text="9 Plains\n6 Get Lost")
    it, confirm = await ask_more(bot, set_id, "post", "1")
    assert confirm is None and "Start a new set" in said(it) and "Type the cards" not in said(it)
    bot.closer.stop()


async def test_bad_numbers_are_refused_and_nothing_changes(bot):
    s = draft(bot)
    it = press(bot)
    await fill(form_for("pre", s), it, seven="2", six="-2", five="1")
    assert "can't be negative" in said(it)
    it = press(bot)
    await fill(form_for("names", s), it, time="soon")
    assert "3 days" in said(it)
    assert bot.store.get(s.id) == s


async def test_the_default_thread_name_follows_the_deck_names(bot):
    s = draft(bot)
    await fill(form_for("names", s), press(bot), opponent="Mono Red", thread=name_for(s))
    s = bot.store.get(s.id)
    assert name_for(s).startswith("UW Momo v Mono Red - 20")
    await fill(form_for("names", s), press(bot), thread="Testing", time="12h")
    s = bot.store.get(s.id)
    assert (name_for(s), s.vote_hours) == ("Testing", 12)
    await fill(form_for("names", s), press(bot), opponent="Dimir", thread="Testing")
    assert name_for(bot.store.get(s.id)) == "Testing"


async def test_play_or_draw_is_a_menu_that_shows_the_choice(bot):
    s = draft(bot)
    picker = TurnsPicker(s.id)
    picker.item._values = ["play"]
    it = press(bot)
    await picker.callback(it)
    view = it.edit_original_response.call_args.kwargs["view"]
    menu = next(i.item for i in parts(view) if "turns" in i.custom_id)
    assert [o.label for o in menu.options if o.default] == ["Play / draw: always on the play"]
    await button("create", s.id).callback(press(bot))
    assert all(p.hand.on_play for p in bot.store.unsent(s.id) if p.hand)


async def test_names_that_were_filled_in_are_listed(bot):
    s = draft(bot, board_text="-1 Momo\n+1 Seam")
    view = render(bot, s, press(bot).user)
    assert rows(view)["Names I filled in"] == "Momo → Momo, Friendly Flier\nSeam → Seam Rip"
    many = Postboard(filled_in=[(f"Short {i}", f"A long name for a card {i}") for i in range(60)])
    text = panel.filled_in_text(many, 1000)
    assert len(text) <= 1000 and text.endswith("more, not shown")
    hidden = int(text.split("…and ")[1].split()[0])
    assert text.count("→") + hidden == 60


async def test_unknown_cards_are_pointed_out(bot, monkeypatch):
    monkeypatch.setattr("bot.cards.GAP_S", 0)
    s = draft(bot, deck="59 Plains\n1 Typo Card")
    it = press(bot)
    await panel.refresh(it, s.id)
    notes = rows(it.edit_original_response.call_args.kwargs["view"])["⚠️ Please check"]
    assert "Typo Card" in notes


async def test_permissions_of_the_bot_and_the_person(bot):
    s = draft(bot)
    member = press(bot).user
    some = discord.Permissions(view_channel=True, send_messages=True)
    bot.channel.perms["me"] = some
    problem = rows(render(bot, s, member))["⛔ Fix before posting"]
    assert "Create Public Threads" in problem and "Send Messages," not in problem
    bot.channel.perms = {"me": discord.Permissions.all_channel(), OWNER: some}
    assert "You can't create threads" in rows(render(bot, s, member))["⛔ Fix before posting"]
    await button("create", s.id).callback(press(bot))
    assert bot.store.get(s.id).status == "draft"


async def test_only_the_owner_and_only_while_a_draft(bot):
    s = draft(bot)
    it = press(bot, user_id=501)
    await button("cancel", s.id).callback(it)
    assert "expired" in said(it) and bot.store.get(s.id)
    await button("create", s.id).callback(press(bot))
    it = press(bot)
    await button("create", s.id).callback(it)
    assert "already been created" in said(it)
    assert bot.poster.queue.qsize() == 1


async def test_cancel_deletes_the_draft(bot):
    s = draft(bot)
    await button("cancel", s.id).callback(press(bot))
    assert bot.store.get(s.id) is None


async def test_a_setup_that_expires_while_its_panel_is_redrawn_says_so(bot):
    s, it = draft(bot), press(bot)
    answer = it.response.defer.side_effect

    def expire(*args, **kwargs):
        answer()
        bot.store.delete_draft(s.id)

    it.response.defer.side_effect = expire
    await panel.refresh(it, s.id)
    assert "expired" in said(it)
    it.edit_original_response.assert_not_called()


def test_old_drafts_are_deleted_but_not_sets(bot):
    s = draft(bot)
    assert bot.store.delete_old_drafts(s.created_at) == 0
    assert bot.store.delete_old_drafts(s.created_at + 1) == 1


# ----------------------------------------------------------------------------------- posting


async def test_everything_is_posted_in_order_and_quietly(bot):
    set_id, it = await created(bot)
    await bot.poster.post(set_id)
    thread = bot.channel.threads[0]
    kinds = [t.split(" Hand")[0].split(" (6")[0] for t in thread.titles]
    assert kinds[0] == "UW Momo v GW Offense"
    assert [k.split("(")[-1] for k in kinds[1:]] == [
        "Preboard list", "Pre)", "Pre)", "Pre)", "Postboard list", "Post)", "Post)",
        "That's every hand",
    ]  # fmt: skip
    assert all(m.kw["silent"] is True and "content" not in m.kw for m in thread.messages)
    assert sum("view" in m.kw for m in thread.messages) == 6
    assert bot.channel.made_with["auto_archive_duration"] == 10080
    s = bot.store.get(set_id)
    assert (s.status, s.thread_id) == ("voting", thread.id) and not bot.store.unsent(set_id)
    assert it.response.edit_message.call_args.kwargs["content"] is None
    assert text_of(it.response.edit_message.call_args.kwargs["view"]) == "Creating the thread…"
    told = [c.kwargs for c in it.edit_original_response.call_args_list]
    assert [text_of(new["view"]) for new in told] == [
        f"Posting the hands in <#{thread.id}>…",
        f"Done: <#{thread.id}>",
    ]
    assert all(new["content"] is new["embed"] is None for new in told)


async def test_hands_list_lands_first_and_match_their_size(bot):
    set_id, _ = await created(bot)
    await bot.poster.post(set_id)
    colors = {"7": 0x78B159, "6": 0xFDCB58, "5": 0xDD2E44}
    for m in bot.channel.threads[0].messages:
        if not m.embeds:
            box = m.kw["view"].to_components()[0]
            cards = [card["label"] for card in box["components"][1]["items"]]
            assert len(cards) == 7
            assert cards == sorted(cards, key=lambda c: c != "Plains")
            assert box["accent_color"] == colors[title_of(m)[2]]


@pytest.mark.parametrize("n", [1, 2, 4, 9])
async def test_a_crash_after_sending_does_not_post_twice(bot, n):
    set_id, _ = await created(bot)
    original = bot.channel.create_thread.side_effect

    async def losing(**kw):
        thread = await original(**kw)
        thread.lose_reply_at = n
        return thread

    bot.channel.create_thread.side_effect = losing
    with pytest.raises(KeyboardInterrupt):
        await bot.poster.post(set_id)
    await Poster(bot).post(set_id)
    titles = bot.channel.threads[0].titles
    assert len(titles) == len(set(titles)) == 9
    assert len(bot.channel.threads) == 1 and bot.store.get(set_id).status == "voting"


async def test_a_crash_before_the_thread_was_saved_reuses_it(bot):
    set_id, _ = await created(bot)
    await bot.channel.create_thread(name=bot.store.get(set_id).thread_name)
    await bot.poster.post(set_id)
    assert len(bot.channel.threads) == 1


async def test_a_second_set_with_the_same_name_gets_its_own_thread(bot):
    for _ in range(2):
        set_id, _ = await created(bot)
        await bot.poster.post(set_id)
    assert len(bot.channel.threads) == 2


async def panel_name(bot, set_id, kind="thread"):
    it = press(bot)
    await button("check", set_id).callback(it)
    text = rows(it.edit_original_response.call_args.kwargs["view"])[f"Names, {kind} and time"]
    return text.split("\n")[0].removeprefix(f"{kind.capitalize()}: ")


async def test_a_used_name_gets_a_number_on_the_panel_and_the_thread(bot):
    first, _ = await created(bot)
    name = bot.store.get(first).thread_name
    second = draft(bot)
    assert await panel_name(bot, second.id) == f"{name} (2)"  # before the thread is there
    await bot.poster.post(first)
    await button("create", second.id).callback(press(bot))
    await bot.poster.post(second.id)
    assert [t.name for t in bot.channel.threads] == [name, f"{name} (2)"]
    bot.channel.threads.clear()  # Discord doesn't list archived threads
    assert await panel_name(bot, draft(bot).id) == f"{name} (3)"
    assert await panel_name(bot, draft(bot, opponent="Mono Red").id) == name_for(
        draft(bot, opponent="Mono Red")
    )
    # Another channel has its own names, but there too someone else's post counts.
    s = draft(bot, channel_id=bot.forum.id)
    assert await panel_name(bot, s.id, "post") == name
    forum_post(bot, name)
    assert await panel_name(bot, s.id, "post") == f"{name} (2)"


async def test_a_typed_name_never_gets_a_number(bot):
    for _ in range(2):
        set_id, _ = await created(bot, thread_name="Testing")
        await bot.poster.post(set_id)
    assert [t.name for t in bot.channel.threads] == ["Testing", "Testing"]


async def test_an_untouched_numbered_name_still_follows_the_deck_names(bot):
    await created(bot)
    s, it = draft(bot), press(bot)
    await button("names", s.id).callback(it)
    form = it.response.send_modal.call_args.args[0]
    assert form.shown.endswith(" (2)")
    await fill(form, press(bot), opponent="Mono Red", thread=form.shown)
    assert bot.store.get(s.id).thread_name is None


async def test_after_a_crash_each_set_finds_its_own_thread(bot):
    first, _ = await created(bot)
    second, _ = await created(bot)
    names = [bot.store.get(i).thread_name for i in (first, second)]
    lost = await bot.channel.create_thread(name=names[1])  # made, but never saved
    await bot.poster.post(first)
    await bot.poster.post(second)
    assert bot.store.get(second).thread_id == lost.id != bot.store.get(first).thread_id
    assert sorted(t.name for t in bot.channel.threads) == sorted(names)


async def test_hands_in_an_existing_post_do_not_use_up_a_name(bot):
    s = draft(bot, channel_id=bot.forum.id, thread_id=forum_post(bot).id, pre_total=1)
    await button("create", s.id).callback(press(bot))
    assert bot.store.thread_names(bot.forum.id) == set()


async def failing(bot, exc):
    set_id, it = await created(bot)
    original = bot.channel.create_thread.side_effect

    async def broken(**kw):
        thread = await original(**kw)
        thread.fail[3] = exc
        return thread

    bot.channel.create_thread.side_effect = broken
    await bot.poster.post(set_id)
    return set_id, it


async def test_lost_permission_pauses_and_resume_goes_on(bot):
    set_id, it = await failing(bot, error(discord.Forbidden, 403))
    assert bot.store.get(set_id).status == "paused"
    told = it.edit_original_response.call_args.kwargs
    assert told["content"] is told["embed"] is None and "press Resume" in text_of(told["view"])
    assert labels(told["view"]) == ["Resume"]
    bot.channel.perms[501] = discord.Permissions(view_channel=True)
    other = press(bot, user_id=501)
    await ResumeButton(set_id).callback(other)
    assert "have permission" in said(other)
    it = press(bot)
    it.message.flags = discord.MessageFlags(components_v2=True)  # the setup message
    await ResumeButton(set_id).callback(it)
    assert text_of(it.response.edit_message.call_args.kwargs["view"]) == "Resuming…"
    await bot.poster.post(set_id)
    assert len(bot.channel.threads[0].messages) == 9
    assert "Done: " in text_of(it.edit_original_response.call_args.kwargs["view"])


async def test_resume_on_a_normal_message_stays_normal(bot):
    """Such as the one that is sent by DM."""
    set_id, _ = await failing(bot, error(discord.Forbidden, 403))
    it = press(bot)
    await ResumeButton(set_id).callback(it)
    new = {"embed": None, "view": None}
    it.response.edit_message.assert_called_once_with(content="Resuming…", **new)
    await bot.poster.post(set_id)
    done = f"Done: <#{bot.channel.threads[0].id}>"
    it.edit_original_response.assert_called_once_with(content=done, **new)


async def test_a_deleted_thread_ends_the_set(bot):
    set_id, _ = await failing(bot, error(discord.NotFound, 404))
    assert bot.store.get(set_id) is None


async def test_network_problems_are_retried_for_as_long_as_it_takes(bot, monkeypatch):
    set_id, _ = await failing(bot, aiohttp.ClientConnectionError())
    thread, waits = bot.channel.threads[0], []
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "call_later", lambda wait, f, *args: waits.append((wait, f, args)))
    for _ in range(20):
        thread.fail[len(thread.messages)] = OSError()
        await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "posting"
    assert waits[0][0] == 60 and waits[-1] == (600, bot.poster.add, (set_id,))
    monkeypatch.undo()
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "voting"


async def test_the_owner_gets_a_dm_when_the_panel_is_gone(bot):
    set_id, it = await created(bot)
    it.edit_original_response.side_effect = error(discord.NotFound, 404)
    bot.channel.create_thread.side_effect = error(discord.Forbidden, 403)
    await bot.poster.post(set_id)
    assert "not allowed" in bot.dms.call_args.args[0]
    assert bot.dms.call_args.kwargs["silent"] is True
    assert bot.store.get(set_id).status == "paused"
    view = bot.dms.call_args.kwargs["view"]
    assert labels(view) == ["Resume"] and isinstance(view, discord.ui.View)


async def test_a_network_error_while_telling_the_owner_is_harmless(bot):
    set_id, it = await created(bot)
    it.edit_original_response.side_effect = aiohttp.ClientConnectionError()
    bot.fetch_user.side_effect = aiohttp.ClientConnectionError()
    bot.channel.create_thread.side_effect = error(discord.Forbidden, 403)
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "paused"


async def test_the_queue_takes_up_unfinished_sets_and_survives_errors(bot):
    first, _ = await created(bot)
    second, _ = await created(bot)
    poster = Poster(bot)  # as after a restart
    real, calls = poster._post, []

    async def flaky(s):
        calls.append(s.id)
        if s.id == first:
            raise RuntimeError("bug")
        await real(s)
        done.set()

    done = asyncio.Event()
    poster._post = flaky
    poster.start()
    await asyncio.wait_for(done.wait(), 5)
    await poster.stop()
    assert calls == [first, second]
    assert bot.store.get(first).status == "paused"
    assert bot.store.get(second).status == "voting"


# ------------------------------------------------------------------------------------ voting


async def voting(bot):
    set_id, _ = await created(bot)
    hand = next(p.hand_id for p in bot.store.unsent(set_id) if p.hand_id)
    await bot.poster.post(set_id)
    return set_id, hand, bot.store.get(set_id).thread_id


class HandMessage:
    """One hand's message, changed by whoever presses its buttons. In the older format, which hands
    posted before the new one keep. `tests/test_hand.py` has the new one."""

    def __init__(self, bot, thread_id):
        self.bot, self.thread_id = bot, thread_id
        self.embed, self.view = discord.Embed(title="A hand", description="- Opt", color=5), None

    async def press(self, button, user):
        it = press(self.bot, user_id=user, channel_id=self.thread_id)
        rows = [SimpleNamespace(children=self.view.children)] if self.view else []
        it.message.embeds, it.message.components = [copy.deepcopy(self.embed)], rows
        await button.callback(it)
        it.response.edit_message.assert_not_called()
        if call := it.edit_original_response.call_args:
            assert set(call.kwargs) == {"embed", "view"}
            self.embed, self.view = call.kwargs["embed"], call.kwargs["view"]
            assert (self.embed.title, self.embed.description) == ("A hand", "- Opt")
            assert self.embed.color.value == 5
        return it

    @property
    def toggle(self):
        return self.view.children[-1]


async def test_voting_shows_who_has_voted_on_the_hand_but_not_how(bot):
    set_id, hand, thread = await voting(bot)
    message = HandMessage(bot, thread)
    it = await message.press(VoteButton(hand, True), 2)
    assert message.embed.footer.text == "Voted (1): User 2" and not message.embed.fields
    it.response.send_message.assert_not_called()  # nothing is added to the thread
    it.followup.send.assert_not_called()
    await message.press(VoteButton(hand, False), 1)
    assert message.embed.footer.text == "Voted (2): User 1, User 2"

    it = await message.press(VoteButton(hand, True), 1)
    assert said(it) == "Changed your vote to **Keep**."
    assert message.embed.footer.text == "Voted (2): User 1, User 2"
    it = await message.press(VoteButton(hand, True), 1)
    assert said(it) == "Your vote is already **Keep**."
    assert bot.store.results(set_id)[0].votes.keep == 2


async def test_votes_can_be_shown_on_the_hand_and_stay_up_to_date(bot):
    set_id, hand, thread = await voting(bot)
    message = HandMessage(bot, thread)
    await message.press(VoteButton(hand, True), 1)
    await message.press(VoteButton(hand, False), 2)
    assert message.toggle.item.label == "Show everyone"
    await message.press(message.toggle, 3)

    def shown():
        return fields(message.embed)

    assert shown() == {"Keep (1)": "User 1", "Mulligan (1)": "User 2"}
    assert message.embed.footer.text is None and message.toggle.item.label == "Hide votes"
    it = await message.press(VoteButton(hand, True), 2)  # a change shows at once
    assert shown() == {"Keep (2)": "User 1\nUser 2", "Mulligan (0)": "Nobody"}
    it.followup.send.assert_not_called()

    bot.closer.end(set_id)  # and it still works when voting has ended
    await message.press(message.toggle, 1)
    assert not message.embed.fields and message.embed.footer.text == "Voted (2): User 1, User 2"
    await message.press(ShowVotesButton(hand, True), 1)
    assert shown()["Keep (2)"] == "User 1\nUser 2"
    await message.press(ShowVotesButton(hand, True), 2)  # pressed by two people at once
    assert shown()["Keep (2)"] == "User 1\nUser 2"


async def test_votes_can_be_shown_and_hidden_before_anyone_votes(bot):
    _, hand, thread = await voting(bot)
    message = HandMessage(bot, thread)
    await message.press(ShowVotesButton(hand, True), 1)
    assert fields(message.embed) == {"Keep (0)": "Nobody", "Mulligan (0)": "Nobody"}
    await message.press(message.toggle, 1)
    assert not message.embed.fields and message.toggle.item.label == "Show everyone"


async def test_changing_a_shown_vote_twice_quickly_ends_with_the_last_one(bot):
    _, hand, thread = await voting(bot)
    message = HandMessage(bot, thread)
    await message.press(VoteButton(hand, True), 1)
    await message.press(message.toggle, 1)
    as_pressed, on_discord = copy.deepcopy(message.embed), []

    async def cast(keep):
        it = press(bot, user_id=1, channel_id=thread)
        it.message.embeds = [copy.deepcopy(as_pressed)]

        async def edit(*, embed, view):
            await asyncio.sleep(0.01)
            on_discord.append(fields(embed))

        it.edit_original_response = edit
        await VoteButton(hand, keep).callback(it)

    first = asyncio.create_task(cast(False))
    await asyncio.sleep(0.002)
    await asyncio.gather(first, cast(True))
    assert on_discord[-1] == {"Keep (1)": "User 1", "Mulligan (0)": "Nobody"}


@pytest.mark.parametrize("failure", ["refused", "stuck"])
async def test_after_a_failed_edit_the_next_in_line_shows_everyone(bot, monkeypatch, failure):
    monkeypatch.setattr(voting_module, "_EDIT_TIMEOUT_S", 0.03)
    _, hand, thread = await voting(bot)
    shown, its = [], [press(bot, user_id=user, channel_id=thread) for user in range(1, 5)]

    async def bad(**kwargs):
        await asyncio.sleep(0.01 if failure == "refused" else 5)
        raise error(discord.HTTPException, 400)

    async def good(*, embed, view):
        shown.append(embed.footer.text)

    for i, it in enumerate(its):
        it.edit_original_response = good if i else bad
    await asyncio.gather(*(VoteButton(hand, True).callback(it) for it in its))
    assert shown == ["Voted (4): User 1, User 2, User 3, User 4"]
    assert said(its[0]).startswith("Saved your vote")
    for it in its[1:]:
        it.followup.send.assert_not_called()


async def test_votes_that_could_not_be_shown_stay_hidden(bot):
    _, hand, thread = await voting(bot)
    it = press(bot, user_id=1, channel_id=thread)
    it.edit_original_response.side_effect = error(discord.HTTPException, 400)
    await ShowVotesButton(hand, True).callback(it)
    assert "can't change this hand" in said(it) and not bot.store.votes_shown(hand)


async def test_peeking_is_private_and_changes_nothing(bot):
    _, hand, thread = await voting(bot)
    message = HandMessage(bot, thread)
    await message.press(VoteButton(hand, True), 1)
    await message.press(VoteButton(hand, False), 2)
    peek = message.view.children[2]
    assert peek.item.label == "Peek"
    it = await message.press(peek, 3)
    title, _, votes = peeked(it).split("\n", 2)
    assert title == "**(Pre) Hand 01** · 7 cards"
    assert votes == "\n**Keep (1)**\nUser 1\n\n**Mulligan (1)**\nUser 2"
    it.response.send_message.assert_not_called()  # it would be at the bottom of the thread
    it.edit_original_response.assert_not_called()
    assert not bot.store.votes_shown(hand) and not message.embed.fields
    await message.press(message.toggle, 3)  # once everyone sees them, there is nothing to peek at
    assert [i.item.label for i in message.view.children] == ["Keep", "Mulligan", "Hide votes"]
    it = press(bot, channel_id=thread + 1)
    await PeekButton(hand).callback(it)
    assert "don't have this hand" in said(it)


async def test_pressing_submit_only_closes_the_votes(bot):
    _, hand, thread = await voting(bot)
    it = press(bot, channel_id=thread)
    await PeekButton(hand).callback(it)
    assert peeked(it).endswith("\n\n**Keep (0)**\nNobody\n\n**Mulligan (0)**\nNobody")
    submit = press(bot, channel_id=thread)
    await it.response.send_modal.call_args.args[0].on_submit(submit)
    submit.response.defer.assert_called_once_with()
    submit.response.send_message.assert_not_called()
    submit.followup.send.assert_not_called()


async def test_many_voters_with_long_names_fit_in_the_pop_up(bot):
    _, hand, thread = await voting(bot)
    for user in range(400):
        bot.store.vote(hand, user, "*" * 28 + f"{user:04d}", user % 2 == 0, 1)
    it = press(bot, channel_id=thread)
    await PeekButton(hand).callback(it)
    text = peeked(it)
    assert "**Keep (200)**" in text and "**Mulligan (200)**" in text
    assert text.count("\n…and ") == 2
    assert "\\*" * 28 + "0000" in text  # names can't add formatting


async def test_a_hand_posted_before_the_button_existed_gets_it(bot):
    _, hand, thread = await voting(bot)
    message = HandMessage(bot, thread)
    bot.store.vote(hand, 1, "User 1", True, 1)
    message.embed.set_footer(text="Voted (1): User 1")
    await message.press(VoteButton(hand, True), 1)
    assert message.toggle.item.label == "Show everyone"


async def test_showing_votes_only_works_in_the_hands_thread(bot):
    _, hand, thread = await voting(bot)
    it = press(bot, channel_id=thread + 1)
    await ShowVotesButton(hand, True).callback(it)
    assert "don't have this hand" in said(it) and not bot.store.votes_shown(hand)


async def test_many_voters_with_long_names_fit_on_a_hand(bot):
    _, hand, thread = await voting(bot)
    for user in range(200):
        bot.store.vote(hand, user, "*" * 28 + f"{user:04d}", user % 2 == 0, 1)
    message = HandMessage(bot, thread)
    await message.press(ShowVotesButton(hand, True), 1)
    check_embed(message.embed)
    await message.press(ShowVotesButton(hand, False), 1)
    assert len(message.embed.footer.text) <= 2048


async def test_a_rush_of_votes_is_saved_at_once_and_ends_with_everyone_shown(bot):
    _, hand, thread = await voting(bot)
    shown, release = [], asyncio.Event()

    async def cast(user):
        it = press(bot, user_id=user, channel_id=thread)

        async def edit(*, embed, view):
            await release.wait()  # Discord is slow
            shown.append(embed.footer.text)

        it.edit_original_response = edit
        await VoteButton(hand, True).callback(it)
        it.response.defer.assert_called_once()

    votes = asyncio.gather(*(cast(user) for user in range(1, 16)))
    await asyncio.sleep(0.02)
    assert bot.store.results(1)[0].votes.keep == 15  # nobody waits for someone else's edit
    release.set()
    await votes
    assert shown[-1].startswith("Voted (15): ") and len(shown) <= 2
    assert not voting_module._updates


async def test_the_order_of_names_gives_nothing_away(bot):
    _, hand, thread = await voting(bot)
    for when, (user, name, keep) in enumerate(
        [(1, "Cy", True), (2, "Ann", False), (3, "Di", True), (4, "Bob", False), (5, "a\nb", True)]
    ):
        bot.store.vote(hand, user, name, keep, 10 - when)
    message = HandMessage(bot, thread)
    await message.press(ShowVotesButton(hand, False), 9)
    assert message.embed.footer.text == "Voted (5): a b, Ann, Bob, Cy, Di"


@pytest.mark.parametrize("broken", ["edit", "embed"])
async def test_a_vote_that_cannot_be_shown_is_still_saved_and_says_so(bot, broken):
    set_id, hand, thread = await voting(bot)
    it = press(bot, user_id=1, channel_id=thread)
    if broken == "edit":
        it.edit_original_response.side_effect = error(discord.HTTPException, 400)
    else:
        it.message.embeds = []
    await VoteButton(hand, True).callback(it)
    assert said(it).startswith("Saved your vote: **Keep**")
    assert bot.store.results(set_id)[0].votes.keep == 1
    del it  # the fake error in here holds on to everything it passed through
    gc.collect()
    assert not voting_module._updates


def test_a_list_that_is_too_long_stops_after_a_whole_person():
    voters = ["Ann\n⬇️ Opt", "Bob\n⬇️ Opt", "Cy\n⬇️ Opt"]
    whole = "\n".join(voters)
    assert voting_module._fit(voters, len(whole)) == whole
    assert voting_module._fit(voters, len(whole) - 1) == "Ann\n⬇️ Opt\n…and 2 more"
    assert voting_module._fit([], 10) == "Nobody"


def test_a_long_list_of_voters_fits():
    line = voted_line(["x" * 32] * 100)
    assert len(line) == 2000 and line.startswith("Voted (100): ")


async def test_no_votes_after_the_end_or_from_another_thread(bot):
    set_id, hand, thread = await voting(bot)
    it = press(bot, channel_id=thread + 1)
    await VoteButton(hand, True).callback(it)
    assert "don't have this hand" in said(it)
    bot.store.update(set_id, ends_at=int(time.time()))
    it = press(bot, channel_id=thread)
    await VoteButton(hand, True).callback(it)
    assert said(it) == "Voting has ended."
    assert bot.conn.execute("SELECT COUNT(*) FROM votes").fetchone()[0] == 0


async def test_a_bug_in_a_button_is_reported_to_the_user(bot):
    it = press(bot)
    bot.store.set_of_hand = MagicMock(side_effect=RuntimeError)
    await VoteButton(1, True).callback(it)
    assert "Something went wrong" in said(it)


# ---------------------------------------------------------------- when Discord or the disk fails


async def test_a_failed_reply_to_create_or_resume_does_not_strand_the_set(bot):
    s = draft(bot)
    it = press(bot)
    it.response.edit_message.side_effect = error(discord.NotFound, 404)
    await button("create", s.id).callback(it)
    assert bot.poster.queue.get_nowait() == s.id
    bot.store.update(s.id, status="paused")
    await ResumeButton(s.id).callback(it)
    assert bot.poster.queue.get_nowait() == s.id


async def test_the_queue_survives_a_full_disk(bot):
    first, _ = await created(bot)
    poster, done = Poster(bot), asyncio.Event()
    real, change = poster._post, bot.store.change_status

    async def flaky(s):
        if s.id == first:
            raise RuntimeError
        await real(s)
        done.set()

    def full(set_id, *args):
        if set_id == first:
            raise sqlite3.OperationalError("database or disk is full")
        return change(set_id, *args)

    poster._post, bot.store.change_status = flaky, full
    poster.start()
    second, _ = await created(bot)
    poster.add(second)
    await asyncio.wait_for(done.wait(), 5)
    await poster.stop()


async def test_late_posting_still_gives_the_full_voting_time(bot):
    set_id, _ = await created(bot)
    bot.store.update(set_id, ends_at=int(time.time()) - 60)
    hand = next(p.hand_id for p in bot.store.unsent(set_id) if p.hand_id)
    await bot.poster.post(set_id)
    s = bot.store.get(set_id)
    assert s.ends_at - time.time() == pytest.approx(72 * 3600, abs=5)
    assert str(s.ends_at) in bot.channel.threads[0].messages[0].embeds[0].description
    it = press(bot, channel_id=s.thread_id)
    await VoteButton(hand, True).callback(it)
    assert it.edit_original_response.call_args.kwargs["embed"].footer.text.startswith("Voted")
    bot.closer.stop()


async def test_reconnecting_tries_paused_sets_again_but_tells_once(bot):
    set_id, it = await failing(bot, error(discord.Forbidden, 403))
    it.edit_original_response.reset_mock()
    poster = bot.poster
    poster.start()  # connected
    thread = bot.channel.threads[0]
    thread.fail[3] = error(discord.Forbidden, 403)
    await asyncio.sleep(0.05)
    assert bot.store.get(set_id).status == "paused"
    poster.start()  # connected again
    await asyncio.sleep(0.05)
    assert bot.store.get(set_id).status == "voting"
    told = [text_of(c.kwargs["view"]) for c in it.edit_original_response.call_args_list]
    assert not any("Resume" in text for text in told)
    await poster.stop()


async def test_announcement_channels_are_refused(bot):
    s = draft(bot)
    bot.channel.type = discord.ChannelType.news
    view = render(bot, s, press(bot).user)
    assert "text channel or a forum" in rows(view)["⛔ Fix before posting"]
    menu = next(i.item for i in parts(view) if isinstance(i, ChannelPicker))
    assert not menu.default_values


async def test_scryfall_being_down_is_mentioned(bot):
    s, it = draft(bot), press(bot)
    bot.cards._fetch.side_effect = aiohttp.ClientConnectionError()
    await panel.refresh(it, s.id)
    notes = rows(it.edit_original_response.call_args.kwargs["view"])["⚠️ Please check"]
    assert "couldn't reach Scryfall" in notes


async def test_nonces_fit_and_nothing_is_kept_for_finished_sets(bot):
    set_id, _ = await created(bot)
    await bot.poster.post(set_id)
    nonces = [m.kw["nonce"] for m in bot.channel.threads[0].messages]
    assert len(set(nonces)) == len(nonces)
    assert len(f"{2**63:x}-{10**8:x}") <= 25
    assert not bot.poster.panels and not bot.poster._timers and not bot.poster._retries


# ------------------------------------------------------------------------------ ending and summary


async def thread_press(bot, action, set_id, **who):
    it = press(bot, channel_id=bot.store.get(set_id).thread_id, **who)
    if who.pop("mod", None):
        it.permissions = discord.Permissions(manage_threads=True)
    ends = bot.store.get(set_id).ends_at if action == "endnow" else None
    await ThreadButton(action, set_id, ends).callback(it)
    return it


async def test_voting_ends_on_time_with_a_quiet_summary(bot):
    set_id, hand, thread_id = await voting(bot)
    for user, keep in ((1, True), (2, True), (3, False)):
        await VoteButton(hand, keep).callback(press(bot, user_id=user, channel_id=thread_id))
    bot.store.update(set_id, ends_at=int(time.time()))
    bot.closer.schedule()
    await asyncio.sleep(0.05)
    assert bot.store.get(set_id).status == "closing"
    await bot.poster.post(bot.poster.queue.get_nowait() and set_id)
    thread = bot.channel.threads[0]
    posts = thread.messages[9:]
    assert [m.embeds[0].title for m in posts] == [
        "Results: UW Momo v GW Offense",
        "Results: preboard",
        "Results: postboard",
    ]
    assert all(m.kw["silent"] is True for m in posts)
    overall = posts[0].embeds[0]
    assert overall.description == "**5 hands: 1 keep, 0 mulligan, 4 with no votes**"
    assert f"/{GUILD}/{thread_id}/1002): 2 keep, 1 mulligan" in fields(overall)["Closest votes"]
    assert "    2    1    Keep\n" in posts[1].embeds[0].description
    assert "Voting ended" in thread.messages[0].embeds[0].description
    assert bot.store.get(set_id).status == "closed" and bot.store.next_end() is None
    for message in posts:
        check_message(message)


async def test_votes_ended_while_the_bot_was_off_are_closed_at_start(bot):
    set_id, _, _ = await voting(bot)
    bot.closer.stop()
    bot.store.update(set_id, ends_at=1)
    closer = type(bot.closer)(bot)
    closer.schedule()
    await asyncio.sleep(0.05)
    assert bot.store.get(set_id).status == "closing"


async def test_a_crash_during_the_summary_goes_on_without_repeats(bot):
    set_id, _, _ = await voting(bot)
    bot.closer.end(set_id)
    thread = bot.channel.threads[0]
    thread.lose_reply_at = 11
    with pytest.raises(KeyboardInterrupt):
        await bot.poster.post(set_id)
    await Poster(bot).post(set_id)
    assert len(thread.messages) == 12 and bot.store.get(set_id).status == "closed"


async def test_a_summary_that_was_paused_resumes_as_a_summary(bot):
    set_id, hand, thread_id = await voting(bot)
    bot.closer.end(set_id)
    bot.channel.threads[0].fail[9] = error(discord.Forbidden, 403)
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "paused"
    it = press(bot, channel_id=thread_id)
    await VoteButton(hand, True).callback(it)
    assert said(it) == "Voting has ended."
    assert bot.poster.resume(set_id)
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "closed"


async def test_ending_early_asks_first_and_checks_who(bot):
    set_id, _, _ = await voting(bot)
    it = await thread_press(bot, "end", set_id, user_id=501)
    assert "Only the person" in said(it)
    it = await thread_press(bot, "end", set_id)
    assert "End voting for everyone" in said(it) and bot.store.get(set_id).status == "voting"
    it = await thread_press(bot, "endnow", set_id, user_id=501)
    assert bot.store.get(set_id).status == "voting"
    it = press(bot, user_id=502, channel_id=bot.store.get(set_id).thread_id)
    it.permissions = discord.Permissions(manage_threads=True)
    await ThreadButton("endnow", set_id, bot.store.get(set_id).ends_at).callback(it)
    assert bot.store.get(set_id).status == "closing"
    await thread_press(bot, "endnow", set_id)
    assert bot.poster.queue.qsize() == 2  # the set itself, and one summary


async def test_ending_is_refused_while_posting(bot):
    set_id, _ = await failing(bot, error(discord.Forbidden, 403))
    it = await thread_press(bot, "end", set_id)
    assert "press Resume" in said(it) and it.response.send_message.call_args.kwargs["view"]


async def test_summary_so_far_shows_every_hand(bot):
    set_id, hand, _ = await voting(bot)
    for user in range(1, 8):
        bot.store.vote(hand, user, "V", True, 1)
    it = await thread_press(bot, "summary", set_id)
    said(it)
    text = it.response.send_message.call_args.kwargs["embed"].description
    assert "    7    0    Keep" in text and text.count("No votes") == 4
    table = text.split("```")[1].strip().splitlines()
    assert max(map(len, table)) <= 26  # a phone fits about 31


async def test_who_voted_what(bot):
    set_id, hand, thread_id = await voting(bot)
    for user, keep in ((2, False), (1, True), (3, True), (3, False)):
        await VoteButton(hand, keep).callback(press(bot, user_id=user, channel_id=thread_id))
    it = await thread_press(bot, "voters", set_id, user_id=77)
    said(it)
    first, *rest = it.response.send_message.call_args.kwargs["embed"].description.split("\n")[:4]
    assert f"[(Pre) Hand 01](https://discord.com/channels/{GUILD}/{thread_id}/1002)" in first
    assert rest == ["Keep (1): User 1", "Mulligan (2): User 2 · User 3", ""]


async def test_the_summary_adds_up(bot):
    """Checked against counts worked out here, not with the bot's own code."""
    set_id, _, _ = await voting(bot)
    results = bot.store.results(set_id)
    for i, r in enumerate(results):  # 4-0, 3-1, 2-2, 1-3, 0-4
        for user in range(4):
            bot.store.vote(r.id, user, "V", user < 4 - i, 1)
    outcome = ["keep", "keep", "split", "mulligan", "mulligan"]

    def line(pick):
        kinds = [o for o, r in zip(outcome, results, strict=True) if pick(r.hand)]
        text = f"{kinds.count('keep')} keep, {kinds.count('mulligan')} mulligan"
        return text + (f", {kinds.count('split')} split" if "split" in kinds else "")

    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    embed = bot.channel.threads[0].messages[9].embeds[0]
    got = fields(embed)
    assert embed.description == "**5 hands: 2 keep, 2 mulligan, 1 split**"
    assert got["By board"] == (
        f"Preboard: {line(lambda h: h.board == 'pre')}\n"
        f"Postboard: {line(lambda h: h.board == 'post')}"
    )
    assert got["By hand size"] == "\n".join(
        f"{n} cards: {line(lambda h, n=n: h.size == n)}" for n in (7, 6, 5)
    )
    assert got["Play or draw"] == (
        f"On the play: {line(lambda h: h.on_play)}\nOn the draw: {line(lambda h: not h.on_play)}"
    )
    lands = sorted({r.hand.cards.count("Plains") for r in results})
    if len(lands) > 1:
        assert got["By lands in hand"].split("\n") == [
            f"{n} lands: {line(lambda h, n=n: h.cards.count('Plains') == n)}" for n in lands
        ]
    assert got["Unanimous"] == "(Pre) 01, (Post) 02"
    assert got["Closest votes"].startswith("[(Pre) 03]") and got["Closest votes"].count("\n") == 0


async def test_only_the_set_that_is_due_ends_and_the_timer_goes_on(bot):
    ids = []
    for _ in range(3):
        set_id, _, _ = await voting(bot)
        ids.append(set_id)
    now = int(time.time())
    for set_id, ends in zip(ids, (now + 5000, now, now + 900), strict=True):
        bot.store.update(set_id, ends_at=ends)
    bot.closer.schedule()
    await asyncio.sleep(0.05)
    assert [bot.store.get(i).status for i in ids] == ["voting", "closing", "voting"]
    left = bot.closer._timer.when() - asyncio.get_running_loop().time()
    assert left == pytest.approx(900, abs=3)
    bot.closer.stop()


async def test_the_timer_is_set_by_posting_and_survives_errors(bot):
    set_id, _, _ = await voting(bot)
    assert bot.closer._timer is not None
    bot.store.update(set_id, ends_at=1)
    bot.store.end_voting = MagicMock(side_effect=sqlite3.OperationalError)
    bot.closer._check()
    left = bot.closer._timer.when() - asyncio.get_running_loop().time()
    assert left == pytest.approx(60, abs=1)
    bot.closer.stop()


async def test_a_paused_summary_can_be_retried_from_the_thread(bot):
    set_id, _, _ = await voting(bot)
    bot.closer.end(set_id)
    bot.channel.threads[0].fail[9] = error(discord.Forbidden, 403)
    await bot.poster.post(set_id)
    assert "trying to post the summary again" in said(await thread_press(bot, "end", set_id))
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "closed"


async def test_recovery_finds_its_message_behind_a_long_chat(bot):
    set_id, _, _ = await voting(bot)
    thread = bot.channel.threads[0]
    thread.chat(300)
    bot.closer.end(set_id)
    thread.lose_reply_at = len(thread.messages) + 1
    with pytest.raises(KeyboardInterrupt):
        await bot.poster.post(set_id)
    await Poster(bot).post(set_id)
    titles = [m.embeds[0].title for m in thread.messages if m.embeds]
    assert titles.count("Results: UW Momo v GW Offense") == 1


async def test_a_failed_intro_edit_is_tried_again(bot):
    set_id, _ = await created(bot)
    original = bot.channel.create_thread.side_effect

    async def broken(**kw):
        thread = await original(**kw)
        thread.fail_edit.append(aiohttp.ClientConnectionError())
        return thread

    bot.channel.create_thread.side_effect = broken
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "posting"
    await bot.poster.stop()
    await bot.poster.post(set_id)
    s = bot.store.get(set_id)
    assert s.status == "voting"
    assert str(s.ends_at) in bot.channel.threads[0].messages[0].embeds[0].description


async def test_buttons_only_work_in_their_own_thread(bot):
    set_id, _, _ = await voting(bot)
    for action in ("summary", "voters", "more", "end"):
        it = press(bot, channel_id=1)
        await ThreadButton(action, set_id).callback(it)
        assert "don't have this set" in said(it)


# ------------------------------------------------------------------------------------ more hands


async def ask_more(bot, set_id, board, total, six="0", five="0", swaps=None, user_id=OWNER):
    """Fill in the form, and the one for sideboarding if `swaps` is given. Returns the interaction,
    and the button to confirm with, if any."""
    it = await thread_press(bot, "more", set_id, user_id=user_id)
    form = it.response.send_modal.call_args.args[0]
    form.board.component._values = [board]
    it = press(bot, user_id=user_id, channel_id=bot.store.get(set_id).thread_id)
    await fill(form, it, seven=str(int(total) - int(six) - int(five)), six=six, five=five)
    if swaps is not None:
        it = await board_it(bot, it, swaps, user_id)
    return it, find(it, DealButton)


def find(it, kind):
    """The button of this kind in the private reply, if any."""
    call = it.response.send_message.call_args or it.followup.send.call_args
    view = call.kwargs.get("view")
    return next((b for b in view.children if isinstance(b, kind)), None) if view else None


async def board_form(bot, it, user_id=OWNER):
    """Press the reply's button for sideboarding."""
    pressed = press(bot, user_id=user_id, channel_id=bot.channel.threads[0].id)
    await find(it, SideboardingButton).callback(pressed)
    return pressed.response.send_modal.call_args.args[0]


async def board_it(bot, it, swaps, user_id=OWNER):
    form = await board_form(bot, it, user_id)
    sent = press(bot, user_id=user_id, channel_id=bot.channel.threads[0].id)
    await fill(form, sent, cards=swaps)
    return sent


async def preboard_only(bot, **values):
    s = draft(bot, pre_total=1, **values)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    return s.id


async def test_a_mistake_in_the_sideboarding_keeps_the_numbers_and_the_text(bot):
    set_id = await preboard_only(bot)
    it, confirm = await ask_more(bot, set_id, "post", "5", six="2", five="1")
    assert confirm is None and find(it, SideboardingButton).item.label == "Add sideboarding"
    it = await board_it(bot, it, "-1 Opt\n+1 Seam Rip")
    assert "Opt is not in the main deck" in said(it) and find(it, DealButton) is None
    form = await board_form(bot, it)
    assert form.cards.component.default == "-1 Opt\n+1 Seam Rip"
    it = await board_it(bot, it, SWAPS)
    assert "5 hands: 2 at 7, 2 at 6, 1 at 5" in said(it) and find(it, DealButton)
    # Until the hands are posted, the sideboarding can still be changed.
    assert find(it, SideboardingButton).item.label == "Change sideboarding"
    assert (await board_form(bot, it)).cards.component.default == SWAPS
    it = await board_it(bot, it, "-1 Plains\n+1 Seam Rip")
    assert "-1 Plains" in said(it) and "2 at 7, 2 at 6, 1 at 5" in said(it)
    # With sideboarding there already, there is no extra step.
    it, confirm = await ask_more(bot, set_id, "post", "1")
    assert confirm and "-1 Plains" in said(it)
    bot.closer.stop()


async def test_typed_sideboarding_is_kept_until_it_is_accepted(bot):
    set_id = await preboard_only(bot)
    first, _ = await ask_more(bot, set_id, "post", "30")
    form = await board_form(bot, first)
    bot.store.update(set_id, status="posting")
    it = press(bot, channel_id=bot.store.get(set_id).thread_id)
    await fill(form, it, cards=SWAPS)
    assert "still posting" in said(it)
    bot.store.update(set_id, status="voting")
    assert (await board_form(bot, first)).cards.component.default == SWAPS
    assert (await board_form(bot, first, user_id=7)).cards.component.default is None

    # Others add so many hands that these don't fit any more.
    for n in ("30", "9"):
        _, confirm = await ask_more(bot, set_id, "pre", n, user_id=7)
        await confirm.callback(press(bot, channel_id=bot.store.get(set_id).thread_id))
        await bot.poster.post(set_id)
    it = await board_it(bot, first, SWAPS)
    assert "Nothing was added" in said(it) and find(it, SideboardingButton) is None
    assert bot.store.get(set_id).board_text == ""
    it, _ = await ask_more(bot, set_id, "post", "1")
    assert (await board_form(bot, it)).cards.component.default == SWAPS

    # Another's sideboarding is what a confirmation shows, so it is what its button opens.
    other = "-1 Plains\n+1 Seam Rip"
    await ask_more(bot, set_id, "post", "1", swaps=other, user_id=7)
    it, _ = await ask_more(bot, set_id, "post", "1")
    assert "-1 Plains" in said(it)
    assert (await board_form(bot, it)).cards.component.default == other
    it = await board_it(bot, it, "  ")
    assert "need sideboarding" in said(it) and bot.store.get(set_id).board_text == other
    assert (await board_form(bot, it)).cards.component.default == other
    bot.closer.stop()


async def test_typed_sideboarding_is_kept_for_each_set_and_not_for_long(bot, monkeypatch):
    one, two = await preboard_only(bot), await preboard_only(bot)
    wrong = "-1 Opt\n+1 Seam Rip"

    async def send(set_id, text):
        it = press(bot)
        form = MoreSideboardingForm(bot.store.get(set_id), {}, HandCounts(1))
        await fill(form, it, cards=text)
        return it

    async def opened(set_id):
        it = press(bot)
        await SideboardingButton(set_id, HandCounts(1)).callback(it)
        return it.response.send_modal.call_args.args[0].cards.component.default

    await send(one, wrong)
    await send(two, wrong + " ")
    assert (await opened(one), await opened(two)) == (wrong, wrong + " ")
    await send(two, " ")
    assert (await opened(one), await opened(two)) == (wrong, None)
    await send(two, SWAPS)
    assert await opened(one) == wrong

    monkeypatch.setattr(more, "FORM_LIFE_S", 0.01)
    await send(one, wrong)
    await asyncio.sleep(0.1)
    assert await opened(one) is None and not more._typed
    bot.store.forget_channel(CHANNEL)
    form = MoreSideboardingForm(draft(bot), {}, HandCounts(1))
    form.set_id = one
    await fill(form, press(bot), cards=wrong)
    assert not more._typed  # not for a set that is gone
    bot.closer.stop()


async def test_a_link_as_sideboarding_for_more_hands_gets_the_link_help(bot):
    set_id = await preboard_only(bot)
    for link in ("https://archidekt.com/decks/1", "archidekt.com/decks/1"):
        it, confirm = await ask_more(bot, set_id, "post", "1", swaps=link)
        assert "That's a link" in said(it) and confirm is None
        assert find(it, SideboardingButton).item.label == "Change sideboarding"
    assert bot.store.get(set_id).board_text == ""
    bot.closer.stop()


async def test_a_full_postboard_list_can_be_given_with_more_hands(bot):
    set_id = await preboard_only(bot, deck="56 Plains\n4 Opt\nSideboard\n4 Duress")
    it, confirm = await ask_more(bot, set_id, "post", "1", swaps="56 Plains\n4 Duress")
    assert confirm and "-4 Opt" in said(it) and "+4 Duress" in said(it)
    bot.closer.stop()


async def test_too_many_postboard_hands_are_refused_before_asking_for_sideboarding(bot):
    set_id = await preboard_only(bot)
    it, _ = await ask_more(bot, set_id, "post", "31")
    assert "too many at once" in said(it) and find(it, SideboardingButton) is None
    bot.closer.stop()


async def test_the_set_can_change_before_the_sideboarding_is_sent(bot):
    set_id = await preboard_only(bot)
    thread_id = bot.store.get(set_id).thread_id
    mine, _ = await ask_more(bot, set_id, "post", "1")
    form = await board_form(bot, mine)

    # Someone else adds sideboarding, then hands.
    _, confirm = await ask_more(bot, set_id, "post", "2", swaps=SWAPS, user_id=7)
    assert (await board_form(bot, mine)).cards.component.default == SWAPS
    await confirm.callback(press(bot, user_id=7, channel_id=thread_id))
    await bot.poster.post(set_id)
    it = press(bot, channel_id=thread_id)
    await find(mine, SideboardingButton).callback(it)
    assert "can't be changed" in said(it)
    it = press(bot, channel_id=thread_id)
    await fill(form, it, cards="-1 Plains\n+1 Seam Rip")
    assert "don't use the sideboarding you typed" in said(it) and "-1 Get Lost" in said(it)
    assert find(it, DealButton) and find(it, SideboardingButton) is None
    assert bot.store.get(set_id).board_text == SWAPS

    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    it = press(bot, channel_id=thread_id)
    await fill(form, it, cards=SWAPS)
    assert "Voting has ended. This opens it again" in said(it)

    bot.store.forget_thread(thread_id)
    for action in (form.on_submit, find(mine, SideboardingButton).callback):
        it = press(bot, channel_id=thread_id)
        await action(it)
        assert "don't have this set" in said(it)
    bot.closer.stop()


async def test_the_sideboarding_button_works_after_a_restart(bot):
    raw = SideboardingButton(12, HandCounts(5, 2, 1), "Add sideboarding").item
    match = SideboardingButton.__discord_ui_compiled_template__.fullmatch(raw.custom_id)
    again = await SideboardingButton.from_custom_id(None, raw, match)
    assert (again.set_id, again.new) == (12, HandCounts(5, 2, 1))


async def test_more_hands_continue_the_numbers_and_the_vote(bot):
    set_id, hand, thread_id = await voting(bot)
    bot.store.vote(hand, 1, "V", True, 1)
    bot.store.update(set_id, ends_at=int(time.time()) + 60)
    it, confirm = await ask_more(bot, set_id, "pre", "4", six="1")
    assert "4 hands: 3 at 7, 1 at 6" in said(it) and bot.store.get(set_id).status == "voting"
    await confirm.callback(press(bot, channel_id=thread_id))
    assert "still posting" in said(await thread_press(bot, "more", set_id))
    await bot.poster.post(set_id)
    messages = bot.channel.threads[0].messages
    new = bot.channel.threads[0].titles[9:]
    assert [t.split("Hand ")[1][:2] for t in new[:4]] == ["04", "05", "06", "07"]
    assert new[4:] == ["That's every hand"]
    old = messages[8]
    assert old.kw["view"] is None and "added below" in old.embeds[0].description
    assert "7 hands: 5 at 7, 2 at 6" in messages[0].embeds[0].description
    s = bot.store.get(set_id)
    assert s.status == "voting" and s.ends_at - time.time() == pytest.approx(72 * 3600, abs=5)
    assert bot.store.results(set_id)[0].votes.keep == 1
    bot.closer.stop()


async def test_a_closed_set_opens_again_and_gets_a_second_full_summary(bot):
    set_id, hand, thread_id = await voting(bot)
    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    _, confirm = await ask_more(bot, set_id, "post", "2")
    await confirm.callback(press(bot, channel_id=thread_id))
    await bot.poster.post(set_id)
    it = press(bot, channel_id=thread_id)
    await VoteButton(hand, True).callback(it)
    assert it.edit_original_response.call_args.kwargs["embed"].footer.text.startswith("Voted")
    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    titles = bot.channel.threads[0].titles
    assert titles.count("Results: postboard") == 2 and titles.count("Postboard list (60)") == 1
    last = [m for m in bot.channel.threads[0].messages if "v GW" in (title_of(m) or "")][-1]
    assert last.embeds[0].description.startswith("**7 hands")
    bot.closer.stop()


async def test_the_first_postboard_hands_can_come_later(bot):
    s = draft(bot, pre_total=2)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    it, confirm = await ask_more(bot, s.id, "post", "3")
    assert "need sideboarding" in said(it) and confirm is None
    it, confirm = await ask_more(bot, s.id, "post", "3", swaps="-1 Opt\n+1 Seam Rip")
    assert "Opt is not in the main deck" in said(it) and confirm is None
    assert bot.store.get(s.id).board_text == ""
    _, confirm = await ask_more(bot, s.id, "post", "3", swaps=SWAPS)
    await confirm.callback(press(bot, channel_id=bot.store.get(s.id).thread_id))
    await bot.poster.post(s.id)
    titles = bot.channel.threads[0].titles[5:]
    assert titles[0] == "Postboard list (60)" and "(Post) Hand 01" in titles[1]
    it, confirm = await ask_more(bot, s.id, "post", "1")
    assert confirm and find(it, SideboardingButton) is None  # the posted list is settled
    bot.closer.stop()


async def test_hands_are_never_added_twice(bot):
    set_id, _, thread_id = await voting(bot)
    _, first = await ask_more(bot, set_id, "pre", "1")
    _, second = await ask_more(bot, set_id, "pre", "1", user_id=501)
    for user, confirm in ((OWNER, first), (501, second), (OWNER, first)):
        await confirm.callback(press(bot, user_id=user, channel_id=thread_id))
        await bot.poster.post(set_id)
    assert len(bot.store.results(set_id)) == 6
    bot.closer.stop()


async def test_postboard_hands_come_from_the_postboard_deck(bot):
    s = draft(bot, deck="4 Opt\n56 Plains\nSideboard\n4 Duress", turns="play")
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    it, confirm = await ask_more(bot, s.id, "post", "30", swaps="-4 Opt\n+4 Duress")
    assert "-4 Opt" in said(it)
    await confirm.callback(press(bot, channel_id=bot.store.get(s.id).thread_id))
    hands = [r.hand for r in bot.store.results(s.id) if r.hand.board == "post"]
    cards = [name for h in hands for name in h.cards]
    assert len(hands) == 30 and "Duress" in cards and "Opt" not in cards
    assert all(h.on_play for h in hands)
    bot.closer.stop()


async def test_nobody_deals_from_sideboarding_they_did_not_see(bot):
    s = draft(bot, pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    thread_id = bot.store.get(s.id).thread_id
    _, first = await ask_more(bot, s.id, "post", "1", swaps="-1 Get Lost\n+1 Seam Rip")
    _, second = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+1 Seam Rip", user_id=7)
    it = press(bot, channel_id=thread_id)
    await first.callback(it)
    assert "sideboarding was changed" in it.response.edit_message.call_args.kwargs["content"]
    assert len(bot.store.results(s.id)) == 1
    await second.callback(press(bot, user_id=7, channel_id=thread_id))
    assert len(bot.store.results(s.id)) == 2
    bot.closer.stop()


async def test_warnings_about_the_postboard_deck_are_shown(bot):
    s = draft(bot, deck="60 Plains", pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    it, _ = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+1 Opt")
    assert "were not checked" in said(it)
    bot.closer.stop()


async def test_misspelled_cards_are_pointed_out_when_adding_hands(bot):
    s = draft(bot, deck="60 Plains", pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    it, confirm = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+1 Typo Card")
    assert "Scryfall doesn't know: Typo Card" in said(it) and confirm
    bot.cards._fetch.side_effect = aiohttp.ClientConnectionError()
    it, _ = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+1 Shock")
    assert "couldn't reach Scryfall" in said(it)
    bot.closer.stop()


async def test_a_settled_postboard_list_gets_no_spelling_advice(bot):
    s = draft(bot, deck="60 Plains", pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    thread_id = bot.store.get(s.id).thread_id
    _, confirm = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+1 Typo Card")
    await confirm.callback(press(bot, channel_id=thread_id))
    await bot.poster.post(s.id)
    it, confirm = await ask_more(bot, s.id, "post", "1")
    assert "Scryfall doesn't know" not in said(it) and confirm
    bot.closer.stop()


async def test_preboard_hands_do_not_depend_on_the_sideboarding(bot):
    s = draft(bot, pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    thread_id = bot.store.get(s.id).thread_id
    _, confirm = await ask_more(bot, s.id, "pre", "2")
    await ask_more(bot, s.id, "post", "1", swaps=SWAPS)
    await confirm.callback(press(bot, channel_id=thread_id))
    assert len(bot.store.results(s.id)) == 3
    bot.closer.stop()


async def test_the_answer_waits_for_scryfall_and_checks_the_set_again(bot):
    s = draft(bot, deck="60 Plains", pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    it, _ = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+1 Opt")
    it.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    it.response.send_message.assert_not_called()

    async def meanwhile(names):
        bot.store.update(s.id, status="posting")
        return await FakeBot.scryfall(names)

    bot.cards._fetch.side_effect = meanwhile
    it, confirm = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+1 Shock")
    assert "still posting" in said(it) and confirm is None
    bot.closer.stop()


async def test_a_vote_that_ended_meanwhile_is_not_opened_by_surprise(bot):
    set_id, _, thread_id = await voting(bot)
    _, before = await ask_more(bot, set_id, "pre", "1")
    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    it = press(bot, channel_id=thread_id)
    await before.callback(it)
    assert "ended since you asked" in it.response.edit_message.call_args.kwargs["content"]
    assert bot.store.get(set_id).status == "closed"
    _, after = await ask_more(bot, set_id, "pre", "1")
    await after.callback(press(bot, channel_id=thread_id))
    assert bot.store.get(set_id).status == "posting"


async def test_adding_hands_says_when_it_opens_a_finished_vote_again(bot):
    set_id, _, _ = await voting(bot)
    it, _ = await ask_more(bot, set_id, "pre", "1")
    assert "opens it again" not in said(it)
    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    it, _ = await ask_more(bot, set_id, "pre", "1")
    assert "opens it again" in said(it)
    bot.closer.stop()


async def test_a_fixed_permission_can_be_checked_again(bot):
    s = draft(bot)
    assert "Check again" not in labels(render(bot, s, press(bot).user))
    bot.channel.perms["me"] = discord.Permissions(view_channel=True)
    view = render(bot, s, press(bot).user)
    assert "Check again" in labels(view)
    bot.channel.perms["me"] = discord.Permissions.all_channel()
    it = press(bot)
    await button("check", s.id).callback(it)
    assert "Check again" not in labels(it.edit_original_response.call_args.kwargs["view"])


async def test_hands_can_be_added_to_an_archived_thread(bot):
    set_id, _, thread_id = await voting(bot)
    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    thread = bot.channel.threads[0]
    thread.archived = True
    _, confirm = await ask_more(bot, set_id, "pre", "1")
    await confirm.callback(press(bot, channel_id=thread_id))
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "voting"
    assert "added below" in thread.messages[8].embeds[0].description
    bot.closer.stop()


async def test_someone_elses_paused_hands_can_be_resumed(bot):
    set_id, _, thread_id = await voting(bot)
    _, confirm = await ask_more(bot, set_id, "pre", "1", user_id=7)
    helper = press(bot, user_id=7, channel_id=thread_id)
    await confirm.callback(helper)
    bot.channel.threads[0].fail[9] = error(discord.Forbidden, 403)
    await bot.poster.post(set_id)
    assert "press Resume" in helper.edit_original_response.call_args.kwargs["content"]
    assert "press Resume" in bot.dms.call_args.args[0]  # the owner hears about it too
    assert "press Resume" in said(await thread_press(bot, "more", set_id, user_id=8))
    await ResumeButton(set_id).callback(press(bot, user_id=8, channel_id=thread_id))
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "voting"
    bot.closer.stop()


async def test_the_thread_limit_and_permission_are_checked_again_on_confirming(bot):
    set_id, _, thread_id = await voting(bot)  # 5 hands
    for total in ("30", "25"):
        _, confirm = await ask_more(bot, set_id, "pre", total)
        bot.channel.perms[7] = discord.Permissions(view_channel=True)
        it = press(bot, user_id=7, channel_id=thread_id)
        await confirm.callback(it)
        assert "have permission to add" in said(it)
        await confirm.callback(press(bot, channel_id=thread_id))
        await bot.poster.post(set_id)
    assert len(bot.store.results(set_id)) == 60
    it, confirm = await ask_more(bot, set_id, "pre", "1")
    assert "won't fit" in said(it) and confirm is None
    bot.closer.stop()


async def test_people_are_told_apart_by_their_latest_names(bot):
    set_id, hand, _ = await voting(bot)
    bot.store.vote(hand, 11, "Old", True, 1)
    bot.store.vote(hand + 1, 11, "Sam", True, 2)
    bot.store.vote(hand, 12, "Sam", True, 3)
    bot.store.vote(hand, 13, "Before", True, 4)
    bot.store.vote(hand, 13, "After", True, 5)
    it = await thread_press(bot, "voters", set_id)
    text = it.response.send_message.call_args.kwargs["embed"].description
    assert "Keep (3): After · Sam #0011 · Sam #0012\n" in text and "Old" not in text
    bot.closer.stop()


async def test_more_hands_have_limits_and_need_permission(bot):
    set_id, _, _ = await voting(bot)
    assert "too many at once" in said((await ask_more(bot, set_id, "pre", "31"))[0])
    assert "at least one" in said((await ask_more(bot, set_id, "pre", "0"))[0])
    bot.channel.perms[501] = discord.Permissions(view_channel=True)
    assert "have permission to add" in said(await thread_press(bot, "more", set_id, user_id=501))
    bot.closer.stop()


async def test_an_old_confirmation_cannot_end_an_extended_vote(bot):
    set_id, _, thread_id = await voting(bot)
    bot.store.update(set_id, ends_at=int(time.time()) + 60)
    it = await thread_press(bot, "end", set_id)
    yes = it.response.send_message.call_args.kwargs["view"].children[0]
    _, confirm = await ask_more(bot, set_id, "pre", "1")
    await confirm.callback(press(bot, channel_id=thread_id))
    await bot.poster.post(set_id)
    it = press(bot, channel_id=thread_id)
    await yes.callback(it)
    assert "voting goes on" in it.response.edit_message.call_args.kwargs["content"]
    assert bot.store.get(set_id).status == "voting"
    bot.closer.stop()


async def test_the_biggest_summary_fits(bot):
    s = draft(
        bot, board_text=SWAPS, pre_total=15, pre_six=5, pre_five=5, post_total=15, post_six=5,
        deck_name="*" * 60, opponent="_" * 60,
    )  # fmt: skip
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    for i, r in enumerate(bot.store.results(s.id), 1):
        for user in range(10 + i % 3):
            bot.store.vote(i, user, "V", bool(user % 2) if i % 2 else True, 1)
        assert r.message_id
    bot.closer.end(s.id)
    await bot.poster.post(s.id)
    assert len(bot.channel.threads[0].messages) == 37
    for message in bot.channel.threads[0].messages:
        check_message(message)
    bot.closer.stop()


# ---------------------------------------------------------------------------- Discord's limits


async def test_the_biggest_panel_and_posts_fit_discords_limits(bot):
    junk = "\n".join(f"*_~ not a card {i} ~_*" for i in range(150))
    long = "x" * 60
    s = draft(bot, deck=DECK + "\n" + junk[:3900], deck_name="*" * 60, opponent="_" * 60)
    s = s if s.deck_name != "UW Momo" else s
    bot.store.edit_draft(s.id, board_text=junk[:3900], thread_name=long)
    view = render(bot, bot.store.get(s.id), press(bot).user)
    check_layout(view)
    assert len(view.to_components()) == 4
    for action in ("first", "second", "names", "deck", "board", "pre", "post"):
        check_form(form_for(action, bot.store.get(s.id)))
    check_form(NewSetForm())
    check_form(MoreForm(bot.store.get(s.id)))
    check_layout(panel.render_next(s, []))
    check_layout(panel.render_next(s, read_counts_or_usual("***", "***", "***")[1]))


async def test_the_fullest_panel_shows_its_mistakes_whole(bot):
    """The channel's problem, unknown cards, long sideboarding and filled in names at once."""
    main = [f"1 *Number{i:02}* with a long name to fill the room" for i in range(60)]
    side = [f"1 _Other{i:02}_ with a long name to fill the room" for i in range(30)]
    swaps = [f"-1 *Number{i:02}*" for i in range(30)] + [f"+1 _Other{i:02}_" for i in range(30)]
    bot.forum = make_forum(bot.guild, tags=[(1, "x", False)], require_tag=True)
    s = draft(bot, "\n".join([*main, "", "Sideboard", *side]), channel_id=bot.forum.id,
              board_text="\n".join(swaps), deck_name="*" * 60, opponent="_" * 60,
              thread_name="~" * 100, pre_total=999, post_total=999)  # fmt: skip
    bot.cards.unknown = lambda names: [*names]
    view = render(bot, s, press(bot).user, looked_up=False)
    check_layout(view)
    found = rows(view)
    assert "needs a tag" in found["⛔ Fix before posting"]
    assert {"⚠️ Please check", "Names I filled in"} <= set(found)
    assert found["Sideboarding"] == "30 out, 30 in"
    assert found["Names I filled in"].endswith("more, not shown")


def check_layout(view):
    """Discord's limits for a message in the newer layout."""
    assert view.content_length() <= 4000 and view.total_children_count <= 40
    ids = [i.custom_id for i in parts(view)]
    assert len(ids) == len(set(ids))
    for item in view.walk_children():
        if isinstance(item, discord.ui.TextDisplay):
            assert item.content.strip()
        if isinstance(item, discord.ui.ActionRow):
            assert 1 <= len(item.children) <= 5


def check_form(form):
    form = form.to_dict()
    assert 1 <= len(form["components"]) <= 5 and len(form["title"]) <= 45
    for part in form["components"]:
        assert len(part.get("label") or "") <= 45 and len(part.get("description") or "") <= 100


async def test_long_names_fit_in_every_post(bot):
    set_id, _ = await created(bot, deck_name="*" * 60, opponent="_" * 60)
    await bot.poster.post(set_id)
    for message in bot.channel.threads[0].messages:
        check_message(message)


def check_message(message):
    if message.embeds:
        check_embed(message.embeds[0])
    else:
        check_hand(message.kw["view"])


def check_hand(view):
    """Discord's limits for the format with folding cards. Labels may or may not count as text."""
    sent, parts, room = view.to_components(), 0, 0
    todo = list(sent)
    while todo:
        part = todo.pop()
        parts += 1
        room += len(part.get("content", ""))
        todo += part.get("components", [])
        for item in part.get("items", []) if part["type"] == 24 else []:
            assert 1 <= len(item["label"]) <= 100
            room += len(item["label"])
            todo += item["components"]
    assert parts <= 40 and room <= 4000


def check_embed(embed):
    assert len(embed.title or "") <= 256 and len(embed.description or "") <= 4096
    assert len(embed.fields) <= 25 and len(embed) <= 6000
    assert all(1 <= len(f.value) <= 1024 and len(f.name) <= 256 for f in embed.fields)


async def test_the_real_client_registers_everything(bot):
    client = MulliganBot(Config("token"), bot.conn)
    client.register()
    (command,) = client.tree.get_commands()
    assert command.to_dict(client.tree)["name"] == "mulligan"
    patterns = client._connection._view_store._dynamic_items
    s = draft(bot)
    views = [vote_view(5), render(bot, s, press(bot).user)]
    views += [closing_view(3), summary_view(3)]
    in_forum = draft(bot, channel_id=bot.forum.id)
    views.append(render(bot, in_forum, press(bot).user))
    assert picker_in(views[-1])
    extra = [
        "mull:recent:1:0a1b2c3d",
        "mull:resume:1",
        "mull:thread:endnow:1:9",
        "mull:deal:1:post:8:2:1:16:0a1b2c",
    ]
    extra += ["mull:deal:1:post:8:2:1:16:0a1b2c:ended", "mull:swaps:1:8:2:1"]
    extra += ["mull:page:details:prev:7:99", "mull:page:voters:next:7:1", "mull:pages:details"]
    ids = [i.custom_id for view in views for i in parts(view)] + extra
    for custom_id in ids:
        assert sum(bool(p.fullmatch(custom_id)) for p in patterns) == 1
    assert client.intents.value == discord.Intents(guilds=True).value


def test_config(tmp_path, monkeypatch):
    for name in ("DISCORD_TOKEN", "DEV_GUILD_ID", "DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    with pytest.raises(ValueError, match="DISCORD_TOKEN"):
        Config.load(env)
    env.write_text("# x\nDISCORD_TOKEN='abc'\nDEV_GUILD_ID=12\nDB_PATH=\n")
    config = Config.load(env)
    assert (config.token, config.dev_guild_id, config.db_path.name) == ("abc", 12, "mulligan.db")
    assert "abc" not in repr(config)
    env.write_text("DISCORD_TOKEN=abc\nDEV_GUILD_ID=my server")
    with pytest.raises(ValueError, match="DEV_GUILD_ID"):
        Config.load(env)


# -------------------------------------------------------------------------------------- cards


async def test_cards_are_asked_about_once_and_failures_are_not_remembered(bot, monkeypatch):
    monkeypatch.setattr("bot.cards.GAP_S", 0)
    fetch = bot.cards._fetch
    fetch.side_effect = aiohttp.ClientConnectionError()
    assert not await bot.cards.learn(["Plains"])
    assert bot.cards.lands(["Plains"]) == {} and bot.cards.unknown(["Plains"]) == []
    fetch.side_effect = bot.scryfall
    assert await bot.cards.learn(["Plains", "Opt", "Typo"])
    fetch.reset_mock()
    assert await bot.cards.learn(["Plains", "opt", "Typo"])
    fetch.assert_not_called()
    assert bot.cards.lands(["Plains", "Opt", "Typo"]) == {"plains": True, "opt": False}
    assert bot.cards.unknown(["Opt", "Typo"]) == ["Typo"]


async def test_big_lists_are_asked_in_parts(bot, monkeypatch):
    monkeypatch.setattr("bot.cards.GAP_S", 0)
    bot.cards._fetch = AsyncMock(side_effect=bot.scryfall)
    assert await bot.cards.learn([f"Card {i}" for i in range(160)])
    assert bot.cards._fetch.call_count == 3


def test_a_card_is_a_land_if_its_front_is():
    from bot.cards import match_up

    asked = {"a": "A", "b": "B", "c": "C", "d": "D", "nope": "Nope"}
    reply = {
        "not_found": [{"name": "Nope"}],
        "data": [
            {"name": "A // A2", "type_line": "Sorcery // Land", "layout": "modal_dfc"},
            {"name": "B", "type_line": "Land // Land", "layout": "modal_dfc"},
            {"name": "Printed Differently", "type_line": "Artifact Land"},
            {"name": "D // D2", "type_line": "Enchantment // Land", "layout": "transform"},
        ],
    }
    land, spell, either = (True, False), (False, False), (False, True)
    found = match_up(asked, reply)
    assert found.pop("nope") is None
    assert {k: v[:2] for k, v in found.items()} == {"a": either, "b": land, "c": land, "d": spell}


async def test_a_spell_with_a_land_on_its_back_keeps_a_hand_without_lands(bot):
    async def scryfall(names):
        reply = await bot.scryfall(names)
        for card in reply["data"]:
            if card["name"] == "Sink into Stupor":
                card |= {"type_line": "Instant // Land", "layout": "modal_dfc"}
        return reply

    bot.cards._fetch = AsyncMock(side_effect=scryfall)
    names = ["Sink into Stupor", "Opt"]
    bot.store.conn.execute("INSERT INTO cards (key, land, checked_at) VALUES ('opt', 0, 1)")
    bot.store.conn.execute(
        "INSERT INTO cards (key, land, checked_at) VALUES ('sink into stupor', 0, 1)"
    )
    assert await bot.cards.learn(names)  # saved by an earlier version: asked about once more
    assert await bot.cards.learn(names)
    bot.cards._fetch.assert_called_once()
    assert bot.cards.lands(names) == {"sink into stupor": False, "opt": False}
    s = draft(bot, deck="4 Sink into Stupor\n4 Plains\n52 Opt", pre_total=30)
    await bot.cards.learn(["Plains"])
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    _, confirm = await ask_more(bot, s.id, "pre", "30")
    await confirm.callback(press(bot, channel_id=bot.store.get(s.id).thread_id))
    hands = [set(r.hand.cards) for r in bot.store.results(s.id)]
    assert len(hands) == 60 and {"Opt"} not in hands
    for some in (hands[:30], hands[30:]):  # from the panel, and from more hands
        assert any("Sink into Stupor" in h and "Plains" not in h for h in some)
    bot.closer.stop()


async def test_arenas_own_names_are_found_but_typos_are_not_hidden(bot, monkeypatch):
    monkeypatch.setattr("bot.cards.GAP_S", 0)
    bot.cards._fetch_named = AsyncMock(
        return_value={
            "name": "Sandman, Shifting Scoundrel",
            "printed_name": "Typo Stormsoul",
            "type_line": "Legendary Creature",
        }
    )
    assert await bot.cards.learn(["Typo Stormsoul", "Typo Stormsole"])
    assert bot.cards.unknown(["Typo Stormsoul", "Typo Stormsole"]) == ["Typo Stormsole"]


# ------------------------------------------------------------------------------------- forums


def forum_post(bot, name="UW Momo", *, chat=3):
    """A post that people already use to talk about a deck."""
    thread = FakeThread(8500 + len(bot.forum.threads), name, bot.forum.id)
    thread.owner_id = 77
    thread.first_id = 1000 * (2 + len(bot.forum.threads))
    thread.chat(chat)
    bot.forum.threads.append(thread)
    return thread


async def pick(bot, set_id, value, user_id=OWNER):
    picker = PlacePicker(set_id)
    picker.item._values = [value]
    it = press(bot, user_id=user_id)
    await picker.callback(it)
    return it


def picker_in(view):
    return next((i.item for i in parts(view) if isinstance(i, PlacePicker)), None)


async def start_in(bot, channel):
    it = press(bot)
    it.channel = channel
    shown = await start(bot, it, "UW Momo", "GW Offense")
    set_id = bot.conn.execute("SELECT MAX(id) FROM sets").fetchone()[0]
    return bot.store.get(set_id), shown


def thread_in(parent, thread):
    channel = MagicMock(spec=discord.Thread)
    channel.id, channel.parent = thread.id, parent
    return channel


async def test_starting_in_a_forum_post_offers_that_post_first(bot):
    post, other = forum_post(bot), forum_post(bot, "Mono Red")
    s, shown = await start_in(bot, thread_in(bot.forum, post))
    assert (s.channel_id, s.thread_id) == (bot.forum.id, post.id)
    options = picker_in(shown["view"]).options
    assert [(o.label, o.default) for o in options] == [
        ("New post", False),
        ("UW Momo", True),
        ("Mono Red", False),
    ]
    # That post keeps its name, so only the decks' names can be changed.
    assert rows(shown["view"])["Names and time"] == f"In the post <#{post.id}>\n3 days to vote"
    assert "**Post hands**" in text_of(shown["view"])
    assert len(shown["view"].to_components()) == 5

    await pick(bot, s.id, "new")
    assert bot.store.get(s.id).thread_id is None
    await pick(bot, s.id, str(other.id))
    assert bot.store.get(s.id).thread_id == other.id
    it = await pick(bot, s.id, "new", user_id=77)
    assert "expired" in said(it) and bot.store.get(s.id).thread_id == other.id


async def test_a_thread_in_a_text_channel_still_gets_a_new_thread_beside_it(bot):
    s, shown = await start_in(bot, thread_in(bot.channel, FakeThread(7777, "Chat")))
    assert (s.channel_id, s.thread_id) == (CHANNEL, None)
    assert picker_in(shown["view"]) is None


async def test_hands_go_into_an_existing_forum_post(bot):
    post = forum_post(bot)
    s = draft(bot, channel_id=bot.forum.id, thread_id=post.id, pre_total=2)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    bot.forum.create_thread.assert_not_called()
    assert len(post.messages) == 3 + 5 and post.name == "UW Momo"
    s = bot.store.get(s.id)
    assert (s.status, s.thread_id) == ("voting", post.id)
    hand = bot.store.results(s.id)[0]
    it = press(bot, channel_id=post.id)
    await VoteButton(hand.id, True).callback(it)
    assert bot.store.results(s.id)[0].votes.keep == 1
    bot.closer.stop()


async def test_a_new_forum_post_starts_with_the_intro(bot):
    s = draft(bot, channel_id=bot.forum.id, pre_total=2)
    view = render(bot, s, press(bot).user)
    assert "**Create post**" in text_of(view)
    where = rows(view)["Names, post and time"]
    assert where == f"Post: {name_for(s)}\nIn <#{bot.forum.id}> · 3 days to vote"
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    [thread] = bot.forum.threads
    assert thread.titles[0] == "UW Momo v GW Offense" and len(thread.messages) == 5
    assert bot.forum.made_with["silent"] is True and bot.forum.made_with["applied_tags"] == []
    assert not bot.store.unsent(s.id)
    assert "Voting ends" in thread.messages[0].embeds[0].description
    bot.closer.stop()


async def test_a_forum_post_lost_in_a_crash_is_found_again(bot):
    s = draft(bot, channel_id=bot.forum.id, pre_total=2)
    await button("create", s.id).callback(press(bot))
    make = bot.forum.create_thread.side_effect

    async def crash(**kw):
        await make(**kw)
        raise KeyboardInterrupt

    bot.forum.create_thread.side_effect = crash
    with pytest.raises(KeyboardInterrupt):
        await bot.poster.post(s.id)
    await bot.poster.post(s.id)
    [thread] = bot.forum.threads
    assert len(thread.messages) == 5 and len(set(thread.titles)) == 5
    bot.closer.stop()


async def test_a_forum_that_requires_a_tag_asks_for_one(bot):
    tags = [(1, "Testing", False), (2, "Official", True)]
    bot.forum = make_forum(bot.guild, tags=tags, require_tag=True)
    s = draft(bot, channel_id=bot.forum.id)
    view = render(bot, s, press(bot).user)
    assert "needs a tag" in rows(view)["⛔ Fix before posting"]
    options = picker_in(view).options
    assert [(o.label, o.default) for o in options] == [("New post, tagged Testing", False)]
    await pick(bot, s.id, options[0].value)
    s = bot.store.get(s.id)
    assert "⛔ Fix before posting" not in rows(render(bot, s, press(bot).user))
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    assert [t.name for t in bot.forum.made_with["applied_tags"]] == ["Testing"]
    bot.closer.stop()

    bot.forum = make_forum(bot.guild, tags=tags[1:], require_tag=True)
    s = draft(bot, channel_id=bot.forum.id)
    view = render(bot, s, press(bot).user)
    assert "only moderators" in rows(view)["⛔ Fix before posting"] and not picker_in(view)


async def test_changing_the_channel_forgets_the_post(bot):
    post = forum_post(bot)
    s = draft(bot, channel_id=bot.forum.id, thread_id=post.id)
    for channel, expected in ((bot.forum.id, post.id), (CHANNEL, None), (bot.forum.id, None)):
        picker = ChannelPicker(s.id)
        picker.item._values = [SimpleNamespace(id=channel)]
        await picker.callback(press(bot))
        s = bot.store.get(s.id)
        assert (s.channel_id, s.thread_id) == (channel, expected)


async def test_forum_permissions_and_locked_posts(bot):
    post = forum_post(bot)
    s = draft(bot, channel_id=bot.forum.id, thread_id=post.id)

    def problem(s=s):
        return rows(render(bot, s, press(bot).user)).get("⛔ Fix before posting", "")

    def allow(who, **changes):
        perms = discord.Permissions.all_channel()
        perms.update(**changes)
        bot.forum.perms[who] = perms

    assert problem() == ""
    post.locked = True
    assert problem() == ""  # both have Manage Threads here
    for who in ("me", OWNER):
        allow(who, manage_threads=False)
        assert "is locked" in problem()
        allow(who)
    post.locked = False
    allow("me", send_messages=False, create_public_threads=False)
    assert "Create Posts" in problem() and "Threads" not in problem()
    allow("me", create_public_threads=False)
    assert problem() == ""

    new = draft(bot, channel_id=bot.forum.id)
    allow(OWNER, send_messages=False)  # may write in posts, but not create them
    assert problem() == "" and "can't create posts" in problem(new)
    allow(OWNER, send_messages_in_threads=False)
    assert "can't write in posts" in problem() and problem(new) == ""


async def test_adding_hands_in_a_forum_needs_writing_in_posts(bot):
    post, (first, _) = await two_sets(bot)
    await bot.poster.post(first)
    bot.forum.perms[501] = discord.Permissions(view_channel=True, send_messages_in_threads=True)
    bot.forum.perms[502] = discord.Permissions(view_channel=True, create_public_threads=True)
    for user, allowed in ((501, True), (502, False)):
        it = press(bot, user_id=user, channel_id=post.id)
        await ThreadButton("more", first).callback(it)
        assert it.response.send_modal.called is allowed
    bot.closer.stop()


async def test_only_posts_of_the_chosen_forum_can_be_picked(bot):
    s = draft(bot, channel_id=bot.forum.id)
    old, elsewhere = forum_post(bot, "Old deck"), forum_post(bot, "Another forum's")
    old.archived, elsewhere.parent_id = True, 21
    for value in (str(elsewhere.id), str(CHANNEL), "4242"):
        it = await pick(bot, s.id, value)
        assert "can't post there" in said(it) and bot.store.get(s.id).thread_id is None
    it = await pick(bot, s.id, str(old.id))
    assert bot.store.get(s.id).thread_id == old.id
    options = picker_in(it.edit_original_response.call_args.kwargs["view"]).options
    assert options[1].label == "Old deck" and options[1].default
    bot.store.update(s.id, thread_id=elsewhere.id)
    view = render(bot, bot.store.get(s.id), press(bot).user)
    assert "Choose a post in" in rows(view)["⛔ Fix before posting"]


async def test_the_post_menu_keeps_to_discords_limits(bot):
    for i in range(40):
        forum_post(bot, f"{i:02d} " + "x" * 97).last_message_id = i + 1
    bot.forum.threads[1].locked = bot.forum.threads[39].archived = True
    chosen = bot.forum.threads[0]
    s = draft(bot, channel_id=bot.forum.id, thread_id=chosen.id)
    posts = await recent_posts(bot.forum)
    view = render(bot, s, press(bot).user, posts=posts)
    options = picker_in(view).options
    assert len(options) == 25 and sum(o.default for o in options) == 1
    assert options[1].value == str(chosen.id) and options[1].default
    assert options[2].label.startswith("38 ")  # then the one used last
    assert not {"01", "39"} & {o.label[:2] for o in options[2:]}
    assert "can't list every post" in rows(view)["⚠️ Please check"]


@pytest.mark.parametrize("trouble", ["refused", "network", "slow"])
async def test_the_menu_uses_what_it_knows_when_discord_does_not_answer(bot, monkeypatch, trouble):
    monkeypatch.setattr(panel, "_ASK_TIMEOUT_S", 0.02)
    forum_post(bot)

    async def fail():
        if trouble == "slow":
            await asyncio.sleep(5)
        raise error(discord.DiscordServerError, 500) if trouble == "refused" else OSError

    bot.guild.active_threads.side_effect = fail
    s = draft(bot, channel_id=bot.forum.id)
    it = press(bot)
    await panel.refresh(it, s.id)
    options = picker_in(it.edit_original_response.call_args.kwargs["view"]).options
    assert [o.label for o in options] == ["New post", "UW Momo"]


async def test_tags_count_towards_the_menus_limit(bot):
    tags = [(i, f"Tag {i}", False) for i in range(5)]
    bot.forum = make_forum(bot.guild, tags=tags, require_tag=True)
    for i in range(20):
        forum_post(bot, str(i))
    s = draft(bot, channel_id=bot.forum.id)

    async def notes():
        view = render(bot, s, press(bot).user, posts=await recent_posts(bot.forum))
        return rows(view).get("⚠️ Please check", "")

    assert "every post" not in await notes()
    forum_post(bot, "One more")
    assert "every post" in await notes()


async def test_an_archived_post_is_checked_when_it_is_picked(bot):
    s, old = draft(bot, channel_id=bot.forum.id), forum_post(bot, "Old deck")
    old.archived = old.locked = True
    perms = discord.Permissions.all_channel()
    perms.update(manage_threads=False)
    bot.forum.perms[OWNER] = perms
    assert "can't post there" in said(await pick(bot, s.id, str(old.id)))
    old.locked, fetch = False, bot.guild.fetch_channel

    async def meanwhile(channel_id):
        bot.store.update(s.id, channel_id=CHANNEL)
        return await fetch(channel_id)

    bot.guild.fetch_channel = meanwhile
    assert "can't post there" in said(await pick(bot, s.id, str(old.id)))
    assert bot.store.get(s.id).thread_id is None


async def test_a_lost_list_is_told_apart_by_its_text(bot):
    post, (first, second) = await two_sets(bot)
    bot.store.update(second, deck_text="60 Plains")
    post.lose_reply_at = 3 + 2  # the first set's list
    with pytest.raises(KeyboardInterrupt):
        await bot.poster.post(first)
    await bot.poster.post(second)
    await bot.poster.post(first)
    assert len(post.messages) == 3 + 10
    bot.closer.stop()


async def test_archived_posts_are_offered_after_the_active_ones(bot):
    old, new = forum_post(bot, "Old"), forum_post(bot, "New")
    old.archived = True
    assert [t.name for t in await recent_posts(bot.forum)] == ["New", "Old"]
    new.auto_archive_duration = 24 * 60
    s = draft(bot, channel_id=bot.forum.id, thread_id=new.id)
    view = render(bot, s, press(bot).user)
    assert "archives this post after 1 day" in rows(view)["⚠️ Please check"]
    s = draft(bot, channel_id=bot.forum.id, thread_id=new.id, vote_hours=24)
    assert "⚠️ Please check" not in rows(render(bot, s, press(bot).user))


async def test_which_channels_can_hold_a_set(bot):
    kinds = ChannelPicker(1).item.channel_types
    assert set(kinds) == {discord.ChannelType.text, discord.ChannelType.forum}
    s = draft(bot, channel_id=bot.forum.id)
    bot.forum.type = discord.ChannelType.media
    view = render(bot, s, press(bot).user)
    assert "text channel or a forum" in rows(view)["⛔ Fix before posting"]
    assert picker_in(view) is None


async def test_an_existing_post_keeps_its_name(bot):
    post = forum_post(bot)
    s = draft(bot, channel_id=bot.forum.id, thread_id=post.id)
    form = form_for("names", s)
    assert form.thread is None and len(form.children) == 3
    await fill(form, press(bot), opponent="Mono Red", time="2 days")
    s = bot.store.get(s.id)
    assert (s.opponent, s.vote_hours, s.thread_name) == ("Mono Red", 48, None)


async def test_a_new_posts_first_message_is_saved_as_the_intro(bot):
    s = draft(bot, channel_id=bot.forum.id, pre_total=1)
    await button("create", s.id).callback(press(bot))
    thread = await bot.poster._thread(bot.store.get(s.id))
    assert bot.store.last_message(s.id, "intro") == thread.messages[0].id


async def two_sets(bot):
    post, ids = forum_post(bot), []
    for opponent in ("GW Offense", "GW Offense"):
        s = draft(
            bot,
            channel_id=bot.forum.id,
            thread_id=post.id,
            pre_total=2,
            opponent=opponent,
            turns="play",  # so that both sets have hands with the same titles
        )
        await button("create", s.id).callback(press(bot))
        ids.append(s.id)
    return post, ids


async def test_two_sets_in_one_post_do_not_mix(bot):
    post, (first, second) = await two_sets(bot)
    post.fail[3 + 2] = error(discord.Forbidden, 403)  # the first stops after its list
    await bot.poster.post(first)
    assert bot.store.get(first).status == "paused"
    await bot.poster.post(second)
    assert bot.poster.resume(first)
    await bot.poster.post(first)
    saved = [
        bot.conn.execute("SELECT message_id FROM posts WHERE set_id = ?", (i,)).fetchall()
        for i in (first, second)
    ]
    mine, theirs = ({row[0] for row in rows} for rows in saved)
    assert len(mine) == len(theirs) == 5 and not mine & theirs
    assert len(post.messages) == 3 + 10  # every hand of both was posted
    bot.closer.stop()


async def test_a_lost_reply_is_never_taken_for_another_sets_hand(bot):
    post, (first, second) = await two_sets(bot)
    post.lose_reply_at = 3 + 3  # the first set's first hand arrives, but the bot doesn't know
    with pytest.raises(KeyboardInterrupt):
        await bot.poster.post(first)
    await bot.poster.post(second)
    await bot.poster.post(first)
    assert len(post.messages) == 3 + 10
    by_id = {m.id: m for m in post.messages}
    for set_id in (first, second):
        for hand in bot.store.results(set_id):
            vote = by_id[hand.message_id].kw["view"].children[1].children[0]
            assert vote.hand_id == hand.id
    bot.closer.stop()


async def test_more_asks_which_set_when_a_post_has_several(bot):
    post, ids = await two_sets(bot)
    more = bot_client.more.callback
    for set_id in ids:
        await bot.poster.post(set_id)
    draft(bot, channel_id=bot.forum.id, thread_id=post.id)  # not posted, so not offered
    it = press(bot, channel_id=post.id)
    await more(it)
    assert "Which set" in said(it)
    buttons = it.response.send_message.call_args.kwargs["view"].children
    assert [b.set_id for b in buttons] == ids[::-1] and "UW Momo v GW" in buttons[0].item.label
    it = press(bot, channel_id=post.id)
    await buttons[1].callback(it)
    assert it.response.send_modal.call_args.args[0].set_id == ids[0]
    bot.store.forget_set(ids[1])
    it = press(bot, channel_id=post.id)
    await more(it)
    assert it.response.send_modal.call_args.args[0].set_id == ids[0]
    it = press(bot, channel_id=CHANNEL)
    await more(it)
    assert "Use this in a thread" in said(it)
    bot.closer.stop()


async def test_whoever_ends_voting_hears_when_the_summary_cannot_be_posted(bot):
    set_id, _, thread_id = await voting(bot)
    moderator = press(bot, user_id=77, channel_id=thread_id)
    moderator.permissions = discord.Permissions(manage_threads=True)
    await ThreadButton("endnow", set_id, bot.store.get(set_id).ends_at).callback(moderator)
    thread = bot.channel.threads[0]
    thread.fail[len(thread.messages)] = error(discord.Forbidden, 403)
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "paused"
    told = moderator.edit_original_response.call_args.kwargs
    assert "not allowed to post" in told["content"] and told["view"].children

    bot.poster.panels.clear()  # as after a restart
    thread.fail[len(thread.messages)] = error(discord.Forbidden, 403)
    again = press(bot, user_id=77, channel_id=thread_id)
    again.permissions = discord.Permissions(manage_threads=True)
    again.response.send_message.side_effect = lambda *a, **k: calls.append(bot.poster.queue.qsize())
    calls, waiting = [], bot.poster.queue.qsize()
    await ThreadButton("end", set_id).callback(again)
    await bot.poster.post(set_id)
    assert "not allowed to post" in again.edit_original_response.call_args.kwargs["content"]
    assert calls == [waiting]  # answered before it was queued
    assert bot.poster.queue.qsize() == waiting + 1
    moderator = again
    assert bot.poster.resume(set_id)
    await bot.poster.post(set_id)
    assert "Done" in moderator.edit_original_response.call_args.kwargs["content"]
    assert bot.store.get(set_id).status == "closed"


async def test_results_say_which_of_several_sets_they_are_for(bot):
    post, (first, second) = await two_sets(bot)
    for set_id in (first, second):
        await bot.poster.post(set_id)
    for set_id in (first, second):
        bot.closer.end(set_id)
        await bot.poster.post(set_id)
    by_id = {m.id: m for m in post.messages}
    for set_id in (first, second):
        embed = by_id[bot.store.last_message(set_id, "summary")].embeds[0]
        assert f"/{post.id}/{bot.store.last_message(set_id, 'intro')})" in embed.description
    bot.closer.stop()


async def test_a_single_sets_results_have_no_such_link(bot):
    set_id, _, _ = await voting(bot)
    bot.closer.end(set_id)
    await bot.poster.post(set_id)
    summary = bot.store.last_message(set_id, "summary")
    [message] = [m for m in bot.channel.threads[0].messages if m.id == summary]
    assert "start of this set" not in message.embeds[0].description


def test_embed_links_is_not_blamed_for_missing_send_messages():
    perms = discord.Permissions.all_channel()
    perms.update(send_messages=False, embed_links=False)
    needs = ("send_messages", "embed_links")
    assert missing(perms, needs) == ["Send Messages"]
    perms.update(send_messages=True)
    assert missing(perms, needs) == ["Embed Links"]


async def test_the_panel_has_the_same_order_everywhere(bot):
    def order(channel_id):
        view = render(bot, draft(bot, channel_id=channel_id), press(bot).user)
        _, *below = view.to_components()  # the box comes first
        return [row["components"][0]["custom_id"].split(":")[1:3] for row in below]

    text, forum = ([a if a != "panel" else b for a, b in order(c)] for c in (CHANNEL, bot.forum.id))
    assert text == ["channel", "turns", "create"]
    assert forum == ["channel", "place", "turns", "create"]


def changes(view):
    """What each button in the box changes, by the heading beside it."""
    sections = [i for i in view.walk_children() if isinstance(i, discord.ui.Section)]
    return {
        s.children[0].content.split("**")[1]: (s.accessory.item.label, s.accessory.action)
        for s in sections
    }


async def test_every_setting_has_its_button_beside_it(bot):
    who = press(bot).user
    view = render(bot, draft(bot, pre_total=8, pre_six=2), who)
    assert changes(view) == {
        "Preboard: 8 hands": ("Change", "pre"),
        "Postboard hands": ("Add sideboarding", "board"),
        "Deck": ("Change", "deck"),
        "Names, thread and time": ("Change", "names"),
    }
    assert rows(view)["Preboard"] == "6 at 7 cards, 2 at 6, 0 at 5"
    s = draft(bot, board_text=SWAPS, pre_total=0, post_total=1)
    view = render(bot, s, who)
    assert changes(view) == {
        "Preboard": ("Change", "pre"),
        "Postboard: 1 hand": ("Change", "post"),
        "Sideboarding": ("Change", "board"),
        "Deck": ("Change", "deck"),
        "Names, thread and time": ("Change", "names"),
    }
    assert rows(view)["Preboard"] == "No hands" and rows(view)["Sideboarding"] == "1 out, 1 in"
    assert "```\n-1 Get Lost\n+1 Seam Rip\n```" in text_of(view)
    where = rows(view)["Names, thread and time"]
    assert where == f"Thread: {name_for(s)}\nIn <#{CHANNEL}> · 3 days to vote"
    same = render(bot, draft(bot, board_text=DECK.split("\n\n")[0], post_total=1), who)
    assert rows(same)["Sideboarding"] == "No changes" and "```" not in text_of(same)


async def test_names_are_shown_as_typed(bot):
    s = draft(bot, deck_name="*a*", opponent="_b_", thread_name="~~c~~")
    title = r"\*a\* v \_b\_"
    text = text_of(render(bot, s, press(bot).user))
    assert f"### {title}\n" in text and r"Thread: \~\~c\~\~" in text
    assert text_of(panel.render_next(s, [])).startswith(f"-# {title}\n")


async def test_a_channel_problem_is_never_cut_off(bot):
    swaps = "\n".join(f"-1 Nothing like this card {i}" for i in range(40))
    s = draft(bot, board_text=f"{swaps}\n+1 Seam Rip", post_total=1)
    bot.channel.perms["me"] = discord.Permissions(view_channel=True)
    fix = rows(render(bot, s, press(bot).user))["⛔ Fix before posting"]
    assert "Create Public Threads" in fix and fix.endswith("…")


async def test_mistakes_come_right_after_the_deck_names(bot):
    s = draft(bot, board_text="-1 Momo\n-1 Get Lost\n+1 Seam Rip", post_total=8)
    view = render(bot, s, press(bot).user)
    texts = text_of(view).split("\n")
    assert texts[:2] == ["### UW Momo v GW Offense", "**⛔ Fix before posting**"]
    assert "Nothing is posted" not in text_of(view) and create_disabled(view)
    assert rows(view)["Sideboarding"] == "Needs fixing: 2 out, 1 in"
    assert view.children[0].accent_colour == 0xDD2E44


def on_discord(it, view):
    """The interaction's message, as Discord would send it back."""
    layout = isinstance(view, discord.ui.LayoutView)
    made = [discord.components._component_factory(c) for c in view.to_components()]
    flags = discord.MessageFlags(components_v2=layout)
    it.message = SimpleNamespace(id=1, flags=flags, components=made, embeds=[])


async def test_after_a_restart_everything_on_the_setup_messages_still_works(bot, monkeypatch):
    client = MulliganBot(Config("token"), bot.conn)
    client.register()
    store = client._connection._view_store
    forum_post(bot)
    s = draft(bot, channel_id=bot.forum.id, board_text=SWAPS, post_total=8)
    bot.forum.perms["me"] = discord.Permissions(view_channel=True)  # shows Check again
    done = []

    async def pressed(self, interaction):
        done.append(self.custom_id)

    for kind in (ChannelPicker, PlacePicker, TurnsPicker, PanelButton, ResumeButton):
        monkeypatch.setattr(kind, "pressed", pressed)
    old = discord.ui.View(timeout=None)  # a button from before this layout
    old.add_item(button("post", s.id))
    resume = only_text("Stopped.", ResumeButton(s.id), layout=True)["view"]
    who = press(bot).user
    for view in (render(bot, s, who), panel.render_next(s, []), resume, old):
        ids, done[:] = [i.custom_id for i in parts(view)], []
        for item in parts(view):
            it = press(bot)
            on_discord(it, view)
            kind = item.item.type.value
            it.data = {"custom_id": item.custom_id, "component_type": kind, "values": []}
            it.data["resolved"] = {}
            store.dispatch_dynamic_items(kind, item.custom_id, it)
        for _ in range(5):
            await asyncio.sleep(0)
        assert done == ids and ids


async def test_a_setup_message_from_before_this_layout_changes_to_it(bot):
    """Discord refuses the new layout next to normal text or an embed, so those have to go."""
    s = draft(bot, board_text=SWAPS, post_total=8)
    for action in ("menu", "overview", "check", "cancel"):
        it = press(bot)
        await button(action, s.id).callback(it)
        new = it.edit_original_response.call_args.kwargs
        assert new["content"] is new["embed"] is None
        assert isinstance(new["view"], discord.ui.LayoutView)
    assert text_of(new["view"]) == "Cancelled. Nothing was posted." and not parts(new["view"])


async def test_no_hand_is_all_lands_from_the_panel_or_from_more_hands(bot):
    s = draft(bot, deck="4 Opt\n56 Plains\nSideboard\n4 Duress", pre_total=30)
    await bot.cards.learn(["Opt", "Plains"])  # the panel does this when it is drawn
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    _, confirm = await ask_more(bot, s.id, "post", "30", swaps="-4 Opt\n+4 Duress")
    await confirm.callback(press(bot, channel_id=bot.store.get(s.id).thread_id))
    hands = [r.hand for r in bot.store.results(s.id)]
    assert len(hands) == 60 and not any(set(h.cards) == {"Plains"} for h in hands)
    bot.closer.stop()


async def test_more_preboard_hands_look_up_cards_that_could_not_be_before(bot):
    s = draft(bot, deck="4 Opt\n56 Plains", pre_total=1)
    bot.cards._fetch = AsyncMock(side_effect=aiohttp.ClientError)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    it, _ = await ask_more(bot, s.id, "pre", "30")
    assert "couldn't reach Scryfall" in said(it)
    bot.cards._fetch = AsyncMock(side_effect=bot.scryfall)
    it, confirm = await ask_more(bot, s.id, "pre", "30")
    assert "Scryfall" not in said(it)
    await confirm.callback(press(bot, channel_id=bot.store.get(s.id).thread_id))
    hands = [r.hand for r in bot.store.results(s.id)][1:]
    assert len(hands) == 30 and not any(set(h.cards) == {"Plains"} for h in hands)
    bot.closer.stop()


async def test_a_list_over_the_limits_is_not_looked_up_or_posted(bot):
    big = "\n".join(f"2 Card {i}" for i in range(130))
    shown = await start(bot, press(bot), cards=big)
    assert "260 cards. The limit is 250" in rows(shown["view"])["⛔ Fix before posting"]
    assert create_disabled(shown["view"])
    bot.cards._fetch.assert_not_called()
    await button("create", 1).callback(press(bot))
    assert bot.store.get(1).status == "draft"
    await fill(form_for("board", bot.store.get(1)), press(bot), cards="-1 Card 1\n+1 Opt")
    bot.cards._fetch.assert_not_called()

    it = press(bot)
    await fill(form_for("board", bot.store.get(1)), press(bot), cards="")
    await fill(form_for("deck", bot.store.get(1)), it, cards=DECK)
    assert not create_disabled(it.edit_original_response.call_args.kwargs["view"])
    bot.cards._fetch.reset_mock()
    it = press(bot)
    await fill(form_for("board", bot.store.get(1)), it, cards=big)
    shown = it.edit_original_response.call_args.kwargs
    assert "postboard list has 260 cards" in rows(shown["view"])["⛔ Fix before posting"]
    assert create_disabled(shown["view"])
    bot.cards._fetch.assert_not_called()

    # Without a sideboard any card may come in, so ins alone could be a very long list.
    s = draft(bot, deck="60 Plains", board_text="\n".join(f"+1 Card {i}" for i in range(300)))
    await panel.refresh(press(bot), s.id)
    assert bot.store.card_rows(["card 1"]) == {}


@pytest.mark.parametrize(
    ("deck", "swaps"),
    [
        ("60 Plains\nSideboard\n9 Opt", "-2 Plains\n+1 Opt"),
        ("45 Plains\nSideboard\n60 Opt", "-1 Plains\n+1 Opt"),
    ],
)
async def test_sets_from_before_the_rules_can_get_more_hands(bot, monkeypatch, deck, swaps):
    check = panel.set_check
    monkeypatch.setattr(panel, "set_check", lambda s: dataclasses.replace(check(s), problems=[]))
    s = draft(bot, deck=deck, pre_total=1, board_text=swaps, post_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    assert bot.store.get(s.id).status == "voting"
    for board in ("pre", "post"):
        it, confirm = await ask_more(bot, s.id, board, "1")
        assert confirm is not None and "Nothing was added" not in said(it)
    bot.closer.stop()


async def test_new_sideboarding_for_a_posted_set_follows_the_rules(bot):
    s = draft(bot, deck="60 Plains\nSideboard\n9 Opt", pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    it, confirm = await ask_more(bot, s.id, "post", "1", swaps="-2 Plains\n+1 Opt")
    assert "59 cards after sideboarding: 1 in, 2 out." in said(it) and confirm is None
    it, confirm = await ask_more(bot, s.id, "post", "1", swaps="-1 Plains\n+2 Opt")
    assert "61 cards after sideboarding: 2 in, 1 out." in said(it) and confirm is not None
    bot.closer.stop()


async def test_a_deck_against_the_rules_is_not_posted(bot):
    shown = await start(bot, press(bot), cards="59 Plains\nSideboard\n16 Opt")
    fix = rows(shown["view"])["⛔ Fix before posting"]
    assert "59 cards" in fix and "16 cards" in fix and create_disabled(shown["view"])
    assert rows(shown["view"])["Deck"] == "Needs fixing: 59 cards + 16 sideboard"
    await button("create", 1).callback(press(bot))
    assert bot.store.get(1).status == "draft"


async def test_more_hands_refuse_a_postboard_list_over_the_limits(bot):
    s = draft(bot, deck="60 Plains", pre_total=1)
    await button("create", s.id).callback(press(bot))
    await bot.poster.post(s.id)
    bot.cards._fetch.reset_mock()
    big = "\n".join(f"2 Card {i}" for i in range(130))
    it, confirm = await ask_more(bot, s.id, "post", "1", swaps=big)
    assert "Nothing was added" in said(it) and "The limit is 250" in said(it)
    assert confirm is None and bot.store.get(s.id).board_text == ""
    await ask_more(bot, s.id, "post", "1", swaps="\n".join(f"+1 Card {i}" for i in range(300)))
    bot.cards._fetch.assert_not_called()
    bot.closer.stop()
