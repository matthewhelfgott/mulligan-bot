from weakref import WeakValueDictionary

import pytest

from bot import more, remover
from bot import voting as voting_module
from tests.fakes import FakeBot


@pytest.fixture
def bot(tmp_path, monkeypatch):
    # An edit that failed in an earlier test can keep its entry there for a while.
    monkeypatch.setattr(voting_module, "_updates", WeakValueDictionary())
    monkeypatch.setattr(more, "_typed", {})
    monkeypatch.setattr(remover, "GAP_S", 0)
    return FakeBot(tmp_path / "t.db")
