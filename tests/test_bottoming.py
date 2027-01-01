"""Asking which cards go on the bottom, and showing it."""

import json
import time
from types import SimpleNamespace

import discord
import pytest

from bot.poster import Poster
from bot.results import bottomed_embeds
from bot.voting import PeekButton, ShowVotesButton, VoteButton
from tests.fakes import error, press, said
from tests.test_bot import (
    HandMessage,
    ask_more,
    check_embed,
    fields,
    peeked,
    thread_press,
    voting,
)

# Saved in the order dealt. On the hand, lands come first.
CARDS = ["Opt", "Plains", "Get Lost", "Plains", "Seam Rip", "Plains", "Snow, the *Cat*"]
ON_THE_HAND = ["Plains", "Plains", "Plains", "Get Lost", "Opt", "Seam Rip", "Snow, the *Cat*"]
LINE = "Plains ×3 · Get Lost · Opt · Seam Rip · Snow, the \\*Cat\\*"


@pytest.fixture
async def hands(bot):
    """The set, its 6- and 5-card hands, and its thread."""
    set_id, _, thread = await voting(bot)
    bot.conn.execute("UPDATE hands SET cards = ? WHERE size < 7", (json.dumps(CARDS),))
    by_size = {r.hand.size: r.id for r in bot.store.results(set_id)}
    yield SimpleNamespace(set_id=set_id, six=by_size[6], five=by_size[5], thread=thread)
    bot.closer.stop()


async def keep(message, hand, user):
    """Press Keep, and return the form."""
    it = await message.press(VoteButton(hand, True), user)
    it.response.defer.assert_not_called()
    form = it.response.send_modal.call_args.args[0]
    sent = form.to_dict()
    assert len(sent["title"]) <= 45 and len(sent["components"]) == 1
    assert len(sent["components"][0]["label"]) <= 45
    return form


async def submit(message, form, user, *places):
    """Send the form in with the cards at these places."""
    values = [str(p) for p in places]
    sent = {"type": form.choice.type.value, "custom_id": form.choice.custom_id}
    sent |= {"value": values[0] if values else None, "values": values}
    form._refresh(None, [{"type": 18, "component": sent}], {})  # as it comes from Discord
    return await message.press(SimpleNamespace(callback=form.on_submit), user)


async def bottom(bot, hands, hand, user, *places):
    message = HandMessage(bot, hands.thread)
    return await submit(message, await keep(message, hand, user), user, *places)


def options(form):
    return [(o.label, o.default) for o in form.choice.options]


async def test_the_form_lists_the_hand_and_the_vote_counts_once_it_is_sent(bot, hands):
    message = HandMessage(bot, hands.thread)
    form = await keep(message, hands.six, 1)
    assert isinstance(form.choice, discord.ui.RadioGroup) and form.choice.required
    assert options(form) == [(name, False) for name in ON_THE_HAND]
    assert form.to_dict()["title"] == "Keep (Pre) Hand 03"
    assert not bot.store.ballots(hands.set_id)  # closing it now changes nothing

    it = await submit(message, form, 1, 6)
    assert bot.store.ballot(hands.six, 1).bottom == ("Snow, the *Cat*",)
    assert message.embed.footer.text == "Voted (1): User 1"
    it.followup.send.assert_not_called()

    form = await keep(message, hands.five, 1)
    assert isinstance(form.choice, discord.ui.CheckboxGroup)
    assert (form.choice.min_values, form.choice.max_values) == (2, 2)


async def test_changing_the_choice(bot, hands):
    message = HandMessage(bot, hands.thread)
    await submit(message, await keep(message, hands.five, 1), 1, 5, 1)
    form = await keep(message, hands.five, 1)
    assert [label for label, chosen in options(form) if chosen] == ["Plains", "Seam Rip"]
    # Another copy, and the other order, is the same choice.
    it = await submit(message, form, 1, 2, 5)
    assert said(it) == "Your vote is already **Keep**."
    it = await submit(message, await keep(message, hands.five, 1), 1, 0, 1)
    assert said(it) == "Changed what you bottom."
    form = await keep(message, hands.five, 1)
    assert [chosen for _, chosen in options(form)] == [True, True] + [False] * 5

    it = await message.press(VoteButton(hands.five, False), 1)
    assert said(it) == "Changed your vote to **Mulligan**."
    form = await keep(message, hands.five, 1)
    assert not any(chosen for _, chosen in options(form))
    assert not bot.store.ballot(hands.five, 1).keep  # still, until the form is sent
    it = await submit(message, form, 1, 0, 1)
    assert said(it) == "Changed your vote to **Keep**."


@pytest.mark.parametrize("places", [(), (1,), (1, 2, 3)])
async def test_the_wrong_number_of_cards_is_refused(bot, hands, places):
    it = await bottom(bot, hands, hands.five, 1, *places)
    assert said(it) == "Your vote wasn't saved. Choose exactly 2 to bottom."
    assert not bot.store.ballots(hands.set_id)


async def test_a_vote_that_ends_or_a_set_that_goes_while_the_form_is_open(bot, hands):
    message = HandMessage(bot, hands.thread)
    form = await keep(message, hands.six, 1)
    bot.store.update(hands.set_id, ends_at=int(time.time()))
    assert said(await submit(message, form, 1, 0)) == "Voting has ended."
    assert not bot.store.ballots(hands.set_id)
    it = await message.press(VoteButton(hands.six, True), 1)
    assert said(it) == "Voting has ended."
    bot.store.delete_set(hands.set_id)
    assert "don't have this hand" in said(await submit(message, form, 1, 0))


async def test_everyone_sees_what_is_bottomed_below_each_name(bot, hands):
    message = HandMessage(bot, hands.thread)
    await submit(message, await keep(message, hands.five, 1), 1, 6, 0)
    await message.press(VoteButton(hands.five, False), 2)
    bot.store.vote(hands.five, 3, "Old vote", True, 1)
    await message.press(ShowVotesButton(hands.five, True), 9)
    assert fields(message.embed) == {
        "Keep (2)": "Old vote\nUser 1\n⬇️ Plains · Snow, the \\*Cat\\*",
        "Mulligan (1)": "User 2",
    }
    it = await submit(message, await keep(message, hands.five, 1), 1, 0, 1)
    assert "User 1\n⬇️ Plains ×2" in fields(message.embed)["Keep (2)"]
    it.followup.send.assert_not_called()  # the hand shows the change


async def test_peek_repeats_the_hand(bot, hands):
    await bottom(bot, hands, hands.six, 1, 4)
    it = press(bot, channel_id=hands.thread)
    await PeekButton(hands.six).callback(it)
    assert peeked(it) == (
        f"**(Pre) Hand 03** · 6 cards\n{LINE}\n\n**Keep (1)**\nUser 1\n⬇️ Opt\n\n"
        "**Mulligan (0)**\nNobody"
    )


async def test_long_card_names_and_many_voters_fit(bot, hands):
    names = [f"{i}{'*' * 200}" for i in range(7)]
    bot.conn.execute("UPDATE hands SET cards = ? WHERE size < 7", (json.dumps(names),))
    message = HandMessage(bot, hands.thread)
    form = await keep(message, hands.five, 1)
    assert all(len(label) <= 100 for label, _ in options(form))
    for user in range(100):
        bot.store.vote(hands.five, user, "*" * 32, True, 1, [names[user % 7], names[user % 6]])
    it = press(bot, channel_id=hands.thread)
    await PeekButton(hands.five).callback(it)
    assert " more\n\n**Mulligan (0)**" in peeked(it)
    await message.press(ShowVotesButton(hands.five, True), 1)
    check_embed(message.embed)
    bot.closer.end(hands.set_id)
    await bot.poster.post(hands.set_id)
    check_embed(bot.channel.threads[0].messages[-1].embeds[0])


async def test_the_summary_counts_each_choice(bot, hands):
    for user, places in enumerate([(5, 4), (0, 6), (6, 1), (3, 4)]):
        await bottom(bot, hands, hands.five, user, *places)
    bot.store.vote(hands.six, 8, "Mulligans", False, 1)
    bot.closer.end(hands.set_id)
    await bot.poster.post(hands.set_id)
    last = bot.channel.threads[0].messages[-1]
    assert last.kw["silent"] is True and last.embeds[0].title == "Results: bottomed cards"
    assert last.embeds[0].description.strip() == (
        f"**(Post) 02** · 5 cards\n{LINE}\n"
        "⬇️ Plains · Snow, the \\*Cat\\* (2)\n⬇️ Get Lost · Opt (1)\n⬇️ Opt · Seam Rip (1)"
    )


async def test_without_choices_the_summary_has_no_such_part(bot, hands):
    bot.store.vote(hands.six, 1, "Old vote", True, 1)
    bot.closer.end(hands.set_id)
    await bot.poster.post(hands.set_id)
    assert bot.channel.threads[0].titles[-1] == "Results: postboard"


@pytest.mark.parametrize("trouble", ["crash", "refused"])
async def test_several_pages_go_on_after_a_restart(bot, hands, trouble):
    names = [f"{i}{'x' * 99}" for i in range(7)]
    bot.conn.execute("UPDATE hands SET size = 5, cards = ?", (json.dumps(names),))
    for r in bot.store.results(hands.set_id):
        for user in range(7):
            pair = [names[user], names[(user + 1) % 7]]
            bot.store.vote(r.id, user, "V", True, 1, pair)
    bot.closer.end(hands.set_id)
    thread = bot.channel.threads[0]
    if trouble == "crash":
        thread.lose_reply_at = 13  # the first page arrives, but isn't saved
        with pytest.raises(KeyboardInterrupt):
            await bot.poster.post(hands.set_id)
    else:
        thread.fail[13] = error(discord.Forbidden, 403)
        await bot.poster.post(hands.set_id)
        assert bot.poster.resume(hands.set_id)
    await Poster(bot).post(hands.set_id)
    pages = [m.embeds[0] for m in thread.messages[12:]]
    n = len(pages)
    assert n > 1
    assert [p.title for p in pages] == [
        f"Results: bottomed cards ({i} of {n})" for i in range(1, n + 1)
    ]
    text = "".join(p.description for p in pages)
    assert text.count("** · 5 cards") == 5 and text.count("⬇️") == 35
    for page in pages:
        check_embed(page)


async def test_what_is_known_about_lands_does_not_change_the_pages(bot, hands):
    for user in range(4):
        await bottom(bot, hands, hands.five, user, user, 6)
    votes = bot.store.results(hands.set_id), bot.store.ballots(hands.set_id)
    one, other = (bottomed_embeds(*votes, lands) for lands in ({}, {"plains": True}))
    assert [len(p.description) for p in one] == [len(p.description) for p in other]


async def details(bot, set_id, action="details"):
    """Everything that Full details answers, for someone who didn't vote."""
    it = await thread_press(bot, action, set_id, user_id=77)
    calls = it.response.send_message.call_args_list + it.followup.send.call_args_list
    assert all(c.kwargs["ephemeral"] for c in calls)
    pages = [c.kwargs["embed"] for c in calls]
    for page in pages:
        check_embed(page)
    return pages


async def test_full_details_group_who_made_the_same_choice(bot, hands):
    bot.conn.execute("UPDATE hands SET on_play = 1")
    for user, places in ((1, (5, 4)), (2, (0, 6)), (3, (6, 1))):
        await bottom(bot, hands, hands.five, user, *places)
    bot.store.vote(hands.five, 4, "Old vote", True, 1)
    bot.store.vote(hands.five, 5, "*Mull*", False, 1)
    seven = bot.store.results(hands.set_id)[0].id
    for user, name in ((1, "User 1"), (2, "User 2")):
        bot.store.vote(seven, user, name, True, 1)
    bot.closer.end(hands.set_id)
    await bot.poster.post(hands.set_id)
    summary = bot.channel.threads[0].messages[9]
    assert [b.item.label for b in summary.kw["view"].children] == [
        "Who voted what",
        "Full details",
        "Deal more hands",
    ]
    (page,) = await details(bot, hands.set_id)
    assert page.title == "Full details"
    parts = page.description.strip().split("\n\n")
    assert len(parts) == 5
    assert parts[0].endswith("\n**Keep (2):** User 1, User 2") and "⬇️" not in parts[0]
    assert parts[1].endswith("\nNo votes")
    message = bot.store.results(hands.set_id)[-1].message_id
    url = f"https://discord.com/channels/99/{hands.thread}/{message}"
    assert parts[4] == (
        f"🟥 **[(Post) Hand 02]({url})** · 5 cards · on the play\n{LINE}\n"
        "**Mulligan (1):** \\*Mull\\*\n"
        "**Keep (4)**\n"
        "**User 2, User 3**\nPlains ×2 · Get Lost · Opt · Seam Rip\n"
        "⬇️ Plains · Snow, the \\*Cat\\*\n"
        "**User 1**\nPlains ×3 · Get Lost · Snow, the \\*Cat\\*\n⬇️ Opt · Seam Rip\n"
        "**Old vote**"
    )


async def test_full_details_of_big_hands_take_several_pages_without_losing_anyone(bot, hands):
    bot.conn.execute("UPDATE hands SET size = 5")
    pairs = [(a, b) for a in range(7) for b in range(a)]
    names = [f"{i}{'x' * 40}" for i in range(7)]
    bot.conn.execute("UPDATE hands SET cards = ?", (json.dumps(names),))
    for r in bot.store.results(hands.set_id):
        for user, (a, b) in enumerate(pairs):
            bot.store.vote(r.id, user, f"Voter {user:02d}", True, 1, [names[a], names[b]])
    pages = await details(bot, hands.set_id)
    assert len(pages) > 5
    text = "".join(p.description for p in pages)
    assert all(text.count(f"Voter {user:02d}") == 5 for user in range(len(pairs)))
    assert text.count("⬇️") == 5 * len(pairs) and "…" not in text


@pytest.mark.parametrize("action", ["details", "voters"])
async def test_hands_are_not_listed_before_they_are_posted(bot, hands, action):
    bot.closer.end(hands.set_id)
    await bot.poster.post(hands.set_id)
    _, confirm = await ask_more(bot, hands.set_id, "pre", "1")
    await confirm.callback(press(bot, channel_id=hands.thread))
    (page,) = await details(bot, hands.set_id, action)
    assert page.description.count("No votes") == 5 and "/None" not in page.description
    await bot.poster.post(hands.set_id)
    (page,) = await details(bot, hands.set_id, action)
    assert page.description.count("No votes") == 6 and "/None" not in page.description
