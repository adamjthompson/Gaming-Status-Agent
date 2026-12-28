from unittest.mock import MagicMock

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
