# vim: ts=4:sw=4
import concurrent.futures
import logging

import pytest

from errbot import rendering

log = logging.getLogger(__name__)


def test_ansi():
    mdc = rendering.ansi()
    assert mdc.convert("*woot*") == "\x1b[4mwoot\x1b[24m\x1b[0m"


def test_text():
    mdc = rendering.text()
    assert mdc.convert("*woot*") == "woot"
    assert mdc.convert("# woot") == "WOOT"


def test_mde2md():
    mdc = rendering.md()
    assert mdc.convert("woot") == "woot"
    assert mdc.convert("woot{:stuff} really{:otherstuff}") == "woot really"


def test_escaping():
    mdc = rendering.text()
    original = "#not a title\n*not italic*\n`not code`\ntoto{not annotation}"
    escaped = rendering.md_escape(original)
    assert original == mdc.convert(escaped)


@pytest.mark.parametrize(
    "factory",
    [rendering.text, rendering.imtext, rendering.ansi, rendering.xhtml],
)
def test_markdown_converters_are_thread_safe(factory):
    mdc = factory()
    pad = "L" * 1024

    def worker(idx: int) -> None:
        tag = f"T{idx:05d}"
        out = mdc.convert(f"msg **{tag}** {pad} [ref][1]\n\n[1]: https://example.com/{idx}")
        assert tag in out
        assert f"https://example.com/{idx}" in out

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(worker, i) for i in range(400)]
        for fut in futures:
            fut.result()


@pytest.mark.parametrize(
    "factory",
    [rendering.text, rendering.imtext, rendering.ansi, rendering.xhtml],
)
def test_markdown_converters_reset_state_between_calls(factory):
    mdc = factory()
    first = mdc.convert("[docs][1]\n\n[1]: https://example.com/secret")
    assert "https://example.com/secret" in first

    second = mdc.convert("plain [docs][1] followup")
    assert "https://example.com/secret" not in second


@pytest.mark.parametrize(
    "factory,expected",
    [
        (rendering.text, "Te\n\nst"),
        (rendering.imtext, "Te\n\nst"),
        (rendering.ansi, "Te\n\nst\x1b[0m"),
    ],
)
def test_double_linebreak_preserved(factory, expected):
    mdc = factory()
    assert mdc.convert("Te\n\nst") == expected
    assert mdc.convert("First\n\nSecond\n\nThird").split("\n\n") == [
        "First",
        "Second",
        "Third" if factory is not rendering.ansi else "Third\x1b[0m",
    ]


def test_paragraph_after_heading_has_no_leading_space():
    mdc = rendering.text()
    assert mdc.convert("# Heading\n\nParagraph") == "HEADING\n\nParagraph"
    assert mdc.convert("line1\nline2") == "line1\nline2"
