"""Games installed by the Epic Games Launcher Epic rebuilt in late 2026.

It replaces the original Windows launcher, removing that one's files, and is
also Epic's first launcher for Linux. Epic doesn't document its files, so
everything here is optional and anything unreadable is skipped.

A game is recognized by a process running from its install folder. The
launcher's log could name it too, but has a new file name every session, and
wording Epic can change at any time.

The Windows agent and the Linux agent (and with it the Steam Deck plugin) each
ship a copy of this file. Keep the two identical.
"""
import glob
import json
import os
import time

DATA_DIR_NAME = "com.epicgames.eglv2"
INSTALL_LIST = "installations.jsonl"
# Unreal Engine is installed like a game, but isn't one.
ENGINE_NAMESPACES = {"ue", "poodle", "ecc92c9d225843f5827847052fb9f5f3"}
# How often to look again for the name of a game that has none yet. The
# launcher can write it a moment after the install itself.
UNNAMED_RESCAN_SECONDS = 60


def read_installs(data_dir):
    """The current install records of every game. Raises OSError if the list
    can't be read.

    The file is a log: a header, then a full record per change. An install's
    last record is its current one, and "deleted" removes it. A first download
    has neither been complete nor has a version, and is left out so that its
    prerequisite installers don't count as playing; an update of a game that
    is already playable stays.
    """
    installs, playable = {}, set()
    with open(os.path.join(data_dir, INSTALL_LIST), "r", encoding="utf-8",
              errors="replace") as f:
        for line in f:
            try:
                record = json.loads(line)
            except ValueError:
                # The launcher may be halfway through writing the last line.
                continue
            install_id = record.get("installationId") if isinstance(record, dict) else None
            if not isinstance(install_id, str) or not install_id:
                continue
            if record.get("deleted"):
                installs.pop(install_id, None)
                playable.discard(install_id)
                continue
            installs[install_id] = record
            if record.get("complete") or record.get("version"):
                playable.add(install_id)
    return [record for install_id, record in installs.items()
            if install_id in playable
            and isinstance(record.get("dir"), str) and record["dir"]
            # Add-ons share their game's folder.
            and not record.get("parentInstallationId") and not record.get("isFab")
            and record.get("namespace") not in ENGINE_NAMESPACES]


def _read_json(*parts):
    try:
        with open(os.path.join(*parts), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _dict(value):
    return value if isinstance(value, dict) else {}


def cached_titles(data_dir):
    """Item ID -> title, from the launcher's library and catalog caches. The
    catalog drops an entry some time after showing it; the library has every
    game the signed-in account owns."""
    titles = {}
    cache = os.path.join(data_dir, "cache", "prod")
    for path in glob.glob(os.path.join(glob.escape(cache), "account", "*", "library-cache.json")):
        items = _read_json(path).get("items")
        for item in items if isinstance(items, list) else []:
            item = _dict(item)
            item_id = _dict(item.get("appId")).get("itemId")
            if item_id:
                titles[item_id] = item.get("title")
    for item_id, entry in _dict(_read_json(cache, "catalog-cache.json").get("items")).items():
        titles[item_id] = _dict(_dict(entry).get("item")).get("title") or titles.get(item_id)
    return titles


class EpicInstalls:
    """The games one or more of the new launcher's data folders list.

    uninstall_title, if given, takes a game's app name and returns the name
    its Windows uninstall entry has.
    """

    def __init__(self, data_dirs, log, uninstall_title=None):
        self.data_dirs = list(data_dirs)
        self.log = log
        self.uninstall_title = uninstall_title
        # [(install folder, title, namespace)]. Replaced, never changed.
        self.games = []
        self._scans = {}
        # Install ID -> title, for when a cache that had it no longer does.
        self._titles = {}

    def found(self):
        """The data folders that exist."""
        return [d for d in self.data_dirs if os.path.isdir(d)]

    def refresh(self):
        """Re-read the lists that changed, so a game installed (or a launcher
        switched to) while the agent is running is found. Returns whether
        games changed."""
        for data_dir in self.data_dirs:
            try:
                info = os.stat(os.path.join(data_dir, INSTALL_LIST))
            except OSError:
                # Also while the launcher swaps in a compacted copy, so what
                # is known is kept.
                continue
            stamp = (info.st_mtime_ns, info.st_size)
            last = self._scans.get(data_dir)
            now = time.monotonic()
            if last and stamp == last["stamp"] and not (
                    last["unnamed"] and now - last["at"] >= UNNAMED_RESCAN_SECONDS):
                continue
            try:
                games, unnamed = self._scan(data_dir)
            except OSError as e:
                self.log(f"Could not read Epic's install list: {e}")
                continue
            self._scans[data_dir] = {"stamp": stamp, "at": now, "unnamed": unnamed,
                                     "games": games}
        games = [game for data_dir in self.data_dirs
                 for game in self._scans.get(data_dir, {}).get("games", [])]
        if games == self.games:
            return False
        self.games = games
        self.log(f"Found {len(games)} games installed by the new Epic Games Launcher.")
        return True

    def _scan(self, data_dir):
        games, unnamed, cached = [], False, None
        for record in read_installs(data_dir):
            install_id = record["installationId"]
            # The list has no names. A game carried over from the old launcher
            # has its old manifest archived.
            title = _read_json(data_dir, "import-scan", "v1-items",
                               f"{install_id}.item").get("DisplayName")
            if not title and self.uninstall_title:
                title = self.uninstall_title(str(record.get("artifactId") or ""))
            if not title:
                title = self._titles.get(install_id)
            if not title:
                if cached is None:
                    cached = cached_titles(data_dir)
                title = cached.get(record.get("itemId"))
            title = title.strip() if isinstance(title, str) else ""
            if title:
                self._titles[install_id] = title
            else:
                unnamed = True
                title = record["dir"].replace("\\", "/").rstrip("/").rpartition("/")[2]
            games.append((record["dir"], title, str(record.get("namespace") or "").strip()))
        return games, unnamed
