import types
from unittest.mock import patch

from errbot import BotPlugin
from errbot.core_plugins.textcmds import INROOM, MULTILINE, USER, TextModeCmds


def test_textcmds_deactivate_skips_non_text_mode():
    plugin = object.__new__(TextModeCmds)
    plugin.mode = "slack"
    plugin._bot = types.SimpleNamespace()

    plugin.deactivate()


def test_textcmds_deactivate_saves_state_in_text_mode():
    plugin = object.__new__(TextModeCmds)
    plugin.mode = "text"
    plugin._bot = types.SimpleNamespace(_inroom=True, user="@alice", _multiline=True)
    saved = {}

    with (
        patch.object(BotPlugin, "__setitem__", side_effect=lambda k, v: saved.__setitem__(k, v)),
        patch.object(BotPlugin, "deactivate") as mock_deactivate,
    ):
        plugin.deactivate()
        mock_deactivate.assert_called_once()

    assert saved == {INROOM: True, USER: "@alice", MULTILINE: True}
