import asyncio
import importlib
import logging
import sys
import threading
import types
from types import SimpleNamespace
from typing import Optional

import pytest

from errbot.backends.base import Message
from errbot.bootstrap import bot_config_defaults


class FakeXEP0045:
    def __init__(self):
        self.calls = []
        self.ourNicks = {}
        self.our_nicks = self.ourNicks
        self.rooms = {}

    def join_muc(self, room, nick, password=None):
        self.calls.append(
            ("join_muc", threading.get_ident(), (room, nick), {"password": password})
        )
        self.ourNicks[room] = nick

    def leave_muc(self, room, nick, msg=""):
        self.calls.append(
            (
                "leave_muc",
                threading.get_ident(),
                (),
                {"room": room, "nick": nick, "msg": msg},
            )
        )
        self.ourNicks.pop(room, None)

    def destroy(self, room):
        self.calls.append(("destroy", threading.get_ident(), (room,), {}))

    def invite(self, room, jid):
        self.calls.append(("invite", threading.get_ident(), (room, jid), {}))

    def get_joined_rooms(self):
        return list(self.ourNicks.keys())


class FakeClientXMPP:
    """Minimal slixmpp.ClientXMPP stand-in backed by a real asyncio loop and Queue."""

    def __init__(self, jid, password, plugin_config=None):
        self.jid = jid
        self.password = password
        self.plugin_config = plugin_config
        self._loop = asyncio.new_event_loop()
        self.plugin = {"xep_0045": FakeXEP0045()}
        self.registered_plugins = []
        self.calls = []
        self.event_handlers = []
        self.waiting_queue: Optional[asyncio.Queue] = None

    @property
    def loop(self):
        return self._loop

    def register_plugin(self, name):
        self.registered_plugins.append(name)

    def add_event_handler(self, name, cb):
        self.event_handlers.append(("add", threading.get_ident(), name, cb))

    def del_event_handler(self, name, cb):
        self.event_handlers.append(("del", threading.get_ident(), name, cb))

    def connect(self, *args, **kwargs):
        self.calls.append(("connect", threading.get_ident(), args, kwargs))

    def disconnect(self, wait=False):
        self.calls.append(("disconnect", threading.get_ident(), (), {"wait": wait}))

    def send_presence(self, **kwargs):
        self.calls.append(("send_presence", threading.get_ident(), (), kwargs))

    def get_roster(self):
        self.calls.append(("get_roster", threading.get_ident(), (), {}))

    def send_message(self, **kwargs):
        self.calls.append(("send_message", threading.get_ident(), (), kwargs))
        self.send(("message", kwargs))

    def send(self, data, use_filters=True):
        self.calls.append(("send", threading.get_ident(), (data,), {"use_filters": use_filters}))
        if self.waiting_queue is not None:
            self.waiting_queue.put_nowait(("send", data, threading.get_ident()))

    def send_raw(self, data):
        self.calls.append(("send_raw", threading.get_ident(), (data,), {}))
        if self.waiting_queue is not None:
            self.waiting_queue.put_nowait(("send_raw", data, threading.get_ident()))


@pytest.fixture
def xmpp_module(monkeypatch):
    fake_slixmpp = types.ModuleType("slixmpp")
    fake_slixmpp.ClientXMPP = FakeClientXMPP
    fake_slixmpp.JID = str

    fake_exceptions = types.ModuleType("slixmpp.exceptions")

    class FakeIqError(Exception):
        pass

    fake_exceptions.IqError = FakeIqError

    monkeypatch.setitem(sys.modules, "slixmpp", fake_slixmpp)
    monkeypatch.setitem(sys.modules, "slixmpp.exceptions", fake_exceptions)
    monkeypatch.delitem(sys.modules, "errbot.backends.xmpp", raising=False)

    module = importlib.import_module("errbot.backends.xmpp")
    yield module
    sys.modules.pop("errbot.backends.xmpp", None)


@pytest.fixture
def xmpp_backend(xmpp_module, tmp_path):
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
    backend = xmpp_module.XMPPBackend(config)
    backend.attach_plugin_manager(SimpleNamespace(get_all_active_plugins=lambda: []))
    yield backend
    if not backend.conn.loop.is_closed():
        backend.conn.loop.close()


def _start_loop_thread(conn):
    """Run XMPPConnection.serve_forever() in a thread with an active asyncio.Queue consumer."""
    started = threading.Event()
    delivered = []
    delivered_event = threading.Event()
    loop_thread_id_holder = {}

    async def consumer():
        conn.client.waiting_queue = asyncio.Queue()
        loop_thread_id_holder["id"] = threading.get_ident()
        started.set()
        try:
            while True:
                item = await conn.client.waiting_queue.get()
                if item is None:
                    break
                delivered.append((item, threading.get_ident()))
                delivered_event.set()
        finally:
            conn.loop.stop()

    def runner():
        conn.loop.create_task(consumer())
        conn.serve_forever()

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    assert started.wait(timeout=2.0), "XMPP event loop thread failed to start"
    return thread, loop_thread_id_holder["id"], delivered, delivered_event


def _stop_loop_thread(conn, thread):
    def shutdown():
        if conn.client.waiting_queue is not None:
            conn.client.waiting_queue.put_nowait(None)
        else:
            conn.loop.stop()

    if conn.loop.is_running():
        conn.loop.call_soon_threadsafe(shutdown)
    thread.join(timeout=2.0)
    assert not thread.is_alive(), "XMPP event loop thread did not stop cleanly"


def test_send_message_from_worker_thread_wakes_event_loop(xmpp_module, xmpp_backend):
    conn = xmpp_backend.conn
    loop_thread, loop_tid, delivered, delivered_event = _start_loop_thread(conn)
    try:
        # Send direct chat message from a foreign worker thread.
        direct_msg = Message(
            body="hello direct",
            frm=xmpp_backend.bot_identifier,
            to=xmpp_module.XMPPPerson("alice", "example.com", "mobile"),
        )
        worker_tid_holder = {}

        def worker():
            worker_tid_holder["id"] = threading.get_ident()
            xmpp_backend.send_message(direct_msg)

        worker_thread = threading.Thread(target=worker)
        worker_thread.start()
        worker_thread.join(timeout=2.0)

        assert worker_tid_holder["id"] != loop_tid
        assert delivered_event.wait(
            timeout=2.0
        ), "Outbound message stalled instead of waking the asyncio event loop"

        assert len(delivered) == 1
        (kind, payload, put_tid), consumer_tid = delivered[0]
        assert kind == "send"
        assert put_tid == loop_tid
        assert consumer_tid == loop_tid
        assert payload == (
            "message",
            {
                "mto": "alice@example.com/mobile",
                "mbody": "hello direct",
                "mhtml": None,
                "mtype": "chat",
            },
        )

        # Verify groupchat message from a foreign worker thread as well.
        delivered_event.clear()
        room = xmpp_backend.query_room("dev@conference.example.com")
        group_msg = Message(body="hello muc", frm=xmpp_backend.bot_identifier, to=room)

        t2 = threading.Thread(target=xmpp_backend.send_message, args=(group_msg,))
        t2.start()
        t2.join(timeout=2.0)

        assert delivered_event.wait(timeout=2.0), "MUC outbound message stalled"
        assert len(delivered) == 2
        (_, muc_payload, muc_put_tid), _ = delivered[1]
        assert muc_put_tid == loop_tid
        assert muc_payload[1]["mto"] == "dev@conference.example.com"
        assert muc_payload[1]["mtype"] == "groupchat"
    finally:
        _stop_loop_thread(conn, loop_thread)


def test_send_message_on_loop_thread_executes_synchronously(xmpp_module, xmpp_backend):
    conn = xmpp_backend.conn
    loop_thread, loop_tid, _, _ = _start_loop_thread(conn)
    done = threading.Event()
    observed_calls = []

    try:
        msg = Message(
            body="same thread",
            frm=xmpp_backend.bot_identifier,
            to=xmpp_module.XMPPPerson("bob", "example.com", None),
        )

        def run_on_loop():
            before = len(conn.client.calls)
            xmpp_backend.send_message(msg)
            # Because we're already on the loop thread, send_message ran inline.
            observed_calls.extend(conn.client.calls[before:])
            done.set()

        conn.loop.call_soon_threadsafe(run_on_loop)
        assert done.wait(timeout=2.0)

        send_msg_calls = [c for c in observed_calls if c[0] == "send_message"]
        assert len(send_msg_calls) == 1
        assert send_msg_calls[0][1] == loop_tid
    finally:
        _stop_loop_thread(conn, loop_thread)


def test_threadsafe_client_marshals_direct_send_and_send_raw(xmpp_backend):
    conn = xmpp_backend.conn
    loop_thread, loop_tid, delivered, delivered_event = _start_loop_thread(conn)
    try:
        # Directly calling client.send() from a worker thread (bypassing XMPPBackend).
        t1 = threading.Thread(target=conn.client.send, args=("<message/>",))
        t1.start()
        t1.join(timeout=2.0)

        assert delivered_event.wait(timeout=2.0), "Direct client.send() stalled"
        (kind, data, put_tid), _ = delivered[0]
        assert kind == "send"
        assert data == "<message/>"
        assert put_tid == loop_tid

        # Directly calling client.send_raw() from a worker thread.
        delivered_event.clear()
        t2 = threading.Thread(target=conn.client.send_raw, args=("<presence/>",))
        t2.start()
        t2.join(timeout=2.0)

        assert delivered_event.wait(timeout=2.0), "Direct client.send_raw() stalled"
        (raw_kind, raw_data, raw_tid), _ = delivered[1]
        assert raw_kind == "send_raw"
        assert raw_data == "<presence/>"
        assert raw_tid == loop_tid
    finally:
        _stop_loop_thread(conn, loop_thread)


def test_change_presence_and_disconnect_marshal_to_loop_thread(xmpp_backend):
    conn = xmpp_backend.conn
    loop_thread, loop_tid, _, _ = _start_loop_thread(conn)
    try:
        def worker():
            xmpp_backend.change_presence(status="away", message="brb")
            conn.disconnect()

        t = threading.Thread(target=worker)
        t.start()
        t.join(timeout=2.0)

        # Flush pending callbacks on the loop thread with a barrier.
        flushed = threading.Event()
        conn.loop.call_soon_threadsafe(flushed.set)
        assert flushed.wait(timeout=2.0)

        presence_calls = [c for c in conn.client.calls if c[0] == "send_presence"]
        disconnect_calls = [c for c in conn.client.calls if c[0] == "disconnect"]
        assert len(presence_calls) == 1
        assert presence_calls[0][1] == loop_tid
        assert presence_calls[0][3] == {"pshow": "away", "pstatus": "brb"}
        assert len(disconnect_calls) == 1
        assert disconnect_calls[0][1] == loop_tid
        assert disconnect_calls[0][3] == {"wait": True}
    finally:
        _stop_loop_thread(conn, loop_thread)


def test_room_operations_marshal_to_loop_thread(xmpp_backend):
    conn = xmpp_backend.conn
    loop_thread, loop_tid, _, _ = _start_loop_thread(conn)
    try:
        room = xmpp_backend.query_room("ops@conference.example.com")
        xep0045 = conn.client.plugin["xep_0045"]

        def run_in_worker(fn, *args, **kwargs):
            t = threading.Thread(target=fn, args=args, kwargs=kwargs)
            t.start()
            t.join(timeout=2.0)
            flushed = threading.Event()
            conn.loop.call_soon_threadsafe(flushed.set)
            assert flushed.wait(timeout=2.0)

        run_in_worker(room.join, username="errbot", password="pw")
        run_in_worker(room.invite, "alice@example.com")
        run_in_worker(room.leave, reason="bye")
        # Leaving again when not joined should be a safe no-op (KeyError handled).
        run_in_worker(room.leave, reason="already left")
        run_in_worker(room.destroy)

        call_names_and_tids = [(name, tid) for name, tid, _, _ in xep0045.calls]
        assert call_names_and_tids == [
            ("join_muc", loop_tid),
            ("invite", loop_tid),
            ("leave_muc", loop_tid),
            ("destroy", loop_tid),
        ]

        muc_handler_ops = [
            (op, tid, name)
            for op, tid, name, _ in conn.client.event_handlers
            if name.startswith("muc::ops@conference.example.com::")
        ]
        assert muc_handler_ops == [
            ("add", loop_tid, "muc::ops@conference.example.com::got_online"),
            ("add", loop_tid, "muc::ops@conference.example.com::got_offline"),
            ("del", loop_tid, "muc::ops@conference.example.com::got_online"),
            ("del", loop_tid, "muc::ops@conference.example.com::got_offline"),
        ]
    finally:
        _stop_loop_thread(conn, loop_thread)


def test_call_on_loop_logs_callback_exception_and_closed_loop(xmpp_backend, caplog):
    conn = xmpp_backend.conn
    loop_thread, _, _, _ = _start_loop_thread(conn)
    try:
        def boom():
            raise RuntimeError("kaboom")

        with caplog.at_level(logging.ERROR):
            t = threading.Thread(target=conn.call_on_loop, args=(boom,))
            t.start()
            t.join(timeout=2.0)

            flushed = threading.Event()
            conn.loop.call_soon_threadsafe(flushed.set)
            assert flushed.wait(timeout=2.0)

        assert any("Error executing" in rec.message for rec in caplog.records)
    finally:
        _stop_loop_thread(conn, loop_thread)

    # After serve_forever exits, thread IDs are cleared.
    assert conn._loop_thread_id is None
    assert conn.client._loop_thread_id is None

    # Closed loop logs a warning instead of raising RuntimeError.
    conn.loop.close()
    called = []
    with caplog.at_level(logging.WARNING):
        conn.call_on_loop(called.append, 1)
    assert called == []
    assert any("XMPP event loop is closed" in rec.message for rec in caplog.records)
