from errbot.core_plugins.acls import ciglob, glob


def test_ciglob_matches_case_insensitively():
    assert ciglob("Help:About", ("help:*",)) is True
    assert ciglob("Help:About", "HELP:ABOUT") is True
    assert ciglob("Help:About", ("admin:*",)) is False


def test_ciglob_coerces_non_string_inputs_like_glob():
    assert glob(123, (123,)) is True
    assert ciglob(123, "123") is True
    assert ciglob("123", (123,)) is True
    assert ciglob(123, ("12*",)) is True
    assert ciglob(123, (456,)) is False
