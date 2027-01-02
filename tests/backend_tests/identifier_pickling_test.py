import asyncio
import copyreg
import importlib
import logging
import pickle
import sys
import threading
import types
from types import SimpleNamespace

import pytest

from errbot.bootstrap import bot_config_defaults
from errbot.storage.shelf import ShelfStorage, ShelfStoragePlugin


class FakeNickMask(str):
    @property
    def nick(self):
        return self.split("!", 1)[0]

    @property
    def userhost(self):
        return self.split("!", 1)[1] if "!" in self else ""

    @property
    def user(self):
        uh = self.userhost
        return uh.split("@", 1)[0] if "@" in uh else uh

    @property
    def host(self):
        uh = self.userhost
        return uh.split("@", 1)[1] if "@" in uh else ""


class FakeSingleServerIRCBot:
    def __init__(self, server_list, nickname, realname):
        self.server_list = server_list
        self.nickname = nickname
        self.realname = realname
        self.connection = SimpleNamespace(lock=threading.Lock())
        self.channels = {}


class FakeServerNotConnectedError(Exception):
    pass


class FakeClientXMPP:
    def __init__(self, jid, password, plugin_config=None):
        self.jid = jid
        self.password = password
        self.plugin_config = plugin_config
        self._loop = asyncio.new_event_loop()
        self.disco_calls = []

        def _forbid_disco(**kwargs):
            self.disco_calls.append(kwargs)
            raise AssertionError("xep_0030.get_info must not be called while unpickling")

        self.plugin = {
            "xep_0045": SimpleNamespace(
                lock=threading.Lock(),
                get_joined_rooms=list,
            ),
            "xep_0030": SimpleNamespace(get_info=_forbid_disco),
        }

    @property
    def loop(self):
        return self._loop

    def register_plugin(self, name):
        pass

    def add_event_handler(self, name, cb):
        pass

    def del_event_handler(self, name, cb):
        pass


@pytest.fixture
def irc_backend(monkeypatch, tmp_path):
    fake_irc = types.ModuleType("irc")
    fake_connection = types.ModuleType("irc.connection")
    fake_connection.Factory = lambda **kwargs: kwargs
    fake_bot = types.ModuleType("irc.bot")
    fake_bot.SingleServerIRCBot = FakeSingleServerIRCBot
    fake_client = types.ModuleType("irc.client")
    fake_client.NickMask = FakeNickMask
    fake_client.ServerNotConnectedError = FakeServerNotConnectedError
    fake_client.ServerConnection = object
    fake_client.Event = object
    fake_irc.connection = fake_connection
    fake_irc.bot = fake_bot
    fake_irc.client = fake_client

    monkeypatch.setitem(sys.modules, "irc", fake_irc)
    monkeypatch.setitem(sys.modules, "irc.connection", fake_connection)
    monkeypatch.setitem(sys.modules, "irc.bot", fake_bot)
    monkeypatch.setitem(sys.modules, "irc.client", fake_client)
    monkeypatch.delitem(sys.modules, "errbot.backends.irc", raising=False)

    saved_dispatch = dict(copyreg.dispatch_table)
    module = importlib.import_module("errbot.backends.irc")
    config = SimpleNamespace(
        BOT_DATA_DIR=str(tmp_path),
        BOT_LOG_FILE=str(tmp_path / "errbot.log"),
        BOT_EXTRA_PLUGIN_DIR=[],
        BOT_LOG_LEVEL=logging.DEBUG,
        BOT_PREFIX="!",
        BOT_ASYNC=False,
        BOT_IDENTITY={
            "nickname": "errbot",
            "server": "irc.example.net",
        },
        BOT_ADMINS=("admin!admin@example.net",),
    )
    bot_config_defaults(config)
    backend = module.IRCBackend(config)
    storage_plugin = ShelfStoragePlugin(config)
    backend.attach_storage_plugin(storage_plugin)
    backend.open_storage(storage_plugin, "core")
    try:
        yield module, backend
    finally:
        backend.close_storage()
        copyreg.dispatch_table.clear()
        copyreg.dispatch_table.update(saved_dispatch)
        sys.modules.pop("errbot.backends.irc", None)


@pytest.fixture
def xmpp_backend(monkeypatch, tmp_path):
    fake_slixmpp = types.ModuleType("slixmpp")
    fake_slixmpp.ClientXMPP = FakeClientXMPP
    fake_slixmpp.JID = str

    fake_exceptions = types.ModuleType("slixmpp.exceptions")

    class FakeIqError(Exception):
        pass

    class FakeIqTimeout(Exception):
        pass

    fake_exceptions.IqError = FakeIqError
    fake_exceptions.IqTimeout = FakeIqTimeout

    monkeypatch.setitem(sys.modules, "slixmpp", fake_slixmpp)
    monkeypatch.setitem(sys.modules, "slixmpp.exceptions", fake_exceptions)
    monkeypatch.delitem(sys.modules, "errbot.backends.xmpp", raising=False)

    saved_dispatch = dict(copyreg.dispatch_table)
    module = importlib.import_module("errbot.backends.xmpp")
    config = SimpleNamespace(
        BOT_DATA_DIR=str(tmp_path),
        BOT_LOG_FILE=str(tmp_path / "errbot.log"),
        BOT_EXTRA_PLUGIN_DIR=[],
        BOT_LOG_LEVEL=logging.DEBUG,
        BOT_PREFIX="!",
        BOT_ASYNC=False,
        BOT_IDENTITY={
            "username": "bot@example.com",
            "password": "secret",
        },
        BOT_ADMINS=("admin@example.com",),
    )
    bot_config_defaults(config)
    backend = module.XMPPBackend(config)
    storage_plugin = ShelfStoragePlugin(config)
    backend.attach_storage_plugin(storage_plugin)
    backend.open_storage(storage_plugin, "core")
    try:
        yield module, backend
    finally:
        backend.close_storage()
        if not backend.conn.loop.is_closed():
            backend.conn.loop.close()
        copyreg.dispatch_table.clear()
        copyreg.dispatch_table.update(saved_dispatch)
        sys.modules.pop("errbot.backends.xmpp", None)


def test_irc_identifiers_pickle_and_persist_in_shelf(irc_backend, tmp_path):
    irc_mod, backend = irc_backend

    person = irc_mod.IRCPerson("alice!alice@example.net")
    room = backend.query_room("#general")
    alt_room = backend.query_room("&local")
    occupant = irc_mod.IRCRoomOccupant("alice!alice@example.net", room)
    alt_occupant = irc_mod.IRCRoomOccupant("bob!bob@example.net", alt_room)

    unpickled_person = pickle.loads(pickle.dumps(person))
    assert type(unpickled_person) is irc_mod.IRCPerson
    assert unpickled_person == person
    assert str(unpickled_person) == "alice!alice@example.net"

    unpickled_room = pickle.loads(pickle.dumps(room))
    assert type(unpickled_room) is irc_mod.IRCRoom
    assert unpickled_room == room
    assert unpickled_room is room
    assert unpickled_room._bot is backend

    unpickled_alt_room = pickle.loads(pickle.dumps(alt_room))
    assert type(unpickled_alt_room) is irc_mod.IRCRoom
    assert unpickled_alt_room == alt_room
    assert str(unpickled_alt_room) == "&local"

    unpickled_occupant = pickle.loads(pickle.dumps(occupant))
    assert type(unpickled_occupant) is irc_mod.IRCRoomOccupant
    assert unpickled_occupant == occupant
    assert unpickled_occupant.room is room
    assert str(unpickled_occupant) == "alice!alice@example.net"

    unpickled_alt_occupant = pickle.loads(pickle.dumps(alt_occupant))
    assert type(unpickled_alt_occupant) is irc_mod.IRCRoomOccupant
    assert unpickled_alt_occupant.room is alt_room
    assert unpickled_alt_occupant.nick == "bob"

    shelf = ShelfStorage(str(tmp_path / "plugin.db"))
    try:
        shelf.set("voters", [person, room, occupant])
        loaded = shelf.get("voters")
        assert loaded == [person, room, occupant]
        assert loaded[2].room is room
    finally:
        shelf.close()


def test_irc_unpickle_without_bot_instance(irc_backend):
    irc_mod, backend = irc_backend
    person_data = pickle.dumps(irc_mod.IRCPerson("alice!alice@example.net"))
    room_data = pickle.dumps(backend.query_room("#general"))

    irc_mod.IRCBackend._IRCBackend__bot_instance = None
    assert str(pickle.loads(person_data)) == "alice!alice@example.net"
    with pytest.raises(RuntimeError, match="IRCBackend must be initialized"):
        pickle.loads(room_data)


def test_xmpp_identifiers_pickle_and_persist_in_shelf(xmpp_backend, tmp_path):
    xmpp_mod, backend = xmpp_backend

    person = xmpp_mod.XMPPPerson("alice", "example.com", "laptop")
    room = backend.query_room("devs@conference.example.com")
    occupant = xmpp_mod.XMPPRoomOccupant("devs", "conference.example.com", "alice", room)

    unpickled_person = pickle.loads(pickle.dumps(person))
    assert type(unpickled_person) is xmpp_mod.XMPPPerson
    assert unpickled_person == person
    assert str(unpickled_person) == "alice@example.com/laptop"

    unpickled_room = pickle.loads(pickle.dumps(room))
    assert type(unpickled_room) is xmpp_mod.XMPPRoom
    assert unpickled_room == room
    assert unpickled_room._bot is backend
    assert unpickled_room.xep0045 is backend.conn.client.plugin["xep_0045"]

    unpickled_occupant = pickle.loads(pickle.dumps(occupant))
    assert type(unpickled_occupant) is xmpp_mod.XMPPRoomOccupant
    assert unpickled_occupant == occupant
    assert unpickled_occupant.room == room
    assert unpickled_occupant.room._bot is backend
    assert unpickled_occupant.nick == "alice"

    assert backend.conn.client.disco_calls == []

    shelf = ShelfStorage(str(tmp_path / "plugin.db"))
    try:
        shelf.set("voters", [person, room, occupant])
        loaded = shelf.get("voters")
        assert loaded == [person, room, occupant]
        assert loaded[2].room == room
        assert loaded[2].room._bot is backend
    finally:
        shelf.close()


def test_xmpp_unpickle_without_bot_instance(xmpp_backend):
    xmpp_mod, backend = xmpp_backend
    person_data = pickle.dumps(xmpp_mod.XMPPPerson("alice", "example.com", "laptop"))
    room_data = pickle.dumps(backend.query_room("devs@conference.example.com"))

    xmpp_mod.XMPPBackend._XMPPBackend__bot_instance = None
    assert str(pickle.loads(person_data)) == "alice@example.com/laptop"
    with pytest.raises(RuntimeError, match="XMPPBackend must be initialized"):
        pickle.loads(room_data)


@pytest.fixture
def text_backend(monkeypatch, tmp_path):
    monkeypatch.delitem(sys.modules, "errbot.backends.text", raising=False)
    saved_dispatch = dict(copyreg.dispatch_table)
    module = importlib.import_module("errbot.backends.text")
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
    backend = module.TextBackend(config)
    storage_plugin = ShelfStoragePlugin(config)
    backend.attach_storage_plugin(storage_plugin)
    backend.open_storage(storage_plugin, "core")
    try:
        yield module, backend
    finally:
        backend.close_storage()
        copyreg.dispatch_table.clear()
        copyreg.dispatch_table.update(saved_dispatch)
        sys.modules.pop("errbot.backends.text", None)


@pytest.fixture
def telegram_backend(monkeypatch, tmp_path):
    fake_telegram = types.ModuleType("telegram")
    fake_telegram.Bot = object
    fake_telegram.Message = object

    class FakeTelegramError(Exception):
        pass

    fake_telegram_error = types.ModuleType("telegram.error")
    fake_telegram_error.TelegramError = FakeTelegramError
    fake_telegram.error = fake_telegram_error

    monkeypatch.setitem(sys.modules, "telegram", fake_telegram)
    monkeypatch.setitem(sys.modules, "telegram.error", fake_telegram_error)
    monkeypatch.delitem(sys.modules, "errbot.backends.telegram_messenger", raising=False)

    module = importlib.import_module("errbot.backends.telegram_messenger")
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
    backend = module.TelegramBackend(config)
    storage_plugin = ShelfStoragePlugin(config)
    backend.attach_storage_plugin(storage_plugin)
    backend.open_storage(storage_plugin, "core")
    try:
        yield module, backend
    finally:
        backend.close_storage()
        sys.modules.pop("errbot.backends.telegram_messenger", None)


def test_text_identifiers_pickle_and_persist_in_shelf(text_backend, tmp_path):
    text_mod, backend = text_backend

    person = text_mod.TextPerson("alice")
    room = backend.query_room("#general")
    occupant = text_mod.TextOccupant(person, room)

    unpickled_person = pickle.loads(pickle.dumps(person))
    assert type(unpickled_person) is text_mod.TextPerson
    assert unpickled_person == person
    assert str(unpickled_person) == "@alice"

    unpickled_room = pickle.loads(pickle.dumps(room))
    assert type(unpickled_room) is text_mod.TextRoom
    assert unpickled_room == room
    assert unpickled_room._bot is backend

    unpickled_occupant = pickle.loads(pickle.dumps(occupant))
    assert type(unpickled_occupant) is text_mod.TextOccupant
    assert unpickled_occupant == occupant
    assert unpickled_occupant.room == room
    assert unpickled_occupant.room._bot is backend

    shelf = ShelfStorage(str(tmp_path / "plugin.db"))
    try:
        shelf.set("voters", [person, room, occupant])
        loaded = shelf.get("voters")
        assert loaded == [person, room, occupant]
        assert loaded[2].room == room
    finally:
        shelf.close()


def test_telegram_identifiers_pickle_and_persist_in_shelf(telegram_backend, tmp_path):
    tg_mod, _ = telegram_backend

    person = tg_mod.TelegramPerson(
        id=42, first_name="Alice", last_name="Smith", username="alice"
    )
    room = tg_mod.TelegramRoom(id=-100123456, title="General")
    occupant = tg_mod.TelegramMUCOccupant(
        id=42, room=room, first_name="Alice", last_name="Smith", username="alice"
    )

    unpickled_person = pickle.loads(pickle.dumps(person))
    assert type(unpickled_person) is tg_mod.TelegramPerson
    assert unpickled_person == person
    assert unpickled_person.username == "alice"

    unpickled_room = pickle.loads(pickle.dumps(room))
    assert type(unpickled_room) is tg_mod.TelegramRoom
    assert unpickled_room == room
    assert unpickled_room.title == "General"

    unpickled_occupant = pickle.loads(pickle.dumps(occupant))
    assert type(unpickled_occupant) is tg_mod.TelegramMUCOccupant
    assert unpickled_occupant == occupant
    assert unpickled_occupant.room == room
    assert unpickled_occupant.username == "alice"

    shelf = ShelfStorage(str(tmp_path / "plugin.db"))
    try:
        shelf.set("voters", [person, room, occupant])
        loaded = shelf.get("voters")
        assert loaded == [person, room, occupant]
        assert loaded[2].room == room
    finally:
        shelf.close()
