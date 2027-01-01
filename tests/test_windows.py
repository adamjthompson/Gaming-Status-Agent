import json
import os
from contextlib import nullcontext
from unittest.mock import MagicMock

import gsa_epic
import gsa_tracker as gsa
import pytest


@pytest.fixture(autouse=True)
def nothing_running(monkeypatch):
    monkeypatch.setattr(gsa, "EPIC_GAMES", {})
    monkeypatch.setattr(gsa, "UBISOFT_GAME", None)
    monkeypatch.setattr(gsa, "ubisoft_reporter", None)
    monkeypatch.setattr(gsa, "_UBISOFT_GONE", [0])
    monkeypatch.setattr(gsa, "STEAM_BY_APPID", {})
    monkeypatch.setattr(gsa, "STEAM_BY_DIR", {})
    monkeypatch.setattr(gsa, "STEAM_MISSES", {})
    for key in gsa.PLATFORM_ENABLE_KEYS.values():
        monkeypatch.setitem(gsa.CONFIG, key, True)


# --- Ubisoft ---
GAME = {"id": "635", "title": "Rayman Legends"}


def test_a_ubisoft_game_ends_when_ubisoft_connect_is_gone(monkeypatch):
    reporter = MagicMock()
    monkeypatch.setattr(gsa, "ubisoft_reporter", reporter)
    gsa.set_ubisoft_game(GAME)
    for _ in range(gsa.UBISOFT_GONE_POLLS - 1):
        gsa.reconcile_ubisoft_game({"explorer.exe"})
        assert gsa.ubisoft_active_title() == "Rayman Legends"
    gsa.reconcile_ubisoft_game({"explorer.exe"})
    assert gsa.ubisoft_active_title() is None
    reporter.mark_dirty.assert_called_once()


@pytest.mark.parametrize("seen", [{"upc.exe"}, set()],
                         ids=["it restarted", "processes couldn't be read"])
def test_a_short_gap_keeps_the_ubisoft_game(seen):
    gsa.set_ubisoft_game(GAME)
    for _ in range(5):
        gsa.reconcile_ubisoft_game({"explorer.exe"})
        gsa.reconcile_ubisoft_game({"explorer.exe"})
        gsa.reconcile_ubisoft_game(seen)
    assert gsa.ubisoft_active_title() == "Rayman Legends"


def test_ubisoft_alone_still_lists_processes(monkeypatch):
    for name, key in gsa.PLATFORM_ENABLE_KEYS.items():
        monkeypatch.setitem(gsa.CONFIG, key, name == "Ubisoft")
    monkeypatch.setattr(gsa, "ACTIVE_LAUNCHERS", {})
    assert gsa.poll_work_needed()[1]


# --- Steam ---
def test_a_steam_game_installed_since_startup_gets_its_name(monkeypatch):
    clock = [1000.0]
    installed = {}
    scan = MagicMock(side_effect=lambda: ({}, dict(installed)))
    monkeypatch.setattr(gsa, "get_steam_mapping", scan)
    monkeypatch.setattr(gsa.time, "monotonic", lambda: clock[0])
    # Steam hasn't written the manifest yet.
    for _ in range(10):
        assert gsa.steam_app_name("504230") == "Steam App 504230"
    assert scan.call_count == 1
    installed["504230"] = "Celeste"
    clock[0] += gsa.STEAM_MISS_RESCAN_SECONDS
    for _ in range(10):
        assert gsa.steam_app_name("504230") == "Celeste"
    assert scan.call_count == 2


def test_a_hand_added_steam_shortcut_isnt_looked_for(monkeypatch):
    scan = MagicMock()
    monkeypatch.setattr(gsa, "get_steam_mapping", scan)
    assert gsa.steam_app_name("3170815498") == "Steam App 3170815498"
    scan.assert_not_called()


# --- Save & Apply ---
@pytest.fixture
def services(monkeypatch):
    for name in ("client", "observer", "custom_tracker"):
        monkeypatch.setattr(gsa, name, None)
    gsa.register_epic_launch("Fortnite", "Fortnite", "fortnite.exe")
    gsa.reconcile_epic_games({"fortnite.exe"}, False)
    gsa.set_ubisoft_game(GAME)


def test_save_and_apply_keeps_the_games_that_are_running(services):
    gsa.stop_services(restarting=True)
    gsa.reconcile_epic_games({"fortnite.exe"}, False)
    assert gsa.epic_active_title() == "Fortnite"
    assert gsa.ubisoft_active_title() == "Rayman Legends"
    # The new log handler still ends the Ubisoft game.
    handler = gsa.GameLogHandler("Ubisoft", "missing.log", {})
    handler.process_line("Game process ended")
    assert gsa.ubisoft_active_title() is None


def test_a_game_that_closed_during_save_and_apply_is_dropped(services):
    gsa.stop_services(restarting=True)
    gsa.reconcile_epic_games({"explorer.exe"}, False)
    assert gsa.epic_active_title() is None


def test_switching_a_platform_off_drops_its_game(services, monkeypatch):
    # The settings window has already changed CONFIG.
    monkeypatch.setitem(gsa.CONFIG, gsa.PLATFORM_ENABLE_KEYS["Epic"], False)
    monkeypatch.setitem(gsa.CONFIG, gsa.PLATFORM_ENABLE_KEYS["Ubisoft"], False)
    gsa.stop_services(restarting=True)
    assert gsa.epic_active_title() is None
    assert gsa.ubisoft_active_title() is None


def test_quitting_drops_every_game(services):
    gsa.stop_services()
    assert gsa.epic_active_title() is None
    assert gsa.ubisoft_active_title() is None


# --- The new Epic launcher ---
def install(game_id, folder, app, namespace="ns", complete=True, **extra):
    return {"installationId": game_id, "complete": complete, "dir": str(folder),
            "platform": "Windows", "namespace": namespace, "itemId": f"item-{app}",
            "artifactId": app, "launchCommand": "", "launchExecutable": "Game.exe",
            "writtenAt": "2026-12-30T12:00:00Z", **({"version": "1.0"} if complete else {}),
            **extra}


@pytest.fixture
def epic(monkeypatch, tmp_path):
    """The new launcher's data folder, with a function that adds to its list."""
    data = tmp_path / "com.epicgames.eglv2"
    data.mkdir()
    installs = data / "installations.jsonl"
    names = {}

    def open_key(_hive, path):
        app = path.rpartition("EpicGames-")[2]
        if app not in names:
            raise OSError
        return nullcontext(app)

    monkeypatch.setattr(gsa, "EPIC_INSTALLS", gsa_epic.EpicInstalls(
        [str(data)], gsa.debug_log, gsa.epic_uninstall_title))
    monkeypatch.setattr(gsa, "EPIC_BY_DIR", {})
    monkeypatch.setattr(gsa, "EPIC_SANDBOX_BY_TITLE", {})
    monkeypatch.setattr(gsa, "winreg", MagicMock(OpenKey=open_key))
    monkeypatch.setattr(gsa, "_reg_value", lambda app, _name: names[app])

    def add(*records):
        with open(installs, "a", encoding="utf-8") as f:
            for record in records:
                f.write((record if isinstance(record, str) else json.dumps(record)) + "\n")
        gsa.refresh_epic_installs()

    add({"version": 1, "writtenAt": "2026-12-30T12:00:00Z", "entries": 0})
    add.data, add.names, add.games = data, names, tmp_path / "Epic Games"
    return add


def epic_game(*path, title=None):
    """What the Epic source reports while the program at this path runs."""
    exe = os.path.join(*map(str, path))
    processes = [(os.path.basename(exe).lower(), exe, os.path.normcase(os.path.abspath(exe)))]
    return dict(gsa.resolve_named_sources(processes, title))["Epic"]


def test_a_new_launcher_game_is_found_by_its_folder(epic):
    epic.names["Fortnite"] = "Fortnite"
    folder = epic.games / "Fortnite"
    epic(install("A", folder, "Fortnite", namespace="fn"))
    # Not the program in the install record: Fortnite's only starts the game.
    game = ("FortniteGame", "Binaries", "Win64", "FortniteClient-Win64-Shipping.exe")
    assert epic_game(folder, *game) == "Fortnite"
    assert gsa.epic_sandbox_id("Epic", "Fortnite") == "fn"
    assert epic_game(epic.games / "Fortnite 2", *game) is None
    # Unreal Editor for Fortnite shares the folder.
    assert epic_game(folder, "UnrealEditorFortnite-Win64-Shipping.exe") is None


def test_new_launcher_names_come_from_the_best_source(epic):
    archive = epic.data / "import-scan" / "v1-items"
    archive.mkdir(parents=True)
    (archive / "A.item").write_text(json.dumps({"DisplayName": "Old Manifest"}))
    cache = epic.data / "cache" / "prod"
    cache.mkdir(parents=True)
    (cache / "catalog-cache.json").write_text(
        json.dumps({"items": {"item-c": {"item": {"title": "Catalog"}}}}))
    epic.names.update(a="Uninstall A", b="Uninstall B")
    epic(*(install(app.upper(), epic.games / app, app) for app in "abcd"))
    assert [epic_game(epic.games / app, "Game.exe") for app in "abcd"] \
        == ["Old Manifest", "Uninstall B", "Catalog", "d"]


def test_a_name_written_after_the_install_is_picked_up(epic, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(gsa_epic.time, "monotonic", lambda: clock[0])
    epic(install("A", epic.games / "GameXyZ12", "app"))
    assert epic_game(epic.games / "GameXyZ12", "Game.exe") == "GameXyZ12"
    epic.names["app"] = "Real Name"
    clock[0] += gsa_epic.UNNAMED_RESCAN_SECONDS
    gsa.refresh_epic_installs()
    assert epic_game(epic.games / "GameXyZ12", "Game.exe") == "Real Name"


def test_the_last_record_of_a_new_launcher_install_counts(epic):
    folder = epic.games / "Game"
    epic.names["app"] = "Game"
    epic(install("A", folder, "app", complete=False, pendingVersion="1.0"))
    assert epic_game(folder, "Prerequisites.exe") is None
    epic(install("A", folder, "app"))
    assert epic_game(folder, "Game.exe") == "Game"
    # An update while it's being played.
    epic(install("A", folder, "app", complete=False, pendingVersion="1.1"))
    assert epic_game(folder, "Game.exe") == "Game"
    epic(install("A", epic.games / "Moved", "app"), '{"installationId": "B", "comp')
    assert epic_game(folder, "Game.exe") is None
    assert epic_game(epic.games / "Moved", "Game.exe") == "Game"
    epic({"installationId": "A", "deleted": True, "writtenAt": "2026-12-30T13:00:00Z"})
    assert gsa.EPIC_BY_DIR == {}


def test_add_ons_and_unreal_engine_are_not_games(epic):
    epic.names.update(game="Game", dlc="Game - DLC", UE_5="Unreal Engine")
    epic(install("A", epic.games / "Game", "game"),
         install("B", epic.games / "Game", "dlc", parentInstallationId="A"),
         install("C", epic.games / "UE_5", "UE_5", namespace="ue"))
    assert list(gsa.EPIC_BY_DIR.values()) == ["Game"]


def test_the_old_epic_launcher_still_works(epic, monkeypatch, tmp_path):
    manifests = tmp_path / "Manifests"
    manifests.mkdir()
    (manifests / "A.item").write_text(json.dumps({
        "AppName": "Sugar", "DisplayName": "Rocket League", "CatalogNamespace": "9773",
        "LaunchExecutable": "Binaries/Win64/RocketLeague.exe"}))
    monkeypatch.setattr(gsa, "EPIC_MANIFEST_DIR", str(manifests))
    monkeypatch.setattr(gsa, "publish_global_state", MagicMock())
    os.remove(epic.data / gsa_epic.INSTALL_LIST)
    gsa.refresh_epic_installs()

    handler = gsa.GameLogHandler("Epic", "missing.log", gsa.get_epic_mapping())
    handler.process_line("FCommunityPortalLaunchAppTask: Launching app with -epicapp=Sugar ")
    gsa.reconcile_epic_games({"rocketleague.exe"}, False)
    title = gsa.epic_active_title()
    assert epic_game(tmp_path, "RocketLeague.exe", title=title) == "Rocket League"
    assert gsa.epic_sandbox_id("Epic", title) == "9773"
    gsa.reconcile_epic_games({"explorer.exe"}, False)
    assert gsa.epic_active_title() is None


# --- Diagnostics ---
def test_a_remote_report_hides_titles_nothing_was_found_for(monkeypatch):
    windows = [
        {"pid": 10, "title": "Rayman Legends", "area": 900},
        {"pid": 20, "title": "Letter to the bank", "area": 800},
        {"pid": 30, "title": "My mail - Google Chrome", "area": 700},
    ]
    snapshot = {10: (1, "rayman.exe", 0), 20: (1, "editor.exe", 0), 30: (1, "chrome.exe", 0)}
    monkeypatch.setattr(gsa, "get_active_window_titles", lambda: windows)
    monkeypatch.setattr(gsa, "snapshot_processes",
                        lambda: (snapshot, [], {i[1] for i in snapshot.values()}))
    monkeypatch.setattr(gsa, "find_launcher_ancestor",
                        lambda pid, _snapshot: "Ubisoft" if pid == 10 else None)
    monkeypatch.setattr(gsa, "resolve_named_sources", lambda *args: [])
    here, remote = gsa.build_diagnostic_report(), gsa.build_diagnostic_report(remote=True)
    assert "Letter to the bank" in here
    assert "Letter to the bank" not in remote
    assert "editor.exe" in remote  # enough to add support for a missed game
    for report in (here, remote):
        assert "Rayman Legends" in report
        assert "My mail" not in report


# --- Programs that are never games ---
@pytest.mark.parametrize("exe", ["librewolf.exe", "thunderbird.exe", "olk.exe", "telegram.exe"])
def test_a_browser_or_mail_window_is_never_a_game(monkeypatch, exe):
    monkeypatch.setattr(gsa, "ACTIVE_LAUNCHERS", {"playnite.desktopapp.exe": "Playnite"})
    snapshot = {1: (0, "playnite.desktopapp.exe", 1), 2: (1, exe, 2), 3: (1, "game.exe", 2)}
    assert gsa.find_launcher_ancestor(3, snapshot) == "Playnite"
    assert gsa.find_launcher_ancestor(2, snapshot) is None


@pytest.fixture
def browsers(monkeypatch):
    """Registers browsers by the command that opens them (None: unreadable)."""
    monkeypatch.setattr(gsa, "NON_GAME_EXES", set(gsa.NON_GAME_EXES))

    def register(*commands, hive=0):
        monkeypatch.setattr(gsa, "_enum_subkeys", lambda h, _path: iter(
            (str(c), c) for c in commands if h == gsa.BROWSER_REG_PATHS[hive][0]))

        def open_key(key, path):
            assert path == r"shell\open\command"
            if key is None:
                raise PermissionError(5, "Access is denied")
            return nullcontext(key)

        monkeypatch.setattr(gsa, "winreg", MagicMock(OpenKey=open_key))
        monkeypatch.setattr(gsa, "_reg_value", lambda key, name: key if name == "" else "")
        before = set(gsa.NON_GAME_EXES)
        gsa.add_registered_browsers()
        return gsa.NON_GAME_EXES - before

    monkeypatch.setattr(gsa, "BROWSER_REG_PATHS", ((1, "machine"), (2, "user")))
    return register


@pytest.mark.parametrize("hive", [0, 1], ids=["for everyone", "for one user"])
def test_installed_browsers_are_never_games(browsers, hive):
    assert browsers(r'"C:\Program Files\Zen Browser\zen.exe"', None, "",
                    r'"C:\Users\Bob\AppData\Local\Arc\Arc.exe" --flag "x.exe"',
                    r"C:\Program Files\Mini\mini.exe", "not a command",
                    hive=hive) == {"zen.exe", "arc.exe", "mini.exe"}


def test_a_name_games_use_isnt_taken_from_a_browser(browsers):
    game = next(iter(gsa.KNOWN_GAME_EXES))
    assert browsers(r'"C:\Program Files\Opera\launcher.exe"', rf'"C:\x\{game}"') == set()


# --- The user name in the diagnostics report ---
BOB = r"C:\Users\Bob"


@pytest.mark.parametrize("text, masked", [
    (r"root: C:\Users\Bob\Games (3)", r"root: %USERPROFILE%\Games (3)"),
    (r"(c:\users\BOB\games\x.exe)", r"(%USERPROFILE%\games\x.exe)"),
    ("C:/Users/Bob/x", "%USERPROFILE%/x"),
    (r"No such file: 'C:\\Users\\Bob\\x'", r"No such file: '%USERPROFILE%\\x'"),
    (r"\\?\C:\Users\Bob\x", r"\\?\%USERPROFILE%\x"),
    (r"in C:\Users\Bob.", "in %USERPROFILE%."),
    (r"'C:\Users\Bob', C:\Users\Bob", "'%USERPROFILE%', %USERPROFILE%"),
    (r"C:\Users\Bobby\x", None),
    (r"C:\Users\Bob.WORK\x", None),
    (r"C:\Users\Bob-2\x", None),
    (r"D:\Users\Bob\x", None),
    ("Bob is playing", None),
])
def test_the_user_folder_is_masked(monkeypatch, text, masked):
    monkeypatch.setattr(gsa, "HOME_DIR", BOB)
    monkeypatch.setattr(gsa.os.path, "realpath", lambda path: path)
    assert gsa.mask_home(text) == (masked or text)


def test_the_report_leaves_out_the_user_name(monkeypatch):
    monkeypatch.setattr(gsa, "HOME_DIR", BOB)
    monkeypatch.setitem(gsa.STEAM_SCAN_INFO, "root", r"c:\users\bob\steam")
    monkeypatch.setattr(gsa, "get_active_window_titles", lambda: [])
    monkeypatch.setattr(gsa, "snapshot_processes", lambda: ({}, [], set()))
    monkeypatch.setattr(gsa, "resolve_named_sources", lambda *args: [])
    report = gsa.build_diagnostic_report()
    assert r"%USERPROFILE%\steam" in report
    assert "bob" not in report.lower()


def test_a_failed_report_leaves_out_the_user_name(monkeypatch):
    sent = {}
    monkeypatch.setattr(gsa, "HOME_DIR", BOB)
    monkeypatch.setattr(gsa, "build_diagnostic_report",
                        MagicMock(side_effect=OSError(rf"can't read {BOB}\x")))
    monkeypatch.setattr(gsa, "_send_diagnostics_reply", lambda _id, **fields: sent.update(fields))
    gsa._build_diagnostics_reply("0" * 8)
    assert sent["report"] == r"Diagnostics failed: can't read %USERPROFILE%\x"
