import json
import logging
from unittest.mock import MagicMock, patch

import pytest
from requests.exceptions import (
    ConnectionError as RequestsConnectionError,
)
from requests.exceptions import (
    HTTPError,
    RequestException,
    Timeout,
    TooManyRedirects,
)

from errbot.core_plugins import vcheck
from errbot.version import VERSION


def _make_checker():
    checker = vcheck.VersionChecker.__new__(vcheck.VersionChecker)
    checker.log = logging.getLogger("vcheck_test")
    return checker


@pytest.mark.parametrize(
    "exc",
    [
        Timeout("timed out"),
        HTTPError("500 Server Error"),
        RequestsConnectionError("connection refused"),
        TooManyRedirects("too many redirects"),
        RequestException("generic request error"),
        json.JSONDecodeError("bad json", "{", 1),
    ],
)
def test_get_version_falls_back_on_request_and_json_errors(exc):
    checker = _make_checker()
    with patch.object(vcheck.requests, "get", side_effect=exc):
        assert checker._get_version() == VERSION


def test_get_version_returns_remote_version_for_current_python():
    checker = _make_checker()
    major = vcheck.PY_VERSION.partition(".")[0]
    mock_resp = MagicMock()
    mock_resp.json.return_value = {f"python{major}": "9.9.9"}
    with patch.object(vcheck.requests, "get", return_value=mock_resp):
        assert checker._get_version() == "9.9.9"


def test_get_version_falls_back_when_python_key_missing():
    checker = _make_checker()
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"python2": "5.0.0"}
    with patch.object(vcheck.requests, "get", return_value=mock_resp):
        assert checker._get_version() == VERSION
