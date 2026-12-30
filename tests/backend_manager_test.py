import logging
import sys
from pathlib import Path
from unittest import mock

import pytest

from errbot.backend_plugin_manager import BackendPluginManager
from errbot.bootstrap import CORE_BACKENDS
from errbot.core import ErrBot

logging.basicConfig(level=logging.DEBUG)

backends_to_check = ["Text", "Test", "Null"]


@pytest.mark.parametrize("backend_name", backends_to_check)
def test_builtins(backend_name):
    bpm = BackendPluginManager(
        {}, "errbot.backends", backend_name, ErrBot, CORE_BACKENDS
    )
    assert bpm.plugin_info.name == backend_name


def test_load_plugin_does_not_duplicate_sys_path(tmp_path):
    bpm = object.__new__(BackendPluginManager)
    bpm._config = {}
    bpm._base_module = "errbot.backends"
    bpm._base_class = ErrBot
    bpm.plugin_info = mock.Mock()
    bpm.plugin_info.location = Path(tmp_path) / "my_backend.plug"
    bpm.plugin_info.load_plugin_classes.return_value = [
        ("MyBackend", lambda cfg: "loaded")
    ]

    plugin_dir = str(tmp_path)
    fake_path = [plugin_dir]
    with mock.patch.object(sys, "path", fake_path):
        assert bpm.load_plugin() == "loaded"
        assert sys.path.count(plugin_dir) == 1
