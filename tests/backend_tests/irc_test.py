from unittest.mock import MagicMock

import pytest

pytest.importorskip("irc")

from errbot.backends.irc import IRCConnection  # noqa: E402


@pytest.mark.parametrize("interval", [5, 500])
def test_reconnect_waits_for_the_configured_interval(interval):
    conn = IRCConnection(
        MagicMock(), "errbot", "localhost", reconnect_on_disconnect=interval
    )
    conn.reactor.scheduler = MagicMock()

    conn._on_disconnect(None, None)

    conn.reactor.scheduler.execute_after.assert_called_once_with(
        interval, conn.recon.check
    )


def test_reconnect_waits_5_seconds_by_default():
    conn = IRCConnection(MagicMock(), "errbot", "localhost")
    conn.reactor.scheduler = MagicMock()

    conn._on_disconnect(None, None)

    conn.reactor.scheduler.execute_after.assert_called_once_with(5, conn.recon.check)


@pytest.mark.parametrize("interval", [0, None, -1])
def test_no_reconnect_when_disabled(interval):
    conn = IRCConnection(
        MagicMock(), "errbot", "localhost", reconnect_on_disconnect=interval
    )
    conn.reactor.scheduler = MagicMock()

    conn._on_disconnect(None, None)

    conn.reactor.scheduler.execute_after.assert_not_called()
