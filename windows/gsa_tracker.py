import os
import sys
import json
import re
import time
import base64
import hashlib
import socket
import struct
import logging
import subprocess
import tempfile
import winreg
import threading
import ctypes
import ctypes.wintypes as wintypes
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from datetime import datetime
import tkinter as tk
from tkinter import messagebox, ttk, scrolledtext
import paho.mqtt.client as mqtt
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
import pystray
from PIL import Image, ImageDraw
import psutil

import gsa_epic
import gsa_ubisoft
import gsa_emulators
import gsa_server
from gsa_emulators import clean_rom_title
 
GSA_VERSION = "1.9.1"

# --- GLOBALS & PATHS ---
client = None
observer = None
custom_tracker = None
ubisoft_reporter = None
CONFIG = {}
PROFILE_SANITIZED = "user"

# Guards every read-modify-write of GLOBAL_STATE. The watchdog observer thread,
# the poller thread and the MQTT network thread all publish state.
STATE_LOCK = threading.RLock()

GLOBAL_STATE = {
    "status": "idle",
    "game": "Offline",
    "launcher": "None",
    "start_time": "None"
}

# Only one instance of each settings window at a time; two open copies would
# both hold a stale CONFIG and the last save would silently win.
OPEN_WINDOWS = {}

# Tk does not hold a reference to an iconphoto, so the fallback window icon has
# to be kept alive here or it is garbage collected and the icon reverts.
_WINDOW_ICON = None

# Epic games currently believed to be running, keyed by Epic AppName:
#   {"title": str, "exe": str, "namespace": str, "launched_at": float,
#    "seen_running": bool}
# namespace is the manifest's CatalogNamespace, which is the sandbox ID Epic's
# achievement data is keyed by; it is published as "Epic Sandbox ID" so Gaming
# Status can find the game's achievements exactly, even before the first unlock.
# Epic's log reliably announces launches but not exits, so liveness is confirmed
# by the poller instead. More than one game can be running at a time.
EPIC_LOCK = threading.RLock()
EPIC_GAMES = {}

# Games installed by the new Epic launcher: install folder -> title, and
# title -> CatalogNamespace.
EPIC_BY_DIR = {}
EPIC_SANDBOX_BY_TITLE = {}

# The Ubisoft game named by the launcher log, as {"id": str, "title": str} or
# None. The log handler only records it; the poller decides what is published.
# Publishing straight from the log let the burst of product ids Ubisoft Connect
# writes while a game boots (DLC, other owned games, id 0) flap the sensor
# against the poller several times a second.
UBISOFT_LOCK = threading.Lock()
UBISOFT_GAME = None
# Ubisoft Connect stays open for as long as a game does. When it has been gone
# this many polls in a row (it can restart itself), its log will never say the
# game ended, so the game is dropped.
UBISOFT_CLIENT_EXES = {"upc.exe", "ubisoftconnect.exe"}
UBISOFT_GONE_POLLS = 3
_UBISOFT_GONE = [0]

# Installed GOG games, read from the registry at startup:
# GOG_BY_PATH maps a normalised full executable path -> game name (exact, used
# first); GOG_BY_NAME maps a bare executable name -> game name, for processes
# whose full path cannot be read.
GOG_BY_PATH = {}
GOG_BY_NAME = {}
# Game name -> GOG product ID (the registry key the game is installed under),
# published as "GOG Game ID" so Gaming Status can find the game's GOG
# achievements exactly instead of by title.
GOG_ID_BY_TITLE = {}

# Installed Battle.net games: normalised install directory (with trailing
# separator) -> game name. Any process running from inside one is that game.
BATTLENET_BY_DIR = {}

# Installed Steam games, read from the .acf manifests at startup:
# STEAM_BY_DIR maps a normalised steamapps\common install directory -> name;
# STEAM_BY_APPID maps the appid string -> name, which is what the running-appid
# registry signal resolves through.
STEAM_BY_DIR = {}
STEAM_BY_APPID = {}
# appid -> when its name was last looked for and not found (time.monotonic()).
STEAM_MISSES = {}
STEAM_MISS_RESCAN_SECONDS = 300
STEAM_MAX_STORE_APPID = 2**31 - 1

# Installed Xbox / Microsoft Store games: normalised package root -> name.
XBOX_BY_DIR = {}
# Store package roots that were NOT counted as games: root -> package full
# name. Diagnostics only, to explain why a running Store game was missed.
XBOX_OTHER_ROOTS = {}

# Rebuilt by start_services() from the ENABLE_* toggles. The static LAUNCHERS
# and EXCLUDED_ANCESTOR_EXES tables stay as written; these are what the
# ancestry scan actually consults, so turning a platform off takes effect on
# the next Save & Apply without editing any table.
ACTIVE_LAUNCHERS = {}
ACTIVE_EXCLUSIONS = set()

# Filled in by the Steam and Xbox scans so diagnostics can show whether they
# found anything, and where they looked.
STEAM_SCAN_INFO = {"root": "", "libraries": [], "games": 0}
XBOX_SCAN_INFO = {"packages": 0, "games": 0, "unnamed": 0}

# Filled in by get_ubisoft_info() so diagnostics can show whether the Ubisoft
# registry fallback actually found anything. It previously failed silently.
UBISOFT_REGISTRY_INFO = {"total": 0, "matched": 0, "added": 0,
                         "unmatched": [], "names": []}

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "gsa_config.json")
DEBUG_LOG_FILE = os.path.join(BASE_DIR, "gsa_debug.log")
UBI_CACHE_FILE = os.path.join(BASE_DIR, "gsa_ubi_ids.json")
# Ubisoft achievement icons already sent to Home Assistant, per topic, so a
# restart doesn't resend them (they're retained on the broker). Delete this
# file to resend every icon.
UBI_ICONS_FILE = os.path.join(BASE_DIR, "gsa_ubi_icons.json")
# When the update check last ran and which version was last announced, so a
# restart neither checks again early nor repeats the notification.
UPDATE_STATE_FILE = os.path.join(BASE_DIR, "gsa_update.json")
# Filled by the Ubisoft achievements scan, for diagnostics.
UBISOFT_ACH_INFO = {"paths": {}, "owned": 0, "games": [], "spool_files": 0,
                    "errors": [], "last_scan": "", "last_publish": "",
                    "icons_sent": 0, "status": "not started"}
LOCAL_APPDATA = os.environ.get('LOCALAPPDATA', '')
PROGRAM_DATA = os.environ.get('PROGRAMDATA', '')

EPIC_LOG_DIR = os.path.join(LOCAL_APPDATA, "EpicGamesLauncher", "Saved", "Logs")
EPIC_MANIFEST_DIR = os.path.join(PROGRAM_DATA, "Epic", "EpicGamesLauncher", "Data", "Manifests")
EPIC_LOG_FILE = "EpicGamesLauncher.log"
# The launcher that replaces the one above, removing its files (gsa_epic.py).
# Both are supported.
EPIC_NEW_DIR = os.path.join(LOCAL_APPDATA, gsa_epic.DATA_DIR_NAME)
UBI_LOG_FILE = "launcher_log.txt"

# Overridable via the CATALOG_URL config key for forks, self-hosted copies, and
# networks that block raw.githubusercontent.com. Config-file only by design:
# the common "this one game is named wrong" case is served by UBISOFT_OVERRIDES,
# so this does not belong in front of every user in the Settings window.
DEFAULT_CATALOG_URL = "https://raw.githubusercontent.com/adamjthompson/Gaming-Status-Agent/main/catalog.json"
MAX_CATALOG_BYTES = 4 * 1024 * 1024
MAX_TITLE_LEN = 255
MAX_ANCESTRY_DEPTH = 20
DPAPI_PREFIX = "dpapi:"

# How long to wait for a launched Epic game's process to appear before giving up
# on it. Shield/EAC/prerequisite installers can delay a first launch noticeably.
EPIC_STARTUP_GRACE = 180
# Consecutive polls a changed state must hold before the poller publishes it.
SETTLE_TICKS = 2

# Published as the sensor's Machine attribute, so the Gaming Status integration
# can show which computer a game is running on when one profile has several.
MACHINE_NAME = os.environ.get("COMPUTERNAME") or "Windows PC"

GENERIC_ACCOUNT_NAMES = {"administrator", "admin", "user", "default", "guest", "owner"}


def _default_device_name():
    """Seed the device name from the Windows account on first run.

    This ends up in the MQTT topic, the entity id and the HA device name, so it
    must never ship as one particular person's name. Taking it from the signed-in
    account means a fresh install is already personalised, and generic or service
    account names fall back to a placeholder that invites editing.
    """
    raw = (os.environ.get("USERNAME") or "").strip()
    if raw and raw.lower() not in GENERIC_ACCOUNT_NAMES:
        return raw
    return "Gamer"


DEFAULT_CONFIG = {
    "HA_DEVICE_NAME": _default_device_name(),
    # Blank rather than "YourEpicGamerTag": an unset profile falls back to the
    # device name via profile_for_launcher(), so a new user never sees a
    # placeholder published to Home Assistant.
    "EPIC_PROFILE_NAME": "",
    "UBISOFT_PROFILE_NAME": "",
    "GOG_PROFILE_NAME": "",
    "BATTLENET_PROFILE_NAME": "",
    "EA_PROFILE_NAME": "",
    "STEAM_PROFILE_NAME": "",
    "XBOX_PROFILE_NAME": "",
    "RIOT_PROFILE_NAME": "",
    "HOYOVERSE_PROFILE_NAME": "",
    "ROBLOX_PROFILE_NAME": "",
    "ROCKSTAR_PROFILE_NAME": "",
    # Per-platform switches, all editable from the tray under "Platforms".
    # Steam and Xbox default to off: each has an official Home Assistant
    # integration of its own, and turning them on here without asking would
    # silently publish a second, competing source for the same play session.
    # Custom defaults to off because a fresh install has no rules to run; it is
    # switched on automatically for a config that already has some (see
    # load_config), so an upgrade never loses working rules.
    "ENABLE_EPIC": True,
    "ENABLE_UBISOFT": True,
    "ENABLE_GOG": True,
    "ENABLE_BATTLENET": True,
    "ENABLE_EA": True,
    "ENABLE_AMAZON": True,
    "ENABLE_PLAYNITE": True,
    "ENABLE_CUSTOM": False,
    "ENABLE_STEAM": False,
    "ENABLE_XBOX": False,
    # Opt-in: these are matched by fixed executable names rather than a
    # launcher's own records, so they stay off until someone asks for them.
    "ENABLE_RIOT": False,
    "ENABLE_HOYOVERSE": False,
    "ENABLE_MINECRAFT": False,
    "ENABLE_ROBLOX": False,
    "ENABLE_ROCKSTAR": False,
    # Off until asked for: it only works once PINE is switched on in PCSX2.
    "ENABLE_PCSX2": False,
    # PCSX2's PINE slot, which on Windows is the TCP port it listens on.
    "PCSX2_PINE_SLOT": 28011,
    # Off until asked for: it only works once RPCS3's IPC server is switched on.
    "ENABLE_RPCS3": False,
    "RPCS3_IPC_SLOT": 28012,
    # Off until asked for: it only works once Network Commands are switched on
    # in RetroArch. The UDP port must match RetroArch's network_cmd_port.
    "ENABLE_RETROARCH": False,
    "RETROARCH_CMD_PORT": 55355,
    # The emulators in gsa_emulators.py (ENABLE_DOLPHIN and so on), all off
    # until asked for.
    **{key: False for key in gsa_emulators.ENABLE_KEYS.values()},
    "MQTT_BROKER": "192.168.1.xxx",
    "MQTT_PORT": 1883,
    # Blank so a broker that allows anonymous access connects on first run.
    # Literal "username"/"password" were sent as real credentials and rejected.
    "MQTT_USER": "",
    "MQTT_PASS": "",
    "MQTT_TLS": False,
    "MQTT_CA_CERT": "",
    # How to reach Home Assistant: "mqtt" (the broker above) or "server" (a
    # Gaming Status Server, which works away from home). One at a time: both
    # use the same topics, and each connection's last will would overwrite the
    # other's state.
    "CONNECTION": "mqtt",
    # Filled in by pairing with an invite. The token is encrypted like the
    # MQTT password; the profile is the device name it was paired with.
    "SERVER_URL": "",
    "SERVER_TOKEN": "",
    "SERVER_LABEL": "",
    "SERVER_PROFILE": "",
    # Optional: the server's address on the home network, tried first.
    "SERVER_HOME_URL": "",
    "POLL_INTERVAL": 5,
    "CATALOG_URL": DEFAULT_CATALOG_URL,
    "CUSTOM_GAMES": [],
    "UBISOFT_OVERRIDES": {},
    # Send Ubisoft achievements and library (read from Ubisoft Connect's local
    # cache) to Home Assistant. Only applies while Ubisoft is tracked.
    "UBISOFT_ACHIEVEMENTS": True,
    # Once a day, ask GitHub whether a newer release exists, and say so in the
    # tray and as a Home Assistant update entity. Switched from the tray.
    "CHECK_FOR_UPDATES": True,
    # Install a new version as soon as one is found and no game is running,
    # instead of waiting for Install Update. Off by default. Switched from the
    # tray, and only offered where the exe can replace itself.
    "AUTO_INSTALL_UPDATES": False,
    # Let Gaming Status Server's web UI ask for the Run Diagnostics report.
    # Switched from the tray.
    "ALLOW_DIAGNOSTICS": True
}

# A launcher gets its own profile name only where the service has a distinct
# public identity. Steam and Xbox are detected from local data that carries no
# gamertag, so the field is the only way to publish one. Omitted on purpose:
# Amazon Games, because the account is a plain Amazon login with no gamertag;
# Playnite and Custom, because they are local with no account at all. Anything
# unlisted falls back to HA_DEVICE_NAME.
LAUNCHER_PROFILE_KEYS = {
    "Epic": "EPIC_PROFILE_NAME",
    "Ubisoft": "UBISOFT_PROFILE_NAME",
    "GOG": "GOG_PROFILE_NAME",
    "Battle.net": "BATTLENET_PROFILE_NAME",
    "EA": "EA_PROFILE_NAME",
    "Steam": "STEAM_PROFILE_NAME",
    "Xbox": "XBOX_PROFILE_NAME",
    "Riot Games": "RIOT_PROFILE_NAME",
    "HoYoverse": "HOYOVERSE_PROFILE_NAME",
    "Roblox": "ROBLOX_PROFILE_NAME",
    "Rockstar Games": "ROCKSTAR_PROFILE_NAME"
}

# Launcher label -> the config key that switches it on. Every detector consults
# this through platform_enabled(); a label missing from here is always on.
PLATFORM_ENABLE_KEYS = {
    "Epic": "ENABLE_EPIC",
    "Ubisoft": "ENABLE_UBISOFT",
    "GOG": "ENABLE_GOG",
    "Battle.net": "ENABLE_BATTLENET",
    "EA": "ENABLE_EA",
    "Amazon Games": "ENABLE_AMAZON",
    "Playnite": "ENABLE_PLAYNITE",
    "Steam": "ENABLE_STEAM",
    "Xbox": "ENABLE_XBOX",
    "Riot Games": "ENABLE_RIOT",
    "HoYoverse": "ENABLE_HOYOVERSE",
    "Minecraft": "ENABLE_MINECRAFT",
    "Roblox": "ENABLE_ROBLOX",
    "Rockstar Games": "ENABLE_ROCKSTAR",
    "PCSX2": "ENABLE_PCSX2",
    "RPCS3": "ENABLE_RPCS3",
    "RetroArch": "ENABLE_RETROARCH",
    **gsa_emulators.ENABLE_KEYS,
    "Custom": "ENABLE_CUSTOM"
}

# Display order for the Platforms and Gamertags windows, diagnostics and the
# log: alphabetical, so a platform is easy to find, with Custom last as the
# catch-all. Detection priority is set separately, in resolve_named_sources().
PLATFORM_ORDER = (*sorted((name for name in PLATFORM_ENABLE_KEYS if name != "Custom"),
                          key=str.lower), "Custom")

# Shown after a platform's name wherever platforms are listed.
PLATFORM_NOTES = {"PCSX2": "needs PINE enabled in PCSX2",
                  "RPCS3": "experimental; needs IPC enabled in RPCS3",
                  "RetroArch": "needs Network Commands enabled in RetroArch",
                  **gsa_emulators.WINDOWS_NOTES}


def platform_enabled(launcher_name):
    """True if this platform is switched on. Unknown labels are always on, so a
    detector added without a toggle keeps working rather than silently dying."""
    key = PLATFORM_ENABLE_KEYS.get(launcher_name)
    if not key:
        return True
    return bool(CONFIG.get(key, DEFAULT_CONFIG.get(key, True)))


def _clean_name(value):
    """A trimmed string, or "" for anything blank or not a string."""
    return value.strip() if isinstance(value, str) else ""


def profile_for_launcher(launcher_name):
    """Account name to publish for this launcher.

    Every payload builder goes through here. Two of them used to derive the
    profile independently and drifted apart, so the reconnect path published the
    device name where the normal path published the gamertag.

    Falls back to the device name when the launcher has no gamertag of its own,
    or when its field is blank, rather than publishing an empty string. Each
    candidate is trimmed first: a whitespace-only value is truthy, so a
    hand-edited "   " used to be published verbatim as the profile.

    "Unknown" is the last resort. It is reachable only from a config whose
    device name is blank, which load_config repairs, so it should never be seen.
    """
    key = LAUNCHER_PROFILE_KEYS.get(launcher_name)
    gamertag = _clean_name(CONFIG.get(key)) if key else ""
    return gamertag or _clean_name(CONFIG.get("HA_DEVICE_NAME")) or "Unknown"


EPIC_APP_RE = re.compile(r'-epicapp=(\w+)')
UBI_PRODUCT_RE = re.compile(r'product id (\d+)')
UBI_GAME_RE = re.compile(r'for game (\d+)')

LAUNCHERS = {
    "upc.exe": "Ubisoft",
    "ubisoftgamelauncher.exe": "Ubisoft",
    "ea.exe": "EA",
    "eadesktop.exe": "EA",
    # GOG Galaxy's process is GalaxyClient.exe. "gog galaxy.exe" is the install
    # folder, not an executable, and never matched anything; kept in case an
    # older client really does use it.
    "galaxyclient.exe": "GOG",
    "gog galaxy.exe": "GOG",
    "battle.net.exe": "Battle.net",
    # Amazon starts games from its service process, not from the UI:
    # game.exe <- Amazon Games Services.exe <- Amazon Games.exe. All three are
    # listed so the chain matches however the client is arranged.
    "amazon games.exe": "Amazon Games",
    "amazon games services.exe": "Amazon Games",
    "amazon games ui.exe": "Amazon Games",
    # Playnite launches everything it manages, including emulators, as its own
    # children, so ancestry catches retro and emulated titles too. Only the two
    # shell processes belong here; Playnite's browser helper launches nothing.
    "playnite.desktopapp.exe": "Playnite",
    "playnite.fullscreenapp.exe": "Playnite"
}

# A launcher's own windows are never a game. Helper and embedded-browser
# processes belong here too, and only here: they launch nothing, so listing one
# as a launcher would let its browser window be published as a game.
IGNORE_EXES = {
    "upc.exe", "ubisoftgamelauncher.exe", "epicgameslauncher.exe",
    "epicwebhelper.exe", "steam.exe", "steamwebhelper.exe",
    "ea.exe", "eadesktop.exe", "eabackgroundservice.exe",
    "gog galaxy.exe", "galaxyclient.exe", "galaxyclientservice.exe",
    "galaxycommunication.exe", "galaxyoverlay.exe",
    "battle.net.exe", "blizzardbrowser.exe", "uplaywebcore.exe",
    "steamservice.exe", "steamwebhelper.exe",
    "amazon games.exe", "amazon games ui.exe", "amazon games services.exe",
    "playnite.desktopapp.exe", "playnite.fullscreenapp.exe",
    "playnite.browserprocess.exe",
    "overlay64.exe", "gameoverlayui.exe",
    # Xbox / Microsoft Store shell and service processes. gamelaunchhelper.exe
    # matters most: it lives inside the game's own package folder, so without
    # this it would be published as the game by the install-directory match.
    "gamelaunchhelper.exe", "gamingservices.exe", "gamingservicesnet.exe",
    "gamebar.exe", "gamebarftserver.exe", "gamebarpresencewriter.exe",
    "xboxpcapp.exe", "xbox.exe", "xboxpcappft.exe", "gameinputsvc.exe",
    "xboxgamebarwidgets.exe",
    # Riot, HoYoPlay and Minecraft launchers and lobbies. Only the games
    # themselves count as playing, so these must never be published.
    "riotclientservices.exe", "riotclientux.exe", "riotclientuxrender.exe",
    # Current Riot Client builds, including the screen that picks between
    # League of Legends and Teamfight Tactics.
    "riot client.exe", "riotclientcrashhandler.exe",
    "leagueclient.exe", "leagueclientux.exe", "leagueclientuxrender.exe",
    "hyp.exe", "hoyoplay.exe", "minecraftlauncher.exe", "minecraft.exe",
    "curseforge.exe",
    "robloxplayerlauncher.exe", "robloxplayerinstaller.exe",
    "robloxstudiobeta.exe", "robloxstudiolauncherbeta.exe",
    "bloxstrap.exe", "fishstrap.exe",
    # Unreal Editor for Fortnite is installed in Fortnite's own folder. Editing
    # isn't playing, as with Roblox Studio.
    "unrealeditorfortnite-win64-shipping.exe",
    # Rockstar's launcher services and the per-game stubs that hand off to the
    # real executable. The launcher's own UI is a generic "Launcher.exe", which
    # is deliberately not listed here; Rockstar detection never relies on it.
    "rockstarservice.exe", "socialclubhelper.exe", "rockstarerrorhandler.exe",
    "rockstarsteamhelper.exe", "playgtav.exe", "playrdr2.exe", "playgtaiv.exe"
    # PCSX2 and RPCS3 are deliberately not listed. Their PINE source outranks
    # window ancestry, and when PINE is off the emulator's window title is
    # still the only name a Playnite-launched game has.
}

# Executable names too generic to identify a game on their own. A GOG title
# whose exe is one of these is matched by full install path only.
GENERIC_EXE_NAMES = {
    "game.exe", "launcher.exe", "start.exe", "play.exe", "main.exe",
    "run.exe", "setup.exe", "config.exe", "client.exe", "app.exe"
}

# GOG Galaxy records every installed game here at install time.
GOG_REG_PATHS = (
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GOG.com\Games"),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\GOG.com\Games"),
)

# Battle.net has no per-game registry tree like GOG, but its installers write an
# ordinary uninstall entry per title carrying the name and install location.
UNINSTALL_REG_PATHS = (
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
)
BLIZZARD_PUBLISHER_HINTS = ("blizzard", "activision")
BATTLENET_CLIENT_NAMES = {"battle.net", "blizzard battle.net", "blizzard app"}

# Epic is deliberately absent from LAUNCHERS: its games are named from the log,
# not from window titles. This set is only used as a liveness signal.
EPIC_LAUNCHER_EXES = {"epicgameslauncher.exe"}

# Substrings used only by diagnostics to decide which running processes are
# worth listing as launcher-related. These must be specific: a bare "ea" token
# matched searchhost.exe, securityhealthservice.exe and veeam.endpoint.exe,
# reporting Windows Search and backup software as unknown game launchers.
LAUNCHER_FAMILY_TOKENS = (
    "playnite", "amazon games", "epicgames", "epicwebhelper",
    "galaxyclient", "galaxycommunication", "galaxyoverlay", "gog galaxy",
    "battle.net", "blizzard", "steam", "ubisoft", "uplay", "upc.exe",
    "eadesktop", "eabackgroundservice", "origin",
    "xbox", "gamingservices", "gamelaunchhelper", "gamebar",
    "riot", "league", "hyp.exe", "hoyoplay", "minecraft", "curseforge",
    "roblox", "bloxstrap", "fishstrap",
    "rockstar", "socialclub"
)

# Anything descended from these is never auto-detected while its platform is
# switched off, so Gaming Status Agent does not publish a competing state for
# games Home Assistant may already report natively. Steam's own HA integration
# reads the played game from the Steam Web API and works even while this machine
# is off. Enabling Steam clears this (see ACTIVE_EXCLUSIONS). Explicit Custom
# Games rules always apply: those are deliberate user configuration, not
# automatic detection.
EXCLUDED_ANCESTOR_EXES = {"steam.exe"}

# Programs whose windows are never a game, whatever their ancestry says. Window
# ancestry publishes a window's raw title, so a misattributed editor, document
# or chat window would otherwise send its title (a file name, a conversation)
# to Home Assistant. Checked on the window's own process, not its parents.
NON_GAME_EXES = {
    "notepad.exe", "notepad++.exe", "code.exe", "code - insiders.exe",
    "sublime_text.exe", "devenv.exe", "idea64.exe", "pycharm64.exe",
    "winword.exe", "excel.exe", "powerpnt.exe", "outlook.exe", "onenote.exe",
    "msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe",
    "vivaldi.exe", "librewolf.exe", "waterfox.exe", "floorp.exe", "thorium.exe",
    "iexplore.exe", "duckduckgo.exe", "thunderbird.exe", "olk.exe",
    "discord.exe", "slack.exe", "teams.exe", "ms-teams.exe",
    "telegram.exe", "whatsapp.exe", "whatsapp.root.exe",
    "explorer.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
    "windowsterminal.exe", "conhost.exe", "taskmgr.exe", "mmc.exe",
    "regedit.exe", "acrord32.exe", "acrobat.exe", "wordpad.exe",
    "python.exe", "pythonw.exe", "obs64.exe", "spotify.exe",
    # The browsers installed on this computer are added at startup: see
    # add_registered_browsers().
}

# Every browser that can be the default one registers itself here.
BROWSER_REG_PATHS = (
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Clients\StartMenuInternet"),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Clients\StartMenuInternet"),
)

BROWSER_SUFFIXES = (
    " - google chrome", " - mozilla firefox", " - microsoft edge",
    " - brave", " - opera", " - vivaldi", " - youtube", " - discord"
)


def is_browser_title(title):
    """Whether a window title is a web page's or a Discord channel's. Firefox
    puts an em dash before its name, and Edge a zero-width space inside its."""
    plain = title.lower().replace("\u2014", "-").replace("\u200b", "").rstrip()
    return plain.endswith(BROWSER_SUFFIXES)

# Top-level windows that carry a title but are never what a person is looking
# at. D3DProxyWindow is created by the Direct3D runtime and sits alongside the
# real game window, so a game can easily be published under this name instead.
JUNK_WINDOW_TITLES = {
    "d3dproxywindow", "msctfime ui", "default ime", "gdi+ window",
    "olemainthreadwndname", "program manager", "windows input experience",
    "nvidia geforce overlay", "directx shader cache"
}

# Win32 constants for the standard "would this appear in Alt+Tab?" test.
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
GW_OWNER = 4


class _WindowPlacement(ctypes.Structure):
    """Carries rcNormalPosition: a window's restored size, which stays correct
    while the window is minimized."""
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT)
    ]

# --- INIT TKINTER MAIN THREAD ---
ROOT = tk.Tk()
ROOT.withdraw()

# --- LOGGING ---
_logger = logging.getLogger("gsa")


def _init_logging():
    _logger.setLevel(logging.INFO)
    try:
        handler = RotatingFileHandler(
            DEBUG_LOG_FILE, maxBytes=1024 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
        _logger.addHandler(handler)
    except Exception:
        _logger.addHandler(logging.NullHandler())


def debug_log(message):
    try:
        _logger.info(message)
    except Exception:
        pass


# --- HELPER FUNCTIONS ---
def resource_path(relative_path):
    """A bundled file: inside the exe when frozen, else the repo's assets folder."""
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(BASE_DIR, os.pardir, "assets", relative_path)


def sanitize_topic_part(name):
    """MQTT topics cannot contain / + #, and an empty segment breaks discovery."""
    cleaned = re.sub(r'[^a-z0-9_]', '_', str(name).strip().lower().replace(" ", "_"))
    cleaned = cleaned.strip("_")
    return cleaned or "user"


def get_state_topic():
    return f"homeassistant/sensor/gsa_{PROFILE_SANITIZED}/state"


def get_config_topic():
    return f"homeassistant/sensor/gsa_{PROFILE_SANITIZED}/config"


# --- CREDENTIAL STORAGE (Windows DPAPI via ctypes, no extra dependency) ---
class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_call(func, data):
    """Run CryptProtectData / CryptUnprotectData. Returns None if unavailable."""
    try:
        buffer = ctypes.create_string_buffer(data, len(data))
        blob_in = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DataBlob()
        func.restype = wintypes.BOOL
        if not func(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def encrypt_secret(plaintext, what="MQTT password"):
    """Encrypt to a user+machine scoped blob. Falls back to plaintext if DPAPI fails."""
    if not plaintext:
        return ""
    blob = _dpapi_call(ctypes.windll.crypt32.CryptProtectData, plaintext.encode("utf-8"))
    if blob is None:
        debug_log(f"DPAPI encryption unavailable; storing the {what} as plaintext.")
        return plaintext
    return DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")


def decrypt_secret(stored, what="MQTT password", fix="Re-enter it in Connection Settings."):
    """Decrypt a stored secret. Plain values (first run, hand-edited) pass through."""
    if not isinstance(stored, str) or not stored.startswith(DPAPI_PREFIX):
        return stored if isinstance(stored, str) else ""
    try:
        blob = base64.b64decode(stored[len(DPAPI_PREFIX):])
    except Exception:
        return ""
    plain = _dpapi_call(ctypes.windll.crypt32.CryptUnprotectData, blob)
    if plain is None:
        # DPAPI blobs are scoped to this Windows user on this machine. A config
        # copied or cloud-synced from another PC cannot be decrypted here.
        debug_log(f"Could not decrypt the stored {what} (different user or machine). {fix}")
        return ""
    try:
        return plain.decode("utf-8")
    except Exception:
        return ""


# --- CONFIG PERSISTENCE ---
def _coerce_int(value, default, low, high):
    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    return result if low <= result <= high else default


def load_config():
    """Read config from disk, merged over defaults and coerced to safe values."""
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

    # The device name is the MQTT topic, the entity id and the fallback profile.
    # Blank, whitespace or a non-string silently produced an empty Profile Name
    # and moved the sensor to the generic sensor.gsa_user topic, so it is
    # repaired here rather than being allowed downstream.
    device_name = _clean_name(merged.get("HA_DEVICE_NAME"))
    if not device_name:
        device_name = DEFAULT_CONFIG["HA_DEVICE_NAME"]
        debug_log(f"HA_DEVICE_NAME is blank; falling back to {device_name!r}.")
    merged["HA_DEVICE_NAME"] = device_name

    merged["MQTT_PORT"] = _coerce_int(merged.get("MQTT_PORT"), 1883, 1, 65535)
    merged["POLL_INTERVAL"] = _coerce_int(merged.get("POLL_INTERVAL"), 5, 1, 3600)
    merged["MQTT_TLS"] = bool(merged.get("MQTT_TLS"))

    # Custom ships off, but a config written before the toggle existed and
    # carrying rules was relying on them running. Switching it on here keeps
    # those working across the upgrade; once the key is present the user's own
    # choice is what counts, including turning it back off with rules defined.
    if "ENABLE_CUSTOM" not in data and data.get("CUSTOM_GAMES"):
        debug_log("Existing Custom Games rules found; enabling the Custom platform.")
        merged["ENABLE_CUSTOM"] = True

    # A hand-edited config can carry "false" or 0 here; bool("false") is True,
    # so the string forms are resolved before coercing.
    for enable_key in (*PLATFORM_ENABLE_KEYS.values(), "UBISOFT_ACHIEVEMENTS",
                       "CHECK_FOR_UPDATES", "AUTO_INSTALL_UPDATES", "ALLOW_DIAGNOSTICS"):
        raw = merged.get(enable_key, DEFAULT_CONFIG[enable_key])
        if isinstance(raw, str):
            raw = raw.strip().lower() not in ("", "0", "false", "no", "off")
        merged[enable_key] = bool(raw)
    merged["MQTT_PASS"] = decrypt_secret(merged.get("MQTT_PASS", ""))

    if merged.get("CONNECTION") not in ("mqtt", "server"):
        merged["CONNECTION"] = "mqtt"
    for key in ("SERVER_URL", "SERVER_LABEL", "SERVER_PROFILE", "SERVER_HOME_URL"):
        if not isinstance(merged.get(key), str):
            merged[key] = ""
    merged["SERVER_TOKEN"] = decrypt_secret(merged.get("SERVER_TOKEN", ""), "Gaming Status Server pairing",
                                            "Pair again with a new invite.")

    # Only https is fetchable here. Plain http let anyone on the network rewrite
    # the game names, and file://, ftp://, a bare path or a non-string would be
    # handed straight to urlopen; all of them silently become the default.
    catalog = merged.get("CATALOG_URL")
    catalog = catalog.strip() if isinstance(catalog, str) else ""
    if not catalog.lower().startswith("https://"):
        if catalog:
            debug_log(f"Ignoring CATALOG_URL {catalog!r}: only https URLs are allowed.")
        catalog = DEFAULT_CATALOG_URL
    merged["CATALOG_URL"] = catalog

    if not isinstance(merged.get("CUSTOM_GAMES"), list):
        debug_log("CUSTOM_GAMES is not a list; ignoring it.")
        merged["CUSTOM_GAMES"] = []
    merged["CUSTOM_GAMES"] = [g for g in merged["CUSTOM_GAMES"] if isinstance(g, dict)]

    if not isinstance(merged.get("UBISOFT_OVERRIDES"), dict):
        debug_log("UBISOFT_OVERRIDES is not an object; ignoring it.")
        merged["UBISOFT_OVERRIDES"] = {}

    return merged


def save_config(config=None):
    """Write config atomically so a crash mid-write cannot truncate the file."""
    source = CONFIG if config is None else config
    to_write = dict(source)
    to_write["MQTT_PASS"] = encrypt_secret(source.get("MQTT_PASS", ""))
    to_write["SERVER_TOKEN"] = encrypt_secret(source.get("SERVER_TOKEN", ""), "Gaming Status Server pairing")

    tmp_path = CONFIG_FILE + ".tmp"
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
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


def get_epic_mapping():
    """Map Epic AppName -> {title, exe, namespace}. The executable comes from the
    manifest's LaunchExecutable and is what lets the poller tell when a game has
    exited; namespace (CatalogNamespace) identifies its Epic achievements."""
    mapping = {}
    if not os.path.exists(EPIC_MANIFEST_DIR):
        return mapping
    try:
        filenames = os.listdir(EPIC_MANIFEST_DIR)
    except OSError as e:
        debug_log(f"Could not list Epic manifests: {e}")
        return mapping
    for filename in filenames:
        if filename.endswith(".item"):
            try:
                with open(os.path.join(EPIC_MANIFEST_DIR, filename), 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if data.get("AppName") and data.get("DisplayName"):
                    launch_exe = data.get("LaunchExecutable", "") or ""
                    mapping[data["AppName"]] = {
                        "title": data["DisplayName"],
                        "exe": os.path.basename(launch_exe.replace("\\", "/")).lower(),
                        "namespace": str(data.get("CatalogNamespace") or "").strip()
                    }
            except Exception:
                pass
    return mapping


def epic_uninstall_title(app_name):
    """The name the new Epic launcher gave a game in Windows' installed apps."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
                            rf"\EpicGames-{app_name}") as key:
            return _reg_value(key, "DisplayName")
    except OSError:
        return ""


def refresh_epic_installs():
    """Look for changes to the new Epic launcher's games. Does nothing where
    only the old launcher is used."""
    global EPIC_BY_DIR, EPIC_SANDBOX_BY_TITLE
    if EPIC_INSTALLS.refresh():
        games = [(folder, title[:MAX_TITLE_LEN], namespace)
                 for folder, title, namespace in EPIC_INSTALLS.games]
        EPIC_BY_DIR = {_normalised_dir(folder): title for folder, title, _ in games}
        EPIC_SANDBOX_BY_TITLE = {title: namespace for _, title, namespace in games if namespace}


def _reg_value(key, name):
    try:
        value, _ = winreg.QueryValueEx(key, name)
        return str(value).strip() if value else ""
    except OSError:
        return ""


EPIC_INSTALLS = gsa_epic.EpicInstalls([EPIC_NEW_DIR], debug_log, epic_uninstall_title)


def _enum_subkeys(hive, reg_path):
    """Yield (subkey_name, open_subkey) pairs, skipping anything unreadable."""
    try:
        with winreg.OpenKey(hive, reg_path) as parent:
            try:
                count = winreg.QueryInfoKey(parent)[0]
            except OSError:
                return
            names = []
            for i in range(count):
                try:
                    names.append(winreg.EnumKey(parent, i))
                except OSError:
                    continue
            for sub_name in names:
                try:
                    with winreg.OpenKey(parent, sub_name) as sub:
                        yield sub_name, sub
                except OSError:
                    continue
    except OSError:
        return


def add_registered_browsers():
    """Add the browsers Windows knows about to NON_GAME_EXES. This covers ones
    with a name too short or too common to list there, such as Zen and Arc."""
    found = set()
    for hive, reg_path in BROWSER_REG_PATHS:
        for _, sub in _enum_subkeys(hive, reg_path):
            try:
                with winreg.OpenKey(sub, r"shell\open\command") as key:
                    command = _reg_value(key, "")
            except OSError:
                continue
            match = re.match(r'"?([^"]*?\.exe)(?:["\s]|$)', command, re.IGNORECASE)
            if match:
                found.add(re.split(r"[\\/]", match.group(1))[-1].lower())
    # Opera registers its "launcher.exe", a name games use too.
    NON_GAME_EXES.update(found - GENERIC_EXE_NAMES - set(KNOWN_GAME_EXES))


def _normalised_dir(path):
    """Absolute, case-folded, with a trailing separator so that a prefix test
    cannot match a sibling folder sharing a name prefix."""
    return os.path.join(os.path.normcase(os.path.abspath(path)), "")


def get_gog_mapping():
    """Map installed GOG games to their executables using the registry entries
    GOG Galaxy writes at install time.

    Matching on the process rather than on launcher ancestry matters here: GOG
    games are DRM free and are often started straight from a shortcut, with
    Galaxy never running at all.

    Returns (by_path, by_name, id_by_title).
    """
    by_path, by_name, id_by_title = {}, {}, {}
    for hive, reg_path in GOG_REG_PATHS:
        for key_name, game_key in _enum_subkeys(hive, reg_path):
            try:
                name = _reg_value(game_key, "gameName")
                exe_path = _reg_value(game_key, "exe")
                exe_file = _reg_value(game_key, "exeFile")
                install_dir = _reg_value(game_key, "path")

                if not name:
                    continue
                # Each game's key is named after its product ID, which the
                # gameID value repeats.
                product_id = str(_reg_value(game_key, "gameID") or key_name).strip()
                if product_id.isdigit():
                    id_by_title.setdefault(name, product_id)
                if not exe_path and install_dir and exe_file:
                    exe_path = os.path.join(install_dir, exe_file)
                if exe_path:
                    by_path[os.path.normcase(os.path.abspath(exe_path))] = name

                base = os.path.basename((exe_file or exe_path or "").replace("\\", "/")).lower()
                if base and base not in GENERIC_EXE_NAMES:
                    by_name.setdefault(base, name)
            except Exception:
                continue

    debug_log(f"Found {len(by_path)} installed GOG games in the registry.")
    return by_path, by_name, id_by_title


def get_battlenet_mapping():
    """Map install directory -> Blizzard game name from Windows uninstall entries.

    Battle.net keeps no per-game registry tree the way GOG does, but every title
    it installs leaves an ordinary uninstall entry carrying a display name and an
    install location. Recognising a game by the folder its process runs from also
    works when the game was started outside the Battle.net client.
    """
    mapping = {}
    for hive, reg_path in UNINSTALL_REG_PATHS:
        for _, sub in _enum_subkeys(hive, reg_path):
            try:
                publisher = _reg_value(sub, "Publisher").lower()
                if not any(hint in publisher for hint in BLIZZARD_PUBLISHER_HINTS):
                    continue

                name = _reg_value(sub, "DisplayName")
                location = _reg_value(sub, "InstallLocation")
                if not name or not location:
                    continue
                # The launcher itself also has an uninstall entry.
                if name.strip().lower() in BATTLENET_CLIENT_NAMES:
                    continue
                if not os.path.isdir(location):
                    continue

                mapping[_normalised_dir(location)] = name[:MAX_TITLE_LEN]
            except Exception:
                continue

    debug_log(f"Found {len(mapping)} installed Battle.net games in the registry.")
    return mapping


def find_game_by_install_dir(processes, dir_map):
    """Return the name of a running game located inside a known install folder.

    dir_map keys are _normalised_dir() paths (case-folded, trailing
    separator) and resolved process paths are normalised the same way, so a
    process is inside an install folder exactly when one of its parent folders
    is a key. Looking those few parents up beats testing every installed game
    against every process. If install folders are nested, the innermost wins.
    """
    if not dir_map:
        return None
    for exe_name, _, resolved in processes:
        if not resolved or exe_name in IGNORE_EXES:
            continue
        end = resolved.rfind(os.sep)
        while end >= 0:
            name = dir_map.get(resolved[:end + 1])
            if name is not None:
                return name
            end = resolved.rfind(os.sep, 0, end)
    return None


def _clean_xbox_title(name):
    """Drop the platform suffix Store listings carry: "Doom Eternal - PC"."""
    return re.sub(r'\s*(?:-\s*PC|\(PC\)|for Windows(?: 10)?)\s*$', '', name,
                  flags=re.IGNORECASE).strip() or name


def find_xbox_games_folder_game(processes):
    """Name a game running from <drive>:\\XboxGames\\<Game>\\Content.

    The registry's PackageRootFolder for these points into WindowsApps, which
    is only a mount of the real install, so the process path never matches it.
    The Xbox app names the folder after the game's Store title, so the folder
    name is used, preferring the scanned display name when they agree.
    """
    names_by_folder = {_clean_xbox_title(n).lower(): n for n in XBOX_BY_DIR.values()}
    for exe_name, exe_path, _ in processes:
        if not exe_path or exe_name in IGNORE_EXES:
            continue
        parts = os.path.normpath(exe_path).split(os.sep)
        lowered = [p.lower() for p in parts]
        if XBOX_GAMES_DIR_NAME not in lowered:
            continue
        index = lowered.index(XBOX_GAMES_DIR_NAME)
        # Needs a folder beneath the game folder, i.e. an actual file inside it.
        if index + 2 >= len(parts):
            continue
        folder = parts[index + 1]
        title = names_by_folder.get(_clean_xbox_title(folder).lower(), folder)
        return _clean_xbox_title(title)[:MAX_TITLE_LEN]
    return None


# (package root, exe name) -> whether that file exists, so the per-tick
# fallback below touches the disk once per pair rather than every poll.
_XBOX_EXE_CACHE = {}


def find_xbox_game(processes):
    """Return the name of a running Xbox / Store game, or None.

    Store games commonly run as protected processes whose path psutil cannot
    read, and find_game_by_install_dir skips those. For them, test whether a
    file of that name exists in the package root instead. os.path.exists on a
    known name works inside WindowsApps without elevation.
    """
    found = find_game_by_install_dir(processes, XBOX_BY_DIR)
    if found:
        return found
    found = find_xbox_games_folder_game(processes)
    if found or not XBOX_BY_DIR:
        return found
    for exe_name, exe_path, _ in processes:
        if exe_path or not exe_name or exe_name in IGNORE_EXES:
            continue
        for root, name in XBOX_BY_DIR.items():
            key = (root, exe_name)
            if key not in _XBOX_EXE_CACHE:
                _XBOX_EXE_CACHE[key] = os.path.exists(os.path.join(root, exe_name))
            if _XBOX_EXE_CACHE[key]:
                return name
    return None


def find_gog_game(processes):
    """Return the name of a running GOG game, or None.

    processes is a list of (exe_name_lower, full_path, normalised_path).
    """
    for _, _, key in processes:
        if key and key in GOG_BY_PATH:
            return GOG_BY_PATH[key]

    # Elevated games hide their path from psutil, and a game moved after install
    # no longer matches by path, so fall back to the executable name.
    for exe_name, _, _ in processes:
        if exe_name in GOG_BY_NAME:
            return GOG_BY_NAME[exe_name]
    return None


# Steam's client registry. RunningAppID is the appid of the game Steam believes
# is running right now, and 0 when none is. Apps\<id>\Running is the per-game
# form of the same thing, and those keys also carry the display Name.
STEAM_REG_PATH = r"Software\Valve\Steam"
STEAM_APPS_REG_PATH = r"Software\Valve\Steam\Apps"

# libraryfolders.vdf and the .acf manifests are Valve's KeyValues format. Every
# field this needs is a flat "key" "value" pair, so a line regex reads them
# without pulling in a VDF parser. Nested blocks are simply not matched.
VDF_PAIR_RE = re.compile(r'^\s*"([^"]+)"\s+"([^"]*)"\s*$')

# Microsoft writes one subkey per installed package here, readable by the
# signed-in user. Program Files\WindowsApps itself is ACL-locked and cannot be
# listed without elevation, so this is how installed Store games are found.
APPMODEL_REG_PATH = (r"Software\Classes\Local Settings\Software\Microsoft"
                     r"\Windows\CurrentVersion\AppModel\Repository\Packages")

# Files that mark a package as a game rather than an ordinary Store app.
# MicrosoftGame.config is the GDK game manifest; gamelaunchhelper.exe is the
# shim every Game Pass PC title is launched through.
XBOX_GAME_MARKERS = ("MicrosoftGame.config", "gamelaunchhelper.exe")

# Xbox infrastructure packages, matched by package name (the part before the
# first "_"). Some ship a game marker, and their processes run constantly, so
# without this Gaming Services was reported in place of the real game.
XBOX_NON_GAME_PACKAGES = {
    "microsoft.gamingservices", "microsoft.gamingapp", "microsoft.xboxapp",
    "microsoft.xboxgamingoverlay", "microsoft.xboxgameoverlay",
    "microsoft.xboxidentityprovider", "microsoft.xboxspeechtotextoverlay",
    "microsoft.xbox.tcui", "microsoft.gameinput",
}

# System packages live under the Windows folder and are never games. Games are
# not confined to WindowsApps: the Xbox app installs them to <drive>:\XboxGames
# (or any folder the user picks), so the marker file is the real test.
WINDOWS_DIR = _normalised_dir(os.environ.get("SystemRoot", r"C:\Windows"))

# The Xbox app's default install folder. Only games are installed there, so a
# package under it counts even without a marker file; older Game Pass titles
# packaged before the GDK carry neither marker.
XBOX_GAMES_DIR_NAME = "xboxgames"


def _read_vdf_pairs(path):
    """Yield (key_lowercase, value) for every flat pair in a KeyValues file."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for raw_line in f:
                match = VDF_PAIR_RE.match(raw_line)
                if match:
                    yield match.group(1).lower(), match.group(2)
    except OSError:
        return


def get_steam_library_paths(steam_root):
    """Every Steam library folder on this machine, including the default one.

    Games are routinely installed to a second drive, so reading only the Steam
    install folder would miss most of a large collection.
    """
    libraries = []
    seen = set()

    def add(path):
        if not path:
            return
        try:
            resolved = os.path.normcase(os.path.abspath(path))
        except Exception:
            return
        if resolved not in seen and os.path.isdir(resolved):
            seen.add(resolved)
            libraries.append(path)

    add(steam_root)
    vdf_path = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    # In the current format each library is a block with its own "path"; the
    # older format numbered them "1", "2" and so on with the path as the value.
    for key, value in _read_vdf_pairs(vdf_path):
        if key == "path" or key.isdigit():
            add(value.replace("\\\\", "\\"))
    return libraries


def get_steam_mapping():
    """Map installed Steam games from the .acf manifests Steam writes per game.

    Returns (by_dir, by_appid). Reading the manifests rather than the Steam Web
    API means no API key, no internet and no public profile is needed, and a
    game is named correctly the moment it is installed.
    """
    by_dir, by_appid = {}, {}
    STEAM_SCAN_INFO.update({"root": "", "libraries": [], "games": 0})

    steam_root = ""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, STEAM_REG_PATH) as key:
                steam_root = _reg_value(key, "SteamPath") or _reg_value(key, "InstallPath")
        except OSError:
            continue
        if steam_root:
            break

    if not steam_root or not os.path.isdir(steam_root):
        debug_log("Steam does not appear to be installed; skipping its game scan.")
        return by_dir, by_appid

    STEAM_SCAN_INFO["root"] = steam_root
    libraries = get_steam_library_paths(steam_root)
    STEAM_SCAN_INFO["libraries"] = list(libraries)

    for library in libraries:
        steamapps = os.path.join(library, "steamapps")
        try:
            filenames = os.listdir(steamapps)
        except OSError:
            continue

        for filename in filenames:
            if not (filename.startswith("appmanifest_") and filename.endswith(".acf")):
                continue
            fields = dict(_read_vdf_pairs(os.path.join(steamapps, filename)))
            appid = fields.get("appid", "").strip()
            name = fields.get("name", "").strip()
            install_dir = fields.get("installdir", "").strip()
            if not name:
                continue

            name = name[:MAX_TITLE_LEN]
            if appid:
                by_appid[appid] = name
            if install_dir:
                by_dir[_normalised_dir(os.path.join(steamapps, "common", install_dir))] = name

    STEAM_SCAN_INFO["games"] = len(by_appid) or len(by_dir)
    debug_log(f"Found {len(by_appid)} installed Steam games across "
              f"{len(libraries)} librar{'y' if len(libraries) == 1 else 'ies'}.")
    return by_dir, by_appid


def steam_app_name(appid):
    """The name of a running Steam game. One installed since startup isn't in
    the list yet, so the manifests are read again, at most every few minutes
    for the same game: Steam may still be writing it."""
    global STEAM_BY_DIR, STEAM_BY_APPID
    name = STEAM_BY_APPID.get(appid)
    if name:
        return name
    # A shortcut added by hand has an ID above any store game's, and never has
    # a manifest.
    if appid.isdigit() and int(appid) <= STEAM_MAX_STORE_APPID:
        last_miss = STEAM_MISSES.get(appid)
        if last_miss is None or time.monotonic() - last_miss >= STEAM_MISS_RESCAN_SECONDS:
            STEAM_BY_DIR, STEAM_BY_APPID = get_steam_mapping()
            name = STEAM_BY_APPID.get(appid)
            if name:
                STEAM_MISSES.pop(appid, None)
                debug_log(f"Steam app {appid} was installed since startup: {name}")
                return name
            STEAM_MISSES[appid] = time.monotonic()
    return f"Steam App {appid}"


def find_steam_running_game():
    """Name of the Steam game Steam itself reports as running, or None.

    This is the authoritative signal: it is what Steam tells its own overlay and
    friends list, so it is right even for a game started from a desktop shortcut
    or installed outside steamapps\\common.
    """
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STEAM_REG_PATH) as key:
            value, _ = winreg.QueryValueEx(key, "RunningAppID")
            running_appid = str(value).strip()
    except OSError:
        running_appid = None

    if running_appid is not None:
        # Present means authoritative: 0 is Steam saying nothing is running.
        if running_appid and running_appid != "0":
            return steam_app_name(running_appid)
        return None

    # RunningAppID is not written by every client build, so fall back to the
    # per-game Running flag. These keys also carry the name, which covers a
    # game that has no manifest in any library we could read. This walks every
    # app key, so it runs only for those builds, never merely because nothing
    # is running.
    for appid, sub in _enum_subkeys(winreg.HKEY_CURRENT_USER, STEAM_APPS_REG_PATH):
        try:
            if _reg_value(sub, "Running") not in ("1", "True"):
                continue
            name = _reg_value(sub, "Name") or steam_app_name(appid.strip())
            return name[:MAX_TITLE_LEN]
        except Exception:
            continue
    return None


def _load_indirect_string(value):
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        result = ctypes.windll.shlwapi.SHLoadIndirectString(
            ctypes.c_wchar_p(value), buffer, len(buffer), None)
        if result == 0 and buffer.value.strip():
            return buffer.value.strip()
    except Exception:
        pass
    return ""


def _resolve_indirect_string(value, package_full_name=""):
    """Resolve a localised Store display name to its literal title.

    Store packages usually store a resource reference rather than the title,
    either as @{PackageFullName?ms-resource://...} or as a bare
    "ms-resource:Name" relative to the package. Returns "" when it cannot be
    resolved, so the caller falls back rather than publishing the raw URI.
    """
    if value.startswith("@{"):
        return _load_indirect_string(value)
    if not value.lower().startswith("ms-resource:"):
        return value
    if not package_full_name:
        return ""

    resource = value[len("ms-resource:"):].lstrip("/")
    package_name = package_full_name.split("_")[0]
    if resource.lower().startswith(package_name.lower() + "/"):
        candidates = [f"ms-resource://{resource}"]
    elif "/" in resource:
        candidates = [f"ms-resource:///{resource}"]
    else:
        # Bare names usually live in the Resources map, occasionally at the root.
        candidates = [f"ms-resource://{package_name}/Resources/{resource}",
                      f"ms-resource:///Resources/{resource}",
                      f"ms-resource://{package_name}/{resource}"]
    for uri in candidates:
        resolved = _load_indirect_string(f"@{{{package_full_name}?{uri}}}")
        if resolved and not resolved.lower().startswith("ms-resource:"):
            return resolved
    return ""


def _package_family_title(package_full_name):
    """Last-resort title from a package name: 'Publisher.SomeGame_1.0_x64__hash'
    becomes 'SomeGame'. Better on the sensor than a raw package identifier."""
    stem = package_full_name.split("_")[0]
    leaf = stem.split(".")[-1] if "." in stem else stem
    spaced = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', leaf).strip()
    return (spaced or leaf)[:MAX_TITLE_LEN]


def get_xbox_mapping():
    """Map installed Xbox / Microsoft Store games to their package folders.

    Returns {normalised package root -> game name}, in the same shape as the
    Battle.net map so find_game_by_install_dir() can consume it unchanged.

    Only packages carrying a game marker file are kept, which is what stops
    Calculator, Photos and every other Store app from being reported as a game.
    """
    mapping = {}
    packages = 0
    unnamed = 0
    XBOX_OTHER_ROOTS.clear()
    _XBOX_EXE_CACHE.clear()

    for package_full_name, sub in _enum_subkeys(winreg.HKEY_CURRENT_USER, APPMODEL_REG_PATH):
        packages += 1
        try:
            if package_full_name.split("_")[0].lower() in XBOX_NON_GAME_PACKAGES:
                continue
            root = _reg_value(sub, "PackageRootFolder")
            if not root:
                continue

            # System packages are skipped before touching the disk at all.
            if _normalised_dir(root).startswith(WINDOWS_DIR):
                continue

            if not os.path.isdir(root):
                continue
            # Every other package root is kept, unnamed, so diagnostics can say
            # which package a running game belongs to when it was not counted.
            XBOX_OTHER_ROOTS[_normalised_dir(root)] = package_full_name

            # os.path.exists on a known filename succeeds inside WindowsApps
            # where listing the directory does not, so no elevation is needed.
            parts = {part.lower() for part in os.path.normpath(root).split(os.sep)}
            if XBOX_GAMES_DIR_NAME not in parts and not any(
                    os.path.exists(os.path.join(root, marker))
                    for marker in XBOX_GAME_MARKERS):
                continue
            del XBOX_OTHER_ROOTS[_normalised_dir(root)]

            name = _resolve_indirect_string(_reg_value(sub, "DisplayName"),
                                            package_full_name)
            if not name:
                name = _package_family_title(package_full_name)
                unnamed += 1

            mapping[_normalised_dir(root)] = _clean_xbox_title(name)[:MAX_TITLE_LEN]
        except Exception:
            continue

    XBOX_SCAN_INFO.update({"packages": packages, "games": len(mapping), "unnamed": unnamed})
    debug_log(f"Found {len(mapping)} installed Xbox/Store games "
              f"among {packages} packages.")
    return mapping


UPLAY_KEY_PREFIX = "uplay install "
# The launcher's own uninstall entry, not a game.
UBISOFT_CLIENT_NAMES = {"uplay", "ubisoft connect", "ubisoft game launcher"}


def get_ubisoft_registry_names():
    """Map Uplay game id -> display name from Windows uninstall entries.

    Ubisoft Connect registers each installed game as "Uplay Install <id>". This
    used to scan only the 32-bit HKLM view with every error silently swallowed,
    so a miss was indistinguishable from there being nothing to find.

    Returns (mapping, unmatched) where unmatched lists Ubisoft-published entries
    that did NOT fit the expected pattern. That list is what would reveal a
    changed naming scheme, rather than leaving it to guesswork.
    """
    mapping = {}
    unmatched = []
    for hive, reg_path in UNINSTALL_REG_PATHS:
        for sub_name, sub in _enum_subkeys(hive, reg_path):
            try:
                if sub_name.lower().startswith(UPLAY_KEY_PREFIX):
                    game_id = sub_name[len(UPLAY_KEY_PREFIX):].strip()
                    display_name = _reg_value(sub, "DisplayName")
                    if not game_id:
                        continue
                    if not display_name:
                        debug_log(f"Uninstall entry {sub_name!r} has no DisplayName; skipped.")
                        continue
                    mapping.setdefault(game_id, str(display_name)[:MAX_TITLE_LEN])
                elif "ubisoft" in _reg_value(sub, "Publisher").lower():
                    # Publisher alone is far too loose: a Ubisoft-published game
                    # bought on Steam, GOG or Epic also matches, and reporting
                    # those as "possibly missed" sends people chasing nothing.
                    # A genuine Ubisoft Connect entry is uninstalled by Ubisoft's
                    # own uninstaller, so key on that instead.
                    uninstall = _reg_value(sub, "UninstallString").lower()
                    if "uplay" not in uninstall and "ubisoft" not in uninstall:
                        continue
                    names = {sub_name.strip().lower(),
                             _reg_value(sub, "DisplayName").strip().lower()}
                    if names & UBISOFT_CLIENT_NAMES:
                        continue
                    unmatched.append(sub_name)
            except Exception:
                continue
    return mapping, unmatched


class _CatalogFresh(Exception):
    """The in-memory catalog is recent enough; skips the download."""


def _flatten_catalog(raw_data):
    """Catalog is {category: {id: title}}, with a legacy flat {id: title} form."""
    mapping = {}
    if not isinstance(raw_data, dict):
        raise ValueError("catalog root is not an object")
    for category, games in raw_data.items():
        if isinstance(games, dict):
            for game_id, title in games.items():
                mapping[str(game_id)] = str(title)[:MAX_TITLE_LEN]
        else:
            mapping[str(category)] = str(games)[:MAX_TITLE_LEN]
    return mapping


# The downloaded catalog, kept between restarts. Every Save & Apply restarts the
# services, and re-downloading each time held the settings window for up to the
# full timeout. Refreshed when older than this, or when the URL changes.
CATALOG_MAX_AGE_SECONDS = 6 * 3600
_CATALOG_CACHE = {"url": None, "mapping": None, "fetched": 0.0}


def get_ubisoft_install_dir():
    """Ubisoft Connect's install folder (it also holds a cache), from the
    registry, else the default location."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Ubisoft\Launcher") as key:
            install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
            if install_dir:
                return install_dir
    except Exception:
        pass
    return r"C:\Program Files (x86)\Ubisoft\Ubisoft Game Launcher"


def get_ubisoft_info():
    mapping = {}
    log_dir = os.path.join(get_ubisoft_install_dir(), "logs")

    # 1. Fetch Latest Community Database
    catalog_url = CONFIG.get("CATALOG_URL") or DEFAULT_CATALOG_URL
    cached_catalog = _CATALOG_CACHE["mapping"]
    try:
        if (cached_catalog and _CATALOG_CACHE["url"] == catalog_url
                and time.monotonic() - _CATALOG_CACHE["fetched"] < CATALOG_MAX_AGE_SECONDS):
            mapping = dict(cached_catalog)
            raise _CatalogFresh()
        req = urllib.request.Request(
            catalog_url,
            headers={'User-Agent': 'Gaming-Status-Agent/1.0'}
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            # Bounded read: never pull an unbounded remote body into memory.
            content = response.read(MAX_CATALOG_BYTES + 1)
            if len(content) > MAX_CATALOG_BYTES:
                raise ValueError("catalog exceeds size limit")
            mapping = _flatten_catalog(json.loads(content.decode('utf-8')))

        if mapping:
            _CATALOG_CACHE.update({"url": catalog_url, "mapping": dict(mapping),
                                   "fetched": time.monotonic()})
            try:
                with open(UBI_CACHE_FILE, 'w', encoding='utf-8') as f:
                    json.dump(mapping, f, indent=4)
            except Exception as e:
                debug_log(f"Could not write Ubisoft cache: {e}")
            debug_log(f"Successfully downloaded remote Ubisoft database ({len(mapping)} games).")

    except _CatalogFresh:
        pass
    except Exception as e:
        debug_log(f"Failed to fetch Ubisoft catalog from {catalog_url}: {e}")
        if os.path.exists(UBI_CACHE_FILE):
            try:
                with open(UBI_CACHE_FILE, 'r', encoding='utf-8') as f:
                    cached = json.load(f)
                if isinstance(cached, dict):
                    mapping = {str(k): str(v)[:MAX_TITLE_LEN] for k, v in cached.items()}
            except Exception:
                pass

    # 2. Add Windows Uninstall Registry as a backup.
    # start_services() calls this function unprotected, so a registry surprise
    # here must never prevent Gaming Status Agent from starting.
    try:
        reg_names, unmatched = get_ubisoft_registry_names()
    except Exception as e:
        debug_log(f"Ubisoft registry scan failed: {e}")
        reg_names, unmatched = {}, []
    added = sum(1 for game_id in reg_names if game_id not in mapping)
    for game_id, display_name in reg_names.items():
        mapping.setdefault(game_id, display_name)

    UBISOFT_REGISTRY_INFO["matched"] = len(reg_names)
    UBISOFT_REGISTRY_INFO["added"] = added
    UBISOFT_REGISTRY_INFO["unmatched"] = unmatched
    UBISOFT_REGISTRY_INFO["names"] = sorted(
        f"{game_id} = {name}" for game_id, name in reg_names.items())
    debug_log(f"Ubisoft registry: {len(reg_names)} 'Uplay Install' entries found, "
              f"{added} added to the mapping.")
    if unmatched:
        # Names the Ubisoft-published entries that did not fit the expected
        # pattern, which is the only way to discover a changed naming scheme.
        debug_log(f"Ubisoft-published uninstall entries not matching "
                  f"'Uplay Install <id>': {', '.join(unmatched[:10])}")

    # 3. Add Custom Config Overrides (Manual Fallback)
    overrides = CONFIG.get("UBISOFT_OVERRIDES", {})
    for str_id, name in overrides.items():
        mapping[str(str_id)] = str(name)[:MAX_TITLE_LEN]

    UBISOFT_REGISTRY_INFO["total"] = len(mapping)
    return log_dir, mapping


_EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_USER32 = None


def _user32():
    """user32 with its signatures declared, set up once rather than every poll."""
    global _USER32
    if _USER32 is not None:
        return _USER32
    user32 = ctypes.windll.user32
    EnumWindowsProc = _EnumWindowsProc

    user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WindowPlacement)]
    user32.GetWindowPlacement.restype = wintypes.BOOL
    _USER32 = user32
    return user32


def get_active_window_titles():
    user32 = _user32()
    titles = []

    def foreach_window(hwnd, lParam):
        if not user32.IsWindowVisible(hwnd):
            return True

        # The standard Alt+Tab test: a real application window has no owner and
        # is not a tool window. Direct3D proxies and other helper windows fail
        # it, which is what kept D3DProxyWindow out of the running.
        if user32.GetWindow(hwnd, GW_OWNER):
            return True
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if (ex_style & WS_EX_TOOLWINDOW) and not (ex_style & WS_EX_APPWINDOW):
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        title = buff.value
        if title.strip().lower() in JUNK_WINDOW_TITLES:
            return True

        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        # A minimized window reports a meaningless off-screen rect a few dozen
        # pixels across. Alt-tabbing out of a game would otherwise shrink it
        # below the other candidates and change which title gets published, so
        # use the restored size instead.
        if user32.IsIconic(hwnd):
            placement = _WindowPlacement()
            placement.length = ctypes.sizeof(_WindowPlacement)
            if user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
                rect = placement.rcNormalPosition

        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width <= 1 or height <= 1:
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        titles.append({"title": title, "pid": pid.value, "area": width * height})
        return True

    try:
        user32.EnumWindows(_EnumWindowsProc(foreach_window), 0)
    except Exception as e:
        debug_log(f"EnumWindows failed: {e}")
    return titles


def publish_global_state(status, game_title, launcher_name, wait=False):
    global GLOBAL_STATE

    game_title = str(game_title)[:MAX_TITLE_LEN]

    with STATE_LOCK:
        if (GLOBAL_STATE["game"] == game_title
                and GLOBAL_STATE["status"] == status
                and GLOBAL_STATE["launcher"] == (launcher_name if status == "playing" else "None")):
            return

        # Derive the profile from the launcher we are actually going to publish,
        # not from the argument, so Launcher and Profile Name always agree.
        effective_launcher = launcher_name if status == "playing" else "None"
        active_profile = profile_for_launcher(effective_launcher)

        start_time = GLOBAL_STATE["start_time"]
        # Restart the clock whenever a different game begins, not only on
        # idle -> playing. Switching games directly would otherwise inherit
        # the previous game's start time.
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

        payload = {
            "Profile Name": active_profile,
            "Game Title": game_title,
            "Launcher": GLOBAL_STATE["launcher"],
            "Start Time": start_time,
            "End Time": end_time,
            "Machine": MACHINE_NAME,
            "OS": "Windows",
            "Epic Sandbox ID": epic_sandbox_id(GLOBAL_STATE["launcher"], game_title),
            "GOG Game ID": gog_game_id(GLOBAL_STATE["launcher"], game_title),
            "Console": console_for(GLOBAL_STATE["launcher"], game_title),
            "Ubisoft Game ID": ubisoft_game_id(GLOBAL_STATE["launcher"]),
            "Ubisoft Topic": ubisoft_topic_field(),
            **_agent_fields(running=True)
        }

    debug_log(f"Attempting to publish via {link_name()}: {game_title} on {launcher_name}")
    _publish_payload(payload, wait=wait)


def _publish_raw(topic, data):
    """Publish a retained message (bytes or str) on any topic. Returns True
    once it's handed to a connected client, so callers can retry later."""
    mqtt_client = client
    if not mqtt_client:
        return False
    try:
        info = mqtt_client.publish(topic, data, qos=1, retain=True)
        return info.rc == mqtt.MQTT_ERR_SUCCESS
    except Exception as e:
        debug_log(f"{link_name()} publish to {topic} failed: {e}")
        _rebuild_mqtt_if_wakeup_broken(mqtt_client, e)
        return False


def _agent_fields(running):
    """Which Agent sent the state, and whether it's still running. Idle and
    stopped both show "Offline" as the game, so without this nothing reading
    the broker (such as Gaming Status Server) could tell them apart."""
    return {
        "Agent": "windows",
        "Agent Version": GSA_VERSION,
        "Agent Status": "Running" if running else "Stopped",
    }


def _offline_payload():
    """The Agent has stopped: its last will, and the final state on Quit."""
    return {
        "Profile Name": profile_for_launcher("None"),
        "Game Title": "Offline",
        "Launcher": "None",
        "Start Time": "None",
        "End Time": "None",
        "Machine": MACHINE_NAME,
        "OS": "Windows",
        "Epic Sandbox ID": "None",
        "GOG Game ID": "None",
        "Console": "None",
        "Ubisoft Game ID": "None",
        "Ubisoft Topic": ubisoft_topic_field(),
        **_agent_fields(running=False)
    }


def _publish_stopped():
    """The final state before disconnecting: Offline, and Agent Status
    Stopped. It's sent even when the Agent is already idle, which
    publish_global_state would skip as unchanged."""
    global GLOBAL_STATE
    end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with STATE_LOCK:
        # A restart then starts from idle, as the trackers do.
        GLOBAL_STATE = {"status": "idle", "game": "Offline", "launcher": "None", "start_time": "None"}
    payload = _offline_payload()
    payload["End Time"] = end_time
    debug_log(f"Attempting to publish via {link_name()}: stopped")
    # Block until it's actually on the wire; loop_stop() otherwise discards
    # it while it is still queued.
    _publish_payload(payload, wait=True)


def _publish_payload(payload, wait=False):
    mqtt_client = client
    if not mqtt_client:
        return
    try:
        # QoS 1: a retained QoS 0 state message is dropped outright if the
        # link is down, which leaves Home Assistant showing a stale game.
        info = mqtt_client.publish(get_state_topic(), json.dumps(payload), qos=1, retain=True)
    except Exception as e:
        debug_log(f"{link_name()} publish failed: {e}")
        _rebuild_mqtt_if_wakeup_broken(mqtt_client, e)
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


def epic_sandbox_id(launcher, game_title):
    """The "Epic Sandbox ID" payload value: the running Epic game's
    CatalogNamespace when the published game is an Epic one, else "None" (the
    payload's usual placeholder, which Gaming Status ignores)."""
    if launcher != "Epic":
        return "None"
    with EPIC_LOCK:
        matches = [i for i in EPIC_GAMES.values()
                   if i["title"] == game_title and i.get("namespace")]
        if not matches:
            return EPIC_SANDBOX_BY_TITLE.get(game_title, "None")
        return max(matches, key=lambda i: i["launched_at"])["namespace"]


def ubisoft_reporting_enabled():
    return platform_enabled("Ubisoft") and bool(CONFIG.get("UBISOFT_ACHIEVEMENTS", True))


def ubisoft_topic_base():
    return f"gaming_status_agent/{PROFILE_SANITIZED}/ubisoft"


def ubisoft_topic_field():
    """The "Ubisoft Topic" payload value: where the Ubisoft library and icons
    are published, or "None" when that's switched off. Sent in every payload,
    offline too, so Gaming Status can show the library while not playing."""
    return ubisoft_topic_base() if ubisoft_reporting_enabled() else "None"


def gog_game_id(launcher, game_title):
    """The "GOG Game ID" payload value: the running GOG game's product ID when
    the published game is a GOG one, else "None" (the payload's usual
    placeholder, which Gaming Status ignores)."""
    if launcher != "GOG":
        return "None"
    return GOG_ID_BY_TITLE.get(game_title, "None")


def ubisoft_game_id(launcher):
    """The "Ubisoft Game ID" payload value: the running Ubisoft game's ID when
    the published game is a Ubisoft one, else "None"."""
    if launcher != "Ubisoft":
        return "None"
    with UBISOFT_LOCK:
        return UBISOFT_GAME["id"] if UBISOFT_GAME else "None"


def epic_active_title():
    """The most recently launched Epic game still believed to be running."""
    with EPIC_LOCK:
        if not EPIC_GAMES:
            return None
        newest = max(EPIC_GAMES.values(), key=lambda i: i["launched_at"])
        return newest["title"]


def register_epic_launch(app_id, title, exe, namespace=""):
    with EPIC_LOCK:
        EPIC_GAMES[app_id] = {
            "title": title,
            "exe": exe,
            "namespace": namespace,
            "launched_at": time.monotonic(),
            "seen_exe": False,
            "seen_running": False
        }


def reconcile_epic_games(running_exes, epic_window_alive):
    """Drop Epic games whose process is gone. Returns True if anything changed.

    Epic's log announces launches but not exits, so liveness is confirmed here.
    A game's own executable is the authoritative signal once it has been seen -
    the launcher-descended-window signal is shared by every running Epic game,
    so relying on it would let one open game keep a closed one alive forever.
    It is only used for titles whose executable is unknown, or that start the
    real game from a short-lived helper process.
    """
    now = time.monotonic()
    changed = False
    with EPIC_LOCK:
        for app_id, info in list(EPIC_GAMES.items()):
            if info["exe"] and info["exe"] in running_exes:
                info["seen_exe"] = True
                info["seen_running"] = True
                continue

            if info["seen_exe"]:
                debug_log(f"Epic game exited: {info['title']}")
                del EPIC_GAMES[app_id]
                changed = True
            elif epic_window_alive:
                info["seen_running"] = True
            elif info["seen_running"]:
                debug_log(f"Epic game exited: {info['title']}")
                del EPIC_GAMES[app_id]
                changed = True
            elif now - info["launched_at"] > EPIC_STARTUP_GRACE:
                debug_log(f"Epic game never started within {EPIC_STARTUP_GRACE}s, "
                          f"dropping: {info['title']}")
                del EPIC_GAMES[app_id]
                changed = True
    return changed


def set_ubisoft_game(game):
    global UBISOFT_GAME
    with UBISOFT_LOCK:
        UBISOFT_GAME = game


def reconcile_ubisoft_game(running_exes):
    """Drop the Ubisoft game once Ubisoft Connect has closed, which happens
    without a line in its log when it crashes or is ended in Task Manager."""
    if not running_exes or UBISOFT_CLIENT_EXES & running_exes or not ubisoft_active_title():
        # An empty list means the processes couldn't be read this time.
        _UBISOFT_GONE[0] = 0
        return
    _UBISOFT_GONE[0] += 1
    if _UBISOFT_GONE[0] < UBISOFT_GONE_POLLS:
        return
    _UBISOFT_GONE[0] = 0
    debug_log(f"Ubisoft Connect has closed; dropping {ubisoft_active_title()}")
    set_ubisoft_game(None)
    if ubisoft_reporter:
        ubisoft_reporter.mark_dirty()


def ubisoft_active_title():
    with UBISOFT_LOCK:
        return UBISOFT_GAME["title"] if UBISOFT_GAME else None


def republish_current_state():
    """Re-send discovery and state after a reconnect; HA may have restarted too."""
    with STATE_LOCK:
        state = dict(GLOBAL_STATE)
    payload = {
        # Must match what publish_global_state would send for this same state:
        # hardcoding the device name here reverted the profile on every reconnect.
        "Profile Name": profile_for_launcher(state["launcher"]),
        "Game Title": state["game"],
        "Launcher": state["launcher"],
        "Start Time": state["start_time"],
        "End Time": "None",
        "Machine": MACHINE_NAME,
        "OS": "Windows",
        "Epic Sandbox ID": epic_sandbox_id(state["launcher"], state["game"]),
        "GOG Game ID": gog_game_id(state["launcher"], state["game"]),
        "Console": console_for(state["launcher"], state["game"]),
        "Ubisoft Game ID": ubisoft_game_id(state["launcher"]),
        "Ubisoft Topic": ubisoft_topic_field(),
        **_agent_fields(running=True)
    }
    _publish_payload(payload)


# --- EPIC & UBISOFT LOG HANDLER ---
class GameLogHandler(FileSystemEventHandler):
    def __init__(self, launcher_name, log_file_path, games_mapping):
        self.launcher_name = launcher_name
        self.log_file_path = log_file_path
        self.target_path = os.path.normcase(os.path.abspath(log_file_path))
        # Epic supplies {id: {title, exe}}; Ubisoft supplies {id: "Title"}.
        self.games_mapping = {
            str(k): (v if isinstance(v, dict) else {"title": str(v), "exe": ""})
            for k, v in (games_mapping or {}).items()
        }
        self.last_position = 0
        # A game that was running before Save & Apply is still this handler's to
        # end.
        with UBISOFT_LOCK:
            running = UBISOFT_GAME if launcher_name == "Ubisoft" else None
        self.current_game_id = running["id"] if running else None

        if os.path.exists(self.log_file_path):
            self.last_position = os.path.getsize(self.log_file_path)

    def _is_target(self, path):
        # A plain endswith() also matches files like "old_launcher_log.txt",
        # which would then be read at this handler's byte offset.
        return os.path.normcase(os.path.abspath(path)) == self.target_path

    def on_created(self, event):
        if not event.is_directory and self._is_target(event.src_path):
            # Start at the end, not byte 0 -- a replacement log can already
            # have content by the time this event arrives, and any of it
            # would be historical. Mirrors the constructor's own seek-to-EOF.
            try:
                self.last_position = os.path.getsize(event.src_path)
            except OSError:
                self.last_position = 0

    def on_modified(self, event):
        if event.is_directory or not self._is_target(event.src_path):
            return
        try:
            # Launchers rotate and truncate their logs. Without this reset the
            # offset stays past EOF and detection stops until a restart.
            size = os.path.getsize(event.src_path)
            if size < self.last_position:
                debug_log(
                    f"{self.launcher_name} log truncated or rotated; resuming from end."
                )
                # Resume at the NEW end of file, NOT byte 0. Re-reading a
                # rotated log from the start replays every historical
                # game-start line in it, which publishes a burst of phantom
                # start/close events for games that ran days ago -- observed
                # live as 20+ retained MQTT publishes inside a single second,
                # cycling through titles nobody had launched. Ubisoft Connect
                # rotates this file every time it starts, so that fired on
                # every login and self-update. Only lines written from here
                # on describe the current state; skipping the handful that
                # landed between the rotation and this event is the correct
                # trade.
                self.last_position = size

            with open(event.src_path, 'r', encoding='utf-8', errors='ignore') as f:
                f.seek(self.last_position)
                new_lines = f.readlines()
                self.last_position = f.tell()
                for line in new_lines:
                    self.process_line(line)
        except Exception as e:
            debug_log(f"Error reading {self.launcher_name} log: {e}")

    def process_line(self, line):
        if self.launcher_name == "Epic":
            self.process_epic_line(line)
        elif self.launcher_name == "Ubisoft":
            self.process_ubisoft_line(line)

    def process_epic_line(self, line):
        if "FCommunityPortalLaunchAppTask: Launching app" in line:
            match = EPIC_APP_RE.search(line)
            if not match:
                return
            app_id = match.group(1)
            entry = self.games_mapping.get(app_id)
            if entry is None:
                # The mapping is read once at startup, so a game installed,
                # reinstalled or moved since then is missing from it. Re-read
                # the manifests once for this launch before giving up.
                entry = self._rescan_epic_manifests(app_id)
            entry = entry or {}
            title = entry.get("title") or "Unknown Epic Game"
            exe = entry.get("exe", "")
            register_epic_launch(app_id, title, exe, entry.get("namespace", ""))
            if not exe:
                debug_log(f"No launch executable in the Epic manifest for {title}; "
                          f"falling back to window ancestry to detect its exit.")
            debug_log(f"Epic Launcher detected game start: {title}")
            publish_global_state("playing", title, self.launcher_name)
            return

        if "Process has exited" in line or "FCommunityPortalLaunchAppTask: Finished" in line:
            # These strings are not present in every launcher build, and the line
            # rarely names the app. Only act when it unambiguously identifies one
            # game; otherwise leave it to the poller's liveness check, so that
            # closing one game cannot knock a second running game offline.
            with EPIC_LOCK:
                matched = [app_id for app_id in EPIC_GAMES if app_id in line]
            if not matched:
                debug_log("Epic close line seen but it names no app; "
                          "deferring to the process liveness check.")
                return
            with EPIC_LOCK:
                for app_id in matched:
                    info = EPIC_GAMES.pop(app_id, None)
                    if info:
                        debug_log(f"Epic Launcher detected game close: {info['title']}")
            remaining = epic_active_title()
            if remaining:
                publish_global_state("playing", remaining, self.launcher_name)
            else:
                publish_global_state("idle", "Offline", "None")

    def _rescan_epic_manifests(self, app_id):
        """Re-read Epic's manifests after a launch of an unmapped app. Returns
        the app's entry, or None if it is still not found. Only adds entries,
        so a manifest that cannot be read this time never drops a known game."""
        fresh = get_epic_mapping()
        added = [k for k in fresh if k not in self.games_mapping]
        self.games_mapping.update(fresh)
        entry = fresh.get(app_id)
        if entry:
            debug_log(f"Epic app {app_id} was not in the startup manifest list; "
                      f"rescanned and found {entry['title']} "
                      f"({len(added)} new manifest(s) picked up).")
        else:
            debug_log(f"Epic app {app_id} is not in any manifest in "
                      f"{EPIC_MANIFEST_DIR}, even after a rescan.")
        return entry

    def process_ubisoft_line(self, line):
        if "started with product id" in line or "successfully started for game" in line:
            match = UBI_PRODUCT_RE.search(line) or UBI_GAME_RE.search(line)
            if not match or match.group(1) == "0":
                return
            game_id = match.group(1)
            title = self.games_mapping.get(game_id, {}).get("title")
            with UBISOFT_LOCK:
                current = UBISOFT_GAME
            # An unmapped id logged while a known game is starting is almost
            # always a DLC or entitlement check, not a second game.
            if not title and current and current["id"] in self.games_mapping:
                debug_log(f"Ubisoft log named unmapped product {game_id} while "
                          f"{current['title']} is active; ignoring it.")
                return
            title = title or f"Unknown Ubisoft Game ({game_id})"
            self.current_game_id = game_id
            set_ubisoft_game({"id": game_id, "title": title})
            debug_log(f"Ubisoft Launcher detected game start: {title}")

        elif self.current_game_id and ("Game process ended" in line or "successfully deleted for game" in line):
            debug_log("Ubisoft Launcher detected game close")
            set_ubisoft_game(None)
            self.current_game_id = None
            if ubisoft_reporter:
                ubisoft_reporter.mark_dirty()


# --- UBISOFT ACHIEVEMENTS & LIBRARY ---
def scan_ubisoft_library(names, install_dir):
    """One read-only pass over Ubisoft Connect's cache. Returns (library,
    icons) -- see gsa_ubisoft.build_library -- and refreshes UBISOFT_ACH_INFO.
    Also used by gsa_diagnose.py."""
    paths = gsa_ubisoft.find_paths(LOCAL_APPDATA, PROGRAM_DATA, install_dir)
    errors = []
    owned = gsa_ubisoft.read_owned_ids(paths)
    defs = gsa_ubisoft.read_definitions(paths)
    unlocks = gsa_ubisoft.read_unlocks(paths, errors)
    config_names = gsa_ubisoft.read_config_names(paths)
    library, icons = gsa_ubisoft.build_library(names, owned, defs, unlocks, config_names)
    UBISOFT_ACH_INFO.update({
        "paths": {k: len(v) for k, v in paths.items()},
        "owned": library["owned_game_count"],
        "games": [(g["title"], g["variants"], g["achievements_earned"],
                   g["achievements_total"], g["last_unlock"]) for g in library["games"]],
        "spool_files": sum(len(v) for v in gsa_ubisoft.spool_files(paths).values()),
        "errors": errors[:10],
        "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    return library, icons


def _load_sent_icons():
    try:
        with open(UBI_ICONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): set(v) for k, v in data.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        return {}


def _save_sent_icons(sent):
    try:
        tmp = UBI_ICONS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: sorted(v) for k, v in sent.items()}, f)
        os.replace(tmp, UBI_ICONS_FILE)
    except OSError as e:
        debug_log(f"Could not save the sent Ubisoft icons list: {e}")


class UbisoftReporter(threading.Thread):
    """Publishes the Ubisoft library (and icons for recent unlocks) to Home
    Assistant. Rescans when a spool file changes (an achievement unlocked),
    when a Ubisoft game closes, on reconnect, and every 30 minutes. Reading
    the cache is quick (a few small files), so every pass is a full scan."""

    FULL_SCAN_SECONDS = 1800
    DEBOUNCE_SECONDS = 3

    def __init__(self, names, install_dir):
        super().__init__(daemon=True, name="UbisoftReporter")
        self.names = dict(names)
        self.install_dir = install_dir
        self.base = ubisoft_topic_base()
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.force_publish = False
        self.last_body = None
        self.sent = _load_sent_icons()

    def mark_dirty(self):
        self.wake.set()

    def request_publish(self):
        """Resend the library even if unchanged (after a reconnect)."""
        self.force_publish = True
        self.wake.set()

    def stop(self):
        self.stop_event.set()
        self.wake.set()

    def run(self):
        UBISOFT_ACH_INFO["status"] = "running"
        while not self.stop_event.is_set():
            try:
                self.scan_and_publish()
            except Exception as e:
                UBISOFT_ACH_INFO["status"] = f"scan failed: {e}"
                debug_log(f"Ubisoft achievements scan failed: {e}")
            self.wake.wait(self.FULL_SCAN_SECONDS)
            if self.stop_event.is_set():
                break
            if self.wake.is_set():
                self.wake.clear()
                # Let Ubisoft Connect finish writing before reading.
                self.stop_event.wait(self.DEBOUNCE_SECONDS)
        UBISOFT_ACH_INFO["status"] = "stopped"

    def scan_and_publish(self):
        library, icons = scan_ubisoft_library(self.names, self.install_dir)
        if self.stop_event.is_set():
            return
        # Ubisoft Connect's cache has no account name, so the Ubisoft field in
        # the Gamertags menu is sent with the library; Home Assistant shows it
        # as the player's Ubisoft gamertag even before a Ubisoft session. Only
        # the field itself -- never the device-name fallback profile_for_launcher
        # uses -- and left out when blank.
        gamertag = _clean_name(CONFIG.get(LAUNCHER_PROFILE_KEYS["Ubisoft"]))
        if gamertag:
            library["gamertag"] = gamertag[:100]
        # Icons first, so Home Assistant has them by the time the unlock
        # they belong to arrives.
        sent = self.sent.setdefault(self.base, set())
        # All icons sent so far, including in earlier runs.
        UBISOFT_ACH_INFO["icons_sent"] = len(sent)
        new_icons = 0
        # Grouped by archive so each one is read at most once per scan; an
        # archive missing every icon still wanted isn't read again until it
        # changes.
        wanted = {}
        for game_id, ach_id, archive in icons:
            if f"{game_id}/{ach_id}" not in sent:
                wanted.setdefault((archive, game_id), []).append(ach_id)
        for (archive, game_id), ach_ids in wanted.items():
            if self.stop_event.is_set():
                break
            for ach_id, data in gsa_ubisoft.read_icons(archive, ach_ids).items():
                if self.stop_event.is_set():
                    break
                if _publish_raw(f"{self.base}/icon/{game_id}/{ach_id}", data):
                    sent.add(f"{game_id}/{ach_id}")
                    new_icons += 1
                    UBISOFT_ACH_INFO["icons_sent"] = len(sent)
        if new_icons:
            _save_sent_icons(self.sent)
            UBISOFT_ACH_INFO["icons_sent"] = len(sent)

        body = json.dumps(library, sort_keys=True)
        if body != self.last_body or self.force_publish:
            if _publish_raw(f"{self.base}/library", body):
                self.last_body = body
                self.force_publish = False
                UBISOFT_ACH_INFO["last_publish"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                debug_log(f"Published Ubisoft library: {len(library['games'])} games, "
                          f"{new_icons} new icons")


class UbisoftSpoolHandler(FileSystemEventHandler):
    """Wakes the reporter when a .spool file changes -- Ubisoft Connect
    rewrites a game's spool the moment an achievement unlocks."""

    def __init__(self, reporter):
        self.reporter = reporter

    def on_any_event(self, event):
        if not event.is_directory and str(event.src_path).lower().endswith(".spool"):
            self.reporter.mark_dirty()


# --- UNIVERSAL PROCESS ANCESTRY TRACKER ---
def ancestor_names(pid, snapshot):
    """Yield the exe names of pid's ancestors, walking a pre-built snapshot
    instead of making per-window psutil calls."""
    info = snapshot.get(pid)
    if not info:
        return
    seen = {pid}
    ppid = info[0]
    child_created = info[2]
    depth = 0
    while ppid and ppid not in seen and depth < MAX_ANCESTRY_DEPTH:
        parent = snapshot.get(ppid)
        if not parent:
            return
        # Windows reuses PIDs. A "parent" created after its child is an
        # unrelated process that inherited a dead parent's PID; following it
        # credited a Notepad window to whatever launcher owned the new PID.
        if parent[2] and child_created and parent[2] > child_created:
            return
        yield parent[1]
        seen.add(ppid)
        ppid = parent[0]
        child_created = parent[2]
        depth += 1


def find_launcher_ancestor(pid, snapshot):
    info = snapshot.get(pid)
    if not info or info[1] in IGNORE_EXES or info[1] in NON_GAME_EXES:
        return None
    for name in ancestor_names(pid, snapshot):
        # Checked before the launcher table so that the nearest ancestor wins.
        # While Steam is switched off, a Steam game started through Playnite has
        # Steam below Playnite in the chain and must stay excluded rather than
        # being reported as a Playnite game.
        if name in ACTIVE_EXCLUSIONS:
            return None
        if name in ACTIVE_LAUNCHERS:
            return ACTIVE_LAUNCHERS[name]
    return None


def descends_from_epic(pid, snapshot):
    """True if this window belongs to a game started by the Epic launcher."""
    info = snapshot.get(pid)
    if not info or info[1] in IGNORE_EXES:
        return False
    return any(name in EPIC_LAUNCHER_EXES for name in ancestor_names(pid, snapshot))


def snapshot_processes():
    """One process enumeration per call, shared by the poller and diagnostics.

    Returns (snapshot, processes, running_exes) where snapshot maps
    pid -> (ppid, exe_name, create_time) and processes is a list of
    (exe_name, full_path, normalised_path). The path is normalised here, once
    per poll, because several detectors compare it against install folders.
    Both paths are None where it cannot be read, and create_time is 0 where it
    cannot; psutil does not raise for either.
    """
    snapshot = {}
    processes = []
    running_exes = set()
    try:
        for proc in psutil.process_iter(['pid', 'ppid', 'name', 'exe', 'create_time']):
            info = proc.info
            name = (info.get('name') or "").lower()
            if info.get('pid') is not None:
                snapshot[info['pid']] = (info.get('ppid'), name,
                                         info.get('create_time') or 0)
            if name:
                running_exes.add(name)
                exe_path = info.get('exe')
                normalised = None
                if exe_path:
                    try:
                        normalised = os.path.normcase(os.path.abspath(exe_path))
                    except Exception:
                        exe_path = None
                processes.append((name, exe_path, normalised))
    except Exception as e:
        debug_log(f"Could not enumerate processes: {e}")
    return snapshot, processes, running_exes


# Platforms whose detector needs the process list. Epic and Ubisoft need it to
# notice a game has exited; the rest match a running process against an install folder
# or executable. Used to decide whether a poll needs to enumerate processes at
# all, so a machine with everything switched off does no work per tick.
PROCESS_BACKED_PLATFORMS = ("Epic", "Ubisoft", "Steam", "GOG", "Battle.net", "Xbox",
                            "Riot Games", "HoYoverse", "Minecraft", "Roblox",
                            "Rockstar Games", "PCSX2", "RPCS3", "RetroArch",
                            *gsa_emulators.EMULATORS, "Custom")


def poll_work_needed():
    """What this tick actually has to collect, given the enabled platforms.

    Returns (needs_windows, needs_processes). Enumerating top-level windows and
    walking every process are by far the most expensive things the poller does,
    so neither runs unless some enabled source consumes the result.
    """
    # Window titles feed the ancestry scan, the Custom window-title rules, and
    # Epic's "is a launcher-descended window still open" liveness check.
    # Minecraft Java is recognised by its window title, and so are the games
    # of the emulators that can't be asked.
    needs_windows = bool(ACTIVE_LAUNCHERS) or platform_enabled("Custom") \
        or platform_enabled("Epic") or platform_enabled("Minecraft") \
        or any(platform_enabled(name) for name in gsa_emulators.EMULATORS)
    needs_processes = bool(ACTIVE_LAUNCHERS) or any(
        platform_enabled(name) for name in PROCESS_BACKED_PLATFORMS)
    return needs_windows, needs_processes


# Games recognised by their own executable, for platforms whose launchers keep
# no local record worth reading. Only in-game processes are listed: lobbies
# and launchers are in IGNORE_EXES and never count as playing.
KNOWN_GAME_EXES = {
    "genshinimpact.exe": ("Genshin Impact", "HoYoverse"),
    "yuanshen.exe": ("Genshin Impact", "HoYoverse"),
    "starrail.exe": ("Honkai: Star Rail", "HoYoverse"),
    "zenlesszonezero.exe": ("Zenless Zone Zero", "HoYoverse"),
    "bh3.exe": ("Honkai Impact 3rd", "HoYoverse"),
    "valorant-win64-shipping.exe": ("VALORANT", "Riot Games"),
    "lor.exe": ("Legends of Runeterra", "Riot Games"),
    "league of legends.exe": ("League of Legends", "Riot Games"),
    "minecraft.windows.exe": ("Minecraft", "Minecraft"),
    # The in-game client, however it was started: website, Roblox app,
    # Bloxstrap or Fishstrap. Studio is editing, not playing, and is ignored.
    "robloxplayerbeta.exe": ("Roblox", "Roblox"),
    # Rockstar titles require the Rockstar Games Launcher whichever store sold
    # them. Steam and Epic copies are claimed by those sources first, so this
    # names the ones bought from Rockstar directly.
    "gta5.exe": ("Grand Theft Auto V", "Rockstar Games"),
    "gta5_enhanced.exe": ("Grand Theft Auto V", "Rockstar Games"),
    "rdr2.exe": ("Red Dead Redemption 2", "Rockstar Games"),
    "rdr.exe": ("Red Dead Redemption", "Rockstar Games"),
    "gtaiv.exe": ("Grand Theft Auto IV", "Rockstar Games"),
    "sanandreas.exe": ("Grand Theft Auto: San Andreas - The Definitive Edition", "Rockstar Games"),
    "vicecity.exe": ("Grand Theft Auto: Vice City - The Definitive Edition", "Rockstar Games"),
    "libertycity.exe": ("Grand Theft Auto III - The Definitive Edition", "Rockstar Games"),
    "lanoire.exe": ("L.A. Noire", "Rockstar Games"),
    "maxpayne3.exe": ("Max Payne 3", "Rockstar Games"),
    "bully.exe": ("Bully: Scholarship Edition", "Rockstar Games"),
}

MINECRAFT_JAVA_EXES = {"javaw.exe", "java.exe"}

# League and TFT share one executable. The game's own Live Client Data API
# reports the mode once a match has loaded. It is local-only and serves a
# self-signed certificate, hence no verification.
LEAGUE_GAMESTATS_URL = "https://127.0.0.1:2999/liveclientdata/gamestats"
LEAGUE_MODE_CACHE_SECONDS = 30
# While a match loads the API does not answer, and each attempt can hold the
# poll for its whole timeout; wait this long before asking again.
LEAGUE_MODE_RETRY_SECONDS = 15
_LEAGUE_MODE = {"title": None, "checked": 0.0, "failed": -1e9}


# --- EMULATORS (PINE) ---
# PINE is the IPC protocol PCSX2 defines and RPCS3 also speaks. On Windows each
# emulator listens on 127.0.0.1 at its slot number. Each message is a
# little-endian u32 total size and an opcode; each reply is the size, a result
# byte (0 = OK) and the answer. The server is off by default in both emulators
# and needs a restart once enabled.
PINE_EMULATORS = {
    "PCSX2": {"exes": {"pcsx2-qt.exe", "pcsx2.exe"}, "slot_key": "PCSX2_PINE_SLOT",
              "slot": 28011, "console": "PlayStation 2",
              "setup": "Is PINE switched on in PCSX2's Advanced settings?"},
    "RPCS3": {"exes": {"rpcs3.exe"}, "slot_key": "RPCS3_IPC_SLOT", "slot": 28012,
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


def pine_query(port):
    """The running game's title from a PINE port, or None."""
    with socket.create_connection(("127.0.0.1", port), timeout=PINE_TIMEOUT) as sock:
        return _pine_title(sock)


def find_pine_game(label, running_exes):
    emu = PINE_EMULATORS[label]
    # Only asked while the emulator runs, so an idle poll never connects.
    if not emu["exes"] & running_exes:
        return None
    port = _coerce_int(CONFIG.get(emu["slot_key"]), emu["slot"], 1, 65535)
    try:
        title = pine_query(port)
    except (OSError, ValueError, struct.error) as e:
        _log_pine_error(label, f"{label} PINE query on port {port} failed: {e}. {emu['setup']}")
        return None
    _log_pine_error(label, None)
    return title

# --- RETROARCH ---
# RetroArch answers plain-text commands over UDP once Network Commands are
# switched on (Settings > Network > Network Commands, off by default, port
# 55355). GET_STATUS replies "GET_STATUS PLAYING <system id>,<content name>"
# (PAUSED while its menu is open), or "GET_STATUS CONTENTLESS" with no game
# loaded. The system id belongs to the running core, not the game, so a
# multi-system core reports its main system. The content name is the game
# file's name without its folder or extension.
RETROARCH_EXES = {"retroarch.exe"}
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


def find_retroarch_game(running_exes):
    # Only asked while RetroArch runs, so an idle poll sends nothing.
    if not RETROARCH_EXES & running_exes:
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


# pid -> (created, command line), read once for each emulator that starts.
_EMULATOR_CMDLINES = {}


def emulator_cmdline(pid, snapshot):
    """An emulator's command line, or [] if Windows won't show it, as when it
    runs as administrator."""
    created = snapshot[pid][2]
    cached = _EMULATOR_CMDLINES.get(pid)
    if cached and cached[0] == created:
        return cached[1]
    try:
        cmdline = psutil.Process(pid).cmdline()
    except (psutil.Error, OSError):
        return []
    if len(_EMULATOR_CMDLINES) >= 20:
        _EMULATOR_CMDLINES.clear()
    _EMULATOR_CMDLINES[pid] = (created, cmdline)
    return cmdline


def find_emulator_game(label, windows, snapshot):
    """The game one of gsa_emulators' emulators is running, or None."""
    return gsa_emulators.find_windows_game(
        label, windows, snapshot, lambda pid: emulator_cmdline(pid, snapshot), MAX_TITLE_LEN)


def league_mode_title():
    """ "Teamfight Tactics" or "League of Legends" for the running League game."""
    now = time.monotonic()
    if _LEAGUE_MODE["title"] and now - _LEAGUE_MODE["checked"] < LEAGUE_MODE_CACHE_SECONDS:
        return _LEAGUE_MODE["title"]
    title = "League of Legends"
    if now - _LEAGUE_MODE["failed"] < LEAGUE_MODE_RETRY_SECONDS:
        return _LEAGUE_MODE["title"] or title
    try:
        import ssl
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(LEAGUE_GAMESTATS_URL, timeout=1,
                                    context=context) as response:
            stats = json.loads(response.read(64 * 1024).decode("utf-8"))
        if str(stats.get("gameMode", "")).upper() == "TFT":
            title = "Teamfight Tactics"
        # Only a real answer is cached; while the match is still loading the
        # API is down, and the next poll should ask again.
        _LEAGUE_MODE.update({"title": title, "checked": now})
    except Exception:
        _LEAGUE_MODE["failed"] = now
        return _LEAGUE_MODE["title"] or title
    return title


def find_known_exe_game(running_exes, platform):
    """Title of a running game from KNOWN_GAME_EXES for this platform, or None."""
    for exe, (title, owner) in KNOWN_GAME_EXES.items():
        if owner == platform and exe in running_exes:
            if exe == "league of legends.exe":
                return league_mode_title()
            return title
    return None


def find_minecraft_java(windows, snapshot):
    """Minecraft Java Edition, whichever launcher started it.

    The official launcher, CurseForge, Prism and MultiMC all end up running the
    game in javaw.exe, whose window title starts with "Minecraft". Matching that
    pair rather than the launcher covers all of them, and ignores unrelated
    Java programs.
    """
    for win in windows:
        info = snapshot.get(win["pid"])
        if info and info[1] in MINECRAFT_JAVA_EXES \
                and win["title"].lower().startswith("minecraft"):
            return "Minecraft: Java Edition"
    return None


def resolve_named_sources(processes, epic_title, running_exes=frozenset(),
                          windows=(), snapshot=None):
    """Every platform that can name a running game, in priority order.

    Returns a list of (launcher_label, title_or_None), skipping platforms that
    are switched off. The poller and the diagnostics report both walk this, so
    the report can never disagree with what would actually be published.

    RetroArch leads: it only names a game while one is loaded, and otherwise
    the Steam build of RetroArch would be reported as a Steam game called
    "RetroArch". Epic is next because its log names the game outright; the new
    Epic launcher's games are matched by install folder. Steam follows because
    RunningAppID is an exact signal from the client itself. Xbox sits below the
    registry-backed sources because a package root match is the broadest test
    here and should not outrank a precise one. Ubisoft follows Steam: a Ubisoft
    game bought on Steam also starts Ubisoft Connect, whose log names several
    products while it boots, and Steam's RunningAppID is the exact answer.
    """
    sources = [
        ("RetroArch", lambda: find_retroarch_game(running_exes)),
        ("Epic", lambda: epic_title or find_game_by_install_dir(processes, EPIC_BY_DIR)),
        ("Steam", lambda: find_steam_running_game()
            or find_game_by_install_dir(processes, STEAM_BY_DIR)),
        ("Ubisoft", ubisoft_active_title),
        ("GOG", lambda: find_gog_game(processes) if (GOG_BY_PATH or GOG_BY_NAME) else None),
        ("Battle.net", lambda: find_game_by_install_dir(processes, BATTLENET_BY_DIR)),
        ("Xbox", lambda: find_xbox_game(processes)),
        ("Riot Games", lambda: find_known_exe_game(running_exes, "Riot Games")),
        ("HoYoverse", lambda: find_known_exe_game(running_exes, "HoYoverse")),
        ("Minecraft", lambda: find_known_exe_game(running_exes, "Minecraft")
            or find_minecraft_java(windows, snapshot or {})),
        ("Roblox", lambda: find_known_exe_game(running_exes, "Roblox")),
        ("Rockstar Games", lambda: find_known_exe_game(running_exes, "Rockstar Games")),
        ("PCSX2", lambda: find_pine_game("PCSX2", running_exes)),
        ("RPCS3", lambda: find_pine_game("RPCS3", running_exes)),
        *((label, lambda label=label: find_emulator_game(label, windows, snapshot or {}))
          for label in gsa_emulators.EMULATORS),
    ]

    resolved = []
    for launcher_name, resolver in sources:
        if not platform_enabled(launcher_name):
            continue
        try:
            resolved.append((launcher_name, resolver()))
        except Exception as e:
            # One platform's registry or filesystem going wrong must not stop
            # the others from reporting.
            debug_log(f"{launcher_name} detection failed this tick: {e}")
            resolved.append((launcher_name, None))
    return resolved


class CustomGameTracker(threading.Thread):
    def __init__(self):
        super().__init__()
        self.stop_event = threading.Event()
        self.active_custom_game = None
        # The last tick's desired state and how many ticks in a row it has held.
        self.pending_state = None
        self.pending_ticks = 0

    def stop(self):
        self.stop_event.set()

    def run(self):
        while not self.stop_event.is_set():
            poll_interval = CONFIG.get("POLL_INTERVAL", 5)
            try:
                self.poll_once()
            except Exception as e:
                # Never let one bad poll kill the thread; nothing restarts it.
                debug_log(f"Poller iteration failed: {e}")
            self.stop_event.wait(poll_interval)

    def poll_once(self):
        custom_enabled = platform_enabled("Custom")
        epic_enabled = platform_enabled("Epic")
        custom_games = CONFIG.get("CUSTOM_GAMES", []) if custom_enabled else []

        found_game = None
        found_launcher = None

        # Collect only what an enabled source will actually read. Both of these
        # are expensive, and a disabled platform must not pay for either.
        needs_windows, needs_processes = poll_work_needed()
        windows = get_active_window_titles() if needs_windows else []
        if needs_processes:
            snapshot, processes, running_exes = snapshot_processes()
        else:
            snapshot, processes, running_exes = {}, [], set()

        # 1. Dynamic Window Ancestry Scan
        epic_window_alive = False
        candidates = []
        # With every ancestry launcher switched off there is nothing to match,
        # and Epic's liveness check is pointless once Epic itself is off.
        if windows and (ACTIVE_LAUNCHERS or epic_enabled):
            for win in windows:
                title = win["title"]
                if is_browser_title(title):
                    continue
                if win["pid"] <= 0:
                    continue

                if epic_enabled and not epic_window_alive \
                        and descends_from_epic(win["pid"], snapshot):
                    epic_window_alive = True

                if ACTIVE_LAUNCHERS:
                    launcher = find_launcher_ancestor(win["pid"], snapshot)
                    if launcher:
                        candidates.append((win.get("area", 0), title, launcher))

        if candidates:
            # Pick the biggest window rather than the first one enumerated.
            # Games routinely own several top-level windows (D3D proxies, splash
            # screens, crash handlers) and EnumWindows returns them in Z-order,
            # so first-match made the published name a matter of luck. max()
            # keeps the earliest window on a tie, preserving prior behaviour.
            _, found_game, found_launcher = max(candidates, key=lambda c: c[0])

        # 2. Check JSON Custom Games (Using Dropdown/Type Rules)
        if not found_game and custom_games:
            filtered_titles = [
                w["title"].lower() for w in windows
                if not is_browser_title(w["title"])
            ]

            for game in custom_games:
                try:
                    match = self.match_custom_game(game, running_exes, filtered_titles)
                except Exception as e:
                    debug_log(f"Skipping malformed custom game entry: {e}")
                    continue
                if match:
                    found_game = match
                    found_launcher = "Custom"
                    break

        # 3. Retire Epic games whose process has gone away
        epic_title = None
        if epic_enabled:
            reconcile_epic_games(running_exes, epic_window_alive)
            epic_title = epic_active_title()
            refresh_epic_installs()
        if platform_enabled("Ubisoft"):
            reconcile_ubisoft_game(running_exes)

        # 4. Installed games from each platform's own database, matched by the
        # running process. Each source is skipped when its platform is off.
        named_sources = resolve_named_sources(processes, epic_title,
                                              running_exes, windows, snapshot)

        # 5. Apply State. This is the single decision point: publishing the whole
        # desired state every tick (deduplicated downstream) means a game closing
        # cannot leave a stale sensor behind, whichever source detected it.
        # Sources that know a game's real name outrank raw window titles.
        desired = ("idle", "Offline", "None")
        for launcher_name, title in named_sources:
            if title:
                desired = ("playing", title, launcher_name)
                break
        else:
            if found_game:
                desired = ("playing", found_game, found_launcher)

        if desired[1] != self.active_custom_game:
            self.active_custom_game = desired[1]
            if desired[0] == "playing":
                debug_log(f"Poller state: {desired[1]} on {desired[2]}")
            else:
                debug_log("Poller state: no game running.")

        # Settle delay: a new state must hold for SETTLE_TICKS polls in a row
        # before it is published. Launchers briefly name the wrong game while
        # one boots, and a single errant publish is enough to fire a Home
        # Assistant notification.
        if desired == self.pending_state:
            self.pending_ticks += 1
        else:
            self.pending_state = desired
            self.pending_ticks = 1
        if self.pending_ticks >= SETTLE_TICKS:
            publish_global_state(*desired)
        else:
            debug_log(f"Waiting for {desired[1]} to settle before publishing.")

    def match_custom_game(self, game, running_exes, filtered_titles):
        """Return the game title if this entry matches, else None."""
        title = game.get("title", "Unknown Custom Game")
        g_type = game.get("type", "")
        target = str(game.get("target", "")).strip().lower()
        match_type = game.get("match", "Starts With")

        # Backward compatibility for legacy config structures
        if not g_type:
            if game.get("exe"):
                g_type = "Executable (.exe)"
                target = str(game.get("exe", "")).strip().lower()
            elif game.get("window"):
                g_type = "Window Title"
                target = str(game.get("window", "")).strip().lower()

        if not target:
            return None

        if g_type == "Executable (.exe)":
            return title if target in running_exes else None

        if g_type == "Window Title":
            if match_type == "Exact Match":
                return title if any(t == target for t in filtered_titles) else None
            if match_type == "Contains":
                return title if any(target in t for t in filtered_titles) else None
            if match_type == "Starts With":
                return title if any(t.startswith(target) for t in filtered_titles) else None

        return None


# --- DIAGNOSTICS ---
LOCAL_BROKERS = ("localhost", "127.0.0.1", "::1")


def plaintext_login_warning():
    """A warning when the MQTT login would cross the network unencrypted
    (a username and password set, TLS off, a broker on another machine)."""
    broker = str(CONFIG.get("MQTT_BROKER", "")).strip().lower()
    if (CONFIG.get("MQTT_USER") and CONFIG.get("MQTT_PASS") and not CONFIG.get("MQTT_TLS")
            and broker and broker not in LOCAL_BROKERS):
        return ("TLS is off, so the MQTT password is sent unencrypted to the broker. "
                "Turn on TLS in Connection Settings if your broker supports it (usually port 8883).")
    return ""


HOME_DIR = os.path.expanduser("~")


def mask_home(text):
    """Text with the user's profile folder (and so their Windows user name)
    replaced by %USERPROFILE%, for the shareable diagnostics report."""
    for folder in {HOME_DIR, os.path.realpath(HOME_DIR)}:
        parts = re.split(r"[\\/]+", folder.rstrip("\\/"))
        if len(parts) < 2:
            continue  # a whole drive
        # Either slash, doubled as error messages do, and any letter case, but
        # not a folder that only starts with the same name.
        pattern = r"[\\/]+".join(re.escape(part) for part in parts)
        text = re.sub(rf"(?<!\w){pattern}(?![\w$@+&~-]|\.\w)", "%USERPROFILE%", text,
                      flags=re.IGNORECASE)
    return text


def build_diagnostic_report(remote=False):
    """A plain-text snapshot of what detection currently sees.

    A remote report leaves this computer without anyone here reading it first,
    so it has the title of a window only when a launcher was found behind it.

    Read-only: it never mutates EPIC_GAMES or publishes anything, so running it
    cannot itself change the sensor. The MQTT password and the Gaming Status
    Server pairing are never included, since this report is meant to be copied
    and shared.
    """
    out = []
    line = "=" * 74

    def section(title):
        out.append("")
        out.append(line)
        out.append(title)
        out.append(line)

    out.append(f"Gaming Status Agent {GSA_VERSION} diagnostics - "
               f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    section("CONFIGURATION")
    out.append(f"  Device name      : {CONFIG.get('HA_DEVICE_NAME', '')}")
    out.append(f"  MQTT topic       : {get_state_topic()}")
    if using_server():
        out.append("  Connection       : Gaming Status Server")
        out.append(f"  Server           : {CONFIG.get('SERVER_URL') or '(not paired)'}")
        out.append(f"  Address at home  : {CONFIG.get('SERVER_HOME_URL') or '(none)'}")
        if CONFIG.get("SERVER_TOKEN"):
            out.append(f"  Paired as        : {CONFIG.get('SERVER_LABEL', '')} "
                       f"(reports as {CONFIG.get('SERVER_PROFILE', '')})")
        server_client = client if isinstance(client, gsa_server.ServerClient) else None
        if server_client:
            out.append(f"  Server status    : {server_client.status}")
            if server_client.server_version:
                out.append(f"  Server version   : {server_client.server_version}")
        if str(CONFIG.get("SERVER_URL", "")).startswith("http://"):
            out.append("  Warning          : The server address isn't https, so this device's "
                       "pairing key is sent unencrypted.")
    else:
        out.append("  Connection       : MQTT broker")
        out.append(f"  Broker           : {CONFIG.get('MQTT_BROKER', '')}:{CONFIG.get('MQTT_PORT', '')}")
        out.append(f"  TLS              : {'on' if CONFIG.get('MQTT_TLS') else 'off'}")
        warning = plaintext_login_warning()
        if warning:
            out.append(f"  Warning          : {warning}")
        out.append(f"  Username set     : {'yes' if CONFIG.get('MQTT_USER') else 'no'}")
        out.append(f"  Password set     : {'yes' if CONFIG.get('MQTT_PASS') else 'no'}")
    if MQTT_SETUP_ERROR:
        out.append(f"  Not connecting   : {MQTT_SETUP_ERROR}")
    out.append(f"  Poll interval    : {CONFIG.get('POLL_INTERVAL', '')}s")
    catalog_url = CONFIG.get("CATALOG_URL", DEFAULT_CATALOG_URL)
    out.append(f"  Catalog URL      : {catalog_url}"
               f"{'' if catalog_url == DEFAULT_CATALOG_URL else '   (custom)'}")
    out.append(f"  Custom games     : {len(CONFIG.get('CUSTOM_GAMES', []))}")
    out.append(f"  Remote diagnostics: {'allowed' if diagnostics_allowed() else 'off'}")

    section("UPDATES")
    with UPDATE_LOCK:
        info = dict(UPDATE_INFO)

    def when(epoch):
        return datetime.fromtimestamp(epoch).strftime('%Y-%m-%d %H:%M:%S') if epoch else "never"

    out.append(f"  Check for updates: {'on' if update_check_enabled() else 'off'}")
    out.append(f"  Last check       : {when(info['last_check'])}")
    if info["latest"]:
        verdict = "update available" if info["available"] else "up to date"
        out.append(f"  Latest release   : {info['latest']} ({verdict})")
    if info["error"]:
        out.append(f"  Last error       : {info['error']} ({when(info['last_attempt'])})")
    can_install, why_not = self_update_status()
    out.append(f"  Install from app : {'yes' if can_install else 'no, ' + why_not}")
    if can_install:
        out.append(f"  Auto-install     : {'on' if auto_install_checked() else 'off'}")
    if info["waiting"]:
        out.append("  Install          : waiting for the current game to end")

    section("PLATFORMS")
    out.append("  Change these from the tray icon under \"Platforms\".")
    out.append("")
    for _label in PLATFORM_ORDER:
        _state = "on" if platform_enabled(_label) else "off"
        out.append(f"  {_label:16s} : {_state}")

    connected = "unknown"
    if client:
        try:
            connected = "yes" if client.is_connected() else "no"
        except Exception:
            connected = "unknown"
    else:
        connected = "no client"
    if connected == "no" and REFUSAL["reason"]:
        connected = f"no ({REFUSAL['reason']})"
    out.append(f"  {'Server connected' if using_server() else 'MQTT connected  '} : {connected}")

    section("CURRENTLY PUBLISHED STATE")
    with STATE_LOCK:
        state = dict(GLOBAL_STATE)
    for key, value in state.items():
        out.append(f"  {key:16s} : {value}")

    section("INSTALLED GAME DATABASES")
    out.append(f"  GOG games known        : {len(GOG_BY_PATH)}")
    out.append(f"  Battle.net games known : {len(BATTLENET_BY_DIR)}")
    out.append(f"  Steam games known      : {len(STEAM_BY_APPID)}")
    if platform_enabled("Steam"):
        out.append(f"      Steam install      : {STEAM_SCAN_INFO.get('root') or '<not found>'}")
        for _library in (STEAM_SCAN_INFO.get("libraries") or [])[:10]:
            out.append(f"      library            : {_library}")
        if not STEAM_BY_APPID and STEAM_SCAN_INFO.get("root"):
            out.append("      No appmanifest_*.acf files were readable. Steam can still")
            out.append("      be detected live from its running-app registry key.")
    out.append(f"  Xbox games known       : {len(XBOX_BY_DIR)}")
    if platform_enabled("Xbox"):
        out.append(f"      Store packages seen: {XBOX_SCAN_INFO.get('packages', 0)}")
        for _root, _name in sorted(XBOX_BY_DIR.items(), key=lambda kv: kv[1])[:15]:
            out.append(f"      {_name}  ({_root})")
        _unnamed = XBOX_SCAN_INFO.get("unnamed", 0)
        if _unnamed:
            out.append(f"      {_unnamed} named from the package id because the Store display")
            out.append("      name could not be resolved.")
    _matched = UBISOFT_REGISTRY_INFO.get("matched", 0)
    _added = UBISOFT_REGISTRY_INFO.get("added", 0)
    if _matched and not _added:
        _note = "  (all already named by the catalog)"
    elif not _matched:
        _note = "  (none installed, or the naming scheme changed)"
    else:
        _note = ""
    out.append(f"  Ubisoft names total    : {UBISOFT_REGISTRY_INFO.get('total', 0)}")
    out.append(f"  Ubisoft registry names : {_matched} found, {_added} used{_note}")
    for _entry in (UBISOFT_REGISTRY_INFO.get("names") or [])[:10]:
        out.append(f"      {_entry}")
    _unmatched = UBISOFT_REGISTRY_INFO.get("unmatched") or []
    if _unmatched:
        out.append("  Ubisoft Connect entries NOT named 'Uplay Install <id>' - if any of")
        out.append("  these are installed games, the naming scheme has changed:")
        for _name in _unmatched[:10]:
            out.append(f"      {_name}")
    if platform_enabled("Epic"):
        out.append(f"  Epic, old launcher     : "
                   f"{'log found' if os.path.isdir(EPIC_LOG_DIR) else 'not found'}")
        if EPIC_INSTALLS.found():
            out.append(f"  Epic, new launcher     : {len(EPIC_BY_DIR)} games")
            for _root, _name in sorted(EPIC_BY_DIR.items(), key=lambda kv: kv[1])[:15]:
                out.append(f"      {_name}  ({_root})")
        else:
            out.append("  Epic, new launcher     : not found")
    with EPIC_LOCK:
        epic_tracked = [(i["title"], i["exe"], i["seen_exe"]) for i in EPIC_GAMES.values()]
    out.append(f"  Epic games tracked     : {len(epic_tracked)}")
    for title, exe, seen in epic_tracked:
        out.append(f"      {title}  (exe: {exe or 'unknown'}, process seen: {seen})")

    section("UBISOFT ACHIEVEMENTS & LIBRARY")
    if not ubisoft_reporting_enabled():
        out.append("  Off (Ubisoft not tracked, or sending achievements is switched off).")
    else:
        info = UBISOFT_ACH_INFO
        out.append(f"  Reporter         : {info.get('status')}")
        out.append(f"  MQTT topics      : {ubisoft_topic_base()}/library, .../icon/<game>/<achievement>")
        out.append(f"  Cache folders    : {info.get('paths') or 'not scanned yet'}")
        out.append(f"  Owned games      : {info.get('owned', 0)}")
        out.append(f"  Spool files      : {info.get('spool_files', 0)}")
        out.append(f"  Last scan        : {info.get('last_scan') or 'never'}")
        out.append(f"  Last publish     : {info.get('last_publish') or 'never'}")
        out.append(f"  Icons sent       : {info.get('icons_sent', 0)}")
        games = info.get("games") or []
        out.append(f"  Games with achievements: {len(games)}")
        for title, variants, earned, total, last in games:
            out.append(f"      {title}  {earned}/{total if total is not None else '?'}  "
                       f"(IDs {', '.join(map(str, variants))}; last unlock {last or 'none'})")
        for err in info.get("errors") or []:
            out.append(f"  ! {err}")

    windows = get_active_window_titles()
    snapshot, processes, running_exes = snapshot_processes()

    section(f"VISIBLE WINDOWS ({len(windows)}) -> ANCESTRY -> VERDICT")
    for win in windows:
        pid = win["pid"]
        title = win["title"]
        if pid <= 0:
            continue
        info = snapshot.get(pid)
        own_exe = info[1] if info else "<process not found>"
        chain = list(ancestor_names(pid, snapshot))
        verdict = find_launcher_ancestor(pid, snapshot)

        # This report is meant to be shared, so the titles of windows that
        # are known not to be games (browser tabs, chat, documents) are left
        # out; only possible games show their title.
        note = ""
        hide_title = True
        if is_browser_title(title):
            note = "skipped: browser/Discord-like title"
        elif own_exe in IGNORE_EXES:
            note = "skipped: launcher or helper process, not a game"
        elif own_exe in NON_GAME_EXES:
            note = "skipped: known non-game program, title never published"
        else:
            hide_title = False
        if not hide_title and not verdict:
            excluded = [n for n in chain if n in ACTIVE_EXCLUSIONS]
            off = [LAUNCHERS[n] for n in chain
                   if n in LAUNCHERS and n not in ACTIVE_LAUNCHERS]
            if excluded:
                note = f"skipped: descends from {excluded[0]} (deliberately excluded)"
            elif off:
                note = f"skipped: {off[0]} is switched off in Platforms"
            if remote:
                hide_title = True

        out.append("")
        hidden = "<hidden: no launcher found>" if remote else "<hidden: not a game window>"
        out.append(f"  title  : {hidden if hide_title else title[:64]}")
        out.append(f"  pid    : {pid}   exe: {own_exe}   size: {win.get('area', 0):,} px")
        out.append(f"  parents: {' -> '.join(chain) if chain else '<none / chain broken>'}")
        try:
            exe_path = psutil.Process(pid).exe()
        except Exception:
            exe_path = ""
        out.append(f"  path   : {exe_path or '<unreadable>'}")
        if exe_path and platform_enabled("Xbox"):
            resolved = os.path.normcase(os.path.abspath(exe_path))
            package = next((pkg for root, pkg in XBOX_OTHER_ROOTS.items()
                            if resolved.startswith(root)), None)
            if package:
                out.append(f"  xbox   : inside Store package {package}, which has no")
                out.append("           game marker file, so it is not counted as a game")
        out.append(f"  verdict: {verdict or 'NOT DETECTED'}")
        if note:
            out.append(f"  reason : {note}")

    # Recompute the ancestry decision without touching any shared state.
    candidates = []
    for win in windows:
        title = win["title"]
        if is_browser_title(title) or win["pid"] <= 0:
            continue
        launcher = find_launcher_ancestor(win["pid"], snapshot)
        if launcher:
            candidates.append((win.get("area", 0), title, launcher))

    found_game = found_launcher = None
    if candidates:
        _, found_game, found_launcher = max(candidates, key=lambda c: c[0])

    epic_title = epic_active_title()
    named_sources = resolve_named_sources(processes, epic_title,
                                          running_exes, windows, snapshot)

    # How each named source finds its game, for the report only.
    source_methods = {
        "Epic": "log / install dir",
        "Steam": "running appid + manifests",
        "Ubisoft": "launcher log",
        "GOG": "registry + process",
        "Battle.net": "install dir",
        "Xbox": "package folder",
        "Riot Games": "game executable",
        "HoYoverse": "game executable",
        "Minecraft": "exe / javaw window",
        "Roblox": "game executable",
        "Rockstar Games": "game executable",
        "PCSX2": "PINE",
        "RPCS3": "PINE",
        "RetroArch": "network commands",
        **{label: "window title + command line" if emulator.windows else "command line"
           for label, emulator in gsa_emulators.EMULATORS.items()}
    }

    if platform_enabled("RetroArch"):
        section("RETROARCH")
        _port = retroarch_port()
        if not RETROARCH_EXES & running_exes:
            out.append(f"  retroarch.exe isn't running (UDP port {_port}).")
        else:
            try:
                _status = retroarch_query(_port)
            except (OSError, ValueError) as e:
                out.append(f"  No answer on UDP port {_port} ({e}).")
                out.append(f"  {RETROARCH_SETUP} Restart RetroArch after switching them on.")
            else:
                if _status:
                    _state, _system, _content = _status
                    out.append(f"  State   : {_state.lower()} (UDP port {_port})")
                    out.append(f"  Content : {_content}")
                    out.append(f"  Title   : {clean_rom_title(_content)}")
                    out.append(f"  Console : {retroarch_console(_system) or 'unknown'}"
                               f" (core system {_system})")
                else:
                    out.append(f"  Answering on UDP port {_port}; no game loaded.")

    section("DETECTION SOURCES, IN PRIORITY ORDER")
    _step = 0
    for _label, _title in named_sources:
        _step += 1
        _how = f"{_label} ({source_methods.get(_label, 'installed games')})"
        out.append(f"  {_step}. {_how:32s}: {_title or '-'}")
    _step += 1
    out.append(f"  {_step}. {'Window ancestry':32s}: {found_game or '-'}"
               f"{f'  [{found_launcher}]' if found_launcher else ''}")

    _off = [name for name in PLATFORM_ORDER if not platform_enabled(name)]
    if _off:
        out.append("")
        out.append(f"  Not checked, switched off: {', '.join(_off)}")

    if len(candidates) > 1:
        out.append("")
        out.append("  Competing windows (largest wins):")
        for area, title, launcher_name in sorted(candidates, reverse=True):
            mark = "  <-- chosen" if title == found_game else ""
            out.append(f"    {area:>12,} px  {title[:40]:42s} [{launcher_name}]{mark}")

    decision = ("idle", "Offline", "None")
    for _label, _title in named_sources:
        if _title:
            decision = ("playing", _title, _label)
            break
    else:
        if found_game:
            decision = ("playing", found_game, found_launcher)
    out.append("")
    out.append(f"  => would publish: {decision[1]}   (launcher: {decision[2]})")

    section("LAUNCHER-FAMILY PROCESSES AND THEIR ROLE")
    unknown = []
    for exe in sorted(e for e in running_exes
                      if any(t in e for t in LAUNCHER_FAMILY_TOKENS)):
        if exe in ACTIVE_LAUNCHERS:
            role = f"launcher -> {ACTIVE_LAUNCHERS[exe]}"
        elif exe in LAUNCHERS:
            role = f"{LAUNCHERS[exe]} is switched off in Platforms"
        elif exe in ACTIVE_EXCLUSIONS:
            role = "excluded (Home Assistant reports this natively)"
        elif exe in IGNORE_EXES:
            role = "helper / launcher window (ignored, correct)"
        elif exe in EPIC_LAUNCHER_EXES:
            role = "Epic liveness signal"
        elif exe in KNOWN_GAME_EXES:
            role = f"game -> {KNOWN_GAME_EXES[exe][1]}"
        else:
            role = "UNRECOGNIZED"
            unknown.append(exe)
        out.append(f"  {exe:36s} {role}")

    if unknown:
        out.append("")
        out.append("  UNRECOGNIZED processes are unknown to Gaming Status Agent. Only a process that")
        out.append("  actually STARTS games belongs in the launcher list; browser and")
        out.append("  service helpers should be ignored instead.")

    if not any("playnite" in e for e in running_exes):
        out.append("")
        out.append("  Playnite is not running. A game started from Playnite that then")
        out.append("  closed Playnite has a broken ancestry chain and cannot be")
        out.append("  attributed to it.")

    out.append("")
    return mask_home("\n".join(out))


# --- SERVICE MANAGEMENT ---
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
# Releases are tagged by date and each agent keeps its own version, so neither
# the tag nor the (unversioned) exe name says whether this agent changed.
# GitHub's "latest" is the newest full release, so pre-releases are never offered.
UPDATE_MANIFEST_URL = ("https://github.com/adamjthompson/Gaming-Status-Agent"
                       "/releases/latest/download/versions.json")
RELEASES_URL = "https://github.com/adamjthompson/Gaming-Status-Agent/releases/latest"
RELEASE_TAG_URL = "https://github.com/adamjthompson/Gaming-Status-Agent/releases/tag/{tag}"
UPDATE_PLATFORM_KEY = "windows"
UPDATE_TITLE = "Gaming Status Agent for Windows"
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
# installing is True while an update is being downloaded and put in place;
# Home Assistant shows it as in progress. waiting is True while a requested
# install is held until the current game ends.
UPDATE_INFO = {"latest": "", "tag": "", "available": False,
               "last_check": 0.0, "last_attempt": 0.0, "error": "",
               "installing": False, "waiting": False}
update_checker = None
tray_icon = None


def update_check_enabled():
    return bool(CONFIG.get("CHECK_FOR_UPDATES", True))


def _is_newer(latest, current):
    try:
        return (tuple(int(p) for p in latest.split("."))
                > tuple(int(p) for p in current.split(".")))
    except (AttributeError, ValueError):
        return False


def _set_update_info(latest, tag):
    """Record the newest release seen. True if it is newer than this copy."""
    available = _is_newer(latest, GSA_VERSION)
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
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(state, f, indent=4)
        os.replace(tmp_path, UPDATE_STATE_FILE)
    except Exception as e:
        debug_log(f"Could not save update state: {e}")
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _fetch_manifest():
    """The latest release's versions.json, as a dict. Raises on any problem."""
    # Only the app version goes out, in the User-Agent; nothing about the user.
    req = urllib.request.Request(
        UPDATE_MANIFEST_URL,
        headers={'User-Agent': f'Gaming-Status-Agent/{GSA_VERSION}'}
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        content = response.read(MAX_MANIFEST_BYTES + 1)
    if len(content) > MAX_MANIFEST_BYTES:
        raise ValueError("versions.json exceeds size limit")
    # utf-8-sig: a BOM written by the release workflow must not break the parse.
    manifest = json.loads(content.decode('utf-8-sig'))
    if not isinstance(manifest, dict):
        raise ValueError("versions.json is not an object")
    return manifest


def _manifest_version(manifest):
    latest = manifest.get(UPDATE_PLATFORM_KEY)
    if not isinstance(latest, str) or not VERSION_RE.match(latest):
        raise ValueError(f"versions.json has no valid {UPDATE_PLATFORM_KEY!r} version: {latest!r}")
    tag = manifest.get("tag")
    return latest, (tag if isinstance(tag, str) and RELEASE_TAG_RE.match(tag) else "")


def fetch_latest_version():
    """(version, tag) of this agent in the latest release. Raises on any problem."""
    return _manifest_version(_fetch_manifest())


def get_update_config_topic():
    return f"homeassistant/update/gsa_{PROFILE_SANITIZED}/config"


def get_update_state_topic():
    return f"homeassistant/update/gsa_{PROFILE_SANITIZED}/state"


# Shown on Home Assistant's update entity while an install is held.
WAITING_SUMMARY = "The update installs when the current game ends."


def _update_state_payload():
    payload = {"installed_version": GSA_VERSION, "title": UPDATE_TITLE}
    with UPDATE_LOCK:
        latest = UPDATE_INFO["latest"]
    # Until a check succeeds Home Assistant shows "unknown", rather than
    # claiming this copy is up to date.
    if latest:
        payload["latest_version"] = latest
        payload["release_url"] = release_url()
    # Sent only where Home Assistant has an Install button. It's always sent
    # there, true or false, because Home Assistant keeps the last value it saw.
    if self_update_supported():
        with UPDATE_LOCK:
            payload["in_progress"] = UPDATE_INFO["installing"]
            payload["release_summary"] = WAITING_SUMMARY if UPDATE_INFO["waiting"] else ""
    return payload


def setup_update_discovery(mqtt_client):
    """Publish the Home Assistant update entity, or remove it while the check is off.

    It sits on the same device as the sensor. Where this copy can replace
    itself (see self_update_status) it also gets an Install button; elsewhere
    Home Assistant offers only the release link.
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
    # Home Assistant's Install button. Only offered where this copy can
    # actually replace itself; elsewhere it shows just the release link.
    if self_update_supported():
        config_payload["command_topic"] = get_update_install_topic()
        config_payload["payload_install"] = INSTALL_PAYLOAD
    mqtt_client.publish(get_update_config_topic(), json.dumps(config_payload), qos=1, retain=True)
    mqtt_client.publish(get_update_state_topic(), json.dumps(_update_state_payload()),
                        qos=1, retain=True)


def refresh_tray_menu():
    icon = tray_icon
    if icon:
        try:
            icon.update_menu()
        except Exception as e:
            debug_log(f"Could not refresh the tray menu: {e}")


def notify(message, title="Gaming Status Agent"):
    """Show a desktop notification. True if it was shown."""
    icon = tray_icon
    if not icon:
        return False
    try:
        icon.notify(message, title)
        return True
    except Exception as e:
        debug_log(f"Could not show a notification: {e}")
        return False


def notify_update(latest):
    action = "install" if self_update_supported() else "download"
    return notify(f"Version {latest} is available. Open Updates in the tray menu to {action} it.",
                  "Gaming Status Agent update")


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
        # Versions already installed automatically, or tried, this session. A
        # failed automatic install isn't retried until the app restarts;
        # Install Update in the tray still works.
        self._auto_tried = set()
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
                self.maybe_auto_install()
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
            debug_log(f"Update available: {latest} (this is {GSA_VERSION}). {release_url()}")
        else:
            debug_log(f"Update check: {GSA_VERSION} is current (latest release has {latest}).")

        # With the check off, the Home Assistant entity has been removed.
        if update_check_enabled():
            _publish_raw(get_update_state_topic(), json.dumps(_update_state_payload()))
        refresh_tray_menu()
        if available:
            # One notification per new version, not one a day; Check Now always
            # answers. With automatic installs on, the notification after
            # the install says it instead.
            if force or (self.state.get("notified") != latest and not auto_install_enabled()):
                if notify_update(latest):
                    self.state["notified"] = latest
        elif force:
            notify(f"Gaming Status Agent {GSA_VERSION} is up to date.")
        _save_update_state(self.state)

    def maybe_auto_install(self):
        if not auto_install_enabled():
            return
        with UPDATE_LOCK:
            latest = UPDATE_INFO["latest"]
            pending = (UPDATE_INFO["available"] and not UPDATE_INFO["installing"]
                       and not UPDATE_INFO["waiting"])
        if not pending or latest in self._auto_tried:
            return
        self._auto_tried.add(latest)
        debug_log(f"Installing version {latest} automatically.")
        start_install("auto")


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


def auto_install_enabled():
    """Install new versions without asking. Off by default; needs the daily
    check, and an exe that can replace itself."""
    return (bool(CONFIG.get("AUTO_INSTALL_UPDATES", False)) and update_check_enabled()
            and self_update_supported())


def auto_install_checked(item=None):
    return bool(CONFIG.get("AUTO_INSTALL_UPDATES", False))


def toggle_auto_install(icon, item):
    CONFIG["AUTO_INSTALL_UPDATES"] = not auto_install_checked()
    save_config()
    debug_log(f"Automatic update installs {'on' if auto_install_checked() else 'off'}.")
    refresh_tray_menu()
    # Installs an update that's already known, once no game is running.
    if update_checker:
        update_checker.wake()


def update_menu_visible(item=None):
    with UPDATE_LOCK:
        return UPDATE_INFO["available"]


def release_menu_visible(item=None):
    """Download Update opens the release page to update by hand. Where this
    copy can install the update itself, Install Update takes its place."""
    return update_menu_visible() and not self_update_supported()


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
    if info.get("waiting"):
        return f"Version {info['latest']} installs when the game ends"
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


# --- SELF-UPDATE (released exe only) ---
# A running exe can't be overwritten, but Windows does let it be renamed. The
# new exe is downloaded beside this one as .new and checked against the
# SHA-256 the release lists. Then this one becomes .old, the new one takes its
# name and is started, and this copy exits. The path doesn't change, so Start
# at login and gsa_config.json (next to the exe) carry on as they were.
#
# The checksum catches a corrupted or substituted download. It can't help if
# the GitHub account itself is taken over, since that controls both files.
RELEASE_ASSET_URL = ("https://github.com/adamjthompson/Gaming-Status-Agent"
                     "/releases/download/{tag}/GamingStatusAgent.exe")
MAX_EXE_BYTES = 256 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
INSTALL_PAYLOAD = "install"
# The new copy waits this long before deleting the old exe, so a version that
# fails on start leaves GamingStatusAgent.exe.old to rename back by hand.
OLD_EXE_KEEP_SECONDS = 60
IDLE_RECHECK_SECONDS = 30

# Held from the start of an install until this copy exits (or the install
# fails), so a second request can't start another one.
INSTALL_LOCK = threading.Lock()
# Set when someone at the PC chooses Install Update while an install is waiting
# for a game to end: it then goes ahead without waiting.
INSTALL_NOW = threading.Event()
_SELF_UPDATE_SUPPORT = None


class UpdateInstallError(Exception):
    pass


def self_update_status():
    """(supported, reason). Only a released exe in a folder this account can
    write to can replace itself. Checked once; neither changes while running."""
    global _SELF_UPDATE_SUPPORT
    if _SELF_UPDATE_SUPPORT is None:
        if not getattr(sys, 'frozen', False):
            _SELF_UPDATE_SUPPORT = (False, "running from source")
        else:
            folder = os.path.dirname(sys.executable)
            # os.access() ignores folder permissions on Windows; only a real
            # write shows whether the swap could work.
            try:
                fd, probe = tempfile.mkstemp(prefix=".gsa_write_test_", dir=folder)
                os.close(fd)
                os.remove(probe)
                _SELF_UPDATE_SUPPORT = (True, "")
            except OSError as e:
                _SELF_UPDATE_SUPPORT = (False, f"can't write to {folder} ({e.strerror or e})")
    return _SELF_UPDATE_SUPPORT


def self_update_supported():
    return self_update_status()[0]


def get_update_install_topic():
    return f"homeassistant/update/gsa_{PROFILE_SANITIZED}/install"


def fetch_install_info():
    """(version, tag, sha256, size) for this agent's exe in the latest release."""
    manifest = _fetch_manifest()
    latest, tag = _manifest_version(manifest)
    sha256 = manifest.get("windows_sha256")
    size = manifest.get("windows_size")
    if not tag:
        raise UpdateInstallError("versions.json has no usable release tag")
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        raise UpdateInstallError("versions.json has no valid windows_sha256")
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_EXE_BYTES:
        raise UpdateInstallError("versions.json has no valid windows_size")
    return latest, tag, sha256.lower(), size


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _download_verified(url, dest, sha256, size):
    """Download to dest, which is kept only if the size and SHA-256 match."""
    req = urllib.request.Request(url, headers={'User-Agent': f'Gaming-Status-Agent/{GSA_VERSION}'})
    digest = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(req, timeout=30) as response, open(dest, 'wb') as f:
            if not response.geturl().lower().startswith("https://"):
                raise UpdateInstallError("the download was redirected away from https")
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > size:
                    raise UpdateInstallError("the download is larger than the release lists")
                digest.update(chunk)
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        if total != size:
            raise UpdateInstallError(f"the download is {total} bytes; the release lists {size}")
        if digest.hexdigest() != sha256:
            raise UpdateInstallError("the download doesn't match the release's SHA-256")
    except BaseException:
        _remove_quietly(dest)
        raise


def _game_running():
    with STATE_LOCK:
        return GLOBAL_STATE["status"] == "playing"


def _wait_until_idle():
    """Hold an install nobody at the PC asked for until no game is being
    tracked, so a remote update never cuts a play session short.

    Home Assistant shows a normal update with a note meanwhile, not one in
    progress, which would look stuck, and would stay that way if the PC were
    turned off.
    """
    if INSTALL_NOW.is_set() or not _game_running():
        return
    debug_log("Update will install once the current game ends.")
    _set_install_state(waiting=True)
    while _game_running() and not INSTALL_NOW.wait(IDLE_RECHECK_SECONDS):
        pass


def _set_install_state(installing=False, waiting=False):
    with UPDATE_LOCK:
        UPDATE_INFO.update(installing=installing, waiting=waiting)
    _publish_raw(get_update_state_topic(), json.dumps(_update_state_payload()))
    refresh_tray_menu()


def _child_environment():
    """Environment for starting the new exe.

    PyInstaller marks its own child processes through environment variables.
    Left in place, the new exe would treat itself as part of this one and use
    this copy's unpacked files, which are deleted when it exits.
    """
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for key in ("_MEIPASS2", "_PYI_APPLICATION_HOME_DIR", "_PYI_ARCHIVE_FILE",
                "_PYI_PARENT_PROCESS_LEVEL", "_PYI_SPLASH_IPC", "TCL_LIBRARY", "TK_LIBRARY"):
        env.pop(key, None)
    return env


def _swap_and_restart(new_path, latest):
    """Put the verified new exe in place, start it and close this copy.

    Any failure puts the old exe back and restarts the services, so a failed
    update leaves things as they were.
    """
    exe = sys.executable
    old_path = exe + ".old"
    _remove_quietly(old_path)
    with RESTART_LOCK:
        # Publishes Offline and disconnects cleanly, exactly as Quit does.
        stop_services()
        try:
            os.replace(exe, old_path)
            try:
                os.replace(new_path, exe)
            except OSError:
                os.replace(old_path, exe)
                raise
            try:
                subprocess.Popen(
                    [exe, "--updated-from", GSA_VERSION],
                    cwd=os.path.dirname(exe), env=_child_environment(), close_fds=True,
                    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
            except OSError:
                os.replace(exe, new_path)
                os.replace(old_path, exe)
                raise
        except Exception:
            with UPDATE_LOCK:
                UPDATE_INFO["installing"] = False
            start_services()
            raise
    debug_log(f"Started version {latest}; version {GSA_VERSION} is closing.")
    icon = tray_icon
    if icon:
        try:
            icon.stop()
        except Exception:
            pass
    ROOT.after(0, ROOT.quit)


def _install_worker(source):
    new_path = sys.executable + ".new"
    try:
        # Nobody may be at the PC for these, so they wait for idle.
        if source != "tray":
            _wait_until_idle()
        _set_install_state(installing=True)
        # Always the latest release's own version and hash; nothing about what
        # to install comes from the request itself.
        latest, tag, sha256, size = fetch_install_info()
        if not _is_newer(latest, GSA_VERSION):
            raise UpdateInstallError(f"{GSA_VERSION} is already the latest version")
        debug_log(f"Downloading version {latest} ({size} bytes) from release {tag}.")
        _download_verified(RELEASE_ASSET_URL.format(tag=tag), new_path, sha256, size)
        if source != "tray":
            # A game may have started during the download.
            _wait_until_idle()
            _set_install_state(installing=True)
        _swap_and_restart(new_path, latest)
    except Exception as e:
        _remove_quietly(new_path)
        debug_log(f"Update install failed: {e}")
        with UPDATE_LOCK:
            UPDATE_INFO["error"] = f"Install failed: {e}"[:200]
        _set_install_state()
        if INSTALL_NOW.is_set():
            source = "tray"  # Someone at the PC took it over; tell them.
        INSTALL_LOCK.release()
        if source == "tray":
            reason = str(e)
            ROOT.after(0, lambda: _install_failed_dialog(reason))
        elif source == "auto":
            notify(f"The update couldn't be installed automatically: {e}. "
                   "Open Updates in the tray menu to try again.")


def start_install(source):
    """Install the latest release in the background. False if one is running.
    From the tray, an install that's waiting for a game to end starts now."""
    if not INSTALL_LOCK.acquire(blocking=False):
        with UPDATE_LOCK:
            waiting = UPDATE_INFO["waiting"]
        if waiting and source == "tray":
            debug_log("Installing now instead of waiting for the game to end.")
            INSTALL_NOW.set()
            return True
        debug_log("An update is already waiting to install." if waiting
                  else "An update is already being installed.")
        return False
    INSTALL_NOW.clear()
    threading.Thread(target=_install_worker, args=(source,), daemon=True,
                     name="UpdateInstaller").start()
    return True


def _on_install_command(mqtt_client, userdata, message):
    """Home Assistant's Install button. Runs on paho's network thread, so it
    only checks the request and hands the work to start_install()."""
    try:
        if message.retain:
            # A retained command is a leftover, not someone pressing Install.
            debug_log("Ignoring a retained install command.")
            return
        if message.payload.strip() != INSTALL_PAYLOAD.encode():
            return
        if not (update_check_enabled() and self_update_supported()):
            debug_log("Install requested from Home Assistant, but installing isn't available here.")
            return
        with UPDATE_LOCK:
            available = UPDATE_INFO["available"]
        if not available:
            debug_log("Install requested from Home Assistant, but no newer version is known.")
            return
        debug_log("Install requested from Home Assistant.")
        start_install("home assistant")
    except Exception as e:
        debug_log(f"Could not handle the install command: {e}")


def subscribe_install_command(mqtt_client):
    if self_update_supported():
        topic = get_update_install_topic()
        mqtt_client.message_callback_add(topic, _on_install_command)
        mqtt_client.subscribe(topic, qos=1)


# --- REMOTE DIAGNOSTICS ---
# Gaming Status Server's web UI can ask for the Run Diagnostics report. The
# request and the reply use this agent's own topics, so they work over MQTT and
# through a Gaming Status Server alike, and neither is retained.
DIAGNOSTICS_MAX_BYTES = 256 * 1024
DIAGNOSTICS_COOLDOWN = 30
DIAGNOSTICS_ID_RE = re.compile(r"^[0-9a-f]{8,64}$")
DIAGNOSTICS_LOCK = threading.Lock()
DIAGNOSTICS_STATE = {"running": False, "last": 0.0}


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
        report = build_diagnostic_report(remote=True)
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


def install_menu_visible(item=None):
    with UPDATE_LOCK:
        installing = UPDATE_INFO["installing"]
    return update_menu_visible() and self_update_supported() and not installing


def install_menu_text(item=None):
    with UPDATE_LOCK:
        latest = UPDATE_INFO["latest"]
    return f"Install Update {latest}"


def install_update_from_tray(icon, item):
    ROOT.after(0, _confirm_install)


def _confirm_install():
    with UPDATE_LOCK:
        latest = UPDATE_INFO["latest"]
    detail = "Gaming Status Agent will close and restart after updating."
    if _game_running():
        detail += " The game you're playing will show as a new session."
    if messagebox.askyesno("Gaming Status Agent", f"Install version {latest}?\n\n{detail}"):
        if not start_install("tray"):
            messagebox.showinfo("Gaming Status Agent", "An update is already being installed.")


def _install_failed_dialog(reason):
    if messagebox.askyesno("Gaming Status Agent",
                           f"The update couldn't be installed:\n{reason}\n\n"
                           "Open the release page to download it yourself?"):
        open_release_page(None, None)


def _updated_from_arg():
    try:
        value = sys.argv[sys.argv.index("--updated-from") + 1]
    except (ValueError, IndexError):
        return ""
    return value if VERSION_RE.match(value) else ""


def finish_pending_update():
    """At every start of the released exe: tidy up after an update."""
    if not getattr(sys, 'frozen', False):
        return
    exe = sys.executable
    updated_from = _updated_from_arg()
    if updated_from:
        debug_log(f"Updated from version {updated_from} to {GSA_VERSION}.")
    # A .new left behind was never put in place; it's safe to remove now.
    _remove_quietly(exe + ".new")
    threading.Thread(target=_cleanup_old_exe, args=(exe + ".old", updated_from),
                     daemon=True, name="UpdateCleanup").start()


def _cleanup_old_exe(old_path, updated_from):
    if updated_from:
        # Give the tray icon a moment to appear before notifying.
        time.sleep(5)
        icon = tray_icon
        if icon:
            try:
                icon.notify(f"Updated to version {GSA_VERSION}.", "Gaming Status Agent")
            except Exception as e:
                debug_log(f"Could not show the updated notification: {e}")
    time.sleep(OLD_EXE_KEEP_SECONDS)
    # The old copy may still be closing, which keeps its exe locked briefly.
    for _ in range(60):
        if not os.path.exists(old_path):
            return
        try:
            os.remove(old_path)
            debug_log("Removed the previous version's exe.")
            return
        except OSError:
            time.sleep(5)
    debug_log(f"Could not remove {old_path}; it can be deleted by hand.")


def _build_mqtt_client():
    """paho-mqtt 2.x requires an explicit callback API version; 1.6 rejects it."""
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        return mqtt.Client()


def _rc_is_success(rc):
    value = getattr(rc, 'value', rc)
    return value == 0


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
            subscribe_install_command(mqtt_client)
            subscribe_diagnostics_request(mqtt_client)
            republish_current_state()
            if ubisoft_reporter:
                ubisoft_reporter.request_publish()
        except Exception as e:
            debug_log(f"Post-connect publish failed: {e}")
            _rebuild_mqtt_if_wakeup_broken(mqtt_client, e)
    else:
        debug_log(f"{link_name()} connection refused: {rc}"
                  + ("" if using_server() else " (check credentials/TLS)"))
        if not using_server():
            _note_refusal(rc)


def _on_disconnect(mqtt_client, userdata, *args):
    # paho 1.6 passes (rc); 2.x passes (disconnect_flags, reason_code, properties),
    # so the reason code sits at a different index in each.
    rc = args[1] if len(args) >= 2 else (args[0] if args else None)
    # The Gaming Status Server client logs its own disconnects, with the reason.
    if not _rc_is_success(rc) and not using_server():
        debug_log(f"MQTT connection lost ({rc}); paho will retry automatically.")


def stop_services(restarting=False):
    """Stop everything. When restarting, the running Epic and Ubisoft games are
    kept: their logs announced them once, and won't again."""
    global client, observer, custom_tracker, ubisoft_reporter
    debug_log("Stopping all background services...")

    if ubisoft_reporter:
        ubisoft_reporter.stop()
        ubisoft_reporter.join(timeout=2)
        ubisoft_reporter = None

    if custom_tracker:
        custom_tracker.stop()
        custom_tracker.join(timeout=2)
        custom_tracker = None

    if observer:
        try:
            observer.stop()
            observer.join(timeout=2)
        except Exception:
            pass
        observer = None

    # One that closes in between is dropped by the new poller, which checks
    # that each game is still running.
    if not restarting or not platform_enabled("Epic"):
        with EPIC_LOCK:
            EPIC_GAMES.clear()
    if not restarting or not platform_enabled("Ubisoft"):
        set_ubisoft_game(None)

    if client:
        try:
            _publish_stopped()
            _drop_mqtt_client(client)
        except Exception as e:
            debug_log(f"Error during {link_name()} shutdown: {e}")
        client = None


def _drop_mqtt_client(mqtt_client):
    """Stop an MQTT client and tell the broker it is leaving on purpose.

    Without a clean DISCONNECT the broker publishes our Offline will once it
    notices the connection is gone, which can land after (and overwrite) the
    state the next client publishes. disconnect() raises OSError when paho's
    wake-up socket has died, but the DISCONNECT is queued before that, so
    loop_write() still sends it. When disconnect() succeeds it has already
    sent the packet and closed the socket, and loop_write() does nothing.
    """
    mqtt_client.loop_stop()
    try:
        mqtt_client.disconnect()
    except OSError:
        pass
    mqtt_client.loop_write()


def rebuild_active_tables():
    """Re-derive the tables the ancestry scan consults from the ENABLE_* toggles.

    Called on every start and restart, so a platform switched off in the
    Platforms window stops being detected on Save & Apply. Standalone entry
    points (gsa_diagnose.py) must call this too, or the ancestry scan sees an
    empty launcher table and reports nothing.
    """
    global ACTIVE_LAUNCHERS, ACTIVE_EXCLUSIONS

    ACTIVE_LAUNCHERS = {exe: label for exe, label in LAUNCHERS.items()
                        if platform_enabled(label)}

    # With Steam enabled, ancestry becomes a useful last-resort fallback for a
    # title the manifest scan could not name, so the exclusion is dropped.
    ACTIVE_EXCLUSIONS = set() if platform_enabled("Steam") else set(EXCLUDED_ANCESTOR_EXES)

    disabled = [name for name in PLATFORM_ORDER if not platform_enabled(name)]
    if disabled:
        debug_log(f"Platforms switched off: {', '.join(disabled)}")


# Why MQTT is not connecting, for diagnostics. Empty when nothing is wrong.
MQTT_SETUP_ERROR = ""


def _on_server_status(text, stopped):
    """The Gaming Status Server client stopped retrying: say so once, since
    nothing will be reported until the user acts."""
    if stopped:
        notify(f"Not connected to the Gaming Status Server. {text}")


def _start_server_client():
    """Connect through a Gaming Status Server instead of the MQTT broker.

    The client stands in for paho's (see gsa_server.py), so discovery, state,
    the Ubisoft library and the update entity all go out exactly as before.
    """
    global client, MQTT_SETUP_ERROR
    MQTT_SETUP_ERROR = ""
    client = None
    server = CONFIG.get("SERVER_URL", "")
    token = CONFIG.get("SERVER_TOKEN", "")
    if not (server and token):
        MQTT_SETUP_ERROR = ("Not paired with a Gaming Status Server. Pair with an invite in "
                            "Connection Settings, or connect to your MQTT broker instead.")
        debug_log(MQTT_SETUP_ERROR)
        return
    paired_as = CONFIG.get("SERVER_PROFILE", "")
    if paired_as and paired_as != PROFILE_SANITIZED:
        # The server only accepts the topics of the name it was paired with.
        MQTT_SETUP_ERROR = (f"This device was paired as \"{paired_as}\", but its device name is now "
                            f"\"{PROFILE_SANITIZED}\". Change the name back, or pair again with a new invite.")
        debug_log(MQTT_SETUP_ERROR)
        return

    server_client = gsa_server.ServerClient(
        server, token, home=CONFIG.get("SERVER_HOME_URL", ""), agent="windows",
        version=GSA_VERSION, log=debug_log, on_status=_on_server_status)
    server_client.on_connect = _on_connect
    server_client.on_disconnect = _on_disconnect
    server_client.on_publish = _on_publish
    # The server publishes this if the connection drops, as the broker would.
    server_client.will_set(get_state_topic(), json.dumps(_offline_payload()), qos=1, retain=True)
    client = server_client
    client.loop_start()


def _start_mqtt():
    """Build the MQTT client and start connecting in the background, or the
    Gaming Status Server client when that's the chosen connection."""
    global client, MQTT_SETUP_ERROR
    if using_server():
        _start_server_client()
        return
    MQTT_SETUP_ERROR = ""
    client = _build_mqtt_client()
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
            client.tls_set(ca_certs=ca_cert or None)
            debug_log("MQTT TLS enabled.")
        except Exception as e:
            # Connecting anyway would send the login unencrypted to a broker
            # the user asked to reach over TLS. Detection still runs; nothing
            # is published until the TLS settings are fixed.
            MQTT_SETUP_ERROR = f"TLS setup failed, not connecting: {e}"
            debug_log(f"MQTT {MQTT_SETUP_ERROR}. Fix the CA certificate or turn TLS off.")
            client = None

    if client:
        # Last Will: if this machine sleeps, crashes or loses power, the broker
        # publishes Offline on our behalf instead of leaving a stale game retained.
        try:
            client.will_set(get_state_topic(), json.dumps(_offline_payload()), qos=1, retain=True)
        except Exception as e:
            debug_log(f"Could not set MQTT last will: {e}")

        try:
            client.reconnect_delay_set(min_delay=1, max_delay=60)
            # connect_async + loop_start retries on its own, so a broker that is
            # still booting at login no longer leaves us permanently disconnected.
            client.connect_async(CONFIG.get("MQTT_BROKER", "localhost"),
                                 CONFIG.get("MQTT_PORT", 1883), 60)
            client.loop_start()
        except Exception as e:
            debug_log(f"MQTT setup failed (check IP/Port): {e}")


def start_services():
    global observer, custom_tracker, ubisoft_reporter
    global CONFIG, PROFILE_SANITIZED
    global GOG_BY_PATH, GOG_BY_NAME, GOG_ID_BY_TITLE, BATTLENET_BY_DIR
    global STEAM_BY_DIR, STEAM_BY_APPID, XBOX_BY_DIR
    debug_log("Starting Gaming Status Agent services...")
    _reset_refusal()

    CONFIG = load_config()
    PROFILE_SANITIZED = sanitize_topic_part(CONFIG.get("HA_DEVICE_NAME", "User"))
    rebuild_active_tables()

    _start_mqtt()

    observer = Observer()
    if platform_enabled("Epic") and os.path.exists(EPIC_LOG_DIR):
        epic_mapping = get_epic_mapping()
        epic_handler = GameLogHandler("Epic", os.path.join(EPIC_LOG_DIR, EPIC_LOG_FILE), epic_mapping)
        observer.schedule(epic_handler, path=EPIC_LOG_DIR, recursive=False)
        debug_log(f"Monitoring Epic Logs at: {EPIC_LOG_DIR}")

    if not platform_enabled("Ubisoft"):
        UBISOFT_REGISTRY_INFO.update({"total": 0, "matched": 0, "added": 0,
                                      "unmatched": [], "names": []})
    else:
        ubi_log_dir, ubi_mapping = get_ubisoft_info()
        if ubi_log_dir and os.path.exists(ubi_log_dir):
            ubi_handler = GameLogHandler("Ubisoft", os.path.join(ubi_log_dir, UBI_LOG_FILE), ubi_mapping)
            observer.schedule(ubi_handler, path=ubi_log_dir, recursive=False)
            debug_log(f"Monitoring Ubisoft Logs at: {ubi_log_dir}")

        if ubisoft_reporting_enabled():
            install_dir = get_ubisoft_install_dir()
            ubisoft_reporter = UbisoftReporter(ubi_mapping, install_dir)
            spool_handler = UbisoftSpoolHandler(ubisoft_reporter)
            for spool_dir in gsa_ubisoft.find_paths(LOCAL_APPDATA, PROGRAM_DATA, install_dir)["spool"]:
                try:
                    observer.schedule(spool_handler, path=spool_dir, recursive=True)
                    debug_log(f"Watching Ubisoft achievements at: {spool_dir}")
                except Exception as e:
                    debug_log(f"Could not watch {spool_dir}: {e}")

    try:
        observer.start()
    except Exception as e:
        debug_log(f"Could not start log observer: {e}")

    # Refreshed on every restart, so newly installed games appear after a
    # Save & Apply rather than needing Gaming Status Agent to be closed and reopened.
    # A platform that is off is left with an empty map, which every lookup
    # already treats as "nothing to match".
    GOG_BY_PATH, GOG_BY_NAME, GOG_ID_BY_TITLE = (
        get_gog_mapping() if platform_enabled("GOG") else ({}, {}, {}))
    BATTLENET_BY_DIR = get_battlenet_mapping() if platform_enabled("Battle.net") else {}
    STEAM_BY_DIR, STEAM_BY_APPID = get_steam_mapping() if platform_enabled("Steam") else ({}, {})
    XBOX_BY_DIR = get_xbox_mapping() if platform_enabled("Xbox") else {}

    custom_tracker = CustomGameTracker()
    custom_tracker.daemon = True
    custom_tracker.start()
    debug_log("Universal Game Poller started successfully")

    if ubisoft_reporter:
        ubisoft_reporter.start()
        debug_log("Ubisoft achievements reporter started")


# Serialises restarts. Two quick saves must not interleave stop and start.
RESTART_LOCK = threading.Lock()


def restart_services():
    """Restart in the background so a settings window closes at once.

    stop_services() waits for the poller and the final MQTT publish, and
    start_services() rescans every platform; on the Tk thread that froze the
    whole UI for seconds. Neither touches Tk, so they are safe off it.
    """
    def worker():
        with RESTART_LOCK:
            try:
                stop_services(restarting=True)
                start_services()
            except Exception as e:
                debug_log(f"Restart failed: {e}")

    threading.Thread(target=worker, daemon=True).start()


# Shortest time between two rebuilds of the MQTT client, in seconds.
MQTT_REBUILD_MIN_GAP = 30
# A rebuild is queued or running; later failures wait for it instead.
_mqtt_rebuild_pending = False
# time.monotonic() of the last rebuild, or None before the first. Not 0: the
# clock's zero is arbitrary (on Windows it is boot time, which can be under
# MQTT_REBUILD_MIN_GAP seconds ago), so 0 could delay the first rebuild.
_mqtt_last_rebuild = None
_MQTT_REBUILD_STATE_LOCK = threading.Lock()


def _rebuild_mqtt_if_wakeup_broken(broken, error):
    """Replace an MQTT client whose internal wake-up socket has died.

    paho wakes its network thread through a loopback socket pair that it
    creates once, in loop_start(), and never repairs. When Windows aborts that
    pair (WinError 10053, seen in the first minute or so after login or after
    waking from sleep), every publish() and keepalive ping raises OSError.
    Pairs created in that window can die too, so more than one rebuild in a
    row is expected. The link then drops every 60 seconds,
    the post-connect republish is skipped, and Home Assistant stays on the
    broker's Offline will until Gaming Status Agent is restarted. Only a new
    client gets a new pair. publish() raises OSError for no other reason.
    """
    global _mqtt_rebuild_pending
    if not isinstance(error, OSError):
        return
    # Every publish on the broken client fails the same way (the Ubisoft
    # reporter can send dozens of icons in a row); one rebuild covers them all.
    with _MQTT_REBUILD_STATE_LOCK:
        if _mqtt_rebuild_pending:
            return
        _mqtt_rebuild_pending = True

    def worker():
        global _mqtt_rebuild_pending, _mqtt_last_rebuild
        try:
            # If whatever kills the pair keeps doing it, rebuilding on every
            # failure would reconnect to the broker as fast as it answers.
            wait = 0
            if _mqtt_last_rebuild is not None:
                wait = _mqtt_last_rebuild + MQTT_REBUILD_MIN_GAP - time.monotonic()
            if wait > 0:
                debug_log(f"MQTT wake-up socket is broken again; rebuilding in {wait:.1f}s.")
                time.sleep(wait)
            with RESTART_LOCK:
                if client is not broken:
                    return  # already replaced, or the services are stopping
                debug_log("MQTT wake-up socket is broken; rebuilding the MQTT client.")
                try:
                    _drop_mqtt_client(broken)
                except Exception as e:
                    debug_log(f"Error while dropping the broken MQTT client: {e}")
                _start_mqtt()
                _mqtt_last_rebuild = time.monotonic()
        finally:
            with _MQTT_REBUILD_STATE_LOCK:
                _mqtt_rebuild_pending = False

    threading.Thread(target=worker, daemon=True).start()


# --- GUI & SYSTEM TRAY ---
def check_initial_config():
    global CONFIG

    # load_config() with no file returns the defaults, which the wizard edits
    # in place. The wizard always writes the file, so it runs only once.
    CONFIG = load_config()
    if not os.path.exists(CONFIG_FILE):
        run_setup_wizard()


def _focus_existing(name):
    """Return True if this window is already open, raising it instead of duplicating."""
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
    win = tk.Toplevel(ROOT)
    OPEN_WINDOWS[key] = win
    win.title(title)
    win.resizable(False, False)
    win.attributes('-topmost', True)
    win.protocol("WM_DELETE_WINDOW", lambda: (OPEN_WINDOWS.pop(key, None), win.destroy()))
    return win


def _add_entry_rows(win, fields, row=0, widgets=None):
    """Lay out label/entry pairs and return their StringVars plus the next row.
    The entries are also added to widgets, when given."""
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
    tk.Button(win, text="Save & Apply", command=on_save, width=20).grid(
        row=row, column=0, columnspan=2, padx=15, pady=15)
    _close_button_only(win)
    win.focus_force()
    win.after_idle(win.attributes, '-topmost', False)


GWL_STYLE = -16
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
SWP_FRAME_ONLY = 0x0027  # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED


def _close_button_only(win):
    """Drop the minimize and maximize buttons from a fixed-size dialog.

    Windows keeps a greyed-out maximize button on a non-resizable window,
    which leaves a wide gap in the title bar. With both boxes removed it
    shows a close button alone, like any other settings dialog.
    """
    try:
        win.update_idletasks()
        user32 = ctypes.windll.user32
        # winfo_id() is Tk's client window; the title bar belongs to its parent.
        hwnd = user32.GetParent(win.winfo_id())
        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        user32.SetWindowLongW(hwnd, GWL_STYLE, style & ~(WS_MINIMIZEBOX | WS_MAXIMIZEBOX))
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAME_ONLY)
    except Exception as e:
        debug_log(f"Could not simplify the title bar: {e}")


MQTT_FIELDS = [
    ("MQTT_BROKER", "MQTT Broker IP"),
    ("MQTT_PORT", "MQTT Port"),
    ("MQTT_USER", "MQTT Username"),
    ("MQTT_PASS", "MQTT Password"),
]
SERVER_PAIRING_KEYS = ("SERVER_URL", "SERVER_TOKEN", "SERVER_LABEL", "SERVER_PROFILE")
NOTE_COLOR = "gray40"


def _set_state(widgets, enabled):
    for widget in widgets:
        try:
            widget.config(state=tk.NORMAL if enabled else tk.DISABLED)
        except tk.TclError:
            pass


class ConnectionForm:
    """The Connection Settings fields, shared by the tray window and the wizard:
    the device name, how to reach Home Assistant (an MQTT broker, or a Gaming
    Status Server, one at a time), and the poll rate.

    Nothing reaches CONFIG until apply(), except a new pairing, which is saved
    at once: the server has already created the device, and its token can't
    be fetched again.
    """

    def __init__(self, win, row=0):
        self.win = win
        self.mqtt_widgets = []
        self.server_widgets = []
        self.pairing = {key: CONFIG.get(key, "") for key in SERVER_PAIRING_KEYS}

        self.vars, row = _add_entry_rows(win, [("HA_DEVICE_NAME", "HA Device Name")], row)
        self.connection = tk.StringVar(value="server" if using_server() else "mqtt")

        # The MQTT broker
        tk.Radiobutton(win, text="Connect to my MQTT broker (at home)", variable=self.connection,
                       value="mqtt", command=self.update_states).grid(
            row=row, column=0, columnspan=2, padx=15, pady=(10, 0), sticky="w")
        row += 1
        mqtt_vars, row = _add_entry_rows(win, MQTT_FIELDS, row, self.mqtt_widgets)
        self.vars.update(mqtt_vars)
        self.tls = tk.BooleanVar(value=bool(CONFIG.get("MQTT_TLS", False)))
        check = tk.Checkbutton(win, text="Use TLS (port is usually 8883)", variable=self.tls)
        check.grid(row=row, column=1, padx=10, pady=4, sticky="w")
        self.mqtt_widgets.append(check)
        row += 1
        tk.Label(win, text="Without TLS, your MQTT password is sent unencrypted.",
                 fg=NOTE_COLOR).grid(row=row, column=1, padx=10, pady=(0, 4), sticky="w")
        row += 1
        tk.Label(win, text="CA Cert (optional)").grid(row=row, column=0, padx=15, pady=8, sticky="e")
        self.ca = tk.StringVar(value=str(CONFIG.get("MQTT_CA_CERT", "")))
        entry = tk.Entry(win, textvariable=self.ca, width=32)
        entry.grid(row=row, column=1, padx=10, pady=8, sticky="w")
        self.mqtt_widgets.append(entry)
        row += 1

        # A Gaming Status Server
        tk.Radiobutton(win, text="Connect through a Gaming Status Server (works anywhere)",
                       variable=self.connection, value="server", command=self.update_states).grid(
            row=row, column=0, columnspan=2, padx=15, pady=(10, 0), sticky="w")
        row += 1
        self.status = tk.StringVar()
        tk.Label(win, textvariable=self.status, justify="left", wraplength=300).grid(
            row=row, column=1, padx=10, pady=4, sticky="w")
        row += 1
        buttons = tk.Frame(win)
        buttons.grid(row=row, column=1, padx=10, pady=4, sticky="w")
        self.pair_button = tk.Button(buttons, text="Pair with Invite...", command=self.open_pair_dialog)
        self.pair_button.pack(side=tk.LEFT)
        self.forget_button = tk.Button(buttons, text="Forget Pairing", command=self.forget)
        self.forget_button.pack(side=tk.LEFT, padx=(8, 0))
        row += 1
        tk.Label(win, text="Address at Home (optional)").grid(row=row, column=0, padx=15, pady=8, sticky="e")
        self.home = tk.StringVar(value=str(CONFIG.get("SERVER_HOME_URL", "")))
        entry = tk.Entry(win, textvariable=self.home, width=32)
        entry.grid(row=row, column=1, padx=10, pady=8, sticky="w")
        self.server_widgets.append(entry)
        row += 1
        tk.Label(win, justify="left", wraplength=300, fg=NOTE_COLOR,
                 text="Tried first, so reporting keeps working at home when the internet "
                      "is down. Usually http://, so this device's pairing key crosses "
                      "your home network unencrypted.").grid(
            row=row, column=1, padx=10, pady=(0, 4), sticky="w")
        row += 1

        poll_vars, row = _add_entry_rows(win, [("POLL_INTERVAL", "Universal Poller Rate (s)")], row)
        self.vars.update(poll_vars)
        self.next_row = row
        self.refresh_status()
        self.update_states()

    # --- display ---

    def paired(self):
        return bool(self.pairing.get("SERVER_TOKEN") and self.pairing.get("SERVER_URL"))

    def refresh_status(self):
        if not self.paired():
            self.status.set("Not paired yet. Ask the server's owner for an invite.")
        else:
            text = (f"Paired as \"{self.pairing.get('SERVER_LABEL')}\" with "
                    f"{self.pairing.get('SERVER_URL')}.")
            live = client if isinstance(client, gsa_server.ServerClient) else None
            if live and using_server() and CONFIG.get("SERVER_TOKEN") == self.pairing.get("SERVER_TOKEN"):
                text += f"\n{live.status}"
            self.status.set(text)
        self.update_states()

    def update_states(self):
        server = self.connection.get() == "server"
        _set_state(self.mqtt_widgets, not server)
        _set_state(self.server_widgets, server)
        self.pair_button.config(state=tk.NORMAL if server else tk.DISABLED)
        self.forget_button.config(state=tk.NORMAL if server and self.paired() else tk.DISABLED)

    # --- pairing ---

    def forget(self):
        if not messagebox.askyesno(
                "Gaming Status Agent",
                "Forget this pairing?\n\nTo connect through the server again, you'll need a new "
                "invite. Ask the server's owner to revoke this device too.", parent=self.win):
            return
        self.pairing = {key: "" for key in SERVER_PAIRING_KEYS}
        self.connection.set("mqtt")
        self.refresh_status()

    def open_pair_dialog(self):
        name = _clean_name(self.vars["HA_DEVICE_NAME"].get())
        if not name:
            messagebox.showerror("Error", "Enter the HA Device Name first. It becomes your Home "
                                 "Assistant sensor.", parent=self.win)
            return
        profile = sanitize_topic_part(name)

        dialog = tk.Toplevel(self.win)
        dialog.title("Pair with a Gaming Status Server")
        dialog.resizable(False, False)
        dialog.transient(self.win.winfo_toplevel())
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
        buttons = tk.Frame(dialog)
        buttons.grid(row=6, column=0, columnspan=2, pady=(6, 14))
        pair_button = tk.Button(buttons, text="Pair", width=10)
        pair_button.pack(side=tk.LEFT, padx=6)
        tk.Button(buttons, text="Cancel", width=10, command=dialog.destroy).pack(side=tk.LEFT, padx=6)

        result = {}

        def finished():
            if not dialog.winfo_exists():
                return
            if "error" in result:
                message.set(str(result["error"]))
                pair_button.config(state=tk.NORMAL)
                return
            if "paired" not in result:
                dialog.after(100, finished)
                return
            paired = result["paired"]
            self.pairing = {"SERVER_URL": paired["server"], "SERVER_TOKEN": paired["token"],
                            "SERVER_LABEL": paired["label"], "SERVER_PROFILE": paired["profile"]}
            # Saved now: the token can't be fetched again. Which connection is
            # used still changes only on Save & Apply.
            CONFIG.update(self.pairing)
            if not save_config():
                messagebox.showerror("Error", "Paired, but the pairing couldn't be saved. See "
                                     "gsa_debug.log for details.", parent=dialog)
            debug_log(f"Paired with {paired['server']} as {paired['label']!r} ({paired['profile']}).")
            self.connection.set("server")
            self.refresh_status()
            dialog.destroy()
            note = "" if paired["approved"] else (
                "\n\nThe server's owner must approve this device before it can report.")
            messagebox.showinfo("Gaming Status Agent",
                                f"Paired as \"{paired['label']}\". Choose Save & Apply to connect."
                                + note, parent=self.win)

        def start():
            message.set("")
            try:
                server, invite_code = gsa_server.parse_invite(link.get(), code.get())
            except gsa_server.PairingError as e:
                message.set(str(e))
                return
            pair_button.config(state=tk.DISABLED)
            message.set("Pairing...")

            def worker():
                try:
                    result["paired"] = gsa_server.pair(server, invite_code, name, profile, "windows", GSA_VERSION)
                except gsa_server.PairingError as e:
                    result["error"] = e
                except Exception as e:
                    result["error"] = f"Pairing failed: {e}"

            threading.Thread(target=worker, daemon=True).start()
            dialog.after(100, finished)

        pair_button.config(command=start)
        _close_button_only(dialog)
        link_entry.focus_force()
        dialog.grab_set()

    # --- saving ---

    def apply(self, parent=None):
        """Copy the fields into CONFIG. Returns False, having said why, if
        something is missing or wrong; nothing is changed in that case."""
        name = _clean_name(self.vars["HA_DEVICE_NAME"].get())
        # Checked before anything is written: clearing this field moved the
        # sensor to the generic sensor.gsa_user topic and emptied Profile Name,
        # with no indication that either had happened.
        if not name:
            messagebox.showerror(
                "Error",
                "HA Device Name cannot be empty.\n\n"
                "It becomes your Home Assistant sensor name and the MQTT topic.",
                parent=parent)
            return False
        try:
            home = gsa_server.normalize_server_url(self.home.get(), default_scheme="http")
        except gsa_server.PairingError as e:
            messagebox.showerror("Error", f"Address at Home: {e}", parent=parent)
            return False
        server = self.connection.get() == "server"
        if server and not self.paired():
            messagebox.showerror("Error", "Pair with an invite first, or connect to your MQTT "
                                 "broker instead.", parent=parent)
            return False
        if server and sanitize_topic_part(name) != self.pairing.get("SERVER_PROFILE"):
            # The server only accepts the topics this device was paired with.
            messagebox.showerror(
                "Error",
                f"This device was paired as \"{self.pairing.get('SERVER_PROFILE')}\", so its "
                f"device name can't change while it uses the server.\n\nChange the name back, "
                f"or forget the pairing and pair again with a new invite.", parent=parent)
            return False

        CONFIG["HA_DEVICE_NAME"] = name
        for key, _ in MQTT_FIELDS:
            val = self.vars[key].get()
            if key == "MQTT_PORT":
                val = _coerce_int(val, 1883, 1, 65535)
            elif key in ("MQTT_BROKER", "MQTT_USER"):
                # A trailing space in the broker address fails to connect with
                # a DNS error that gives no hint of the real cause.
                val = _clean_name(val)
            CONFIG[key] = val
        CONFIG["POLL_INTERVAL"] = _coerce_int(self.vars["POLL_INTERVAL"].get(), 5, 1, 3600)
        CONFIG["MQTT_TLS"] = bool(self.tls.get())
        CONFIG["MQTT_CA_CERT"] = self.ca.get().strip()
        CONFIG["CONNECTION"] = "server" if server else "mqtt"
        CONFIG["SERVER_HOME_URL"] = home
        CONFIG.update(self.pairing)
        return True


def show_settings_ui():
    if _focus_existing("settings"):
        return

    settings_win = _make_settings_window("settings", "Gaming Status Agent - Connection Settings")
    form = ConnectionForm(settings_win)

    def save_settings():
        if not form.apply(parent=settings_win):
            return

        if not save_config():
            messagebox.showerror("Error", "Could not save settings. See gsa_debug.log for details.")
            return

        OPEN_WINDOWS.pop("settings", None)
        settings_win.destroy()
        # Stopping publishes Offline and disconnects cleanly, so switching
        # between the broker and the server never fires a stale last will.
        restart_services()

    _finish_settings_window(settings_win, form.next_row, save_settings)


def open_settings(icon, item):
    ROOT.after(0, show_settings_ui)


def gamertag_fields(enabled=None):
    """(config key, platform name) for each tracked platform that has a gamertag.

    Listed in PLATFORM_ORDER, and only while the platform is switched on: a
    gamertag for something that is not being tracked is never published, so
    showing the field would only invite filling in a box that does nothing.
    The wizard passes its not-yet-saved selection as enabled, a set of labels.
    """
    is_on = platform_enabled if enabled is None else (lambda name: name in enabled)
    return [(LAUNCHER_PROFILE_KEYS[name], name) for name in PLATFORM_ORDER
            if name in LAUNCHER_PROFILE_KEYS and is_on(name)]


def show_gamertags_ui():
    if _focus_existing("gamertags"):
        return

    fields = gamertag_fields()
    gt_win = _make_settings_window("gamertags", "Gaming Status Agent - Gamertags")

    if not fields:
        tk.Label(gt_win, text="No tracked platform uses a gamertag.\n"
                              "Turn one on under Platforms first.",
                 justify="left").grid(row=0, column=0, columnspan=2,
                                      padx=15, pady=20, sticky="w")
        _finish_settings_window(gt_win, 1, lambda: (OPEN_WINDOWS.pop("gamertags", None),
                                                    gt_win.destroy()))
        return

    vars_dict, row = _add_entry_rows(gt_win, fields)

    def save_gamertags():
        for key, _ in fields:
            CONFIG[key] = vars_dict[key].get().strip()

        if not save_config():
            messagebox.showerror("Error", "Could not save settings. See gsa_debug.log for details.")
            return

        OPEN_WINDOWS.pop("gamertags", None)
        gt_win.destroy()
        restart_services()

    _finish_settings_window(gt_win, row, save_gamertags)


def open_gamertags(icon, item):
    ROOT.after(0, show_gamertags_ui)


def _add_platform_checks(win, row, notes=None):
    """One checkbox per platform, ticked from CONFIG, in PLATFORM_ORDER.

    notes maps a label to text shown after its name. Returns ({label: var},
    next row). Shared by the tray window and the wizard.
    """
    notes = {**PLATFORM_NOTES, **(notes or {})}
    vars_dict = {}
    # Two columns, read down and then across, so the window fits small screens.
    per_column = (len(PLATFORM_ORDER) + 1) // 2
    for index, label in enumerate(PLATFORM_ORDER):
        var = tk.BooleanVar(value=platform_enabled(label))
        vars_dict[label] = var
        text = f"{label}  ({notes[label]})" if label in notes else label
        tk.Checkbutton(win, text=text, variable=var).grid(
            row=row + index % per_column, column=index // per_column, padx=15, sticky="w")
    row += per_column
    # Not a platform: an option of Ubisoft's, shown just after the list.
    var = tk.BooleanVar(value=bool(CONFIG.get("UBISOFT_ACHIEVEMENTS", True)))
    vars_dict[UBISOFT_ACHIEVEMENTS_OPTION] = var
    tk.Checkbutton(win, text="Send Ubisoft achievements and library to Home Assistant "
                             "(Ubisoft must be enabled)",
                   variable=var).grid(row=row, column=0, columnspan=2, padx=15,
                                      pady=(6, 0), sticky="w")
    row += 1
    return vars_dict, row


UBISOFT_ACHIEVEMENTS_OPTION = "UBISOFT_ACHIEVEMENTS"


def _apply_platform_values(vars_dict):
    for label, var in vars_dict.items():
        if label == UBISOFT_ACHIEVEMENTS_OPTION:
            CONFIG["UBISOFT_ACHIEVEMENTS"] = bool(var.get())
        else:
            CONFIG[PLATFORM_ENABLE_KEYS[label]] = bool(var.get())


def show_platforms_ui():
    if _focus_existing("platforms"):
        return

    plat_win = _make_settings_window("platforms", "Gaming Status Agent - Platforms")

    tk.Label(plat_win, text="Which platforms should be tracked?",
             font=("", 9, "bold")).grid(row=0, column=0, columnspan=2,
                                        padx=15, pady=(12, 6), sticky="w")

    vars_dict, row = _add_platform_checks(plat_win, 1)

    def save_platforms():
        _apply_platform_values(vars_dict)

        if not save_config():
            messagebox.showerror("Error", "Could not save settings. See gsa_debug.log for details.")
            return

        OPEN_WINDOWS.pop("platforms", None)
        plat_win.destroy()
        restart_services()

    _finish_settings_window(plat_win, row, save_platforms)


def open_platforms(icon, item):
    ROOT.after(0, show_platforms_ui)


CUSTOM_TYPES = ["Executable (.exe)", "Window Title"]
CUSTOM_MATCHES = ["Starts With", "Exact Match", "Contains"]


def custom_game_rule(game):
    """A rule as the windows show it, whichever way the config file has it."""
    g_type = game.get("type") or ("Executable (.exe)" if game.get("exe") else "Window Title")
    target = game.get("target", game.get("exe", game.get("window", "")))
    return {"title": str(game.get("title", "")), "type": str(g_type),
            "target": str(target), "match": str(game.get("match", "Starts With"))}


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

    cg_win = tk.Toplevel(ROOT)
    OPEN_WINDOWS["custom_games"] = cg_win
    cg_win.title("Gaming Status Agent - Custom Games")
    cg_win.geometry("540x350")
    cg_win.attributes('-topmost', True)
    cg_win.protocol("WM_DELETE_WINDOW",
                    lambda: (OPEN_WINDOWS.pop("custom_games", None), cg_win.destroy()))

    columns = ('title', 'type', 'target', 'match')
    tree = ttk.Treeview(cg_win, columns=columns, show='headings')
    tree.heading('title', text='Game Title')
    tree.heading('type', text='Match Method')
    tree.heading('target', text='Target Value')
    tree.heading('match', text='Rule')

    tree.column('title', width=130)
    tree.column('type', width=120)
    tree.column('target', width=150)
    tree.column('match', width=110)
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
        rule_win = tk.Toplevel(cg_win)
        rule_win.title("Add Custom Game" if index is None else "Edit Custom Game")
        rule_win.geometry("380x280")

        def choice(value, choices):
            return value if value in choices else choices[0]

        tk.Label(rule_win, text="Game Title:").pack(pady=2)
        title_entry = tk.Entry(rule_win, width=40)
        title_entry.insert(0, rule.get("title", ""))
        title_entry.pack()

        tk.Label(rule_win, text="Match Method:").pack(pady=2)
        type_var = tk.StringVar(value=choice(rule.get("type"), CUSTOM_TYPES))
        ttk.Combobox(rule_win, textvariable=type_var, values=CUSTOM_TYPES, state="readonly", width=37).pack()

        tk.Label(rule_win, text="Target Value (e.g., game.exe or Window Name):").pack(pady=2)
        target_entry = tk.Entry(rule_win, width=40)
        target_entry.insert(0, rule.get("target", ""))
        target_entry.pack()

        tk.Label(rule_win, text="Window Match Rule (Only applies to Window Title):").pack(pady=2)
        match_var = tk.StringVar(value=choice(rule.get("match"), CUSTOM_MATCHES))
        ttk.Combobox(rule_win, textvariable=match_var, values=CUSTOM_MATCHES, state="readonly", width=37).pack()

        def save_rule():
            new = {"title": title_entry.get().strip(), "type": type_var.get(),
                   "target": target_entry.get().strip(), "match": match_var.get()}
            if not new["title"]:
                messagebox.showerror("Error", "Game Title is required.", parent=rule_win)
                return
            if not new["target"]:
                messagebox.showerror("Error", "Target Value is required.", parent=rule_win)
                return

            def change(games):
                if index is None:
                    games.append(new)
                else:
                    games[index] = new

            if not change_custom_games(change):
                messagebox.showerror("Error", "Could not save. See gsa_debug.log for details.",
                                     parent=rule_win)
                return

            refresh_list(index)
            rule_win.destroy()
            restart_services()

        tk.Button(rule_win, text="Save Game", command=save_rule).pack(pady=15)
        rule_win.transient(cg_win)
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
            messagebox.showerror("Error", "Could not save. See gsa_debug.log for details.", parent=cg_win)
            return

        refresh_list()
        restart_services()

    btn_frame = tk.Frame(cg_win)
    btn_frame.pack(pady=10)
    tk.Button(btn_frame, text="Add Game", command=edit_rule, width=15).pack(side=tk.LEFT, padx=10)
    tk.Button(btn_frame, text="Edit Selected", command=edit_game, width=15).pack(side=tk.LEFT, padx=10)
    tk.Button(btn_frame, text="Remove Selected", command=remove_game, width=15).pack(side=tk.LEFT, padx=10)

    cg_win.focus_force()
    cg_win.after_idle(cg_win.attributes, '-topmost', False)


def open_custom_games(icon, item):
    ROOT.after(0, show_custom_games_ui)


def show_diagnostics_ui():
    if _focus_existing("diagnostics"):
        return

    diag_win = tk.Toplevel(ROOT)
    OPEN_WINDOWS["diagnostics"] = diag_win
    diag_win.title("Gaming Status Agent - Diagnostics")
    diag_win.geometry("860x600")
    diag_win.protocol("WM_DELETE_WINDOW",
                      lambda: (OPEN_WINDOWS.pop("diagnostics", None), diag_win.destroy()))

    text = scrolledtext.ScrolledText(diag_win, wrap=tk.NONE, font=("Consolas", 9))
    text.pack(fill=tk.BOTH, expand=True, padx=10, pady=(10, 4))
    text.insert(tk.END, "Collecting diagnostics...")
    text.config(state=tk.DISABLED)

    status = tk.Label(diag_win, text="", anchor="w")
    status.pack(fill=tk.X, padx=12)

    def set_report(report):
        # Arrives from the worker thread, so this runs via ROOT.after.
        if not diag_win.winfo_exists():
            return
        text.config(state=tk.NORMAL)
        text.delete("1.0", tk.END)
        text.insert(tk.END, report)
        text.config(state=tk.DISABLED)

    def collect():
        try:
            report = build_diagnostic_report()
        except Exception as e:
            debug_log(f"Diagnostics failed: {e}")
            report = mask_home(f"Diagnostics failed: {e}")
        ROOT.after(0, lambda: set_report(report))

    def refresh():
        text.config(state=tk.NORMAL)
        text.delete("1.0", tk.END)
        text.insert(tk.END, "Collecting diagnostics...")
        text.config(state=tk.DISABLED)
        status.config(text="")
        threading.Thread(target=collect, daemon=True).start()

    def copy_report():
        try:
            ROOT.clipboard_clear()
            ROOT.clipboard_append(text.get("1.0", tk.END))
            ROOT.update_idletasks()
            status.config(text="Copied to clipboard.")
        except Exception as e:
            status.config(text=f"Could not copy: {e}")

    def save_report():
        path = os.path.join(BASE_DIR, "gsa_diagnostics.txt")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text.get("1.0", tk.END))
            status.config(text=f"Saved to {path}")
        except Exception as e:
            status.config(text=f"Could not save: {e}")

    btn_frame = tk.Frame(diag_win)
    btn_frame.pack(pady=8)
    tk.Button(btn_frame, text="Refresh", command=refresh, width=14).pack(side=tk.LEFT, padx=6)
    tk.Button(btn_frame, text="Copy to Clipboard", command=copy_report, width=18).pack(side=tk.LEFT, padx=6)
    tk.Button(btn_frame, text="Save to File", command=save_report, width=14).pack(side=tk.LEFT, padx=6)

    # Enumerating every process takes a moment; keep the tray responsive.
    threading.Thread(target=collect, daemon=True).start()

    diag_win.focus_force()


def open_diagnostics(icon, item):
    ROOT.after(0, show_diagnostics_ui)


def force_offline(icon, item):
    # Clear tracked Epic games too, or the next poll would republish them.
    with EPIC_LOCK:
        EPIC_GAMES.clear()
    set_ubisoft_game(None)
    if custom_tracker:
        custom_tracker.active_custom_game = None
    publish_global_state("idle", "Offline", "None")


def quit_app(icon, item):
    # Holding the lock makes a pending MQTT rebuild wait, then find no client,
    # instead of starting a new one while Gaming Status Agent is shutting down.
    with RESTART_LOCK:
        stop_services()
    icon.stop()
    ROOT.after(0, ROOT.quit)


RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "Gaming Status Agent"


def startup_command():
    """The command line Windows runs at login to start this app."""
    if getattr(sys, 'frozen', False):
        return f'"{sys.executable}"'
    # Running from source: prefer pythonw so no console window opens at login.
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    interpreter = pythonw if os.path.exists(pythonw) else sys.executable
    return f'"{interpreter}" "{os.path.abspath(__file__)}"'


def startup_enabled(item=None):
    """True if the per-user Run key starts this app at login. The registry is
    the only record of this, so an entry removed in Task Manager shows as off."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH) as key:
            winreg.QueryValueEx(key, RUN_VALUE_NAME)
        return True
    except OSError:
        return False


def set_startup(enabled):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0,
                            winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ,
                                  startup_command())
                debug_log("Start at login enabled.")
            elif startup_enabled():
                winreg.DeleteValue(key, RUN_VALUE_NAME)
                debug_log("Start at login disabled.")
    except OSError as e:
        debug_log(f"Could not change start at login: {e}")


def repair_startup_entry():
    """Point an existing Start at login entry at this copy of the app.

    The entry stores the exe's full path. Renaming, moving or replacing the exe
    after turning it on left Windows starting a file that no longer exists, at
    every login and without a word, while the tray still showed it as on. Run
    once at launch, so opening the app by hand after a move fixes it. An entry
    that is off is left off.
    """
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH) as key:
            current, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
    except OSError:
        return
    expected = startup_command()
    if str(current).strip().lower() != expected.lower():
        debug_log(f"Start at login pointed at {current}; updating it to {expected}.")
        set_startup(True)


def toggle_startup(icon, item):
    set_startup(not startup_enabled())


# --- FIRST-RUN SETUP ---
# Found on this PC but never switched on automatically: each has an official
# Home Assistant integration, so turning them on unasked would publish a
# second, competing sensor for the same play session.
NEVER_AUTO_ENABLE = {"Steam", "Xbox"}


def _reg_key_exists(hive, path):
    try:
        with winreg.OpenKey(hive, path):
            return True
    except OSError:
        return False


def _any_path_exists(*parts_list):
    return any(parts and all(parts) and os.path.exists(os.path.join(*parts))
               for parts in parts_list)


def _store_package_names():
    """Lower-cased names of installed Store packages, without opening each key."""
    names = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPMODEL_REG_PATH) as parent:
            for i in range(winreg.QueryInfoKey(parent)[0]):
                try:
                    names.append(winreg.EnumKey(parent, i).lower())
                except OSError:
                    continue
    except OSError:
        pass
    return names


def _uninstall_display_names():
    names = []
    for hive, reg_path in UNINSTALL_REG_PATHS:
        for _, sub in _enum_subkeys(hive, reg_path):
            name = _reg_value(sub, "DisplayName").lower()
            if name:
                names.append(name)
    return names


def detect_installed_platforms():
    """Platform labels whose launcher or games are installed on this PC.

    Cheap existence checks only: no process scans and no game databases. Each
    check is isolated, so one surprise cannot stop first run.
    """
    env = os.environ.get
    appdata, local, progdata = env("APPDATA", ""), LOCAL_APPDATA, PROGRAM_DATA
    progfiles, progfiles86 = env("ProgramFiles", ""), env("ProgramFiles(x86)", "")
    home = env("USERPROFILE", "")

    uninstall_cache = []

    def uninstall_names():
        if not uninstall_cache:
            uninstall_cache.append(_uninstall_display_names())
        return uninstall_cache[0]

    packages_cache = []

    def packages():
        if not packages_cache:
            packages_cache.append(_store_package_names())
        return packages_cache[0]

    hoyo_titles = {title.lower() for title, owner in KNOWN_GAME_EXES.values()
                   if owner == "HoYoverse"}

    checks = {
        "Epic": lambda: os.path.isdir(EPIC_MANIFEST_DIR) or os.path.isdir(EPIC_NEW_DIR),
        "Ubisoft": lambda: _reg_key_exists(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Ubisoft\Launcher"),
        "GOG": lambda: any(_reg_key_exists(h, p) for h, p in GOG_REG_PATHS)
            or _reg_key_exists(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\WOW6432Node\GOG.com\GalaxyClient"),
        "Battle.net": lambda: _any_path_exists((progfiles86, "Battle.net"))
            or any(n in BATTLENET_CLIENT_NAMES for n in uninstall_names()),
        "EA": lambda: _any_path_exists((progfiles, "Electronic Arts", "EA Desktop"))
            or _reg_key_exists(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\Electronic Arts\EA Desktop"),
        "Amazon Games": lambda: _any_path_exists((local, "Amazon Games", "App")),
        "Playnite": lambda: _any_path_exists((appdata, "Playnite"), (local, "Playnite")),
        "Riot Games": lambda: _any_path_exists(
            (progdata, "Riot Games", "RiotClientInstalls.json")),
        "HoYoverse": lambda: _reg_key_exists(
            winreg.HKEY_CURRENT_USER, r"Software\Cognosphere\HYP")
            or any("hoyoplay" in n or n in hoyo_titles for n in uninstall_names()),
        "Minecraft": lambda: _any_path_exists(
            (appdata, ".minecraft"), (progfiles86, "Minecraft Launcher"),
            (home, "curseforge", "minecraft"))
            or any(p.startswith(("microsoft.4297127d64ec6_", "microsoft.minecraftuwp_"))
                   for p in packages()),
        "Roblox": lambda: _any_path_exists(
            (local, "Roblox", "Versions"), (local, "Bloxstrap"), (local, "Fishstrap")),
        "Rockstar Games": lambda: _any_path_exists(
            (progfiles, "Rockstar Games", "Launcher"))
            or _reg_key_exists(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\WOW6432Node\Rockstar Games\Launcher"),
        "Steam": lambda: _reg_key_exists(winreg.HKEY_CURRENT_USER, STEAM_REG_PATH),
        "Xbox": lambda: any(p.startswith("microsoft.gamingapp_") for p in packages()),
    }

    found = set()
    for label, check in checks.items():
        try:
            if check():
                found.add(label)
        except Exception as e:
            debug_log(f"Setup: could not check for {label}: {e}")
    debug_log(f"Setup: found {', '.join(sorted(found)) or 'no launchers'}.")
    return found


def run_setup_wizard():
    """First-run setup: Connection Settings, then Platforms, then Gamertags.

    Blocks until closed; called before start_services() and before the Tk main
    loop starts, which wait_window() allows. Finish and Cancel both write the
    config, so it runs once. Cancel keeps whatever pages were already applied,
    including the auto-detected platforms.
    """
    found = detect_installed_platforms()
    for label in PLATFORM_ORDER:
        CONFIG[PLATFORM_ENABLE_KEYS[label]] = label in found and label not in NEVER_AUTO_ENABLE

    win = tk.Toplevel(ROOT)
    win.title("Gaming Status Agent Setup")
    win.resizable(False, False)
    win.attributes('-topmost', True)

    body = tk.Frame(win)
    body.pack(fill=tk.BOTH, expand=True)
    pages = [tk.Frame(body) for _ in range(3)]

    def heading(page, text, detail=""):
        tk.Label(page, text=text, font=("", 10, "bold")).grid(
            row=0, column=0, columnspan=2, padx=15, pady=(14, 2), sticky="w")
        if detail:
            tk.Label(page, text=detail, justify="left", wraplength=440).grid(
                row=1, column=0, columnspan=2, padx=15, pady=(0, 8), sticky="w")
        return 2

    # Page 1: the connection
    row = heading(pages[0], "Step 1 of 3: Connect to Home Assistant",
                  "Enter your MQTT broker, or, to report from anywhere, pair with "
                  "a Gaming Status Server using an invite. The device name becomes "
                  "your Home Assistant sensor.")
    connection_form = ConnectionForm(pages[0], row)

    # Page 2: Platforms
    row = heading(pages[1], "Step 2 of 3: Platforms",
                  "Launchers found on this PC are switched on. Steam and Xbox "
                  "stay off because Home Assistant has its own integrations for "
                  "them; switch them on if you want this sensor to cover them.")
    notes = {label: "found, off by default"
             for label in found & NEVER_AUTO_ENABLE}
    notes.update({label: "found" for label in found - NEVER_AUTO_ENABLE})
    platform_vars, _ = _add_platform_checks(pages[1], row, notes)

    # Page 3: Gamertags, rebuilt from page 2's selection each time it is shown.
    gamertag_vars = {}
    login_var = tk.BooleanVar(value=True)

    def build_gamertags_page():
        page = pages[2]
        for child in page.winfo_children():
            child.destroy()
        row = heading(page, "Step 3 of 3: Gamertags (optional)",
                      "Shown as the sensor's Profile Name. Leave any blank to use "
                      "the device name.")
        enabled = {label for label, var in platform_vars.items() if var.get()}
        fields = gamertag_fields(enabled)
        if not fields:
            tk.Label(page, text="None of the selected platforms uses a gamertag.").grid(
                row=row, column=0, columnspan=2, padx=15, pady=8, sticky="w")
            row += 1
        for key, label_text in fields:
            var = gamertag_vars.setdefault(key, tk.StringVar(value=str(CONFIG.get(key, ""))))
            tk.Label(page, text=label_text).grid(row=row, column=0, padx=15, pady=6, sticky="e")
            tk.Entry(page, textvariable=var, width=32).grid(
                row=row, column=1, padx=10, pady=6, sticky="w")
            row += 1
        tk.Checkbutton(page, text="Start Gaming Status Agent at login",
                       variable=login_var).grid(
            row=row, column=0, columnspan=2, padx=15, pady=(14, 4), sticky="w")
        row += 1
        sensor = sanitize_topic_part(connection_form.vars["HA_DEVICE_NAME"].get())
        tk.Label(page, justify="left", wraplength=440,
                 text=f"Your sensor will be sensor.gsa_{sensor}. Gaming Status "
                      f"Agent runs in the system tray; right-click its icon to "
                      f"change any of this later.").grid(
            row=row, column=0, columnspan=2, padx=15, pady=4, sticky="w")

    state = {"page": 0}
    buttons = tk.Frame(win)
    buttons.pack(fill=tk.X, side=tk.BOTTOM, pady=10)

    def fit_to_pages():
        """Size the window to its tallest page, so Next and Back don't make it
        jump around and no page is ever cut off. It only ever grows: the
        Gamertags page is rebuilt from the Platforms selection."""
        win.update_idletasks()
        width = max([480] + [p.winfo_reqwidth() for p in pages])
        height = max(p.winfo_reqheight() for p in pages) + buttons.winfo_reqheight() + 20
        width = max(width, win.winfo_width())
        height = max(height, win.winfo_height())
        win.geometry(f"{width}x{height}")

    def show(index):
        for page in pages:
            page.pack_forget()
        if index == 2:
            build_gamertags_page()
        pages[index].pack(fill=tk.BOTH, expand=True)
        fit_to_pages()
        state["page"] = index
        back_btn.config(state=tk.DISABLED if index == 0 else tk.NORMAL)
        next_btn.config(text="Finish" if index == 2 else "Next >")

    def save_and_close():
        if not save_config():
            messagebox.showerror("Error", "Could not save settings. See "
                                 "gsa_debug.log for details.", parent=win)
            return False
        win.destroy()
        return True

    def go_next():
        if state["page"] == 0:
            if not connection_form.apply(parent=win):
                return
        elif state["page"] == 1:
            _apply_platform_values(platform_vars)
        else:
            _apply_platform_values(platform_vars)
            enabled = {label for label, var in platform_vars.items() if var.get()}
            for key, _ in gamertag_fields(enabled):
                CONFIG[key] = gamertag_vars[key].get().strip()
            if save_and_close():
                set_startup(login_var.get())
                debug_log("Setup finished.")
            return
        show(state["page"] + 1)

    def cancel():
        # Keep what was already applied rather than discarding it; everything
        # stays editable from the tray menu.
        debug_log("Setup cancelled; saving defaults and detected platforms.")
        if not save_and_close():
            win.destroy()

    tk.Button(buttons, text="Cancel", width=10, command=cancel).pack(side=tk.RIGHT, padx=(6, 15))
    next_btn = tk.Button(buttons, text="Next >", width=10, command=go_next)
    next_btn.pack(side=tk.RIGHT, padx=6)
    back_btn = tk.Button(buttons, text="< Back", width=10,
                         command=lambda: show(state["page"] - 1))
    back_btn.pack(side=tk.RIGHT, padx=6)
    win.protocol("WM_DELETE_WINDOW", cancel)

    show(0)
    _close_button_only(win)
    win.focus_force()
    win.after_idle(win.attributes, '-topmost', False)
    ROOT.wait_window(win)


def create_updates_menu():
    """The Updates submenu. Only one of Install Update / Download Update shows,
    and only while a newer version is known."""
    return pystray.Menu(
        pystray.MenuItem(update_status_text, _menu_noop, enabled=False),
        pystray.MenuItem(install_menu_text, install_update_from_tray,
                         visible=install_menu_visible),
        pystray.MenuItem(update_menu_text, open_release_page,
                         visible=release_menu_visible),
        pystray.MenuItem("Check Now", check_updates_now),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Check for Updates Daily", toggle_update_check,
                         checked=update_check_checked),
        pystray.MenuItem("Automatically Install Updates", toggle_auto_install,
                         checked=auto_install_checked,
                         enabled=lambda item: update_check_enabled(),
                         visible=lambda item: self_update_supported())
    )


def create_tray_menu():
    # visible= takes a callable, re-evaluated each time the menu is opened, so
    # toggling a platform updates the menu without rebuilding the tray icon.
    return pystray.Menu(
        pystray.MenuItem("Connection Settings", open_settings),
        pystray.MenuItem("Platforms", open_platforms),
        pystray.MenuItem("Gamertags", open_gamertags,
                         visible=lambda item: bool(gamertag_fields())),
        pystray.MenuItem("Custom Games", open_custom_games,
                         visible=lambda item: platform_enabled("Custom")),
        pystray.MenuItem("Start Gaming Status Agent at Login", toggle_startup,
                         checked=startup_enabled),
        pystray.MenuItem("Updates", create_updates_menu()),
        pystray.MenuItem("Run Diagnostics", open_diagnostics),
        pystray.MenuItem("Allow Remote Diagnostics", toggle_diagnostics, checked=diagnostics_checked),
        pystray.MenuItem("Force Offline", force_offline),
        pystray.MenuItem("Quit", quit_app)
    )


def create_image():
    icon_path = resource_path("gsa_icon.ico")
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


def apply_window_icon():
    """Replace Tk's default feather on every Gaming Status Agent window.

    Nothing set an icon on the Tk side, so Settings, Custom Games and
    Diagnostics all showed the Tcl/Tk logo. iconbitmap(default=...) applies to
    every current and future toplevel on Windows, so one call covers them all.

    Falls back to the same image the tray draws when no .ico is present, because
    a missing file should not put the feather back.
    """
    global _WINDOW_ICON
    icon_path = resource_path("gsa_icon.ico")
    if os.path.exists(icon_path):
        try:
            ROOT.iconbitmap(default=icon_path)
            return
        except Exception as e:
            debug_log(f"Could not apply window icon from {icon_path}: {e}")

    try:
        from PIL import ImageTk
        # Tk does not keep its own reference, so this must outlive the call.
        _WINDOW_ICON = ImageTk.PhotoImage(create_image())
        ROOT.iconphoto(True, _WINDOW_ICON)
    except Exception as e:
        debug_log(f"Could not apply fallback window icon: {e}")


def main():
    global tray_icon, update_checker
    _init_logging()
    debug_log(f"=== GAMING STATUS AGENT {GSA_VERSION} LAUNCHED ===")
    finish_pending_update()
    apply_window_icon()
    add_registered_browsers()
    check_initial_config()
    repair_startup_entry()
    # Built before the services so the saved result is already there when MQTT
    # connects and publishes the update entity.
    update_checker = UpdateChecker()
    start_services()
    icon = pystray.Icon("Gaming Status Agent", create_image(), "Gaming Status Agent", create_tray_menu())
    tray_icon = icon

    threading.Thread(target=icon.run, daemon=True).start()
    update_checker.start()
    ROOT.mainloop()


if __name__ == "__main__":
    main()