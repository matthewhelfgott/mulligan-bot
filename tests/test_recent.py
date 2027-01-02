import asyncio
import re
import time
from types import SimpleNamespace

import discord
import pytest

from bot.client import MulliganBot
from bot.config import Config
from bot.panel import DeckPicker, NewSetForm, form_for
from bot.recent import MAX_DECKS, RECENT_DAYS, find_deck, recent_decks
from engine.deal import Board, Hand
from engine.decklist import MAX_LENGTH, read_decklist
from tests.fakes import (
    CHANNEL,
    DECK,
    GUILD,
    OWNER,
    SWAPS,
    FakeThread,
    error,
    make_channel,
    press,
    said,
)
from tests.test_bot import button, draft, fields, fill, labels

DAY = 24 * 3600
NOW = int(time.time())
HAND = Hand(Board.PRE, 1, 7, True, ("Plains",) * 7)
HAND_2 = Hand(Board.PRE, 2, 7, True, ("Plains",) * 7)
OTHER = DECK.replace("Get Lost", "Negate")


def posted(bot, deck=DECK, days=0, now=NOW, **values):
    """A set with hands that were dealt `days` ago."""
    s = draft(bot, deck, **values)
    used = now - days * DAY
    bot.store.start(s.id, [(HAND.board, 1, [HAND])], asked_by=OWNER, now=used, ends_at=NOW)
    return s.id


def offered(bot, name="", user_id=OWNER):
    return [d.set_id for d in recent_decks(bot, press(bot, user_id).user, NOW, name)]


async def first_page(bot, deck="UW Momo", opponent="Mono Red", user_id=OWNER):
    """The draft after page 1, and what the message shows."""
    it = press(bot, user_id)
    await fill(NewSetForm(), it, deck=deck, opponent=opponent, seven="8", six="", five="")
    set_id = bot.conn.execute("SELECT MAX(id) FROM sets").fetchone()[0]
    return set_id, it.edit_original_response.call_args.kwargs


async def pick(bot, draft_id, set_id, user_id=OWNER):
    picker, it = DeckPicker(draft_id), press(bot, user_id)
    picker.item._values = [str(set_id)]
    await picker.callback(it)
    return it


def form_of(it):
    return it.response.send_modal.call_args.args[0]


def shown(it):
    return it.edit_original_response.call_args.kwargs


def menu(view):
    return next((c.item for c in view.children if isinstance(c, DeckPicker)), None)


# ------------------------------------------------------------------------- which are offered


async def test_with_nothing_to_offer_the_message_is_as_before(bot):
    draft(bot)  # not posted
    _, message = await first_page(bot)
    assert labels(message["view"]) == ["Add decklist", "Back", "Cancel"]


async def test_the_menu_is_closed_and_nothing_is_picked(bot):
    set_id = posted(bot)
    _, message = await first_page(bot)
    select = menu(message["view"])
    assert select.placeholder == "Use a recent deck"
    (option,) = select.options
    assert (option.label, option.value, option.default) == ("UW Momo", str(set_id), False)
    rows = message["view"].to_components()
    assert [len(row["components"]) for row in rows] == [1, 3]


def test_a_deck_is_offered_for_30_days_after_its_last_hands(bot):
    old = posted(bot, days=RECENT_DAYS + 1)
    new = posted(bot, OTHER, days=RECENT_DAYS)
    assert offered(bot) == [new]
    bot.store._add_batch(old, HAND.board, 1, [HAND_2], OWNER, NOW, with_list=False)
    assert offered(bot) == [old, new]


@pytest.mark.parametrize("status", ["posting", "paused", "voting", "closing", "closed"])
def test_a_set_in_any_state_but_a_draft_counts(bot, status):
    set_id = posted(bot)
    bot.store.update(set_id, status=status)
    assert offered(bot) == [set_id]
    bot.store.update(set_id, status="dead")
    assert offered(bot) == []


def test_other_servers_are_left_out(bot):
    set_id = posted(bot)
    bot.conn.execute("UPDATE sets SET guild_id = ?", (GUILD + 1,))
    assert offered(bot) == [] and find_deck(bot, press(bot).user, NOW, set_id) is None


def test_the_same_cards_are_listed_once_as_used_last(bot):
    posted(bot, days=5)
    lines = DECK.split("\n\nSideboard\n")
    moved = "\n".join(reversed(lines[0].split("\n"))).replace("Momo, Friendly", "momo, friendly")
    newest = posted(bot, f"Deck\n{moved}\n\nSideboard\n{lines[1]}", days=1, deck_name="Momo v2")
    changed = posted(bot, DECK.replace("2 Seam Rip", "1 Seam Rip"), days=3)
    decks = recent_decks(bot, press(bot).user, NOW)
    assert [d.set_id for d in decks] == [newest, changed]
    assert decks[0].name == "Momo v2"


def test_the_name_from_page_1_comes_first_then_the_newest(bot):
    a = posted(bot, OTHER, days=1, deck_name="Izzet")
    b = posted(bot, DECK, days=9, deck_name="UW  momo")
    c = posted(bot, DECK.replace("Get Lost", "Opt"), days=5, deck_name="Elves")
    assert offered(bot, "UW Momo") == [b, a, c]
    assert offered(bot, "Nothing like it") == [a, c, b]


def test_at_most_25_lines_but_one_with_the_name_is_never_cut_off(bot):
    oldest = posted(bot, days=20, deck_name="Mine")
    ids = [
        posted(bot, DECK.replace("Get Lost", f"Card {i}"), now=NOW - i, deck_name="x")
        for i in range(30)
    ]
    assert offered(bot) == ids[:MAX_DECKS]
    assert offered(bot, "mine") == [oldest, *ids[: MAX_DECKS - 1]]


# ------------------------------------------------------------------------- who can see them


def test_decks_from_a_channel_that_someone_cant_see_are_left_out(bot):
    hidden = posted(bot)
    bot.channel.perms[501] = discord.Permissions.none()
    assert offered(bot, user_id=501) == [] and offered(bot) == [hidden]
    bot.channel.perms[501] = discord.Permissions(administrator=True)
    assert offered(bot, user_id=501) == [hidden]


def test_a_hidden_deck_doesnt_hide_the_same_one_from_elsewhere(bot):
    seen = posted(bot, days=3, channel_id=20, opponent="Elves")
    posted(bot, opponent="Secret")
    posted(bot, DECK + "\n", opponent="Secret")
    bot.channel.perms[501] = discord.Permissions.none()
    (deck,) = recent_decks(bot, press(bot, 501).user, NOW)
    assert (deck.set_id, deck.opponent) == (seen, "Elves")


async def test_a_deck_that_was_picked_is_checked_again(bot):
    hidden = posted(bot)
    draft_id, message = await first_page(bot, user_id=501)
    assert menu(message["view"])
    bot.channel.perms[501] = discord.Permissions.none()
    it = await pick(bot, draft_id, hidden, user_id=501)
    it.response.send_modal.assert_not_called()
    assert "isn't available any more" in said(it)
    assert menu(shown(it)["view"]) is None  # redrawn


async def test_a_set_from_a_private_thread_goes_by_the_channel_it_was_posted_in(bot):
    """/mulligan new in a private thread posts in a new, public thread of its channel."""
    thread = FakeThread(300, "Private")
    thread.type, thread.parent = discord.ChannelType.private_thread, bot.channel
    it = press(bot, channel_id=300)
    it.channel = thread
    await fill(NewSetForm(), it, deck="A", opponent="B", seven="1", six="", five="")
    assert bot.store.get(1).channel_id == CHANNEL
    await fill(form_for("second", bot.store.get(1)), press(bot), cards=DECK, swaps="")
    await button("create", 1).callback(press(bot))
    await bot.poster.post(1)
    assert bot.channel.made_with["type"] is discord.ChannelType.public_thread
    assert offered(bot, user_id=501) == [1]
    bot.channel.perms[501] = discord.Permissions.none()
    assert offered(bot, user_id=501) == []
    bot.closer.stop()


async def test_deleted_sets_and_channels_are_gone(bot):
    first, second = posted(bot), posted(bot, OTHER, channel_id=20)
    draft_id, _ = await first_page(bot)
    bot.store.update(first, status="voting")
    bot.store.delete_set(first)
    assert offered(bot) == [second]
    assert "isn't available" in said(await pick(bot, draft_id, first))
    other = make_channel(bot.guild, 20)
    bot.guild.get_channel = {CHANNEL: bot.channel}.get  # the forum is gone
    assert other.id == 20 and offered(bot) == []
    assert "isn't available" in said(await pick(bot, draft_id, second))


async def test_only_the_person_who_started_the_setup_can_pick(bot):
    set_id = posted(bot)
    draft_id, _ = await first_page(bot)
    it = await pick(bot, draft_id, set_id, user_id=501)
    it.response.send_modal.assert_not_called()
    assert "expired" in said(it)


# ------------------------------------------------------------------------- what a line says


def test_a_line_has_the_matchup_the_starter_if_they_voted_and_the_date(bot):
    set_id = posted(bot)
    (deck,) = recent_decks(bot, press(bot).user, NOW)
    day = time.localtime(NOW)
    date = f"{time.strftime('%b', day)} {day.tm_mday}"
    assert deck.option().description == f"v GW Offense · {date}"
    hand_id = bot.conn.execute("SELECT id FROM hands WHERE set_id = ?", (set_id,)).fetchone()[0]
    add = "INSERT INTO votes (hand_id, user_id, name, keep, voted_at) VALUES (?, ?, ?, 1, ?)"
    bot.conn.execute(add, (hand_id, 501, "Bob", 2))
    assert "Bob" not in recent_decks(bot, press(bot).user, NOW)[0].option().description
    bot.conn.execute(add, (hand_id, OWNER, "Ann", 1))
    (deck,) = recent_decks(bot, press(bot).user, NOW)
    assert deck.option().description == f"v GW Offense · Ann · {date}"


def test_a_long_line_fits_and_keeps_the_name_and_date(bot):
    set_id = posted(bot, deck_name="D" * 60, opponent="O" * 60)
    (hand_id,) = bot.conn.execute("SELECT id FROM hands WHERE set_id = ?", (set_id,)).fetchone()
    add = "INSERT INTO votes (hand_id, user_id, name, keep, voted_at) VALUES (?, ?, ?, 1, 1)"
    bot.conn.execute(add, (hand_id, OWNER, "N" * 32))
    about = recent_decks(bot, press(bot).user, NOW)[0].option().description
    assert len(about) <= 100 and re.search(r"O… · N{32} · \w+ \d+$", about)


# --------------------------------------------------------------------------- the form


async def test_picking_opens_the_deck_to_check_and_change(bot):
    pasted = "// my notes\nAbout\nName Secret tech\n\n" + DECK + "\nwhat is this line"
    old = posted(bot, pasted, board_text=SWAPS, post_total=1)
    draft_id, before = await first_page(bot, deck="uw momo")
    it = await pick(bot, draft_id, old)
    form = form_of(it)
    assert form.title == "Check your deck"
    text = form.cards.component.default
    assert read_decklist(text).main == read_decklist(DECK).main
    assert read_decklist(text).sideboard == read_decklist(DECK).sideboard
    assert not any(word in text for word in ("notes", "Secret", "what is"))
    assert form.swaps.component.default is None
    assert form.name.component.default == "uw momo"
    assert form.name.description == "For this set only."
    assert bot.store.get(draft_id).deck_text == ""  # nothing is saved yet
    # A new menu, so that the same line can be picked again.
    assert menu(shown(it)["view"]).custom_id != menu(before["view"]).custom_id
    assert DeckPicker.__discord_ui_compiled_template__.fullmatch(menu(shown(it)["view"]).custom_id)

    it = press(bot)
    edited = text.replace("1 Get Lost", "1 Negate")
    await fill(form, it, name="UW  Momo v2", cards=edited, swaps="-1 Negate\n+1 Seam Rip")
    s = bot.store.get(draft_id)
    assert (s.deck_name, s.opponent, s.deck_text) == ("UW Momo v2", "Mono Red", edited)
    assert s.post_total == 8 and "UW Momo v2" in fields(shown(it)["embed"])["Thread name"]
    was = bot.store.get(old)
    assert (was.deck_name, was.deck_text, was.board_text) == ("UW Momo", pasted, SWAPS)


async def test_the_form_says_if_the_deck_has_another_name(bot):
    old = posted(bot, deck_name="I" * 60)
    draft_id, _ = await first_page(bot)
    form = form_of(await pick(bot, draft_id, old))
    assert form.name.component.default == "UW Momo"
    assert form.name.description == f"Saved as {'I' * 60}."
    assert len(form.to_dict()["components"]) == 3


async def test_a_mistake_is_kept_to_fix(bot):
    draft_id, _ = await first_page(bot)
    old = posted(bot)
    form, it = form_of(await pick(bot, draft_id, old)), press(bot)
    await fill(form, it, name=" ", cards="5 Plains\noops", swaps=SWAPS)
    assert "at least 7" in fields(shown(it)["embed"])["⛔ Fix before posting"]
    s = bot.store.get(draft_id)
    assert s.deck_name == "UW Momo"
    assert form_for("deck", s).cards.component.default == "5 Plains\noops"


async def test_back_from_the_panel_to_another_deck_or_to_the_panel(bot):
    first = posted(bot)
    other = posted(bot, OTHER, deck_name="Izzet")
    draft_id, _ = await first_page(bot)
    it = press(bot)
    form = form_of(await pick(bot, draft_id, first))
    await fill(form, it, name="UW Momo", cards=DECK, swaps=SWAPS)
    assert labels_of_buttons(shown(it)["view"])[-3:] == ["Create thread", "Back", "Cancel"]

    it = press(bot)
    await button("menu", draft_id).callback(it)
    view = shown(it)["view"]
    assert labels_of_buttons(view) == ["Edit decklist", "Overview", "Back", "Cancel"]
    assert menu(view) and shown(it)["embed"].title == "Your decklist"

    form = form_of(await pick(bot, draft_id, other))
    assert form.name.component.default == "Izzet"  # the typed name is for the other deck
    assert form.swaps.component.default is None
    s = bot.store.get(draft_id)
    assert (s.deck_text, s.board_text) == (DECK, SWAPS)  # until the form is sent
    assert form_for("second", s).cards.component.default == DECK

    it = press(bot)
    await button("overview", draft_id).callback(it)
    assert fields(shown(it)["embed"])["Deck"] == "60 cards + 3 sideboard"
    await fill(form, press(bot), name="Izzet", cards=OTHER, swaps="")
    s = bot.store.get(draft_id)
    assert (s.deck_name, s.deck_text, s.board_text, s.post_total) == ("Izzet", OTHER, "", 0)


def labels_of_buttons(view):
    return [c.item.label for c in view.children if isinstance(c.item, discord.ui.Button)]


async def test_a_menu_that_cant_be_replaced_doesnt_stop_the_form(bot):
    old = posted(bot)
    draft_id, _ = await first_page(bot)
    picker, it = DeckPicker(draft_id), press(bot)
    picker.item._values = [str(old)]
    it.edit_original_response.side_effect = error(discord.HTTPException, 500)
    await picker.callback(it)
    assert form_of(it).title == "Check your deck"
    it.followup.send.assert_not_called()


async def test_a_very_long_list_fits_or_isnt_offered(bot):
    lines = [f"1 Long Card Name {i:04}" for i in range(160)]
    longest = "Deck\n" + "\n".join(lines)
    spare = MAX_LENGTH - len(longest)
    fits = longest.replace("Name 0000", "Name 0000" + "x" * min(spare - 20, 50))
    fits = fits.replace("Name 0001", "Name 0001" + "y" * (MAX_LENGTH - len(fits)))
    assert spare > 0 and len(fits) == MAX_LENGTH
    set_id = posted(bot, fits)
    draft_id, _ = await first_page(bot)
    form = form_of(await pick(bot, draft_id, set_id))
    assert form.cards.component.default == fits
    # Without the heading it can be pasted, but the tidied list is longer than a form takes.
    posted(bot, fits.removeprefix("Deck\n").replace("yy", "zzzz", 1), days=1)
    assert offered(bot) == [set_id]


def test_commander_and_companion_stay(bot):
    a = posted(bot, f"Companion\n1 Lurrus\n\nDeck\n{DECK}")
    b = posted(bot, f"Companion\n1 Yorion\n\nDeck\n{DECK}", days=1)
    decks = recent_decks(bot, press(bot).user, NOW)
    assert [d.set_id for d in decks] == [a, b]
    assert read_decklist(decks[0].text).companion[0].name == "Lurrus"


async def test_a_deck_that_got_too_old_since_cant_be_picked(bot):
    old = posted(bot, days=RECENT_DAYS + 1)
    draft_id, _ = await first_page(bot)
    assert "isn't available" in said(await pick(bot, draft_id, old))


async def test_a_slow_new_menu_doesnt_replace_the_panel(bot):
    """The form is sent before Discord has replaced the menu."""
    old = posted(bot)
    draft_id, _ = await first_page(bot)
    picker, it = DeckPicker(draft_id), press(bot)
    picker.item._values = [str(old)]
    slow, started = asyncio.Event(), asyncio.Event()

    async def edit(**kwargs):
        started.set()
        await slow.wait()

    it.edit_original_response.side_effect = edit
    picking = asyncio.create_task(picker.callback(it))
    await started.wait()
    await fill(form_of(it), press(bot), name="UW Momo", cards=DECK, swaps="")
    slow.set()
    await picking
    assert fields(shown(it)["embed"])["Deck"] == "60 cards + 3 sideboard"


async def test_another_deck_drops_the_name_given_to_the_thread(bot):
    first, other = posted(bot), posted(bot, OTHER, deck_name="Izzet")
    draft_id, _ = await first_page(bot)
    bot.store.edit_draft(draft_id, thread_name="Friday")
    form = form_of(await pick(bot, draft_id, first))
    await fill(form, press(bot), name="UW Momo", cards=DECK, swaps="")
    assert bot.store.get(draft_id).thread_name == "Friday"
    form = form_of(await pick(bot, draft_id, other))
    await fill(form, press(bot), name="Izzet", cards=OTHER, swaps="")
    assert bot.store.get(draft_id).thread_name is None


async def test_after_a_restart_discord_py_finds_the_menu(bot, monkeypatch):
    client = MulliganBot(Config("token"), bot.conn)
    client.register()
    store = client._connection._view_store
    _, message = await first_page(bot)
    assert menu(message["view"]) is None
    set_id = posted(bot)
    custom_id = "mull:recent:1:0a1b2c3d"
    done = []

    async def pressed(self, interaction):
        done.append((self.set_id, self.item.values))

    monkeypatch.setattr(DeckPicker, "pressed", pressed)
    it = press(bot)
    it.data = {"custom_id": custom_id, "component_type": 3, "values": [str(set_id)]}
    raw = discord.ui.Select(custom_id=custom_id, options=[discord.SelectOption(label="x")])
    view = discord.ui.View(timeout=None).add_item(raw)
    monkeypatch.setattr(discord.ui.View, "from_message", lambda *a, **k: view)
    it.message = SimpleNamespace(id=1, flags=discord.MessageFlags())
    store.dispatch_dynamic_items(3, custom_id, it)
    for _ in range(5):
        await asyncio.sleep(0)
    assert done == [(1, [str(set_id)])]


@pytest.mark.parametrize("chosen", [0, 3])
async def test_another_deck_gets_the_usual_postboard_hands(bot, chosen):
    first, other = posted(bot), posted(bot, OTHER, deck_name="Izzet")
    draft_id, _ = await first_page(bot)
    form = form_of(await pick(bot, draft_id, first))
    await fill(form, press(bot), name="UW Momo", cards=DECK, swaps=SWAPS)
    bot.store.edit_draft(draft_id, post_total=chosen)

    # Changing the same deck keeps the number that was chosen.
    form = form_for("second", bot.store.get(draft_id))
    await fill(form, press(bot), cards=DECK + "\n1 Opt", swaps=SWAPS + "\n")
    await fill(form_for("deck", bot.store.get(draft_id)), press(bot), cards=DECK)
    assert bot.store.get(draft_id).post_total == chosen

    form = form_of(await pick(bot, draft_id, other))
    swaps = "-1 Negate\n+1 Seam Rip"
    await fill(form, press(bot), name="Izzet", cards=OTHER, swaps=swaps)
    s = bot.store.get(draft_id)
    assert s.post == s.pre and s.post_total == 8
