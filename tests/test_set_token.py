import pytest

from bot import set_token
from bot.config import Config

TOKEN = "A" * 26 + ".Bbbbbb." + "c" * 38


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("DISCORD_TOKEN", "DEV_GUILD_ID", "DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    file = tmp_path / ".env"
    file.write_text("# x\nDISCORD_TOKEN=old\nDEV_GUILD_ID=12\nDB_PATH=/a/b.db\n", encoding="utf-8")
    return file


def test_the_token_is_replaced_and_never_shown(env, monkeypatch, capsys):
    monkeypatch.setattr(set_token, "getpass", lambda _: f" {TOKEN}\n")
    set_token.main()
    config = Config.load(env)
    assert (config.token, config.dev_guild_id) == (TOKEN, 12)
    assert "old" not in env.read_text(encoding="utf-8") and TOKEN not in capsys.readouterr().out


@pytest.mark.parametrize("pasted", ["", "hello", TOKEN + " " + TOKEN])
def test_something_else_changes_nothing(env, monkeypatch, pasted):
    before = env.read_text(encoding="utf-8")
    monkeypatch.setattr(set_token, "getpass", lambda _: pasted)
    with pytest.raises(SystemExit, match="nothing was changed"):
        set_token.main()
    assert env.read_text(encoding="utf-8") == before
