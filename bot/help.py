"""What `/mulligan help` shows. Keep it in step with the commands and buttons."""

from __future__ import annotations

import discord

_REPO = "https://github.com/matthewhelfgott/mulligan-bot"
# Two plain asterisks would put everything between them in italics, so they are escaped.
_TEXT = rf"""
I deal opening hands from a decklist, and your team votes on them.

**Commands**
- `/mulligan new` asks for your decklist and settings, then posts the decklist and hands in a thread.
- `/mulligan more` in that thread adds hands and restarts the voting time.
- `/mulligan delete` in that thread deletes the hands, votes and my messages.\*

Tap a card's name on a hand to see the card.

**Buttons on each hand**
- **Keep** or **Mulligan** saves your vote. The hand shows that you voted, but not how. On a 6- or 5-card hand, Keep also asks what you bottom. You can change your vote until voting ends.
- **Peek** shows who voted what, only to you.
- **Show everyone** shows it on the hand, for everyone.

**Buttons under the last hand**
- **Summary so far** shows you the number of votes on each hand.
- **Who voted what** shows you the names.
- **End voting now** ends it for everyone and posts the summary.\* Otherwise, that happens when the voting time is over.

**Buttons under the summary**
- **Full details** shows you each hand's cards, and who kept, mulliganed or bottomed what.

\*Only for whoever started the hands, or someone with Manage Threads.

[About this bot]({_REPO}#readme) · [Privacy policy]({_REPO}/blob/main/PRIVACY.md)
"""  # noqa: E501


def help_embed() -> discord.Embed:
    return discord.Embed(title="How to use this bot", description=_TEXT.strip(), color=0x5865F2)
