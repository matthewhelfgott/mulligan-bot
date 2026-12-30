"""Adding up the votes for the summary."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeVar

from engine.deal import Board, Hand

CLOSE_SHARE = 1 / 3  # a vote is close when the smaller side has at least this share
MAX_CLOSEST = 3
K = TypeVar("K")


class Result(StrEnum):
    KEEP = "Keep"
    MULLIGAN = "Mulligan"
    SPLIT = "Split"
    NO_VOTES = "No votes"


@dataclass(frozen=True)
class Votes:
    keep: int
    mulligan: int

    @property
    def total(self) -> int:
        return self.keep + self.mulligan


@dataclass(frozen=True)
class HandResult:
    hand: Hand
    votes: Votes
    lands: int | None = None  # None: a card in the hand is unknown

    @property
    def result(self) -> Result:
        if not self.votes.total:
            return Result.NO_VOTES
        if self.votes.keep == self.votes.mulligan:
            return Result.SPLIT
        return Result.KEEP if self.votes.keep > self.votes.mulligan else Result.MULLIGAN


@dataclass(frozen=True)
class Totals:
    hands: int
    keep: int
    mulligan: int
    split: int
    no_votes: int

    @property
    def voted(self) -> int:
        return self.keep + self.mulligan + self.split


@dataclass(frozen=True)
class Summary:
    overall: Totals
    by_board: dict[Board, Totals]
    by_size: dict[int, Totals]
    by_play: dict[bool, Totals]
    by_lands: dict[int, Totals]  # leaves out hands with an unknown card
    unknown_lands: int
    closest: list[HandResult]
    unanimous: list[HandResult]


def summarize(results: Sequence[HandResult]) -> Summary:
    with_lands = [r for r in results if r.lands is not None]
    return Summary(
        overall=_totals(results),
        by_board=_group(results, lambda r: r.hand.board, reverse=True),
        by_size=_group(results, lambda r: r.hand.size, reverse=True),
        by_play=_group(results, lambda r: r.hand.on_play, reverse=True),
        by_lands=_group(with_lands, lambda r: r.lands),
        unknown_lands=len(results) - len(with_lands),
        closest=_closest(results),
        unanimous=[r for r in results if r.votes.total > 1 and not _smaller_share(r.votes)],
    )


def _totals(results: Iterable[HandResult]) -> Totals:
    found = [r.result for r in results]
    return Totals(
        hands=len(found),
        keep=found.count(Result.KEEP),
        mulligan=found.count(Result.MULLIGAN),
        split=found.count(Result.SPLIT),
        no_votes=found.count(Result.NO_VOTES),
    )


def _group(
    results: Sequence[HandResult], key: Callable[[HandResult], K], reverse: bool = False
) -> dict[K, Totals]:
    keys = sorted({key(r) for r in results}, reverse=reverse)
    return {k: _totals(r for r in results if key(r) == k) for k in keys}


def _smaller_share(votes: Votes) -> float:
    return min(votes.keep, votes.mulligan) / votes.total if votes.total else 0.0


def _closest(results: Sequence[HandResult]) -> list[HandResult]:
    close = [r for r in results if _smaller_share(r.votes) >= CLOSE_SHARE]
    return sorted(close, key=lambda r: -_smaller_share(r.votes))[:MAX_CLOSEST]
