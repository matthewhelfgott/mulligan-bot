"""Dealing more hands into a set's thread."""

from __future__ import annotations

import hashlib
import secrets
import time

import discord

from bot.panel import (
    NOT_LOOKED_UP,
    answer_then_post,
    filled_in_text,
    text_field,
    unknown_cards,
)
from bot.permissions import may_add_hands
from bot.resume import offer_resume
from bot.text import BOARDS, block, plain, swap_lines
from bot.ui import Form, Pressable, reply
from engine.deal import Board, HandCounts, check_limits, deal
from engine.decklist import MAX_LENGTH
from engine.setup import Check, check_setup, describe_hours, read_counts
from engine.titles import matchup
from storage.store import MulliganSet

_NONE = HandCounts(0)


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
        has_post = Board.POST in interaction.client.store.hand_counts(s.id)
        await interaction.response.send_modal(MoreForm(s, ask_sideboarding=not has_post))


class MoreForm(Form, title="Deal more hands"):
    def __init__(self, s: MulliganSet, *, ask_sideboarding: bool) -> None:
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
        self.total = text_field("Hands to add", "8", max_length=3)
        self.six = text_field("How many at 6 cards", "0", max_length=3, required=False)
        self.five = text_field(
            "How many at 5 cards",
            "0",
            max_length=3,
            required=False,
            description="The rest are at 7 cards.",
        )
        for item in (self.board, self.total, self.six, self.five):
            self.add_item(item)
        self.swaps = None
        if ask_sideboarding:
            # Five items is a form's limit, so the deck names go in the description (at most 100).
            hint = ". Ins and outs, or the full postboard list."
            self.swaps = text_field(
                "Sideboarding, for postboard hands",
                s.board_text,
                long=True,
                max_length=MAX_LENGTH,
                required=False,
                placeholder="-1 Mockingbird\n+1 Practiced Offense",
                description=matchup(s.deck_name, s.opponent, 100 - len(hint)) + hint,
            )
            self.add_item(self.swaps)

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
            new = read_counts(
                self.total.component.value, self.six.component.value, self.five.component.value
            )
        except ValueError as exc:
            await reply(interaction, str(exc))
            return
        typed = self.swaps.component.value if self.swaps else s.board_text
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
        text = s.board_text
        if self.swaps is None:
            typed = text
        if typed != text and (board is Board.PRE or board in counts):
            warnings.append("These hands don't use the sideboarding you typed.")
        if board is Board.POST:
            if board not in counts:  # once postboard hands are posted, their list is settled
                text = typed
            check = _lists(s, text)
            if check.postboard is None:
                problems.append("Postboard hands need sideboarding: ins and outs, or a list.")
            else:
                problems += check.postboard.problems
                warnings += check.postboard.warnings
                names = [c.name for c in check.postboard.main]
                # Once postboard hands are posted, a misspelled name can't be changed.
                if board not in counts and (warning := unknown_cards(interaction.client, names)):
                    warnings.insert(0, warning)
                swaps = swap_lines(check.postboard.outs, check.postboard.ins)
                changes = "\n" + block(swaps, 900) if swaps else ""
                if check.postboard.filled_in:
                    changes += f"\nNames I filled in:\n{filled_in_text(check.postboard, 400)}\n"
            if not problems and text != s.board_text:
                store.update(s.id, board_text=text)
        if not looked_up:
            warnings.append(NOT_LOOKED_UP)
        if problems:
            notes = "\n".join(f"- {plain(p)}" for p in problems)
            await reply(interaction, f"Nothing was added.\n{notes}"[:1900])
            return
        ended = s.status == "closed"
        if ended:
            warnings.insert(0, "Voting has ended. This opens it again, on the earlier hands too.")
        view = discord.ui.View(timeout=None)
        view.add_item(
            DealButton(s.id, board, new, already, fingerprint(text), s.status == "closed")
        )
        notes = "".join(f"\n- ⚠️ {plain(w)}" for w in warnings)
        await reply(
            interaction,
            f"**{BOARDS[board]}:** {new.describe()}{changes}\nThey go in this thread. Voting on "
            f"every hand ends {describe_hours(s.vote_hours)} after they're posted.{notes}"[:1900],
            view=view,
        )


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
