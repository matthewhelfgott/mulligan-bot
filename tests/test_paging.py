"""Going through Full details and Who voted what, page by page."""

import json
import re
from types import SimpleNamespace

import pytest

from bot import paging
from bot.paging import PageButton, PagePicker
from bot.text import inert
from engine.deal import Board, Hand
from engine.tally import Votes
from storage.store import HandVotes
from tests.fakes import press
from tests.test_bot import ask_more, check_embed, thread_press, voting


class Pages:
    """The private message, changed by whoever has it."""

    def __init__(self, bot, thread, embed, view):
        self.bot, self.thread, self.embed, self.view = bot, thread, embed, view
        self.content = None

    @classmethod
    async def open(cls, bot, set_id, action="details", user=77):
        it = await thread_press(bot, action, set_id, user_id=user)
        (call,) = it.response.send_message.call_args_list
        it.followup.send.assert_not_called()
        assert call.kwargs["ephemeral"] is True
        view = call.kwargs.get("view")
        self = cls(bot, bot.store.get(set_id).thread_id, call.kwargs["embed"], view)
        self.check()
        return self

    def check(self):
        check_embed(self.embed)
        if self.view:
            ids = [i.custom_id for i in self.view.children]
            assert len(set(ids)) == len(ids) and max(map(len, ids)) <= 100
            if self.picker:
                lines = self.picker.item.options
                assert 2 <= len(lines) <= 25 and sum(o.default for o in lines) == 1
                assert len({o.value for o in lines}) == len(lines)

    @property
    def picker(self):
        return next((i for i in self.view.children if isinstance(i, PagePicker)), None)

    @property
    def where(self):
        return self.embed.footer.text

    @property
    def hands(self):
        return re.findall(r"\[(\((?:Pre|Post)\) Hand \d+)\]", self.embed.description)

    async def press(self, item, **data):
        """As if the bot has restarted: only the ID of what is pressed is known."""
        it = press(self.bot, user_id=77, channel_id=self.thread)
        cls = type(item)
        match = cls.__discord_ui_compiled_template__.fullmatch(item.custom_id)
        again = await cls.from_custom_id(it, item.item, match)
        again._refresh_state(it, data)  # as discord.py does, with what was chosen in a menu
        await again.callback(it)
        it.response.send_message.assert_not_called()
        new = it.response.edit_message.call_args.kwargs
        self.embed, self.view = new["embed"], new["view"]
        self.content = new.get("content")
        if self.embed:
            self.check()

    def button(self, label):
        return next(
            i
            for i in self.view.children
            if isinstance(i, PageButton) and i.item.label == label and not i.item.disabled
        )

    def has(self, label):
        buttons = [i for i in self.view.children if isinstance(i, PageButton)]
        assert [b.item.label for b in buttons] == ["Previous", "Next"]  # always both in place
        return not next(b for b in buttons if b.item.label == label).item.disabled

    async def next(self):
        await self.press(self.button("Next"))

    async def previous(self):
        await self.press(self.button("Previous"))

    async def jump(self, label):
        picker = self.picker
        value = next(o.value for o in picker.item.options if o.label == label)
        await self.press(picker, values=[value])


async def all_pages(bot, set_id, action="details"):
    """The embeds of every page, also checked on the way back."""
    pages = await Pages.open(bot, set_id, action)
    found = [pages.embed]
    while pages.view and pages.has("Next"):
        await pages.next()
        found.append(pages.embed)
    for earlier in found[-2::-1]:
        await pages.previous()
        assert pages.embed == earlier
    return found


@pytest.fixture
async def big(bot):
    """Three preboard and two postboard hands that don't fit in one message together."""
    set_id, _, thread = await voting(bot)
    bot.conn.execute(
        "UPDATE hands SET cards = ?", (json.dumps([f"{i}{'x' * 90}" for i in "abcdefg"]),)
    )
    for r in bot.store.results(set_id):
        bot.store.vote(r.id, 1, "Ann", True, 1)
        for user in range(2, 30):
            bot.store.vote(r.id, user, f"Voter {user}", False, 1)
    yield SimpleNamespace(set_id=set_id, thread=thread)
    bot.closer.stop()


async def test_a_set_that_fits_in_one_message_has_no_buttons(bot):
    set_id, _, _ = await voting(bot)
    for action in ("details", "voters"):
        pages = await Pages.open(bot, set_id, action)
        assert pages.view is None and len(pages.hands) == 5 and not pages.where


async def test_going_through_the_pages(bot, big):
    pages = await Pages.open(bot, big.set_id)
    assert pages.embed.title == "Full details"
    assert pages.hands == ["(Pre) Hand 01", "(Pre) Hand 02", "(Pre) Hand 03"]
    assert pages.where == "(Pre) Hands 01–03 · Page 1 of 2"
    assert not pages.has("Previous")
    assert [o.label for o in pages.picker.item.options] == [
        "(Pre) Hands 01–03",
        "(Post) Hands 01–02",
    ]
    await pages.next()
    assert pages.hands == ["(Post) Hand 01", "(Post) Hand 02"]
    assert pages.where == "(Post) Hands 01–02 · Page 2 of 2" and not pages.has("Next")
    await pages.jump("(Pre) Hands 01–03")
    assert pages.where.endswith("Page 1 of 2")
    await pages.next()
    await pages.previous()
    assert pages.where.endswith("Page 1 of 2")


@pytest.mark.parametrize(("action", "sizes"), [("details", [3, 3, 2, 3, 1]), ("voters", [6, 2, 4])])
async def test_every_hand_comes_once_and_in_order(bot, big, action, sizes):
    for board, total in (("pre", "5"), ("post", "2")):
        _, confirm = await ask_more(bot, big.set_id, board, total)
        await confirm.callback(press(bot, channel_id=big.thread))
        await bot.poster.post(big.set_id)
    for r in bot.store.results(big.set_id):
        for user in range(40):
            bot.store.vote(r.id, user, f"Somebody {user}", False, 1)
    embeds = await all_pages(bot, big.set_id, action)
    hands = [re.findall(r"\[(\(\w+\) Hand \d+)\]", e.description) for e in embeds]
    assert [len(h) for h in hands] == sizes
    wanted = [f"(Pre) Hand {n:02d}" for n in range(1, 9)] + [
        f"(Post) Hand {n:02d}" for n in range(1, 5)
    ]
    assert [name for h in hands for name in h] == wanted


async def test_pressing_twice_or_from_an_old_page_leads_to_the_same_place(bot, big):
    one, other = await Pages.open(bot, big.set_id), await Pages.open(bot, big.set_id)
    button = one.button("Next")
    await one.press(button)
    await one.press(button)
    assert one.where.endswith("Page 2 of 2") and other.where.endswith("Page 1 of 2")


async def test_changes_while_someone_is_paging(bot, big):
    pages = await Pages.open(bot, big.set_id)
    await pages.next()
    bot.store.vote(bot.store.results(big.set_id)[0].id, 2, "Voter 2", True, 2)
    bot.store.update(big.set_id, ends_at=1)
    bot.store.change_status(big.set_id, "voting", "closed")
    _, confirm = await ask_more(bot, big.set_id, "pre", "1")
    await confirm.callback(press(bot, channel_id=big.thread))
    await pages.previous()
    assert "**Keep (2):** Ann, Voter 2" in pages.embed.description
    assert pages.where == "(Pre) Hands 01–03 · Page 1 of 2"  # the new hand isn't posted yet
    await bot.poster.post(big.set_id)
    await pages.next()  # drawn before the hand was there
    assert pages.hands == ["(Pre) Hand 04"] and pages.where == "(Pre) Hand 04 · Page 2 of 3"
    await pages.next()
    assert pages.where == "(Post) Hands 01–02 · Page 3 of 3"


async def test_next_shows_a_hand_that_was_added_to_the_same_page(bot, big):
    hands = bot.store.results(big.set_id)
    bot.conn.execute("UPDATE posts SET message_id = NULL WHERE hand_id = ?", (hands[2].id,))
    pages = await Pages.open(bot, big.set_id)
    assert pages.hands == ["(Pre) Hand 01", "(Pre) Hand 02"]
    bot.conn.execute("UPDATE posts SET message_id = 5 WHERE hand_id = ?", (hands[2].id,))
    await pages.next()
    assert pages.where == "(Pre) Hands 01–03 · Page 1 of 2" and len(pages.hands) == 3
    await pages.next()
    assert pages.where == "(Post) Hands 01–02 · Page 2 of 2"


async def test_a_deleted_set_says_so_on_the_page_itself(bot, big):
    pages, other = await Pages.open(bot, big.set_id), await Pages.open(bot, big.set_id)
    bot.store.delete_set(big.set_id)
    await pages.next()
    await other.jump("(Post) Hands 01–02")
    for page in (pages, other):
        assert page.content == "I don't have this set any more."
        assert page.embed is None and page.view is None


async def test_pages_do_not_open_in_another_thread(bot, big):
    pages = await Pages.open(bot, big.set_id)
    pages.thread += 1
    await pages.next()
    assert pages.embed is None


async def test_a_long_page_has_parts_and_keeps_its_hands(bot, big):
    names = [f"{i}{'x' * 90}" for i in "abcdefg"]
    bot.conn.execute("UPDATE hands SET size = 5")
    (hand, *_) = bot.store.results(big.set_id)
    for user in range(1, 30):
        pair = [names[user % 7], names[(user + 1 + user % 5) % 7]]
        bot.store.vote(hand.id, user, f"Voter {user}", True, 1, pair)
    pages = await Pages.open(bot, big.set_id)
    first = pages.where
    assert re.fullmatch(r"\(Pre\) Hands 01–03, part 1 of \d · Page 1 of 2", first)
    await pages.next()
    assert "part 2 of" in pages.where
    title = pages.embed.description.split("\n")[0]
    assert title.startswith("🟥 **[(Pre) Hand 01](") and title.endswith(" (continued)")
    await pages.jump("(Post) Hands 01–02")
    await pages.previous()  # to the last part
    last = re.search(r"part (\d) of (\d)", pages.where)
    assert last[1] == last[2]
    # The votes changed, and the part is gone.
    for user in range(1, 30):
        bot.store.vote(hand.id, user, f"Voter {user}", False, 2)
    await pages.press(PageButton("details", "prev", hand.id, 7))
    assert pages.where == "(Pre) Hands 01–03 · Page 1 of 2"
    third = bot.store.results(big.set_id)[2].id
    await pages.press(PageButton("details", "next", third, 7))  # from the last part
    assert pages.where == "(Post) Hands 01–02 · Page 2 of 2"
    await pages.press(PageButton("details", "next", hand.id, 1))  # the other hands weren't seen
    assert pages.where == "(Pre) Hands 01–03 · Page 1 of 2" and len(pages.hands) == 3


async def test_people_with_the_same_name_are_told_apart_on_every_page(bot, big):
    post = bot.store.results(big.set_id)[-1].id
    bot.store.vote(post, 1001, "Ann", True, 1)
    pages = await Pages.open(bot, big.set_id)
    assert "Ann #0001" in pages.embed.description


async def test_a_list_of_names_that_is_too_long_says_how_many_more(bot, big):
    hand = bot.store.results(big.set_id)[0].id
    for user in range(100, 400):
        bot.store.vote(hand, user, "*" * 28 + f"{user}", False, 1)
    for action in ("details", "voters"):
        text = "".join(e.description for e in await all_pages(bot, big.set_id, action))
        more = int(re.search(r" …and (\d+) more\n", text)[1])
        assert more + text.count("\\*" * 28) == 328


@pytest.mark.parametrize("bottom", [(), ("Opt",)])  # the names are also grouped by that
async def test_names_show_exactly_as_typed_with_nothing_to_click(bot, bottom):
    names = ["[a](https://e.example)", "https://a.example/b_c", "<@5>", "<t:0:R> *x* __y__"]
    names += ["under_score", "Ann-Marie (she/her) #1", "- dash", "back\\"]
    set_id, *_ = await voting(bot)
    hand = bot.store.results(set_id)[0].id
    for user, name in enumerate(names * 2):
        name += " k" if user < len(names) else " m"
        bot.store.vote(hand, user, name, user < len(names), 1, bottom if name[-1] == "k" else ())
    for action in ("details", "voters"):
        text = (await Pages.open(bot, set_id, action)).embed.description
        for name in names:
            for vote in "km":
                (found,) = re.findall(rf"{re.escape(inert(name))} {vote}", text)
                assert re.sub(r"\\([^a-zA-Z0-9\s])", r"\1", found) == f"{name} {vote}"
        # The only links are the ones to the hands.
        links = re.findall(r"(?<!\\)\]\(|https://", text)
        assert len(links) == 2 * text.count("https://discord.com/channels/")
        assert not re.search(r"(?<!\\)<[@t]", text)


def results(pre, post):
    hands = [Hand(Board.PRE, n + 1, 7, True, ("Plains",) * 7) for n in range(pre)]
    hands += [Hand(Board.POST, n + 1, 7, True, ("Plains",) * 7) for n in range(post)]
    return [HandVotes(i, h, Votes(0, 0), 1000 + i) for i, h in enumerate(hands, 1)]


@pytest.mark.parametrize("size", [1, 2, 3, 6])
def test_the_menu_fits_for_every_mix_of_boards_and_page_size(size):
    for total in (1, 7, 24, 59, 60):
        for pre in range(total + 1):
            hands = results(pre, total - pre)
            groups = paging._groups(hands, size)
            assert [r for g in groups for r in g] == hands
            assert all(len(g) <= size and len({r.hand.board for r in g}) == 1 for g in groups)
            for at in range(len(groups)):
                options = paging._menu(groups, at)
                assert len(options) <= 25
                assert sum(o.default for o in options) == 1
                assert len({o.label for o in options}) == len(options)


def test_what_the_menu_says():
    hands = results(4, 2)
    assert paging._span(hands[:3]) == "(Pre) Hands 01–03"
    assert paging._span(hands[3:4]) == "(Pre) Hand 04"
    assert paging._span(hands[2:5]) == "(Pre) Hand 03 – (Post) Hand 01"
