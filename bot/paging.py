"""**Full details** and **Who voted what**: every hand with its votes, in one private message with
buttons and a menu to go through it.

Each button carries the page it is on, and everything is worked out again on each press. So pressing
twice leads to the same place, hands added meanwhile aren't passed over, and the buttons work after
a restart."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence

import discord

from bot.text import bottom_line, by_choice, by_name, cards_line, inert, voter_names
from bot.ui import Pressable, reply
from engine.deal import Lands
from engine.titles import MARKS, short_title
from storage.store import Ballot, HandVotes, MulliganSet

TITLES = {"details": "Full details", "voters": "Who voted what"}
HANDS_PER_PAGE = {"details": 3, "voters": 6}
WHOLE_MAX = 4000  # a set that fits in this many characters is shown whole, without buttons
PART_MAX = 4000  # of an embed's 4,096 characters
NAMES_MAX = 2000  # for one list of names, so that a group with its cards fits in a part
MENU_MAX = 25  # Discord's limit
GONE = "I don't have this set any more."

# A hand as its title, and the pieces below it. Only a hand that is too long for one message is
# broken, between pieces.
HandText = tuple[str, list[str]]


async def open_pages(interaction: discord.Interaction, s: MulliganSet, kind: str) -> None:
    store = interaction.client.store
    results = _posted(store.results(s.id))
    texts = _texts(interaction, kind, s, results, store.ballots(s.id))
    parts = _parts(texts)
    if len(parts) == 1 and len(parts[0]) <= WHOLE_MAX:
        embed = discord.Embed(title=TITLES[kind], description=parts[0])
        await reply(interaction, None, embed=embed)
    else:
        embed, view = _page(interaction, kind, s, results, results[0].id)
        await reply(interaction, None, embed=embed, view=view)


async def _turn(
    interaction: discord.Interaction, kind: str, hand_id: int, part: int = 1, way: str = ""
) -> None:
    """Change the message to the page that has this hand, or to the one before or after it."""
    store = interaction.client.store
    s = store.set_of_hand(hand_id)
    if s is None or s.thread_id != interaction.channel_id:
        await interaction.response.edit_message(content=GONE, embed=None, view=None)
        return
    results = _posted(store.results(s.id))
    embed, view = _page(interaction, kind, s, results, hand_id, part, way)
    await interaction.response.edit_message(embed=embed, view=view)


def _page(
    interaction: discord.Interaction,
    kind: str,
    s: MulliganSet,
    results: Sequence[HandVotes],
    hand_id: int,
    part: int = 1,
    way: str = "",
) -> tuple[discord.Embed, discord.ui.View]:
    """The page with this hand, or with `way` the one before or after it ("prev" or "next"). Its
    hands don't depend on the votes, so a page that is too long has parts instead of moving hands
    to the next one."""
    # Names come from all votes, or the number that tells two people apart could come and go.
    ballots = interaction.client.store.ballots(s.id)

    def parts_of(i: int) -> list[str]:
        return _parts(_texts(interaction, kind, s, groups[i], ballots))

    groups = _groups(results, HANDS_PER_PAGE[kind])
    at = next((i for i, g in enumerate(groups) if hand_id in [r.id for r in g]), 0)
    parts = parts_of(at)
    seen_all = part >= len(parts) and hand_id == groups[at][-1].id
    if way == "next" and seen_all and at + 1 < len(groups):
        at, part = at + 1, 1
        parts = parts_of(at)
    elif way == "prev" and part == 1 and at > 0:
        at -= 1
        parts = parts_of(at)
        part = len(parts)
    elif way:
        part = max(part + (1 if way == "next" else -1), 1)
    part = min(part, len(parts))  # some may be gone, if votes changed
    group = groups[at]
    where = _span(group) + (f", part {part} of {len(parts)}" if len(parts) > 1 else "")
    embed = discord.Embed(title=TITLES[kind], description=parts[part - 1])
    embed.set_footer(text=f"{where} · Page {at + 1} of {len(groups)}")

    first = at == 0 and part == 1
    last = at + 1 == len(groups) and part == len(parts)
    # On the last part, Next carries the last hand. If that isn't the last one any more when it's
    # pressed, or the page has fewer parts, the page is shown again with what was missed.
    end = group[-1] if part == len(parts) else group[0]
    view = discord.ui.View(timeout=None)
    for direction, hand, at_the_end in (("prev", group[0], first), ("next", end, last)):
        button = PageButton(kind, direction, hand.id, part)
        button.item.disabled = at_the_end
        view.add_item(button)
    if len(groups) > 1:
        view.add_item(PagePicker(kind, _menu(groups, at)))
    return embed, view


def _groups(results: Sequence[HandVotes], size: int) -> list[list[HandVotes]]:
    """The hands of each page. Postboard hands start on a new one, so that adding preboard hands
    doesn't move them."""
    groups: list[list[HandVotes]] = []
    for r in results:
        if not groups or len(groups[-1]) == size or groups[-1][0].hand.board != r.hand.board:
            groups.append([])
        groups[-1].append(r)
    return groups


def _menu(groups: Sequence[list[HandVotes]], at: int) -> list[discord.SelectOption]:
    """A line for each page, or for every few pages if there are too many."""
    step = -(-len(groups) // MENU_MAX)
    return [
        discord.SelectOption(
            label=_span([r for g in groups[i : i + step] for r in g]),
            value=str(groups[i][0].id),
            default=i <= at < i + step,
        )
        for i in range(0, len(groups), step)
    ]


def _span(results: Sequence[HandVotes]) -> str:
    """`(Pre) Hands 07–09`"""
    first, last = results[0].hand, results[-1].hand
    if first == last:
        return short_title(first)
    if first.board != last.board:
        return f"{short_title(first)} – {short_title(last)}"
    return f"{short_title(first).replace('Hand', 'Hands')}–{last.number:02d}"


def _parts(hands: Sequence[HandText]) -> list[str]:
    """The text of these hands, in as many messages as it takes."""
    parts = [""]
    for title, pieces in hands:
        whole = f"{title}\n{''.join(pieces)}\n"
        if parts[-1] and len(parts[-1]) + len(whole) > PART_MAX:
            parts.append("")
        if len(whole) <= PART_MAX:
            parts[-1] += whole
            continue
        parts[-1] += f"{title}\n"
        for piece in pieces:
            if len(parts[-1]) + len(piece) >= PART_MAX:
                parts.append(f"{title} (continued)\n")
            parts[-1] += piece
        parts[-1] += "\n"
    return parts


def _texts(
    interaction: discord.Interaction,
    kind: str,
    s: MulliganSet,
    results: Sequence[HandVotes],
    ballots: Sequence[Ballot],
) -> list[HandText]:
    if kind == "voters":
        return _voters(s, results, ballots)
    lands = interaction.client.cards.lands(c for r in results for c in r.hand.cards)
    return _details(s, results, ballots, lands)


def _voters(
    s: MulliganSet, results: Sequence[HandVotes], ballots: Sequence[Ballot]
) -> list[HandText]:
    """Who kept and who mulliganed."""
    voters = by_choice(ballots, voter_names(ballots))
    texts = []
    for r in results:
        pieces = [
            f"{label} ({len(who)}): {_some(who, ' · ')}\n"
            for keep, label in ((True, "Keep"), (False, "Mulligan"))
            if (who := voters[r.id, keep])
        ]
        texts.append((_title(s, r), pieces or ["No votes\n"]))
    return texts


def _details(
    s: MulliganSet, results: Sequence[HandVotes], ballots: Sequence[Ballot], lands: Lands
) -> list[HandText]:
    """The cards, who mulliganed, and who kept, with which cards they keep and bottom."""
    names = voter_names(ballots)
    voters = by_choice(ballots, names)
    sorted_ballots = by_name(ballots, names)
    texts = []
    for r in results:
        pieces = [f"{cards_line(r.hand.cards, lands)}\n"]
        if mulligans := voters[r.id, False]:
            pieces.append(f"**Mulligan ({len(mulligans)}):** {_some(mulligans)}\n")
        if keeps := voters[r.id, True]:
            groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
            for b in sorted_ballots:
                if b.hand_id == r.id and b.keep:
                    groups[b.bottom].append(names[b.user_id])
            if groups.keys() == {()}:  # a 7-card hand, or votes from before the bot asked
                pieces.append(f"**Keep ({len(keeps)}):** {_some(keeps)}\n")
            else:
                heading = f"**Keep ({len(keeps)})**\n"  # on the same page as the first group
                # The most popular first, then by name. Last, whoever didn't choose any cards.
                for cards, who in sorted(
                    groups.items(), key=lambda g: (not g[0], -len(g[1]), g[0])
                ):
                    text = f"{heading}**{_some(who)}**\n"
                    if cards:
                        kept = (Counter(r.hand.cards) - Counter(cards)).elements()
                        text += f"{cards_line(kept, lands)}\n{bottom_line(cards, lands)}\n"
                    pieces.append(text)
                    heading = ""
        if not r.votes.total:
            pieces.append("No votes\n")
        texts.append((_title(s, r), pieces))
    return texts


def _some(names: Sequence[str], between: str = ", ") -> str:
    """As many names as fit, and how many more there are."""
    text = ""
    for i, name in enumerate(names):
        piece = (between if i else "") + inert(name)
        if len(text) + len(piece) > NAMES_MAX:
            return f"{text} …and {len(names) - i} more"
        text += piece
    return text


def _title(s: MulliganSet, r: HandVotes) -> str:
    """`🟥 (Pre) Hand 07 · 5 cards · on the play`, with a link to the hand."""
    url = f"https://discord.com/channels/{s.guild_id}/{s.thread_id}/{r.message_id}"
    turn = "play" if r.hand.on_play else "draw"
    size = r.hand.size
    return f"{MARKS[size]} **[{short_title(r.hand)}]({url})** · {size} cards · on the {turn}"


def _posted(results: Sequence[HandVotes]) -> list[HandVotes]:
    """Without hands that are still to be posted, when more are dealt."""
    return [r for r in results if r.message_id]


class PageButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:page:(?P<kind>[a-z]+):(?P<way>prev|next):(?P<hand>[0-9]+):(?P<part>[0-9]+)",
):
    """Leads to the page before or after the one it is on, which is known by one of its hands."""

    def __init__(self, kind: str, way: str, hand_id: int, part: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Previous" if way == "prev" else "Next",
                style=discord.ButtonStyle.primary,
                custom_id=f"mull:page:{kind}:{way}:{hand_id}:{part}",
            )
        )
        self.kind, self.way, self.hand_id, self.part = kind, way, hand_id, part

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["kind"], match["way"], int(match["hand"]), int(match["part"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        await _turn(interaction, self.kind, self.hand_id, self.part, self.way)


class PagePicker(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Select],
    template=r"mull:pages:(?P<kind>[a-z]+)",
):
    """Jumps to a page. Each line carries the first hand there."""

    def __init__(self, kind: str, options: list[discord.SelectOption]) -> None:
        super().__init__(
            discord.ui.Select(
                custom_id=f"mull:pages:{kind}", placeholder="Go to hands…", options=options
            )
        )
        self.kind = kind

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["kind"], item.options)

    async def pressed(self, interaction: discord.Interaction) -> None:
        await _turn(interaction, self.kind, int(self.item.values[0]))
