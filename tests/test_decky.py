"""The Steam Deck plugin's backend, run against the real Linux agent with a
stand-in for the decky module, which only exists inside Decky Loader."""

import ast
import asyncio
import importlib.util
import json
import re
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import gsa_linux as gsa
import gsa_server
import pytest

from conftest import ROOT

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="runs only on SteamOS")

DECKY = ROOT / "decky"
PLUGIN_VERSION = json.loads((DECKY / "package.json").read_text(encoding="utf-8"))["version"]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    """main.py with its folders set up and a first-run config, not started."""
    # The plugin changes the agent's settings in place; put them back after.
    for name, value in list(vars(gsa).items()):
        if name.isupper():
            monkeypatch.setattr(gsa, name, value.copy() if isinstance(value, (dict, list)) else value)
    # On a Deck, starting or restarting the services loads the saved config.
    monkeypatch.setattr(gsa, "restart_services",
                        lambda: setattr(gsa, "CONFIG", gsa.load_config()))
    monkeypatch.setattr(gsa, "update_checker", None)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setitem(sys.modules, "decky", SimpleNamespace(
        DECKY_PLUGIN_SETTINGS_DIR=str(tmp_path), DECKY_PLUGIN_LOG_DIR=str(tmp_path),
        DECKY_PLUGIN_VERSION=PLUGIN_VERSION, logger=MagicMock(), emit=MagicMock()))
    module = load("decky_main", DECKY / "main.py")
    (tmp_path / "gsa_update.json").write_text('{"latest": "0.5.0", "tag": "0.5.0"}')
    module._configure_paths()
    module._prepare_config()
    gsa.restart_services()
    return module


def save(module, patch):
    return asyncio.run(module.Plugin().save_config(patch))


@pytest.mark.parametrize(("alias", "agent_module"), [("gsa", gsa), ("gsa_server", gsa_server)])
def test_everything_used_from_the_agent_exists(alias, agent_module):
    # Setting a name the agent doesn't have would do nothing, silently.
    tree = ast.parse((DECKY / "main.py").read_text(encoding="utf-8"))
    used = {node.attr for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id == alias}
    assert used
    assert not {name for name in used if not hasattr(agent_module, name)}


def test_update_check_reads_the_plugins_version_from_the_agents_releases(plugin, monkeypatch):
    releases = "https://github.com/adamjthompson/Gaming-Status-Agent/releases"
    assert gsa.UPDATE_MANIFEST_URL == f"{releases}/latest/download/versions.json"
    assert gsa.current_version() == PLUGIN_VERSION
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(
        {"tag": "2027.1.1", "windows": "9.9.9", "linux": "8.8.8", "decky": "7.7.7"}).encode()
    monkeypatch.setattr(gsa.urllib.request, "urlopen", MagicMock(return_value=response))
    latest, tag = gsa.fetch_latest_version()
    assert (latest, tag) == ("7.7.7", "2027.1.1")
    assert gsa._set_update_info(latest, tag)
    assert gsa.release_url() == f"{releases}/tag/2027.1.1"


def test_update_state_from_the_old_repo_is_not_reused(plugin, tmp_path):
    assert not (tmp_path / "gsa_update.json").exists()
    assert gsa.load_update_state() == {}
    assert gsa.release_url() == gsa.RELEASES_URL


def test_first_run_defaults(plugin, tmp_path):
    config = json.loads((tmp_path / "gsa_config.json").read_text(encoding="utf-8"))
    assert config["HA_DEVICE_NAME"] == "Steam Deck"
    assert config["ENABLE_NONSTEAM"] is True
    assert config["CHECK_FOR_UPDATES"] is True


def test_update_check_stays_off_once_turned_off(plugin, tmp_path):
    assert save(plugin, {"CHECK_FOR_UPDATES": False})["ok"]
    plugin._prepare_config()
    config = json.loads((tmp_path / "gsa_config.json").read_text(encoding="utf-8"))
    assert config["CHECK_FOR_UPDATES"] is False


def test_password_is_not_kept_for_another_broker(plugin):
    assert save(plugin, {"MQTT_BROKER": "192.168.1.10", "MQTT_PASS": "secret"})["ok"]
    # Blank keeps the saved one, for the same broker only.
    assert not save(plugin, {"MQTT_PASS": "", "MQTT_PORT": 8883})["password_cleared"]
    assert gsa.CONFIG["MQTT_PASS"] == "secret"
    assert save(plugin, {"MQTT_BROKER": "192.168.1.99"})["password_cleared"]
    assert not gsa.CONFIG["MQTT_PASS"]


def test_password_and_key_never_reach_the_panel(plugin):
    save(plugin, {"MQTT_BROKER": "192.168.1.10", "MQTT_PASS": "secret"})
    gsa.CONFIG.update(SERVER_URL="https://gaming.example.com", SERVER_TOKEN="the-key")
    config = asyncio.run(plugin.Plugin().get_config())
    assert config["MQTT_PASS_SET"] and config["SERVER_PAIRED"]
    assert "secret" not in str(config) and "the-key" not in str(config)


def test_settings_the_panel_may_not_change(plugin):
    assert save(plugin, {"SERVER_TOKEN": "x", "CUSTOM_GAMES": "x"})["ok"]
    assert gsa.CONFIG.get("SERVER_TOKEN") != "x"
    assert gsa.CONFIG.get("CUSTOM_GAMES") != "x"


def test_server_needs_a_pairing_and_its_device_name(plugin):
    assert "Pair with an invite" in save(plugin, {"CONNECTION": "server"})["error"]
    gsa.CONFIG.update(SERVER_URL="https://gaming.example.com", SERVER_TOKEN="the-key",
                      SERVER_PROFILE="steam_deck")
    assert save(plugin, {"CONNECTION": "server"})["ok"]
    assert "can't change" in save(plugin, {"HA_DEVICE_NAME": "Other Deck"})["error"]


def test_the_panel_says_why_the_broker_refused(plugin, monkeypatch):
    monkeypatch.setattr(gsa, "client", None)
    assert asyncio.run(plugin.Plugin().get_state())["mqtt_error"] == ""
    gsa._note_refusal(5)
    assert (asyncio.run(plugin.Plugin().get_state())["mqtt_error"]
            == "Not connected (the broker refused the login: not authorized)")
    # The panel has no Connection Settings window.
    assert "under Connection" in gsa.LOGIN_REFUSED_NOTICE


def test_shortcut_title(plugin):
    running = plugin.Plugin()
    asyncio.run(running.set_running_shortcut(123, " Celeste "))
    assert running._shortcut_title() == "Celeste"
    gsa.CONFIG["ENABLE_NONSTEAM"] = False
    assert running._shortcut_title() is None
    gsa.CONFIG["ENABLE_NONSTEAM"] = True
    asyncio.run(running.set_running_shortcut(0, None))
    assert running._shortcut_title() is None


def test_what_decky_identifies_the_plugin_by():
    # Decky finds the installed copy by this name, and names the settings
    # folder after the zip's folder. Changing either loses people's settings.
    assert json.loads((DECKY / "plugin.json").read_text(encoding="utf-8"))["name"] == "Gaming Status"
    assert re.search(r'^pkg="\$stage/gaming-status"$',
                     (DECKY / "package.sh").read_text(encoding="utf-8"), re.M)


@pytest.mark.parametrize(("version", "previous", "changed", "ok"), [
    ("0.5.0", None, ["linux/gsa_linux.py"], True),
    ("0.5.0", "0.5.0", [], True),
    ("0.5.0", "0.5.0", ["linux/gsa_linux.py"], False),
    ("0.5.1", "0.5.0", ["linux/gsa_linux.py"], True),
    ("0.10.0", "0.9.0", ["decky/main.py"], True),
    ("0.4.9", "0.5.0", [], False),
    ("0.5.1-beta", "0.5.0", [], False),
])
def test_version_guard(version, previous, changed, ok):
    check = load("check_decky_version", ROOT / "scripts" / "check_decky_version.py")
    assert (check.problem(version, previous, changed) == "") is ok
