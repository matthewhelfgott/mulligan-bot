"""Where a set can be posted, and what the bot and the person starting it need there.

A set goes in a new thread in a text channel, or in a forum: every forum post is a thread, and
threads can't hold threads, so there it is a new post or one that already exists.
"""

from __future__ import annotations

import discord

BOT_NEEDS = (
    "view_channel",
    "send_messages",
    "create_public_threads",
    "send_messages_in_threads",
    "embed_links",
    "read_message_history",
)
USER_NEEDS = ("view_channel", "create_public_threads")
# In a forum, creating a post is Send Messages, which Discord calls Create Posts there.
FORUM_BOT_NEEDS = tuple(name for name in BOT_NEEDS if name != "create_public_threads")
FORUM_USER_NEEDS = ("view_channel", "send_messages")
POST_USER_NEEDS = ("view_channel", "send_messages_in_threads")  # in a post that exists
_FORUM_LABELS = {
    "send_messages": "Create Posts",
    "send_messages_in_threads": "Send Messages in Posts",
}


def missing(
    perms: discord.Permissions, needs: tuple[str, ...], labels: dict[str, str] | None = None
) -> list[str]:
    if perms.administrator:
        return []
    lacking = [name for name in needs if not getattr(perms, name)]
    if "send_messages" in lacking and "embed_links" in lacking:
        lacking.remove("embed_links")  # nobody has it without Send Messages, even if it is allowed
    return [(labels or {}).get(name, name.replace("_", " ").title()) for name in lacking]


def is_text_channel(channel: object) -> bool:
    """Announcement channels are TextChannels too, but can't hold ordinary public threads."""
    return isinstance(channel, discord.TextChannel) and channel.type is discord.ChannelType.text


def is_forum(channel: object) -> bool:
    """Media channels are ForumChannels too, but are for pictures."""
    return isinstance(channel, discord.ForumChannel) and channel.type is discord.ChannelType.forum


def usable_tags(forum: discord.ForumChannel) -> list[discord.ForumTag]:
    """Tags that anyone can use, if every post in this forum needs one."""
    return [t for t in forum.available_tags if not t.moderated] if needs_tag(forum) else []


def needs_tag(forum: discord.ForumChannel) -> bool:
    return forum.flags.require_tag


def channel_problem(
    channel: discord.abc.GuildChannel | None,
    member: discord.Member,
    thread_id: int | None = None,
    tag_id: int | None = None,
) -> str | None:
    """Why a set can't be posted there by this person, or None if it can."""
    if is_forum(channel):
        return _forum_problem(channel, member, thread_id, tag_id)
    if not is_text_channel(channel):
        return "Choose a text channel or a forum that I can see."
    if lacking := missing(channel.permissions_for(channel.guild.me), BOT_NEEDS):
        return f"I need these permissions in {channel.mention}: {', '.join(lacking)}."
    if missing(channel.permissions_for(member), USER_NEEDS):
        return f"You can't create threads in {channel.mention}."
    return None


def may_use_locked(forum: discord.ForumChannel, member: discord.Member) -> bool:
    """Whether both the bot and this person can write in locked posts."""
    return not any(
        missing(forum.permissions_for(who), ("manage_threads",)) for who in (forum.guild.me, member)
    )


def _forum_problem(
    forum: discord.ForumChannel, member: discord.Member, thread_id: int | None, tag_id: int | None
) -> str | None:
    mine = forum.permissions_for(forum.guild.me)
    if lacking := missing(mine, FORUM_BOT_NEEDS, _FORUM_LABELS):
        return f"I need these permissions in {forum.mention}: {', '.join(lacking)}."
    theirs = forum.permissions_for(member)
    if thread_id is None:
        if missing(theirs, FORUM_USER_NEEDS):
            return f"You can't create posts in {forum.mention}."
    else:
        if missing(theirs, POST_USER_NEEDS):
            return f"You can't write in posts in {forum.mention}."
        thread = forum.guild.get_thread(thread_id)  # None if archived. Checked when it was chosen
        if thread is not None and thread.parent_id != forum.id:
            return f"Choose a post in {forum.mention}."
        if thread is not None and thread.locked and not may_use_locked(forum, member):
            return f"<#{thread_id}> is locked. Choose another post."
        return None
    if needs_tag(forum) and tag_id not in [t.id for t in usable_tags(forum)]:
        if usable_tags(forum):
            return f"Every post in {forum.mention} needs a tag. Choose where to post in the menu."
        return f"Posts in {forum.mention} need a tag that only moderators can use."
    return None


def may_add_hands(interaction: discord.Interaction, channel_id: int) -> bool:
    """Whether this person can create threads in a set's channel, or write in its forum's posts.
    Never true in a DM."""
    channel = interaction.guild.get_channel(channel_id) if interaction.guild else None
    needs = POST_USER_NEEDS if is_forum(channel) else USER_NEEDS
    return channel is not None and not missing(channel.permissions_for(interaction.user), needs)
