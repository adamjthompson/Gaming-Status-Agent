import ssl
import urllib.request
from unittest.mock import MagicMock

import gsa_linux as gsa
import gsa_server
import pytest

RULE = {"title": "Celeste", "type": "Window Title", "target": "celeste",
        "match": "Contains"}


@pytest.mark.parametrize(("titles", "found"), [
    (["Celeste"], "Celeste"),
    (["Celeste guide \u2014 Mozilla Firefox"], None),
    (["Celeste guide - Google Chrome", "Celeste"], "Celeste"),
    (None, None),
])
def test_a_web_page_about_a_game_isnt_the_game(monkeypatch, titles, found):
    monkeypatch.setitem(gsa.CONFIG, "CUSTOM_GAMES", [RULE])
    monkeypatch.setattr(gsa, "get_window_titles", lambda: titles)
    assert gsa.find_custom_game({}) == found


def test_the_update_check_can_use_the_systems_certificates(monkeypatch):
    seen = {}

    def urlopen(request, timeout, context):
        seen["context"] = context
        reply = MagicMock()
        reply.__enter__.return_value.read.return_value = (
            b'{"tag": "2026.12.11", "linux": "9.9.9"}')
        return reply

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert gsa.fetch_latest_version() == ("9.9.9", "2026.12.11")
    assert seen["context"] is gsa_server.ssl_context()


@pytest.mark.parametrize("ca_cert", ["", "/etc/my-ca.pem"])
def test_mqtt_over_tls_checks_the_broker(monkeypatch, ca_cert):
    client = MagicMock()
    for key, value in {"MQTT_TLS": True, "MQTT_CA_CERT": ca_cert,
                       "MQTT_BROKER": "mqtt.example.com"}.items():
        monkeypatch.setitem(gsa.CONFIG, key, value)
    assert gsa._configure_and_connect(client)
    if ca_cert:
        client.tls_set.assert_called_once_with(ca_certs=ca_cert)
        client.tls_set_context.assert_not_called()
    else:
        context = client.tls_set_context.call_args.args[0]
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
