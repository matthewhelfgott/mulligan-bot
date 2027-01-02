"""Creating threads and posting hands, one message at a time from a single queue.

Everything to post is already in the database, so after a restart posting goes on from the first
message without an ID.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

import aiohttp
import discord

from bot.hand import show
from bot.panel import set_check
from bot.permissions import is_forum
from bot.results import (
    board_embed,
    bottomed_embeds,
    closing_embed,
    closing_view,
    summary_embed,
    summary_view,
)
from bot.resume import ResumeButton, resume_view
from bot.text import intro_embed, post_list_embed, pre_list_embed
from bot.ui import only_text
from bot.voting import draw_hand, vote_id
from engine.deal import Board
from engine.setup import Check
from storage.store import MulliganSet, Post

if TYPE_CHECKING:
    from bot.client import MulliganBot

log = logging.getLogger(__name__)
ARCHIVE_AFTER_MIN = 7 * 24 * 60  # Discord's longest
RETRY_AFTER_S = 30  # doubled each time, up to the longest
LONGEST_RETRY_S = 10 * 60
WORKING = ("posting", "closing")
_TEMPORARY = (discord.DiscordServerError, aiohttp.ClientError, OSError, TimeoutError)


class Poster:
    def __init__(self, bot: MulliganBot) -> None:
        self.bot = bot
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        # To report back on, and whether each is a setup message. Lost in a restart.
        self.panels: dict[int, tuple[discord.Interaction, bool]] = {}
        self._task: asyncio.Task | None = None
        self._retries: dict[int, int] = {}
        self._timers: dict[int, asyncio.TimerHandle] = {}  # retries
        self._started = False
        self._told: set[int] = set()  # paused sets whose owner knows, so a reconnect is quiet

    def start(self) -> None:
        """Take up unfinished sets. Called on every connection to Discord: paused sets are tried
        again each time, since what stopped them may be over."""
        store = self.bot.store
        for set_id in store.with_status("paused"):
            store.change_status(set_id, "paused", self._unpaused(set_id))
            if self._started:
                self.queue.put_nowait(set_id)
        if not self._started:
            self._started = True
            for status in WORKING:
                for set_id in store.with_status(status):
                    self.queue.put_nowait(set_id)
        self._run()

    def _run(self) -> None:
        if self._started and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._work(), name="poster")

    async def stop(self) -> None:
        self._started = False
        for timer in self._timers.values():
            timer.cancel()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    def add(self, set_id: int) -> None:
        self.queue.put_nowait(set_id)
        self._run()

    def report_on(self, set_id: int, panel: discord.Interaction, *, layout: bool = False) -> None:
        """Show progress on this private message. `layout`: as in `only_text`."""
        self.panels[set_id] = panel, layout

    def forget(self, set_id: int) -> None:
        """Keep nothing in memory for a deleted set."""
        self.panels.pop(set_id, None)
        self._told.discard(set_id)
        self._retries.pop(set_id, None)
        if timer := self._timers.pop(set_id, None):
            timer.cancel()

    def _unpaused(self, set_id: int) -> str:
        """The status a paused set goes back to."""
        return "closing" if self.bot.store.get(set_id).closed_at else "posting"

    def resume(self, set_id: int) -> bool:
        """Make a paused set ready to post again. The caller then adds it to the queue."""
        if not self.bot.store.change_status(set_id, "paused", self._unpaused(set_id)):
            return False
        self._told.discard(set_id)
        return True

    async def _work(self) -> None:
        while True:
            set_id = await self.queue.get()
            try:
                await self.post(set_id)
            except Exception:
                log.exception("Posting set %d failed", set_id)
                try:
                    await self._pause(set_id, "Something went wrong. The error has been logged.")
                except Exception:
                    log.exception("Pausing set %d failed. A restart takes it up again", set_id)

    async def post(self, set_id: int) -> None:
        s = self.bot.store.get(set_id)
        if s is None or s.status not in WORKING:
            return
        try:
            await self._post(s)
        except discord.NotFound:
            self.bot.store.forget_set(set_id)
            await self._tell(
                s, "The channel, thread or post was deleted, so I stopped and deleted this set."
            )
            self.forget(set_id)
        except discord.Forbidden:
            await self._pause(
                set_id,
                "I'm not allowed to post there any more. Check my permissions and that the thread "
                "or post isn't locked, then press Resume.",
            )
        except _TEMPORARY as exc:
            tries = self._retries.get(set_id, 0)
            self._retries[set_id] = tries + 1
            wait = min(RETRY_AFTER_S * 2 ** min(tries, 10), LONGEST_RETRY_S)
            log.warning("Posting set %d will be retried in %d s: %r", set_id, wait, exc)
            loop = asyncio.get_running_loop()
            self._timers[set_id] = loop.call_later(wait, self.add, set_id)

    async def _post(self, s: MulliganSet) -> None:
        store = self.bot.store
        thread = await self._thread(s)
        check = set_check(s)
        names = [c.name for c in check.deck.main]
        if check.postboard:
            names += [c.name for c in check.postboard.main]
        await self.bot.cards.learn(names)
        lands = self.bot.cards.lands(names)

        unsent = store.unsent(s.id)
        unsaved = await self._unsaved(thread, s) if unsent else []
        for post in unsent:
            embed, view = (None, None) if post.hand else self._content(s, post, check, lands)
            if post.kind == "closing":
                # Not earlier: an archived thread refuses edits until something is posted in it.
                await self._retire_closing(thread, s)
            found = next((m for m in unsaved if _same(m, post, embed, view)), None)
            if found is not None:
                unsaved.remove(found)
                message_id = found.id
            else:
                # Discord drops a repeated nonce. At most 25 characters.
                send = partial(thread.send, silent=True, nonce=f"{thread.id:x}-{post.id:x}")
                if post.hand:
                    message = await show(
                        partial(draw_hand, self.bot, s, post.hand_id, post.hand),
                        lambda v, send=send: send(view=v),
                    )
                else:
                    message = await send(embed=embed, **({"view": view} if view else {}))
                message_id = message.id
            store.sent(post.id, message_id)
        self._retries.pop(s.id, None)
        self._timers.pop(s.id, None)
        if store.get(s.id) is None:
            return  # the thread was deleted just now
        # The intro first: a crash before the status changes does all of this again.
        if s.status == "closing":
            await self._edit(thread, s, "intro", embed=self._intro(s))
            store.change_status(s.id, "closing", "closed")
        else:
            # The clock starts now, so that a delay in posting never uses up voting time.
            store.update(s.id, ends_at=int(time.time()) + s.vote_hours * 3600)
            await self._edit(thread, s, "intro", embed=self._intro(store.get(s.id)))
            store.change_status(s.id, "posting", "voting")
            self.bot.closer.schedule()
        await self._tell(s, f"Done: <#{thread.id}>", dm=False)
        self.panels.pop(s.id, None)
        self._told.discard(s.id)

    def _intro(self, s: MulliganSet) -> discord.Embed:
        return intro_embed(s, self.bot.store.hand_counts(s.id))

    async def _retire_closing(self, thread: discord.Thread, s: MulliganSet) -> None:
        """Take the buttons off the last closing message when more hands follow it."""
        embed = discord.Embed(description="More hands were added below.")
        await self._edit(thread, s, "closing", embed=embed, view=None)

    async def _edit(self, thread: discord.Thread, s: MulliganSet, kind: str, **new: object) -> None:
        """Change the newest message of a kind, if there is one. Edits notify nobody."""
        message_id = self.bot.store.last_message(s.id, kind)
        if message_id is None:
            return
        try:
            await thread.get_partial_message(message_id).edit(**new)
        except discord.HTTPException as exc:
            if isinstance(exc, discord.DiscordServerError):
                raise  # worth another try
            log.warning("Could not edit the %s of set %d: %r", kind, s.id, exc)

    def _content(
        self, s: MulliganSet, post: Post, check: Check, lands: dict[str, bool]
    ) -> tuple[discord.Embed, discord.ui.View | None]:
        if post.kind == "intro":
            return self._intro(s), None
        if post.kind == "pre_list":
            return pre_list_embed(check), None
        if post.kind == "post_list":
            return post_list_embed(check), None
        if post.kind == "closing":
            return closing_embed(), closing_view(s.id)
        results = self.bot.store.results(s.id)
        if post.kind == "summary":
            store = self.bot.store
            shared = len(store.in_thread(s.thread_id)) > 1
            start = store.last_message(s.id, "intro") if shared else None
            return summary_embed(s, results, lands, start), summary_view(s.id)
        if post.kind.startswith("bottomed_"):
            pages = bottomed_embeds(results, self.bot.store.ballots(s.id), lands)
            return pages[int(post.kind.removeprefix("bottomed_")) - 1], None
        return board_embed(Board(post.kind.removesuffix("_results")), results), None

    async def _thread(self, s: MulliganSet) -> discord.Thread:
        if s.thread_id is not None:
            return self.bot.get_channel(s.thread_id) or await self.bot.fetch_channel(s.thread_id)
        channel = self.bot.get_channel(s.channel_id)
        if channel is None:
            channel = await self.bot.fetch_channel(s.channel_id)
        thread, starter = self._lost_thread(channel, s), None
        if thread is None and is_forum(channel):
            # A forum post starts with a message, so the intro goes in with it.
            tag = channel.get_tag(s.tag_id) if s.tag_id else None
            thread, starter = await channel.create_thread(
                name=s.thread_name,
                embed=self._intro(s),
                applied_tags=[tag] if tag else [],
                auto_archive_duration=ARCHIVE_AFTER_MIN,
                silent=True,
            )
        elif thread is None:
            thread = await channel.create_thread(
                name=s.thread_name,
                type=discord.ChannelType.public_thread,
                auto_archive_duration=ARCHIVE_AFTER_MIN,
            )
        self.bot.store.update(s.id, thread_id=thread.id)
        if starter is not None:
            intro = next(p for p in self.bot.store.unsent(s.id) if p.kind == "intro")
            self.bot.store.sent(intro.id, starter.id)
        await self._tell(s, f"Posting the hands in <#{thread.id}>…", dm=False)
        return thread

    def _lost_thread(
        self, channel: discord.TextChannel | discord.ForumChannel, s: MulliganSet
    ) -> discord.Thread | None:
        """A thread that was made for this set just before a crash, and never saved."""
        for thread in channel.threads:
            if (
                thread.owner_id == self.bot.user.id
                and thread.name == s.thread_name
                and thread.created_at.timestamp() >= s.created_at
                and not self.bot.store.thread_is_known(thread.id)
            ):
                return thread
        return None

    async def _unsaved(self, thread: discord.Thread, s: MulliganSet) -> list[discord.Message]:
        """What the bot posted after the last message it saved for this set, but never saved: at
        most one message for each set in the thread, sent just before a crash. People may have
        chatted since, so look from the newest."""
        me = self.bot.user.id
        saved = self.bot.store.messages_in(thread.id)
        last = self.bot.store.last_message(s.id)
        # Never from before the set itself: those can be from a set that was deleted since. A
        # minute, in case the clocks differ.
        after = (
            discord.Object(id=last) if last else datetime.fromtimestamp(s.created_at - 60, tz=UTC)
        )
        return [
            message
            async for message in thread.history(limit=200, after=after, oldest_first=False)
            if message.author.id == me and message.id not in saved
        ]

    async def _pause(self, set_id: int, why: str) -> None:
        s = self.bot.store.get(set_id)
        if s is None or s.status not in WORKING:
            return
        self.bot.store.change_status(set_id, s.status, "paused")
        if set_id not in self._told:
            self._told.add(set_id)
            await self._tell(s, why, resume=True)

    async def _tell(
        self, s: MulliganSet, text: str, *, dm: bool = True, resume: bool = False
    ) -> None:
        """Tell whoever asked for these hands, on their private message. Problems (`dm`) also go to
        the person who started the set, by DM if that message isn't theirs or no longer works."""
        if s.id in self.panels:
            panel, layout = self.panels[s.id]
            button = ResumeButton(s.id) if resume else None
            try:
                await panel.edit_original_response(**only_text(text, button, layout=layout))
                if panel.user.id == s.owner_id:
                    return
            except (discord.HTTPException, *_TEMPORARY):
                self.panels.pop(s.id, None)
        if not dm:
            return
        try:
            user = await self.bot.fetch_user(s.owner_id)
            title = f"{s.deck_name} v {s.opponent}"
            extra = {"view": resume_view(s.id)} if resume else {}
            await user.send(
                f"**{discord.utils.escape_markdown(title)}**: {text}", silent=True, **extra
            )
        except (discord.HTTPException, *_TEMPORARY):
            log.warning("Could not tell the owner of set %d: %s", s.id, text)


def _same(
    message: discord.Message,
    post: Post,
    embed: discord.Embed | None,
    view: discord.ui.View | None,
) -> bool:
    """Whether a message is this post. Another set in the thread can use the same titles, but
    never the same buttons."""
    ids = [getattr(item, "custom_id", None) for row in message.components for item in row.children]
    if post.hand:
        return vote_id(post.hand_id, True) in ids
    if not message.embeds:
        return False
    old = message.embeds[0]
    if old.title != embed.title:
        return False
    if view is None:
        return (old.description or "").split() == (embed.description or "").split()
    return view.children[0].custom_id in ids
