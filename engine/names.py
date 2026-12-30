"""Finding the card that a shortened name means: `Momo` for `Momo, Friendly Flier`."""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence

from engine.decklist import card_key, fold, front_face, tidy_name

_WORD = re.compile(r"[^\W_]+")
_FILLER = frozenset({"a", "an", "and", "at", "for", "from", "in", "of", "on", "the", "to", "with"})
_SHORTEST = 3  # letters, without filler. Fewer than this could mean anything
_MAX_HINTS = 3


def words(name: str) -> list[str]:
    return _WORD.findall(fold(name).replace("'", ""))


def _all_words(name: str) -> set[str]:
    """A card's words, with `Avatar's` counted as both `avatars` and `avatar`."""
    return {*words(name), *words(fold(name).replace("'s", ""))}


def exact(typed: str, names: Sequence[str]) -> str | None:
    """The card with exactly this name. Either face is enough for a two-part card, but
    `Fire // Water` isn't Fire // Ice, and `Get Lost / Momo` isn't Get Lost."""
    key = card_key(typed)
    back = tidy_name(typed)[len(front_face(tidy_name(typed))) :].removeprefix(" // ")
    for name in names:
        if card_key(name) != key:
            continue
        real_back = name[len(front_face(name)) :].removeprefix(" // ")
        if not back or (fold(back) == fold(real_back) if real_back else not find(back, names)):
            return name
    return None


def find(typed: str, names: Sequence[str]) -> list[str]:
    """The names that `typed` could mean: one if it is clear, several if it isn't, or none.

    The exact name wins. Otherwise a card must have every word that was typed. Part of a word isn't
    enough: `Opt` is a card of its own, not an Optimistic Scavenger.
    """
    if (name := exact(typed, names)) is not None:
        return [name]
    wanted = [word for word in words(typed) if word not in _FILLER]
    if sum(map(len, wanted)) < _SHORTEST:
        return []
    return [name for name in names if set(wanted) <= _all_words(name)]


def close_to(typed: str, names: Sequence[str]) -> list[str]:
    """Names this might be a misspelling or the start of. Only good enough to ask about."""
    wanted = words(typed)
    if sum(map(len, wanted)) >= _SHORTEST:
        starts = [
            name
            for name in names
            if all(any(have.startswith(word) for have in words(name)) for word in wanted)
        ]
        if starts:
            return starts[:_MAX_HINTS]
    # A misspelled short name is compared with the part before the comma too.
    by_key: dict[str, list[str]] = {}
    for name in names:
        for key in dict.fromkeys((card_key(name), card_key(name).split(",")[0])):
            by_key.setdefault(key, []).append(name)
    found = difflib.get_close_matches(card_key(typed), by_key, n=1, cutoff=0.75)
    return by_key[found[0]][:_MAX_HINTS] if found else []
