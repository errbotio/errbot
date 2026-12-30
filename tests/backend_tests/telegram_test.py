from unittest.mock import MagicMock

import pytest

from errbot.backends.telegram_messenger import TelegramBackend, TelegramPerson


def _make_backend():
    backend = object.__new__(TelegramBackend)
    backend._telegram_special_message = MagicMock()
    return backend


def test_send_stream_request_str_url():
    backend = _make_backend()
    recipient = TelegramPerson(id=123, username="alice")

    result = backend.send_stream_request(
        recipient, "https://example.com/file.png", stream_type="photo"
    )

    assert result == "https://example.com/file.png"
    backend._telegram_special_message.assert_called_once_with(
        chat_id="123",
        content="https://example.com/file.png",
        msg_type="photo",
    )


def test_send_stream_request_dict_url():
    backend = _make_backend()
    recipient = TelegramPerson(id=123, username="alice")

    result = backend.send_stream_request(
        recipient,
        {"content": "https://example.com/v.mp4", "duration": "10"},
        size=100,
        stream_type="video",
    )

    assert result == "https://example.com/v.mp4"
    backend._telegram_special_message.assert_called_once_with(
        chat_id="123",
        content="https://example.com/v.mp4",
        msg_type="video",
        duration="10",
    )


def test_send_stream_request_invalid_url_raises():
    backend = _make_backend()
    recipient = TelegramPerson(id=123, username="alice")

    with pytest.raises(ValueError, match="Not valid URL"):
        backend.send_stream_request(recipient, "not-a-url", stream_type="photo")
