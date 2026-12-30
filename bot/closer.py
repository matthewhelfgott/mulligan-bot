"""Ends voting on time, with one timer for whichever set ends next."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bot.client import MulliganBot

log = logging.getLogger(__name__)
LONGEST_WAIT_S = 3600  # look again at least this often, in case the system clock is corrected


class Closer:
    def __init__(self, bot: MulliganBot) -> None:
        self.bot = bot
        self._timer: asyncio.TimerHandle | None = None

    def schedule(self) -> None:
        """Set the timer again. Call it whenever a set starts or stops being voted on."""
        self.stop()
        next_end = self.bot.store.next_end()
        if next_end is not None:
            wait = min(max(next_end - time.time(), 0), LONGEST_WAIT_S)
            self._timer = asyncio.get_running_loop().call_later(wait, self._check)

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _check(self) -> None:
        try:
            for set_id in self.bot.store.ended(int(time.time())):
                self.end(set_id)
            self.schedule()
        except Exception:
            log.exception("Ending votes failed. Trying again in a minute")
            self._timer = asyncio.get_running_loop().call_later(60, self._check)

    def end(self, set_id: int) -> bool:
        """End voting and queue the summary. False if the set isn't being voted on."""
        if not self.bot.store.end_voting(set_id, int(time.time())):
            return False
        self.bot.poster.add(set_id)
        return True
