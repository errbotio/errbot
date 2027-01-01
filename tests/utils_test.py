# coding=utf-8
import logging
import sys
import threading
import time
from datetime import timedelta

import pytest

from errbot.backend_plugin_manager import BackendPluginManager
from errbot.backends.test import ShallowConfig
from errbot.bootstrap import CORE_STORAGE, bot_config_defaults
from errbot.storage import StoreMixin
from errbot.storage.base import StoragePluginBase
from errbot.utils import (
    format_timedelta,
    rate_limited,
    split_string_after,
    version2tuple,
)

log = logging.getLogger(__name__)


@pytest.mark.parametrize(
    "v1,v2",
    [
        ("2.0.0", "2.0.1"),
        ("2.0.0", "2.1.0"),
        ("2.0.0", "3.0.0"),
        ("2.0.0-alpha", "2.0.0-beta"),
        ("2.0.0-beta", "2.0.0-rc1"),
        ("2.0.0-rc1", "2.0.0-rc2"),
        ("2.0.0-rc2", "2.0.0-rc3"),
        ("2.0.0-rc2", "2.0.0"),
        ("2.0.0-beta", "2.0.1"),
    ],
)
def test_version_check(v1, v2):
    assert version2tuple(v1) < version2tuple(v2)


@pytest.mark.parametrize(
    "version",
    [
        "1.2.3.4",
        "1.2",
        "1.2.-beta",
        "1.2.3-toto",
        "1.2.3-rc",
    ],
)
def test_version_check_negative(version):
    with pytest.raises(ValueError):
        version2tuple(version)


def test_formattimedelta():
    td = timedelta(0, 60 * 60 + 13 * 60)
    assert "1 hours and 13 minutes" == format_timedelta(td)


def test_storage():
    key = "test"

    __import__("errbot.config-template")
    config = ShallowConfig()
    config.__dict__.update(sys.modules["errbot.config-template"].__dict__)
    bot_config_defaults(config)

    spm = BackendPluginManager(
        config, "errbot.storage", "Memory", StoragePluginBase, CORE_STORAGE
    )
    storage_plugin = spm.load_plugin()

    persistent_object = StoreMixin()
    persistent_object.open_storage(storage_plugin, "test")
    persistent_object[key] = "à value"
    assert persistent_object[key] == "à value"
    assert key in persistent_object
    del persistent_object[key]
    assert key not in persistent_object
    assert len(persistent_object) == 0


def test_split_string_after_returns_original_string_when_chunksize_equals_string_size():
    str_ = "foobar2000" * 2
    splitter = split_string_after(str_, len(str_))
    split = [chunk for chunk in splitter]
    assert [str_] == split


def test_split_string_after_returns_original_string_when_chunksize_equals_string_size_plus_one():
    str_ = "foobar2000" * 2
    splitter = split_string_after(str_, len(str_) + 1)
    split = [chunk for chunk in splitter]
    assert [str_] == split


def test_split_string_after_returns_two_chunks_when_chunksize_equals_string_size_minus_one():
    str_ = "foobar2000" * 2
    splitter = split_string_after(str_, len(str_) - 1)
    split = [chunk for chunk in splitter]
    assert ["foobar2000foobar200", "0"] == split


def test_split_string_after_returns_two_chunks_when_chunksize_equals_half_length_of_string():
    str_ = "foobar2000" * 2
    splitter = split_string_after(str_, int(len(str_) / 2))
    split = [chunk for chunk in splitter]
    assert ["foobar2000", "foobar2000"] == split


def test_rate_limited_waits_between_sequential_calls():
    calls = []

    @rate_limited(0.05)
    def record(value):
        calls.append((value, time.monotonic()))
        return value

    start = time.monotonic()
    assert record("a") == "a"
    assert record("b") == "b"
    elapsed = time.monotonic() - start

    assert elapsed >= 0.04
    assert [value for value, _ in calls] == ["a", "b"]


def test_rate_limited_advances_window_when_call_raises():
    calls = []

    @rate_limited(0.05)
    def fail():
        calls.append(time.monotonic())
        raise RuntimeError("send failed")

    with pytest.raises(RuntimeError):
        fail()
    with pytest.raises(RuntimeError):
        fail()

    assert len(calls) == 2
    assert calls[1] - calls[0] >= 0.04


def test_rate_limited_serializes_concurrent_calls():
    calls = []
    calls_lock = threading.Lock()

    @rate_limited(0.05)
    def record(value):
        with calls_lock:
            calls.append((value, time.monotonic()))
        return value

    barrier = threading.Barrier(5)
    results = []

    def worker(value):
        barrier.wait()
        results.append(record(value))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    start = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - start

    assert sorted(results) == list(range(5))
    assert len(calls) == 5
    timestamps = sorted(timestamp for _, timestamp in calls)
    # Four intervals of 0.05s must separate the five concurrent callers.
    assert timestamps[-1] - timestamps[0] >= 0.15
    assert elapsed >= 0.15
