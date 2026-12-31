"""Ends voting on time, with one timer for whichever set ends next, and deletes old sets
and unfinished setups."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from bot.panel import DRAFT_LIFE_S
from bot.results import bottomed_embeds

if TYPE_CHECKING:
    from bot.client import MulliganBot

log = logging.getLogger(__name__)
LONGEST_WAIT_S = 3600  # look again at least this often, in case the system clock is corrected
KEEP_SETS_S = 45 * 24 * 3600  # after voting ended


class Closer:
    def __init__(self, bot: MulliganBot) -> None:
        self.bot = bot
        self._timer: asyncio.TimerHandle | None = None

    def schedule(self) -> None:
        """Set the timer again. Call it whenever a set starts or stops being voted on."""
        self.stop()
        next_end = self.bot.store.next_end()
        wait = LONGEST_WAIT_S
        if next_end is not None:
            wait = min(max(next_end - time.time(), 0), wait)
        self._timer = asyncio.get_running_loop().call_later(wait, self._check)

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _check(self) -> None:
        try:
            for set_id in self.bot.store.ended(int(time.time())):
                self.end(set_id)
            self.delete_old()
            self.schedule()
        except Exception:
            log.exception("Ending votes or deleting old sets failed. Trying again in a minute")
            self._timer = asyncio.get_running_loop().call_later(60, self._check)

    def delete_old(self) -> None:
        """Old sets, whose messages stay in Discord, and setups that were never finished."""
        now = int(time.time())
        self.bot.store.delete_old_drafts(now - DRAFT_LIFE_S)
        if deleted := self.bot.store.delete_old_sets(now - KEEP_SETS_S):
            log.info("Deleted %d old sets", deleted)

    def end(self, set_id: int) -> bool:
        """End voting and queue the summary. False if the set isn't being voted on."""
        store = self.bot.store
        pages = len(bottomed_embeds(store.results(set_id), store.ballots(set_id), {}))
        if not store.end_voting(set_id, int(time.time()), pages):
            return False
        self.bot.poster.add(set_id)
        return True
