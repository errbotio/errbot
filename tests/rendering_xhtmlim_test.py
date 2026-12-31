from errbot.rendering.xhtmlim import unescape


def test_unescape_named_entities_strip_single_semicolon():
    assert unescape("&copy;") == "\u00a9"
    assert unescape("&nbsp;") == "\u00a0"
    assert unescape("&eacute;") == "\u00e9"
    assert unescape("&copy;;") == "\u00a9;"
    assert unescape("&copyfoo") == "\u00a9foo"
    assert unescape("&amp;") == "&amp;"
    assert unescape("&unknown;") == "&unknown;"
