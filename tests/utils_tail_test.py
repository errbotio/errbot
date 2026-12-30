import io

import pytest

from errbot.core_plugins.utils import tail


@pytest.mark.parametrize(
    "window,expected",
    [
        (0, ""),
        (-1, ""),
        (-5, ""),
        (1, "line4\n"),
        (2, "line3\nline4\n"),
        (10, "line1\nline2\nline3\nline4\n"),
    ],
)
def test_tail_window(window, expected):
    buf = io.StringIO("line1\nline2\nline3\nline4\n")
    assert tail(buf, window) == expected
