# Install on Linux

`linux/gsa_linux.py` is a separate agent for Linux. It publishes the same sensor in the same format, so Home Assistant and the Gaming Status integration treat it exactly like the Windows agent.

## What it detects

| Platform | How |
|---|---|
| **Steam**, native and Proton *(off by default, as on Windows)* | Steam starts every game through its `reaper` wrapper with `AppId=<id>`, Proton games included. The title comes from the `appmanifest_*.acf` files in every Steam library. Native, Flatpak, and Snap installs of Steam are all found. |
| **Epic** | The [Epic Games Launcher](https://store.epicgames.com/download) for Linux lists each game's folder; a running process inside that folder is that game. AppImage, package, and Flatpak installs are all found, and games installed while the agent is running are picked up automatically. Epic games installed with Heroic work too. |
| **Epic, GOG, and Amazon Games** via [Heroic](https://heroicgameslauncher.com) | Heroic's installed-games lists give each game's folder; a running process inside that folder is that game, reported under its store (Epic, GOG, or Amazon Games) with that store's gamertag. Native and Flatpak installs of Heroic are both found, and games installed or moved while the agent is running are picked up automatically. |
| **Lutris** | Reads the game name Lutris gives the game's process. A Steam game started from Lutris still reports as Steam. |
| **PCSX2** | Asks the running emulator for the game's title over PINE, PCSX2's control socket. Native, AppImage, and Flatpak builds all work. *Off by default.* See [Emulators](../using/emulators.md) for setup. |
| **RPCS3** *(experimental)* | The same as PCSX2, over RPCS3's IPC server (`rpcs3.sock`). *Off by default.* See [Emulators](../using/emulators.md) for setup. |
| **RetroArch** | Asks RetroArch for the loaded game over its network commands (UDP port 55355), and tidies the file name into a title. Native, AppImage, Flatpak, and Steam builds all work, EmuDeck's included. Checked before Steam, so the Steam build reports the game. *Off by default.* See [Emulators](../using/emulators.md) for setup. |
| **Azahar, Cemu, Dolphin, DuckStation, Flycast, melonDS, mGBA, PPSSPP, shadPS4, xemu, and Xenia** | Reads the game file each emulator was started with, and tidies its name into a title. A game opened from the emulator's own menus isn't seen. *Off by default.* See [Other emulators](../using/emulators.md#other-emulators). |
| **Custom** | Rules by process name (use `game.exe` for a Wine or Proton game) or by window title. Window-title rules need an X11 session and `wmctrl`. Wayland doesn't allow listing other apps' windows, so use process-name rules there. Window titles are checked every 10 seconds, so a title rule can take a few seconds longer to notice a game than a process-name rule. |

## Install

```
sudo apt install python3-tk gir1.2-ayatanaappindicator3-0.1   # Debian/Ubuntu; tray icon support
pip install -r linux/requirements-linux.txt
python3 linux/gsa_linux.py
```

Use a clone of this repository, or the `gaming-status-agent-linux` zip from the [Releases page](https://github.com/adamjthompson/Gaming-Status-Agent/releases/latest). Keep the `linux` and `assets` folders side by side.

On first run the agent writes a default config, turns on **Start Gaming Status Agent at Login**, and opens the **Connection Settings** and **Platforms** windows. Everything is editable later from the tray menu, which has the same items as the Windows agent.

Files live in `~/.config/gaming-status-agent/` (`gsa_config.json`, `gsa_debug.log`, and `gsa_update.json`). If the `keyring` package and a desktop keyring are available, the MQTT password is stored there rather than in the config file. Otherwise it is kept in the config file, which only your user can read.

At login the agent can start before KWallet or GNOME Keyring is ready. When that happens it keeps running and detecting games, checks the keyring again every 10 seconds, and connects to MQTT once it can read the password. Home Assistant shows the current game as soon as it connects.

## Connecting through a Gaming Status Server

The Linux agent can report through a Gaming Status Server too (see [Connecting from anywhere](../using/connecting-from-anywhere.md)). It needs the `websockets` package, version 14 or later, which `requirements-linux.txt` installs. If you're updating from an older version, install it once:

```
python3 -m pip install --user "websockets>=14"
```

Without it, MQTT keeps working, and **Connection Settings** and **Run Diagnostics** say what's missing.

With the tray, pair in **Connection Settings**. Without one, pair from the command line with the invite link, then restart the agent:

```
python3 linux/gsa_linux.py --pair https://gaming.example.com/pair/ABCD-1234
systemctl --user restart gaming-status-agent
```

Or give the server's address and the code separately: `--pair https://gaming.example.com --code ABCD-1234`. Pairing uses the device name in the config file, and switches `CONNECTION` to `server`. To go back to MQTT, set `CONNECTION` to `mqtt`. To use an address at home as well, set `SERVER_HOME_URL`.

The device key is kept in the config file, which only your user can read, not in the keyring. That way a keyring that isn't ready at login can't hold up the connection. The server's owner can revoke the key at any time.

## Running without a tray icon

On a desktop without a system tray, or to run as a service:

```
python3 linux/gsa_linux.py --headless
```

To start it at login with systemd, put the repository (or the release zip's folder) at `~/gaming-status-agent/`, then:

```
cp linux/gaming-status-agent.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gaming-status-agent
```

In headless mode, edit `~/.config/gaming-status-agent/gsa_config.json` by hand and restart the service to apply the changes. With no tray to notify in, a newer version shows up in the log and as the Home Assistant [update entity](../using/updates.md). `CHECK_FOR_UPDATES` turns that off.

## Diagnostics

`python3 linux/gsa_linux.py --diagnose` prints what the agent finds (Steam libraries, Heroic installs, emulator PINE sockets, RetroArch's answer, and running launchers) and what it would publish right now. The tray's **Run Diagnostics** shows the same report. Gaming Status Server can ask for it too ([Remote diagnostics](../troubleshooting.md#remote-diagnostics)).
