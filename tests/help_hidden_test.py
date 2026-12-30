from types import SimpleNamespace

from errbot.core_plugins.help import Help


def _make_cmd(plugin, doc, hidden=False):
    def cmd():
        pass

    cmd.__doc__ = doc
    cmd.__self__ = plugin
    cmd._err_command_hidden = hidden
    cmd._err_command_prefix_required = True
    return cmd


def _make_help(hide_restricted=False, allow_access=True):
    class SamplePlugin:
        name = "SamplePlugin"
        __errdoc__ = "Sample doc"

    plugin = SamplePlugin()

    class FakeBot:
        prefix = "!"
        all_commands = {
            "visible_cmd": _make_cmd(plugin, "Visible command", hidden=False),
            "secret_cmd": _make_cmd(plugin, "Hidden command", hidden=True),
        }

        def get_plugin_class_from_method(self, command):
            return SamplePlugin

        def get_doc(self, command):
            return command.__doc__ or ""

    helper = Help.__new__(Help)
    helper._bot = FakeBot()
    helper.bot_config = SimpleNamespace(HIDE_RESTRICTED_COMMANDS=hide_restricted)
    helper.may_access_command = lambda m, cmd: allow_access
    return helper


def test_help_plugin_hides_hidden_commands_when_hide_restricted_is_false():
    helper = _make_help(hide_restricted=False)
    output = helper.help(SimpleNamespace(), "SamplePlugin")
    assert "!visible cmd" in output
    assert "!secret cmd" not in output


def test_help_plugin_still_hides_restricted_commands_when_enabled():
    helper = _make_help(hide_restricted=True, allow_access=False)
    output = helper.help(SimpleNamespace(), "SamplePlugin")
    assert "!visible cmd" not in output
    assert "!secret cmd" not in output
