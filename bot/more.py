"""Dealing more hands into a set's thread."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time

import discord

from bot.panel import (
    NOT_LOOKED_UP,
    SideboardingForm,
    SizesForm,
    answer_then_post,
    filled_in_text,
    unknown_cards,
)
from bot.permissions import may_add_hands
from bot.resume import offer_resume
from bot.text import BOARDS, block, plain, swap_lines
from bot.ui import FORM_LIFE_S, Pressable, reply
from engine.deal import (
    MAX_PER_BATCH,
    MAX_PER_THREAD,
    Board,
    HandCounts,
    Lands,
    check_limits,
    deal,
)
from engine.decklist import read_decklist
from engine.setup import DEFAULT_HANDS, Check, check_setup, describe_hours, read_counts
from storage.store import MulliganSet

_NONE = HandCounts(0)
# Sideboarding that was sent but not accepted yet, by user and set, and the timer that drops it.
# The form starts with it.
_typed: dict[tuple[int, int], tuple[str, asyncio.TimerHandle]] = {}


def _keep_typed(user_id: int, set_id: int, text: str) -> None:
    _drop_typed(user_id, set_id)
    timer = asyncio.get_running_loop().call_later(FORM_LIFE_S, _drop_typed, user_id, set_id)
    _typed[user_id, set_id] = text, timer


def _drop_typed(user_id: int, set_id: int) -> None:
    if kept := _typed.pop((user_id, set_id), None):
        kept[1].cancel()


def _lists(s: MulliganSet, board_text: str | None = None) -> Check:
    """The set's decks. Its hand counts were checked when it was made."""
    text = s.board_text if board_text is None else board_text
    return check_setup(s.deck_text, text, _NONE, _NONE)


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


async def _may_add(interaction: discord.Interaction, s: MulliganSet) -> bool:
    """Whether hands can be added now, by this person. Says why not."""
    if not may_add_hands(interaction, s.channel_id):
        await reply(interaction, "You don't have permission to add hands here.")
    elif s.status == "paused":
        await offer_resume(interaction, s.id)
    elif s.status not in ("voting", "closed"):
        await reply(interaction, "I'm still posting. Try again when that's done.")
    else:
        return True
    return False


async def open_more_form(interaction: discord.Interaction, s: MulliganSet) -> None:
    if await _may_add(interaction, s):
        await interaction.response.send_modal(MoreForm(s))


class MoreForm(SizesForm, title="Deal more hands"):
    def __init__(self, s: MulliganSet) -> None:
        super().__init__()
        self.set_id = s.id
        self.board = discord.ui.Label(
            text="Preboard or postboard",
            component=discord.ui.Select(
                options=[
                    discord.SelectOption(label=name, value=board.value, default=board is Board.PRE)
                    for board, name in BOARDS.items()
                ]
            ),
        )
        self.add_item(self.board)
        self.add_sizes(
            HandCounts(DEFAULT_HANDS),
            f"At most {MAX_PER_BATCH} hands at a time, and {MAX_PER_THREAD} in one set.",
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        store = interaction.client.store
        s = store.get(self.set_id)
        if s is None:
            await reply(interaction, "I don't have this set any more.")
            return
        if not await _may_add(interaction, s):
            return
        board = Board((self.board.component.values or [Board.PRE.value])[0])
        try:
            new = read_counts(*self.sizes())
        except ValueError as exc:
            await reply(interaction, str(exc))
            return
        if board is Board.PRE or s.board_text.strip():
            await offer(interaction, s, board, new)
            return
        already = sum(c.total for c in store.hand_counts(s.id).values())
        if problem := check_limits(new.total, already):  # before they type any sideboarding
            await reply(interaction, f"Nothing was added.\n- {plain(problem)}")
            return
        # Discord can't open a form straight from another, so there is a button in between.
        view = discord.ui.View(timeout=None)
        view.add_item(SideboardingButton(s.id, new, "Add sideboarding"))
        await reply(
            interaction, "Postboard hands need sideboarding, and this set has none yet.", view=view
        )


async def offer(
    interaction: discord.Interaction,
    s: MulliganSet,
    board: Board,
    new: HandCounts,
    typed: str | None = None,
) -> None:
    """Check everything, then show what would be dealt, with a button to confirm. `typed`: new
    sideboarding for the set, saved if nothing is wrong."""
    store = interaction.client.store
    looked_up = True
    check = _lists(s, typed)
    if deck := check.deck if board is Board.PRE else check.postboard:
        await interaction.response.defer(ephemeral=True, thinking=True)
        # As in the panel, a list that can't be used isn't looked up.
        skip = check.deck.too_big if board is Board.PRE else not check.postboard.ok
        names = [] if skip else [c.name for c in deck.main]
        looked_up = await interaction.client.cards.learn(names)
        s = store.get(s.id)  # it may have changed meanwhile
        if s is None:
            await reply(interaction, "I don't have this set any more.")
            return
        if not await _may_add(interaction, s):
            return
    counts = store.hand_counts(s.id)
    already = sum(c.total for c in counts.values())
    problems = [p] if (p := check_limits(new.total, already)) else []
    warnings: list[str] = []
    changes = ""
    mistakes: list[str] = []
    change = None
    if board is Board.POST:
        settled = board in counts  # once postboard hands are posted, their list stays as it is
        text = s.board_text if typed is None or settled else typed
        if typed is not None and typed != text:
            warnings.append("These hands don't use the sideboarding you typed.")
        check = _lists(s, text)
        if check.postboard is None:
            mistakes = ["Postboard hands need sideboarding: ins and outs, or a list."]
        else:
            # A set from before the rules were checked keeps working, as its list can't be changed.
            mistakes = check.postboard.problems + ([] if settled else check.postboard.size_problems)
            if mistakes and settled:  # accepted by an older version
                mistakes = [
                    "This set's sideboarding can't be used any more, and it can't be changed once "
                    "postboard hands are posted. Start a new set with /mulligan new."
                ]
            warnings += check.postboard.warnings
            names = [c.name for c in check.postboard.main]
            # Once postboard hands are posted, a misspelled name can't be changed.
            if not settled and (warning := unknown_cards(interaction.client, names)):
                warnings.insert(0, warning)
            swaps = swap_lines(check.postboard.outs, check.postboard.ins)
            changes = "\n" + block(swaps, 900) if swaps else ""
            if check.postboard.filled_in:
                changes += f"\nNames I filled in:\n{filled_in_text(check.postboard, 400)}\n"
        problems += mistakes
        if not settled:
            change = SideboardingButton(s.id, new, "Change sideboarding")
        if not problems:
            _drop_typed(interaction.user.id, s.id)
            if text != s.board_text:
                store.update(s.id, board_text=text)
    else:
        text = s.board_text
    if not looked_up:
        warnings.append(NOT_LOOKED_UP)
    if problems:
        notes = "\n".join(f"- {plain(p)}" for p in problems)
        view = discord.ui.View(timeout=None)
        if mistakes and change:  # other sideboarding wouldn't help with the limit
            view.add_item(change)
        await reply(interaction, f"Nothing was added.\n{notes}"[:1900], view=view)
        return
    ended = s.status == "closed"
    if ended:
        warnings.insert(0, "Voting has ended. This opens it again, on the earlier hands too.")
    view = discord.ui.View(timeout=None)
    view.add_item(DealButton(s.id, board, new, already, fingerprint(text), ended))
    if change:
        view.add_item(change)
    notes = "".join(f"\n- ⚠️ {plain(w)}" for w in warnings)
    await reply(
        interaction,
        f"**{BOARDS[board]}:** {new.describe()}{changes}\nThey go in this thread. Voting on "
        f"every hand ends {describe_hours(s.vote_hours)} after they're posted.{notes}"[:1900],
        view=view,
    )


class MoreSideboardingForm(SideboardingForm):
    """Sideboarding for the first postboard hands. `new`: the hands asked for before."""

    def __init__(self, s: MulliganSet, lands: Lands, new: HandCounts, typed: str = "") -> None:
        super().__init__(s, lands, typed)
        self.new = new

    async def on_submit(self, interaction: discord.Interaction) -> None:
        s = interaction.client.store.get(self.set_id)
        if s is None:
            await reply(interaction, "I don't have this set any more.")
            return
        typed = self.cards.component.value
        if typed.strip():
            _keep_typed(interaction.user.id, s.id, typed)
        else:
            _drop_typed(interaction.user.id, s.id)
        if await _may_add(interaction, s):
            await offer(interaction, s, Board.POST, self.new, typed)


class SideboardingButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:swaps:(?P<id>[0-9]+):(?P<total>[0-9]+):(?P<six>[0-9]+):(?P<five>[0-9]+)",
):
    """Opens the form for sideboarding. Remembers the hands that were asked for."""

    def __init__(self, set_id: int, new: HandCounts, label: str | None = None) -> None:
        super().__init__(
            discord.ui.Button(
                label=label,
                custom_id=f"mull:swaps:{set_id}:{new.total}:{new.six}:{new.five}",
            )
        )
        self.set_id, self.new = set_id, new

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        new = HandCounts(int(match["total"]), int(match["six"]), int(match["five"]))
        return cls(int(match["id"]), new, item.label)

    async def pressed(self, interaction: discord.Interaction) -> None:
        store = interaction.client.store
        s = store.get(self.set_id)
        if s is None:
            await reply(interaction, "I don't have this set any more.")
            return
        if not await _may_add(interaction, s):
            return
        if Board.POST in store.hand_counts(s.id):
            await reply(
                interaction,
                "This set has postboard hands now, so its sideboarding can't be changed. Press "
                "Deal more hands to add others.",
            )
            return
        typed, _ = _typed.get((interaction.user.id, s.id), ("", None))
        lands = interaction.client.cards.lands(c.name for c in read_decklist(s.deck_text).main)
        await interaction.response.send_modal(MoreSideboardingForm(s, lands, self.new, typed))


class DealButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=(
        r"mull:deal:(?P<id>[0-9]+):(?P<board>pre|post):"
        r"(?P<total>[0-9]+):(?P<six>[0-9]+):(?P<five>[0-9]+):(?P<already>[0-9]+):"
        r"(?P<lists>[0-9a-f]+)(?::(?P<ended>ended))?"
    ),
):
    """Confirms adding hands. `already` is how many there were, so a second press, or two people
    adding at once, can't add them twice. `lists` stands for the sideboarding that was shown, so
    that hands are never dealt from someone else's. `ended`: voting was over, and they were told
    that this opens it again."""

    def __init__(
        self,
        set_id: int,
        board: Board,
        new: HandCounts,
        already: int,
        lists: str,
        ended: bool = False,
    ) -> None:
        super().__init__(
            discord.ui.Button(
                label="Deal them",
                style=discord.ButtonStyle.success,
                custom_id=(
                    f"mull:deal:{set_id}:{board.value}:{new.total}:{new.six}:{new.five}:{already}:"
                    f"{lists}{':ended' if ended else ''}"
                ),
            )
        )
        self.set_id, self.board, self.new, self.already = set_id, board, new, already
        self.lists, self.ended = lists, ended

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        new = HandCounts(int(match["total"]), int(match["six"]), int(match["five"]))
        return cls(
            int(match["id"]),
            Board(match["board"]),
            new,
            int(match["already"]),
            match["lists"],
            match["ended"] is not None,
        )

    async def pressed(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        s = bot.store.get(self.set_id)
        if s is None:
            await reply(interaction, "I don't have this set any more.")
            return
        if not await _may_add(interaction, s):
            return
        if s.status == "closed" and not self.ended:
            await interaction.response.edit_message(
                content="Voting has ended since you asked. Press Deal more hands again if you "
                "want to open it again.",
                view=None,
            )
            return
        if self.board is Board.POST and self.lists != fingerprint(s.board_text):
            await interaction.response.edit_message(
                content="The sideboarding was changed since you asked. Press Deal more hands to "
                "check it and try again.",
                view=None,
            )
            return
        check = _lists(s)
        deck = check.deck.main if self.board is Board.PRE else check.postboard.main
        before = bot.store.hand_counts(s.id).get(self.board, _NONE).total
        seed = secrets.randbits(63)
        hands = deal(
            deck,
            self.new,
            board=self.board,
            seed=seed,
            first=before + 1,
            turns=s.turn_choice,
            lands=bot.cards.lands_to_deal(c.name for c in deck),
        )
        added = bot.store.add_hands(
            s.id,
            self.board,
            seed,
            hands,
            already=self.already,
            asked_by=interaction.user.id,
            now=int(time.time()),
        )
        if not added:
            await interaction.response.edit_message(
                content="Hands were added since you asked. Press Deal more hands to add others.",
                view=None,
            )
            return
        bot.closer.schedule()
        await answer_then_post(interaction, s.id, "Dealing…")
