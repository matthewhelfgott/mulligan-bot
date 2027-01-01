"""The message under the last hand, and the summary."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime

import discord

from bot.more import open_more_form
from bot.resume import offer_resume
from bot.text import (
    BOARDS,
    block,
    bottom_line,
    by_choice,
    by_name,
    cards_line,
    plain,
    voter_names,
)
from bot.ui import Pressable, reply
from engine.deal import Board, Lands, land_count
from engine.decklist import HAND
from engine.tally import HandResult, Totals, summarize
from engine.titles import MARKS, short_title
from storage.store import Ballot, HandVotes, MulliganSet

MAX_CHOICES = 10
PAGE_MAX = 4000  # of an embed's 4,096 characters
GONE = "I don't have this set any more."


def closing_embed() -> discord.Embed:
    return discord.Embed(
        title="That's every hand",
        description=(
            "**Summary so far** shows the votes on every hand, and **Who voted what** adds the "
            "names. The full summary is posted here when voting ends."
        ),
    )


def closing_view(set_id: int) -> discord.ui.View:
    return _buttons(set_id, "summary", "voters", "more", "end")


def summary_view(set_id: int) -> discord.ui.View:
    return _buttons(set_id, "voters", "details", "more")


def _buttons(set_id: int, *actions: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in actions:
        view.add_item(ThreadButton(action, set_id))
    return view


def summary_embed(
    s: MulliganSet, results: Sequence[HandVotes], lands: Lands, start: int | None = None
) -> discord.Embed:
    """The whole set: totals, what was kept, and the hands to talk about. `start`: its first
    message, given when the thread holds other sets, which can have the same names."""
    rows = [HandResult(r.hand, r.votes, land_count(r.hand.cards, lands)) for r in results]
    found = summarize(rows)
    embed = discord.Embed(
        title=f"Results: {plain(s.deck_name)} v {plain(s.opponent)}",
        description=f"**{describe(found.overall)}**",
    )
    if start is not None:
        url = f"https://discord.com/channels/{s.guild_id}/{s.thread_id}/{start}"
        embed.description += f"\n[Go to the start of this set]({url})"
    turns = {True: "On the play", False: "On the draw"}
    groups = (
        ("By board", {BOARDS[b]: t for b, t in found.by_board.items()}),
        ("By hand size", {f"{n} cards": t for n, t in found.by_size.items()}),
        ("Play or draw", {turns[p]: t for p, t in found.by_play.items()}),
        ("By lands in hand", {_lands(n): t for n, t in found.by_lands.items()}),
    )
    for title, totals in groups:
        if len(totals) > 1:
            lines = [f"{name}: {describe(t, count=False)}" for name, t in totals.items()]
            embed.add_field(name=title, value="\n".join(lines), inline=False)
    if found.unknown_lands:
        embed.set_footer(
            text=f"Left out by lands, with a card I couldn't look up: {found.unknown_lands}"
        )
    if found.closest:
        links = {r.hand: _link(s, r) for r in results}
        lines = [
            f"{links[r.hand]}: {r.votes.keep} keep, {r.votes.mulligan} mulligan"
            for r in found.closest
        ]
        embed.add_field(name="Closest votes", value="\n".join(lines), inline=False)
    if found.unanimous:
        value = ", ".join(_name(r) for r in found.unanimous)
        embed.add_field(name="Unanimous", value=value, inline=False)
    return embed


def board_embed(board: Board, results: Sequence[HandVotes]) -> discord.Embed:
    """Every hand of one board, with its votes."""
    rows = [HandResult(r.hand, r.votes) for r in results if r.hand.board is board]
    return discord.Embed(
        title=f"Results: {BOARDS[board].lower()}",
        description=f"{describe(summarize(rows).overall)}\n{block(_table(rows))}",
    )


def so_far_embed(results: Sequence[HandVotes]) -> discord.Embed:
    parts = []
    for board, title in BOARDS.items():
        rows = [HandResult(r.hand, r.votes) for r in results if r.hand.board is board]
        if rows:
            parts.append(f"**{title}**\n{block(_table(rows))}")
    return discord.Embed(title="Summary so far", description="\n".join(parts))


def voter_embeds(
    s: MulliganSet, results: Sequence[HandVotes], ballots: Sequence[Ballot]
) -> list[discord.Embed]:
    """Every hand with who kept and who mulliganed, on as many pages as it takes."""
    names = by_choice(ballots, voter_names(ballots))
    texts = []
    for r in results:
        text = _heading(r, _link(s, r))
        for keep, label in ((True, "Keep"), (False, "Mulligan")):
            if voters := names[r.id, keep]:
                text += f"{label} ({len(voters)}): {' · '.join(map(plain, voters))}\n"
        if not r.votes.total:
            text += "No votes\n"
        texts.append(text)
    return _pages("Who voted what", texts)


def detail_embeds(
    s: MulliganSet, results: Sequence[HandVotes], ballots: Sequence[Ballot], lands: Lands
) -> list[discord.Embed]:
    """Every hand with its cards, who mulliganed, and who kept with which cards kept and bottomed,
    on as many pages as it takes."""
    names = voter_names(ballots)
    voters = by_choice(ballots, names)
    sorted_ballots = by_name(ballots, names)
    texts = []
    for r in results:
        # The parts of a hand only go on different pages if it is too long for one.
        parts = [
            f"{_heading(r, _link(s, r, short_title(r.hand)))}{cards_line(r.hand.cards, lands)}\n"
        ]
        if mulligans := voters[r.id, False]:
            parts.append(f"**Mulligan ({len(mulligans)}):** {', '.join(map(plain, mulligans))}\n")
        if keeps := voters[r.id, True]:
            groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
            for b in sorted_ballots:
                if b.hand_id == r.id and b.keep:
                    groups[b.bottom].append(plain(names[b.user_id]))
            if groups.keys() == {()}:  # a 7-card hand, or votes from before the bot asked
                parts.append(f"**Keep ({len(keeps)}):** {', '.join(map(plain, keeps))}\n")
            else:
                parts.append(f"**Keep ({len(keeps)})**\n")
                # The most popular first, then by name. Last, whoever didn't choose any cards.
                for cards, who in sorted(
                    groups.items(), key=lambda g: (not g[0], -len(g[1]), g[0])
                ):
                    text = f"**{', '.join(who)}**\n"
                    if cards:
                        kept = (Counter(r.hand.cards) - Counter(cards)).elements()
                        text += f"{cards_line(kept, lands)}\n{bottom_line(cards, lands)}\n"
                    parts.append(text)
        if not r.votes.total:
            parts.append("No votes\n")
        parts[-1] += "\n"
        whole = "".join(parts)
        texts += [whole] if len(whole) <= PAGE_MAX else parts
    return _pages("Full details", texts)


def bottomed_embeds(
    results: Sequence[HandVotes], ballots: Sequence[Ballot], lands: Lands
) -> list[discord.Embed]:
    """What people bottom on each 6- and 5-card hand that someone keeps, without names, on as many
    pages as it takes. None if nobody chose any cards.

    The pages are counted when voting ends and made again when each is posted. So they may depend
    only on the hands and votes: `lands` can change in between, but it only changes the order."""
    if not any(b.bottom for b in ballots):
        return []
    texts = []
    for r in results:
        if r.hand.size == HAND or not r.votes.keep:
            continue
        lines = [f"**{_name(r)}** · {r.hand.size} cards", cards_line(r.hand.cards, lands)]
        choices = Counter(b.bottom for b in ballots if b.hand_id == r.id and b.bottom)
        # The most popular first, then by name.
        for cards, n in sorted(choices.items(), key=lambda c: (-c[1], c[0])):
            lines.append(f"{bottom_line(cards, lands)} ({n})")
        texts.append("\n".join(lines) + "\n\n")
    return _pages("Results: bottomed cards", texts)


def _pages(title: str, texts: Iterable[str]) -> list[discord.Embed]:
    """Texts on as many pages as it takes. One is only cut if it is too long for a page."""
    pages = [""]
    for text in texts:
        if len(text) > PAGE_MAX:
            text = text[: PAGE_MAX - 2] + "…\n"
        if len(pages[-1]) + len(text) > PAGE_MAX:
            pages.append("")
        pages[-1] += text
    return [
        discord.Embed(
            title=title if len(pages) == 1 else f"{title} ({i} of {len(pages)})", description=page
        )
        for i, page in enumerate(pages, 1)
    ]


def describe(t: Totals, *, count: bool = True) -> str:
    """`8 hands: 4 keep, 3 mulligan, 1 split`"""
    parts = [f"{t.keep} keep", f"{t.mulligan} mulligan"]
    if t.split:
        parts.append(f"{t.split} split")
    if t.no_votes:
        parts.append(f"{t.no_votes} with no votes")
    text = ", ".join(parts)
    return f"{t.hands} hand{'s' if t.hands != 1 else ''}: {text}" if count else text


def _table(rows: Sequence[HandResult]) -> str:
    """At most 26 characters wide, so that rows don't break in two on a phone."""
    lines = ["#  Size Keep Mull Result"]
    for r in rows:
        lines.append(
            f"{r.hand.number:02d} {r.hand.size:<4} {r.votes.keep:<4} {r.votes.mulligan:<4} "
            f"{r.result}"
        )
    return "\n".join(lines)


def _name(r: HandResult | HandVotes) -> str:
    return f"({r.hand.board.value.title()}) {r.hand.number:02d}"


def _posted(results: Iterable[HandVotes]) -> list[HandVotes]:
    """Without hands that are still to be posted, when more are dealt."""
    return [r for r in results if r.message_id]


def _heading(r: HandVotes, name: str) -> str:
    turn = "play" if r.hand.on_play else "draw"
    return f"{MARKS[r.hand.size]} **{name}** · {r.hand.size} cards · on the {turn}\n"


def _link(s: MulliganSet, r: HandVotes, name: str | None = None) -> str:
    url = f"https://discord.com/channels/{s.guild_id}/{s.thread_id}/{r.message_id}"
    return f"[{name or _name(r)}]({url})"


def _lands(n: int) -> str:
    return "1 land" if n == 1 else f"{n} lands"


class ThreadButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:thread:(?P<action>[a-z]+):(?P<id>[0-9]+)(?::(?P<ends>[0-9]+))?",
):
    """The buttons under the hands and the summary. `ends` is on the confirmation only: the end
    time it was asked about, so an old one can't end a vote that was extended since."""

    LABELS = {
        "summary": ("Summary so far", discord.ButtonStyle.primary),
        "voters": ("Who voted what", discord.ButtonStyle.primary),
        "details": ("Full details", discord.ButtonStyle.primary),
        "more": ("Deal more hands", discord.ButtonStyle.secondary),
        "end": ("End voting now", discord.ButtonStyle.secondary),
        "endnow": ("Yes, end voting", discord.ButtonStyle.danger),
        "delete": ("Delete", discord.ButtonStyle.secondary),
        "deletenow": ("Yes, delete it", discord.ButtonStyle.danger),
    }

    def __init__(self, action: str, set_id: int, ends: int | None = None) -> None:
        label, style = self.LABELS[action]
        custom_id = f"mull:thread:{action}:{set_id}" + (f":{ends}" if ends else "")
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=custom_id))
        self.action, self.set_id, self.ends = action, set_id, ends

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        ends = int(match["ends"]) if match["ends"] else None
        return cls(match["action"], int(match["id"]), ends)

    async def pressed(self, interaction: discord.Interaction) -> None:
        store = interaction.client.store
        s = store.get(self.set_id)
        if s is None or s.thread_id != interaction.channel_id:
            await reply(interaction, GONE)
        elif self.action == "summary":
            await reply(interaction, None, embed=so_far_embed(store.results(s.id)))
        elif self.action == "voters":
            for page in voter_embeds(s, _posted(store.results(s.id)), store.ballots(s.id)):
                await reply(interaction, None, embed=page)
        elif self.action == "details":
            results = _posted(store.results(s.id))
            lands = interaction.client.cards.lands(c for r in results for c in r.hand.cards)
            for page in detail_embeds(s, results, store.ballots(s.id), lands):
                await reply(interaction, None, embed=page)
        elif self.action == "more":
            await open_more_form(interaction, s)
        elif self.action == "delete":
            await ask_to_delete(interaction, s)
        elif self.action == "deletenow":
            await self._delete(interaction, s)
        else:
            await self._end(interaction, s)

    async def _end(self, interaction: discord.Interaction, s: MulliganSet) -> None:
        bot = interaction.client
        if not may_manage(interaction, s):
            await reply(
                interaction,
                "Only the person who started this set, or someone with Manage Threads, can end it.",
            )
        elif s.status == "paused" and s.closed_at and bot.poster.resume(s.id):
            try:
                await reply(interaction, "Voting has ended. I'm trying to post the summary again.")
                bot.poster.report_on(s.id, interaction)
            finally:
                bot.poster.add(s.id)
        elif s.status == "closing":
            await reply(interaction, "Voting has ended. The summary is on its way.")
        elif s.status == "paused":
            await offer_resume(interaction, s.id)
        elif s.status == "posting":
            await reply(interaction, "I'm still posting hands. Try again when that's done.")
        elif s.status != "voting":
            await reply(interaction, "Voting has ended.")
        elif self.action == "end":
            view = discord.ui.View(timeout=None)
            view.add_item(ThreadButton("endnow", s.id, s.ends_at))
            await reply(interaction, "End voting for everyone and post the summary?", view=view)
        elif self.ends != s.ends_at:
            await interaction.response.edit_message(
                content="Hands were added since you asked, so voting goes on.", view=None
            )
        else:
            bot.poster.report_on(s.id, interaction)  # tell this person too if posting fails
            bot.closer.end(s.id)
            bot.closer.schedule()
            await interaction.response.edit_message(
                content="Voting has ended. Posting the summary.", view=None
            )

    async def _delete(self, interaction: discord.Interaction, s: MulliganSet) -> None:
        bot = interaction.client
        if not await _may_delete(interaction, s):
            return
        await interaction.response.defer()  # deleting can be slow, such as during a backup
        if not bot.store.delete_set(s.id):  # it changed just now, such as by a second press
            s = bot.store.get(s.id)
            if s is None:
                await reply(interaction, GONE)
            else:
                await _may_delete(interaction, s)
            return
        bot.poster.forget(s.id)
        try:
            await interaction.edit_original_response(
                content="The set is deleted. Removing its messages…", view=None
            )
        finally:
            bot.remover.add(s.thread_id, interaction)


def may_manage(interaction: discord.Interaction, s: MulliganSet) -> bool:
    """Whether this person can end or delete a set."""
    return s.owner_id == interaction.user.id or interaction.permissions.manage_threads


async def _may_delete(interaction: discord.Interaction, s: MulliganSet) -> bool:
    """Whether a set can be deleted now, by this person. Says why not."""
    if not may_manage(interaction, s):
        await reply(
            interaction,
            "Only the person who started this set, or someone with Manage Threads, can delete it.",
        )
    elif s.status in ("posting", "closing"):
        await reply(interaction, "I'm still posting. Try again when that's done.")
    elif (
        getattr(interaction.channel, "locked", False)
        and not interaction.app_permissions.manage_threads
    ):
        await reply(interaction, "I can't remove messages while this thread is locked.")
    else:
        return True
    return False


async def ask_to_delete(interaction: discord.Interaction, s: MulliganSet) -> None:
    if await _may_delete(interaction, s):
        view = discord.ui.View(timeout=None)
        view.add_item(ThreadButton("deletenow", s.id))
        made_by_me = getattr(interaction.channel, "owner_id", None) == interaction.client.user.id
        too = ""
        if made_by_me and interaction.app_permissions.manage_threads:
            too = " If nothing else is in the thread, it is deleted too."
        await reply(
            interaction,
            f"Delete **{plain(s.deck_name)} v {plain(s.opponent)}** ({_started(s)})? Its decklist, "
            "hands and votes are deleted, and my messages for it are removed from this thread."
            f"{too} This can't be undone.",
            view=view,
        )


def _started(s: MulliganSet) -> str:
    """Tells apart sets with the same names."""
    return f"{datetime.fromtimestamp(s.created_at):%b %d, %H:%M}"


def choose_set_view(sets: Sequence[MulliganSet], action: str) -> discord.ui.View:
    """A button for each of the newest sets in a thread, to deal it more hands or delete it."""
    view = discord.ui.View(timeout=None)
    for s in sets[:MAX_CHOICES]:
        button = ThreadButton(action, s.id)
        name = f"{s.deck_name} v {s.opponent}"
        day = f" ({_started(s)})"
        room = 80 - len(day)  # Discord's limit for a button
        button.item.label = (name if len(name) <= room else name[: room - 1] + "…") + day
        view.add_item(button)
    return view
