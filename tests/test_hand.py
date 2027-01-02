"""Hands whose card names fold open, in Discord's newer message format."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import discord
import pytest
from discord.http import handle_message_parameters

from bot.cards import ASK_AGAIN_S, PAUSE_S, REFRESH_S, match_up
from bot.hand import NO_PICTURE, HandView
from bot.poster import Poster
from bot.text import inert
from bot.voting import BottomForm, PeekButton, ShowVotesButton, VoteButton, vote_view
from engine.deal import Board
from engine.deal import Hand as DealtHand
from tests.fakes import FakeThread, as_read, error, press, said
from tests.test_bot import check_hand, created, voting

LINK = "https://cards.scryfall.io/grid/front/a/b/{}.webp?1"


def card(name, **more):
    return {"name": name, "type_line": "Instant", "image_uris": {"grid": LINK.format(name)}} | more


class Hand:
    """A hand's message in its thread, changed by whoever presses its buttons."""

    def __init__(self, bot, hand):
        self.bot, self.id = bot, hand
        self.thread = bot.channel.threads[0]
        row = bot.conn.execute("SELECT message_id FROM posts WHERE hand_id = ?", (hand,))
        message_id = row.fetchone()[0]
        self.message = next(m for m in self.thread.messages if m.id == message_id)
        self.view = self.message.kw["view"]

    async def press(self, button, user=1):
        it = press(self.bot, user_id=user, channel_id=self.thread.id)
        it.message = SimpleNamespace(**as_read(None, self.view))
        await button.callback(it)
        if call := it.edit_original_response.call_args:
            assert set(call.kwargs) == {"view"}  # an embed would be refused
            self.view = call.kwargs["view"]
            check_hand(self.view)
        return it

    @property
    def parts(self):
        return self.view.to_components()[0]["components"]

    @property
    def votes(self):
        return self.parts[-1]["content"]

    @property
    def folds(self):
        """What is inside each card's fold, by name."""
        return {item["label"]: item["components"] for item in self.parts[1]["items"]}

    @property
    def buttons(self):
        return [b["label"] for b in self.view.to_components()[1]["components"]]


async def test_a_hand_lists_its_cards_and_who_voted(bot):
    _, hand, _ = await voting(bot)
    hand = Hand(bot, hand)
    assert [p["type"] for p in hand.parts] == [10, 24, 10]
    assert hand.message.kw["silent"] is True and hand.message.kw["nonce"]
    assert hand.votes == "-# Voted (0)"  # from the start, so that the first vote moves less
    assert hand.buttons == ["Keep", "Mulligan", "Peek", "Show everyone"]
    cards = hand.folds
    it = await hand.press(VoteButton(hand.id, True), 2)
    it.followup.send.assert_not_called()
    await hand.press(VoteButton(hand.id, False), 1)
    assert hand.votes == "-# Voted (2): User 1, User 2" and hand.folds == cards
    assert said(await hand.press(VoteButton(hand.id, True), 1)) == "Changed your vote to **Keep**."
    await hand.press(VoteButton(hand.id, False), 1)

    await hand.press(ShowVotesButton(hand.id, True), 3)
    assert hand.votes == "**Keep (1)**\nUser 2\n**Mulligan (1)**\nUser 1"
    assert hand.buttons == ["Keep", "Mulligan", "Hide votes"] and hand.folds == cards
    await hand.press(ShowVotesButton(hand.id, False), 3)
    assert hand.votes == "-# Voted (2): User 1, User 2"
    it = await hand.press(PeekButton(hand.id), 3)
    it.response.send_modal.assert_called_once()


async def test_bottomed_cards_show_after_the_form(bot):
    set_id, *_ = await voting(bot)
    six = Hand(bot, next(r.id for r in bot.store.results(set_id) if r.hand.size == 6))
    names = ["Opt", "Plains", "Plains", "Plains", "Plains", "Plains", "Snow, the *Cat*"]
    form = BottomForm(six.id, bot.store.hand(six.id), {}, ())
    form.cards, form.choice = names, SimpleNamespace(value="6")
    await six.press(SimpleNamespace(callback=form.on_submit))
    assert six.votes == "-# Voted (1): User 1"
    await six.press(ShowVotesButton(six.id, True))
    assert "**Keep (1)**\nUser 1\n⬇️ Snow, the \\*Cat\\*\n" in six.votes


async def test_each_fold_has_the_cards_picture_or_says_there_is_none(bot):
    async def scryfall(names):
        reply = await bot.scryfall(names)
        reply["data"] = [card(c["name"], type_line=c["type_line"]) for c in reply["data"]]
        reply["data"] = [
            c if c["name"] != "Get Lost" else c | {"image_uris": None} for c in reply["data"]
        ]
        return reply

    bot.cards._fetch = AsyncMock(side_effect=scryfall)
    set_id, _ = await created(bot, deck="1 Plains\n1 Get Lost\n1 Typo\n4 Opt\n53 Opt")
    bot.conn.execute("UPDATE hands SET cards = ?", (json.dumps(["Plains", "Get Lost", "Typo"]),))
    await bot.poster.post(set_id)
    hand = Hand(bot, bot.store.results(set_id)[0].id)
    none = [{"type": 10, "content": NO_PICTURE}]
    assert hand.folds["Get Lost"] == hand.folds["Typo"] == none
    picture = {"media": {"url": LINK.format("Plains")}, "description": "Plains"}
    assert hand.folds["Plains"] == [{"type": 12, "items": [picture]}]


async def test_names_cannot_add_links_mentions_or_formatting(bot):
    _, hand, thread = await voting(bot)
    hand = Hand(bot, hand)
    bot.store.vote(hand.id, 1, "[a](b) *x* [c](https://e.example)", True, 1)
    bot.store.vote(hand.id, 2, "# <@5> <t:0:R> @everyone", False, 1)
    await hand.press(VoteButton(hand.id, True), 3)
    for show in (False, True):
        await hand.press(ShowVotesButton(hand.id, show), 3)
        assert "\\[c\\](https\\://e\\.example)" in hand.votes and "\\*x\\*" in hand.votes
        assert "\\# \\<\\@5\\> \\<t\\:0\\:R\\> \\@everyone" in hand.votes
    cards = ["<@5>", "https://e.example", *["Opt"] * 5]
    bot.conn.execute("UPDATE hands SET cards = ?", (json.dumps(cards),))
    bot.store.vote(hand.id, 4, "Bob", True, 1, cards[:2])
    await hand.press(VoteButton(hand.id, True), 3)
    assert "⬇️ \\<\\@5\\> · https\\://e\\.example" in hand.votes
    assert inert("a\nb - c #1") == "a b - c #1" and inert("7. Bob") == "7\\. Bob"


async def test_many_long_names_fit_and_nobody_is_cut_in_half(bot):
    set_id, *_ = await voting(bot)
    five = next(r.id for r in bot.store.results(set_id) if r.hand.size == 5)
    cards = [f"{i}" + "*" * 99 for i in range(7)]
    bot.store.update(set_id, opponent="*" * 80)
    bot.conn.execute("UPDATE hands SET cards = ?", (json.dumps(cards),))
    for user in range(100):
        keep = user % 2 == 0
        bot.store.vote(five, user, "*" * 28 + f"{user:04d}", keep, 1, cards[:2] if keep else ())
    hand = Hand(bot, five)
    await hand.press(ShowVotesButton(five, False))
    assert hand.votes.startswith("-# Voted (100): ")
    *names, last = hand.votes.split(": ")[1].split(", ")
    assert all(len(name) == 60 for name in names) and last == f"…and {100 - len(names)} more"
    await hand.press(ShowVotesButton(five, True))
    assert hand.votes.count("…and ") == 2


@pytest.mark.parametrize("when", ["posting", "voting"])
async def test_a_hand_that_discord_refuses_shows_plain_names(bot, monkeypatch, when):
    set_id, _ = await created(bot)
    if when == "voting":
        await bot.poster.post(set_id)
    refused = error(discord.HTTPException, 400)
    if when == "posting":
        real = FakeThread.send

        async def send(self, **kw):
            if getattr(kw.get("view"), "folds", False):
                raise refused
            return await real(self, **kw)

        monkeypatch.setattr(FakeThread, "send", send)
        await bot.poster.post(set_id)
        assert bot.store.get(set_id).status == "voting"
        hand = Hand(bot, bot.store.results(set_id)[0].id)
    else:
        hand = Hand(bot, bot.store.results(set_id)[0].id)
        it = press(bot, channel_id=hand.thread.id)
        it.message = SimpleNamespace(**as_read(None, hand.view))
        it.edit_original_response.side_effect = [refused, None]
        await VoteButton(hand.id, True).callback(it)
        it.followup.send.assert_not_called()
        hand.view = it.edit_original_response.call_args.kwargs["view"]
    assert [p["type"] for p in hand.parts] == [10, 10, 10]
    assert hand.parts[1]["content"].count("- Plains") >= 1
    assert len(hand.parts[1]["content"].split("\n")) == 7
    check_hand(hand.view)


async def test_after_a_crash_hands_in_both_formats_are_recognized(bot):
    set_id, _ = await created(bot)
    posts = [p for p in bot.store.unsent(set_id) if p.hand_id]
    await bot.poster.post(set_id)
    thread = bot.channel.threads[0]
    # As if the bot stopped before it could save these, and the second was from an older version.
    bot.conn.execute("UPDATE posts SET message_id = NULL WHERE hand_id >= ?", (posts[-2].hand_id,))
    bot.conn.execute("UPDATE posts SET message_id = NULL WHERE kind = 'closing'")
    bot.conn.execute("UPDATE sets SET status = 'posting'")
    old = Hand(bot, posts[0].hand_id).message
    last = [m for m in thread.messages if not m.embeds][-1]
    vars(last).update(as_read(discord.Embed(title="A hand"), vote_view(posts[-1].hand_id)))
    before = len(thread.messages)
    await Poster(bot).post(set_id)
    assert len(thread.messages) == before and old in thread.messages
    assert bot.store.get(set_id).status == "voting"


async def test_buttons_work_through_discord_py_itself(bot, monkeypatch):
    """It doesn't know the part that folds, and has to skip it when it reads the message."""
    _, hand, _ = await voting(bot)
    sent = handle_message_parameters(view=Hand(bot, hand).view).payload
    assert sent["flags"] == 1 << 15 and not sent.get("embeds")
    user = {"id": "1", "username": "a", "discriminator": "0", "avatar": None}
    message = {"id": "9", "channel_id": "3", "author": user, "content": "", "embeds": []}
    message |= {"timestamp": "2027-01-01T00:00:00+00:00", "edited_timestamp": None, "type": 0}
    message |= {"mentions": [], "mention_roles": [], "attachments": [], "pinned": False}
    message |= {"mention_everyone": False, "tts": False, **sent}
    state = discord.Client(intents=discord.Intents.none())._connection
    state._view_store.add_dynamic_items(VoteButton, PeekButton, ShowVotesButton)
    pressed = []

    async def callback(self, interaction):
        pressed.append((type(self), self.hand_id, interaction.message.flags.components_v2))

    monkeypatch.setattr("bot.ui.Pressable.callback", callback)
    for button in sent["components"][1]["components"]:
        press = {"id": "8", "application_id": "1", "type": 3, "token": "t", "version": 1}
        press |= {"channel_id": "3", "channel": {"id": "3", "type": 1}, "user": user}
        press |= {"message": message, "data": {"component_type": 2, **button}, "entitlements": []}
        press |= {"authorizing_integration_owners": {}, "attachment_size_limit": 1}
        it = discord.Interaction(data=press, state=state)
        state._view_store.dispatch_view(2, button["custom_id"], it)
    for _ in range(5):
        await asyncio.sleep(0)
    kinds = [VoteButton, VoteButton, PeekButton, ShowVotesButton]
    assert pressed == [(kind, hand, True) for kind in kinds]
    read = discord.Message(state=state, channel=it.channel, data=message)
    assert f"mull:vote:{hand}:keep" in [b.custom_id for b in read.components[1].children]


# ------------------------------------------------------------------------------- the pictures


def test_the_picture_is_the_whole_card_and_the_front():
    faces = [{"image_uris": {"grid": "front"}}, {"image_uris": {"grid": "back"}}]
    data = [
        card("A"),
        {"name": "B // B2", "type_line": "Instant // Land", "card_faces": faces},
        {"name": "C", "type_line": "Land"},
    ]
    found = match_up({"a": "A", "b": "B", "c": "C"}, {"not_found": [], "data": data})
    assert [found[key][2] for key in "abc"] == [LINK.format("A"), "front", ""]


async def test_known_cards_are_asked_about_once_more_for_their_picture(bot, monkeypatch):
    bot.conn.execute("INSERT INTO cards (key, land, land_back, checked_at) VALUES ('opt', 0, 0, 1)")
    bot.cards._fetch = AsyncMock(side_effect=aiohttp.ClientConnectionError())
    clock = SimpleNamespace(now=1000.0, time=time.time)
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr("bot.cards.time", clock)  # only there: asyncio needs the real one
    for _ in range(2):
        assert await bot.cards.learn(["Opt"])  # all that the setup needs is known
    bot.cards._fetch.assert_called_once()  # and it doesn't wait for a picture every time
    assert not await bot.cards.learn(["Opt", "Plains"])

    clock.now += PAUSE_S
    bot.cards._fetch = AsyncMock(return_value={"not_found": [{"name": "Opt"}], "data": []})
    await bot.cards.learn(["Opt"])
    assert bot.cards.lands(["Opt"]) == {"opt": False}  # not forgotten
    await bot.cards.learn(["Opt"])
    bot.cards._fetch.assert_called_once()

    bot.cards._fetch = AsyncMock(return_value={"not_found": [], "data": [card("Opt")]})
    now = int(time.time())
    bot.conn.execute("UPDATE cards SET checked_at = ?", (now - ASK_AGAIN_S - 5,))
    for _ in range(2):
        await bot.cards.learn(["Opt"])
    bot.cards._fetch.assert_called_once()
    assert bot.cards.pictures(["Opt", "Plains"]) == {"opt": LINK.format("Opt")}

    bot.conn.execute("UPDATE cards SET checked_at = ?", (now - REFRESH_S - 5,))
    await bot.cards.learn(["Opt"])
    assert bot.cards._fetch.call_count == 2


async def test_pictures_are_asked_for_again_as_soon_as_scryfall_answers(bot, monkeypatch):
    monkeypatch.setattr("bot.cards.GAP_S", 0)
    bot.conn.execute("INSERT INTO cards (key, land, land_back, checked_at) VALUES ('opt', 0, 0, 1)")
    bot.cards._fetch = AsyncMock(side_effect=aiohttp.ClientConnectionError())
    assert await bot.cards.learn(["Opt"])
    bot.cards._fetch = AsyncMock(side_effect=bot.scryfall)
    assert await bot.cards.learn(["Plains"])
    await bot.cards.learn(["Opt"])
    assert bot.cards._fetch.call_count == 2


async def test_no_warning_when_only_later_pictures_fail(bot, monkeypatch):
    monkeypatch.setattr("bot.cards.GAP_S", 0)
    names = [f"Card {i}" for i in range(80)]
    bot.conn.executemany(
        "INSERT INTO cards (key, land, land_back, checked_at) VALUES (?, 0, 0, 1)",
        [(name.lower(),) for name in names],
    )
    first = await bot.scryfall(["Plains", *names[:74]])
    bot.cards._fetch = AsyncMock(side_effect=[first, aiohttp.ClientConnectionError()])
    assert await bot.cards.learn(["Plains", *names])
    assert bot.cards.lands(["Plains"]) == {"plains": True}


def test_the_plain_list_cuts_long_names():
    dealt = DealtHand(Board.PRE, 1, 7, True, tuple(f"{i}" + "x" * 900 for i in range(7)))
    button = VoteButton(1, True)
    check_hand(HandView(dealt, "GW", {}, {}, "-# Voted (0)", [button], folds=False))
