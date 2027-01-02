import importlib
import io
import logging
import sys
import threading
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from errbot.backends.base import STREAM_SUCCESSFULLY_TRANSFERED
from errbot.bootstrap import bot_config_defaults


class FakeTelegramError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class FakeChat(dict):
    def __init__(self, chat_id, chat_type, title=None):
        super().__init__(type=chat_type)
        self.id = chat_id
        self.type = chat_type
        self.title = title


class FakeAsyncBot:
    def __init__(self, token: str):
        self.token = token
        self.initialized = False
        self.shutdown_called = False
        self.sent_messages = []
        self.sent_documents = []
        self.get_updates_calls = []
        self.updates_batches = []
        self.fail_get_me = False

    async def initialize(self):
        self.initialized = True

    async def shutdown(self):
        self.shutdown_called = True

    async def get_me(self):
        if self.fail_get_me:
            raise FakeTelegramError("invalid token")
        return SimpleNamespace(
            id=9999, first_name="zombie", last_name=None, username="errbot_ci_test_bot"
        )

    async def get_updates(self, offset=None, timeout=60):
        self.get_updates_calls.append((offset, timeout))
        if self.updates_batches:
            batch = self.updates_batches.pop(0)
            if isinstance(batch, Exception):
                raise batch
            return batch
        return []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent_messages.append((threading.get_ident(), chat_id, text, kwargs))
        return SimpleNamespace(message_id=100)

    async def send_document(self, chat_id, document, **kwargs):
        data = document.read() if hasattr(document, "read") else document
        self.sent_documents.append((threading.get_ident(), chat_id, data, kwargs))
        return SimpleNamespace(message_id=101)


@pytest.fixture
def telegram_v22_env(monkeypatch, tmp_path):
    created_bots = []

    def _bot_factory(token):
        bot = FakeAsyncBot(token)
        created_bots.append(bot)
        return bot

    fake_telegram = types.ModuleType("telegram")
    fake_telegram.Bot = _bot_factory
    fake_telegram.Message = object
    fake_telegram_error = types.ModuleType("telegram.error")
    fake_telegram_error.TelegramError = FakeTelegramError
    fake_telegram.error = fake_telegram_error

    monkeypatch.setitem(sys.modules, "telegram", fake_telegram)
    monkeypatch.setitem(sys.modules, "telegram.error", fake_telegram_error)
    monkeypatch.delitem(sys.modules, "errbot.backends.telegram_messenger", raising=False)

    tg_mod = importlib.import_module("errbot.backends.telegram_messenger")
    config = SimpleNamespace(
        BOT_DATA_DIR=str(tmp_path),
        BOT_LOG_FILE=str(tmp_path / "errbot.log"),
        BOT_EXTRA_PLUGIN_DIR=[],
        BOT_LOG_LEVEL=logging.DEBUG,
        BOT_PREFIX="!",
        BOT_ASYNC=False,
        BOT_IDENTITY={"token": "123456:fake-token"},
        BOT_ADMINS=("101",),
    )
    bot_config_defaults(config)
    backend = tg_mod.TelegramBackend(config)
    backend.attach_plugin_manager(SimpleNamespace(get_all_active_plugins=list))
    try:
        yield tg_mod, backend, created_bots
    finally:
        backend._stop_loop()
        sys.modules.pop("errbot.backends.telegram_messenger", None)


def test_serve_once_async_polling_and_reply_without_deadlock(telegram_v22_env):
    tg_mod, backend, created_bots = telegram_v22_env
    backend.connect_callback = MagicMock()
    backend.disconnect_callback = MagicMock()

    dm_chat = FakeChat(chat_id=101, chat_type="private")
    alice = SimpleNamespace(id=101, first_name="Alice", last_name=None, username="alice")
    updates = [
        # Non-message update (message is None in python-telegram-bot v20+) must be skipped
        SimpleNamespace(update_id=10, message=None),
        SimpleNamespace(
            update_id=11,
            message=SimpleNamespace(
                message_id=55,
                text="!ping",
                chat=dm_chat,
                from_user=alice,
            ),
        ),
    ]

    received = []

    def _on_message(msg):
        received.append(msg)
        # Sending synchronously from callback_message (BOT_ASYNC=False) must NOT deadlock
        backend.send(msg.frm, "pong")

    backend.callback_message = _on_message

    orig_factory = sys.modules["telegram"].Bot

    def _factory_with_updates(token):
        bot = orig_factory(token)
        bot.updates_batches = [updates]
        return bot

    sys.modules["telegram"].Bot = _factory_with_updates

    # Simulate SIGINT (KeyboardInterrupt on main thread) on the second get_updates poll
    orig_run_coro = backend._run_coro
    get_updates_polls = 0

    def _run_coro_stop_on_second_poll(coro):
        nonlocal get_updates_polls
        if getattr(coro, "__qualname__", "").endswith("get_updates"):
            get_updates_polls += 1
            if get_updates_polls >= 2:
                coro.close()
                raise KeyboardInterrupt()
        return orig_run_coro(coro)

    backend._run_coro = _run_coro_stop_on_second_poll

    store = {}
    backend._store = SimpleNamespace(
        get=lambda k: store[k],
        set=lambda k, v: store.__setitem__(k, v),
    )

    stopped = backend.serve_once()
    assert stopped is True
    assert len(created_bots) == 1
    bot = created_bots[0]
    assert bot.initialized is True
    assert bot.shutdown_called is True
    assert backend.bot_identifier.id == "9999"
    assert backend.bot_identifier.username == "errbot_ci_test_bot"
    assert len(received) == 1
    assert received[0].body == "!ping"
    assert store["_telegram_updates_offset"] == 12
    assert len(bot.sent_messages) == 1
    loop_tid, chat_id, text, _ = bot.sent_messages[0]
    assert loop_tid != threading.get_ident()
    assert chat_id == "101"
    assert text == "pong"
    backend.connect_callback.assert_called_once()
    backend.disconnect_callback.assert_called_once()
    assert backend._loop is None


def test_serve_once_connection_failure_returns_false_and_cleans_up(telegram_v22_env):
    tg_mod, backend, created_bots = telegram_v22_env
    orig_factory = sys.modules["telegram"].Bot

    def _failing_factory(token):
        bot = orig_factory(token)
        bot.fail_get_me = True
        return bot

    sys.modules["telegram"].Bot = _failing_factory

    result = backend.serve_once()
    assert result is False
    assert created_bots[0].initialized is True
    assert created_bots[0].shutdown_called is True
    assert backend._loop is None


def test_send_stream_request_binary_and_url_with_async_bot(telegram_v22_env):
    tg_mod, backend, _ = telegram_v22_env
    backend._start_loop()
    bot = FakeAsyncBot("123456:fake-token")
    backend.telegram = bot
    backend.thread_pool = SimpleNamespace(
        apply_async=lambda fn, args=(), kwds=None: fn(*args, **(kwds or {}))
    )

    user = tg_mod.TelegramPerson(id=101, username="alice")

    # Binary document upload (size=None must not fail debug logging, filename passed)
    stream = backend.send_stream_request(
        user, io.BytesIO(b"hello bytes"), name="report.txt", stream_type="document"
    )
    assert stream.status == STREAM_SUCCESSFULLY_TRANSFERED
    assert len(bot.sent_documents) == 1
    _, chat_id, payload, kwargs = bot.sent_documents[0]
    assert chat_id == "101"
    assert payload == b"hello bytes"
    assert kwargs["filename"] == "report.txt"

    # URL document upload (meta is None -> must not raise TypeError on **meta)
    url = "https://example.com/report.pdf"
    res = backend.send_stream_request(
        user, url, name="report.pdf", stream_type="document"
    )
    assert res == url
    assert bot.sent_documents[-1][2] == url
