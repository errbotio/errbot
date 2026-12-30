from os import path

import pytest

from errbot import arg_botcmd

# This is to test end2end i18n behavior.

extra_plugin_dir = path.join(path.dirname(path.realpath(__file__)), "template_plugin")


def test_templates_1(testbot):
    assert "ok" in testbot.exec_command("!test template1")


def test_templates_2(testbot):
    assert "ok" in testbot.exec_command("!test template2")


def test_templates_3(testbot):
    assert "ok" in testbot.exec_command("!test template3")


def test_templates_4(testbot):
    assert "ok" in testbot.exec_command("!test template4 ok")


def test_templates_5(testbot):
    assert "the following arguments are required: my_var" in testbot.exec_command(
        "!test template4"
    )


def test_template_collision(testbot):
    # Test CollisionA (namespaced)
    testbot.push_message("!test_a")
    response = testbot.pop_message()
    assert "Template from PluginA" in response

    # Test CollisionB (namespaced)
    testbot.push_message("!test_b")
    response = testbot.pop_message()
    assert "Template from PluginB (B)" in response

    # Test manual send_templated (respects namespace)
    testbot.push_message("!test_manual")
    response = testbot.pop_message()
    assert "Template from PluginA" in response


def test_stacked_arg_botcmd_template_on_top(testbot):
    assert "val-ok" in testbot.exec_command("!test template5 ok val")


def test_stacked_arg_botcmd_multiple_templates_raises():
    with pytest.raises(ValueError, match="Only one template may be specified"):

        @arg_botcmd("hostname", type=str, template="search2")
        @arg_botcmd("hostname2", type=str, template="search")
        def ddog_search(self, message, hostname=None, hostname2=None):
            return {"name": hostname, "hostname2": hostname2}
