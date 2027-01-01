"""Gaming Status Agent for Linux.

Reports what you're playing to Home Assistant over MQTT, or from anywhere
through a Gaming Status Server (gsa_server.py), using the same topics,
discovery config and payload as the Windows agent (gsa_tracker.py), so Home
Assistant and the Gaming Status integration treat both the same way.

Detects:
  - Steam games, native and Proton (Steam's reaper names the AppId)
  - Epic games, from the Epic Games Launcher for Linux (gsa_epic.py)
  - Heroic games, reported as Epic, GOG or Amazon Games
  - Lutris games (the game name Lutris hands to the launched process)
  - PCSX2 and RPCS3 games, asked over each emulator's PINE socket
  - RetroArch games, asked over its network commands
  - Games in Dolphin, DuckStation, PPSSPP, and other emulators, from the file
    the emulator was started with (gsa_emulators.py)
  - Custom rules, by process name or (X11 only) window title

    python3 gsa_linux.py              tray icon and settings windows
    python3 gsa_linux.py --headless   no UI, for a systemd user service
    python3 gsa_linux.py --diagnose   print one detection pass and exit
    python3 gsa_linux.py --pair LINK  pair with a Gaming Status Server invite and exit
"""
import os
import sys
import json
import re
import glob
import signal
import socket
import struct
import shutil
import logging
import argparse
import threading
import subprocess
import time
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from datetime import datetime

import paho.mqtt.client as mqtt
import psutil

import gsa_emulators
import gsa_epic
import gsa_server
from gsa_emulators import clean_rom_title

GSA_VERSION = "1.6.2"

# --- GLOBALS & PATHS ---
client = None
poller = None
CONFIG = {}
PROFILE_SANITIZED = "user"
ROOT = None
HEADLESS = False

STATE_LOCK = threading.RLock()
GLOBAL_STATE = {
    "status": "idle",
    "game": "Offline",
    "launcher": "None",
    "start_time": "None"
}
OPEN_WINDOWS = {}

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"),
                          "gaming-status-agent")
CONFIG_FILE = os.path.join(CONFIG_DIR, "gsa_config.json")
DEBUG_LOG_FILE = os.path.join(CONFIG_DIR, "gsa_debug.log")
AUTOSTART_FILE = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"),
                              "autostart", "gaming-status-agent.desktop")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# When the update check last ran and which version was last announced, so a
# restart neither checks again early nor repeats the notification.
UPDATE_STATE_FILE = os.path.join(CONFIG_DIR, "gsa_update.json")

MAX_TITLE_LEN = 255
SETTLE_TICKS = 2
KEYRING_SERVICE = "gaming-status-agent"
KEYRING_MARKER = "keyring:"
# In-memory CONFIG flag: the password is in the keyring but could not be read.
KEYRING_PENDING = "_MQTT_PASS_PENDING"
KEYRING_RETRY_SECONDS = 10
MACHINE_NAME = socket.gethostname()

GENERIC_ACCOUNT_NAMES = {"root", "admin", "user", "default", "guest", "deck"}

# Native and Flatpak installs. The first one that exists wins for each launcher.
STEAM_ROOTS = [
    os.path.join(HOME, ".steam", "steam"),
    os.path.join(HOME, ".local", "share", "Steam"),
    os.path.join(HOME, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"),
    os.path.join(HOME, "snap", "steam", "common", ".local", "share", "Steam"),
]
HEROIC_ROOTS = [
    os.path.join(HOME, ".config", "heroic"),
    os.path.join(HOME, ".var", "app", "com.heroicgameslauncher.hgl", "config", "heroic"),
]
# The Epic Games Launcher: AppImage or package, then Flatpak.
EPIC_ROOTS = [
    os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"),
                 gsa_epic.DATA_DIR_NAME),
    os.path.join(HOME, ".var", "app", "com.epicgames.launcher", "data", gsa_epic.DATA_DIR_NAME),
]

# Steam installs these as apps, but they are tools that run games, not games.
STEAM_TOOL_PREFIXES = ("proton", "steam linux runtime", "steamworks common redistributables")

# Launcher and Wine plumbing processes. Their paths and command lines can point
# into a game folder without being the game.
IGNORE_NAMES = {
    "steam", "steamwebhelper", "reaper", "pressure-vessel-wrap", "pv-bwrap",
    "pressure-vessel-adverb", "srt-bwrap", "steam-runtime-launcher-service",
    "heroic", "legendary", "gogdl", "nile", "lutris", "lutris-wrapper",
    "wineserver", "winedevice.exe", "services.exe", "explorer.exe",
    "plugplay.exe", "svchost.exe", "rpcss.exe", "conhost.exe", "start.exe",
    "tabtip.exe", "winedbg", "umu-run", "python3", "python", "bash", "sh",
}

# Process name -> the label it launches for. Used only for diagnostics: Heroic
# games are matched by install folder and Lutris by its own variables.
LAUNCHER_PROCESSES = {"steam": "Steam", "heroic": "Heroic", "lutris": "Lutris",
                      "epicgameslauncher": "Epic Games Launcher",
                      "egl-bin": "Epic Games Launcher",
                      "pcsx2-qt": "PCSX2", "pcsx2": "PCSX2", "rpcs3": "RPCS3",
                      "retroarch": "RetroArch"}

WINE_DRIVE_RE = re.compile(r'^[zZ]:[\\/]')


def _default_device_name():
    raw = (os.environ.get("USER") or os.environ.get("LOGNAME") or "").strip()
    if raw and raw.lower() not in GENERIC_ACCOUNT_NAMES:
        return raw
    return "Gamer"


DEFAULT_CONFIG = {
    "HA_DEVICE_NAME": _default_device_name(),
    "EPIC_PROFILE_NAME": "",
    "GOG_PROFILE_NAME": "",
    "STEAM_PROFILE_NAME": "",
    # Steam defaults to off, as on Windows: Home Assistant's own Steam
    # integration would otherwise be a second, competing source.
    "ENABLE_STEAM": False,
    "ENABLE_EPIC": True,
    "ENABLE_GOG": True,
    "ENABLE_AMAZON": True,
    "ENABLE_LUTRIS": True,
    # Off until asked for: it only works once PINE is switched on in PCSX2.
    "ENABLE_PCSX2": False,
    # Off until asked for: it only works once RPCS3's IPC server is switched on.
    "ENABLE_RPCS3": False,
    # Off until asked for: it only works once Network Commands are switched on
    # in RetroArch. The port must match RetroArch's network_cmd_port.
    "ENABLE_RETROARCH": False,
    "RETROARCH_CMD_PORT": 55355,
    # The emulators in gsa_emulators.py (ENABLE_DOLPHIN and so on), all off
    # until asked for.
    **{gsa_emulators.ENABLE_KEYS[label]: False for label in gsa_emulators.LINUX_EMULATORS},
    "ENABLE_CUSTOM": False,
    "MQTT_BROKER": "192.168.1.xxx",
    "MQTT_PORT": 1883,
    "MQTT_USER": "",
    "MQTT_PASS": "",
    "MQTT_TLS": False,
    "MQTT_CA_CERT": "",
    "POLL_INTERVAL": 5,
    "CUSTOM_GAMES": [],
    # How Home Assistant is reached: "mqtt" (the broker above) or "server" (a
    # Gaming Status Server, one connection at a time). The pairing comes from
    # an invite; the token is kept in this file, which only this user can read.
    "CONNECTION": "mqtt",
    "SERVER_URL": "",
    "SERVER_TOKEN": "",
    "SERVER_LABEL": "",
    "SERVER_PROFILE": "",
    # Optional: the same server's address on the home network, tried first.
    "SERVER_HOME_URL": "",
    # Once a day, ask GitHub whether a newer release exists, and say so in the
    # tray and as a Home Assistant update entity. Switched from the tray.
    "CHECK_FOR_UPDATES": True,
    # Let Gaming Status Server's web UI ask for the Run Diagnostics report.
    # Switched from the tray.
    "ALLOW_DIAGNOSTICS": True
}

SERVER_PAIRING_KEYS = ("SERVER_URL", "SERVER_TOKEN", "SERVER_LABEL", "SERVER_PROFILE")
# What this agent calls itself to a Gaming Status Server. The Steam Deck
# plugin sets its own name and version.
SERVER_AGENT = "linux"
SERVER_AGENT_VERSION = ""

LAUNCHER_PROFILE_KEYS = {
    "Epic": "EPIC_PROFILE_NAME",
    "GOG": "GOG_PROFILE_NAME",
    "Steam": "STEAM_PROFILE_NAME",
}

PLATFORM_ENABLE_KEYS = {
    "Steam": "ENABLE_STEAM",
    "Epic": "ENABLE_EPIC",
    "GOG": "ENABLE_GOG",
    "Amazon Games": "ENABLE_AMAZON",
    "Lutris": "ENABLE_LUTRIS",
    "PCSX2": "ENABLE_PCSX2",
    "RPCS3": "ENABLE_RPCS3",
    "RetroArch": "ENABLE_RETROARCH",
    **{label: gsa_emulators.ENABLE_KEYS[label] for label in gsa_emulators.LINUX_EMULATORS},
    "Custom": "ENABLE_CUSTOM"
}

PLATFORM_ORDER = (*sorted((name for name in PLATFORM_ENABLE_KEYS if name != "Custom"),
                          key=str.lower), "Custom")

PLATFORM_NOTES = {
    "Amazon Games": "via Heroic",
    "Epic": "Epic Games Launcher or Heroic",
    "GOG": "via Heroic",
    "Steam": "native and Proton",
    "PCSX2": "needs PINE enabled in PCSX2",
    "RPCS3": "experimental; needs IPC enabled in RPCS3",
    "RetroArch": "needs Network Commands enabled in RetroArch",
    **gsa_emulators.LINUX_NOTES,
}

# Filled in at startup and on every restart.
STEAM_BY_APPID = {}
# AppIds that are running but missing from STEAM_BY_APPID even after a
# rescan (tool AppIds skipped on purpose, non-Steam shortcuts, unreadable
# manifests): appid -> time.monotonic() of that last rescan. Rescanning on
# every poll for these would reread every library's manifests every few
# seconds for the whole session.
STEAM_MISSES = {}
STEAM_MISS_RESCAN_SECONDS = 300
# Store AppIds are far below 2**31; Steam numbers non-Steam shortcuts from
# 2**31 up (and some launches pass the 64-bit game ID, larger still).
STEAM_MAX_STORE_APPID = 2**31 - 1
STEAM_SCAN_INFO = {"root": "", "libraries": [], "games": 0}
# [(install dir with trailing slash, title, launcher label)]
HEROIC_GAMES = []
HEROIC_SCAN_INFO = {"root": "", "Epic": 0, "GOG": 0, "Amazon Games": 0}
# Heroic app name -> (title, launcher label), for games found by environment.
HEROIC_BY_APP = {}
# Game title -> GOG product ID (Heroic's app name for GOG games), published as
# "GOG Game ID" so Gaming Status can find the game's GOG achievements exactly.
GOG_ID_BY_TITLE = {}
# [(install dir with trailing slash, title, "Epic")] from the Epic Games
# Launcher, and game title -> CatalogNamespace, published as "Epic Sandbox ID"
# so Gaming Status can find the game's Epic achievements exactly.
EPIC_GAMES = []
EPIC_SANDBOX_BY_TITLE = {}
# Extra detection sources added by a host that imports this module, as
# [(launcher label, fn returning a title or None)]. The Decky plugin adds one
# for Steam's non-Steam shortcuts. Empty when run on its own.
EXTERNAL_SOURCES = []


def platform_enabled(launcher_name):
    key = PLATFORM_ENABLE_KEYS.get(launcher_name)
    if not key:
        return True
    return bool(CONFIG.get(key, DEFAULT_CONFIG.get(key, True)))


def _clean_name(value):
    return value.strip() if isinstance(value, str) else ""


def profile_for_launcher(launcher_name):
    key = LAUNCHER_PROFILE_KEYS.get(launcher_name)
    gamertag = _clean_name(CONFIG.get(key)) if key else ""
    return gamertag or _clean_name(CONFIG.get("HA_DEVICE_NAME")) or "Unknown"


# --- LOGGING ---
_logger = logging.getLogger("gsa")


def _init_logging():
    _logger.setLevel(logging.INFO)
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        handler = RotatingFileHandler(
            DEBUG_LOG_FILE, maxBytes=1024 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
        _logger.addHandler(handler)
    except Exception:
        _logger.addHandler(logging.NullHandler())
    if HEADLESS:
        # journalctl picks up stderr from a systemd user service.
        _logger.addHandler(logging.StreamHandler(sys.stderr))


def debug_log(message):
    try:
        _logger.info(message)
    except Exception:
        pass


# --- HELPERS ---
def sanitize_topic_part(name):
    """MQTT topics cannot contain / + #, and an empty segment breaks discovery."""
    cleaned = re.sub(r'[^a-z0-9_]', '_', str(name).strip().lower().replace(" ", "_"))
    cleaned = cleaned.strip("_")
    return cleaned or "user"


def get_state_topic():
    return f"homeassistant/sensor/gsa_{PROFILE_SANITIZED}/state"


def get_config_topic():
    return f"homeassistant/sensor/gsa_{PROFILE_SANITIZED}/config"


def _coerce_int(value, default, low, high):
    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    return result if low <= result <= high else default


def _keyring():
    try:
        import keyring
        return keyring
    except Exception:
        return None


def encrypt_secret(plaintext):
    """Store the password in the Secret Service keyring when one is available.

    The config file then holds only a marker. Without a keyring the password
    stays in the file, which save_config() keeps readable by this user only.
    """
    if not plaintext:
        return ""
    kr = _keyring()
    if kr:
        try:
            kr.set_password(KEYRING_SERVICE, "MQTT_PASS", plaintext)
            return KEYRING_MARKER
        except Exception as e:
            debug_log(f"Keyring unavailable ({e}); MQTT password kept in the config file.")
    return plaintext


def decrypt_secret(stored, rediscover=False):
    """The MQTT password, or None if it is in the keyring and the keyring
    cannot be read yet.

    At login a systemd user service can start before KWallet or GNOME Keyring
    is up. keyring then picks a backend that cannot read anything, and keeps
    it, so a retry passes rediscover=True to choose the backend again.
    """
    if not isinstance(stored, str):
        return ""
    if stored != KEYRING_MARKER:
        return stored
    kr = _keyring()
    if not kr:
        debug_log("Config refers to the keyring, but python keyring is not installed.")
        return None
    try:
        if rediscover:
            # keyring caches the list of usable backends on first use, so
            # init_backend() alone keeps choosing from the list made before
            # the desktop keyring was up. Clear it so discovery really reruns.
            backends = kr.backend.get_all_keyring
            if hasattr(backends, "reset"):
                backends.reset()
            kr.core.init_backend()
        return kr.get_password(KEYRING_SERVICE, "MQTT_PASS")
    except Exception as e:
        debug_log(f"Could not read MQTT password from the keyring: {e}")
        return None


def load_config():
    data = {}
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data = loaded
        else:
            debug_log("Config file is not a JSON object; using defaults.")
    except FileNotFoundError:
        pass
    except Exception as e:
        debug_log(f"Could not read config ({e}); using defaults. Existing file left untouched.")

    merged = dict(DEFAULT_CONFIG)
    merged.update(data)

    device_name = _clean_name(merged.get("HA_DEVICE_NAME"))
    if not device_name:
        device_name = DEFAULT_CONFIG["HA_DEVICE_NAME"]
        debug_log(f"HA_DEVICE_NAME is blank; falling back to {device_name!r}.")
    merged["HA_DEVICE_NAME"] = device_name

    merged["MQTT_PORT"] = _coerce_int(merged.get("MQTT_PORT"), 1883, 1, 65535)
    merged["POLL_INTERVAL"] = _coerce_int(merged.get("POLL_INTERVAL"), 5, 1, 3600)
    merged["MQTT_TLS"] = bool(merged.get("MQTT_TLS"))

    for enable_key in (*PLATFORM_ENABLE_KEYS.values(), "CHECK_FOR_UPDATES", "ALLOW_DIAGNOSTICS"):
        raw = merged.get(enable_key, DEFAULT_CONFIG[enable_key])
        if isinstance(raw, str):
            raw = raw.strip().lower() not in ("", "0", "false", "no", "off")
        merged[enable_key] = bool(raw)
    password = decrypt_secret(merged.get("MQTT_PASS", ""))
    # Kept in memory only: save_config() writes the marker back rather than
    # erasing a password it could not read, and start_services() waits for it.
    merged[KEYRING_PENDING] = password is None
    merged["MQTT_PASS"] = password or ""

    if merged.get("CONNECTION") not in ("mqtt", "server"):
        merged["CONNECTION"] = "mqtt"
    for key in SERVER_PAIRING_KEYS + ("SERVER_HOME_URL",):
        if not isinstance(merged.get(key), str):
            merged[key] = ""

    if not isinstance(merged.get("CUSTOM_GAMES"), list):
        debug_log("CUSTOM_GAMES is not a list; ignoring it.")
        merged["CUSTOM_GAMES"] = []
    merged["CUSTOM_GAMES"] = [g for g in merged["CUSTOM_GAMES"] if isinstance(g, dict)]
    return merged


def save_config(config=None):
    """Write config atomically, readable by this user only."""
    source = CONFIG if config is None else config
    to_write = dict(source)
    pending = to_write.pop(KEYRING_PENDING, False)
    if pending and not source.get("MQTT_PASS"):
        to_write["MQTT_PASS"] = KEYRING_MARKER
    else:
        to_write["MQTT_PASS"] = encrypt_secret(source.get("MQTT_PASS", ""))

    tmp_path = CONFIG_FILE + ".tmp"
    try:
        os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        # The mode above only applies when the file is created: a .tmp left
        # behind by an older version or another tool keeps its own
        # permissions, and the password is written into it.
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(to_write, f, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, CONFIG_FILE)
        return True
    except Exception as e:
        debug_log(f"Failed to save config: {e}")
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return False


def _normalised_dir(path):
    """Absolute, symlink-resolved directory with a trailing slash, so /a/Game
    does not match /a/Game 2."""
    return os.path.join(os.path.realpath(os.path.expanduser(path)), "")


def wine_to_unix(arg):
    r"""Turn Wine's Z:\home\me\Game\game.exe into /home/me/Game/game.exe.

    Z: is Wine's view of the Linux root. Other drive letters live inside the
    prefix and cannot be resolved without it, so they are returned unchanged.
    """
    if not isinstance(arg, str) or not WINE_DRIVE_RE.match(arg):
        return arg
    return "/" + arg[3:].replace("\\", "/")


def _read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:
        debug_log(f"Could not read {path}: {e}")
        return None


# --- STEAM ---
def _read_vdf_pairs(path):
    """Flat "key" "value" pairs from a Valve KeyValues file. Nesting is ignored,
    which is enough for appmanifest name/installdir and library paths."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return re.findall(r'"([^"]*)"\s+"([^"]*)"', f.read())
    except OSError:
        return []


def find_steam_root():
    for root in STEAM_ROOTS:
        if os.path.isdir(os.path.join(root, "steamapps")):
            return os.path.realpath(root)
    return ""


def get_steam_library_paths(steam_root):
    libraries = [steam_root]
    vdf = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    for key, value in _read_vdf_pairs(vdf):
        if key == "path" and value:
            path = os.path.realpath(value.replace("\\\\", "\\"))
            if path not in libraries:
                libraries.append(path)
    return [lib for lib in libraries if os.path.isdir(os.path.join(lib, "steamapps"))]


def get_steam_mapping():
    """appid string -> game name, from every library's appmanifest files."""
    mapping = {}
    steam_root = find_steam_root()
    libraries = get_steam_library_paths(steam_root) if steam_root else []
    for lib in libraries:
        for acf in glob.glob(os.path.join(lib, "steamapps", "appmanifest_*.acf")):
            pairs = dict(_read_vdf_pairs(acf))
            appid, name = pairs.get("appid"), _clean_name(pairs.get("name"))
            if not appid or not name:
                continue
            if name.lower().startswith(STEAM_TOOL_PREFIXES):
                continue
            mapping[appid] = name
    STEAM_SCAN_INFO.update({"root": steam_root, "libraries": libraries, "games": len(mapping)})
    debug_log(f"Steam: {len(mapping)} games in {len(libraries)} libraries.")
    return mapping


def steam_appid_from_cmdline(cmdline):
    """The AppId from Steam's game wrapper: reaper SteamLaunch AppId=NNN -- ...

    Every Steam game launch goes through reaper, native and Proton alike, so
    this is the one signal that covers both.
    """
    if "SteamLaunch" not in cmdline:
        return None
    for arg in cmdline:
        if arg.startswith("AppId="):
            appid = arg[6:]
            return appid if appid.isdigit() and appid != "0" else None
    return None


def find_steam_game(snapshot):
    global STEAM_BY_APPID
    for info in snapshot.values():
        appid = steam_appid_from_cmdline(info["cmdline"])
        if not appid:
            continue
        name = STEAM_BY_APPID.get(appid)
        if not name and int(appid) > STEAM_MAX_STORE_APPID:
            # A non-Steam shortcut: Steam gives those AppIds with the top bit
            # of 32 set (or a 64-bit game ID), which never have a manifest, so
            # rereading every library's manifests for them is wasted. The
            # Decky plugin names them through EXTERNAL_SOURCES instead.
            if appid not in STEAM_MISSES:
                debug_log(f"Steam AppId {appid} is a non-Steam shortcut; no manifest to read.")
                STEAM_MISSES[appid] = time.monotonic()
            continue
        if not name:
            # Installed since startup: rescan rather than wait for a restart.
            # A miss is retried every few minutes, not every poll, which still
            # catches a manifest Steam was writing when the game launched.
            last_miss = STEAM_MISSES.get(appid)
            if last_miss is None or time.monotonic() - last_miss >= STEAM_MISS_RESCAN_SECONDS:
                STEAM_BY_APPID = get_steam_mapping()
                name = STEAM_BY_APPID.get(appid)
                if name:
                    STEAM_MISSES.pop(appid, None)
                else:
                    if last_miss is None:
                        # A tool AppId (Proton, runtime) was skipped on
                        # purpose; anything else is a non-Steam shortcut or
                        # a game whose manifest could not be read. Logged
                        # once per AppId so it doesn't flood the log.
                        debug_log(f"Steam AppId {appid} is running but has no readable manifest.")
                    STEAM_MISSES[appid] = time.monotonic()
        if name:
            return name
    return None


# --- EPIC GAMES LAUNCHER ---
EPIC_INSTALLS = gsa_epic.EpicInstalls(EPIC_ROOTS, debug_log)


def find_epic_game(snapshot):
    """Title of a running game the Epic Games Launcher installed, or None."""
    global EPIC_GAMES, EPIC_SANDBOX_BY_TITLE
    if EPIC_INSTALLS.refresh():
        games = {}
        for folder, title, _ in EPIC_INSTALLS.games:
            # A game's command line has the folder as the launcher knows it,
            # and its exe has any symlinks resolved. A Flatpak's folder may
            # not exist outside it, so that isn't checked.
            for path in (os.path.join(os.path.normpath(folder), ""), _normalised_dir(folder)):
                games[path] = (path, title[:MAX_TITLE_LEN], "Epic")
        EPIC_GAMES = sorted(games.values(), key=lambda g: len(g[0]), reverse=True)
        EPIC_SANDBOX_BY_TITLE = {title[:MAX_TITLE_LEN]: namespace
                                 for _, title, namespace in EPIC_INSTALLS.games if namespace}
    found = find_by_install_dir(snapshot, EPIC_GAMES)
    return found[0] if found else None


# --- HEROIC (Epic, GOG, Amazon) ---
def find_heroic_roots():
    """Every Heroic config folder present. Native and Flatpak installs can
    both exist, each listing different games, so all of them are read."""
    return [root for root in HEROIC_ROOTS if os.path.isdir(root)]


def _titles_from_library(data, list_key):
    """app_name -> title from a Heroic store_cache library file."""
    titles = {}
    if isinstance(data, dict):
        for entry in data.get(list_key) or []:
            if isinstance(entry, dict) and entry.get("app_name") and entry.get("title"):
                titles[str(entry["app_name"])] = str(entry["title"])
    return titles


# Heroic's HEROIC_APP_SOURCE value -> the store label it is reported under.
HEROIC_SOURCES = {"legendary": "Epic", "epic": "Epic", "gog": "GOG",
                  "nile": "Amazon Games", "amazon": "Amazon Games"}


def get_heroic_games():
    """[(install dir, title, launcher label)] for every game Heroic installed.

    Also fills HEROIC_BY_APP, app name -> (title, label), for the environment
    fallback in find_heroic_game().
    """
    global HEROIC_BY_APP, GOG_ID_BY_TITLE
    games = []
    by_app = {}
    gog_ids = {}
    seen_dirs = set()
    roots = find_heroic_roots()
    counts = {"Epic": 0, "GOG": 0, "Amazon Games": 0}

    def add(app_name, path, title, label):
        if not title:
            return
        title = str(title)
        if app_name:
            by_app[str(app_name)] = (title, label)
            if label == "GOG" and str(app_name).isdigit():
                gog_ids.setdefault(title, str(app_name))
        if not path or not os.path.isdir(os.path.expanduser(path)):
            return
        install_dir = _normalised_dir(path)
        if install_dir in seen_dirs:
            return
        seen_dirs.add(install_dir)
        games.append((install_dir, title, label))
        counts[label] += 1

    for root in roots:
        # Epic, through legendary. installed.json carries the title itself.
        if platform_enabled("Epic"):
            data = _read_json(os.path.join(root, "legendaryConfig", "legendary", "installed.json"))
            if isinstance(data, dict):
                for key, app in data.items():
                    if isinstance(app, dict):
                        add(app.get("app_name") or key, app.get("install_path"),
                            app.get("title"), "Epic")

        # GOG, through gogdl. Titles come from Heroic's library cache.
        if platform_enabled("GOG"):
            titles = _titles_from_library(
                _read_json(os.path.join(root, "store_cache", "gog_library.json")), "games")
            data = _read_json(os.path.join(root, "gog_store", "installed.json"))
            installed = data.get("installed", []) if isinstance(data, dict) else []
            for app in installed:
                if isinstance(app, dict):
                    path = app.get("install_path")
                    title = titles.get(str(app.get("appName"))) or (
                        os.path.basename(os.path.normpath(path)) if path else None)
                    add(app.get("appName"), path, title, "GOG")

        # Amazon, through nile.
        if platform_enabled("Amazon Games"):
            titles = _titles_from_library(
                _read_json(os.path.join(root, "store_cache", "nile_library.json")), "library")
            data = _read_json(os.path.join(root, "nile_config", "nile", "installed.json"))
            for app in data if isinstance(data, list) else []:
                if isinstance(app, dict):
                    path = app.get("path")
                    title = titles.get(str(app.get("id"))) or (
                        os.path.basename(os.path.normpath(path)) if path else None)
                    add(app.get("id"), path, title, "Amazon Games")

    # Longest path first, so a game installed inside another's folder wins.
    games.sort(key=lambda g: len(g[0]), reverse=True)
    HEROIC_BY_APP = by_app
    GOG_ID_BY_TITLE = gog_ids
    HEROIC_SCAN_INFO.update({"root": ", ".join(roots), **counts})
    if roots:
        debug_log(f"Heroic ({', '.join(roots)}): {counts}")
    return games


# Heroic's files that list installed games and their titles, relative to its
# config folder. A change to any of them means a game was installed, moved or
# removed while the agent was running.
HEROIC_LIST_FILES = (
    ("legendaryConfig", "legendary", "installed.json"),
    ("gog_store", "installed.json"),
    ("store_cache", "gog_library.json"),
    ("nile_config", "nile", "installed.json"),
    ("store_cache", "nile_library.json"),
)
_HEROIC_SIGNATURE = [None]


def heroic_signature():
    """Modification times of Heroic's game lists, across every install
    location, so a change (or Heroic being installed) is noticed cheaply."""
    sig = []
    for root in HEROIC_ROOTS:
        for parts in HEROIC_LIST_FILES:
            try:
                sig.append(os.stat(os.path.join(root, *parts)).st_mtime_ns)
            except OSError:
                sig.append(None)
    return tuple(sig)


def refresh_heroic_games():
    """Rebuild HEROIC_GAMES if Heroic's lists changed since the last check."""
    global HEROIC_GAMES
    sig = heroic_signature()
    if sig == _HEROIC_SIGNATURE[0]:
        return
    first = _HEROIC_SIGNATURE[0] is None
    _HEROIC_SIGNATURE[0] = sig
    HEROIC_GAMES = get_heroic_games()
    if not first:
        debug_log("Heroic's game lists changed; installed games reloaded.")


def process_paths(info):
    """Every filesystem path a process points at: its exe and any absolute
    command-line argument, with Wine Z: paths converted. Under Wine or Proton
    the exe is the Wine loader, so the game's path is only in the arguments."""
    paths = []
    if info["exe"]:
        paths.append(info["exe"])
    for arg in info["cmdline"]:
        arg = wine_to_unix(arg)
        if isinstance(arg, str) and arg.startswith("/"):
            paths.append(arg)
    return paths


def find_by_install_dir(snapshot, games):
    """(title, label) of the game a running process points into, or None."""
    if not games:
        return None
    for info in snapshot.values():
        if info["name"] in IGNORE_NAMES:
            continue
        for path in process_paths(info):
            for install_dir, title, label in games:
                if path.startswith(install_dir) and platform_enabled(label):
                    return title, label
    return None


def find_heroic_game(snapshot):
    """(title, label) of a running Heroic game.

    Matched first by install folder. If a game's path is not visible in its
    process (some launchers hide it behind a wrapper), Heroic's own
    HEROIC_APP_NAME and HEROIC_APP_SOURCE variables on the game are used.
    """
    refresh_heroic_games()
    if not HEROIC_GAMES and not HEROIC_BY_APP:
        return None
    found = find_by_install_dir(snapshot, HEROIC_GAMES)
    if found:
        return found
    for pid, info in snapshot.items():
        if info["name"] in IGNORE_NAMES:
            continue
        env = game_environ(pid, info)
        app_name = env.get("HEROIC_APP_NAME")
        if not app_name:
            continue
        known = HEROIC_BY_APP.get(app_name)
        label = HEROIC_SOURCES.get((env.get("HEROIC_APP_SOURCE") or "").lower())
        if known and (label is None or label == known[1]):
            title, label = known
        elif not label:
            continue  # A sideloaded or unknown-source game: no store to report.
        else:
            title = app_name
        if platform_enabled(label):
            return title, label
    return None


# --- PROCESS ENVIRONMENT ---
# The variables launchers set on the games they start. Each process is read
# once and cached by (pid, start time), so the cost is per new process, not per
# poll, and the check works even after the launcher itself has closed.
GAME_ENV_KEYS = ("GAME_NAME", "LUTRIS_GAME_UUID", "HEROIC_APP_NAME", "HEROIC_APP_SOURCE")
_ENV_CACHE = {}


def game_environ(pid, info):
    key = (pid, info["created"])
    cached = _ENV_CACHE.get(key)
    if cached is None:
        try:
            env = psutil.Process(pid).environ()
        except (psutil.Error, OSError):
            env = {}
        cached = {k: env[k] for k in GAME_ENV_KEYS if env.get(k)}
        _ENV_CACHE[key] = cached
    return cached


def prune_env_cache(snapshot):
    """Forget processes that have exited, so the cache cannot grow forever."""
    live = {(pid, info["created"]) for pid, info in snapshot.items()}
    for key in [k for k in _ENV_CACHE if k not in live]:
        del _ENV_CACHE[key]


# --- LUTRIS ---
LUTRIS_WRAPPER_PREFIX = "lutris-wrapper: "


def lutris_game_from_wrapper(cmdline):
    """The game name from Lutris's wrapper process, in either form:

    - renamed by Lutris once the game is running: "lutris-wrapper: Game Name"
    - as started: [python3] /usr/bin/lutris-wrapper "Game Name" ...
    """
    if cmdline and cmdline[0].startswith(LUTRIS_WRAPPER_PREFIX):
        return cmdline[0][len(LUTRIS_WRAPPER_PREFIX):].strip() or None
    for i, arg in enumerate(cmdline):
        if os.path.basename(arg) == "lutris-wrapper" and i + 1 < len(cmdline):
            return cmdline[i + 1].strip() or None
    return None


def find_lutris_game(snapshot):
    """From the wrapper's name, or else from GAME_NAME and LUTRIS_GAME_UUID,
    which Lutris sets on the game. Neither needs the Lutris app to still be
    open: closing it while playing used to drop the game after a few polls."""
    for info in snapshot.values():
        title = lutris_game_from_wrapper(info["cmdline"])
        if title:
            return title
    for pid, info in snapshot.items():
        if info["name"] in IGNORE_NAMES:
            continue
        env = game_environ(pid, info)
        if env.get("LUTRIS_GAME_UUID") and env.get("GAME_NAME"):
            return env["GAME_NAME"].strip() or None
    return None


# --- EMULATORS (PINE) ---
# PINE is the IPC protocol PCSX2 defines and RPCS3 also speaks. Each message is
# a little-endian u32 total size followed by an opcode; each reply is the size,
# a result byte (0 = OK) and the answer. On Linux each emulator listens on a
# Unix socket in $XDG_RUNTIME_DIR, or inside its Flatpak's runtime folder. The
# server is off by default in both emulators and needs a restart once enabled.
PINE_EMULATORS = {
    "PCSX2": {"procs": ("pcsx2",), "socket": "pcsx2.sock", "flatpak": "net.pcsx2.PCSX2",
              "console": "PlayStation 2",
              "setup": "Is PINE switched on in PCSX2's Advanced settings?"},
    "RPCS3": {"procs": ("rpcs3",), "socket": "rpcs3.sock", "flatpak": "net.rpcs3.RPCS3",
              "console": "PlayStation 3",
              "setup": "Is the IPC server switched on in RPCS3's Advanced settings?"},
}
PINE_MSG_TITLE = 0x0B
PINE_MSG_STATUS = 0x0F
PINE_STATUS_SHUTDOWN = 2
PINE_TIMEOUT = 0.5


def _recv_exact(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("PINE socket closed")
        data += chunk
    return data


def _pine_request(sock, opcode):
    sock.sendall(struct.pack("<IB", 5, opcode))
    size = struct.unpack("<I", _recv_exact(sock, 4))[0]
    if size < 5 or size > 64 * 1024:
        raise ValueError(f"bad PINE reply size {size}")
    body = _recv_exact(sock, size - 4)
    if body[0] != 0:
        raise ValueError("PINE request failed")
    return body[1:]


def _pine_title(sock):
    """Ask an open PINE connection for the running game's title, or None."""
    sock.settimeout(PINE_TIMEOUT)
    status = struct.unpack("<I", _pine_request(sock, PINE_MSG_STATUS)[:4])[0]
    if status == PINE_STATUS_SHUTDOWN:
        return None
    reply = _pine_request(sock, PINE_MSG_TITLE)
    length = struct.unpack("<I", reply[:4])[0]
    title = reply[4:4 + length].split(b"\0", 1)[0].decode("utf-8", "replace").strip()
    return title or None


# The last error logged per emulator, so a persistent failure is logged once.
_PINE_LAST_ERROR = {}


def _log_pine_error(label, message):
    if message and message != _PINE_LAST_ERROR.get(label):
        debug_log(message)
    _PINE_LAST_ERROR[label] = message


def pine_socket_paths(label):
    """Native and Flatpak socket locations. The default slot is <name>.sock;
    any other slot number is appended as <name>.sock.<slot>."""
    emu = PINE_EMULATORS[label]
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    dirs = [runtime,
            os.path.join(runtime, ".flatpak", emu["flatpak"], "xdg-run"),
            os.path.join(runtime, "app", emu["flatpak"])]
    paths = []
    for d in dirs:
        paths.extend(glob.glob(os.path.join(d, emu["socket"])))
        paths.extend(glob.glob(os.path.join(d, emu["socket"] + ".*")))
    # Without XDG_RUNTIME_DIR the emulator (and this) fall back to /tmp, where
    # any user can create a socket with the expected name and report a game
    # of their choosing. Only sockets this user owns are asked.
    return [path for path in paths if _owned_by_me(path)]


def _owned_by_me(path):
    try:
        return os.stat(path).st_uid == os.getuid()
    except OSError:
        return False


def pine_query(path):
    """The running game's title from one PINE socket, or None."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(PINE_TIMEOUT)
        sock.connect(path)
        return _pine_title(sock)


def find_pine_game(label, snapshot):
    emu = PINE_EMULATORS[label]
    # A stale socket is left behind after a crash, so only ask while it runs.
    if not any(info["name"].startswith(emu["procs"]) for info in snapshot.values()):
        return None
    paths = pine_socket_paths(label)
    if not paths:
        _log_pine_error(label, f"{label} is running but has no PINE socket. {emu['setup']}")
        return None
    for path in paths:
        try:
            title = pine_query(path)
        except (OSError, ValueError, struct.error) as e:
            _log_pine_error(label, f"{label} PINE query on {path} failed: {e}")
            continue
        _log_pine_error(label, None)
        if title:
            return title
    return None

# --- RETROARCH ---
# RetroArch answers plain-text commands over UDP once Network Commands are
# switched on (Settings > Network > Network Commands, off by default, port
# 55355). GET_STATUS replies "GET_STATUS PLAYING <system id>,<content name>"
# (PAUSED while its menu is open), or "GET_STATUS CONTENTLESS" with no game
# loaded. The system id belongs to the running core, not the game, so a
# multi-system core reports its main system. The content name is the game
# file's name without its folder or extension.
RETROARCH_PROCS = ("retroarch",)
RETROARCH_DEFAULT_PORT = 55355
RETROARCH_SETUP = ("Are Network Commands switched on in RetroArch's Network settings, "
                   "on the port set as RETROARCH_CMD_PORT?")

# Core system ids (the systemid of libretro's core info files) -> the console
# published as "Console". Anything else is shown as its id, tidied.
RETROARCH_SYSTEMS = {
    "3do": "3DO", "3ds": "Nintendo 3DS", "atari_2600": "Atari 2600",
    "atari_5200": "Atari 5200", "atari_7800": "Atari 7800",
    "atari_jaguar": "Atari Jaguar", "atari_lynx": "Atari Lynx", "atari_st": "Atari ST",
    "cdi": "Philips CD-i", "colecovision": "ColecoVision",
    "commodore_amiga": "Amiga", "commodore_c64": "Commodore 64", "cpc": "Amstrad CPC",
    "dos": "DOS", "dreamcast": "Sega Dreamcast", "fb_alpha": "Arcade",
    "game_boy": "Game Boy", "game_boy_advance": "Game Boy Advance",
    "gamecube": "GameCube", "intellivision": "Intellivision", "mame": "Arcade",
    "master_system": "Sega Master System", "mega_drive": "Sega Genesis",
    "msx": "MSX", "nds": "Nintendo DS", "neo_geo_cd": "Neo Geo CD",
    "neo_geo_pocket": "Neo Geo Pocket", "neogeo": "Neo Geo", "nes": "NES",
    "nintendo_64": "Nintendo 64", "odyssey2": "Odyssey 2", "pc_98": "PC-98",
    "pc_engine": "PC Engine", "playstation": "PlayStation",
    "playstation2": "PlayStation 2", "playstation_portable": "PSP",
    "playstation_vita": "PlayStation Vita", "pokemon_mini": "Pokémon Mini",
    "scummvm": "ScummVM", "sega_saturn": "Sega Saturn", "sharp_x68000": "Sharp X68000",
    "super_nes": "Super Nintendo", "vectrex": "Vectrex", "virtual_boy": "Virtual Boy",
    "wiiu": "Wii U", "wonderswan": "WonderSwan", "xbox": "Xbox",
    "zx_spectrum": "ZX Spectrum",
}

# Game title -> console, for the RetroArch game being published. Kept per
# title, as GOG_ID_BY_TITLE is, so a republish sends the same console.
RETROARCH_CONSOLE_BY_TITLE = {}


def retroarch_console(system_id):
    """The console name for a RetroArch core's system id, or None."""
    system_id = str(system_id or "").strip()
    if not system_id or system_id.upper() == "UNKNOWN":
        return None
    known = RETROARCH_SYSTEMS.get(system_id.lower())
    if known:
        return known
    if "_" in system_id or system_id.islower():
        return system_id.replace("_", " ").title()
    # No system id, so RetroArch sent the core's own name (e.g. "Snes9x").
    return system_id


def parse_retroarch_status(reply):
    """(state, system id, content name) from a GET_STATUS reply, or None when
    no game is loaded. Raises ValueError for anything that isn't a reply."""
    text = reply.decode("utf-8", "replace") if isinstance(reply, bytes) else str(reply)
    text = text.strip()
    if not text.startswith("GET_STATUS "):
        raise ValueError(f"unexpected RetroArch reply {text[:60]!r}")
    state, _, rest = text[len("GET_STATUS "):].partition(" ")
    if state not in ("PLAYING", "PAUSED"):
        return None
    system_id, _, content = rest.partition(",")
    # The libretro docs show a trailing ",crc32=..." field; drop it if sent.
    content = re.sub(r',crc32=[0-9A-Fa-f]*$', "", content).strip()
    if not content or content.upper() == "UNKNOWN":
        return None
    return state, system_id.strip(), content


def retroarch_port():
    return _coerce_int(CONFIG.get("RETROARCH_CMD_PORT"), RETROARCH_DEFAULT_PORT, 1, 65535)


def retroarch_query(port):
    """RetroArch's parsed GET_STATUS answer on this machine, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(PINE_TIMEOUT)
        sock.sendto(b"GET_STATUS", ("127.0.0.1", port))
        reply, _ = sock.recvfrom(4096)
    return parse_retroarch_status(reply)


def retroarch_running(snapshot):
    # Some AppImages run as "AppRun", a link to the real program.
    return any(info["name"].startswith(RETROARCH_PROCS)
               or os.path.basename(info["exe"]).lower().startswith(RETROARCH_PROCS)
               for info in snapshot.values())


def find_retroarch_game(snapshot):
    # Only ask while it runs, so an idle poll sends nothing.
    if not retroarch_running(snapshot):
        return None
    port = retroarch_port()
    try:
        status = retroarch_query(port)
    except (OSError, ValueError) as e:
        _log_pine_error("RetroArch", f"RetroArch is running but didn't answer on UDP port "
                                     f"{port} ({e}). {RETROARCH_SETUP}")
        return None
    _log_pine_error("RetroArch", None)
    if not status:
        return None
    _, system_id, content = status
    title = clean_rom_title(content)[:MAX_TITLE_LEN]
    if len(RETROARCH_CONSOLE_BY_TITLE) > 100:
        RETROARCH_CONSOLE_BY_TITLE.clear()
    RETROARCH_CONSOLE_BY_TITLE[title] = retroarch_console(system_id)
    return title


def console_for(launcher, game_title):
    """The "Console" payload value: the system an emulator is running the
    published game on, else "None" (which Gaming Status ignores)."""
    if launcher == "RetroArch":
        return RETROARCH_CONSOLE_BY_TITLE.get(game_title) or "None"
    emu = PINE_EMULATORS.get(launcher)
    if emu:
        return emu["console"]
    return gsa_emulators.console_for(launcher, game_title) or "None"


# --- CUSTOM ---
# The same windows the Windows agent leaves out: a page about a game isn't the
# game.
BROWSER_SUFFIXES = (
    " - google chrome", " - chromium", " - mozilla firefox", " - microsoft edge",
    " - brave", " - opera", " - vivaldi", " - youtube", " - discord"
)


def is_browser_title(title):
    """Whether a window title is a web page's or a Discord channel's. Firefox
    puts an em dash before its name, and Edge a zero-width space inside its."""
    plain = title.lower().replace("\u2014", "-").replace("\u200b", "").rstrip()
    return plain.endswith(BROWSER_SUFFIXES)


# Window titles are reused for this long: listing them starts a wmctrl process,
# which every poll (5 s by default) was too often for a check that rarely
# changes. A title rule can therefore take up to this long longer to notice a
# game than an executable rule does.
WINDOW_TITLE_TTL = 10
_WINDOW_TITLES = [None, None]  # [monotonic time fetched, titles]


def get_window_titles():
    """Window titles, from wmctrl on X11. Wayland gives no way to list other
    applications' windows, so title rules are unavailable there."""
    fetched, titles = _WINDOW_TITLES
    if fetched is not None and time.monotonic() - fetched < WINDOW_TITLE_TTL:
        return titles
    titles = _read_window_titles()
    _WINDOW_TITLES[:] = [time.monotonic(), titles]
    return titles


def _read_window_titles():
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" and not os.environ.get("DISPLAY"):
        return None
    if not shutil.which("wmctrl"):
        return None
    try:
        out = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return None
    # Columns: window id, desktop, host, title. The title may contain spaces.
    return [parts[3] for parts in (line.split(None, 3) for line in out.splitlines())
            if len(parts) == 4]


def running_exe_names(snapshot):
    """Process names, plus the Windows exe name of each Wine/Proton process so
    a rule for game.exe matches either way."""
    names = set()
    for info in snapshot.values():
        names.add(info["name"])
        if info["cmdline"]:
            first = info["cmdline"][0].replace("\\", "/")
            names.add(os.path.basename(first).lower())
    return names


def match_custom_game(game, running_exes, titles):
    title = game.get("title", "Unknown Custom Game")
    g_type = game.get("type", "")
    target = str(game.get("target", "")).strip().lower()
    match_type = game.get("match", "Starts With")
    if not target:
        return None
    if g_type in ("Executable (.exe)", "Process Name"):
        return title if target in running_exes else None
    if g_type == "Window Title" and titles:
        lowered = [t.lower() for t in titles]
        if match_type == "Exact Match":
            return title if target in lowered else None
        if match_type == "Contains":
            return title if any(target in t for t in lowered) else None
        if match_type == "Starts With":
            return title if any(t.startswith(target) for t in lowered) else None
    return None


def find_custom_game(snapshot):
    games = CONFIG.get("CUSTOM_GAMES", [])
    if not games:
        return None
    running = running_exe_names(snapshot)
    titles = None
    if any(g.get("type") == "Window Title" for g in games):
        titles = [t for t in get_window_titles() or [] if not is_browser_title(t)]
    for game in games:
        try:
            match = match_custom_game(game, running, titles)
        except Exception as e:
            debug_log(f"Skipping malformed custom game entry: {e}")
            continue
        if match:
            return match
    return None


# --- PROCESSES ---
HEROIC_LABELS = ("Epic", "GOG", "Amazon Games")


def heroic_enabled():
    return any(platform_enabled(label) for label in HEROIC_LABELS)


def snapshot_processes():
    """pid -> {name, exe, cmdline, created}, one enumeration per poll.

    Empty when every platform is switched off, since nothing would read it.
    A process's exe is read only while a Heroic platform (Epic is one) is on:
    the install-folder match is the only detector that needs everyone's, and
    reading it for another user's or the kernel's processes fails one process
    at a time. An AppImage that runs as "AppRun" or "AppRun.wrapped" is the
    exception: its exe is the only thing that names the program.
    """
    snapshot = {}
    if not any(platform_enabled(name) for name in PLATFORM_ORDER):
        return snapshot
    attrs = ['pid', 'name', 'cmdline', 'create_time']
    if heroic_enabled():
        attrs.append('exe')
    for proc in psutil.process_iter(attrs):
        info = proc.info
        name = (info.get('name') or "").lower()
        exe = info.get('exe') or ""
        if name.startswith("apprun") and not exe:
            try:
                exe = proc.exe()
            except (psutil.Error, OSError):
                pass
        snapshot[info['pid']] = {
            "name": name,
            "exe": exe,
            "cmdline": [a for a in (info.get('cmdline') or []) if isinstance(a, str)],
            "created": info.get('create_time') or 0,
        }
    return snapshot


def resolve_sources(snapshot):
    """Every enabled source as (label, title or None), in priority order.
    Diagnostics use this; the poller walks iter_sources() and stops at the
    first game, so lower-priority detectors (and wmctrl) don't run then.

    RetroArch leads: it only names a game while one is loaded, and otherwise
    the Steam build of RetroArch would be reported as a Steam game called
    "RetroArch". Steam is next: its AppId is exact, and a Steam game started
    from Lutris or Heroic is still a Steam game. The Epic Games Launcher's and
    Heroic's install-folder matches are next, then Lutris, then the PINE emulators, then any EXTERNAL_SOURCES a
    host added (the Decky plugin's non-Steam shortcuts), then Custom rules as
    the catch-all. The poller and diagnostics both walk this list, so the
    report never disagrees with what is published.
    """
    return list(iter_sources(snapshot))


def iter_sources(snapshot):
    """resolve_sources(), one source at a time, so a caller can stop early."""
    prune_env_cache(snapshot)

    def run(label, fn):
        try:
            return fn()
        except Exception as e:
            debug_log(f"{label} detection failed this tick: {e}")
            return None

    if platform_enabled("RetroArch"):
        yield "RetroArch", run("RetroArch", lambda: find_retroarch_game(snapshot))
    if platform_enabled("Steam"):
        yield "Steam", run("Steam", lambda: find_steam_game(snapshot))

    # Heroic's lists are only read (and its folders matched) while one of
    # its platforms is on.
    if heroic_enabled():
        epic = run("Epic", lambda: find_epic_game(snapshot)) if platform_enabled("Epic") else None
        heroic = (epic, "Epic") if epic else run("Heroic", lambda: find_heroic_game(snapshot))
        for label in HEROIC_LABELS:
            if platform_enabled(label):
                yield label, (heroic[0] if heroic and heroic[1] == label else None)

    if platform_enabled("Lutris"):
        yield "Lutris", run("Lutris", lambda: find_lutris_game(snapshot))
    for label in PINE_EMULATORS:
        if platform_enabled(label):
            yield label, run(label, lambda l=label: find_pine_game(l, snapshot))
    for label in gsa_emulators.LINUX_EMULATORS:
        if platform_enabled(label):
            yield label, run(label, lambda l=label: gsa_emulators.find_linux_game(
                l, snapshot, MAX_TITLE_LEN))
    for label, fn in EXTERNAL_SOURCES:
        yield label, run(label, fn)
    if platform_enabled("Custom"):
        yield "Custom", run("Custom", lambda: find_custom_game(snapshot))


# --- MQTT ---
def gog_game_id(launcher, game_title):
    """The "GOG Game ID" payload value: the running GOG game's product ID when
    the published game is a GOG one, else "None" (which Gaming Status
    ignores)."""
    if launcher != "GOG":
        return "None"
    return GOG_ID_BY_TITLE.get(game_title, "None")


def epic_sandbox_id(launcher, game_title):
    """The "Epic Sandbox ID" payload value: the running game's CatalogNamespace
    when it came from the Epic Games Launcher, else "None". Heroic's list of
    installed games doesn't have it."""
    if launcher != "Epic":
        return "None"
    return EPIC_SANDBOX_BY_TITLE.get(game_title, "None")


def _payload(game_title, launcher, start_time, end_time, profile, running=True):
    """A sensor state. Agent Status tells idle ("Offline" while running) from
    stopped ("Offline" in the last will or on Quit), which nothing reading the
    broker, such as Gaming Status Server, could otherwise tell apart."""
    return {
        "Profile Name": profile,
        "Game Title": game_title,
        "Launcher": launcher,
        "Start Time": start_time,
        "End Time": end_time,
        "Machine": MACHINE_NAME,
        "OS": "Linux",
        "Epic Sandbox ID": epic_sandbox_id(launcher, game_title),
        "GOG Game ID": gog_game_id(launcher, game_title),
        "Console": console_for(launcher, game_title),
        "Agent": SERVER_AGENT,
        "Agent Version": SERVER_AGENT_VERSION or GSA_VERSION,
        "Agent Status": "Running" if running else "Stopped",
    }


def publish_global_state(status, game_title, launcher_name, wait=False):
    global GLOBAL_STATE
    game_title = str(game_title)[:MAX_TITLE_LEN]

    with STATE_LOCK:
        effective_launcher = launcher_name if status == "playing" else "None"
        if (GLOBAL_STATE["game"] == game_title
                and GLOBAL_STATE["status"] == status
                and GLOBAL_STATE["launcher"] == effective_launcher):
            return

        start_time = GLOBAL_STATE["start_time"]
        if status == "playing" and (GLOBAL_STATE["status"] == "idle"
                                    or GLOBAL_STATE["game"] != game_title
                                    or start_time == "None"):
            start_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        end_time = "None"
        if status == "idle":
            end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            start_time = "None"

        GLOBAL_STATE = {
            "status": status,
            "game": game_title,
            "launcher": effective_launcher,
            "start_time": start_time
        }
        payload = _payload(game_title, effective_launcher, start_time, end_time,
                           profile_for_launcher(effective_launcher))

    debug_log(f"Attempting to publish via {link_name()}: {game_title} on {launcher_name}")
    _publish_payload(payload, wait=wait)


def _offline_payload(running=False):
    """Offline. By default the Agent has stopped: its last will, and the final
    state on Quit."""
    return _payload("Offline", "None", "None", "None", profile_for_launcher("None"), running)


def _publish_payload(payload, wait=False):
    if not client:
        return
    try:
        # QoS 1: a retained QoS 0 state message is dropped outright if the
        # link is down, which leaves Home Assistant showing a stale game.
        info = client.publish(get_state_topic(), json.dumps(payload), qos=1, retain=True)
    except Exception as e:
        debug_log(f"{link_name()} publish failed: {e}")
        return
    # publish() only queues the message. A non-zero rc means it was not even
    # handed to the network (usually no connection yet); _on_connect republishes
    # the current state once connected. Delivery is logged by _on_publish.
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        debug_log(f"{link_name()} publish not sent yet ({mqtt.error_string(info.rc)}); "
                  "the current state is re-sent on reconnect.")
        return
    if not wait:
        debug_log(f"{link_name()} publish queued (message {info.mid}).")
        return
    try:
        info.wait_for_publish(timeout=2)
    except Exception as e:
        debug_log(f"{link_name()} publish failed while waiting: {e}")
        return
    if not info.is_published():
        debug_log(f"{link_name()} publish not confirmed within 2s.")


def _on_publish(mqtt_client, userdata, mid, *args):
    # paho 1.6 passes (mid); 2.x adds (reason_code, properties).
    debug_log(f"{link_name()} publish delivered (message {mid}).")


def republish_current_state():
    with STATE_LOCK:
        state = dict(GLOBAL_STATE)
    if state["status"] != "playing":
        _publish_payload(_offline_payload(running=True))
        return
    _publish_payload(_payload(state["game"], state["launcher"], state["start_time"], "None",
                              profile_for_launcher(state["launcher"])))


def _ha_device():
    """The Home Assistant device every entity from this agent belongs to."""
    device_name = CONFIG.get("HA_DEVICE_NAME", "User")
    return {
        "identifiers": [f"gsa_client_{PROFILE_SANITIZED}"],
        # Shown wherever Home Assistant names the device, including the sensor's
        # display name and the Updates list. Entity ids don't depend on it.
        "name": f"Gaming Status Agent ({device_name})",
        "manufacturer": "Gaming Status Agent"
    }


def setup_mqtt_discovery(mqtt_client):
    config_payload = {
        "name": None,
        "has_entity_name": True,
        "default_entity_id": f"sensor.gsa_{PROFILE_SANITIZED}",
        "state_topic": get_state_topic(),
        "value_template": "{{ value_json['Game Title'] }}",
        "json_attributes_topic": get_state_topic(),
        "unique_id": f"gsa_{PROFILE_SANITIZED}",
        "device": _ha_device(),
        "icon": "mdi:controller"
    }
    mqtt_client.publish(get_config_topic(), json.dumps(config_payload), qos=1, retain=True)


# --- UPDATE CHECK ---
# Every release attaches versions.json, {"tag": ..., "windows": ..., "linux": ...}.
# Releases are tagged by date and each agent keeps its own version, so the tag
# alone does not say whether this agent changed.
# GitHub's "latest" is the newest full release, so pre-releases are never offered.
UPDATE_MANIFEST_URL = ("https://github.com/adamjthompson/Gaming-Status-Agent"
                       "/releases/latest/download/versions.json")
RELEASES_URL = "https://github.com/adamjthompson/Gaming-Status-Agent/releases/latest"
RELEASE_TAG_URL = "https://github.com/adamjthompson/Gaming-Status-Agent/releases/tag/{tag}"
UPDATE_PLATFORM_KEY = "linux"
UPDATE_TITLE = "Gaming Status Agent for Linux"
# The version the check compares against. The Steam Deck plugin sets its own,
# with its own manifest, release links, key, and title above.
UPDATE_CURRENT_VERSION = ""
# What the notification for a new version says.
UPDATE_NOTICE = "Version {latest} is available. Open Updates in the tray menu to download it."
UPDATE_CHECK_INTERVAL = 24 * 3600
# The first check waits a minute so it never competes with startup, and a
# failed check is retried at the next wake-up rather than a day later.
UPDATE_FIRST_DELAY = 60
UPDATE_WAKE_INTERVAL = 3600
MAX_MANIFEST_BYTES = 64 * 1024
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
# The tag ends up in a URL, so only plain tag characters are accepted.
RELEASE_TAG_RE = re.compile(r"^[0-9A-Za-z.\-]{1,64}$")

UPDATE_LOCK = threading.Lock()
# What the tray, Home Assistant and diagnostics show. last_check is the last
# successful check, last_attempt the last try; both are wall-clock epochs.
UPDATE_INFO = {"latest": "", "tag": "", "available": False,
               "last_check": 0.0, "last_attempt": 0.0, "error": ""}
update_checker = None
tray_icon = None
# Set by the Steam Deck plugin, which has no tray: called with (message, title)
# instead of a desktop notification. Returns whether it was shown.
NOTIFIER = None


def update_check_enabled():
    return bool(CONFIG.get("CHECK_FOR_UPDATES", True))


def _is_newer(latest, current):
    try:
        return (tuple(int(p) for p in latest.split("."))
                > tuple(int(p) for p in current.split(".")))
    except (AttributeError, ValueError):
        return False


def current_version():
    """The version the update check compares against."""
    return UPDATE_CURRENT_VERSION or GSA_VERSION


def _set_update_info(latest, tag):
    """Record the newest release seen. True if it is newer than this copy."""
    available = _is_newer(latest, current_version())
    with UPDATE_LOCK:
        UPDATE_INFO.update(latest=latest, tag=tag, available=available)
    return available


def release_url():
    with UPDATE_LOCK:
        tag = UPDATE_INFO["tag"]
    return RELEASE_TAG_URL.format(tag=tag) if tag else RELEASES_URL


def load_update_state():
    """Read the saved update state and restore UPDATE_INFO from it."""
    state = {}
    try:
        with open(UPDATE_STATE_FILE, 'r', encoding='utf-8') as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            state = loaded
    except FileNotFoundError:
        pass
    except Exception as e:
        debug_log(f"Could not read update state ({e}); starting fresh.")

    latest, tag = state.get("latest"), state.get("tag")
    if isinstance(latest, str) and VERSION_RE.match(latest):
        _set_update_info(latest, tag if isinstance(tag, str) and RELEASE_TAG_RE.match(tag) else "")
    last = state.get("last_check")
    if isinstance(last, (int, float)):
        with UPDATE_LOCK:
            UPDATE_INFO["last_check"] = float(last)
    return state


def _save_update_state(state):
    tmp_path = UPDATE_STATE_FILE + ".tmp"
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(state, f, indent=4)
        os.replace(tmp_path, UPDATE_STATE_FILE)
    except Exception as e:
        debug_log(f"Could not save update state: {e}")
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def fetch_latest_version():
    """(version, tag) of this agent in the latest release. Raises on any problem."""
    # Only the app version goes out, in the User-Agent; nothing about the user.
    req = urllib.request.Request(
        UPDATE_MANIFEST_URL,
        headers={'User-Agent': f'Gaming-Status-Agent/{current_version()}'}
    )
    # The Steam Deck plugin's Python may not find the system's certificates.
    with urllib.request.urlopen(req, timeout=10,
                                context=gsa_server.ssl_context()) as response:
        content = response.read(MAX_MANIFEST_BYTES + 1)
    if len(content) > MAX_MANIFEST_BYTES:
        raise ValueError("versions.json exceeds size limit")
    # utf-8-sig: a BOM written by the release workflow must not break the parse.
    manifest = json.loads(content.decode('utf-8-sig'))
    if not isinstance(manifest, dict):
        raise ValueError("versions.json is not an object")
    latest = manifest.get(UPDATE_PLATFORM_KEY)
    if not isinstance(latest, str) or not VERSION_RE.match(latest):
        raise ValueError(f"versions.json has no valid {UPDATE_PLATFORM_KEY!r} version: {latest!r}")
    tag = manifest.get("tag")
    return latest, (tag if isinstance(tag, str) and RELEASE_TAG_RE.match(tag) else "")


def get_update_config_topic():
    return f"homeassistant/update/gsa_{PROFILE_SANITIZED}/config"


def get_update_state_topic():
    return f"homeassistant/update/gsa_{PROFILE_SANITIZED}/state"


def _update_state_payload():
    payload = {"installed_version": current_version(), "title": UPDATE_TITLE}
    with UPDATE_LOCK:
        latest = UPDATE_INFO["latest"]
    # Until a check succeeds Home Assistant shows "unknown", rather than
    # claiming this copy is up to date.
    if latest:
        payload["latest_version"] = latest
        payload["release_url"] = release_url()
    return payload


def setup_update_discovery(mqtt_client):
    """Publish the Home Assistant update entity, or remove it while the check is off.

    It sits on the same device as the sensor. There is no command topic, so
    Home Assistant offers no Install button, only the release link.
    """
    if not update_check_enabled():
        # An empty retained config removes the entity; clear its state too.
        mqtt_client.publish(get_update_config_topic(), "", qos=1, retain=True)
        mqtt_client.publish(get_update_state_topic(), "", qos=1, retain=True)
        return
    config_payload = {
        "name": None,
        "has_entity_name": True,
        "default_entity_id": f"update.gsa_{PROFILE_SANITIZED}",
        "state_topic": get_update_state_topic(),
        "unique_id": f"gsa_{PROFILE_SANITIZED}_update",
        "device": _ha_device(),
    }
    mqtt_client.publish(get_update_config_topic(), json.dumps(config_payload), qos=1, retain=True)
    mqtt_client.publish(get_update_state_topic(), json.dumps(_update_state_payload()),
                        qos=1, retain=True)


def _publish_retained(topic, data):
    """Publish a retained message if a client exists; never raises."""
    mqtt_client = client
    if not mqtt_client:
        return False
    try:
        info = mqtt_client.publish(topic, data, qos=1, retain=True)
        return info.rc == mqtt.MQTT_ERR_SUCCESS
    except Exception as e:
        debug_log(f"{link_name()} publish to {topic} failed: {e}")
        return False


def refresh_tray_menu():
    icon = tray_icon
    if icon:
        try:
            icon.update_menu()
        except Exception as e:
            debug_log(f"Could not refresh the tray menu: {e}")


def notify(message, title="Gaming Status Agent"):
    """Show a desktop notification, or hand it to NOTIFIER. True if it was
    shown."""
    if NOTIFIER is not None:
        try:
            return bool(NOTIFIER(message, title))
        except Exception as e:
            debug_log(f"Could not show a notification: {e}")
            return False
    icon = tray_icon
    # Some pystray backends (plain X11 tray) cannot show notifications.
    if not icon or not getattr(icon, "HAS_NOTIFICATION", False):
        return False
    try:
        icon.notify(message, title)
        return True
    except Exception as e:
        debug_log(f"Could not show a notification: {e}")
        return False


def notify_update(latest):
    return notify(UPDATE_NOTICE.format(latest=latest), f"{UPDATE_TITLE} update")


class UpdateChecker(threading.Thread):
    """Checks for a newer release once a day, for as long as the app runs.

    Started once at launch, not by start_services(): every Save & Apply
    restarts the services, and that must not re-check or re-notify. The last
    check time is saved, so restarts and sleep don't move the daily schedule.
    """

    def __init__(self):
        super().__init__(daemon=True, name="UpdateChecker")
        self._wake = threading.Event()
        self._stopping = False
        self._force = False
        self.state = load_update_state()

    def stop(self):
        self._stopping = True
        self._wake.set()

    def wake(self):
        """Look again now; a check still only runs if one is due."""
        self._wake.set()

    def check_now(self):
        """Check straight away, whatever the schedule or the daily setting,
        and say what was found."""
        self._force = True
        self._wake.set()

    def _sleep(self, seconds):
        self._wake.wait(seconds)
        self._wake.clear()
        return not self._stopping

    def run(self):
        if UPDATE_INFO["available"]:
            refresh_tray_menu()
        if not self._sleep(UPDATE_FIRST_DELAY):
            return
        while True:
            force, self._force = self._force, False
            try:
                self.check_if_due(force)
            except Exception as e:
                debug_log(f"Update check failed: {e}")
            if not self._sleep(UPDATE_WAKE_INTERVAL):
                return

    def check_if_due(self, force=False):
        now = time.time()
        if not force:
            if not update_check_enabled():
                return
            last = self.state.get("last_check")
            # A last check in the future means the clock moved back; check now.
            if isinstance(last, (int, float)) and 0 <= now - last < UPDATE_CHECK_INTERVAL:
                return
        with UPDATE_LOCK:
            UPDATE_INFO["last_attempt"] = now
        try:
            latest, tag = fetch_latest_version()
        except Exception as e:
            with UPDATE_LOCK:
                UPDATE_INFO["error"] = str(e)[:200]
            debug_log(f"Update check failed, retrying within the hour: {e}")
            if force:
                notify(f"Couldn't check for updates: {e}")
            return

        available = _set_update_info(latest, tag)
        with UPDATE_LOCK:
            UPDATE_INFO.update(error="", last_check=now)
        self.state.update(last_check=now, latest=latest, tag=tag)
        if available:
            debug_log(f"Update available: {latest} (this is {current_version()}). {release_url()}")
        else:
            debug_log(f"Update check: {current_version()} is current (latest release has {latest}).")

        # With the check off, the Home Assistant entity has been removed.
        if update_check_enabled():
            _publish_retained(get_update_state_topic(), json.dumps(_update_state_payload()))
        refresh_tray_menu()
        if available:
            # One notification per new version, not one a day; Check Now always
            # answers.
            if force or self.state.get("notified") != latest:
                if notify_update(latest):
                    self.state["notified"] = latest
        elif force:
            notify(f"Gaming Status Agent {GSA_VERSION} is up to date.")
        _save_update_state(self.state)


def toggle_update_check(icon, item):
    CONFIG["CHECK_FOR_UPDATES"] = not update_check_enabled()
    save_config()
    debug_log(f"Check for updates {'on' if update_check_enabled() else 'off'}.")
    mqtt_client = client
    if mqtt_client:
        try:
            setup_update_discovery(mqtt_client)
        except Exception as e:
            debug_log(f"Could not update the Home Assistant update entity: {e}")
    refresh_tray_menu()
    if update_checker:
        update_checker.wake()


def update_check_checked(item=None):
    return update_check_enabled()


def check_updates_now(icon, item):
    if update_checker:
        update_checker.check_now()


def update_menu_visible(item=None):
    with UPDATE_LOCK:
        return UPDATE_INFO["available"]


def update_menu_text(item=None):
    with UPDATE_LOCK:
        latest = UPDATE_INFO["latest"]
    return f"Download Update {latest}"


def update_status_text(item=None):
    """The greyed-out first line of the Updates menu."""
    with UPDATE_LOCK:
        info = dict(UPDATE_INFO)
    if info.get("installing"):
        return f"Installing version {info['latest']}..."
    if info["available"]:
        return f"Version {GSA_VERSION} ({info['latest']} available)"
    if info["last_check"]:
        return f"Version {GSA_VERSION} (up to date)"
    return f"Version {GSA_VERSION}"


def _menu_noop(icon, item):
    pass


def open_release_page(icon, item):
    try:
        webbrowser.open(release_url())
    except Exception as e:
        debug_log(f"Could not open the release page: {e}")


def _build_mqtt_client():
    """paho-mqtt 2.x requires an explicit callback API version; 1.6 rejects it."""
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        return mqtt.Client()


def _rc_is_success(rc):
    return getattr(rc, 'value', rc) == 0


def using_server():
    """Whether Home Assistant is reached through a Gaming Status Server
    rather than the MQTT broker."""
    return CONFIG.get("CONNECTION") == "server"


def link_name():
    """What the agent reports through, for log messages."""
    return "Gaming Status Server" if using_server() else "MQTT"


def _connected_address(mqtt_client):
    """The address the agent is connected to: for a Gaming Status Server,
    the address at home or the public one, whichever answered."""
    if not using_server():
        return CONFIG.get("MQTT_BROKER")
    if getattr(mqtt_client, "address", "") == "home" and CONFIG.get("SERVER_HOME_URL"):
        return f"{CONFIG.get('SERVER_HOME_URL')} (address at home)"
    return CONFIG.get("SERVER_URL")


# The broker's answers that mean the login is wrong, as paho 2.x and 1.6 number
# them.
LOGIN_REFUSED = {134: "bad username or password", 135: "not authorized",
                 4: "bad username or password", 5: "not authorized"}
LOGIN_REFUSED_NOTICE = ("Your MQTT broker refused the login. Try re-entering the username "
                        "and password in Connection Settings.")
# How long the login must be refused before the notification. Right after a
# start, only long enough for the tray icon to appear. A login that has worked
# gets longer, as a broker can refuse it while Home Assistant restarts.
REFUSED_GRACE = 5
REFUSED_GRACE_ONCE_WORKED = 300
# Why the broker last refused the connection (empty once connected), when it
# began refusing the login, and whether the user was told.
REFUSAL = {"reason": "", "since": None, "worked": False, "notified": False}


def _reset_refusal(worked=False):
    REFUSAL.update(reason="", since=None, worked=worked, notified=False)


def _note_refusal(rc):
    """Keep the broker's reason for diagnostics, and say once that the login
    was refused: paho keeps retrying, but only the user can correct it."""
    why = LOGIN_REFUSED.get(getattr(rc, 'value', rc))
    if not why:
        REFUSAL.update(reason=f"the broker refused the connection: {rc}", since=None)
        return
    REFUSAL["reason"] = f"the broker refused the login: {why}"
    now = time.monotonic()
    if REFUSAL["since"] is None:
        REFUSAL["since"] = now
    grace = REFUSED_GRACE_ONCE_WORKED if REFUSAL["worked"] else REFUSED_GRACE
    if not REFUSAL["notified"] and now - REFUSAL["since"] >= grace:
        REFUSAL["notified"] = notify(LOGIN_REFUSED_NOTICE)


def _on_connect(mqtt_client, userdata, *args):
    # paho 1.6 passes (flags, rc); 2.x passes (flags, reason_code, properties).
    # The Gaming Status Server client passes them as paho 2.x does.
    rc = args[1] if len(args) >= 2 else None
    if _rc_is_success(rc):
        debug_log(f"Connected successfully to {_connected_address(mqtt_client)}")
        _reset_refusal(worked=True)
        try:
            setup_mqtt_discovery(mqtt_client)
            setup_update_discovery(mqtt_client)
            subscribe_diagnostics_request(mqtt_client)
            republish_current_state()
        except Exception as e:
            debug_log(f"Post-connect publish failed: {e}")
    else:
        debug_log(f"{link_name()} connection refused: {rc}"
                  + ("" if using_server() else " (check credentials/TLS)"))
        if not using_server():
            _note_refusal(rc)


def _on_disconnect(mqtt_client, userdata, *args):
    rc = args[1] if len(args) >= 2 else (args[0] if args else None)
    # The Gaming Status Server client logs its own disconnects, with the reason.
    if not _rc_is_success(rc) and not using_server():
        debug_log(f"MQTT connection lost ({rc}); retrying automatically.")


# --- REMOTE DIAGNOSTICS ---
# Gaming Status Server's web UI can ask for the Run Diagnostics report. The
# request and the reply use this agent's own topics, so they work over MQTT and
# through a Gaming Status Server alike, and neither is retained.
DIAGNOSTICS_MAX_BYTES = 256 * 1024
DIAGNOSTICS_COOLDOWN = 30
DIAGNOSTICS_ID_RE = re.compile(r"^[0-9a-f]{8,64}$")
DIAGNOSTICS_LOCK = threading.Lock()
DIAGNOSTICS_STATE = {"running": False, "last": 0.0}
# Set by the Steam Deck plugin to add its own lines; build_diagnostic_report
# otherwise.
DIAGNOSTIC_REPORT = None


def diagnostics_allowed():
    return bool(CONFIG.get("ALLOW_DIAGNOSTICS", True))


def get_diagnostics_request_topic():
    return f"gaming_status_agent/{PROFILE_SANITIZED}/diagnostics/request"


def get_diagnostics_reply_topic():
    return f"gaming_status_agent/{PROFILE_SANITIZED}/diagnostics"


def shorten_report(report):
    """At most DIAGNOSTICS_MAX_BYTES of UTF-8, marked when shortened."""
    data = report.encode("utf-8")
    if len(data) <= DIAGNOSTICS_MAX_BYTES:
        return report
    note = "\n[report shortened]"
    keep = DIAGNOSTICS_MAX_BYTES - len(note.encode("utf-8"))
    return data[:keep].decode("utf-8", "ignore") + note


def _send_diagnostics_reply(request_id, **fields):
    mqtt_client = client
    if not mqtt_client:
        return
    try:
        mqtt_client.publish(get_diagnostics_reply_topic(), json.dumps({"id": request_id, **fields}),
                            qos=1, retain=False)
    except Exception as e:
        debug_log(f"Could not send the diagnostics report: {e}")


def _build_diagnostics_reply(request_id):
    try:
        report = (DIAGNOSTIC_REPORT or build_diagnostic_report)()
    except Exception as e:
        report = mask_home(f"Diagnostics failed: {e}")
    finally:
        with DIAGNOSTICS_LOCK:
            DIAGNOSTICS_STATE.update(running=False, last=time.time())
    _send_diagnostics_reply(request_id, report=shorten_report(str(report)))
    debug_log("Diagnostics report sent.")


def _on_diagnostics_request(mqtt_client, userdata, message):
    """A request from Gaming Status Server. Runs on the network thread, so the
    report is built on a thread of its own."""
    try:
        if message.retain:
            # A stored request is a leftover, not someone asking now.
            return
        try:
            request = json.loads(message.payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return
        request_id = request.get("id") if isinstance(request, dict) else None
        if not isinstance(request_id, str) or not DIAGNOSTICS_ID_RE.match(request_id):
            return
        debug_log("Diagnostics requested from Home Assistant.")
        if not diagnostics_allowed():
            debug_log("Not sent: Allow Remote Diagnostics is off.")
            _send_diagnostics_reply(request_id, error="turned_off")
            return
        with DIAGNOSTICS_LOCK:
            busy = (DIAGNOSTICS_STATE["running"]
                    or 0 <= time.time() - DIAGNOSTICS_STATE["last"] < DIAGNOSTICS_COOLDOWN)
            if not busy:
                DIAGNOSTICS_STATE["running"] = True
        if busy:
            _send_diagnostics_reply(request_id, error="busy")
            return
        threading.Thread(target=_build_diagnostics_reply, args=(request_id,), daemon=True,
                         name="RemoteDiagnostics").start()
    except Exception as e:
        debug_log(f"Could not handle the diagnostics request: {e}")


def subscribe_diagnostics_request(mqtt_client):
    """Asked again after every connect, as subscriptions don't carry over."""
    topic = get_diagnostics_request_topic()
    mqtt_client.message_callback_add(topic, _on_diagnostics_request)
    mqtt_client.subscribe(topic, qos=1)


def toggle_diagnostics(icon, item):
    CONFIG["ALLOW_DIAGNOSTICS"] = not diagnostics_allowed()
    save_config()
    debug_log(f"Allow Remote Diagnostics {'on' if diagnostics_allowed() else 'off'}.")
    refresh_tray_menu()


def diagnostics_checked(item=None):
    return diagnostics_allowed()


# --- POLLER ---
class GamePoller(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop_event = threading.Event()
        self.last_desired = None
        self.pending_state = None
        self.pending_ticks = 0

    def stop(self):
        self.stop_event.set()

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.poll_once()
            except Exception as e:
                debug_log(f"Poller iteration failed: {e}")
            self.stop_event.wait(CONFIG.get("POLL_INTERVAL", 5))

    def poll_once(self):
        desired = ("idle", "Offline", "None")
        for label, title in iter_sources(snapshot_processes()):
            if title:
                desired = ("playing", title, label)
                break

        if desired != self.last_desired:
            self.last_desired = desired
            debug_log(f"Poller state: {desired[1]} on {desired[2]}" if desired[0] == "playing"
                      else "Poller state: no game running.")

        # A new state must hold for SETTLE_TICKS polls before it is published,
        # so a launcher briefly naming the wrong game never reaches HA.
        if desired == self.pending_state:
            self.pending_ticks += 1
        else:
            self.pending_state = desired
            self.pending_ticks = 1
        if self.pending_ticks >= SETTLE_TICKS:
            publish_global_state(*desired)


# --- SERVICES ---
# Set by stop_services() so a keyring wait from the previous run gives up
# instead of connecting a client nobody will stop.
SERVICES_STOP = threading.Event()
# Serialises creating the MQTT client (possibly from the keyring wait) against
# stop_services() taking it down.
CLIENT_LOCK = threading.Lock()


def stop_services():
    global client, poller
    debug_log("Stopping all background services...")
    SERVICES_STOP.set()
    if poller:
        poller.stop()
        poller.join(timeout=2)
        poller = None
    with CLIENT_LOCK:
        old_client, client = client, None
    if old_client:
        try:
            # client is already None, so this only resets the state to idle,
            # and the old client sends the final, stopped state directly. It
            # goes out even when the Agent was already idle.
            publish_global_state("idle", "Offline", "None")
            old_client.publish(get_state_topic(), json.dumps(_offline_payload()),
                               qos=1, retain=True).wait_for_publish(timeout=2)
        except Exception as e:
            debug_log(f"Could not send the stopped state via {link_name()}: {e}")
        # Even when that fails, as it does while not connected: otherwise the
        # old client keeps connecting with the settings it was started with.
        try:
            old_client.loop_stop()
            old_client.disconnect()
        except Exception as e:
            debug_log(f"Error during {link_name()} shutdown: {e}")


def scan_installed_games():
    global STEAM_BY_APPID
    STEAM_BY_APPID = get_steam_mapping() if platform_enabled("Steam") else {}
    STEAM_MISSES.clear()
    # Forget the last signature so a restart (e.g. a platform switched on)
    # always rereads Heroic's lists.
    _HEROIC_SIGNATURE[0] = None
    refresh_heroic_games()


def start_services():
    global poller, CONFIG, PROFILE_SANITIZED, SERVICES_STOP
    debug_log("Starting Gaming Status Agent services...")
    _reset_refusal()

    CONFIG = load_config()
    PROFILE_SANITIZED = sanitize_topic_part(CONFIG.get("HA_DEVICE_NAME", "User"))
    disabled = [name for name in PLATFORM_ORDER if not platform_enabled(name)]
    if disabled:
        debug_log(f"Platforms switched off: {', '.join(disabled)}")

    SERVICES_STOP = threading.Event()
    if CONFIG.get(KEYRING_PENDING) and not using_server():
        # Connecting without the password would be refused, and would never be
        # retried with it, so the connection waits until the keyring answers.
        threading.Thread(target=_await_keyring_then_connect, args=(SERVICES_STOP,),
                         daemon=True).start()
    else:
        _connect_mqtt(SERVICES_STOP)

    scan_installed_games()
    poller = GamePoller()
    poller.start()
    debug_log("Game poller started successfully")


def _await_keyring_then_connect(stop_event):
    debug_log(f"MQTT password is in the keyring, which is not available yet; "
              f"retrying every {KEYRING_RETRY_SECONDS}s before connecting.")
    while not stop_event.wait(KEYRING_RETRY_SECONDS):
        password = decrypt_secret(KEYRING_MARKER, rediscover=True)
        if password is not None:
            CONFIG["MQTT_PASS"] = password
            CONFIG.pop(KEYRING_PENDING, None)
            debug_log("MQTT password read from the keyring; connecting.")
            _connect_mqtt(stop_event)
            return


def _connect_mqtt(stop_event):
    global client
    with CLIENT_LOCK:
        if stop_event.is_set():
            return
        if using_server():
            new_client = _build_server_client()
            if new_client:
                client = new_client
                new_client.loop_start()
            return
        new_client = _build_mqtt_client()
        if _configure_and_connect(new_client):
            client = new_client


def _on_server_status(text, stopped):
    """The Gaming Status Server client stopped retrying: say so once, since
    nothing will be reported until the user acts."""
    if stopped:
        notify(f"Not connected to the Gaming Status Server. {text}")


def _build_server_client():
    """A Gaming Status Server client in place of paho's, or None (with
    MQTT_SETUP_ERROR saying why) if it can't connect as configured.

    The client stands in for paho's (see gsa_server.py), so discovery, state,
    and the update entity go out exactly as they do over MQTT.
    """
    global MQTT_SETUP_ERROR
    MQTT_SETUP_ERROR = ""
    if not (CONFIG.get("SERVER_URL") and CONFIG.get("SERVER_TOKEN")):
        MQTT_SETUP_ERROR = ("Not paired with a Gaming Status Server. Pair with an invite, "
                            "or connect to your MQTT broker instead.")
    elif CONFIG.get("SERVER_PROFILE") and CONFIG["SERVER_PROFILE"] != PROFILE_SANITIZED:
        # The server only accepts the topics of the name it was paired with.
        MQTT_SETUP_ERROR = (f"This device was paired as \"{CONFIG['SERVER_PROFILE']}\", but its "
                            f"device name is now \"{PROFILE_SANITIZED}\". Change the name back, "
                            f"or pair again with a new invite.")
    elif gsa_server.WEBSOCKETS_ERROR:
        MQTT_SETUP_ERROR = (f"Can't connect to the Gaming Status Server: {gsa_server.WEBSOCKETS_ERROR} "
                            f"Install it with: python3 -m pip install --user \"websockets>=14\"")
    if MQTT_SETUP_ERROR:
        debug_log(MQTT_SETUP_ERROR)
        return None
    server_client = gsa_server.ServerClient(
        CONFIG["SERVER_URL"], CONFIG["SERVER_TOKEN"], home=CONFIG.get("SERVER_HOME_URL", ""),
        agent=SERVER_AGENT, version=SERVER_AGENT_VERSION or GSA_VERSION, log=debug_log,
        on_status=_on_server_status)
    server_client.on_connect = _on_connect
    server_client.on_disconnect = _on_disconnect
    server_client.on_publish = _on_publish
    # The server publishes this if the connection drops, as the broker would.
    server_client.will_set(get_state_topic(), json.dumps(_offline_payload()), qos=1, retain=True)
    return server_client


def pair_with_server(link_or_server, code=""):
    """Pair with an invite and save the pairing, switching to the server.

    Returns the server's answer (see gsa_server.pair); raises
    gsa_server.PairingError with a message for the user. Takes effect on
    the next start (restart_services()).
    """
    server, invite_code = gsa_server.parse_invite(link_or_server, code)
    name = CONFIG.get("HA_DEVICE_NAME") or DEFAULT_CONFIG["HA_DEVICE_NAME"]
    paired = gsa_server.pair(server, invite_code, name, sanitize_topic_part(name),
                             SERVER_AGENT, SERVER_AGENT_VERSION or GSA_VERSION)
    CONFIG.update({"SERVER_URL": paired["server"], "SERVER_TOKEN": paired["token"],
                   "SERVER_LABEL": paired["label"], "SERVER_PROFILE": paired["profile"],
                   "CONNECTION": "server"})
    debug_log(f"Paired with {paired['server']} as {paired['label']!r} ({paired['profile']}).")
    if not save_config():
        raise gsa_server.PairingError(f"Paired, but the pairing couldn't be saved. See {DEBUG_LOG_FILE}.")
    return paired


def forget_server_pairing():
    """Remove the pairing and go back to the MQTT broker."""
    for key in SERVER_PAIRING_KEYS:
        CONFIG[key] = ""
    CONFIG["CONNECTION"] = "mqtt"
    return save_config()


def connection_status():
    """One line for diagnostics and the Steam Deck panel: connected or why not."""
    if MQTT_SETUP_ERROR:
        return MQTT_SETUP_ERROR
    if isinstance(client, gsa_server.ServerClient):
        return client.status
    if client and client.is_connected():
        return "connected"
    return f"not connected ({REFUSAL['reason']})" if REFUSAL["reason"] else "not connected"


# Why MQTT is not connecting, for diagnostics. Empty when nothing is wrong.
MQTT_SETUP_ERROR = ""


LOCAL_BROKERS = ("localhost", "127.0.0.1", "::1")


def plaintext_login_warning():
    """A warning when the MQTT login would cross the network unencrypted
    (a username and password set, TLS off, a broker on another machine)."""
    if using_server():
        if str(CONFIG.get("SERVER_URL", "")).startswith("http://"):
            return ("The server address isn't https, so this device's pairing key is "
                    "sent unencrypted.")
        return ""
    broker = str(CONFIG.get("MQTT_BROKER", "")).strip().lower()
    if (CONFIG.get("MQTT_USER") and CONFIG.get("MQTT_PASS") and not CONFIG.get("MQTT_TLS")
            and broker and broker not in LOCAL_BROKERS):
        return ("TLS is off, so the MQTT password is sent unencrypted to the broker. "
                "Turn on TLS in Connection Settings if your broker supports it (usually port 8883).")
    return ""


def _configure_and_connect(client):
    """Set up and start the client. False if it must not connect at all."""
    global MQTT_SETUP_ERROR
    MQTT_SETUP_ERROR = ""
    client.on_connect = _on_connect
    client.on_disconnect = _on_disconnect
    client.on_publish = _on_publish

    user = CONFIG.get("MQTT_USER", "")
    password = CONFIG.get("MQTT_PASS", "")
    if user and password:
        client.username_pw_set(user, password)
    warning = plaintext_login_warning()
    if warning:
        debug_log(f"MQTT: {warning}")

    if CONFIG.get("MQTT_TLS"):
        try:
            ca_cert = CONFIG.get("MQTT_CA_CERT", "").strip()
            if ca_cert:
                client.tls_set(ca_certs=ca_cert)
            else:
                client.tls_set_context(gsa_server.ssl_context())
            debug_log("MQTT TLS enabled.")
        except Exception as e:
            # Connecting anyway would send the login unencrypted to a broker
            # the user asked to reach over TLS.
            MQTT_SETUP_ERROR = f"TLS setup failed, not connecting: {e}"
            debug_log(f"MQTT {MQTT_SETUP_ERROR}. Fix the CA certificate or turn TLS off.")
            return False

    # If this machine sleeps or crashes, the broker publishes Offline for us.
    try:
        client.will_set(get_state_topic(), json.dumps(_offline_payload()), qos=1, retain=True)
    except Exception as e:
        debug_log(f"Could not set MQTT last will: {e}")

    try:
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        client.connect_async(CONFIG.get("MQTT_BROKER", "localhost"),
                             CONFIG.get("MQTT_PORT", 1883), 60)
        client.loop_start()
    except Exception as e:
        debug_log(f"MQTT setup failed (check IP/Port): {e}")
    return True


RESTART_LOCK = threading.Lock()


def restart_services():
    def worker():
        with RESTART_LOCK:
            try:
                stop_services()
                start_services()
            except Exception as e:
                debug_log(f"Restart failed: {e}")
    threading.Thread(target=worker, daemon=True).start()


# --- DIAGNOSTICS ---
def connection_lines():
    if not using_server():
        return [f"Broker: {CONFIG.get('MQTT_BROKER')}:{CONFIG.get('MQTT_PORT')}"
                f"{' (TLS)' if CONFIG.get('MQTT_TLS') else ''}",
                f"MQTT: {connection_status()}"]
    lines = ["Connection: Gaming Status Server",
             f"  server: {CONFIG.get('SERVER_URL') or '(not paired)'}",
             f"  address at home: {CONFIG.get('SERVER_HOME_URL') or '(none)'}"]
    if CONFIG.get("SERVER_TOKEN"):
        lines.append(f"  paired as: {CONFIG.get('SERVER_LABEL', '')} "
                     f"(reports as {CONFIG.get('SERVER_PROFILE', '')})")
    lines.append(f"  status: {connection_status()}")
    if isinstance(client, gsa_server.ServerClient) and client.server_version:
        lines.append(f"  server version: {client.server_version}")
    return lines


def mask_home(text):
    """Text with the user's home folder (and so their user name) replaced by ~,
    for the shareable diagnostics report."""
    # Some distributions make /home a link to /var/home.
    for folder in {HOME, os.path.realpath(HOME)}:
        parts = [part for part in folder.split("/") if part]
        if not parts:
            continue
        # Either slash, as Wine's paths have, but not a folder that only starts
        # with the same name, or one inside another folder.
        pattern = "".join(r"[\\/]+" + re.escape(part) for part in parts)
        text = re.sub(rf"(?<![\w.~\\/-]){pattern}(?![\w$@+&~-]|\.\w)", "~", text)
    return text


def build_diagnostic_report():
    out = [f"Gaming Status Agent for Linux {GSA_VERSION}",
           f"Config: {CONFIG_FILE}",
           f"Device: {CONFIG.get('HA_DEVICE_NAME')}  ->  sensor.gsa_{PROFILE_SANITIZED}",
           f"Machine: {MACHINE_NAME}",
           *connection_lines(),
           f"Session: {os.environ.get('XDG_SESSION_TYPE') or 'unknown'}",
           ""]
    warning = plaintext_login_warning()
    if warning:
        out[-1:-1] = [f"Warning: {warning}"]

    with UPDATE_LOCK:
        info = dict(UPDATE_INFO)

    def when(epoch):
        return datetime.fromtimestamp(epoch).strftime('%Y-%m-%d %H:%M:%S') if epoch else "never"

    out.append(f"Remote diagnostics: {'allowed' if diagnostics_allowed() else 'off'}")
    out.append(f"Updates: checking {'on' if update_check_enabled() else 'off'}, "
               f"last check {when(info['last_check'])}")
    if info["latest"]:
        verdict = "update available" if info["available"] else "up to date"
        out.append(f"  latest release: {info['latest']} ({verdict})")
    if info["error"]:
        out.append(f"  last error: {info['error']} ({when(info['last_attempt'])})")
    out.append("")

    out.append("Platforms:")
    for name in PLATFORM_ORDER:
        out.append(f"  {name}: {'on' if platform_enabled(name) else 'off'}")
    out.append("")

    out.append(f"Steam root: {STEAM_SCAN_INFO['root'] or 'not found'}")
    for lib in STEAM_SCAN_INFO["libraries"]:
        out.append(f"  library: {lib}")
    out.append(f"  games named: {STEAM_SCAN_INFO['games']}")
    out.append(f"Heroic config: {HEROIC_SCAN_INFO['root'] or 'not found'}")
    out.append(f"  installed: Epic {HEROIC_SCAN_INFO['Epic']}, GOG {HEROIC_SCAN_INFO['GOG']}, "
               f"Amazon {HEROIC_SCAN_INFO['Amazon Games']}")

    snapshot = snapshot_processes()
    if platform_enabled("Epic"):
        find_epic_game(snapshot)
        out.append(f"Epic Games Launcher: {', '.join(EPIC_INSTALLS.found()) or 'not found'}")
        out.append(f"  installed: {len(EPIC_INSTALLS.games)}")
        for folder, title, _ in EPIC_INSTALLS.games[:15]:
            out.append(f"    {title}  ({folder})")
    running = {LAUNCHER_PROCESSES[i["name"]] for i in snapshot.values()
               if i["name"] in LAUNCHER_PROCESSES}
    running.update(label for label in gsa_emulators.LINUX_EMULATORS
                   if any(gsa_emulators.is_linux_emulator(label, i["name"], i["cmdline"], i["exe"])
                          for i in snapshot.values()))
    running = sorted(running, key=str.lower)
    out.append(f"Launchers running: {', '.join(running) or 'none'}")

    reapers = [steam_appid_from_cmdline(i["cmdline"]) for i in snapshot.values()]
    reapers = [a for a in reapers if a]
    if reapers:
        out.append(f"Steam AppIds running: {', '.join(sorted(set(reapers)))}")

    if CONFIG.get(KEYRING_PENDING) and not using_server():
        out.append(f"MQTT password: waiting for the keyring (retrying every {KEYRING_RETRY_SECONDS}s)")
    for label, emu in PINE_EMULATORS.items():
        if platform_enabled(label):
            sockets = pine_socket_paths(label)
            out.append(f"{label} PINE sockets: " + (", ".join(sockets) if sockets else
                       f"none. {emu['setup']} Restart {label} after switching it on."))
    if platform_enabled("RetroArch"):
        port = retroarch_port()
        if not retroarch_running(snapshot):
            out.append(f"RetroArch network commands (UDP {port}): RetroArch isn't running")
        else:
            try:
                status = retroarch_query(port)
            except (OSError, ValueError) as e:
                out.append(f"RetroArch network commands (UDP {port}): no answer ({e}). "
                           f"{RETROARCH_SETUP} Restart RetroArch after switching them on.")
            else:
                if status:
                    state, system_id, content = status
                    out.append(f"RetroArch network commands (UDP {port}): {state.lower()} "
                               f"{content!r} on core system {system_id!r} -> "
                               f"{clean_rom_title(content)!r}, console "
                               f"{retroarch_console(system_id) or 'unknown'}")
                else:
                    out.append(f"RetroArch network commands (UDP {port}): answering, no game loaded")
    if platform_enabled("Custom"):
        titles = get_window_titles()
        out.append("Window-title rules: " + ("available (wmctrl)" if titles is not None else
                   "unavailable (needs X11 and wmctrl); process-name rules still work"))
    out.append("")

    out.append("Detection, in priority order:")
    winner = None
    for label, title in resolve_sources(snapshot):
        out.append(f"  {label}: {title or '-'}")
        if title and not winner:
            winner = (title, label)
    out.append("")
    out.append(f"Would publish: {winner[0]} on {winner[1]}" if winner else
               "Would publish: Offline (no game detected)")
    with STATE_LOCK:
        out.append(f"Currently published: {GLOBAL_STATE['game']} on {GLOBAL_STATE['launcher']}")
    return mask_home("\n".join(out))


# --- AUTOSTART ---
def startup_command():
    return f'"{sys.executable}" "{os.path.abspath(__file__)}"'


def startup_enabled(item=None):
    return os.path.exists(AUTOSTART_FILE)


def set_startup(enabled):
    try:
        if enabled:
            os.makedirs(os.path.dirname(AUTOSTART_FILE), exist_ok=True)
            with open(AUTOSTART_FILE, 'w', encoding='utf-8') as f:
                f.write("[Desktop Entry]\nType=Application\nName=Gaming Status Agent\n"
                        f"Exec={startup_command()}\nX-GNOME-Autostart-enabled=true\n"
                        "NoDisplay=false\nTerminal=false\n")
        elif os.path.exists(AUTOSTART_FILE):
            os.remove(AUTOSTART_FILE)
        return True
    except Exception as e:
        debug_log(f"Could not update autostart: {e}")
        return False


# --- GUI & TRAY ---
def _gui():
    """Imported lazily so --headless and --diagnose need neither Tk nor a display."""
    import tkinter as tk
    from tkinter import messagebox, ttk, scrolledtext
    return tk, messagebox, ttk, scrolledtext


def _focus_existing(name):
    tk = _gui()[0]
    win = OPEN_WINDOWS.get(name)
    try:
        if win is not None and win.winfo_exists():
            win.lift()
            win.focus_force()
            return True
    except tk.TclError:
        pass
    OPEN_WINDOWS.pop(name, None)
    return False


def _make_settings_window(key, title):
    tk = _gui()[0]
    win = tk.Toplevel(ROOT)
    OPEN_WINDOWS[key] = win
    win.title(title)
    win.resizable(False, False)
    win.protocol("WM_DELETE_WINDOW", lambda: (OPEN_WINDOWS.pop(key, None), win.destroy()))
    return win


def _add_entry_rows(win, fields, row=0, widgets=None):
    """Label and entry rows for CONFIG keys. Each entry is added to widgets,
    if given, so a caller can switch a group of them on and off."""
    tk = _gui()[0]
    vars_dict = {}
    for key, label_text in fields:
        tk.Label(win, text=label_text).grid(row=row, column=0, padx=15, pady=8, sticky="e")
        var = tk.StringVar(value=str(CONFIG.get(key, "")))
        vars_dict[key] = var
        entry = tk.Entry(win, textvariable=var, width=32)
        if "PASS" in key:
            entry.config(show="*")
        entry.grid(row=row, column=1, padx=10, pady=8, sticky="w")
        if widgets is not None:
            widgets.append(entry)
        row += 1
    return vars_dict, row


def _finish_settings_window(win, row, on_save):
    """Add the Save button. No size is ever set on these windows: Tk fits each
    one to its contents, so none has dead space or a cut-off button however
    many rows it holds."""
    tk = _gui()[0]
    tk.Button(win, text="Save & Apply", command=on_save, width=20).grid(
        row=row, column=0, columnspan=2, padx=15, pady=15)
    win.focus_force()


def _save_and_close(key, win):
    messagebox = _gui()[1]
    if not save_config():
        messagebox.showerror("Error", f"Could not save settings. See {DEBUG_LOG_FILE}.", parent=win)
        return
    OPEN_WINDOWS.pop(key, None)
    win.destroy()
    restart_services()


MQTT_FIELDS = [
    ("MQTT_BROKER", "MQTT Broker IP"),
    ("MQTT_PORT", "MQTT Port"),
    ("MQTT_USER", "MQTT Username"),
    ("MQTT_PASS", "MQTT Password"),
]
NOTE_COLOR = "gray40"


def _set_state(widgets, enabled):
    tk = _gui()[0]
    for widget in widgets:
        try:
            widget.config(state=tk.NORMAL if enabled else tk.DISABLED)
        except tk.TclError:
            pass


def show_settings_ui():
    """Connection Settings: the device name, how to reach Home Assistant (the
    MQTT broker, or a Gaming Status Server, one at a time), and the poll rate.

    Nothing reaches CONFIG until Save & Apply, except a new pairing, which is
    saved at once: the server has already created the device, and its token
    can't be fetched again.
    """
    if _focus_existing("settings"):
        return
    tk, messagebox, _, _ = _gui()
    win = _make_settings_window("settings", "Gaming Status Agent - Connection Settings")
    mqtt_widgets, server_widgets = [], []
    pairing = {key: CONFIG.get(key, "") for key in SERVER_PAIRING_KEYS}

    vars_dict, row = _add_entry_rows(win, [("HA_DEVICE_NAME", "HA Device Name")])
    connection = tk.StringVar(value="server" if using_server() else "mqtt")

    # The MQTT broker
    tk.Radiobutton(win, text="Connect to my MQTT broker (at home)", variable=connection,
                   value="mqtt", command=lambda: update_states()).grid(
        row=row, column=0, columnspan=2, padx=15, pady=(10, 0), sticky="w")
    row += 1
    mqtt_vars, row = _add_entry_rows(win, MQTT_FIELDS, row, mqtt_widgets)
    vars_dict.update(mqtt_vars)
    tls_var = tk.BooleanVar(value=bool(CONFIG.get("MQTT_TLS", False)))
    check = tk.Checkbutton(win, text="Use TLS (port is usually 8883)", variable=tls_var)
    check.grid(row=row, column=1, padx=10, pady=4, sticky="w")
    mqtt_widgets.append(check)
    row += 1
    tk.Label(win, text="Without TLS, your MQTT password is sent unencrypted.",
             fg=NOTE_COLOR).grid(row=row, column=1, padx=10, pady=(0, 4), sticky="w")
    row += 1
    tk.Label(win, text="CA Cert (optional)").grid(row=row, column=0, padx=15, pady=8, sticky="e")
    ca_var = tk.StringVar(value=str(CONFIG.get("MQTT_CA_CERT", "")))
    entry = tk.Entry(win, textvariable=ca_var, width=32)
    entry.grid(row=row, column=1, padx=10, pady=8, sticky="w")
    mqtt_widgets.append(entry)
    row += 1

    # A Gaming Status Server
    tk.Radiobutton(win, text="Connect through a Gaming Status Server (works anywhere)",
                   variable=connection, value="server", command=lambda: update_states()).grid(
        row=row, column=0, columnspan=2, padx=15, pady=(10, 0), sticky="w")
    row += 1
    status = tk.StringVar()
    tk.Label(win, textvariable=status, justify="left", wraplength=300).grid(
        row=row, column=1, padx=10, pady=4, sticky="w")
    row += 1
    buttons = tk.Frame(win)
    buttons.grid(row=row, column=1, padx=10, pady=4, sticky="w")
    pair_button = tk.Button(buttons, text="Pair with Invite...", command=lambda: open_pair_dialog())
    pair_button.pack(side=tk.LEFT)
    forget_button = tk.Button(buttons, text="Forget Pairing", command=lambda: forget())
    forget_button.pack(side=tk.LEFT, padx=(8, 0))
    row += 1
    tk.Label(win, text="Address at Home (optional)").grid(row=row, column=0, padx=15, pady=8, sticky="e")
    home_var = tk.StringVar(value=str(CONFIG.get("SERVER_HOME_URL", "")))
    entry = tk.Entry(win, textvariable=home_var, width=32)
    entry.grid(row=row, column=1, padx=10, pady=8, sticky="w")
    server_widgets.append(entry)
    row += 1
    tk.Label(win, justify="left", wraplength=300, fg=NOTE_COLOR,
             text="Tried first, so reporting keeps working at home when the internet "
                  "is down. Usually http://, so this device's pairing key crosses "
                  "your home network unencrypted.").grid(
        row=row, column=1, padx=10, pady=(0, 4), sticky="w")
    row += 1
    if gsa_server.WEBSOCKETS_ERROR:
        tk.Label(win, justify="left", wraplength=300, fg="firebrick",
                 text=f"Connecting through a server needs one more package: "
                      f"{gsa_server.WEBSOCKETS_ERROR} Install it with "
                      f"python3 -m pip install --user \"websockets>=14\"").grid(
            row=row, column=1, padx=10, pady=(0, 4), sticky="w")
        row += 1

    poll_vars, row = _add_entry_rows(win, [("POLL_INTERVAL", "Poll Rate (s)")], row)
    vars_dict.update(poll_vars)

    def paired():
        return bool(pairing.get("SERVER_TOKEN") and pairing.get("SERVER_URL"))

    def update_states():
        server = connection.get() == "server"
        _set_state(mqtt_widgets, not server)
        _set_state(server_widgets, server)
        pair_button.config(state=tk.NORMAL if server else tk.DISABLED)
        forget_button.config(state=tk.NORMAL if server and paired() else tk.DISABLED)

    def refresh_status():
        if not paired():
            status.set("Not paired yet. Ask the server's owner for an invite.")
        else:
            text = f"Paired as \"{pairing.get('SERVER_LABEL')}\" with {pairing.get('SERVER_URL')}."
            if (isinstance(client, gsa_server.ServerClient) and using_server()
                    and CONFIG.get("SERVER_TOKEN") == pairing.get("SERVER_TOKEN")):
                text += f"\n{client.status}"
            status.set(text)
        update_states()

    def forget():
        if not messagebox.askyesno(
                "Gaming Status Agent",
                "Forget this pairing?\n\nTo connect through the server again, you'll need a new "
                "invite. Ask the server's owner to revoke this device too.", parent=win):
            return
        for key in SERVER_PAIRING_KEYS:
            pairing[key] = ""
        connection.set("mqtt")
        refresh_status()

    def open_pair_dialog():
        name = _clean_name(vars_dict["HA_DEVICE_NAME"].get())
        if not name:
            messagebox.showerror("Error", "Enter the HA Device Name first. It becomes your Home "
                                 "Assistant sensor.", parent=win)
            return
        profile = sanitize_topic_part(name)
        dialog = tk.Toplevel(win)
        dialog.title("Pair with a Gaming Status Server")
        dialog.resizable(False, False)
        dialog.transient(win)
        tk.Label(dialog, justify="left", wraplength=380,
                 text="Paste the invite link you were sent. It works once.").grid(
            row=0, column=0, columnspan=2, padx=15, pady=(14, 6), sticky="w")
        tk.Label(dialog, text="Invite link").grid(row=1, column=0, padx=(15, 6), pady=6, sticky="e")
        link = tk.StringVar()
        link_entry = tk.Entry(dialog, textvariable=link, width=42)
        link_entry.grid(row=1, column=1, padx=(0, 15), pady=6, sticky="w")
        tk.Label(dialog, justify="left", wraplength=380, fg=NOTE_COLOR,
                 text="Or enter the server's address above and the code here.").grid(
            row=2, column=0, columnspan=2, padx=15, pady=(4, 0), sticky="w")
        tk.Label(dialog, text="Code").grid(row=3, column=0, padx=(15, 6), pady=6, sticky="e")
        code = tk.StringVar()
        tk.Entry(dialog, textvariable=code, width=16).grid(row=3, column=1, padx=(0, 15), pady=6, sticky="w")
        tk.Label(dialog, justify="left", wraplength=380, fg=NOTE_COLOR,
                 text=f"This device will report as sensor.gsa_{profile}. No other computer "
                      f"may use the same device name.").grid(
            row=4, column=0, columnspan=2, padx=15, pady=(8, 4), sticky="w")
        message = tk.StringVar()
        tk.Label(dialog, textvariable=message, justify="left", wraplength=380, fg="firebrick").grid(
            row=5, column=0, columnspan=2, padx=15, pady=4, sticky="w")
        dialog_buttons = tk.Frame(dialog)
        dialog_buttons.grid(row=6, column=0, columnspan=2, pady=(6, 14))
        pair = tk.Button(dialog_buttons, text="Pair", width=10)
        pair.pack(side=tk.LEFT, padx=6)
        tk.Button(dialog_buttons, text="Cancel", width=10, command=dialog.destroy).pack(side=tk.LEFT, padx=6)
        result = {}

        def finished():
            if not dialog.winfo_exists():
                return
            if "error" in result:
                message.set(str(result.pop("error")))
                pair.config(state=tk.NORMAL)
                return
            if "paired" not in result:
                dialog.after(100, finished)
                return
            answer = result["paired"]
            pairing.update({"SERVER_URL": answer["server"], "SERVER_TOKEN": answer["token"],
                            "SERVER_LABEL": answer["label"], "SERVER_PROFILE": answer["profile"]})
            # Saved now: the token can't be fetched again. Which connection is
            # used still changes only on Save & Apply.
            CONFIG.update(pairing)
            if not save_config():
                messagebox.showerror("Error", f"Paired, but the pairing couldn't be saved. See "
                                     f"{DEBUG_LOG_FILE}.", parent=dialog)
            debug_log(f"Paired with {answer['server']} as {answer['label']!r} ({answer['profile']}).")
            connection.set("server")
            refresh_status()
            dialog.destroy()
            note = "" if answer["approved"] else (
                "\n\nThe server's owner must approve this device before it can report.")
            messagebox.showinfo("Gaming Status Agent",
                                f"Paired as \"{answer['label']}\". Choose Save & Apply to connect."
                                + note, parent=win)

        def start():
            message.set("")
            try:
                server, invite_code = gsa_server.parse_invite(link.get(), code.get())
            except gsa_server.PairingError as e:
                message.set(str(e))
                return
            pair.config(state=tk.DISABLED)
            message.set("Pairing...")

            def worker():
                try:
                    result["paired"] = gsa_server.pair(server, invite_code, name, profile,
                                                       SERVER_AGENT, SERVER_AGENT_VERSION or GSA_VERSION)
                except gsa_server.PairingError as e:
                    result["error"] = e
                except Exception as e:
                    result["error"] = f"Pairing failed: {e}"

            threading.Thread(target=worker, daemon=True).start()
            dialog.after(100, finished)

        pair.config(command=start)
        link_entry.focus_force()
        dialog.grab_set()

    def save():
        name = _clean_name(vars_dict["HA_DEVICE_NAME"].get())
        if not name:
            messagebox.showerror("Error", "HA Device Name cannot be empty.\n\n"
                                 "It becomes your Home Assistant sensor name and the MQTT topic.",
                                 parent=win)
            return
        try:
            home = gsa_server.normalize_server_url(home_var.get(), default_scheme="http")
        except gsa_server.PairingError as e:
            messagebox.showerror("Error", f"Address at Home: {e}", parent=win)
            return
        server = connection.get() == "server"
        if server and not paired():
            messagebox.showerror("Error", "Pair with an invite first, or connect to your MQTT "
                                 "broker instead.", parent=win)
            return
        if server and sanitize_topic_part(name) != pairing.get("SERVER_PROFILE"):
            # The server only accepts the topics this device was paired with.
            messagebox.showerror(
                "Error",
                f"This device was paired as \"{pairing.get('SERVER_PROFILE')}\", so its "
                f"device name can't change while it uses the server.\n\nChange the name back, "
                f"or forget the pairing and pair again with a new invite.", parent=win)
            return
        CONFIG["HA_DEVICE_NAME"] = name
        for key, _ in MQTT_FIELDS:
            val = vars_dict[key].get()
            if key == "MQTT_PORT":
                val = _coerce_int(val, 1883, 1, 65535)
            elif key in ("MQTT_BROKER", "MQTT_USER"):
                val = _clean_name(val)
            CONFIG[key] = val
        CONFIG["POLL_INTERVAL"] = _coerce_int(vars_dict["POLL_INTERVAL"].get(), 5, 1, 3600)
        CONFIG["MQTT_TLS"] = bool(tls_var.get())
        CONFIG["MQTT_CA_CERT"] = ca_var.get().strip()
        CONFIG["CONNECTION"] = "server" if server else "mqtt"
        CONFIG["SERVER_HOME_URL"] = home
        CONFIG.update(pairing)
        if CONFIG["MQTT_PASS"]:
            CONFIG.pop(KEYRING_PENDING, None)
        _save_and_close("settings", win)

    refresh_status()
    _finish_settings_window(win, row, save)


def gamertag_fields():
    return [(LAUNCHER_PROFILE_KEYS[name], name) for name in PLATFORM_ORDER
            if name in LAUNCHER_PROFILE_KEYS and platform_enabled(name)]


def show_gamertags_ui():
    if _focus_existing("gamertags"):
        return
    tk = _gui()[0]
    fields = gamertag_fields()
    win = _make_settings_window("gamertags", "Gaming Status Agent - Gamertags")
    if not fields:
        tk.Label(win, text="No tracked platform uses a gamertag.\n"
                           "Turn one on under Platforms first.",
                 justify="left").grid(row=0, column=0, columnspan=2, padx=15, pady=20, sticky="w")
        return
    vars_dict, row = _add_entry_rows(win, fields)

    def save():
        for key, _ in fields:
            CONFIG[key] = vars_dict[key].get().strip()
        _save_and_close("gamertags", win)

    _finish_settings_window(win, row, save)


def show_platforms_ui():
    if _focus_existing("platforms"):
        return
    tk = _gui()[0]
    win = _make_settings_window("platforms", "Gaming Status Agent - Platforms")
    tk.Label(win, text="Which platforms should be tracked?",
             font=("", 10, "bold")).grid(row=0, column=0, columnspan=2,
                                         padx=15, pady=(12, 6), sticky="w")
    vars_dict = {}
    # Two columns, read down and then across, so the window fits small screens.
    per_column = (len(PLATFORM_ORDER) + 1) // 2
    for index, label in enumerate(PLATFORM_ORDER):
        var = tk.BooleanVar(value=platform_enabled(label))
        vars_dict[label] = var
        text = f"{label}  ({PLATFORM_NOTES[label]})" if label in PLATFORM_NOTES else label
        tk.Checkbutton(win, text=text, variable=var).grid(
            row=1 + index % per_column, column=index // per_column, padx=15, sticky="w")
    row = 1 + per_column

    def save():
        for label, var in vars_dict.items():
            CONFIG[PLATFORM_ENABLE_KEYS[label]] = bool(var.get())
        _save_and_close("platforms", win)

    _finish_settings_window(win, row, save)


CUSTOM_TYPES = ["Process Name", "Window Title"]
CUSTOM_MATCHES = ["Starts With", "Exact Match", "Contains"]


def custom_game_rule(game):
    """A rule as the windows show it, whichever way the config file has it."""
    g_type = str(game.get("type", ""))
    # A rule from Windows means the same here.
    if g_type == "Executable (.exe)":
        g_type = "Process Name"
    return {"title": str(game.get("title", "")), "type": g_type,
            "target": str(game.get("target", "")), "match": str(game.get("match", "Starts With"))}


def change_custom_games(change):
    """Apply change() to a copy of the rules, and save it. False, with the old
    rules kept, if they couldn't be saved."""
    before = CONFIG.get("CUSTOM_GAMES", [])
    games = list(before)
    change(games)
    CONFIG["CUSTOM_GAMES"] = games
    if save_config():
        return True
    CONFIG["CUSTOM_GAMES"] = before
    return False


def show_custom_games_ui():
    if _focus_existing("custom_games"):
        return
    tk, messagebox, ttk, _ = _gui()
    win = tk.Toplevel(ROOT)
    OPEN_WINDOWS["custom_games"] = win
    win.title("Gaming Status Agent - Custom Games")
    win.geometry("620x360")
    win.protocol("WM_DELETE_WINDOW", lambda: (OPEN_WINDOWS.pop("custom_games", None), win.destroy()))

    columns = ('title', 'type', 'target', 'match')
    tree = ttk.Treeview(win, columns=columns, show='headings')
    for col, text, width in (('title', 'Game Title', 140), ('type', 'Match Method', 120),
                             ('target', 'Target Value', 160), ('match', 'Rule', 100)):
        tree.heading(col, text=text)
        tree.column(col, width=width)
    tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

    # Each row's id is its rule's place in the list.
    def refresh_list(select=None):
        for item in tree.get_children():
            tree.delete(item)
        for index, game in enumerate(CONFIG.get("CUSTOM_GAMES", [])):
            rule = custom_game_rule(game)
            tree.insert('', tk.END, iid=str(index),
                        values=(rule["title"], rule["type"], rule["target"], rule["match"]))
        if select is not None:
            tree.selection_set(str(select))

    refresh_list()

    def edit_rule(index=None):
        """The window for a new rule, or for the one at index."""
        rule = {} if index is None else custom_game_rule(CONFIG["CUSTOM_GAMES"][index])
        rule_win = tk.Toplevel(win)
        rule_win.title("Add Custom Game" if index is None else "Edit Custom Game")
        rule_win.geometry("460x300")

        def choice(value, choices):
            return value if value in choices else choices[0]

        tk.Label(rule_win, text="Game Title:").pack(pady=2)
        title_entry = tk.Entry(rule_win, width=40)
        title_entry.insert(0, rule.get("title", ""))
        title_entry.pack()
        tk.Label(rule_win, text="Match Method:").pack(pady=2)
        type_var = tk.StringVar(value=choice(rule.get("type"), CUSTOM_TYPES))
        ttk.Combobox(rule_win, textvariable=type_var, values=CUSTOM_TYPES,
                     state="readonly", width=37).pack()
        tk.Label(rule_win, text="Target (process name, game.exe for Wine, or window title):").pack(pady=2)
        target_entry = tk.Entry(rule_win, width=40)
        target_entry.insert(0, rule.get("target", ""))
        target_entry.pack()
        tk.Label(rule_win, text="Window Match Rule (Window Title only, X11 only):").pack(pady=2)
        match_var = tk.StringVar(value=choice(rule.get("match"), CUSTOM_MATCHES))
        ttk.Combobox(rule_win, textvariable=match_var, values=CUSTOM_MATCHES,
                     state="readonly", width=37).pack()

        def save_rule():
            new = {"title": title_entry.get().strip(), "type": type_var.get(),
                   "target": target_entry.get().strip(), "match": match_var.get()}
            if not new["title"] or not new["target"]:
                messagebox.showerror("Error", "Game Title and Target are required.", parent=rule_win)
                return

            def change(games):
                if index is None:
                    games.append(new)
                else:
                    games[index] = new

            if not change_custom_games(change):
                messagebox.showerror("Error", f"Could not save. See {DEBUG_LOG_FILE}.", parent=rule_win)
                return
            refresh_list(index)
            rule_win.destroy()
            restart_services()

        tk.Button(rule_win, text="Save Game", command=save_rule).pack(pady=15)
        rule_win.transient(win)
        rule_win.grab_set()

    def edit_game():
        selected = tree.selection()
        if selected:
            edit_rule(int(selected[0]))

    def edit_clicked_game(event):
        # Not for a double-click on a heading or below the last rule.
        row = tree.identify_row(event.y)
        if row:
            edit_rule(int(row))

    tree.bind("<Double-1>", edit_clicked_game)

    def remove_game():
        selected = tree.selection()
        if not selected:
            return
        if not change_custom_games(lambda games: games.pop(int(selected[0]))):
            messagebox.showerror("Error", f"Could not save. See {DEBUG_LOG_FILE}.", parent=win)
            return
        refresh_list()
        restart_services()

    btn_frame = tk.Frame(win)
    btn_frame.pack(pady=10)
    tk.Button(btn_frame, text="Add Game", command=edit_rule, width=15).pack(side=tk.LEFT, padx=10)
    tk.Button(btn_frame, text="Edit Selected", command=edit_game, width=15).pack(side=tk.LEFT, padx=10)
    tk.Button(btn_frame, text="Remove Selected", command=remove_game, width=15).pack(side=tk.LEFT, padx=10)
    win.focus_force()


def show_diagnostics_ui():
    if _focus_existing("diagnostics"):
        return
    tk, _, _, scrolledtext = _gui()
    win = tk.Toplevel(ROOT)
    OPEN_WINDOWS["diagnostics"] = win
    win.title("Gaming Status Agent - Diagnostics")
    win.geometry("640x520")
    win.protocol("WM_DELETE_WINDOW", lambda: (OPEN_WINDOWS.pop("diagnostics", None), win.destroy()))
    text = scrolledtext.ScrolledText(win, wrap=tk.WORD, font=("monospace", 9))
    text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

    def refresh():
        text.config(state=tk.NORMAL)
        text.delete("1.0", tk.END)
        try:
            text.insert(tk.END, build_diagnostic_report())
        except Exception as e:
            text.insert(tk.END, mask_home(f"Diagnostics failed: {e}"))
        text.config(state=tk.DISABLED)

    tk.Button(win, text="Refresh", command=refresh, width=15).pack(pady=(0, 10))
    refresh()


def _on_ui(fn):
    return lambda icon, item: ROOT.after(0, fn)


def force_offline(icon, item):
    if poller:
        poller.last_desired = None
    publish_global_state("idle", "Offline", "None")


def toggle_startup(icon, item):
    set_startup(not startup_enabled())


def quit_app(icon, item):
    stop_services()
    icon.stop()
    ROOT.after(0, ROOT.quit)


def create_image():
    from PIL import Image, ImageDraw
    icon_path = os.path.join(BASE_DIR, os.pardir, "assets", "gsa_icon.ico")
    if os.path.exists(icon_path):
        try:
            with Image.open(icon_path) as img:
                return img.copy()
        except Exception as e:
            debug_log(f"Could not load tray icon, using fallback: {e}")
    img = Image.new('RGB', (64, 64), color=(35, 35, 35))
    dc = ImageDraw.Draw(img)
    dc.rectangle((12, 20, 52, 44), fill=(0, 120, 215))
    dc.rectangle((18, 28, 24, 36), fill=(255, 255, 255))
    dc.rectangle((40, 28, 46, 36), fill=(255, 255, 255))
    return img


def create_updates_menu():
    """The Updates submenu. Download Update shows only while a newer version is known."""
    import pystray
    return pystray.Menu(
        pystray.MenuItem(update_status_text, _menu_noop, enabled=False),
        pystray.MenuItem(update_menu_text, open_release_page,
                         visible=update_menu_visible),
        pystray.MenuItem("Check Now", check_updates_now),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Check for Updates Daily", toggle_update_check,
                         checked=update_check_checked)
    )


def create_tray_menu():
    import pystray
    return pystray.Menu(
        pystray.MenuItem("Connection Settings", _on_ui(show_settings_ui)),
        pystray.MenuItem("Platforms", _on_ui(show_platforms_ui)),
        pystray.MenuItem("Gamertags", _on_ui(show_gamertags_ui),
                         visible=lambda item: bool(gamertag_fields())),
        pystray.MenuItem("Custom Games", _on_ui(show_custom_games_ui),
                         visible=lambda item: platform_enabled("Custom")),
        pystray.MenuItem("Start Gaming Status Agent at Login", toggle_startup,
                         checked=startup_enabled),
        pystray.MenuItem("Updates", create_updates_menu()),
        pystray.MenuItem("Run Diagnostics", _on_ui(show_diagnostics_ui)),
        pystray.MenuItem("Allow Remote Diagnostics", toggle_diagnostics, checked=diagnostics_checked),
        pystray.MenuItem("Force Offline", force_offline),
        pystray.MenuItem("Quit", quit_app)
    )


def run_tray():
    global ROOT, CONFIG, tray_icon, update_checker
    import pystray
    tk = _gui()[0]
    ROOT = tk.Tk()
    ROOT.withdraw()
    try:
        from PIL import ImageTk
        ROOT._gsa_icon = ImageTk.PhotoImage(create_image())
        ROOT.iconphoto(True, ROOT._gsa_icon)
    except Exception as e:
        debug_log(f"Could not apply window icon: {e}")

    first_run = not os.path.exists(CONFIG_FILE)
    if first_run:
        # Write the defaults now so a closed window does not bring this back
        # every launch; every setting stays editable from the tray.
        CONFIG = load_config()
        save_config()
        set_startup(True)
    # Built before the services so the saved result is already there when MQTT
    # connects and publishes the update entity.
    update_checker = UpdateChecker()
    start_services()

    icon = pystray.Icon("gaming-status-agent", create_image(), "Gaming Status Agent",
                        create_tray_menu())
    tray_icon = icon
    threading.Thread(target=icon.run, daemon=True).start()
    update_checker.start()
    if first_run:
        ROOT.after(300, show_platforms_ui)
        ROOT.after(400, show_settings_ui)
    ROOT.mainloop()


def run_headless():
    global CONFIG, update_checker
    if not os.path.exists(CONFIG_FILE):
        CONFIG = load_config()
        save_config()
        debug_log(f"Wrote a default config to {CONFIG_FILE}. Set MQTT_BROKER and the "
                  "ENABLE_* switches there, then restart. To connect through a Gaming Status "
                  "Server instead, run with --pair and the invite link.")
    # No tray to notify in: a newer version shows up in the log and as the
    # Home Assistant update entity.
    update_checker = UpdateChecker()
    start_services()
    update_checker.start()
    done = threading.Event()

    def shutdown(signum, frame):
        done.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    while not done.wait(1):
        pass
    stop_services()


def run_pair(link, code):
    """--pair: pair with an invite, switch to the server, and exit."""
    global CONFIG
    CONFIG = load_config()
    try:
        paired = pair_with_server(link, code or "")
    except gsa_server.PairingError as e:
        print(f"Pairing failed: {e}", file=sys.stderr)
        return 1
    print(f"Paired with {paired['server']} as \"{paired['label']}\", reporting as "
          f"sensor.gsa_{paired['profile']}. The agent now connects through the server.")
    if not paired["approved"]:
        print("The server's owner must approve this device before it can report.")
    if gsa_server.WEBSOCKETS_ERROR:
        print(f"Before it can connect: {gsa_server.WEBSOCKETS_ERROR} Install it with "
              f"python3 -m pip install --user \"websockets>=14\"", file=sys.stderr)
    print("Restart the agent to connect (systemctl --user restart gaming-status-agent).")
    return 0


def run_diagnose():
    global CONFIG, PROFILE_SANITIZED
    CONFIG = load_config()
    PROFILE_SANITIZED = sanitize_topic_part(CONFIG.get("HA_DEVICE_NAME", "User"))
    scan_installed_games()
    load_update_state()
    print(build_diagnostic_report())


def main():
    global HEADLESS
    parser = argparse.ArgumentParser(description="Gaming Status Agent for Linux")
    parser.add_argument("--headless", action="store_true", help="run without tray or windows")
    parser.add_argument("--diagnose", action="store_true", help="print one detection pass and exit")
    parser.add_argument("--pair", metavar="LINK",
                        help="pair with a Gaming Status Server invite link (or the server's "
                             "address, with --code) and exit")
    parser.add_argument("--code", help="the invite code, when --pair is given the server's address")
    args = parser.parse_args()

    if args.pair:
        _init_logging()
        sys.exit(run_pair(args.pair, args.code))

    if args.diagnose:
        run_diagnose()
        return
    HEADLESS = args.headless
    _init_logging()
    debug_log(f"=== GAMING STATUS AGENT (LINUX) {GSA_VERSION} LAUNCHED ===")
    if HEADLESS:
        run_headless()
    else:
        run_tray()


if __name__ == "__main__":
    main()
