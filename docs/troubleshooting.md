# Troubleshooting and Diagnostics

**Start with Run Diagnostics.** It lists every visible window, the process chain behind it, and whether Gaming Status Agent detected it *and why not* if it didn't, then shows which source won and what would be published. Copy to Clipboard puts the whole report on your clipboard for a bug report. It contains no passwords. Titles of windows that are known not to be games (browsers, email, chat, launchers) are hidden, and paths inside your user folder start with `%USERPROFILE%` (`~` on Linux) instead of your user name.

![The Diagnostics window, showing the settings, updates, and the game being reported](images/diagnostics.png)

`gsa_debug.log` sits next to the app and rotates at 1 MB.

| Symptom | Likely cause |
|---|---|
| No sensor in Home Assistant | Broker address or credentials. Diagnostics shows whether the agent is connected, and why not if it isn't |
| "Your MQTT broker refused the login" | The username or password is wrong, or the saved password couldn't be read. Enter both again in **Connection Settings** (on a Steam Deck, under **Connection**). If the login worked before, the notification shows only after 5 minutes of refusals, since a broker can refuse logins while Home Assistant restarts |
| "Waiting for the Server's owner to approve this device" | The server's owner hasn't approved this device yet. The agent tries again every 60 seconds and starts reporting once they do |
| "This device was revoked on the server" | The server's owner revoked it. Ask for a new invite and choose **Pair with Invite...** again |
| Sensor stuck on an old game | Use Force Offline. If it recurs, send the diagnostics report |
| A Steam or Xbox game isn't detected | Both start switched off. Turn them on under **Platforms**, or use HA's own Steam/Xbox integration |
| An Xbox game reports an odd name | Its Store display name couldn't be resolved, so the package id was used. Add a Custom Games rule to override it |
| Wrong name for an emulated game | If the emulator is on the [Emulators](using/emulators.md) page, switch it on under **Platforms**. RetroArch, PCSX2, and RPCS3 also need a setting turned on in the emulator. Otherwise add a Custom Games rule matching the window title |
| An emulator is switched on but its game isn't detected | On Linux, and for melonDS and xemu on Windows, only the game the emulator was started with can be seen, not one opened from its menus. See [Other emulators](using/emulators.md#other-emulators) |
| RetroArch is running but its game isn't detected | Network Commands aren't on, RetroArch wasn't restarted after turning them on, or its port doesn't match `RETROARCH_CMD_PORT`. Diagnostics shows RetroArch's answer |
| A game isn't detected at all | Diagnostics will show its window and process chain. If its launcher shows as `UNRECOGNIZED`, open an issue with that line |
| Ubisoft games named `Unknown Ubisoft Game (1234)` | The catalog didn't have that id. Add a `UBISOFT_OVERRIDES` entry, and consider opening a PR against the catalog |

Newly installed games are picked up on restart (right away for the new Epic Games Launcher). **Save & Apply** in Settings refreshes without closing Gaming Status Agent.

## Remote Diagnostics

Gaming Status Server 0.8.0 or later can ask a running agent for its Run Diagnostics report: select **Diagnostics** next to the computer in the Server's web UI. It works over MQTT and through the Server alike. The agent logs each request, sends at most one report every 30 seconds, and shortens a report over 256 KiB.

The report is the text **Run Diagnostics** shows, with fewer window titles: your settings without the MQTT password or the Server pairing, the launchers and games found, the visible windows (with a title only when a launcher was found behind the window), and the launcher processes. It goes to your broker, or the Server you paired with, and isn't kept there. To stop it being sent, deselect **Allow Remote Diagnostics** in the tray menu. The Server is then told it's turned off.
