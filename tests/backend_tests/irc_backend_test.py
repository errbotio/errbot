import concurrent.futures
import importlib
import sys
import threading
import time
import types
from types import SimpleNamespace

import pytest

from errbot.rendering import ThreadSafeMarkdown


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


class FakeServerNotConnectedError(Exception):
    pass


class FakeSingleServerIRCBot:
    def __init__(self, server_list, nickname, realname):
        self.server_list = server_list
        self.nickname = nickname
        self.realname = realname
        self.connection = SimpleNamespace()
        self.channels = {}


@pytest.fixture
def irc_module(monkeypatch):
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

    module = importlib.import_module("errbot.backends.irc")
    module.enable_format("irc", module.IRC_CHRS)
    try:
        yield module
    finally:
        sys.modules.pop("errbot.backends.irc", None)


def make_connection(irc_module, privmsg):
    conn = irc_module.IRCConnection(
        bot=SimpleNamespace(),
        nickname="errbot",
        server="irc.example.net",
        private_rate=0,
        channel_rate=0,
    )
    conn.connection.privmsg = privmsg
    return conn


def test_irc_md_returns_thread_safe_markdown(irc_module):
    assert isinstance(irc_module.irc_md(), ThreadSafeMarkdown)


def test_irc_md_concurrent_conversions_are_isolated(irc_module):
    md = irc_module.irc_md()
    pad = "L" * 512

    def worker(idx: int) -> None:
        tag = f"T{idx:05d}"
        out = md.convert(
            f"msg **{tag}** {pad} [ref][1]\n\n[1]: https://example.com/{idx}"
        )
        assert tag in out
        assert f"https://example.com/{idx}" in out

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker, i) for i in range(100)]
        for fut in futures:
            fut.result()


def test_send_private_message_sends_line(irc_module):
    calls = []
    conn = make_connection(irc_module, lambda to, line: calls.append((to, line)))

    conn.send_private_message("alice", "hello")

    assert calls == [("alice", "hello")]


def test_send_private_message_ignores_closed_ssl_socket(irc_module):
    def privmsg(to, line):
        raise ValueError("Write on closed or unwrapped SSL socket.")

    conn = make_connection(irc_module, privmsg)

    conn.send_private_message("alice", "hello")


def test_send_private_message_ignores_server_not_connected(irc_module):
    def privmsg(to, line):
        raise FakeServerNotConnectedError("Not connected.")

    conn = make_connection(irc_module, privmsg)

    conn.send_private_message("alice", "hello")


def test_send_public_message_ignores_closed_ssl_socket(irc_module):
    def privmsg(to, line):
        raise ValueError("Write on closed or unwrapped SSL socket.")

    conn = make_connection(irc_module, privmsg)

    conn.send_public_message("#general", "hello")


def test_send_private_message_rate_limits_concurrent_calls(irc_module):
    calls = []
    conn = irc_module.IRCConnection(
        bot=SimpleNamespace(),
        nickname="errbot",
        server="irc.example.net",
        private_rate=0.05,
        channel_rate=0,
    )
    conn.connection.privmsg = lambda to, line: calls.append((to, line))

    barrier = threading.Barrier(3)

    def worker(idx):
        barrier.wait()
        conn.send_private_message("alice", f"msg {idx}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
    start = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - start

    assert sorted(line for _, line in calls) == ["msg 0", "msg 1", "msg 2"]
    assert elapsed >= 0.08
