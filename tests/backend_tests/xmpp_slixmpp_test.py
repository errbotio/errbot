import asyncio
import importlib
import sys
import threading
import types
from collections import defaultdict
from unittest.mock import MagicMock

import pytest

from errbot.backends.base import RoomNotJoinedError


class FakeIqError(Exception):
    pass


class FakeIqTimeout(Exception):
    pass


class FakeJID:
    def __init__(self, jid):
        self._jid = str(jid)

    @property
    def bare(self):
        return self._jid.split("/", 1)[0]

    @property
    def full(self):
        return self._jid

    def __str__(self):
        return self._jid

    def __eq__(self, other):
        return str(self) == str(other)

    def __hash__(self):
        return hash(str(self))


class FakeXEP0030:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    async def get_info(self, jid=None, timeout=None, **kwargs):
        self.calls.append((jid, timeout))
        result = self.responses.get(str(jid))
        if isinstance(result, Exception):
            raise result
        return result or {"disco_info": {"identities": [], "features": []}}


class FakeXEP0045:
    """Mimics slixmpp 1.15 XEP_0045 (nested rooms/our_nicks, async destroy/config)."""

    def __init__(self):
        self.multi_from = False
        self.rooms = defaultdict(lambda: defaultdict())
        self.our_nicks = defaultdict(lambda: defaultdict())
        self.calls = []
        self.destroyed = []
        self.configured = []

    def join_muc(self, room, nick, password=None):
        self.calls.append(("join_muc", room, nick, password))
        self.our_nicks[None][room] = nick
        self.rooms[None][room] = {
            nick: {"room": room, "nick": nick, "affiliation": "owner", "jid": "bot@example.com/res"}
        }

    def leave_muc(self, room, nick, msg=""):
        self.calls.append(("leave_muc", room, nick, msg))
        if None in self.rooms and room in self.rooms[None]:
            del self.rooms[None][room]
        else:
            raise KeyError(room)

    async def destroy(self, room, reason="", altroom=None):
        self.calls.append(("destroy", room))
        self.destroyed.append(room)

    def get_joined_rooms(self):
        return [FakeJID(r) for r in self.rooms.get(None, {})]

    def get_roster(self, room):
        rooms = self.rooms.get(None, {})
        if room not in rooms:
            raise ValueError(f"Room {room} is not joined")
        return list(rooms[room].keys())

    def get_jid_property(self, room, nick, jid_property):
        return self.rooms.get(None, {}).get(room, {}).get(nick, {}).get(jid_property)

    async def get_room_config(self, room):
        self.calls.append(("get_room_config", room))
        return {"form": "default", "room": room}

    async def set_room_config(self, room, form):
        self.calls.append(("set_room_config", room, form))
        self.configured.append((room, form))


class FakeClientXMPP:
    def __init__(self, jid, password, plugin_config=None):
        self.jid = jid
        self.password = password
        self.loop = asyncio.new_event_loop()
        self.plugin = {
            "xep_0030": FakeXEP0030(),
            "xep_0045": FakeXEP0045(),
        }
        self.connect_calls = []
        self.handlers = []

    def register_plugin(self, name):
        pass

    def add_event_handler(self, name, cb):
        self.handlers.append(("add", name))

    def del_event_handler(self, name, cb):
        self.handlers.append(("del", name))

    def connect(self, host=None, port=None):
        self.connect_calls.append((host, port))

    def disconnect(self, wait=True):
        pass

    def send_presence(self, **kwargs):
        pass

    def get_roster(self):
        pass


@pytest.fixture
def xmpp_mod(monkeypatch):
    fake_slixmpp = types.ModuleType("slixmpp")
    fake_slixmpp.JID = FakeJID
    fake_slixmpp.ClientXMPP = FakeClientXMPP

    fake_exc = types.ModuleType("slixmpp.exceptions")
    fake_exc.IqError = FakeIqError
    fake_exc.IqTimeout = FakeIqTimeout

    monkeypatch.setitem(sys.modules, "slixmpp", fake_slixmpp)
    monkeypatch.setitem(sys.modules, "slixmpp.exceptions", fake_exc)
    sys.modules.pop("errbot.backends.xmpp", None)
    mod = importlib.import_module("errbot.backends.xmpp")
    yield mod
    sys.modules.pop("errbot.backends.xmpp", None)


def _make_backend(xmpp_mod, server=None):
    config = types.SimpleNamespace(
        BOT_IDENTITY={
            "username": "bot@example.com",
            "password": "secret",
            **({"server": server} if server is not None else {}),
        },
        BOT_ASYNC=False,
        BOT_PREFIX="!",
        BOT_ADMINS=("admin@example.com",),
        BOT_ALT_PREFIXES=(),
        BOT_ALT_PREFIX_SEPARATORS=(),
        BOT_ALT_PREFIX_CASEINSENSITIVE=False,
        BOT_DATA_DIR="/tmp",
        BOT_EXTRA_PLUGIN_DIR=None,
        DIVERT_TO_PRIVATE=(),
        DIVERT_TO_THREAD=(),
        MESSAGE_SIZE_LIMIT=10000,
        COMPACT_OUTPUT=False,
        XMPP_CA_CERT_FILE=None,
    )
    backend = xmpp_mod.XMPPBackend(config)
    backend.callback_room_joined = MagicMock()
    backend.callback_room_left = MagicMock()
    return backend


def _start_loop_thread(loop):
    started = threading.Event()

    def runner():
        asyncio.set_event_loop(loop)
        loop.call_soon(started.set)
        loop.run_forever()

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    assert started.wait(timeout=2.0)
    return t


def _stop_loop_thread(loop, thread):
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=2.0)
    loop.close()


def test_connect_unpacks_server_tuple(xmpp_mod):
    backend = _make_backend(xmpp_mod, server=("127.0.0.1", 5222))
    try:
        backend.conn.connect()
        assert backend.conn.client.connect_calls == [("127.0.0.1", 5222)]
    finally:
        backend.conn.client.loop.close()


def test_room_leave_and_occupants_use_slixmpp_1_15_api(xmpp_mod):
    backend = _make_backend(xmpp_mod)
    try:
        room = backend.query_room("ops@conference.example.com")
        xep0045 = backend.conn.client.plugin["xep_0045"]

        # Not joined yet: leave() is a safe no-op and does not mutate defaultdict our_nicks
        room.leave(reason="not joined")
        assert None not in xep0045.our_nicks
        with pytest.raises(RoomNotJoinedError):
            _ = room.occupants

        # Join room and add another occupant
        room.join(username="errbot")
        xep0045.rooms[None]["ops@conference.example.com"]["alice"] = {
            "room": "ops@conference.example.com",
            "nick": "alice",
            "affiliation": "member",
            "jid": "alice@example.com/res",
        }

        occs = room.occupants
        assert sorted(o.nick for o in occs) == ["alice", "errbot"]
        assert all(isinstance(o, xmpp_mod.XMPPRoomOccupant) for o in occs)

        room.leave(reason="bye")
        assert ("leave_muc", "ops@conference.example.com", "errbot", "bye") in xep0045.calls
        assert not room.joined
    finally:
        backend.conn.client.loop.close()


def test_room_destroy_and_configure_await_coroutines(xmpp_mod):
    backend = _make_backend(xmpp_mod)
    loop = backend.conn.client.loop
    loop_thread = _start_loop_thread(loop)
    try:
        room = backend.query_room("ephemeral@conference.example.com")
        xep0045 = backend.conn.client.plugin["xep_0045"]

        # Join triggers async configure() -> get_room_config + set_room_config
        room.join(username="errbot")

        # Wait up to 2s for async configure task (sleeps 0.5s once then configures)
        deadline = threading.Event()
        for _ in range(25):
            if xep0045.configured:
                break
            deadline.wait(0.1)
        assert len(xep0045.configured) == 1
        assert xep0045.configured[0][0] == "ephemeral@conference.example.com"

        # Destroy schedules async destroy() on the running loop
        room.destroy()
        for _ in range(20):
            if xep0045.destroyed:
                break
            deadline.wait(0.05)
        assert xep0045.destroyed == ["ephemeral@conference.example.com"]
    finally:
        _stop_loop_thread(loop, loop_thread)


def test_build_identifier_awaits_async_disco_and_falls_back_on_loop_thread(xmpp_mod):
    backend = _make_backend(xmpp_mod)
    loop = backend.conn.client.loop
    xep0030 = backend.conn.client.plugin["xep_0030"]
    xep0045 = backend.conn.client.plugin["xep_0045"]

    xep0030.responses = {
        "ops@conference.example.com": {
            "disco_info": {
                "identities": [("conference", "text", "", "Ops")],
                "features": ["http://jabber.org/protocol/muc"],
            }
        },
        "ops@conference.example.com/alice": {
            "disco_info": {
                "identities": [("client", "pc", "", "")],
                "features": ["http://jabber.org/protocol/muc"],
            }
        },
        "bob@example.com": {
            "disco_info": {
                "identities": [("account", "registered", "", "")],
                "features": [],
            }
        },
        "err@example.com": FakeIqError("service-unavailable"),
        "slow@example.com": FakeIqTimeout("timeout"),
    }

    loop_thread = _start_loop_thread(loop)
    try:
        # From worker thread: awaits async xep_0030.get_info
        room_id = backend.build_identifier("ops@conference.example.com")
        occ_id = backend.build_identifier("ops@conference.example.com/alice")
        person_id = backend.build_identifier("bob@example.com")
        err_id = backend.build_identifier("err@example.com")
        timeout_id = backend.build_identifier("slow@example.com")

        assert isinstance(room_id, xmpp_mod.XMPPRoom)
        assert isinstance(occ_id, xmpp_mod.XMPPRoomOccupant)
        assert isinstance(person_id, xmpp_mod.XMPPPerson)
        assert isinstance(err_id, xmpp_mod.XMPPPerson)
        assert isinstance(timeout_id, xmpp_mod.XMPPPerson)

        # From event loop thread: must not block/deadlock; falls back via joined rooms
        xep0045.join_muc("joined@conference.example.com", "errbot")
        on_loop_results = {}
        done = threading.Event()

        def run_on_loop():
            on_loop_results["room"] = backend.build_identifier("joined@conference.example.com")
            on_loop_results["occ"] = backend.build_identifier("joined@conference.example.com/carol")
            on_loop_results["person"] = backend.build_identifier("dave@example.com")
            done.set()

        loop.call_soon_threadsafe(run_on_loop)
        assert done.wait(timeout=2.0)
        assert isinstance(on_loop_results["room"], xmpp_mod.XMPPRoom)
        assert isinstance(on_loop_results["occ"], xmpp_mod.XMPPRoomOccupant)
        assert isinstance(on_loop_results["person"], xmpp_mod.XMPPPerson)
    finally:
        _stop_loop_thread(loop, loop_thread)
