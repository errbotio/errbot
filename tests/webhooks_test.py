import json
import logging
import os
import socket
import threading
from time import sleep

import pytest
import requests

import errbot.core_plugins

log = logging.getLogger(__name__)

PYTHONOBJECT = ["foo", {"bar": ("baz", None, 1.0, 2)}]
JSONOBJECT = json.dumps(PYTHONOBJECT)
# Webserver port is picked based on the process ID so that when tests
# are run in parallel with pytest-xdist, each process runs the server
# on a different port
WEBSERVER_PORT = 5000 + (os.getpid() % 1000)
WEBSERVER_SSL_PORT = WEBSERVER_PORT + 1000


def webserver_ready(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.connect((host, port))
        s.shutdown(socket.SHUT_RDWR)
        s.close()
        return True
    except Exception:
        return False


extra_plugin_dir = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "webhooks_plugin"
)


def wait_for_server(port: int):
    failure_count = 10
    while not webserver_ready("localhost", port):
        waiting_time = 1.0 / failure_count
        log.info("Webserver not ready yet, sleeping for %f second.", waiting_time)
        sleep(waiting_time)
        failure_count -= 1
        if failure_count == 0:
            raise TimeoutError("Could not start the internal Webserver to test.")


@pytest.fixture
def webhook_testbot(request, testbot):
    testbot.push_message(
        "!plugin config Webserver {'HOST': 'localhost', 'PORT': %s, 'SSL': None}"
        % WEBSERVER_PORT
    )
    log.info(testbot.pop_message())
    wait_for_server(WEBSERVER_PORT)
    return testbot


def test_not_configured_url_returns_404(webhook_testbot):
    assert (
        requests.post(
            "http://localhost:{}/randomness_blah".format(WEBSERVER_PORT),
            "{'toto': 'titui'}",
        ).status_code
        == 404
    )


def test_webserver_plugin_ok(webhook_testbot):
    assert "/echo" in webhook_testbot.exec_command("!webstatus")


def test_trailing_no_slash_ok(webhook_testbot):
    assert requests.post(
        "http://localhost:{}/echo".format(WEBSERVER_PORT), JSONOBJECT
    ).text == repr(json.loads(JSONOBJECT))


def test_trailing_slash_also_ok(webhook_testbot):
    assert requests.post(
        "http://localhost:{}/echo/".format(WEBSERVER_PORT), JSONOBJECT
    ).text == repr(json.loads(JSONOBJECT))


def test_json_is_automatically_decoded(webhook_testbot):
    assert requests.post(
        "http://localhost:{}/webhook1".format(WEBSERVER_PORT), JSONOBJECT
    ).text == repr(json.loads(JSONOBJECT))


def test_json_on_custom_url_is_automatically_decoded(webhook_testbot):
    assert requests.post(
        "http://localhost:{}/custom_webhook".format(WEBSERVER_PORT), JSONOBJECT
    ).text == repr(json.loads(JSONOBJECT))


def test_post_form_on_webhook_without_form_param_is_automatically_decoded(
    webhook_testbot,
):
    assert requests.post(
        "http://localhost:{}/webhook1".format(WEBSERVER_PORT), data=JSONOBJECT
    ).text == repr(json.loads(JSONOBJECT))


def test_post_form_on_webhook_with_custom_url_and_without_form_param_is_automatically_decoded(
    webhook_testbot,
):
    assert requests.post(
        "http://localhost:{}/custom_webhook".format(WEBSERVER_PORT), data=JSONOBJECT
    ).text == repr(json.loads(JSONOBJECT))


def test_webhooks_with_form_parameter_decode_json_automatically(webhook_testbot):
    form = {"form": JSONOBJECT}
    assert requests.post(
        "http://localhost:{}/form".format(WEBSERVER_PORT), data=form
    ).text == repr(json.loads(JSONOBJECT))


def test_webhooks_with_form_parameter_on_custom_url_decode_json_automatically(
    webhook_testbot,
):
    form = {"form": JSONOBJECT}
    assert requests.post(
        "http://localhost:{}/custom_form".format(WEBSERVER_PORT), data=form
    ).text, repr(json.loads(JSONOBJECT))


def test_webhooks_with_raw_request(webhook_testbot):
    form = {"form": JSONOBJECT}
    assert (
        "LocalProxy"
        in requests.post(
            "http://localhost:{}/raw".format(WEBSERVER_PORT), data=form
        ).text
    )


def test_webhooks_with_naked_decorator_raw_request(webhook_testbot):
    form = {"form": JSONOBJECT}
    assert (
        "LocalProxy"
        in requests.post(
            "http://localhost:{}/raw2".format(WEBSERVER_PORT), data=form
        ).text
    )


def test_generate_certificate_creates_usable_cert(webhook_testbot):
    d = webhook_testbot.bot.bot_config.BOT_DATA_DIR
    key_path = os.sep.join((d, "webserver_key.pem"))
    cert_path = os.sep.join((d, "webserver_certificate.pem"))

    assert "Generating" in webhook_testbot.exec_command(
        "!generate_certificate", timeout=1
    )

    # Generating a certificate could be slow on weak hardware, so keep a safe
    # timeout on the first pop_message()
    assert "successfully generated" in webhook_testbot.pop_message(timeout=60)
    assert "is recommended" in webhook_testbot.pop_message(timeout=1)
    assert key_path in webhook_testbot.pop_message(timeout=1)

    webserver_config = {
        "HOST": "localhost",
        "PORT": WEBSERVER_PORT,
        "SSL": {
            "certificate": cert_path,
            "key": key_path,
            "host": "localhost",
            "port": WEBSERVER_SSL_PORT,
            "enabled": True,
        },
    }
    webhook_testbot.push_message(
        "!plugin config Webserver {!r}".format(webserver_config)
    )
    assert "Plugin configuration done." in webhook_testbot.pop_message(timeout=2)

    wait_for_server(WEBSERVER_SSL_PORT)

    requests.packages.urllib3.disable_warnings(
        requests.packages.urllib3.exceptions.InsecureRequestWarning
    )

    assert requests.post(
        "https://localhost:{}/webhook1".format(WEBSERVER_SSL_PORT),
        JSONOBJECT,
        verify=False,
    ).text == repr(json.loads(JSONOBJECT))


def test_custom_headers_and_status_codes(webhook_testbot):
    assert (
        requests.post("http://localhost:{}/webhook6".format(WEBSERVER_PORT)).headers[
            "X-Powered-By"
        ]
        == "Errbot"
    )

    assert (
        requests.post("http://localhost:{}/webhook7".format(WEBSERVER_PORT)).status_code
        == 403
    )


def test_lambda_webhook(webhook_testbot):
    assert (
        requests.post("http://localhost:{}/lambda".format(WEBSERVER_PORT)).status_code
        == 200
    )


def test_route_webhook_after_first_request(webhook_testbot):
    from errbot import BotPlugin, webhook
    from errbot.core_plugins.wsview import route

    assert (
        requests.post(
            f"http://localhost:{WEBSERVER_PORT}/echo",
            JSONOBJECT,
        ).status_code
        == 200
    )
    assert errbot.core_plugins.flask_app._got_first_request is True

    class DynamicPlugin(BotPlugin):
        @webhook("/dynamic/late_webhook")
        def late_webhook(self, payload):
            return "late webhook ok"

        @webhook("/dynamic/late_webhook2")
        def late_webhook2(self, payload):
            return "late webhook2 ok"

    plugin = DynamicPlugin(webhook_testbot.bot)
    route(plugin)
    assert errbot.core_plugins.flask_app._got_first_request is True

    resp = requests.post(f"http://localhost:{WEBSERVER_PORT}/dynamic/late_webhook")
    assert resp.status_code == 200
    assert resp.text == "late webhook ok"

    resp2 = requests.post(f"http://localhost:{WEBSERVER_PORT}/dynamic/late_webhook2")
    assert resp2.status_code == 200
    assert resp2.text == "late webhook2 ok"


def test_route_webhook_concurrent_requests(webhook_testbot):
    from errbot import BotPlugin, webhook
    from errbot.core_plugins.wsview import route

    assert (
        requests.post(
            f"http://localhost:{WEBSERVER_PORT}/echo",
            JSONOBJECT,
        ).status_code
        == 200
    )
    assert errbot.core_plugins.flask_app._got_first_request is True

    stop_event = threading.Event()
    started_event = threading.Event()
    request_errors = []
    route_errors = []
    served_requests = 0
    counter_lock = threading.Lock()

    def traffic_worker():
        nonlocal served_requests
        session = requests.Session()
        while not stop_event.is_set():
            try:
                resp = session.post(
                    f"http://localhost:{WEBSERVER_PORT}/echo",
                    data="ping",
                    timeout=2,
                )
                if resp.status_code != 200:
                    request_errors.append(f"HTTP {resp.status_code}")
                with counter_lock:
                    served_requests += 1
                started_event.set()
            except Exception as exc:
                if not stop_event.is_set():
                    request_errors.append(repr(exc))

    workers = [threading.Thread(target=traffic_worker, daemon=True) for _ in range(4)]
    for worker in workers:
        worker.start()

    try:
        assert started_event.wait(timeout=5)
        for idx in range(50):

            def _make_handler(i):
                @webhook(f"/concurrent/hook_{i}")
                def handler(self, payload):
                    return f"concurrent-{i}"

                handler.__name__ = f"concurrent_handler_{i}"
                return handler

            plugin_cls = type(
                f"ConcurrentPlugin{idx}",
                (BotPlugin,),
                {f"concurrent_handler_{idx}": _make_handler(idx)},
            )
            try:
                route(plugin_cls(webhook_testbot.bot))
            except Exception as exc:
                route_errors.append((idx, repr(exc)))
    finally:
        stop_event.set()
        for worker in workers:
            worker.join(timeout=5)

    assert served_requests > 0
    assert route_errors == []
    assert request_errors == []
    assert errbot.core_plugins.flask_app._got_first_request is True

    resp = requests.post(f"http://localhost:{WEBSERVER_PORT}/concurrent/hook_49")
    assert resp.status_code == 200
    assert resp.text == "concurrent-49"


def test_plugin_manager_activate_and_mixed_reload_after_first_request(
    webhook_testbot, tmp_path
):
    assert (
        requests.post(
            f"http://localhost:{WEBSERVER_PORT}/echo",
            JSONOBJECT,
        ).status_code
        == 200
    )
    assert errbot.core_plugins.flask_app._got_first_request is True

    (tmp_path / "dynamic_lifecycle.plug").write_text(
        "[Core]\nName = DynamicLifecycle\nModule = dynamic_lifecycle\n"
        "[Python]\nVersion = 3\n"
    )
    plugin_py = tmp_path / "dynamic_lifecycle.py"
    plugin_py.write_text(
        "from errbot import BotPlugin, webhook\n"
        "class DynamicLifecycle(BotPlugin):\n"
        "    @webhook('/lifecycle/notify')\n"
        "    def notify(self, payload):\n"
        "        return 'v1_notify'\n"
    )

    pm = webhook_testbot.bot.plugin_manager
    pm.update_plugin_places([str(tmp_path)])
    assert pm.activate_non_started_plugins() == ""
    assert errbot.core_plugins.flask_app._got_first_request is True

    resp_v1 = requests.post(f"http://localhost:{WEBSERVER_PORT}/lifecycle/notify")
    assert resp_v1.status_code == 200
    assert resp_v1.text == "v1_notify"
    assert "/lifecycle/notify" in webhook_testbot.exec_command("!webstatus")

    # Reload plugin with both an updated existing webhook and a newly added webhook
    plugin_py.write_text(
        "from errbot import BotPlugin, webhook\n"
        "class DynamicLifecycle(BotPlugin):\n"
        "    @webhook('/lifecycle/notify')\n"
        "    def notify(self, payload):\n"
        "        return 'v2_notify'\n"
        "    @webhook('/lifecycle/notify2')\n"
        "    def notify2(self, payload):\n"
        "        return 'v2_notify2'\n"
    )
    pm.reload_plugin_by_name("DynamicLifecycle")
    assert errbot.core_plugins.flask_app._got_first_request is True

    resp_v2 = requests.post(f"http://localhost:{WEBSERVER_PORT}/lifecycle/notify")
    assert resp_v2.status_code == 200
    assert resp_v2.text == "v2_notify"

    resp_new = requests.post(f"http://localhost:{WEBSERVER_PORT}/lifecycle/notify2")
    assert resp_new.status_code == 200
    assert resp_new.text == "v2_notify2"


def test_route_webhook_reload_updates_all_methods(webhook_testbot):
    from errbot import BotPlugin, webhook
    from errbot.core_plugins.wsview import route

    class MultiWebhookPlugin(BotPlugin):
        @webhook("/reload/w1")
        def w1(self, payload):
            return "v1_w1"

        @webhook("/reload/w2")
        def w2(self, payload):
            return "v1_w2"

    plugin_v1 = MultiWebhookPlugin(webhook_testbot.bot)
    route(plugin_v1)

    assert requests.post(f"http://localhost:{WEBSERVER_PORT}/reload/w1").text == "v1_w1"
    assert requests.post(f"http://localhost:{WEBSERVER_PORT}/reload/w2").text == "v1_w2"

    class MultiWebhookPluginV2(BotPlugin):
        @webhook("/reload/w1")
        def w1(self, payload):
            return "v2_w1"

        @webhook("/reload/w2")
        def w2(self, payload):
            return "v2_w2"

    plugin_v2 = MultiWebhookPluginV2(webhook_testbot.bot)
    route(plugin_v2)

    assert requests.post(f"http://localhost:{WEBSERVER_PORT}/reload/w1").text == "v2_w1"
    assert requests.post(f"http://localhost:{WEBSERVER_PORT}/reload/w2").text == "v2_w2"


def test_route_same_uri_distinct_methods_and_reload(webhook_testbot):
    from errbot import BotPlugin, webhook
    from errbot.core_plugins.wsview import route

    assert (
        requests.post(
            f"http://localhost:{WEBSERVER_PORT}/echo",
            JSONOBJECT,
        ).status_code
        == 200
    )

    class SameUriPluginV1(BotPlugin):
        @webhook("/items", methods=("GET",))
        def get_items(self, payload):
            return "v1_get"

        @webhook("/items", methods=("POST",))
        def create_item(self, payload):
            return "v1_post"

    route(SameUriPluginV1(webhook_testbot.bot))

    resp_get = requests.get(f"http://localhost:{WEBSERVER_PORT}/items")
    assert resp_get.status_code == 200
    assert resp_get.text == "v1_get"

    resp_post = requests.post(f"http://localhost:{WEBSERVER_PORT}/items")
    assert resp_post.status_code == 200
    assert resp_post.text == "v1_post"

    assert (
        requests.delete(f"http://localhost:{WEBSERVER_PORT}/items").status_code == 405
    )

    class SameUriPluginV2(BotPlugin):
        @webhook("/items", methods=("GET",))
        def get_items(self, payload):
            return "v2_get"

        @webhook("/items", methods=("POST",))
        def create_item(self, payload):
            return "v2_post"

    route(SameUriPluginV2(webhook_testbot.bot))

    resp_get_v2 = requests.get(f"http://localhost:{WEBSERVER_PORT}/items")
    assert resp_get_v2.status_code == 200
    assert resp_get_v2.text == "v2_get"

    resp_post_v2 = requests.post(f"http://localhost:{WEBSERVER_PORT}/items")
    assert resp_post_v2.status_code == 200
    assert resp_post_v2.text == "v2_post"


def test_route_reload_with_expanded_and_changed_methods(webhook_testbot):
    from errbot import BotPlugin, webhook
    from errbot.core_plugins.wsview import route

    class ExpandV1(BotPlugin):
        @webhook("/verbs/expand", methods=("GET",))
        def expand(self, payload):
            return "v1"

        @webhook("/verbs/switch", methods=("GET",))
        def switch(self, payload):
            return "v1_get"

    route(ExpandV1(webhook_testbot.bot))

    assert requests.get(f"http://localhost:{WEBSERVER_PORT}/verbs/expand").text == "v1"
    assert (
        requests.post(f"http://localhost:{WEBSERVER_PORT}/verbs/expand").status_code
        == 405
    )
    assert (
        requests.post(f"http://localhost:{WEBSERVER_PORT}/verbs/switch").status_code
        == 405
    )

    class ExpandV2(BotPlugin):
        @webhook("/verbs/expand", methods=("GET", "POST"))
        def expand(self, payload):
            return "v2"

        @webhook("/verbs/switch", methods=("POST",))
        def switch(self, payload):
            return "v2_post"

    route(ExpandV2(webhook_testbot.bot))

    assert requests.get(f"http://localhost:{WEBSERVER_PORT}/verbs/expand").text == "v2"
    assert requests.post(f"http://localhost:{WEBSERVER_PORT}/verbs/expand").text == "v2"
    assert (
        requests.post(f"http://localhost:{WEBSERVER_PORT}/verbs/switch").text
        == "v2_post"
    )

    class ExpandV3(BotPlugin):
        @webhook("/verbs/expand", methods=("GET", "POST"))
        def expand(self, payload):
            return "v3"

    route(ExpandV3(webhook_testbot.bot))

    assert requests.get(f"http://localhost:{WEBSERVER_PORT}/verbs/expand").text == "v3"
    assert requests.post(f"http://localhost:{WEBSERVER_PORT}/verbs/expand").text == "v3"


@pytest.mark.parametrize("payload", [{}, [], False, 0, ""])
def test_falsy_json_is_automatically_decoded(webhook_testbot, payload):
    assert requests.post(
        f"http://localhost:{WEBSERVER_PORT}/webhook1", json.dumps(payload)
    ).text == repr(payload)
