"""`/mulligan new`: a form in two pages, then the private setup panel."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import secrets
import time
from collections.abc import Container, Iterable
from datetime import datetime
from typing import TYPE_CHECKING

import aiohttp
import discord

from bot.permissions import (
    channel_problem,
    is_forum,
    is_text_channel,
    may_use_locked,
    needs_tag,
    usable_tags,
)
from bot.recent import RecentDeck, find_deck, recent_decks
from bot.text import block, form_list, plain, swap_lines
from bot.ui import Form, Pressable, only_text, reply
from engine.deal import MAX_PER_BATCH, Board, HandCounts, Lands, Turns, deal
from engine.decklist import MAX_LENGTH, count, read_decklist
from engine.setup import (
    DEFAULT_HANDS,
    Check,
    check_setup,
    describe_hours,
    read_counts,
    read_counts_or_usual,
    read_hours,
)
from engine.sideboard import Postboard
from engine.titles import NAME_MAX, THREAD_NAME_MAX, matchup, thread_name
from storage.store import MulliganSet

if TYPE_CHECKING:
    from bot.client import MulliganBot

log = logging.getLogger(__name__)
DRAFT_LIFE_S = 24 * 3600
_LONG, _SHORT = discord.TextStyle.paragraph, discord.TextStyle.short
_TURNS = {
    Turns.SPLIT: "Split evenly, in random order",
    Turns.PLAY: "Always on the play",
    Turns.DRAW: "Always on the draw",
}
_ASK_TIMEOUT_S = 5
MAX_OPTIONS = 25  # Discord's limit for a menu
# For each long part of the panel. All its text can have 4,000 characters together. The four parts
# are never all this long, since the sideboarding isn't listed while it has mistakes.
_LONG_TEXT = 900
_BLUE, _RED = 0x5865F2, 0xDD2E44
_GREY, _GREEN = discord.ButtonStyle.secondary, discord.ButtonStyle.success
_LIST_MAX = 3000  # a form's texts can have 4,000 characters together
_SWAPS_EXAMPLE = "-1 Mockingbird\n-1 Get Lost\n+1 Practiced Offense\n+1 Avatar's Wrath"


def set_check(s: MulliganSet) -> Check:
    return check_setup(s.deck_text, s.board_text, s.pre, s.post)


def name_for(s: MulliganSet, used: Container[str] = ()) -> str:
    """The name someone typed, or else a default name that isn't used yet."""
    day = datetime.fromtimestamp(s.created_at).date()
    return s.thread_name or thread_name(s.deck_name, s.opponent, day, used)


def used_names(bot: MulliganBot, s: MulliganSet) -> set[str]:
    """The names of the threads in a draft's channel. Discord doesn't list archived ones, but the
    bot's own are saved."""
    threads = getattr(bot.get_channel(s.channel_id), "threads", ())
    return bot.store.thread_names(s.channel_id) | {t.name for t in threads}


# ------------------------------------------------------------------------------ between the pages


def render_next(
    s: MulliganSet, problems: list[str], decks: list[RecentDeck] | None = None
) -> discord.ui.LayoutView:
    """The message after page 1. Discord can't open a form straight from another."""
    has_deck = bool(s.deck_text.strip())  # they came back from the panel
    if problems:
        title, text = "⛔ Check your hand sizes", "\n".join(plain(p) for p in problems)
        text += "\nThe rest is kept."
    elif has_deck:
        title, text = "Your decklist", "It is saved. You can change it"
        text += ", or use another one instead." if decks else "."
    else:
        title = "Next: your decklist"
        text = f"Hands: {s.pre.seven} at 7 cards, {s.pre.six} at 6, {s.pre.five} at 5."
        text += "\nNothing is posted yet."
    small = plain(matchup(s.deck_name, s.opponent, 256))
    if problems:
        buttons = [_button(s, "first", "Fix page 1", _GREEN)]
    else:
        label = "Edit decklist" if has_deck else "Add decklist"
        buttons = [_button(s, "second", label, _GREEN)]
        buttons += [_button(s, "overview", "Overview")] if has_deck else []
        buttons += [_button(s, "first", "Back")]
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(f"-# {small}\n### {title}\n{text}"),
            accent_colour=_RED if problems else _BLUE,
        )
    )
    if decks and not problems:
        view.add_item(discord.ui.ActionRow(DeckPicker(s.id, decks)))
    view.add_item(discord.ui.ActionRow(*buttons, _button(s, "cancel", "Cancel")))
    return view


async def show_next(
    interaction: discord.Interaction, s: MulliganSet, problems: list[str] | None = None
) -> None:
    bot, decks = interaction.client, []
    if not problems:
        decks = recent_decks(bot, interaction.user, int(time.time()), s.deck_name)
    await _show(interaction, render_next(s, problems or [], decks))


async def _show(interaction: discord.Interaction, view: discord.ui.LayoutView) -> None:
    """Draw the private message again. Without the old text and embed, it can also be one from
    before the bot used this layout."""
    await interaction.edit_original_response(content=None, embed=None, view=view)


class DeckPicker(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Select],
    template=r"mull:recent:(?P<id>[0-9]+):[0-9a-f]+",
):
    """Decks that were used lately. Picking one opens it in a form, and nothing is saved yet."""

    def __init__(self, set_id: int, decks: list[RecentDeck] | None = None) -> None:
        options = [deck.option() for deck in decks or ()]
        super().__init__(
            discord.ui.Select(
                # Different each time, so that Discord shows a new menu with nothing picked.
                custom_id=f"mull:recent:{set_id}:{secrets.token_hex(4)}",
                placeholder="Use a recent deck",
                options=options or [discord.SelectOption(label="None", value="0")],
            )
        )
        self.set_id = set_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        s = await own_draft(interaction, self.set_id)
        if s is None:
            return
        # The message may be old. The deck may be gone, or this person may not see it any more.
        store, picked = interaction.client.store, int(self.item.values[0])
        deck = find_deck(interaction.client, interaction.user, int(time.time()), picked)
        if deck is None:
            await interaction.response.defer()
            await show_next(interaction, s)
            await reply(interaction, "That deck isn't available any more.")
            return
        await interaction.response.send_modal(ListsForm(s, deck))
        # Discord ignores picking the same line twice. If they close the form, they need a new menu.
        try:
            await show_next(interaction, s)
            # Discord can be slow. If they sent the form meanwhile, this has replaced the panel.
            if (new := store.get(s.id)) and new != s and new.status == "draft":
                await refresh(interaction, s.id)
        except (discord.HTTPException, aiohttp.ClientError, OSError) as exc:
            log.warning("Could not reset the menu of recent decks: %r", exc)


# ----------------------------------------------------------------------------------- the panel


def render(
    bot: MulliganBot,
    s: MulliganSet,
    member: discord.Member,
    *,
    looked_up: bool = True,
    posts: list[discord.Thread] | None = None,
) -> discord.ui.LayoutView:
    """Every setting with a button beside it, then the menus and what to do next."""
    check = set_check(s)
    deck, post = check.deck, check.postboard
    problems = list(check.problems)
    channel = member.guild.get_channel(s.channel_id)
    channel_trouble = channel_problem(channel, member, s.thread_id, s.tag_id)
    if channel_trouble:
        problems.insert(0, channel_trouble)  # never cut off behind a long list
    warnings = list(check.warnings)
    names = {c.name: None for c in deck.main}
    if post:
        names |= {c.name: None for c in post.main}
    if warning := unknown_cards(bot, names):
        warnings.insert(0, warning)
    if not looked_up:
        warnings.append(NOT_LOOKED_UP)
    if is_forum(channel):
        warnings += forum_warnings(s, channel, posts)

    fix = f"**⛔ Fix before posting**\n{_notes(problems)}" if problems else ""
    please = f"**⚠️ Please check**\n{_notes(warnings)}" if warnings else ""
    swaps = swap_lines(post.outs, post.ins) if post and not post.problems else ""
    swaps = block(swaps, _LONG_TEXT) if swaps else ""
    filled_in = ""
    if post and post.filled_in:
        filled_in = f"**Names I filled in**\n{filled_in_text(post, _LONG_TEXT)}"

    box = discord.ui.Container(accent_colour=_RED if problems else _BLUE)

    def text(content: str) -> None:
        box.add_item(discord.ui.TextDisplay(content))

    def setting(title: str, value: str, action: str, label: str = "Change") -> None:
        button = _button(s, action, label)
        box.add_item(discord.ui.Section(f"**{title}**\n{value}", accessory=button))

    title = f"### {plain(s.deck_name)} v {plain(s.opponent)}"
    if fix:
        text(title)
        text(fix)
        box.add_item(discord.ui.Separator())
    else:
        text(f"{title}\nNothing is posted until you press **{create_label(s, channel)}**.")
    setting(*_hands("Preboard", s.pre), "pre")
    if s.board_text.strip():
        setting(*_hands("Postboard", s.post), "post")
        if not post:
            boarding = "Kept. I'll check it when the decklist is fixed."
        elif post.problems:
            boarding = "Needs fixing"
        else:
            boarding = f"{count(post.outs)} out, {count(post.ins)} in" if swaps else "No changes"
            if post.size_problems:
                boarding = f"Needs fixing: {boarding}"
        setting("Sideboarding", boarding, "board")
        if swaps:  # below the row, because Android draws a code block beside a button wrong
            text(swaps)
    else:
        setting("Postboard hands", "None yet (optional)", "board", "Add sideboarding")
    box.add_item(discord.ui.Separator())
    size = f"{deck.main_count} cards"
    if deck.sideboard:
        size += f" + {deck.sideboard_count} sideboard"
    if not deck.can_deal:
        size = "Needs fixing"
    elif deck.size_problems() or deck.too_big:
        size = f"Needs fixing: {size}"
    setting("Deck", size, "deck")
    setting(*_names_and_place(bot, s, channel), "names")
    if filled_in or please:
        box.add_item(discord.ui.Separator())
    for part in (filled_in, please):
        if part:
            text(part)

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(box)
    usable = is_text_channel(channel) or is_forum(channel)
    menus = [ChannelPicker(s.id, s.channel_id if usable else None)]
    if is_forum(channel) and (places := place_options(s, channel, posts)):
        menus.append(PlacePicker(s.id, places))
    menus.append(TurnsPicker(s.id, s.turn_choice))
    for menu in menus:
        view.add_item(discord.ui.ActionRow(menu))
    create_button = _button(s, "create", create_label(s, channel), _GREEN)
    create_button.item.disabled = bool(problems)
    buttons = [create_button, _button(s, "menu", "Back"), _button(s, "cancel", "Cancel")]
    if channel_trouble:  # it is fixed outside the panel, which can't notice that
        buttons.append(_button(s, "check", "Check again"))
    view.add_item(discord.ui.ActionRow(*buttons))
    return view


def _button(
    s: MulliganSet, action: str, label: str, style: discord.ButtonStyle = _GREY
) -> PanelButton:
    custom_id = f"mull:panel:{action}:{s.id}"
    return PanelButton(
        discord.ui.Button(label=label, style=style, custom_id=custom_id), action, s.id
    )


def _hands(board: str, counts: HandCounts) -> tuple[str, str]:
    """A board's title and value on the panel."""
    if not counts.total:
        return board, "No hands"
    hands = f"{counts.total} hand{'s' if counts.total != 1 else ''}"
    sizes = f"{counts.seven} at 7 cards, {counts.six} at 6, {counts.five} at 5"
    return f"{board}: {hands}", sizes


def _names_and_place(bot: MulliganBot, s: MulliganSet, channel: object) -> tuple[str, str]:
    """The title says what its form changes. An existing post keeps its name."""
    time_to_vote = f"{describe_hours(s.vote_hours)} to vote"
    if s.thread_id:
        return "Names and time", f"In the post <#{s.thread_id}>\n{time_to_vote}"
    kind = "post" if is_forum(channel) else "thread"
    name = plain(name_for(s, used_names(bot, s)))
    where = f"{kind.capitalize()}: {name}\nIn <#{s.channel_id}> · {time_to_vote}"
    return f"Names, {kind} and time", where


def unknown_cards(bot: MulliganBot, names: Iterable[str]) -> str | None:
    """A warning about names that Scryfall doesn't know, which are usually typos."""
    if not (unknown := bot.cards.unknown(names)):
        return None
    return (
        "Scryfall doesn't know: " + ", ".join(unknown) + ". Check the spelling. They can still "
        "be dealt, but are listed with the spells."
    )


NOT_LOOKED_UP = (
    "I couldn't reach Scryfall, so I don't know which cards are lands. Hands may not list lands "
    "first, and some may have no lands or all lands."
)


def filled_in_text(post: Postboard, room: int) -> str:
    """How each short name was read, saying how many don't fit."""
    lines = [f"{plain(typed)} → {plain(name)}" for typed, name in post.filled_in]
    kept = len(lines)
    while kept and len("\n".join(lines[:kept])) > room - 40:
        kept -= 1
    more = [f"…and {len(lines) - kept} more, not shown"] if kept < len(lines) else []
    return "\n".join(lines[:kept] + more)


def _notes(notes: list[str]) -> str:
    text = "\n".join(f"- {plain(note)}" for note in notes)
    return text if len(text) <= _LONG_TEXT else text[: _LONG_TEXT - 1] + "…"


def create_label(s: MulliganSet, channel: object) -> str:
    if s.thread_id:
        return "Post hands"
    return "Create post" if is_forum(channel) else "Create thread"


async def refresh(interaction: discord.Interaction, set_id: int) -> None:
    """Redraw the panel, looking up new cards first."""
    bot = interaction.client
    if not interaction.response.is_done():
        await interaction.response.defer()
    s = await own_draft(interaction, set_id)  # it may have expired just now
    if s is None:
        return
    if not s.deck_text.strip():  # page 2 wasn't sent yet
        await show_next(interaction, s)
        return
    check = set_check(s)
    # A list that can't be posted may be very long, and looking up all of it would take a while.
    names = [] if check.deck.too_big else [c.name for c in check.deck.main]
    if check.postboard and check.postboard.ok and not check.deck.too_big:
        names += [c.name for c in check.postboard.main]
    looked_up = await bot.cards.learn(names)
    s = bot.store.get(set_id)
    if s is None or s.status != "draft":
        return
    channel = interaction.guild.get_channel(s.channel_id)
    posts = await recent_posts(channel) if is_forum(channel) else None
    s = bot.store.get(set_id)
    if s is None or s.status != "draft":
        return
    await _show(interaction, render(bot, s, interaction.user, looked_up=looked_up, posts=posts))


async def own_draft(interaction: discord.Interaction, set_id: int) -> MulliganSet | None:
    """The draft, if it is still one and belongs to this person. Otherwise say why not."""
    s = interaction.client.store.get(set_id)
    if s is None or s.owner_id != interaction.user.id:
        await reply(interaction, "This setup has expired. Use `/mulligan new` to start again.")
    elif s.status != "draft":
        await reply(interaction, "This set has already been created.")
    else:
        return s
    return None


async def save(interaction: discord.Interaction, set_id: int, **values: object) -> None:
    if await own_draft(interaction, set_id) is None:
        return
    interaction.client.store.edit_draft(set_id, **values)
    await refresh(interaction, set_id)


class ChannelPicker(
    Pressable,
    discord.ui.DynamicItem[discord.ui.ChannelSelect],
    template=r"mull:channel:(?P<id>[0-9]+)",
):
    def __init__(self, set_id: int, channel_id: int | None = None) -> None:
        chosen = []
        if channel_id is not None:
            chosen.append(
                discord.SelectDefaultValue(
                    id=channel_id, type=discord.SelectDefaultValueType.channel
                )
            )
        super().__init__(
            discord.ui.ChannelSelect(
                custom_id=f"mull:channel:{set_id}",
                channel_types=[discord.ChannelType.text, discord.ChannelType.forum],
                placeholder="Channel",
                default_values=chosen,
            )
        )
        self.set_id = set_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        s = await own_draft(interaction, self.set_id)
        if s is None:
            return
        chosen = self.item.values[0].id
        moved = {} if chosen == s.channel_id else {"thread_id": None, "tag_id": None}
        await save(interaction, self.set_id, channel_id=chosen, **moved)


async def recent_posts(forum: discord.ForumChannel) -> list[discord.Thread]:
    """The posts that can be chosen, the ones used last first. Asks Discord, because it doesn't
    tell the bot about new messages, and never lists archived posts by itself."""
    try:
        return await asyncio.wait_for(_ask_for_posts(forum), _ASK_TIMEOUT_S)
    except (discord.HTTPException, aiohttp.ClientError, OSError, TimeoutError) as exc:
        log.warning("Could not list the posts in forum %d: %r", forum.id, exc)
        return list(forum.threads)


async def _ask_for_posts(forum: discord.ForumChannel) -> list[discord.Thread]:
    active = [t for t in await forum.guild.active_threads() if t.parent_id == forum.id]
    active.sort(key=lambda t: t.last_message_id or t.id, reverse=True)
    room = MAX_OPTIONS - len(active)
    return active + ([t async for t in forum.archived_threads(limit=room)] if room > 0 else [])


def forum_warnings(
    s: MulliganSet, forum: discord.ForumChannel, posts: list[discord.Thread] | None
) -> list[str]:
    warnings = []
    lines = len(posts or ()) + max(len(usable_tags(forum)), 1)
    if lines > MAX_OPTIONS:
        warnings.append("The menu can't list every post. For another, run /mulligan new inside it.")
    thread = s.thread_id and (
        forum.guild.get_thread(s.thread_id)
        or next((t for t in posts or () if t.id == s.thread_id), None)
    )
    if thread and thread.auto_archive_duration < s.vote_hours * 60:
        after = describe_hours(thread.auto_archive_duration // 60)
        warnings.append(
            f"Discord archives this post after {after} without messages, which is sooner than "
            "voting ends. If a button doesn't work then, write something in the post."
        )
    return warnings


def place_options(
    s: MulliganSet, forum: discord.ForumChannel, posts: list[discord.Thread] | None = None
) -> list[discord.SelectOption]:
    """New post, once for each tag if the forum requires one, then the posts there are."""
    if needs_tag(forum):
        options = [
            discord.SelectOption(
                label=f"New post, tagged {tag.name}",
                value=f"tag-{tag.id}",
                default=not s.thread_id and s.tag_id == tag.id,
            )
            for tag in usable_tags(forum)
        ]
    else:
        options = [discord.SelectOption(label="New post", value="new", default=not s.thread_id)]
    names = {t.id: t.name for t in posts or forum.threads if not t.locked or t.id == s.thread_id}
    if s.thread_id:  # always listed, and first
        names = {s.thread_id: names.get(s.thread_id, "The post you chose")} | names
    for thread_id, name in names.items():
        options.append(
            discord.SelectOption(
                label=name,
                value=str(thread_id),
                description="Add the hands to this post",
                default=thread_id == s.thread_id,
            )
        )
    return options[:MAX_OPTIONS]


class PlacePicker(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Select],
    template=r"mull:place:(?P<id>[0-9]+)",
):
    """Where in a forum: a new post, or an existing one."""

    def __init__(self, set_id: int, options: list[discord.SelectOption] | None = None) -> None:
        super().__init__(
            discord.ui.Select(
                custom_id=f"mull:place:{set_id}",
                placeholder="Where to post",
                options=options or [discord.SelectOption(label="New post", value="new")],
            )
        )
        self.set_id = set_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        s = await own_draft(interaction, self.set_id)
        if s is None:
            return
        kind, _, tag = self.item.values[0].partition("-")
        thread_id = int(kind) if kind.isdecimal() else None
        if thread_id is not None and not await self._is_here(interaction, thread_id):
            await reply(interaction, "I can't post there any more. Choose another post.")
            return
        await save(interaction, self.set_id, thread_id=thread_id, tag_id=int(tag) if tag else None)

    async def _is_here(self, interaction: discord.Interaction, thread_id: int) -> bool:
        guild = interaction.guild
        thread = guild.get_thread(thread_id)
        if thread is None:  # archived, so Discord has to be asked
            await interaction.response.defer()
            try:
                thread = await guild.fetch_channel(thread_id)
            except (discord.HTTPException, discord.InvalidData):
                return False
        s = interaction.client.store.get(self.set_id)  # the forum may have changed meanwhile
        if s is None or not isinstance(thread, discord.Thread) or thread.parent_id != s.channel_id:
            return False
        forum = guild.get_channel(s.channel_id)
        return not thread.locked or may_use_locked(forum, interaction.user)


class TurnsPicker(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Select],
    template=r"mull:turns:(?P<id>[0-9]+)",
):
    def __init__(self, set_id: int, chosen: Turns = Turns.SPLIT) -> None:
        super().__init__(
            discord.ui.Select(
                custom_id=f"mull:turns:{set_id}",
                options=[
                    discord.SelectOption(
                        label=f"Play / draw: {text[0].lower()}{text[1:]}",
                        value=turns.value,
                        default=turns is chosen,
                    )
                    for turns, text in _TURNS.items()
                ],
            )
        )
        self.set_id = set_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        await save(interaction, self.set_id, turns=Turns(self.item.values[0]).value)


class PanelButton(
    Pressable,
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mull:panel:(?P<action>[a-z]+):(?P<id>[0-9]+)",
):
    def __init__(self, button: discord.ui.Button, action: str, set_id: int) -> None:
        super().__init__(button)
        self.action, self.set_id = action, set_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(item, match["action"], int(match["id"]))

    async def pressed(self, interaction: discord.Interaction) -> None:
        s = await own_draft(interaction, self.set_id)
        if s is None:
            return
        if self.action == "cancel":
            await interaction.response.defer()  # deleting can be slow, such as during a backup
            if interaction.client.store.delete_draft(s.id):
                text = only_text("Cancelled. Nothing was posted.", layout=True)
                await interaction.edit_original_response(**text)
            else:  # it changed just now
                await own_draft(interaction, s.id)  # says how
        elif self.action == "menu":
            await interaction.response.defer()
            await show_next(interaction, s)
        elif self.action in ("check", "overview"):
            await refresh(interaction, s.id)
        elif self.action == "create":
            await create(interaction, s)
        else:
            used = used_names(interaction.client, s)
            lands = interaction.client.cards.lands(c.name for c in read_decklist(s.deck_text).main)
            await interaction.response.send_modal(form_for(self.action, s, used, lands))


async def create(interaction: discord.Interaction, s: MulliganSet) -> None:
    check = set_check(s)
    channel = interaction.guild.get_channel(s.channel_id)
    if check.problems or channel_problem(channel, interaction.user, s.thread_id, s.tag_id):
        await refresh(interaction, s.id)  # something changed since the panel was drawn
        return
    now = int(time.time())
    batches = []
    decks = {Board.PRE: (check.deck.main, s.pre)}
    if check.postboard:
        decks[Board.POST] = (check.postboard.main, s.post)
    for board, (deck, counts) in decks.items():
        seed = secrets.randbits(63)
        lands = interaction.client.cards.lands_to_deal(c.name for c in deck)
        hands = deal(deck, counts, board=board, seed=seed, turns=s.turn_choice, lands=lands)
        batches.append((board, seed, hands))
    store = interaction.client.store
    # An existing post keeps its own name, so none is saved for it.
    name = None if s.thread_id else name_for(s, used_names(interaction.client, s))
    store.edit_draft(s.id, thread_name=name)
    ends_at = now + s.vote_hours * 3600
    if not store.start(s.id, batches, asked_by=interaction.user.id, now=now, ends_at=ends_at):
        await reply(interaction, "This set has already been created.")
        return
    doing = {"Create thread": "Creating the thread…", "Create post": "Creating the post…"}
    text = doing.get(create_label(s, channel), "Posting the hands…")
    await answer_then_post(interaction, s.id, text, layout=True)


async def answer_then_post(
    interaction: discord.Interaction, set_id: int, text: str, *, layout: bool = False
) -> None:
    """Replace the private message with `text`, then post. The set is posted even if Discord
    refuses the reply, and progress is shown on the message only once it is there to edit.
    `layout`: as in `only_text`."""
    poster = interaction.client.poster
    try:
        await interaction.response.edit_message(**only_text(text, layout=layout))
        poster.report_on(set_id, interaction, layout=layout)
    finally:
        poster.add(set_id)


# ----------------------------------------------------------------------------------- the forms


def text_field(label: str, value: str = "", *, long: bool = False, **kwargs) -> discord.ui.Label:
    """A labelled text box. Long help goes in `description`; labels stop at 45 characters."""
    description = kwargs.pop("description", None)
    box = discord.ui.TextInput(style=_LONG if long else _SHORT, default=value or None, **kwargs)
    return discord.ui.Label(text=label, description=description, component=box)


class SizesForm(Form):
    """A form that asks how many hands of each size."""

    def add_sizes(self, counts: HandCounts, help_text: str) -> None:
        self.seven = text_field(
            "Hands at 7 cards",
            str(counts.seven),
            max_length=3,
            required=False,
            description=help_text,
        )
        self.six = text_field(
            "Hands at 6 cards",
            str(counts.six),
            max_length=3,
            required=False,
            description="7 cards shown, 1 goes to the bottom.",
        )
        self.five = text_field(
            "Hands at 5 cards",
            str(counts.five),
            max_length=3,
            required=False,
            description="7 cards shown, 2 go to the bottom.",
        )
        for item in (self.seven, self.six, self.five):
            self.add_item(item)

    def sizes(self) -> tuple[str, str, str]:
        """What was typed, for 7, 6 and 5 cards."""
        return tuple(box.component.value for box in (self.seven, self.six, self.five))


def count_values(board: Board, counts: HandCounts) -> dict[str, object]:
    """The columns for one board's hands."""
    b = board.value
    return {f"{b}_total": counts.total, f"{b}_six": counts.six, f"{b}_five": counts.five}


def board_values(s: MulliganSet, text: str) -> dict[str, object]:
    """The columns for new sideboarding. Postboard starts with the same hands as preboard,
    or the usual number if preboard has none."""
    values: dict[str, object] = {"board_text": text}
    if not text.strip():
        values |= count_values(Board.POST, HandCounts(0))
    elif not s.board_text.strip():
        counts = s.pre if s.pre.total else HandCounts(DEFAULT_HANDS)
        values |= count_values(Board.POST, counts)
    return values


class NewSetForm(SizesForm, title="New set: page 1 of 2"):
    """`s`: the draft to change, if they came back to this page."""

    def __init__(self, s: MulliganSet | None = None) -> None:
        super().__init__()
        self.set_id = s.id if s else None
        self.shown = s.pre if s else HandCounts(DEFAULT_HANDS)
        self.deck = text_field(
            "Your deck's name",
            s.deck_name if s else "",
            placeholder="UW Momo",
            max_length=NAME_MAX,
        )
        self.opponent = text_field(
            "Opposing deck",
            s.opponent if s else "",
            placeholder="GW Offense",
            max_length=NAME_MAX,
        )
        self.add_item(self.deck)
        self.add_item(self.opponent)
        self.add_sizes(
            self.shown,
            "Used for preboard, and again for postboard if you add sideboarding. "
            f"At most {MAX_PER_BATCH} hands in total.",
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        store = interaction.client.store
        counts, problems = read_counts_or_usual(*self.sizes())
        deck = " ".join(self.deck.component.value.split()) or "My deck"
        opponent = " ".join(self.opponent.component.value.split()) or "Unknown"
        if self.set_id is None:
            await interaction.response.defer(ephemeral=True, thinking=True)
            set_id = self._start(interaction, deck, opponent)
        else:
            await interaction.response.defer()
            set_id = self.set_id
        s = await own_draft(interaction, set_id)
        if s is None:
            return
        values = {}
        if self.set_id is not None and self._same_sizes():
            problems = []  # only the names changed. Postboard can have its own sizes, which stay
        else:
            values = count_values(Board.PRE, counts)
            if s.board_text.strip() and counts != self.shown:
                values |= count_values(Board.POST, counts)
        store.edit_draft(set_id, deck_name=deck, opponent=opponent, **values)
        if problems:
            await show_next(interaction, store.get(set_id), problems)
        else:
            await refresh(interaction, set_id)

    def _same_sizes(self) -> bool:
        """Whether the boxes are as they were shown."""
        try:
            return read_counts(*self.sizes()) == self.shown
        except ValueError:
            return False

    @staticmethod
    def _start(interaction: discord.Interaction, deck: str, opponent: str) -> int:
        store, now = interaction.client.store, int(time.time())
        store.delete_old_drafts(now - DRAFT_LIFE_S)
        channel, thread_id = interaction.channel, None
        if isinstance(channel, discord.Thread):
            thread, channel = channel, channel.parent or channel
            # A forum post is usually where that deck is discussed, so suggest staying in it.
            thread_id = thread.id if is_forum(channel) else None
        return store.new_draft(
            guild_id=interaction.guild_id,
            owner_id=interaction.user.id,
            channel_id=channel.id,
            thread_id=thread_id,
            deck_name=deck,
            opponent=opponent,
            deck_text="",  # page 2 asks for it
            now=now,
        )


class ListsForm(Form):
    """`picked`: a recent deck to start with, instead of what was typed before."""

    def __init__(self, s: MulliganSet, picked: RecentDeck | None = None) -> None:
        super().__init__(title="Check your deck" if picked else "New set: page 2 of 2")
        self.set_id, self.name = s.id, None
        if picked:
            # The name they typed for this set, unless it belongs to a deck that they replace.
            name = picked.name if s.deck_text.strip() else s.deck_name
            same = name.casefold() == picked.name.casefold()
            self.name = text_field(
                "Your deck's name",
                name,
                max_length=NAME_MAX,
                description="For this set only." if same else f"Saved as {picked.name}.",
            )
            self.add_item(self.name)
        self.cards = text_field(
            "Decklist",
            picked.text if picked else s.deck_text,
            long=True,
            max_length=MAX_LENGTH,
            description="Check the list, and change what you like."
            if picked
            else "Paste an export. Include the sideboard if you have one.",
        )
        self.swaps = text_field(
            "Sideboarding (optional)",
            "" if picked else s.board_text,  # it was for another deck
            long=True,
            max_length=MAX_LENGTH,
            required=False,
            placeholder=_SWAPS_EXAMPLE,
            description="Leave it empty for preboard hands only. Or type ins and outs, or the full "
            "postboard list.",
        )
        self.add_item(self.cards)
        self.add_item(self.swaps)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        s = await own_draft(interaction, self.set_id)
        if s is None:
            return
        # A picked deck starts afresh, with the usual postboard hands if it has sideboarding.
        before = dataclasses.replace(s, board_text="") if self.name else s
        values = board_values(before, self.swaps.component.value)
        if self.name:
            values["deck_name"] = " ".join(self.name.component.value.split()) or s.deck_name
            if s.deck_text.strip():  # a name they gave the thread was for the other deck
                values["thread_name"] = None
        await save(interaction, self.set_id, deck_text=self.cards.component.value, **values)


class NamesForm(Form, title="Names and time"):
    def __init__(self, s: MulliganSet, used: Container[str]) -> None:
        super().__init__()
        self.set_id, self.shown = s.id, name_for(s, used)
        self.deck = text_field("Your deck's name", s.deck_name, max_length=NAME_MAX)
        self.opponent = text_field("Opposing deck", s.opponent, max_length=NAME_MAX)
        self.thread = None  # an existing post keeps its name
        if not s.thread_id:
            self.thread = text_field(
                "Name of the new thread or post",
                self.shown,
                max_length=THREAD_NAME_MAX,
                required=False,
                description="Leave it empty for the default name.",
            )
        self.time = text_field(
            "Voting time", describe_hours(s.vote_hours), max_length=20, description="Up to 7 days."
        )
        for item in (self.deck, self.opponent, self.thread, self.time):
            if item is not None:
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            hours = read_hours(self.time.component.value)
        except ValueError as exc:
            await reply(interaction, str(exc))
            return
        s = await own_draft(interaction, self.set_id)
        if s is None:
            return
        typed = " ".join(self.thread.component.value.split()) if self.thread else self.shown
        # An untouched name keeps following the deck names, unless it was already custom.
        custom = s.thread_name if typed == self.shown else typed or None
        await save(
            interaction,
            self.set_id,
            deck_name=" ".join(self.deck.component.value.split()) or s.deck_name,
            opponent=" ".join(self.opponent.component.value.split()) or s.opponent,
            thread_name=custom,
            vote_hours=hours,
        )


class DeckForm(Form, title="Decklist"):
    def __init__(self, s: MulliganSet) -> None:
        super().__init__()
        self.set_id = s.id
        self.cards = text_field("Decklist", s.deck_text, long=True, max_length=MAX_LENGTH)
        self.add_item(self.cards)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await save(interaction, self.set_id, deck_text=self.cards.component.value)


class SideboardingForm(Form, title="Sideboarding"):
    """What the panel's form and the one of Deal more hands have in common. `typed`: what to start
    with instead of the set's sideboarding."""

    def __init__(self, s: MulliganSet, lands: Lands, typed: str = "") -> None:
        super().__init__()
        self.set_id = s.id
        self.cards = text_field(
            "Ins and outs, or the full postboard list",
            typed or s.board_text,
            long=True,
            max_length=MAX_LENGTH,
            required=False,
            placeholder=_SWAPS_EXAMPLE,
            description=matchup(s.deck_name, s.opponent, 100),  # Discord's limit
        )
        # The box comes first, because Discord only puts the cursor in it if nothing is above it.
        self.add_item(self.cards)
        if cards := form_list(read_decklist(s.deck_text), lands, _LIST_MAX):
            self.add_item(discord.ui.TextDisplay(cards))


class BoardForm(SideboardingForm):
    async def on_submit(self, interaction: discord.Interaction) -> None:
        s = await own_draft(interaction, self.set_id)
        if s is None:
            return
        await save(interaction, self.set_id, **board_values(s, self.cards.component.value))


class HandsForm(SizesForm):
    def __init__(self, s: MulliganSet, board: Board) -> None:
        super().__init__(title="Preboard hands" if board is Board.PRE else "Postboard hands")
        self.set_id, self.board = s.id, board
        if board is Board.PRE:
            counts, mine, other = s.pre, "preboard", "postboard"
        else:
            counts, mine, other = s.post, "postboard", "preboard"
        self.add_sizes(
            counts, f"Only for {mine}. At most {MAX_PER_BATCH} hands together with {other}."
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            counts = read_counts(*self.sizes())
        except ValueError as exc:
            await reply(interaction, str(exc))
            return
        await save(interaction, self.set_id, **count_values(self.board, counts))


def form_for(
    action: str, s: MulliganSet, used: Container[str] = (), lands: Lands | None = None
) -> Form:
    if action == "first":
        return NewSetForm(s)
    if action == "second":
        return ListsForm(s)
    if action == "names":
        return NamesForm(s, used)
    if action in ("pre", "post"):
        return HandsForm(s, Board(action))
    if action == "board":
        return BoardForm(s, lands or {})
    return DeckForm(s)
