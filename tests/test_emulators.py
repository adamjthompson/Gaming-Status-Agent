"""Naming a game from an emulator's window title or command line. The titles
are written the way each emulator's source code writes them."""

import struct

import gsa_emulators as emu
import gsa_linux
import gsa_tracker
import pytest

EXES = {
    "Azahar": "azahar.exe", "Cemu": "cemu.exe", "Dolphin": "dolphin.exe",
    "DuckStation": "duckstation-qt-x64-releaseltcg.exe", "Flycast": "flycast.exe",
    "melonDS": "melonds.exe", "mGBA": "mgba.exe", "PPSSPP": "ppssppwindows64.exe",
    "shadPS4": "shadps4.exe", "Vita3K": "vita3k.exe", "xemu": "xemu.exe",
    "Xenia": "xenia_canary.exe",
}


@pytest.fixture(autouse=True)
def nothing_remembered(monkeypatch):
    for name in ("_FILE_GAMES", "_CONSOLES", "_LAST"):
        monkeypatch.setattr(emu, name, {})


def on_windows(label, *titles, args=()):
    """The game found with these windows open: "title" or ("title", area)."""
    windows = [{"title": t[0], "pid": 7, "area": t[1]} if isinstance(t, tuple)
               else {"title": t, "pid": 7, "area": 100} for t in titles]
    windows.append({"title": "Some other program - Halo 3", "pid": 8, "area": 9999})
    snapshot = {7: (1, EXES[label], 5.0), 8: (1, "notepad.exe", 5.0)}
    return emu.find_windows_game(label, windows, snapshot, lambda pid: [EXES[label], *args])


def on_linux(label, *cmdline, name=None, exe=""):
    process = {"name": name or cmdline[0].rsplit("/", 1)[-1][:15], "cmdline": list(cmdline),
               "exe": exe}
    return emu.find_linux_game(label, {7: process})


def test_every_emulator_is_covered_here():
    assert set(EXES) == set(emu.EMULATORS)
    for label, exe in EXES.items():
        assert emu.is_windows_emulator(label, exe)


# --- Window titles ---
@pytest.mark.parametrize(("label", "window", "title", "console"), [
    ("Dolphin", "Dolphin 2412 | JIT64 DC | Vulkan | HLE | Super Mario Sunshine (GMSE01)",
     "Super Mario Sunshine", "GameCube"),
    ("Dolphin", "Dolphin 2412-85 | JIT64 SC | Direct3D 12 | LLE | Super Mario Galaxy 2 (SB4E01)",
     "Super Mario Galaxy 2", "Wii"),
    ("Dolphin", "Dolphin 2412 | JIT64 DC | Vulkan | HLE | Dr. Mario Online Rx (WDME)",
     "Dr. Mario Online Rx", "Wii"),
    ("PPSSPP", "PPSSPP v1.17.1 - ULUS10041 : Lumines", "Lumines", "PSP"),
    ("PPSSPP", "PPSSPP Gold v1.17.1 - NPUH10023 : Fate/Extra (instance: 2)", "Fate/Extra", "PSP"),
    ("PPSSPP", "PPSSPP v1.17.1 - Cave Story", "Cave Story", "PSP"),
    ("Cemu", "Cemu 2.4 - FPS: 59.94 [Vulkan] [NVIDIA GPU] [TitleId: 00050000-10176900] "
             "[Online] Splatoon [US v272]", "Splatoon", "Wii U"),
    ("Cemu", "Cemu 2.4 - FPS: 30.00 [OpenGL] [AMD GPU] [TitleId: 00050000-101c9400] "
             "The Legend of Zelda: Breath of the Wild [v208]",
     "The Legend of Zelda: Breath of the Wild", "Wii U"),
    ("Xenia", "xenia-canary (canary_experimental@a1b2c3d4e on Jun  1 2026) | "
              "[4D5307E6 v1.0] Halo 3 <Vulkan>", "Halo 3", "Xbox 360"),
    ("mGBA", "mGBA - Pokemon - Emerald Version (USA, Europe) (59.7 fps) - 0.10.3",
     "Pokemon - Emerald Version", None),
    ("mGBA", "mGBA - Tetris (World) (Rev 1).gb - 0.10.3", "Tetris", "Game Boy"),
    ("mGBA", "mGBA - Metroid Fusion (USA) -  Player 1 of 2 - 0.10.3", "Metroid Fusion", None),
    ("Azahar", "Azahar 2121 | The Legend of Zelda: A Link Between Worlds",
     "The Legend of Zelda: A Link Between Worlds", "Nintendo 3DS"),
    ("Azahar", "Azahar 2121 | Fire Emblem Awakening | Secondary Window",
     "Fire Emblem Awakening", "Nintendo 3DS"),
    ("Flycast", "Flycast - Crazy Taxi (USA)", "Crazy Taxi", "Sega Dreamcast"),
    ("Vita3K", "Persona 4 Golden (PCSE00120) | Vulkan | 60 FPS (16 ms) | 960x544",
     "Persona 4 Golden", "PlayStation Vita"),
    ("shadPS4", "shadPS4 v0.12.0 | CUSA00900 - Bloodborne™ <01.09>", "Bloodborne",
     "PlayStation 4"),
    ("DuckStation", "Castlevania - Symphony of the Night (USA)",
     "Castlevania - Symphony of the Night", "PlayStation"),
])
def test_a_window_title_names_the_game(label, window, title, console):
    assert on_windows(label, window) == title
    assert emu.console_for(label, title) == console


@pytest.mark.parametrize(("label", "window"), [
    ("Dolphin", "Dolphin 2412"),
    ("PPSSPP", "PPSSPP v1.17.1"),
    ("PPSSPP", "PPSSPP Gold v1.17.1"),
    ("Cemu", "Cemu 2.4"),
    ("Xenia", "xenia-canary (canary_experimental@a1b2c3d4e on Jun  1 2026)"),
    ("mGBA", "mGBA - 0.10.3"),
    ("Azahar", "Azahar 2121"),
    ("Flycast", "Flycast"),
    ("Flycast", "Flycast - Dreamcast BIOS"),
    ("Vita3K", "Vita3K v0.2.0 3600-abcdef"),
    ("shadPS4", "shadPS4 Big Picture Mode"),
    ("DuckStation", "DuckStation 0.1-7371-g1234567"),
])
def test_an_idle_window_means_the_game_was_closed(label, window):
    # Started with a game, which was then closed from the emulator's menu.
    game = {"Cemu": ["-g", "C:\\Games\\Splatoon.wua"]}.get(label, ["C:\\Games\\Splatoon.iso"])
    assert on_windows(label, window, args=game) is None


@pytest.mark.parametrize(("label", "window", "args"), [
    ("Dolphin", "Dolphin 2412 | JIT64 DC | Vulkan | HLE", ["-b", "-e", "D:\\Wii\\Okami (USA).wbfs"]),
    ("Dolphin", "Dolphin 2412 | JIT64 DC | Vulkan | HLE | ROWE08", ["-e", "D:\\Wii\\Okami.rvz"]),
    ("Cemu", "Cemu 2.6 - loading...", ["-g", "D:\\WiiU\\Okami.wua"]),
    ("Cemu", "Cemu 2.4 - FPS: 1.00 [Vulkan] [GPU] [TitleId: 00050000-101c9400] Unknown Game",
     ["-f", "-g", "D:\\WiiU\\Okami.wua"]),
    ("melonDS", "[60/60] melonDS 1.0", ["D:\\DS\\Okami.nds"]),
    ("xemu", "xemu | v0.8.92", ["-full-screen", "-dvd_path", "D:\\Xbox\\Okami.xiso.iso"]),
])
def test_the_command_line_fills_in_for_a_title_without_a_name(label, window, args):
    assert on_windows(label, window, args=args) == "Okami"
    assert on_windows(label, window) is None


def test_the_open_game_wins_over_the_one_it_was_started_with():
    window = "Dolphin 2412 | JIT64 DC | Vulkan | HLE | Pikmin (GPIE01)"
    assert on_windows("Dolphin", window, "Dolphin 2412", args=["-e", "D:\\Okami.wbfs"]) == "Pikmin"


def test_flycast_keeps_its_game_while_the_mouse_is_captured():
    assert on_windows("Flycast", "Flycast - Crazy Taxi") == "Crazy Taxi"
    assert on_windows("Flycast", "Flycast - mouse capture") == "Crazy Taxi"
    assert on_windows("Flycast", "Flycast") is None
    assert on_windows("Flycast", "Flycast - mouse capture") is None


@pytest.mark.parametrize("dialog", [
    "Memory Card Editor", "Log Window - Okami", "Okami [SCUS-94163.ini]", "Okami [SCUS-94163]",
    "Select Disc for Okami", "About DuckStation", "DuckStation Settings"])
def test_a_duckstation_dialog_is_not_a_game(dialog):
    assert on_windows("DuckStation", ("DuckStation 0.1-7371", 100), (dialog, 500)) is None


def test_duckstation_with_a_window_for_its_game():
    main = ("DuckStation 0.1-7371", 100)
    assert on_windows("DuckStation", main, ("Okami", 500)) == "Okami"
    # Smaller than the main window, so it may be a dialog this doesn't know.
    assert on_windows("DuckStation", main, ("Okami", 50)) is None
    assert on_windows("DuckStation", main, ("Something", 50), args=["C:\\Okami.chd"]) == "Okami"


# --- Command lines ---
@pytest.mark.parametrize(("label", "cmdline", "title"), [
    ("Dolphin", ["/usr/bin/dolphin-emu", "-b", "-e", "/roms/gc/Pikmin 2 (USA).rvz"], "Pikmin 2"),
    ("Dolphin", ["dolphin-emu", "-C", "a.b.c=1", "--exec=/roms/Pikmin 2.nkit.iso"], "Pikmin 2"),
    ("Dolphin", ["dolphin-emu", "/roms/Pikmin 2/sys/main.dol"], "Pikmin 2"),
    ("DuckStation", ["/tmp/.mount_Duck/usr/bin/duckstation-qt", "-batch", "-fullscreen",
                     "/roms/psx/Tomb Raider II (USA) (Disc 1).chd"], "Tomb Raider II"),
    ("DuckStation", ["duckstation-qt", "-batch", "/roms/psx/Tomb", "Raider", "II.chd"],
     "Tomb Raider II"),
    ("DuckStation", ["duckstation-qt", "-statefile", "/s/x.bin", "/roms/Okami.cue"], "Okami"),
    ("PPSSPP", ["PPSSPPSDL", "--fullscreen", "/roms/psp/Lumines (USA).cso"], "Lumines"),
    ("PPSSPP", ["PPSSPPSDL", "file:///roms/psp/Mega%20Man%20Powered%20Up.iso"],
     "Mega Man Powered Up"),
    ("PPSSPP", ["PPSSPPSDL", "--mount", "/roms/x.iso", "/psp/PSP/GAME/Cave Story/EBOOT.PBP"],
     "Cave Story"),
    ("Cemu", ["/app/bin/Cemu_relwithdebinfo", "-f", "-g", "/roms/wiiu/Splatoon (USA).wua"],
     "Splatoon"),
    ("Cemu", ["Cemu", "-g", "/roms/wiiu/Splatoon/code/Gambit.rpx"], "Splatoon"),
    ("xemu", ["xemu", "-full-screen", "-dvd_path", "/roms/xbox/Halo 2.xiso.iso"], "Halo 2"),
    ("Xenia", ["Z:\\emu\\xenia_canary.exe", "--fullscreen=true", "Z:\\roms\\Halo 3.iso"],
     "Halo 3"),
    ("Xenia", ["xenia_canary", "/roms/xbox360/Halo 3/default.xex"], "Halo 3"),
    ("melonDS", ["melonDS", "-b", "never", "/roms/nds/Mario Kart DS (USA).nds"], "Mario Kart DS"),
    ("mGBA", ["mgba-qt", "-b", "/bios/gba.zip", "/roms/gba/Metroid Fusion (USA).gba"],
     "Metroid Fusion"),
    ("Azahar", ["azahar", "-f", "/roms/3ds/Fire Emblem Awakening.cci"], "Fire Emblem Awakening"),
    ("Flycast", ["flycast", "-config", "a:b=c.zip", "/roms/dc/Crazy Taxi.gdi"], "Crazy Taxi"),
    ("shadPS4", ["shadps4", "-g", "/games/Bloodborne/eboot.bin"], "Bloodborne"),
])
def test_a_command_line_names_the_game(label, cmdline, title):
    assert on_linux(label, *cmdline) == title


@pytest.mark.parametrize(("label", "cmdline"), [
    ("Dolphin", ["dolphin-emu"]),
    ("Dolphin", ["dolphin-emu", "-s", "/saves/GMSE01.s01"]),
    ("Dolphin", ["dolphin-emu", "/roms/readme.txt"]),
    # KDE's file manager, showing a folder of games.
    ("Dolphin", ["/usr/bin/dolphin", "/roms/Pikmin 2.iso"]),
    ("Azahar", ["azahar-room", "/roms/Okami.cci"]),
    ("shadPS4", ["shadPS4QtLauncher", "-g", "/games/Okami/eboot.bin"]),
    # Names that say nothing: an arcade set, a serial number, and an ID.
    ("Flycast", ["flycast", "/roms/naomi/mvsc2.zip"]),
    ("DuckStation", ["duckstation-qt", "/roms/SLUS-00594.bin"]),
    ("shadPS4", ["shadps4", "-g", "CUSA00900"]),
    ("shadPS4", ["shadps4", "-g", "/games/CUSA00900/eboot.bin"]),
    ("Cemu", ["Cemu", "-t", "00050000101c9400"]),
])
def test_what_is_not_a_named_game_is_left_out(label, cmdline):
    assert on_linux(label, *cmdline) is None


def test_a_name_cut_short_by_linux_still_matches():
    assert on_linux("Cemu", "/app/bin/Cemu_relwithdebinfo", "-g", "/roms/Okami.wua",
                    name="Cemu_relwithdeb") == "Okami"


def test_an_appimage_that_runs_as_apprun_still_matches():
    # As mGBA's and DuckStation's do.
    assert on_linux("mGBA", "/tmp/.mount_mGBA/AppRun", "/roms/Okami.gba",
                    exe="/tmp/.mount_mGBA/usr/bin/mgba-qt") == "Okami"
    assert on_linux("mGBA", "/tmp/.mount_x/AppRun", "/roms/Okami.gba",
                    exe="/tmp/.mount_x/usr/bin/other") is None


# --- Names and consoles inside the files ---
def sfo(**values):
    keys = data = index = b""
    for key, value in values.items():
        raw = value.encode() + b"\0"
        index += struct.pack("<HHIII", len(keys), 0x0402, len(raw), len(raw), len(data))
        keys += key.encode() + b"\0"
        data += raw
    start = 20 + len(index)
    return struct.pack("<4sIIII", b"\0PSF", 0x101, start, start + len(keys),
                       len(values)) + index + keys + data


def test_shadps4_reads_the_name_beside_the_game(tmp_path):
    game = tmp_path / "CUSA00900"
    (game / "sce_sys").mkdir(parents=True)
    (game / "sce_sys/param.sfo").write_bytes(sfo(APP_VER="01.09", TITLE="Bloodborne"))
    assert on_linux("shadPS4", "shadps4", "-g", str(game / "eboot.bin")) == "Bloodborne"
    assert on_linux("shadPS4", "shadps4", str(game)) == "Bloodborne"


@pytest.mark.parametrize("data", [b"", b"\0PSF", b"junk" * 20, sfo(TITLE="Okami")[:40],
                                  sfo(TITLE=""), sfo(APP_VER="1")])
def test_a_damaged_param_sfo_names_nothing(data):
    assert emu.parse_param_sfo(data) is None


def test_cemu_reads_the_name_beside_the_game(tmp_path):
    (tmp_path / "WUP-P-AGME/meta").mkdir(parents=True)
    (tmp_path / "WUP-P-AGME/meta/meta.xml").write_text(
        "<menu><longname_en>Splatoon\nLong</longname_en>"
        "<shortname_en>Splatoon</shortname_en></menu>")
    assert on_linux("Cemu", "Cemu", "-g",
                    str(tmp_path / "WUP-P-AGME/code/Gambit.rpx")) == "Splatoon"


@pytest.mark.parametrize("data", [
    b"", b"<menu>", b"<menu/>",
    b'<!DOCTYPE m [<!ENTITY a "b">]><menu><shortname_en>&a;</shortname_en></menu>'])
def test_a_damaged_meta_xml_names_nothing(data):
    assert emu.parse_meta_xml(data) is None


@pytest.mark.parametrize(("name", "header", "console"), [
    ("a.iso", b"\0" * 0x18 + b"\x5d\x1c\x9e\xa3" + b"\0" * 0x40, "Wii"),
    ("a.iso", b"\0" * 0x1C + b"\xc2\x33\x9f\x3d" + b"\0" * 0x40, "GameCube"),
    ("a.rvz", b"RVZ\x01" + b"\0" * 0x44 + b"\0\0\0\x01" + b"\0" * 8, "GameCube"),
    ("a.wia", b"WIA\x01" + b"\0" * 0x44 + b"\0\0\0\x02" + b"\0" * 8, "Wii"),
    ("a.iso", b"\0" * 0x60, None),
    ("a.iso", b"short", None),
    ("a.wbfs", b"", "Wii"),
    ("a.gcz", b"\0" * 0x60, None),
])
def test_dolphins_console_comes_from_the_disc(tmp_path, name, header, console):
    (tmp_path / name).write_bytes(header)
    assert on_linux("Dolphin", "dolphin-emu", "-e", str(tmp_path / name)) == "a"
    assert emu.console_for("Dolphin", "a") == console


# --- In the agents ---
@pytest.mark.parametrize(("agent", "labels"), [
    (gsa_tracker, set(emu.EMULATORS)), (gsa_linux, set(emu.EMULATORS) - {"Vita3K"})],
    ids=["windows", "linux"])
def test_emulators_are_listed_and_start_off(agent, labels):
    assert labels == set(agent.PLATFORM_ORDER) & set(emu.EMULATORS)
    assert set(agent.PLATFORM_ORDER) == set(agent.PLATFORM_ENABLE_KEYS)
    assert agent.PLATFORM_ORDER[-1] == "Custom"
    for label in labels:
        assert agent.DEFAULT_CONFIG[agent.PLATFORM_ENABLE_KEYS[label]] is False


def test_the_windows_agent_reports_an_emulator(monkeypatch):
    for label, key in gsa_tracker.PLATFORM_ENABLE_KEYS.items():
        monkeypatch.setitem(gsa_tracker.CONFIG, key, label == "Dolphin")
    monkeypatch.setattr(gsa_tracker, "ACTIVE_LAUNCHERS", {})
    monkeypatch.setattr(gsa_tracker, "_EMULATOR_CMDLINES", {})
    assert gsa_tracker.poll_work_needed() == (True, True)
    windows = [{"title": "Dolphin 2412 | JIT64 DC | Vulkan | HLE | Pikmin (GPIE01)",
                "pid": 7, "area": 1}]
    snapshot = {7: (1, "dolphin.exe", 5.0)}
    found = gsa_tracker.resolve_named_sources([], None, {"dolphin.exe"}, windows, snapshot)
    assert found == [("Dolphin", "Pikmin")]
    assert gsa_tracker.console_for("Dolphin", "Pikmin") == "GameCube"
    assert gsa_tracker.console_for("Dolphin", "Unknown") == "None"


def test_the_linux_agent_reports_an_emulator(monkeypatch):
    for label, key in gsa_linux.PLATFORM_ENABLE_KEYS.items():
        monkeypatch.setitem(gsa_linux.CONFIG, key, label == "PPSSPP")
    snapshot = {7: {"name": "PPSSPPSDL", "cmdline": ["PPSSPPSDL", "/roms/Lumines.iso"],
                    "exe": "", "ppid": 1, "created": 5.0}}
    assert gsa_linux.resolve_sources(snapshot) == [("PPSSPP", "Lumines")]
    assert gsa_linux.console_for("PPSSPP", "Lumines") == "PSP"


@pytest.mark.parametrize("name", ["AppRun", "AppRun.wrapped"])
def test_the_linux_agent_reads_what_an_apprun_really_is(monkeypatch, name):
    # With Heroic off, no other process's program path is read.
    for label, key in gsa_linux.PLATFORM_ENABLE_KEYS.items():
        monkeypatch.setitem(gsa_linux.CONFIG, key, label == "DuckStation")
    asked = []

    class Process:
        def __init__(self, pid, name, cmdline, exe):
            self.info = {"pid": pid, "ppid": 1, "name": name, "cmdline": cmdline,
                         "create_time": 5.0}
            self._exe = exe

        def exe(self):
            asked.append(self.info["name"])
            return self._exe

    monkeypatch.setattr(gsa_linux.psutil, "process_iter", lambda attrs: [
        Process(6, "bash", ["bash"], "/bin/bash"),
        Process(7, name, ["/tmp/.mount_x/" + name, "/roms/Okami.chd"],
                "/tmp/.mount_x/usr/bin/duckstation-qt")])
    assert gsa_linux.resolve_sources(gsa_linux.snapshot_processes()) == [("DuckStation", "Okami")]
    assert asked == [name]
