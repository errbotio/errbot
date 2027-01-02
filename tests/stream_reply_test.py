import importlib
import io
import logging
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

from errbot.backends.base import Message, Stream
from errbot.backends.test import TestPerson
from errbot.bootstrap import bot_config_defaults
from errbot.botplugin import BotPlugin


def _make_plugin(bot):
    plugin = BotPlugin.__new__(BotPlugin)
    plugin._bot = bot
    return plugin


def test_stream_in_reply_to_property_and_clone():
    user = TestPerson("alice")
    parent = Message("hello")

    default_stream = Stream(user, io.BytesIO(b"abc"), name="a.txt")
    assert default_stream.in_reply_to is None

    reply_stream = Stream(user, io.BytesIO(b"abc"), name="a.txt", in_reply_to=parent)
    assert reply_stream.in_reply_to is parent

    cloned = reply_stream.clone(io.BytesIO(b"xyz"))
    assert cloned.in_reply_to is parent
    assert cloned.name == "a.txt"


def test_plugin_send_stream_request_forwards_in_reply_to_when_supported():
    calls = []

    class ModernBackend:
        def send_stream_request(
            self, user, fsource, name=None, size=None, stream_type=None, in_reply_to=None
        ):
            calls.append((user, name, size, stream_type, in_reply_to))
            return Stream(user, fsource, name, size, stream_type, in_reply_to=in_reply_to)

    plugin = _make_plugin(ModernBackend())
    user = TestPerson("alice")
    parent = Message("original")

    stream = plugin.send_stream_request(
        user, io.BytesIO(b"data"), name="report.txt", in_reply_to=parent
    )
    assert stream.in_reply_to is parent
    assert calls == [(user, "report.txt", None, None, parent)]


def test_plugin_send_stream_request_forwards_to_var_keyword_backend():
    mock_bot = MagicMock()
    plugin = _make_plugin(mock_bot)
    user = TestPerson("alice")
    parent = Message("original")
    buf = io.BytesIO(b"data")

    plugin.send_stream_request(user, buf, name="report.txt", in_reply_to=parent)
    mock_bot.send_stream_request.assert_called_once_with(
        user, buf, "report.txt", None, None, in_reply_to=parent
    )


def test_plugin_send_stream_request_falls_back_gracefully_for_legacy_backend(caplog):
    calls = []

    class LegacyBackend:
        def send_stream_request(self, user, fsource, name=None, size=None, stream_type=None):
            calls.append((user, name, size, stream_type))
            return Stream(user, fsource, name, size, stream_type)

    plugin = _make_plugin(LegacyBackend())
    user = TestPerson("alice")
    parent = Message("original")

    with caplog.at_level(logging.WARNING, logger="errbot.botplugin"):
        stream = plugin.send_stream_request(
            user, io.BytesIO(b"data"), name="report.txt", in_reply_to=parent
        )

    assert stream.in_reply_to is None
    assert calls == [(user, "report.txt", None, None)]
    assert "does not support in_reply_to" in caplog.text


def test_plugin_send_stream_request_without_in_reply_to_calls_legacy_signature():
    calls = []

    class LegacyBackend:
        def send_stream_request(self, user, fsource, name=None, size=None, stream_type=None):
            calls.append((user, name))
            return Stream(user, fsource, name, size, stream_type)

    plugin = _make_plugin(LegacyBackend())
    user = TestPerson("alice")

    stream = plugin.send_stream_request(user, io.BytesIO(b"data"), name="plain.txt")
    assert stream.in_reply_to is None
    assert calls == [(user, "plain.txt")]


def test_text_backend_send_stream_request_preserves_in_reply_to(tmp_path):
    from errbot.backends.text import TextBackend, TextPerson

    config = SimpleNamespace(
        BOT_DATA_DIR=str(tmp_path),
        BOT_LOG_FILE=str(tmp_path / "errbot.log"),
        BOT_EXTRA_PLUGIN_DIR=[],
        BOT_LOG_LEVEL=logging.DEBUG,
        BOT_PREFIX="!",
        BOT_ASYNC=False,
        BOT_IDENTITY={"username": "@errbot"},
        BOT_ADMINS=("@admin",),
    )
    bot_config_defaults(config)
    backend = TextBackend(config)
    parent = Message("hello")

    stream = backend.send_stream_request(
        TextPerson("alice"), io.BytesIO(b"abc"), name="doc.txt", in_reply_to=parent
    )
    assert stream.in_reply_to is parent


def test_telegram_backend_send_stream_request_passes_reply_to_message_id(
    monkeypatch, tmp_path
):
    fake_telegram = types.ModuleType("telegram")
    fake_telegram.Bot = object
    fake_telegram.Message = object
    fake_telegram.TelegramError = Exception
    monkeypatch.setitem(sys.modules, "telegram", fake_telegram)
    monkeypatch.delitem(sys.modules, "errbot.backends.telegram_messenger", raising=False)

    tg_mod = importlib.import_module("errbot.backends.telegram_messenger")
    try:
        config = SimpleNamespace(
            BOT_DATA_DIR=str(tmp_path),
            BOT_LOG_FILE=str(tmp_path / "errbot.log"),
            BOT_EXTRA_PLUGIN_DIR=[],
            BOT_LOG_LEVEL=logging.DEBUG,
            BOT_PREFIX="!",
            BOT_ASYNC=False,
            BOT_IDENTITY={"token": "123:fake"},
            BOT_ADMINS=("1001",),
        )
        bot_config_defaults(config)
        backend = tg_mod.TelegramBackend(config)
        backend.telegram = MagicMock()
        backend.thread_pool = MagicMock()

        user = tg_mod.TelegramPerson(id=42, username="alice")
        parent = Message("original", extras={"message_id": 9876})

        # Binary upload schedules _telegram_upload_stream with reply_to_message_id
        stream = backend.send_stream_request(
            user,
            io.BytesIO(b"hello"),
            name="note.txt",
            stream_type="document",
            in_reply_to=parent,
        )
        assert stream.in_reply_to is parent
        backend.thread_pool.apply_async.assert_called_once_with(
            backend._telegram_upload_stream,
            (stream,),
            {"reply_to_message_id": 9876},
        )

        # URL upload forwards reply_to_message_id to sendDocument
        url = "https://example.com/file.pdf"
        res = backend.send_stream_request(
            user,
            url,
            name="file.pdf",
            stream_type="document",
            in_reply_to=parent,
        )
        assert res == url
        backend.telegram.sendDocument.assert_called_once_with(
            chat_id="42",
            document=url,
            reply_to_message_id=9876,
        )
    finally:
        sys.modules.pop("errbot.backends.telegram_messenger", None)
