import sys
from io import StringIO
from pathlib import Path

import pytest

from errbot.plugin_info import PluginInfo

plugfile_base = Path(__file__).absolute().parent / "config_plugin"
plugfile_path = plugfile_base / "config.plug"


def test_load_from_plugfile_path():
    pi = PluginInfo.load(plugfile_path)
    assert pi.name == "Config"
    assert pi.module == "config"
    assert pi.doc is None
    assert pi.python_version == (3, 0, 0)
    assert pi.errbot_minversion is None
    assert pi.errbot_maxversion is None


@pytest.mark.parametrize(
    "test_input,expected",
    [
        ("2", (2, 0, 0)),
        ("2+", (3, 0, 0)),
        ("3", (3, 0, 0)),
        ("1.2.3", (1, 2, 3)),
        ("1.2.3-beta", (1, 2, 3)),
    ],
)
def test_python_version_parse(test_input, expected):
    f = StringIO(
        """
    [Core]
    Name = Config
    Module = config

    [Python]
    Version = %s
    """
        % test_input
    )

    assert PluginInfo.load_file(f, None).python_version == expected


def test_doc():
    f = StringIO(
        """
    [Core]
    Name = Config
    Module = config

    [Documentation]
    Description = something
    """
    )

    assert PluginInfo.load_file(f, None).doc == "something"


def test_errbot_version():
    f = StringIO(
        """
    [Core]
    Name = Config
    Module = config
    [Errbot]
    Min = 1.2.3
    Max = 4.5.6-beta
    """
    )
    info = PluginInfo.load_file(f, None)
    assert info.errbot_minversion == (1, 2, 3, sys.maxsize)
    assert info.errbot_maxversion == (4, 5, 6, 0)


def test_load_plugin_classes_with_future_annotations_and_dataclass(tmp_path):
    plug_file = tmp_path / "dc_plugin.plug"
    plug_file.write_text(
        """
[Core]
Name = DataclassPlugin
Module = dc_plugin
""",
        encoding="utf-8",
    )
    (tmp_path / "dc_plugin.py").write_text(
        """
from __future__ import annotations

from dataclasses import dataclass


class Base:
    pass


@dataclass
class Item:
    name: str


class SamplePlugin(Base):
    pass
""",
        encoding="utf-8",
    )
    info = PluginInfo.load(plug_file)
    base_pkg = "errbot_test_dc_pkg"
    module_name = f"{base_pkg}.{info.module}"
    try:
        classes = info.load_plugin_classes(base_pkg, object)
        names = [name for name, _ in classes]
        assert "Item" in names
        assert "SamplePlugin" in names
        assert module_name in sys.modules
    finally:
        sys.modules.pop(module_name, None)


def test_load_plugin_classes_cleans_sys_modules_on_error(tmp_path):
    plug_file = tmp_path / "bad_plugin.plug"
    plug_file.write_text(
        """
[Core]
Name = BadPlugin
Module = bad_plugin
""",
        encoding="utf-8",
    )
    (tmp_path / "bad_plugin.py").write_text(
        "raise RuntimeError('boom')\n",
        encoding="utf-8",
    )
    info = PluginInfo.load(plug_file)
    base_pkg = "errbot_test_bad_pkg"
    module_name = f"{base_pkg}.{info.module}"
    with pytest.raises(RuntimeError, match="boom"):
        info.load_plugin_classes(base_pkg, object)
    assert module_name not in sys.modules
