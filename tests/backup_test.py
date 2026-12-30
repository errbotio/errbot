import ast
import logging
import os
import types

from errbot.core_plugins.backup import Backup


class _FakeRepoManager(dict):
    def install_repo(self, repo):
        return None

    def get_all_repos_paths(self):
        return []


class _FakePlugin(dict):
    def __init__(self, name, data):
        super().__init__(data)
        self.name = name
        self._store = True
        self.initialized = False
        self.closed = False

    def init_storage(self):
        self.initialized = True

    def close_storage(self):
        self.closed = True


class _FakePluginManager(dict):
    def __init__(self, data, plugins):
        super().__init__(data)
        self.plugins = plugins

    def update_plugin_places(self, paths):
        pass


def test_backup_escapes_keys_and_plugin_names(tmp_path):
    repo_key = 'repo"key\\with\nnewline'
    pm_key = 'plugin_mgr"key\\with\nnewline'
    plugin_name = 'Weird"Plugin\\Name\n'
    data_key = 'data"key\\with\nnewline'
    payload_key = 'x"] = None; __import__("os").system("echo injected") #'

    restored_plugin = _FakePlugin(plugin_name, {})
    source_plugin = _FakePlugin(plugin_name, {data_key: "v1", payload_key: "v2"})

    backup_plugin = Backup.__new__(Backup)
    backup_plugin.bot_config = types.SimpleNamespace(BOT_DATA_DIR=str(tmp_path))
    backup_plugin._bot = types.SimpleNamespace(
        repo_manager=_FakeRepoManager({repo_key: "repo_val"}),
        plugin_manager=_FakePluginManager(
            {pm_key: "pm_val"},
            {plugin_name: source_plugin},
        ),
    )

    result = backup_plugin.backup(None, "")
    backup_path = os.path.join(str(tmp_path), "backup.py")
    assert backup_path in result

    with open(backup_path) as f:
        script = f.read()

    # Must parse as valid Python with no SyntaxError
    ast.parse(script)

    # Execute against fresh fake managers and confirm exact key/value round-trip
    restored_bot = types.SimpleNamespace(
        repo_manager=_FakeRepoManager(),
        plugin_manager=_FakePluginManager({}, {plugin_name: restored_plugin}),
    )
    exec(
        compile(script, backup_path, "exec"),
        {"bot": restored_bot, "log": logging.getLogger("backup_test")},
    )

    assert restored_bot.repo_manager == {repo_key: "repo_val"}
    assert restored_bot.plugin_manager == {pm_key: "pm_val"}
    assert restored_plugin == {data_key: "v1", payload_key: "v2"}
    assert restored_plugin.initialized is True
    assert restored_plugin.closed is True
