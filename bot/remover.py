"""Removes the messages of deleted sets from Discord, or the whole thread if nothing else is in it.

A set's saved data is gone at once. Only the IDs of its messages wait here, in the database, so
this goes on after a restart.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from datetime import timedelta
from typing import TYPE_CHECKING

import aiohttp
import discord

from bot.permissions import is_text_channel

if TYPE_CHECKING:
    from bot.client import MulliganBot

log = logging.getLogger(__name__)
RETRY_AFTER_S = 10 * 60
GAP_S = 1  # between messages. Discord refuses faster deleting after the first few
_TEMPORARY = (discord.DiscordServerError, aiohttp.ClientError, OSError, TimeoutError)


class Remover:
    def __init__(self, bot: MulliganBot) -> None:
        self.bot = bot
        self.panels: dict[int, list[discord.Interaction]] = {}  # by thread; lost in a restart
        self._failed: set[int] = set()  # threads to leave alone until the next try
        self._task: asyncio.Task | None = None
        self._timer: asyncio.TimerHandle | None = None

    def start(self) -> None:
        """Remove whatever is waiting."""
        self._failed.clear()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._work(), name="remover")

    def add(self, thread_id: int, panel: discord.Interaction) -> None:
        """Start on a set that was just deleted, and say on this private message how it went."""
        self.panels.setdefault(thread_id, []).append(panel)
        self.start()

    async def stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _work(self) -> None:
        store = self.bot.store
        for guild_id in store.guilds_to_clear():
            if self.bot.get_guild(guild_id) is None:  # the bot was removed while it was offline
                store.forget_guild(guild_id)
        # A set that never got a message out has nothing waiting, but someone to answer.
        while waiting := {*store.threads_to_clear(), *self.panels} - self._failed:
            thread_id = min(waiting)
            try:
                await self._clear(thread_id)
            except Exception as exc:
                self._failed.add(thread_id)
                self._retry()
                if isinstance(exc, _TEMPORARY):
                    log.warning("Removing messages will be retried: %r", exc)
                    continue
                if not isinstance(exc, discord.Forbidden):
                    log.exception("Removing messages from thread %d failed", thread_id)
                await self._tell(
                    thread_id,
                    "The set is deleted, but I couldn't remove all of its messages. Check that I "
                    "can still post in this thread. I'll keep trying.",
                )
            else:
                await self._tell(thread_id, "The set and its messages are deleted.")

    def _retry(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = asyncio.get_running_loop().call_later(RETRY_AFTER_S, self.start)

    async def _clear(self, thread_id: int) -> None:
        store = self.bot.store
        ours = store.messages_to_remove(thread_id)
        try:
            thread = self.bot.get_channel(thread_id) or await self.bot.fetch_channel(thread_id)
            if thread.archived:
                await thread.edit(archived=False)  # an archived thread can't be changed
            gone = await self._nothing_else_in(thread, ours) and await self._delete(thread)
        except discord.NotFound:  # someone deleted the thread, and its messages with it
            thread, gone = None, True
        if gone:
            for message_id in ours:
                store.removed(message_id)
            if thread is not None:
                await self._remove_notice(thread)
            return
        refused = None
        for i, message_id in enumerate(ours):
            if i:
                await asyncio.sleep(GAP_S)
            try:
                with suppress(discord.NotFound):  # someone else removed it
                    await thread.get_partial_message(message_id).delete()
            except discord.Forbidden as exc:
                refused = exc  # the others may still work
            else:
                store.removed(message_id)
        if refused is not None:
            raise refused

    async def _nothing_else_in(self, thread: discord.Thread, ours: list[int]) -> bool:
        """Whether the thread can go too: the bot made it and may delete it, no other set uses it,
        and nobody has written in it. If in doubt, it stays."""
        if thread.owner_id != self.bot.user.id or thread.parent is None:
            return False
        perms = thread.permissions_for(thread.guild.me)
        # Without Read Message History, Discord shows an empty thread instead of refusing.
        if not (perms.manage_threads and perms.read_message_history):
            return False
        limit = len(ours) + 50  # room for Discord's own notes, such as a changed title
        seen, found = 0, False
        async for message in thread.history(limit=limit):
            seen += 1
            if message.id in ours:
                found = True
            elif not message.is_system():
                return False
        if seen == limit:
            return False  # there may be more
        # In case those permissions are out of date: what must be there has to be seen.
        if not found and (ours or (not seen and thread.last_message_id)):
            return False
        # Last, with nothing to wait for between this and deleting.
        return not self.bot.store.thread_is_known(thread.id)

    async def _delete(self, thread: discord.Thread) -> bool:
        """False if Discord refuses, as it can when the server requires 2FA for moderation."""
        try:
            await thread.delete()
        except discord.Forbidden as exc:
            log.info("Could not delete thread %d, only its messages: %r", thread.id, exc)
            return False
        return True

    async def _remove_notice(self, thread: discord.Thread) -> None:
        """Remove "started a thread" from the channel. Discord leaves it there."""
        if not is_text_channel(thread.parent) or thread.created_at is None:
            return
        try:
            after = thread.created_at - timedelta(seconds=10)
            async for message in thread.parent.history(limit=20, after=after):
                if (
                    message.type is discord.MessageType.thread_created
                    and message.author.id == self.bot.user.id
                    and message.reference is not None
                    and message.reference.channel_id == thread.id
                ):
                    await message.delete()
                    return
        except (discord.HTTPException, *_TEMPORARY) as exc:
            log.info("Could not remove the notice of thread %d: %r", thread.id, exc)

    async def _tell(self, thread_id: int, text: str) -> None:
        if self.bot.store.messages_to_remove(thread_id) and thread_id not in self._failed:
            return  # another set was deleted meanwhile, and is next
        for panel in self.panels.pop(thread_id, []):
            try:
                await panel.edit_original_response(content=text, view=None)
            except (discord.HTTPException, *_TEMPORARY):
                log.info("Could not say how removing messages went")
