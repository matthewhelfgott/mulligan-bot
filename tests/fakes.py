"""Just enough of Discord to run the bot's code. Components, embeds and errors are the real ones."""

from __future__ import annotations

import itertools
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from bot.cards import Cards
from bot.closer import Closer
from bot.poster import Poster
from bot.remover import Remover
from storage import db
from storage.store import Store

BOT_ID, OWNER, CHANNEL, GUILD = 1, 500, 10, 99
DECK = (
    "4 Momo, Friendly Flier\n3 Practiced Offense\n1 Get Lost\n52 Plains\n\n"
    "Sideboard\n1 Practiced Offense\n2 Seam Rip"
)
SWAPS = "-1 Get Lost\n+1 Seam Rip"


def error(kind, status):
    return kind(SimpleNamespace(status=status, reason="test"), "test")


def as_read(embed, view):
    """What a message with these has when it is read back."""
    new = isinstance(view, discord.ui.LayoutView)
    assert not (new and embed)  # Discord refuses both in one message
    rows = view.children if new else [SimpleNamespace(children=view.children)] if view else []
    flags = SimpleNamespace(components_v2=new)
    return {"embeds": [embed] if embed else [], "components": rows, "flags": flags}


def title_of(message):
    """Of an embed, or of a hand, which has none."""
    if message.embeds:
        return message.embeds[0].title
    return message.components[0].children[0].content.strip("*").replace("\\", "")


class FakeThread:
    __class__ = discord.Thread  # for isinstance

    def __init__(self, thread_id, name, parent_id=CHANNEL):
        self.parent_id, self.auto_archive_duration = parent_id, 7 * 24 * 60
        self.id, self.name, self.owner_id = thread_id, name, BOT_ID
        self.created_at = discord.utils.utcnow()
        self.messages: list = []
        self.first_id = 1000
        self.parent = self.guild = None  # set where permissions matter
        self.deleted = False
        self.removed = 0  # so that a deleted message's ID isn't used again
        self.fail: dict[int, Exception] = {}  # by how many messages were sent before
        self.archived = self.locked = False
        self.last_message_id = None
        self.fail_edit: list[Exception] = []
        self.fail_delete: list[Exception] = []
        self.lose_reply_at: int | None = None  # the message arrives but the bot crashes

    async def send(self, **kw):
        if exc := self.fail.pop(len(self.messages), None):
            raise exc
        message = SimpleNamespace(
            id=self.first_id + self.removed + len(self.messages),
            created_at=discord.utils.utcnow(),
            author=SimpleNamespace(id=BOT_ID),
            is_system=lambda: False,
            kw=kw,
            **as_read(kw.get("embed"), kw.get("view")),
        )
        self.messages.append(message)
        self.archived = False  # posting opens it again
        if self.lose_reply_at == len(self.messages):
            self.lose_reply_at = None
            raise KeyboardInterrupt
        return message

    async def history(self, limit, after=None, oldest_first=None):
        if isinstance(after, datetime):
            found = [m for m in self.messages if m.created_at > after]
        else:
            found = [m for m in self.messages if after is None or m.id > after.id]
        if oldest_first is None:  # as discord.py does
            oldest_first = after is not None
        for message in (found if oldest_first else found[::-1])[:limit]:
            yield message

    def get_partial_message(self, message_id):
        async def edit(*, embed, **kw):
            if self.archived:
                raise error(discord.HTTPException, 400)
            if self.fail_edit:
                raise self.fail_edit.pop()
            message = next(m for m in self.messages if m.id == message_id)
            message.embeds = [embed]
            message.kw |= kw

        async def delete():
            if self.archived:
                raise error(discord.HTTPException, 400)
            if self.fail_delete:
                raise self.fail_delete.pop()
            if message_id not in [m.id for m in self.messages]:
                raise error(discord.NotFound, 404)
            self.messages = [m for m in self.messages if m.id != message_id]
            self.removed += 1

        return SimpleNamespace(edit=edit, delete=delete)

    def permissions_for(self, who):
        return self.parent.permissions_for(who)

    async def delete(self):
        self.deleted = True

    async def edit(self, *, archived):
        self.archived = archived

    def chat(self, n):
        for _ in range(n):
            who = SimpleNamespace(id=OWNER)
            self.messages.append(
                SimpleNamespace(
                    id=1000 + self.removed + len(self.messages),
                    author=who,
                    is_system=lambda: False,
                    embeds=[],
                    kw={},
                    created_at=discord.utils.utcnow(),
                )
            )

    @property
    def titles(self):
        return [title_of(m) for m in self.messages]


def make_channel(guild, channel_id=CHANNEL, perms=None):
    channel = MagicMock(spec=discord.TextChannel)
    channel.id, channel.guild, channel.mention = channel_id, guild, f"<#{channel_id}>"
    channel.perms = {"me": discord.Permissions.all_channel()}
    channel.permissions_for.side_effect = lambda who: channel.perms.get(
        "me" if who is guild.me else who.id, discord.Permissions.all_channel()
    )
    channel.threads, channel.type = [], discord.ChannelType.text
    ids = itertools.count(7000)

    async def create_thread(*, name, **kw):
        thread = FakeThread(next(ids), name)
        channel.threads.append(thread)
        channel.made_with = kw
        return thread

    channel.create_thread = AsyncMock(side_effect=create_thread)
    return channel


def make_forum(guild, channel_id=20, tags=(), require_tag=False):
    """A forum. Its posts are threads that start with a message whose ID is the thread's."""
    forum = MagicMock(spec=discord.ForumChannel)
    forum.id, forum.guild, forum.mention = channel_id, guild, f"<#{channel_id}>"
    forum.type, forum.threads = discord.ChannelType.forum, []
    forum.perms = {"me": discord.Permissions.all_channel()}
    forum.permissions_for.side_effect = lambda who: forum.perms.get(
        "me" if who is guild.me else who.id, discord.Permissions.all_channel()
    )
    forum.available_tags = [
        SimpleNamespace(id=i, name=name, moderated=moderated) for i, name, moderated in tags
    ]
    forum.get_tag.side_effect = lambda i: next(t for t in forum.available_tags if t.id == i)
    forum.flags = SimpleNamespace(require_tag=require_tag)

    async def create_thread(*, name, embed, **kw):
        thread = FakeThread(8000 + len(forum.threads), name, channel_id)
        forum.threads.append(thread)
        forum.made_with = kw
        return thread, await thread.send(embed=embed, silent=kw["silent"])

    forum.create_thread = AsyncMock(side_effect=create_thread)
    active = lambda: [t for t in forum.threads if not t.archived]  # noqa: E731
    guild.get_thread = lambda i: next((t for t in active() if t.id == i), None)
    guild.active_threads = AsyncMock(side_effect=lambda: [*active(), FakeThread(1, "Elsewhere")])

    async def fetch_channel(channel_id):
        if found := next((t for t in forum.threads if t.id == channel_id), None):
            return found
        raise error(discord.NotFound, 404)

    async def archived_threads(*, limit):
        for thread in [t for t in forum.threads if t.archived][:limit]:
            yield thread

    guild.fetch_channel, forum.archived_threads = fetch_channel, archived_threads
    return forum


class FakeBot:
    def __init__(self, path):
        self.conn = db.connect(path)
        db.migrate(self.conn)
        self.store = Store(self.conn)
        self.cards = Cards(self.store)
        self.cards._fetch = AsyncMock(side_effect=self.scryfall)
        self.cards._fetch_named = AsyncMock(return_value=None)
        self.user = SimpleNamespace(id=BOT_ID)
        self.guild = SimpleNamespace(id=GUILD, me=SimpleNamespace(id=BOT_ID))
        self.channel = make_channel(self.guild)
        self.forum = make_forum(self.guild)
        self.guild.get_channel = self.get_top_channel
        self.dms = AsyncMock()
        self.fetch_user = AsyncMock(return_value=SimpleNamespace(send=self.dms))
        self.fetch_channel = AsyncMock(side_effect=error(discord.NotFound, 404))
        self.poster = Poster(self)
        self.closer = Closer(self)
        self.remover = Remover(self)

    def get_guild(self, guild_id):
        return self.guild if guild_id == self.guild.id else None

    def get_top_channel(self, channel_id):
        return next((c for c in (self.channel, self.forum) if c.id == channel_id), None)

    def get_channel(self, channel_id):
        for channel in (self.channel, self.forum, *self.channel.threads, *self.forum.threads):
            if channel.id == channel_id:
                return channel
        return None

    @staticmethod
    async def scryfall(names):
        names = list(names)
        return {
            "not_found": [{"name": n} for n in names if n.startswith("Typo")],
            "data": [
                {"name": n, "type_line": "Basic Land — Plains" if n == "Plains" else "Instant"}
                for n in names
                if not n.startswith("Typo")
            ],
        }


def press(bot, user_id=OWNER, channel_id=CHANNEL):
    """An interaction from a user in a channel."""
    it = MagicMock()
    it.client, it.guild, it.guild_id = bot, bot.guild, GUILD
    it.user = SimpleNamespace(id=user_id, guild=bot.guild, display_name=f"User {user_id}")
    it.channel, it.channel_id = SimpleNamespace(id=channel_id), channel_id
    done = []
    it.response.is_done.side_effect = lambda: bool(done)
    for name in ("send_message", "send_modal", "defer", "edit_message"):
        setattr(it.response, name, AsyncMock(side_effect=lambda *a, **k: done.append(1)))
    it.followup.send = AsyncMock()
    it.message = SimpleNamespace(
        embeds=[discord.Embed(title="A hand", description="- Opt", color=5)],
        components=[],
        flags=SimpleNamespace(components_v2=False),
    )
    it.edit_original_response = AsyncMock()
    it.permissions = discord.Permissions.none()
    return it


def said(it):
    """The private reply to an interaction."""
    call = it.response.send_message.call_args or it.followup.send.call_args
    assert call.kwargs["ephemeral"] is True
    return call.args[0]
