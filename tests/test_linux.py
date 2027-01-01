import json
import os
import ssl
import sys
import urllib.request
from unittest.mock import MagicMock

import gsa_epic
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


# --- Epic Games Launcher ---
linux_paths = pytest.mark.skipif(sys.platform == "win32", reason="uses Linux paths")


@pytest.fixture
def epic(monkeypatch, tmp_path):
    """Adds games to the launcher's list, in its own folder or its Flatpak's."""
    roots = [tmp_path / "share" / "com.epicgames.eglv2", tmp_path / "flatpak"]
    monkeypatch.setattr(gsa, "EPIC_INSTALLS",
                        gsa_epic.EpicInstalls(map(str, roots), gsa.debug_log))
    monkeypatch.setattr(gsa, "EPIC_GAMES", [])
    monkeypatch.setattr(gsa, "EPIC_SANDBOX_BY_TITLE", {})
    monkeypatch.setattr(gsa, "HEROIC_ROOTS", [str(tmp_path / "heroic")])
    monkeypatch.setattr(gsa, "HEROIC_GAMES", [])
    monkeypatch.setattr(gsa, "HEROIC_BY_APP", {})
    monkeypatch.setattr(gsa, "_HEROIC_SIGNATURE", [None])
    for key in gsa.PLATFORM_ENABLE_KEYS.values():
        monkeypatch.setitem(gsa.CONFIG, key, key == "ENABLE_EPIC")

    def add(folder, title, namespace="ns", root=0):
        library = roots[root] / "cache" / "prod" / "account" / "me" / "library-cache.json"
        library.parent.mkdir(parents=True, exist_ok=True)
        library.write_text(json.dumps(
            {"items": [{"title": title, "appId": {"itemId": title}}] if title else []}))
        with open(roots[root] / gsa_epic.INSTALL_LIST, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "installationId": f"id-{folder}", "complete": True, "dir": str(folder),
                "platform": "Windows", "namespace": namespace, "itemId": title,
                "artifactId": "app", "version": "1.0"}) + "\n")

    add.roots = roots
    return add


def epic_running(*cmdline, name="game.exe", exe="/proton/files/bin/wine64"):
    snapshot = {10: {"name": name, "exe": exe, "cmdline": list(map(str, cmdline)),
                     "created": 1.0}}
    return dict(gsa.resolve_sources(snapshot))["Epic"]


@linux_paths
@pytest.mark.parametrize("root", [0, 1], ids=["AppImage or package", "Flatpak"])
def test_an_epic_launcher_game_is_found_under_proton(epic, root):
    # A Flatpak's folder may not exist outside it.
    epic("/home/deck/Games/Fortnite", "Fortnite", namespace="fn", root=root)
    exe = "FortniteGame/Binaries/Win64/FortniteClient-Win64-Shipping.exe"
    assert epic_running(f"/home/deck/Games/Fortnite/{exe}", "-eglv2") == "Fortnite"
    wine = "Z:\\home\\deck\\Games\\Fortnite\\" + exe.replace("/", "\\")
    assert epic_running(wine) == "Fortnite"
    assert epic_running(f"/home/deck/Games/Fortnite 2/{exe}") is None
    assert gsa._payload("Fortnite", "Epic", "", "", "me")["Epic Sandbox ID"] == "fn"
    assert gsa._payload("Fortnite", "Steam", "", "", "me")["Epic Sandbox ID"] == "None"
    # The launcher's own processes aren't the game.
    assert epic_running("proton", "waitforexitandrun", f"/home/deck/Games/Fortnite/{exe}",
                        name="python3") is None


@linux_paths
def test_a_native_epic_game_behind_a_symlink_is_found(epic, tmp_path):
    real = tmp_path / "var-home" / "Game"
    real.mkdir(parents=True)
    os.symlink(tmp_path / "var-home", tmp_path / "home")
    epic(tmp_path / "home" / "Game", "Game")
    assert epic_running("./game", exe=os.path.realpath(real / "game")) == "Game"
    assert epic_running(tmp_path / "home" / "Game" / "game", exe="") == "Game"


@linux_paths
def test_an_epic_name_is_kept_when_the_launcher_forgets_it(epic):
    epic("/games/GameXyZ12", "Real Name")
    assert epic_running("/games/GameXyZ12/a.exe") == "Real Name"
    epic("/games/Other", "")
    assert epic_running("/games/GameXyZ12/a.exe") == "Real Name"
    assert epic_running("/games/Other/a.exe") == "Other"


@linux_paths
def test_heroic_epic_games_still_work(epic, tmp_path):
    folder = tmp_path / "Heroic" / "Celeste"
    folder.mkdir(parents=True)
    listed = tmp_path / "heroic" / "legendaryConfig" / "legendary"
    listed.mkdir(parents=True)
    (listed / "installed.json").write_text(json.dumps(
        {"Salt": {"app_name": "Salt", "install_path": str(folder), "title": "Celeste"}}))
    epic("/games/Other", "Other")
    path = os.path.join(os.path.realpath(folder), "Celeste.exe")
    assert epic_running(path) == "Celeste"
    assert epic_running("/games/Other/a.exe") == "Other"


# --- The user name in the diagnostics report ---
@pytest.mark.parametrize("text, masked", [
    ("root: /home/bob/.steam (3)", "root: ~/.steam (3)"),
    ("'/home/bob', /home/bob", "'~', ~"),
    ("in /var/home/bob/x", "in ~/x"),
    ("file:///home/bob/x", "file:~/x"),
    (r"Z:\home\bob\x.exe", r"Z:~\x.exe"),
    ("in /home/bob.", "in ~."),
    ("/home/bobby/x", None),
    ("/home/bob.old/x", None),
    ("/home/bob-2/x", None),
    ("/mnt/home/bob/x", None),
    ("/home/Bob/x", None),
    ("bob is playing", None),
])
def test_the_home_folder_is_masked(monkeypatch, text, masked):
    monkeypatch.setattr(gsa, "HOME", "/home/bob")
    monkeypatch.setattr(gsa.os.path, "realpath", lambda path: "/var" + path)
    assert gsa.mask_home(text) == (masked or text)


@pytest.mark.parametrize("home", ["/", ""])
def test_no_home_folder_masks_nothing(monkeypatch, home):
    monkeypatch.setattr(gsa, "HOME", home)
    monkeypatch.setattr(gsa.os.path, "realpath", lambda path: path)
    assert gsa.mask_home("/usr/bin/steam a/b") == "/usr/bin/steam a/b"


def test_the_report_leaves_out_the_user_name(monkeypatch):
    monkeypatch.setattr(gsa, "HOME", "/home/bob")
    monkeypatch.setattr(gsa, "CONFIG_FILE", "/home/bob/.config/gsa_config.json")
    monkeypatch.setattr(gsa, "snapshot_processes", lambda: {})
    monkeypatch.setitem(gsa.STEAM_SCAN_INFO, "libraries", ["/home/bob/SteamLibrary"])
    report = gsa.build_diagnostic_report()
    assert "library: ~/SteamLibrary" in report
    assert "bob" not in report


# --- Processes ---
def test_only_what_is_used_is_read_about_each_process(monkeypatch):
    asked = []

    def process_iter(attrs):
        asked.extend(attrs)
        return [MagicMock(info={"pid": 5, "name": "Steam", "cmdline": ["steam"],
                                "create_time": 1.0})]

    monkeypatch.setattr(gsa.psutil, "process_iter", process_iter)
    monkeypatch.setattr(gsa, "platform_enabled", lambda name: name == "Steam")
    assert gsa.snapshot_processes() == {
        5: {"name": "steam", "exe": "", "cmdline": ["steam"], "created": 1.0}}
    # psutil looks each process up a second time for this one.
    assert "ppid" not in asked
