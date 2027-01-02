"""Deleting sets: by hand, with their thread or server, and after a while."""

import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import discord
import pytest

from bot import client as bot_client
from bot.client import MulliganBot
from bot.closer import KEEP_SETS_S
from bot.config import Config
from bot.more import MoreForm
from bot.panel import DRAFT_LIFE_S
from bot.remover import Remover
from bot.results import ThreadButton
from bot.resume import ResumeButton
from bot.voting import VoteButton
from storage.store import Store
from tests.fakes import CHANNEL, GUILD, error, press, said, title_of
from tests.test_bot import button, created, draft, failing, text_of, two_sets, voting

TABLES = ("sets", "batches", "hands", "posts", "votes", "removals")
NOW = int(time.time())


def rows(bot):
    count = "SELECT COUNT(*) FROM "
    return {t: n for t in TABLES if (n := bot.conn.execute(count + t).fetchone()[0])}


async def confirm(bot, set_id, thread_id, **who):
    it = press(bot, channel_id=thread_id, **who)
    await ThreadButton("deletenow", set_id).callback(it)
    return it


async def settle(bot):
    await asyncio.wait_for(bot.remover._task, 5)


async def test_deleting_asks_first_then_removes_data_and_messages(bot):
    set_id, hand, thread_id = await voting(bot)
    bot.store.vote(hand, 5, "Ann", True, 1)
    thread = bot.channel.threads[0]
    thread.chat(2)
    it = press(bot, channel_id=thread_id)
    await bot_client.delete.callback(it)
    assert "can't be undone" in said(it) and bot.store.get(set_id)
    started = datetime.fromtimestamp(bot.store.get(set_id).created_at)
    assert f"UW Momo v GW Offense** ({started:%b %d, %H:%M})?" in said(it)
    (yes,) = it.response.send_message.call_args.kwargs["view"].children
    it = press(bot, channel_id=thread_id)
    await yes.callback(it)
    assert set(rows(bot)) == {"removals"}  # the data goes at once
    again = press(bot, channel_id=thread_id)
    await bot_client.delete.callback(again)
    assert "still removing its messages" in said(again)
    await settle(bot)
    assert rows(bot) == {}
    assert len(thread.messages) == 2 and not any(m.embeds for m in thread.messages)
    assert "messages are deleted" in it.edit_original_response.call_args.kwargs["content"]
    it = await confirm(bot, set_id, thread_id)
    assert "don't have this set" in said(it)
    it = press(bot, channel_id=thread_id)
    await VoteButton(hand, True).callback(it)
    assert "don't have this hand" in said(it)
    bot.closer.stop()


async def test_a_thread_without_saved_sets_says_so(bot):
    set_id, _, thread_id = await voting(bot)
    bot.store.forget_set(set_id)
    it = press(bot, channel_id=thread_id)
    it.channel = bot.channel.threads[0]
    await bot_client.delete.callback(it)
    assert "No set is saved in this thread." in said(it)
    it = press(bot)
    await bot_client.delete.callback(it)
    assert "Use this in the thread" in said(it)
    bot.closer.stop()


def in_files(folder, text):
    return any(text.encode() in p.read_bytes() for p in folder.glob("t.db*"))


async def test_deleted_text_leaves_the_database_files(bot, tmp_path):
    set_id, hand, _ = await voting(bot)
    bot.store.vote(hand, 5, "Annabel", True, 1)
    assert in_files(tmp_path, "Annabel") and in_files(tmp_path, "UW Momo")
    assert bot.store.delete_set(set_id)
    assert not in_files(tmp_path, "Annabel") and not in_files(tmp_path, "UW Momo")
    # Rebuilt, as cleared pages can still hold bits of rows that were moved.
    assert bot.conn.execute("PRAGMA freelist_count").fetchone()[0] == 0
    bot.closer.stop()


@pytest.mark.parametrize("crashed", [False, True])
async def test_deleting_works_while_the_database_is_being_read(bot, tmp_path, crashed):
    set_id, _, _ = await voting(bot)
    bot.conn.execute("PRAGMA busy_timeout = 0")
    with closing(sqlite3.connect(tmp_path / "t.db")) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM sets").fetchall()
        assert bot.store.delete_set(set_id) and bot.store.get(set_id) is None
        assert in_files(tmp_path, "UW Momo")
    if crashed:
        bot.store = Store(bot.conn)  # it doesn't remember that something is left
    bot.closer.delete_old()  # hourly, and when the bot starts
    assert not in_files(tmp_path, "UW Momo")
    bot.closer.stop()


def expires_during(bot, name, it):
    """Make a deletion so slow that Discord no longer takes an answer after it."""
    real = getattr(bot.store, name)

    def slow(set_id):
        for answer in ("send_message", "edit_message", "defer"):
            getattr(it.response, answer).side_effect = error(discord.NotFound, 404)
        return real(set_id)

    setattr(bot.store, name, slow)


async def test_a_slow_deletion_is_answered_in_time(bot):
    set_id, _, thread_id = await voting(bot)
    it = press(bot, channel_id=thread_id)
    expires_during(bot, "delete_set", it)
    await ThreadButton("deletenow", set_id).callback(it)
    await settle(bot)
    texts = [call.kwargs["content"] for call in it.edit_original_response.call_args_list]
    assert texts == [
        "The set is deleted. Removing its messages…",
        "The set and its messages are deleted.",
    ]
    it.followup.send.assert_not_called()
    it = press(bot)
    s = draft(bot)
    expires_during(bot, "delete_draft", it)
    await button("cancel", s.id).callback(it)
    assert "Cancelled" in text_of(it.edit_original_response.call_args.kwargs["view"])
    assert bot.store.get(s.id) is None
    bot.closer.stop()


async def test_nothing_is_deleted_if_the_answer_fails(bot):
    """The person sees that it failed, and can press the button again."""
    set_id, _, thread_id = await voting(bot)
    it = press(bot, channel_id=thread_id)
    it.response.defer.side_effect = error(discord.NotFound, 404)
    await ThreadButton("deletenow", set_id).callback(it)
    assert bot.store.get(set_id) and not bot.remover.panels
    await confirm(bot, set_id, thread_id)
    await settle(bot)
    assert rows(bot) == {}
    bot.closer.stop()


async def test_a_deletion_that_fails_after_the_answer_says_so(bot, tmp_path):
    set_id, _, thread_id = await voting(bot)
    bot.conn.execute("PRAGMA busy_timeout = 0")
    with closing(sqlite3.connect(tmp_path / "t.db")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        it = await confirm(bot, set_id, thread_id)
    assert "Something went wrong" in said(it) and bot.store.get(set_id)
    it.edit_original_response.assert_not_called()
    assert not bot.remover.panels
    await confirm(bot, set_id, thread_id)
    await settle(bot)
    assert rows(bot) == {}
    bot.closer.stop()


@pytest.mark.parametrize("now", ["gone", "posting"])
async def test_a_set_that_changes_while_the_press_is_answered(bot, now):
    """Such as by a second press."""
    set_id, _, thread_id = await voting(bot)
    it = press(bot, channel_id=thread_id)
    answer = it.response.defer.side_effect

    def change():
        answer()
        if now == "gone":
            bot.store.delete_set(set_id)
        else:
            bot.store.update(set_id, status="posting")

    it.response.defer.side_effect = change
    await ThreadButton("deletenow", set_id).callback(it)
    assert ("don't have this set" if now == "gone" else "still posting") in said(it)
    it.edit_original_response.assert_not_called()
    assert not bot.remover.panels
    bot.closer.stop()


async def test_a_setup_created_while_cancelling_is_not_called_cancelled(bot):
    s, it = draft(bot), press(bot)
    answer = it.response.defer.side_effect

    def create():
        answer()
        bot.store.update(s.id, status="posting")

    it.response.defer.side_effect = create
    await button("cancel", s.id).callback(it)
    assert "already been created" in said(it) and bot.store.get(s.id)
    it.edit_original_response.assert_not_called()


async def own_thread(bot):
    """A set in a thread that the bot made and may delete, with Discord's notice in the channel."""
    set_id, _, thread_id = await voting(bot)
    thread = bot.channel.threads[0]
    thread.parent, thread.guild = bot.channel, bot.guild

    def notice(channel_id):
        return SimpleNamespace(
            type=discord.MessageType.thread_created,
            author=bot.user,
            reference=SimpleNamespace(channel_id=channel_id),
            delete=AsyncMock(),
        )

    notices = [notice(1), notice(thread_id)]

    async def history(*, limit, after):
        for message in notices:
            yield message

    bot.channel.history = history
    bot.closer.stop()
    return set_id, thread, notices


async def test_an_empty_thread_goes_with_its_set(bot):
    set_id, thread, (other, own) = await own_thread(bot)
    thread.chat(1)
    thread.messages[-1].is_system = lambda: True  # someone changed the title
    it = press(bot, channel_id=thread.id)
    it.channel.owner_id, it.app_permissions = bot.user.id, discord.Permissions.none()
    await bot_client.delete.callback(it)
    assert "{" not in said(it) and "deleted too" not in said(it)
    it = press(bot, channel_id=thread.id)
    it.channel.owner_id = bot.user.id
    it.app_permissions = discord.Permissions(manage_threads=True)
    await bot_client.delete.callback(it)
    assert "deleted too. This can't be undone." in said(it)
    await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert thread.deleted and rows(bot) == {}
    own.delete.assert_awaited_once()
    other.delete.assert_not_called()


@pytest.mark.parametrize(
    "why", ["chat", "not allowed", "no history", "stale", "someone else's", "another set"]
)
async def test_a_thread_with_anything_else_stays(bot, why):
    set_id, thread, (_, own) = await own_thread(bot)
    if why == "chat":
        thread.chat(1)
    elif why == "not allowed":
        perms = discord.Permissions.all_channel()
        perms.update(manage_threads=False)
        bot.channel.perms["me"] = perms
    elif why in ("no history", "stale"):  # Discord then shows nothing, and no error
        thread.chat(3)
        if why == "no history":
            perms = discord.Permissions.all_channel()
            perms.update(read_message_history=False)
            bot.channel.perms["me"] = perms
        thread.history = nothing
    elif why == "someone else's":
        thread.owner_id = 77
    else:
        draft(bot, thread_id=thread.id)
    await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert not thread.deleted and not any(m.embeds for m in thread.messages)
    own.delete.assert_not_called()
    assert rows(bot).keys() <= {"sets"}


async def nothing(**kw):
    for message in ():
        yield message


async def test_a_set_started_during_the_check_keeps_the_thread(bot):
    set_id, thread, _ = await own_thread(bot)
    real = thread.history

    async def history(**kw):
        async for message in real(**kw):
            yield message
        draft(bot, thread_id=thread.id)

    thread.history = history
    await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert not thread.deleted and not thread.messages


async def test_only_the_messages_go_if_discord_refuses_the_thread(bot):
    set_id, thread, (_, own) = await own_thread(bot)
    thread.delete = AsyncMock(side_effect=error(discord.Forbidden, 403))
    it = await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert not thread.messages and rows(bot) == {} and bot.remover._timer is None
    assert "messages are deleted" in it.edit_original_response.call_args.kwargs["content"]
    own.delete.assert_not_called()


async def test_someone_deleting_the_thread_meanwhile_is_fine(bot):
    set_id, thread, _ = await own_thread(bot)
    thread.delete = AsyncMock(side_effect=error(discord.NotFound, 404))
    it = await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert rows(bot) == {} and bot.remover._timer is None
    assert "messages are deleted" in it.edit_original_response.call_args.kwargs["content"]


async def test_a_notice_that_stays_is_not_a_failure(bot):
    set_id, thread, (_, own) = await own_thread(bot)
    own.delete.side_effect = aiohttp.ClientConnectionError()
    await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert thread.deleted and rows(bot) == {} and bot.remover._timer is None


@pytest.mark.parametrize("chat", [0, 1])
async def test_a_set_that_never_got_a_message_out(bot, chat):
    set_id, _ = await created(bot)
    thread = await bot.channel.create_thread(name=bot.store.get(set_id).thread_name)
    thread.parent, thread.guild = bot.channel, bot.guild
    thread.fail[0] = error(discord.Forbidden, 403)
    bot.channel.history = nothing
    await bot.poster.post(set_id)
    assert bot.store.get(set_id).status == "paused"
    thread.chat(chat)
    it = await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert thread.deleted is (chat == 0)
    assert "messages are deleted" in it.edit_original_response.call_args.kwargs["content"]
    assert rows(bot) == {} and not bot.remover.panels


async def test_the_thread_goes_after_a_restart_too(bot):
    set_id, thread, _ = await own_thread(bot)
    bot.store.delete_set(set_id)
    bot.remover = Remover(bot)
    bot.remover.start()
    await settle(bot)
    assert thread.deleted and rows(bot) == {}


async def test_who_can_delete(bot):
    set_id, _, thread_id = await voting(bot)
    it = press(bot, user_id=501, channel_id=thread_id)
    await bot_client.delete.callback(it)
    assert "Only the person" in said(it)
    assert "Only the person" in said(await confirm(bot, set_id, thread_id, user_id=501))
    assert bot.store.get(set_id)
    it = press(bot, user_id=501, channel_id=thread_id)
    it.permissions = discord.Permissions(manage_threads=True)
    await ThreadButton("deletenow", set_id).callback(it)
    assert bot.store.get(set_id) is None
    await settle(bot)
    bot.closer.stop()


async def test_not_while_posting_or_in_a_locked_thread(bot):
    set_id, _, thread_id = await voting(bot)
    bot.store.update(set_id, status="posting")
    assert "still posting" in said(await confirm(bot, set_id, thread_id))
    bot.store.update(set_id, status="voting")
    it = press(bot, channel_id=thread_id)
    it.channel.locked, it.app_permissions = True, discord.Permissions.none()
    await ThreadButton("deletenow", set_id).callback(it)
    assert "locked" in said(it) and bot.store.get(set_id)
    bot.closer.stop()


async def test_a_paused_set_can_be_deleted(bot):
    set_id, _ = await failing(bot, error(discord.Forbidden, 403))
    thread = bot.channel.threads[0]
    await confirm(bot, set_id, thread.id)
    await settle(bot)
    assert rows(bot) == {} and not thread.messages
    assert not bot.poster.panels and not bot.poster._told
    it = press(bot)
    await ResumeButton(set_id).callback(it)
    assert "don't have this set" in said(it)


async def test_only_the_chosen_set_goes_when_a_post_has_several(bot):
    post, ids = await two_sets(bot)
    for set_id in ids:
        await bot.poster.post(set_id)
    before = len(post.messages)
    it = press(bot, channel_id=post.id)
    await bot_client.delete.callback(it)
    assert "Which set" in said(it)
    choice = it.response.send_message.call_args.kwargs["view"].children[1]
    it = press(bot, channel_id=post.id)
    await choice.callback(it)
    assert "can't be undone" in said(it) and len(bot.store.in_thread(post.id)) == 2
    await confirm(bot, ids[0], post.id)
    await settle(bot)
    assert [s.id for s in bot.store.in_thread(post.id)] == [ids[1]]
    kept = {r.message_id for r in bot.store.results(ids[1])}
    assert 0 < len(post.messages) < before and kept <= {m.id for m in post.messages}
    bot.closer.stop()


async def test_removing_goes_on_after_a_network_problem_and_a_restart(bot):
    set_id, _, thread_id = await voting(bot)
    thread = bot.channel.threads[0]
    thread.fail_delete = [aiohttp.ClientConnectionError()]
    await confirm(bot, set_id, thread_id)
    await settle(bot)
    assert bot.remover._timer is not None and len(thread.messages) == 9
    await bot.remover.stop()
    thread.archived = True
    thread.messages.pop(0)  # someone removed one by hand
    bot.remover = Remover(bot)  # as after a restart
    bot.remover.start()
    await settle(bot)
    assert not thread.messages and rows(bot) == {}
    bot.closer.stop()


async def test_lost_permission_is_told_and_tried_again(bot):
    set_id, _, thread_id = await voting(bot)
    thread = bot.channel.threads[0]
    thread.fail_delete = [error(discord.Forbidden, 403)]
    it = await confirm(bot, set_id, thread_id)
    await settle(bot)
    assert "couldn't remove" in it.edit_original_response.call_args.kwargs["content"]
    assert len(thread.messages) == 1  # one refusal doesn't stop the rest
    assert bot.remover._timer is not None
    bot.remover._timer.cancel()
    bot.remover.start()
    await settle(bot)
    assert not thread.messages
    bot.closer.stop()


async def test_messages_waiting_to_be_removed_are_never_taken_for_a_new_sets(bot):
    set_id, _, thread_id = await voting(bot)
    ids = {m.id for m in bot.channel.threads[0].messages}
    bot.store.delete_set(set_id)
    assert bot.store.messages_in(thread_id) == ids
    bot.closer.stop()


async def test_a_second_deletion_in_a_thread_while_the_first_is_under_way(bot):
    post, ids = await two_sets(bot)
    for set_id in ids:
        await bot.poster.post(set_id)
    presses = [await confirm(bot, set_id, post.id) for set_id in ids]
    await settle(bot)
    assert not any(m.embeds for m in post.messages)  # only people's chat is left
    assert rows(bot) == {} and not bot.remover.panels
    for it in presses:
        assert "messages are deleted" in it.edit_original_response.call_args.kwargs["content"]
    bot.closer.stop()


async def test_messages_of_a_server_left_while_offline_are_forgotten(bot):
    set_id, _, _ = await voting(bot)
    bot.store.delete_set(set_id)
    bot.get_guild = lambda guild_id: None
    bot.remover.start()
    await settle(bot)
    assert rows(bot) == {} and len(bot.channel.threads[0].messages) == 9
    bot.closer.stop()


async def test_a_set_after_an_old_one_posts_its_own_list(bot):
    """The old set's messages stay in the post, but nothing is saved about them."""
    post, ids = await two_sets(bot)
    await bot.poster.post(ids[0])
    first = bot.store.messages_in(post.id)
    long_ago = discord.utils.utcnow() - timedelta(days=50)
    for message in post.messages:
        message.created_at = long_ago
    bot.store.forget_set(ids[0])
    await bot.poster.post(ids[1])
    second = bot.store.messages_in(post.id)
    assert len(second) == len(first) and not first & second
    bot.closer.stop()


async def test_a_thread_deleted_during_the_last_message(bot):
    set_id, _ = await created(bot)
    thread = await bot.channel.create_thread(name=bot.store.get(set_id).thread_name)
    send = thread.send

    async def last(**kw):
        message = await send(**kw)
        if "every hand" in title_of(message):
            bot.store.forget_thread(thread.id)
        return message

    thread.send = last
    await bot.poster.post(set_id)
    assert rows(bot) == {}


async def test_a_thread_deleted_before_its_messages_were_removed(bot):
    set_id, _, _ = await voting(bot)
    bot.channel.threads.clear()
    bot.store.delete_set(set_id)
    bot.remover.start()
    await settle(bot)
    assert rows(bot) == {}
    bot.closer.stop()


@pytest.fixture
async def client(bot):
    real = MulliganBot(Config("token"), bot.conn)
    yield real
    bot.closer.stop()


async def test_a_deleted_thread_or_channel_takes_its_sets_along(bot, client):
    first, _, thread_id = await voting(bot)
    second, _ = await created(bot)
    await bot.poster.post(second)
    waiting = draft(bot, thread_id=thread_id).id
    payload = type("Payload", (), {"thread_id": thread_id})
    await client.on_raw_thread_delete(payload)
    assert bot.store.get(first) is None and bot.store.get(second)
    await client.on_guild_channel_delete(discord.Object(id=CHANNEL + 1))
    assert bot.store.get(second)
    await client.on_guild_channel_delete(discord.Object(id=CHANNEL))
    assert bot.store.get(second) is None and bot.store.get(waiting)


async def test_leaving_a_server_deletes_everything_from_it(bot, client):
    set_id, hand, _ = await voting(bot)
    bot.store.vote(hand, 5, "Ann", True, 1)
    bot.store.delete_set((await voting(bot))[0])
    draft(bot)
    await client.on_guild_remove(discord.Object(id=GUILD + 1))
    assert bot.store.get(set_id)
    await client.on_guild_remove(discord.Object(id=GUILD))
    assert rows(bot) == {}


async def test_old_sets_are_deleted_and_their_messages_stay(bot):
    set_id, _, thread_id = await voting(bot)
    open_set, _, _ = await voting(bot)
    never_posted, _ = await created(bot)
    old = NOW - KEEP_SETS_S - 60
    bot.store.update(set_id, status="closed", closed_at=old + 3600)
    bot.closer.delete_old()
    assert bot.store.get(set_id)
    bot.store.update(set_id, closed_at=old)
    bot.store.update(never_posted, status="paused")
    bot.closer._check()  # as the timer does
    assert bot.store.get(set_id) is None and not bot.store.threads_to_clear()
    assert len(bot.channel.threads[0].messages) == 9
    assert bot.store.get(open_set) and bot.store.get(never_posted)
    bot.conn.execute("UPDATE batches SET created_at = ?", (old,))
    bot.closer.delete_old()
    assert bot.store.get(open_set) and bot.store.get(never_posted) is None
    bot.closer.stop()


@pytest.mark.parametrize("status", ["posting", "closing"])
async def test_a_set_that_never_gets_posted_is_deleted_too(bot, status):
    set_id, _, _ = await voting(bot)
    old = NOW - KEEP_SETS_S - 60
    ended = old + 3600 if status == "closing" else None
    bot.store.update(set_id, status=status, closed_at=ended)
    bot.conn.execute("UPDATE batches SET created_at = ?", (old + 3600,))
    bot.closer.delete_old()
    assert bot.store.get(set_id)
    bot.store.update(set_id, closed_at=ended and old)
    bot.conn.execute("UPDATE batches SET created_at = ?", (old,))
    bot.closer.delete_old()
    assert bot.store.get(set_id) is None
    await bot.poster.post(set_id)  # a retry that was still planned does nothing
    bot.closer.stop()


async def test_unfinished_setups_are_deleted_after_a_day_by_the_timer(bot):
    old, recent = draft(bot).id, draft(bot).id
    created_at = "UPDATE sets SET created_at = ? WHERE id = ?"
    bot.conn.execute(created_at, (NOW - DRAFT_LIFE_S - 60, old))
    bot.conn.execute(created_at, (NOW - DRAFT_LIFE_S + 3600, recent))
    bot.closer._check()
    assert bot.store.get(old) is None and bot.store.get(recent)
    bot.closer.stop()


async def test_the_timer_runs_with_no_votes_open(bot):
    bot.closer.schedule()
    assert bot.closer._timer is not None
    bot.closer.stop()


async def test_a_form_for_a_deleted_set_says_so(bot):
    set_id, _, thread_id = await voting(bot)
    form = MoreForm(bot.store.get(set_id))
    bot.store.forget_set(set_id)
    it = press(bot, channel_id=thread_id)
    await form.on_submit(it)
    assert "don't have this set" in said(it)
    bot.closer.stop()
