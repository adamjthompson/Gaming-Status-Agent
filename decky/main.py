"""Gaming Status Agent for Steam Deck, a Decky Loader plugin.

Runs the Linux agent's detection (linux/gsa_linux.py, which package.sh copies
into the plugin's py_modules/) inside Decky's backend, with the Quick Access
Menu panel in place of the tray. It reports to Home Assistant over MQTT, or
through a Gaming Status Server (gsa_server.py, copied the same way), one at a
time. The frontend adds one source the agent can't see on its own: the
non-Steam shortcut Steam says is running.
"""
import asyncio
import os
import threading

# decky is provided by Decky Loader at runtime; gsa_linux is in py_modules/.
import decky
import gsa_linux as gsa
import gsa_server

# Launcher label for non-Steam shortcuts. Gaming Status shows any label it
# doesn't have an icon for with the generic Agent icon, and doesn't treat this
# one as Steam, so a shortcut never defers to the native Steam sensor.
SHORTCUT_LABEL = "Non-Steam"
# Plugin-only switch, kept in the same config file. load_config() keeps keys
# it doesn't know, and the desktop agent ignores this one.
SHORTCUT_ENABLE_KEY = "ENABLE_NONSTEAM"
# The plugin is released with the agents. Each release attaches versions.json,
# which has the plugin's own version under this key (.github/workflows/release.yml).
UPDATE_PLATFORM_KEY = "decky"
# Up to 0.4.0 the plugin had its own repo, and gsa_update.json holds the last
# release found there. Its tag doesn't exist in this repo, so it isn't reused.
UPDATE_STATE_NAME = "decky_update.json"
OLD_UPDATE_STATE_NAME = "gsa_update.json"
# Set once the update check has been switched on after updating from 0.3.3 or
# earlier, which kept it off for good. After that it's the user's choice.
UPDATE_CHECK_SET_KEY = "DECKY_UPDATE_CHECK_SET"
# Device name on a fresh install. The agent's own default comes from the
# account name, which is always "deck" here, so it would fall back to "Gamer".
DEFAULT_DEVICE_NAME = "Steam Deck"

# Settings the panel may change. Anything else in a patch is ignored.
EDITABLE_KEYS = {
    "HA_DEVICE_NAME": str, "MQTT_BROKER": str, "MQTT_PORT": int, "MQTT_USER": str,
    "MQTT_PASS": str, "MQTT_TLS": bool, "MQTT_CA_CERT": str, "POLL_INTERVAL": int,
    "EPIC_PROFILE_NAME": str, "GOG_PROFILE_NAME": str, "STEAM_PROFILE_NAME": str,
    SHORTCUT_ENABLE_KEY: bool,
    "CONNECTION": str, "SERVER_HOME_URL": str,
    "CHECK_FOR_UPDATES": bool, "ALLOW_DIAGNOSTICS": bool,
    **{key: bool for key in gsa.PLATFORM_ENABLE_KEYS.values()},
}
# Shown to the panel, never changed by it: a pairing only comes from pair().
# The token itself never leaves the backend.
SERVER_INFO_KEYS = ("SERVER_URL", "SERVER_LABEL", "SERVER_PROFILE")


def _configure_paths():
    """Keep the agent's files in Decky's folders, not ~/.config."""
    settings = decky.DECKY_PLUGIN_SETTINGS_DIR
    gsa.CONFIG_DIR = settings
    gsa.CONFIG_FILE = os.path.join(settings, "gsa_config.json")
    gsa.UPDATE_STATE_FILE = os.path.join(settings, UPDATE_STATE_NAME)
    try:
        os.remove(os.path.join(settings, OLD_UPDATE_STATE_NAME))
    except OSError:
        pass
    gsa.DEBUG_LOG_FILE = os.path.join(decky.DECKY_PLUGIN_LOG_DIR, "gsa_debug.log")
    gsa.HEADLESS = True
    # How a Gaming Status Server lists this device.
    gsa.SERVER_AGENT = "decky"
    gsa.SERVER_AGENT_VERSION = decky.DECKY_PLUGIN_VERSION
    # The update check compares this plugin's version, not the agent's.
    # There's no Install: Decky Loader doesn't update plugins installed from a zip.
    gsa.UPDATE_PLATFORM_KEY = UPDATE_PLATFORM_KEY
    gsa.UPDATE_TITLE = "Gaming Status Agent for Steam Deck"
    gsa.UPDATE_CURRENT_VERSION = decky.DECKY_PLUGIN_VERSION
    gsa.UPDATE_NOTICE = ("Version {latest} is available. Download it from the Releases page "
                         "and install it as before.")
    gsa.LOGIN_REFUSED_NOTICE = ("Your MQTT broker refused the login. Try re-entering the "
                                "username and password under Connection.")
    # PCSX2 and RPCS3 put their control sockets in $XDG_RUNTIME_DIR, which
    # Decky's backend may be started without.
    if not os.environ.get("XDG_RUNTIME_DIR"):
        runtime = f"/run/user/{os.getuid()}"
        if os.path.isdir(runtime):
            os.environ["XDG_RUNTIME_DIR"] = runtime


def _prepare_config():
    """Write plugin defaults on first run, and switch the update check on
    once for those updating from 0.3.3 or earlier, which kept it off: it
    compared the agent's version, not the plugin's, until 0.3.4."""
    config = gsa.load_config()
    changed = False
    if not os.path.exists(gsa.CONFIG_FILE):
        config["HA_DEVICE_NAME"] = DEFAULT_DEVICE_NAME
        config[SHORTCUT_ENABLE_KEY] = True
        changed = True
    if not config.get(UPDATE_CHECK_SET_KEY):
        config["CHECK_FOR_UPDATES"] = True
        config[UPDATE_CHECK_SET_KEY] = True
        changed = True
    if changed:
        gsa.save_config(config)


def _coerce(kind, value):
    if kind is bool:
        return bool(value)
    if kind is int:
        return int(value)
    return "" if value is None else str(value).strip()


def _server_info(config):
    info = {key: config.get(key, "") for key in SERVER_INFO_KEYS}
    info["SERVER_PAIRED"] = bool(config.get("SERVER_URL") and config.get("SERVER_TOKEN"))
    return info


def _check_connection(config):
    """Why these settings can't be saved, or "" if they can."""
    if config.get("CONNECTION") not in ("mqtt", "server"):
        return "Unknown connection type"
    try:
        config["SERVER_HOME_URL"] = gsa_server.normalize_server_url(
            config.get("SERVER_HOME_URL", ""), default_scheme="http")
    except gsa_server.PairingError as e:
        return f"Address at home: {e}"
    if config["CONNECTION"] != "server":
        return ""
    if not (config.get("SERVER_URL") and config.get("SERVER_TOKEN")):
        return "Pair with an invite first, or connect to your MQTT broker instead."
    profile = gsa.sanitize_topic_part(config.get("HA_DEVICE_NAME", ""))
    if config.get("SERVER_PROFILE") and profile != config["SERVER_PROFILE"]:
        # The server only accepts the topics this device was paired with.
        return (f"This device was paired as \"{config['SERVER_PROFILE']}\", so its device name "
                f"can't change while it uses the server. Change it back, or forget the pairing "
                f"and pair again with a new invite.")
    return ""


def _broker_changed(old, new):
    """True when the broker's address differs (case-blind). A port change on
    the same machine, such as moving to 8883 for TLS, doesn't count."""
    def where(config):
        return str(config.get("MQTT_BROKER") or "").strip().lower()
    return where(old) != where(new)


class Plugin:
    def __init__(self):
        self._shortcut_lock = threading.Lock()
        self._shortcut = None
        self._loop = None

    # --- source for gsa.resolve_sources() ---
    def _shortcut_title(self):
        if not gsa.CONFIG.get(SHORTCUT_ENABLE_KEY, True):
            return None
        with self._shortcut_lock:
            return self._shortcut[1] if self._shortcut else None

    # --- lifecycle ---
    async def _main(self):
        _configure_paths()
        gsa._init_logging()
        gsa.debug_log(f"=== GAMING STATUS AGENT (STEAM DECK) {decky.DECKY_PLUGIN_VERSION}, "
                      f"agent {gsa.GSA_VERSION} ===")
        _prepare_config()
        if not any(label == SHORTCUT_LABEL for label, _ in gsa.EXTERNAL_SOURCES):
            gsa.EXTERNAL_SOURCES.append((SHORTCUT_LABEL, self._shortcut_title))
        self._loop = asyncio.get_running_loop()
        # No tray: notifications become toasts, and remote diagnostics get the
        # same report as the panel's Run Diagnostics.
        gsa.NOTIFIER = self._notify
        gsa.DIAGNOSTIC_REPORT = self._diagnostic_report
        # Built before the services, as the agent does, so the saved result
        # is there when the update entity is published.
        gsa.update_checker = gsa.UpdateChecker()
        await self._loop.run_in_executor(None, gsa.start_services)
        gsa.update_checker.start()
        decky.logger.info("Gaming Status started")

    def _notify(self, message, title):
        """Show a notification on the Steam Deck (a toast, from the
        frontend). Called from the agent's threads."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return False
        asyncio.run_coroutine_threadsafe(decky.emit("notification", title, message), loop)
        return True

    def _diagnostic_report(self):
        report = gsa.build_diagnostic_report()
        with self._shortcut_lock:
            shortcut = self._shortcut
        line = (f"Non-Steam shortcut running: {shortcut[1]} (AppId {shortcut[0]})"
                if shortcut else "Non-Steam shortcut running: none")
        return f"{report}\n{line}"

    async def _unload(self):
        if gsa.update_checker:
            gsa.update_checker.stop()
            gsa.update_checker = None
        # Publishes Offline before disconnecting.
        await asyncio.get_running_loop().run_in_executor(None, gsa.stop_services)
        decky.logger.info("Gaming Status stopped")

    async def _uninstall(self):
        pass

    # --- called from the frontend ---
    async def get_config(self):
        config = {key: gsa.CONFIG.get(key, gsa.DEFAULT_CONFIG.get(key))
                  for key in EDITABLE_KEYS if key != "MQTT_PASS"}
        config[SHORTCUT_ENABLE_KEY] = bool(gsa.CONFIG.get(SHORTCUT_ENABLE_KEY, True))
        config.update(_server_info(gsa.CONFIG))
        config["SERVER_SUPPORT_ERROR"] = gsa_server.WEBSOCKETS_ERROR
        config["MQTT_PASS_SET"] = bool(gsa.CONFIG.get("MQTT_PASS")
                                       or gsa.CONFIG.get(gsa.KEYRING_PENDING))
        config["PLATFORMS"] = [
            {"name": name, "key": gsa.PLATFORM_ENABLE_KEYS[name],
             "note": gsa.PLATFORM_NOTES.get(name, "")}
            for name in gsa.PLATFORM_ORDER
        ]
        return config

    async def save_config(self, patch):
        """Apply the panel's changes and restart detection and MQTT.

        A blank password keeps the saved one; the panel never receives it.
        Except when the broker's address changes: the saved password
        belongs to the old broker and is not sent to a new one unasked, so it
        is removed and has to be entered again.
        """
        if not isinstance(patch, dict):
            return {"ok": False, "error": "Invalid settings"}
        updated = dict(gsa.CONFIG)
        try:
            for key, value in patch.items():
                kind = EDITABLE_KEYS.get(key)
                if kind is None:
                    continue
                if key == "MQTT_PASS" and not value:
                    continue
                updated[key] = _coerce(kind, value)
        except (TypeError, ValueError) as e:
            return {"ok": False, "error": f"Invalid value: {e}"}
        problem = _check_connection(updated)
        if problem:
            return {"ok": False, "error": problem}
        password_cleared = False
        if not patch.get("MQTT_PASS") and _broker_changed(gsa.CONFIG, updated):
            password_cleared = bool(updated.get("MQTT_PASS") or updated.get(gsa.KEYRING_PENDING))
            updated["MQTT_PASS"] = ""
            updated.pop(gsa.KEYRING_PENDING, None)
        if not gsa.save_config(updated):
            return {"ok": False, "error": "Could not write the config file; see the log."}
        gsa.restart_services()
        if gsa.update_checker:
            # Checks now if the check was just switched on and one is due.
            gsa.update_checker.wake()
        return {"ok": True, "password_cleared": password_cleared}

    async def clear_password(self):
        updated = dict(gsa.CONFIG, MQTT_PASS="")
        updated.pop(gsa.KEYRING_PENDING, None)
        if not gsa.save_config(updated):
            return {"ok": False, "error": "Could not write the config file; see the log."}
        gsa.restart_services()
        return {"ok": True}

    async def pair(self, link, code, device_name):
        """Pair with a Gaming Status Server invite and connect through it.

        device_name is the panel's, which may not be saved yet: the server
        lists the device under it, and the sensor's name comes from it.
        Returns the new pairing for the panel, or the reason it failed.
        """
        name = gsa._clean_name(device_name) or gsa.CONFIG.get("HA_DEVICE_NAME", "")
        if not name:
            return {"ok": False, "error": "Enter a device name first. It becomes your sensor's name."}
        previous = gsa.CONFIG.get("HA_DEVICE_NAME")
        gsa.CONFIG["HA_DEVICE_NAME"] = name
        loop = asyncio.get_running_loop()
        try:
            paired = await loop.run_in_executor(None, gsa.pair_with_server, link or "", code or "")
        except gsa_server.PairingError as e:
            gsa.CONFIG["HA_DEVICE_NAME"] = previous
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - shown to the user, not raised
            gsa.CONFIG["HA_DEVICE_NAME"] = previous
            return {"ok": False, "error": f"Pairing failed: {e}"}
        gsa.restart_services()
        return {"ok": True, "approved": paired["approved"], "HA_DEVICE_NAME": name,
                "CONNECTION": "server", **_server_info(gsa.CONFIG)}

    async def forget_pairing(self):
        """Remove the pairing and go back to the MQTT broker."""
        if not gsa.forget_server_pairing():
            return {"ok": False, "error": "Could not write the config file; see the log."}
        gsa.restart_services()
        return {"ok": True, "CONNECTION": "mqtt", **_server_info(gsa.CONFIG)}

    async def get_state(self):
        with gsa.STATE_LOCK:
            state = dict(gsa.GLOBAL_STATE)
        client = gsa.client
        state["mqtt_connected"] = bool(client and client.is_connected())
        reason = gsa.REFUSAL["reason"]
        state["mqtt_error"] = gsa.MQTT_SETUP_ERROR or (f"Not connected ({reason})" if reason else "")
        state["broker"] = gsa.CONFIG.get("MQTT_BROKER", "")
        state["connection"] = "server" if gsa.using_server() else "mqtt"
        state["connection_status"] = gsa.connection_status()
        state["sensor"] = f"sensor.gsa_{gsa.PROFILE_SANITIZED}"
        with gsa.UPDATE_LOCK:
            state["update_available"] = bool(gsa.UPDATE_INFO["available"])
            state["update_latest"] = gsa.UPDATE_INFO["latest"]
        return state

    async def force_offline(self):
        gsa.force_offline(None, None)
        return True

    async def run_diagnostics(self):
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(None, self._diagnostic_report)
        except Exception as e:  # noqa: BLE001 - shown to the user, not raised
            return f"Diagnostics failed: {e}"

    async def set_running_shortcut(self, appid, name):
        """Called by the frontend when a non-Steam shortcut starts or stops."""
        title = str(name).strip()[:gsa.MAX_TITLE_LEN] if name else ""
        with self._shortcut_lock:
            previous = self._shortcut
            self._shortcut = (int(appid or 0), title) if title else None
        if previous != self._shortcut:
            gsa.debug_log(f"Non-Steam shortcut: {title} ({appid})" if title
                          else "Non-Steam shortcut: none running")
        return True
