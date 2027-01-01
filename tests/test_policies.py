"""The privacy policy makes promises about the code. Change them together."""

import re
from pathlib import Path

import pytest

from bot.closer import KEEP_SETS_S
from bot.panel import DRAFT_LIFE_S
from bot.recent import RECENT_DAYS

ROOT = Path(__file__).parent.parent
DAY_S = 24 * 3600


def read(name):
    return " ".join((ROOT / name).read_text(encoding="utf-8").split())


def test_the_policy_says_how_long_data_is_really_kept():
    policy = read("PRIVACY.md")
    assert f"deleted {KEEP_SETS_S // DAY_S} days after voting ends" in policy
    assert DRAFT_LIFE_S == DAY_S and "never finished is deleted after about a day" in policy
    assert f"for {RECENT_DAYS} days after a decklist was last used" in policy
    assert RECENT_DAYS * DAY_S <= KEEP_SETS_S  # older sets may be gone
    (offsite,) = re.findall(r"--min-age (\d+)d", read("deploy/offsite.sh"))
    trash = 30  # days that cloud storage can keep deleted files, which rclone moves to its trash
    assert f"up to about {int(offsite) + trash} days more" in policy


@pytest.mark.parametrize("name", ["README.md", "PRIVACY.md", "TERMS.md"])
def test_links_to_files_work(name):
    links = re.findall(r"\]\((?!https?://)([^)#]+)", read(name))
    assert all((ROOT / link).is_file() for link in links), links


def test_the_readme_links_to_both_pages():
    assert "](PRIVACY.md)" in read("README.md") and "](TERMS.md)" in read("README.md")
