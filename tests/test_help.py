import re
from unittest.mock import MagicMock

from bot import client as bot_client
from bot.help import help_embed
from bot.results import closing_view, summary_view
from bot.voting import vote_view
from tests.fakes import press


async def test_help_is_private_and_names_real_commands_and_buttons():
    it = press(MagicMock())
    await bot_client.show_help.callback(it)
    call = it.response.send_message.call_args
    assert call.kwargs["ephemeral"]
    text = call.kwargs["embed"].description
    assert "/PRIVACY.md)" in text and "#readme)" in text

    commands = {c.name for c in bot_client.mulligan.commands}
    assert set(re.findall(r"`/mulligan (\w+)`", text)) == commands - {"help"}

    # Each group of buttons by its heading, and the buttons it leaves out to stay short.
    views = {
        "Buttons on each hand": (vote_view(1), set()),
        "Buttons under the last hand": (closing_view(1), {"Deal more hands"}),
        "Buttons under the summary": (summary_view(1), {"Deal more hands", "Who voted what"}),
    }
    for heading, (view, left_out) in views.items():
        group = text.split(f"**{heading}**\n")[1].split("\n\n")[0]
        named = set(re.findall(r"\*\*(.+?)\*\*", group))
        assert named == {item.item.label for item in view.children} - left_out


def test_asterisks_for_the_footnote_are_escaped():
    rest = help_embed().description.replace("**", "")
    assert rest.count("*") == rest.count(r"\*") == 3
