import importlib
import logging
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from errbot.backends.base import Message
from errbot.bootstrap import bot_config_defaults


class FakeChat(dict):
    def __init__(self, chat_id, chat_type, title=None):
        super().__init__(type=chat_type)
        self.id = chat_id
        self.type = chat_type
        self.title = title


def _fake_tg_message(
    message_id,
    text,
    chat,
    from_user=None,
    reply_to_message=None,
    caption=None,
):
    return SimpleNamespace(
        message_id=message_id,
        text=text,
        caption=caption,
        chat=chat,
        from_user=from_user,
        reply_to_message=reply_to_message,
    )


@pytest.fixture
def telegram_backend(monkeypatch, tmp_path):
    fake_telegram = types.ModuleType("telegram")
    fake_telegram.Bot = object
    fake_telegram.Message = object
    fake_telegram.TelegramError = Exception

    monkeypatch.setitem(sys.modules, "telegram", fake_telegram)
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
        BOT_ADMINS=("1001",),
    )
    bot_config_defaults(config)
    backend = tg_mod.TelegramBackend(config)
    backend.telegram = MagicMock()
    backend.bot_identifier = tg_mod.TelegramPerson(
        id=9999, first_name="Err", username="errbot"
    )
    backend.attach_plugin_manager(SimpleNamespace(get_all_active_plugins=list))
    try:
        yield tg_mod, backend
    finally:
        sys.modules.pop("errbot.backends.telegram_messenger", None)


def test_handle_message_populates_parent_from_reply_to_message(telegram_backend):
    tg_mod, backend = telegram_backend
    received = []
    backend.callback_message = received.append

    chat = FakeChat(chat_id=-100123456, chat_type="supergroup", title="Devs")
    alice = SimpleNamespace(id=101, first_name="Alice", last_name="A", username="alice")
    bob = SimpleNamespace(id=202, first_name="Bob", last_name="B", username="bob")

    parent_tg = _fake_tg_message(message_id=50, text="original question", chat=chat, from_user=alice)
    reply_tg = _fake_tg_message(
        message_id=51,
        text="!testcmd",
        chat=chat,
        from_user=bob,
        reply_to_message=parent_tg,
    )

    backend._handle_message(reply_tg)

    assert len(received) == 1
    msg = received[0]
    assert msg.body == "!testcmd"
    assert msg.extras["message_id"] == 51
    assert isinstance(msg.frm, tg_mod.TelegramMUCOccupant)
    assert msg.frm.id == "202"
    assert msg.parent is not None
    assert msg.parent.body == "original question"
    assert msg.parent.extras["message_id"] == 50
    assert msg.parent.frm.id == "101"
    assert msg.parent.to.id == "-100123456"
    assert msg.parent.parent is None


def test_handle_message_reply_to_caption_only_parent_and_private_chat(telegram_backend):
    tg_mod, backend = telegram_backend
    received = []
    backend.callback_message = received.append

    dm_chat = FakeChat(chat_id=101, chat_type="private")
    alice = SimpleNamespace(id=101, first_name="Alice", last_name=None, username="alice")

    # Parent is a photo with caption (text is None)
    parent_tg = _fake_tg_message(
        message_id=70, text=None, caption="look at this", chat=dm_chat, from_user=alice
    )
    reply_tg = _fake_tg_message(
        message_id=71,
        text="following up",
        chat=dm_chat,
        from_user=alice,
        reply_to_message=parent_tg,
    )

    backend._handle_message(reply_tg)

    assert len(received) == 1
    msg = received[0]
    assert isinstance(msg.frm, tg_mod.TelegramPerson)
    assert msg.parent is not None
    assert msg.parent.body == "look at this"
    assert msg.parent.extras["message_id"] == 70


def test_send_with_in_reply_to_and_msg_parent_passes_reply_to_message_id(
    telegram_backend,
):
    tg_mod, backend = telegram_backend
    received = []
    backend.callback_message = received.append

    chat = FakeChat(chat_id=-100123456, chat_type="supergroup", title="Devs")
    alice = SimpleNamespace(id=101, first_name="Alice", last_name=None, username="alice")
    bob = SimpleNamespace(id=202, first_name="Bob", last_name=None, username="bob")

    parent_tg = _fake_tg_message(message_id=50, text="original", chat=chat, from_user=alice)
    reply_tg = _fake_tg_message(
        message_id=51, text="!testcmd", chat=chat, from_user=bob, reply_to_message=parent_tg
    )
    backend._handle_message(reply_tg)
    incoming = received[0]

    # Exact issue #1647 usage: replying to msg.parent in a group chat
    room_id = backend.build_identifier(incoming.frm.room.id)
    backend.send(room_id, "answering parent", in_reply_to=incoming.parent)
    backend.telegram.sendMessage.assert_called_once_with(
        "-100123456", "answering parent", reply_to_message_id=50
    )

    # Replying directly to incoming msg
    backend.telegram.sendMessage.reset_mock()
    backend.send(room_id, "answering command", in_reply_to=incoming)
    backend.telegram.sendMessage.assert_called_once_with(
        "-100123456", "answering command", reply_to_message_id=51
    )


def test_send_message_without_parent_or_without_message_id(telegram_backend, caplog):
    tg_mod, backend = telegram_backend
    room = tg_mod.TelegramRoom(id=-100123456, title="Devs")

    # Plain message (no parent)
    backend.send(room, "hello")
    backend.telegram.sendMessage.assert_called_once_with("-100123456", "hello")

    # Parent without Telegram message_id logs warning and still sends
    backend.telegram.sendMessage.reset_mock()
    parent_without_id = Message(
        "plain",
        frm=tg_mod.TelegramPerson(id=101, username="alice"),
        to=room,
    )
    with caplog.at_level(logging.WARNING, logger="errbot.backends.telegram_messenger"):
        backend.send(room, "fallback", in_reply_to=parent_without_id)

    backend.telegram.sendMessage.assert_called_once_with("-100123456", "fallback")
    assert "does not contain a Telegram message_id" in caplog.text


def test_build_reply_threaded_behavior(telegram_backend):
    tg_mod, backend = telegram_backend
    room = tg_mod.TelegramRoom(id=-100123456, title="Devs")
    occupant = tg_mod.TelegramMUCOccupant(id=101, room=room, username="alice")
    group_msg = Message("hi", frm=occupant, to=room, extras={"message_id": 88})

    # Normal reply: no parent
    plain_reply = backend.build_reply(group_msg, "ok")
    assert plain_reply.to == room
    assert plain_reply.parent is None

    # Threaded group reply: sets parent so send_message passes reply_to_message_id
    threaded_reply = backend.build_reply(group_msg, "ok", threaded=True)
    assert threaded_reply.to == room
    assert threaded_reply.parent is group_msg

    # Private divert from group chat: must NOT carry group message_id across chats
    private_reply = backend.build_reply(group_msg, "secret", private=True, threaded=True)
    assert private_reply.to == occupant
    assert private_reply.parent is None
