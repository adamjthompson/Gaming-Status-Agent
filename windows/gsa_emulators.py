"""Names the game an emulator is running, for emulators that can't be asked.

PCSX2, RPCS3, and RetroArch answer a question over a socket, which the agents
ask themselves. The emulators here have nothing to ask, so a game is named by:

  - the emulator's window title (Windows only), in the exact format its source
    code writes. This follows a game opened from the emulator's own menus, and
    an idle title means no game is running.
  - the game file on the emulator's command line. This covers games started
    from a launcher, a shortcut, or a file, and names the game the emulator
    was started with.

Anything that doesn't match a known format is left unreported, not guessed.

windows/ and linux/ each hold a copy of this file, and they must be identical:
the tests and the release workflow both check. The Steam Deck plugin ships the
Linux copy. Standard library only.
"""

import os
import re
import struct
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlparse

# --- Titles from file names ---
# Extensions taken off a content name. A fixed list keeps names such as
# "Mr.Do" whole.
ROM_EXTENSIONS = {
    "7z", "32x", "a26", "a52", "a78", "bin", "cdi", "chd", "col", "cso", "cue", "fds",
    "gb", "gba", "gbc", "gcm", "gdi", "gen", "gg", "img", "int", "iso", "j64", "lnx",
    "m3u", "md", "n64", "nds", "nes", "ngc", "ngp", "pbp", "pce", "rvz", "sfc", "sg",
    "smc", "smd", "sms", "v64", "vb", "wbfs", "ws", "wsc", "z64", "zip",
}
_ROM_TAG_RE = re.compile(r'\s*(\([^()]*\)|\[[^\[\]]*\])\s*$')
_ROM_ARTICLE_RE = re.compile(r'^(.*\S), (The|A|An)$')
# A second extension some tools add before the real one: "Halo.xiso.iso".
_ROM_INNER_EXT_RE = re.compile(r'\.(?:nkit|xiso)$', re.IGNORECASE)


def tidy_title(name, extensions=ROM_EXTENSIONS):
    """A name without its file extension, or its region, revision, and dump
    tags. Slashes are kept, for games such as "Fate/Extra"."""
    raw = " ".join(str(name or "").split())
    title = raw
    stem, ext = os.path.splitext(title)
    if stem and ext[1:].lower() in extensions:
        title = _ROM_INNER_EXT_RE.sub("", stem)
    if " " not in title and "_" in title:
        title = title.replace("_", " ")
    previous = None
    while previous != title:
        previous = title
        title = _ROM_TAG_RE.sub("", title)
    head, sep, rest = title.partition(" - ")
    article = _ROM_ARTICLE_RE.match(head)
    if article:
        head = f"{article.group(2)} {article.group(1)}"
    title = " ".join((head + sep + rest).split())
    return title or raw


def clean_rom_title(name, extensions=ROM_EXTENSIONS):
    """A game title from a ROM file name: "Legend of Zelda, The - A Link to the
    Past (USA) [!]" -> "The Legend of Zelda - A Link to the Past". Region,
    revision and dump tags go, so cover art matches and regional copies share
    one playtime."""
    raw = str(name or "").strip()
    title = re.split(r'\.(?:zip|7z)#', raw, flags=re.IGNORECASE)[-1]
    title = title.replace("\\", "/").rsplit("/", 1)[-1]
    return tidy_title(title, extensions) or raw


# --- What a window title says ---
# Not one of the emulator's game or main windows.
OTHER = "other"
# The emulator is open with no game running.
IDLE = "idle"
# A game is running, but the title doesn't name it.
UNNAMED = "unnamed"
# The title is showing something else for a moment; the last answer stands.
HOLD = "hold"


class Named:
    """A game named by a window title. console is set where the title says."""

    def __init__(self, title, console=None):
        self.title = title
        self.console = console


# A PlayStation, PSP, or PS Vita ID, which is not a name.
_SERIAL_RE = re.compile(r'^[A-Z]{4}[-_ ]?\d{3}\.?\d{2}$')


def _dolphin_console(game_id):
    """GameCube IDs start with G, D, or P, and Wii disc IDs with R or S.
    WiiWare and Virtual Console IDs are four characters."""
    if len(game_id) == 6:
        if game_id[0] in "GDP":
            return "GameCube"
        if game_id[0] in "RS":
            return "Wii"
    return "Wii" if len(game_id) == 4 else None


def _dolphin_title(title):
    # Dolphin 2412 | JIT64 DC | Vulkan | HLE | Super Mario Sunshine (GMSE01)
    if not title.startswith("Dolphin "):
        return OTHER
    match = re.search(r' \| (?:HLE|LLE)(?: \| (.+))?$', title)
    if not match:
        return IDLE if "|" not in title else UNNAMED
    text = match.group(1) or ""
    named = re.match(r'^(.+) \(([A-Z0-9]{4,6})\)$', text)
    if named:
        return Named(named.group(1), _dolphin_console(named.group(2)))
    # The ID alone when Dolphin doesn't know the name, or nothing at all when
    # its "Show Active Title in Window Title" option is off.
    return UNNAMED


def _ppsspp_title(title):
    # PPSSPP v1.17.1 - ULUS10041 : Lumines
    if title != "PPSSPP" and not title.startswith("PPSSPP "):
        return OTHER
    match = re.match(r'^PPSSPP(?: Gold)? \S+ - (.+)$', title)
    if not match:
        return IDLE
    name = re.sub(r' \(instance: \d+\)$', "", match.group(1))
    name = re.sub(r'^[A-Z]{4}\d{5} : ', "", name).strip()
    return Named(name) if name else UNNAMED


def _cemu_title(title):
    # Cemu 2.4 - FPS: 59.94 [Vulkan] [NVIDIA GPU] [TitleId: 00050000-101c9500]
    # [Online] Splatoon [US v272]
    if title != "Cemu" and not title.startswith("Cemu "):
        return OTHER
    if " - " not in title:
        return IDLE
    # "Cemu 2.6 - loading..." has no TitleId either.
    match = re.search(r'\[TitleId: [^\]]*\](?:\s*\[[^\]]*\])*\s*(.*)$', title)
    name = re.sub(r'\s*\[[^\[\]]*\]$', "", match.group(1)).strip() if match else ""
    return Named(name) if name and name != "Unknown Game" else UNNAMED


def _xenia_title(title):
    # Xenia-canary (canary_experimental@a1b2c3d4e on Jun 1 2026) |
    # [4D5307E6 v1.0] Halo 3 <Vulkan>
    if not title.lower().startswith("xenia"):
        return OTHER
    match = re.search(r' \| \[[0-9A-Fa-f]{8}[^\]]*\](.*)$', title)
    if not match:
        return IDLE
    name = re.sub(r'\s*<[^<>]*>.*$', "", match.group(1)).strip()
    return Named(name) if name else UNNAMED


def _mgba_title(title):
    # mGBA - Pokemon - Emerald Version (USA, Europe) (59.7 fps) - 0.10.3
    if not title.startswith("mGBA - "):
        return OTHER
    name, sep, _version = title[len("mGBA - "):].rpartition(" - ")
    if not sep:
        return IDLE
    name = re.sub(r' \([\d.,]+ fps\)$', "", name)
    name = re.sub(r' -  Player \d+ of \d+$', "", name).strip()
    return Named(name) if name else UNNAMED


def _azahar_title(title):
    # Azahar 2121 | The Legend of Zelda: A Link Between Worlds
    if title != "Azahar" and not title.startswith("Azahar "):
        return OTHER
    parts = title.split(" | ")
    if len(parts) < 2:
        return IDLE
    return Named(parts[1].strip()) if parts[1].strip() else UNNAMED


def _flycast_title(title):
    if title == "Flycast":
        return IDLE
    if not title.startswith("Flycast - "):
        return OTHER
    name = title[len("Flycast - "):].strip()
    if name == "mouse capture":
        return HOLD
    if name == "Dreamcast BIOS":
        return IDLE
    return Named(name) if name else UNNAMED


def _vita3k_title(title):
    # Persona 4 Golden (PCSE00120) | Vulkan | 60 FPS (16 ms) | ...
    match = re.match(r'^(.+) \([A-Z]{4}\d{5}\) \| ', title)
    if match:
        return Named(match.group(1))
    return IDLE if title.startswith("Vita3K") else OTHER


def _shadps4_title(title):
    # shadPS4 v0.12.0 | CUSA00900 - Bloodborne <01.09>
    if not title.lower().startswith("shadps4"):
        return OTHER
    match = re.search(r' \| [A-Z]{4}\d{5} - (.*)$', title)
    if not match:
        return IDLE
    name = re.sub(r'\s*<[^<>]*>.*$', "", match.group(1)).strip()
    return Named(name) if name and name != "Unknown title" else UNNAMED


# DuckStation shows a game's name with nothing around it, so its other windows
# have to be known. Its main window is always "DuckStation <version>".
_DUCKSTATION_WINDOWS = (
    "about duckstation", "automatic updater", "cheat choice editor", "cheat code editor",
    "compatibility report", "controller led settings", "controller port ",
    "copy global settings", "cpu debugger", "download covers", "edit bindings",
    "edit game serial", "iso browser", "load resume state", "log window",
    "memory card editor", "memory editor", "memory scanner", "patch editor",
    "rename memory card", "retroachievements login", "select disc for ", "select shader",
    "texture replacement ", "tty window", "unofficial build warning",
)
_DUCKSTATION_GAME_SETTINGS_RE = re.compile(r'\[(?:[^\[\]]*\.ini|[A-Z]{4}-\d{5}|)\]$')


def _duckstation_windows(windows):
    """What DuckStation's windows say together: [(title, area)] -> an answer.

    A game shows in the main window, or in one of its own when full screen or
    set to render separately. A window of its own counts only if it's at least
    as big as the main one, so an unlisted dialog isn't reported as a game.
    """
    main_area = None
    others = []
    for title, area in windows:
        lowered = title.lower()
        if lowered.startswith("duckstation"):
            main_area = max(main_area or 0, area)
        elif not lowered.startswith(_DUCKSTATION_WINDOWS) \
                and not _DUCKSTATION_GAME_SETTINGS_RE.search(title):
            others.append((area, title))
    if not others:
        return OTHER if main_area is None else IDLE
    area, title = max(others)
    if main_area is not None and area < main_area:
        return UNNAMED
    return Named(title)


def _one_at_a_time(parser):
    """A reader for emulators whose windows can each be judged alone."""
    def read(windows):
        answers = [parser(title) for title, _ in
                   sorted(windows, key=lambda window: window[1], reverse=True)]
        for answer in answers:
            if isinstance(answer, Named):
                return answer
        for state in (HOLD, UNNAMED, IDLE):
            if state in answers:
                return state
        return OTHER
    return read


# --- The emulators ---
class Emulator:
    """How to recognize one emulator and what its command line looks like.

    exes: its Windows programs. names: its Linux ones, matched whole or up to
    a "-", "_", or ".", which covers AppImages and Windows builds under Proton.
    windows: reads its window titles, or None if they never name a game.
    game_options: options followed by the game. value_options: options followed
    by something else, so a BIOS or a save state isn't taken for the game.
    pick: which plain argument is the game: "first", "last", "join" (all of
    them, for a path that arrived in pieces), or "none".
    """

    def __init__(self, exes, names, extensions, windows=None, console=None,
                 game_options=(), value_options=(), pick="first", folders=False):
        self.exes = frozenset(exes)
        self.names = tuple(names)
        self.extensions = frozenset(extensions.split())
        self.windows = windows
        self.console = console
        self.game_options = frozenset(game_options)
        self.value_options = frozenset(value_options)
        self.pick = pick
        self.folders = folders


EMULATORS = {
    "Azahar": Emulator(
        ["azahar.exe"], ["azahar"],
        "3ds 3dsx app axf cci cxi elf z3dsx zcci zcxi",
        _one_at_a_time(_azahar_title), "Nintendo 3DS", pick="last"),
    "Cemu": Emulator(
        ["cemu.exe"], ["cemu"], "wud wux wua wuhb iso rpx elf",
        _one_at_a_time(_cemu_title), "Wii U",
        game_options=["-g", "--game", "-game"],
        value_options=["-t", "--title-id", "-m", "--mlc", "-a", "--account"], pick="none"),
    "Dolphin": Emulator(
        ["dolphin.exe", "dolphinnogui.exe"], ["dolphin-emu"],
        "elf dol gcm bin iso tgc wbfs ciso gcz wia rvz wad m3u",
        _one_at_a_time(_dolphin_title),
        game_options=["-e", "--exec"],
        value_options=["-u", "--user", "-m", "--movie", "-n", "--nand_title", "-C", "--config",
                       "-s", "--save_state", "-v", "--video_backend", "-a",
                       "--audio_emulation"]),
    "DuckStation": Emulator(
        [], ["duckstation"],
        "bin cue img iso chd ecm mds pbp ccd m3u exe psexe psf",
        _duckstation_windows, "PlayStation",
        value_options=["-state", "-statefile", "-exe", "-dataroot"], pick="join"),
    "Flycast": Emulator(
        ["flycast.exe"], ["flycast"], "cdi chd gdi cue elf zip 7z",
        _one_at_a_time(_flycast_title), "Sega Dreamcast",
        value_options=["-config", "--config"]),
    "melonDS": Emulator(
        ["melonds.exe"], ["melonds"], "nds srl dsi ids zip 7z",
        None, "Nintendo DS",
        value_options=["-b", "--boot", "-a", "--archive-file", "-A", "--archive-file-gba"]),
    "mGBA": Emulator(
        ["mgba.exe", "mgba-sdl.exe"], ["mgba"], "gba agb gb gbc sgb zip 7z",
        _one_at_a_time(_mgba_title),
        value_options=["-b", "--bios", "-c", "--cheats", "-C", "--config", "-s", "--frameskip",
                       "-l", "--log-level", "-t", "--savestate", "-p", "--patch", "--scale",
                       "--ecard", "--mb", "--script"]),
    "PPSSPP": Emulator(
        ["ppssppwindows64.exe", "ppssppwindowsarm64.exe", "ppssppwindows.exe"],
        ["ppsspp", "ppssppsdl", "ppssppgold", "ppssppqt"], "iso cso chd pbp elf prx zip",
        _one_at_a_time(_ppsspp_title), "PSP",
        value_options=["-m", "--mount", "-r", "--root", "--state"]),
    "shadPS4": Emulator(
        ["shadps4.exe"], ["shadps4"], "bin zar elf",
        _one_at_a_time(_shadps4_title), "PlayStation 4",
        game_options=["-g", "--game"],
        value_options=["-p", "--patch", "-f", "--fullscreen", "--add-game-folder",
                       "--set-addon-folder", "--override-root", "--wait-for-pid", "--mount",
                       "-e", "--env"],
        folders=True),
    "Vita3K": Emulator(
        ["vita3k.exe"], [], "", _one_at_a_time(_vita3k_title), "PlayStation Vita",
        pick="none"),
    "xemu": Emulator(
        ["xemu.exe", "xemuw.exe"], ["xemu"], "iso xiso", None, "Xbox",
        game_options=["-dvd_path"], pick="none"),
    "Xenia": Emulator(
        ["xenia.exe", "xenia_canary.exe"], ["xenia"], "iso xex zar",
        _one_at_a_time(_xenia_title), "Xbox 360",
        game_options=["--target"]),
}

# Programs that share an emulator's name but never run a game.
_NOT_EMULATORS = ("azahar-room", "azahar_room")

# DuckStation's program is named for how it was built, such as
# duckstation-qt-x64-ReleaseLTCG.exe.
_EXE_PREFIXES = {"DuckStation": "duckstation-qt"}


# --- The game on a command line ---
# File and folder names that are the same for every game; the folder they're
# in has the name.
_GENERIC_NAMES = {"boot", "eboot", "default", "main", "code", "sys", "sysdir", "psp_game"}
# Arcade games are archives with short set names, such as "mvsc2.zip".
_ARCADE_SET_RE = re.compile(r'^[a-z0-9]+$')
_MAX_METADATA_BYTES = 1024 * 1024
_CONSOLE_BY_EXTENSION = {
    "Dolphin": {"gcm": "GameCube", "tgc": "GameCube", "wbfs": "Wii", "wad": "Wii"},
    "mGBA": {"gba": "Game Boy Advance", "agb": "Game Boy Advance", "gb": "Game Boy",
             "sgb": "Game Boy", "gbc": "Game Boy Color"},
}


def _extension(path):
    return os.path.splitext(path)[1][1:].lower()


def game_argument(label, cmdline):
    """The game file an emulator was started with, or None."""
    emulator = EMULATORS[label]
    chosen = []
    plain = []
    args = list(cmdline[1:])
    if emulator.pick == "last":
        plain = [arg for arg in args[-1:] if not arg.startswith("-")]
        args = []
    while args:
        arg = args.pop(0)
        if arg == "--":
            plain.extend(args)
            break
        if not arg.startswith("-") or arg == "-":
            plain.append(arg)
            continue
        option, equals, value = arg.partition("=")
        if option in emulator.game_options:
            if equals:
                chosen.append(value)
            elif args:
                chosen.append(args.pop(0))
        elif option in emulator.value_options and not equals and args:
            args.pop(0)
    if emulator.pick == "join" and len(plain) > 1:
        chosen.append(" ".join(plain))
    if emulator.pick != "none":
        chosen.extend(plain)
    for path in chosen:
        path = path.strip().strip('"')
        if path.lower().startswith("file://"):
            path = unquote(urlparse(path).path)
            if re.match(r'^/[A-Za-z]:', path):
                path = path[1:]
        if _extension(path) in emulator.extensions:
            return path
        if emulator.folders and os.path.isabs(path) and os.path.isdir(path):
            return path
    return None


def _split(path):
    return [part for part in path.replace("\\", "/").split("/") if part]


def _read_small(path):
    with open(path, "rb") as file:
        data = file.read(_MAX_METADATA_BYTES + 1)
    return data if len(data) <= _MAX_METADATA_BYTES else b""


def parse_param_sfo(data):
    """TITLE from a PlayStation param.sfo, or None."""
    try:
        magic, _, keys, values, count = struct.unpack_from("<4sIIII", data)
        if magic != b"\0PSF":
            return None
        for index in range(min(count, 256)):
            key_at, _, length, _, value_at = struct.unpack_from("<HHIII", data, 20 + index * 16)
            start = keys + key_at
            if data[start:data.index(b"\0", start)] == b"TITLE":
                raw = data[values + value_at:values + value_at + length]
                return raw.split(b"\0", 1)[0].decode("utf-8", "replace").strip() or None
    except (struct.error, ValueError):
        pass
    return None


def parse_meta_xml(data):
    """The English name from a Wii U meta.xml, or None."""
    # Real ones declare no entities; refusing them rules out expansion attacks.
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return None
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError, LookupError):
        return None
    for tag in ("shortname_en", "longname_en"):
        name = " ".join((root.findtext(tag) or "").split())
        if name:
            return name
    return None


def _metadata_title(label, path):
    """The name in a game folder's own metadata, or None."""
    try:
        if label == "Cemu" and _extension(path) == "rpx":
            folder = os.path.dirname(os.path.dirname(path))
            return parse_meta_xml(_read_small(os.path.join(folder, "meta", "meta.xml")))
        if label == "shadPS4" and _extension(path) != "zar":
            folder = path if os.path.isdir(path) else os.path.dirname(path)
            return parse_param_sfo(_read_small(os.path.join(folder, "sce_sys", "param.sfo")))
    except OSError:
        pass
    return None


def _dolphin_disc_console(path):
    """GameCube or Wii from a disc image's header, or None."""
    try:
        with open(path, "rb") as file:
            header = file.read(0x4C)
    except OSError:
        return None
    if len(header) < 0x4C:
        return None
    if header[:4] in (b"RVZ\x01", b"WIA\x01"):
        return {1: "GameCube", 2: "Wii"}.get(int.from_bytes(header[0x48:0x4C], "big"))
    if header[0x18:0x1C] == b"\x5d\x1c\x9e\xa3":
        return "Wii"
    if header[0x1C:0x20] == b"\xc2\x33\x9f\x3d":
        return "GameCube"
    return None


def _file_console(label, path):
    fixed = EMULATORS[label].console
    if fixed:
        return fixed
    extension = _extension(path)
    known = _CONSOLE_BY_EXTENSION.get(label, {}).get(extension)
    if not known and label == "Dolphin" and extension in ("iso", "bin", "rvz", "wia"):
        return _dolphin_disc_console(path)
    return known


def _file_title(label, path):
    emulator = EMULATORS[label]
    title = _metadata_title(label, path)
    if title:
        return tidy_title(title, ())
    parts = _split(path)
    if not parts:
        return None
    stem, extension = parts[-1], _extension(path)
    if extension in emulator.extensions:
        stem = os.path.splitext(stem)[0]
    # A Wii U program is named for its code, not its game.
    generic = stem.lower() in _GENERIC_NAMES or extension == "rpx"
    if generic:
        parents = parts[:-1]
        while parents and parents[-1].lower() in _GENERIC_NAMES:
            parents.pop()
        if not parents or parents[-1].endswith(":"):
            return None
        title = tidy_title(parents[-1], ())
    else:
        if label == "Flycast" and extension in ("zip", "7z") and _ARCADE_SET_RE.match(stem):
            return None
        title = clean_rom_title(parts[-1], ROM_EXTENSIONS | emulator.extensions)
    return None if _SERIAL_RE.match(title) else title


# (label, path) -> (title, console), so a game's files are read once.
_FILE_GAMES = {}


def game_from_command_line(label, cmdline):
    """(title, console) for the game an emulator was started with, or None."""
    path = game_argument(label, cmdline)
    if not path:
        return None
    key = (label, path)
    if key not in _FILE_GAMES:
        if len(_FILE_GAMES) >= 50:
            _FILE_GAMES.clear()
        _FILE_GAMES[key] = (_file_title(label, path), _file_console(label, path))
    title, console = _FILE_GAMES[key]
    return (title, console) if title else None


# --- Finding a running emulator ---
def is_windows_emulator(label, exe):
    """True if exe (lowercase) is this emulator's Windows program."""
    prefix = _EXE_PREFIXES.get(label)
    return exe in EMULATORS[label].exes or bool(
        prefix and exe.startswith(prefix) and exe.endswith(".exe"))


def is_linux_emulator(label, name, cmdline, exe=""):
    """True if this process is the emulator. The program's own path is checked
    too: Linux cuts process names off at 15 characters, and some AppImages
    run as "AppRun", a link to the real program."""
    program = _split(cmdline[0])[-1:] if cmdline else []
    for candidate in [name, *program, *_split(exe or "")[-1:]]:
        candidate = str(candidate).lower()
        if candidate.startswith(_NOT_EMULATORS):
            return False
        for known in EMULATORS[label].names:
            if candidate == known or (candidate.startswith(known)
                                      and candidate[len(known)] in "-_."):
                return True
    return False


# (label, title) -> console, for the game being published, so a republish
# sends the same one.
_CONSOLES = {}
# label -> (pid, game), for a window title that's briefly something else.
_LAST = {}


def _found(label, game, max_len):
    title, console = game
    title = title[:max_len]
    if len(_CONSOLES) > 100:
        _CONSOLES.clear()
    _CONSOLES[(label, title)] = console
    return title


def console_for(label, title):
    """The console a found game runs on, or None if it isn't known."""
    return _CONSOLES.get((label, title))


def _read_windows(label, pid, windows, cmdline):
    """(title, console) for one running emulator on Windows, or None."""
    emulator = EMULATORS[label]
    answer = emulator.windows(windows) if emulator.windows else OTHER
    if answer == HOLD:
        last = _LAST.get(label)
        if last and last[0] == pid:
            return last[1]
        answer = UNNAMED
    if answer == IDLE:
        return None
    started = game_from_command_line(label, cmdline())
    if not isinstance(answer, Named):
        return started
    title = tidy_title(re.sub("[®™©]", "", answer.title))
    if _SERIAL_RE.match(title):
        return started
    console = answer.console or emulator.console \
        or _CONSOLE_BY_EXTENSION.get(label, {}).get(_extension(answer.title))
    if not console and started and started[0].lower() == title.lower():
        console = started[1]
    return title, console


def find_windows_game(label, windows, snapshot, cmdline_of, max_len=250):
    """The game an emulator is running on Windows, or None.

    windows: [{"title", "pid", "area"}]. snapshot: pid -> (parent, exe,
    created). cmdline_of(pid) is only called for the emulator's own programs.
    """
    for pid, info in snapshot.items():
        if not is_windows_emulator(label, info[1]):
            continue
        own = [(win["title"], win.get("area", 0)) for win in windows if win["pid"] == pid]
        game = _read_windows(label, pid, own, lambda pid=pid: cmdline_of(pid))
        if game and game[0]:
            _LAST[label] = (pid, game)
            return _found(label, game, max_len)
    _LAST.pop(label, None)
    return None


def find_linux_game(label, snapshot, max_len=250):
    """The game an emulator was started with on Linux, or None.

    snapshot: pid -> {"name", "cmdline", "exe"}.
    """
    for info in snapshot.values():
        if is_linux_emulator(label, info["name"], info["cmdline"], info["exe"]):
            game = game_from_command_line(label, info["cmdline"])
            if game:
                return _found(label, game, max_len)
    return None


# --- Settings ---
# Every emulator starts switched off, like the ones that have to be asked.
ENABLE_KEYS = {label: f"ENABLE_{label.upper()}" for label in EMULATORS}
LINUX_EMULATORS = tuple(label for label, emulator in EMULATORS.items() if emulator.names)
# What "Platforms" says after a name, where there's no window title to follow.
_NOTE = "only the game it was started with"
WINDOWS_NOTES = {label: _NOTE for label, emulator in EMULATORS.items()
                 if emulator.windows is None}
LINUX_NOTES = {label: _NOTE for label in LINUX_EMULATORS}
