# Building

Double-click **`windows\build.bat`**, or run it from a Command Prompt. It finds a Python interpreter, installs PyInstaller if needed, builds, and pauses so you can read the result.

To do it by hand instead, from a **Command Prompt** in the `windows` folder:

```
pip install pyinstaller
python -m PyInstaller --onefile --windowed --name GamingStatusAgent --icon=..\assets\gsa_icon.ico --add-data "..\assets\gsa_icon.ico;." --version-file=version_info.txt gsa_tracker.py
```

The result is `windows\dist\GamingStatusAgent.exe`. Copy it somewhere of its own — it writes `gsa_config.json` and `gsa_debug.log` next to itself.

`python -m PyInstaller` rather than a bare `pyinstaller` on purpose: pip puts `pyinstaller.exe` in Python's `Scripts` folder, which is frequently not on PATH, giving *"pyinstaller is not recognized as an internal or external command"*. Running it as a module uses the interpreter already on PATH instead. If `python` itself is not recognized, use `py -m PyInstaller ...` — the Windows Python Launcher lives in `System32` and is almost always available.

**In PowerShell**, quote the `--add-data` value with single quotes. The `;` is PyInstaller's source/destination separator, and PowerShell will otherwise treat it as a command separator:

```
python -m PyInstaller --onefile --windowed --name GamingStatusAgent --icon=..\assets\gsa_icon.ico --add-data '..\assets\gsa_icon.ico;.' --version-file=version_info.txt gsa_tracker.py
```

What each flag is for:

| Flag | Why |
|---|---|
| `--onefile` | One self-contained exe rather than a folder |
| `--windowed` | No console window behind the tray icon |
| `--name GamingStatusAgent` | Produces `GamingStatusAgent.exe` instead of `gsa_tracker.exe`. No spaces, because GitHub turns spaces in release file names into dots; Windows still shows "Gaming Status Agent" from the version details |
| `--icon=` | The icon Explorer and the taskbar show for the exe itself |
| `--add-data` | Bundles the .ico *inside* the exe, so the tray and windows can load it at runtime |
| `--version-file=` | Embeds the name and version, so Windows shows "Gaming Status Agent" not "GamingStatusAgent.exe" |

Both icon flags are needed: `--icon` brands the executable, `--add-data` makes the file readable at runtime through `resource_path()`. Omit the second and the exe looks right in Explorer but falls back to the drawn placeholder once running.

`assets\gsa_icon.ico` is the tray and window icon. Replace it with your own and rebuild - nothing in the code needs changing, and if the file is missing Gaming Status Agent falls back to a drawn placeholder rather than showing Tk's default feather.

`version_info.txt` supplies the exe's Windows metadata. Its `FileDescription` is what Task Manager, Startup Apps, and Properties → Details display; drop the flag and they all fall back to the filename. Keep its version numbers in step with `GSA_VERSION` in `windows/gsa_tracker.py`, which the diagnostics report prints.

`build\`, `dist\`, and `GamingStatusAgent.spec` are build artifacts and are gitignored.

`windows/gsa_diagnose.py` is a command-line front end for the same diagnostics report (`python gsa_diagnose.py > report.txt`). It's a development convenience and is not part of the build — the tray menu covers the same ground.

## Shared Files

`gsa_server.py` (the Gaming Status Server client), `gsa_emulators.py` (naming an emulator's game), and `gsa_epic.py` (the new Epic Games Launcher's installed games) are kept as identical copies in `windows/` and `linux/`. Change one, then copy it over the other: the tests and the release workflow fail if they differ. The Steam Deck plugin uses the Linux copies.

## The Steam Deck Plugin

Run `decky/package.sh` on Linux or macOS. It needs Node.js 18 or later, Python 3 with pip, and `zip`, and fetches pnpm 9 through `npx`. It type-checks and builds the panel, and writes `decky/out/gaming-status-decky-<version>.zip`, which [installs from Decky](../steam-deck/install.md).

The plugin has no copy of the detection in the repository: the script takes `gsa_linux.py`, `gsa_server.py`, `gsa_emulators.py`, and `gsa_epic.py` from `linux/`. It also adds paho-mqtt, psutil, and websockets, because Decky doesn't install Python dependencies. Their exact versions and hashes are in `decky/requirements-vendor.txt`, and pip refuses any other download.

| File | What it is |
|---|---|
| `main.py` | Decky backend: runs `gsa_linux` with Decky's folders, and exposes settings, status, and diagnostics to the panel |
| `src/index.tsx` | Quick Access Menu panel, and the listener that tells the backend which non-Steam shortcut is running |

The name in `plugin.json` and the `gaming-status` folder inside the zip must stay as they are. Decky finds the installed plugin and its settings by them.

Every pull request builds the zip too, as the `gaming-status-decky` artifact of the **Test** workflow.

## Repository Layout

| Folder | Contents |
|---|---|
| `windows/` | The Windows agent (`gsa_tracker.py`), the two files it shares with Linux, its build script, requirements, and the third-party license texts released with the exe |
| `linux/` | The Linux agent (`gsa_linux.py`), the two files it shares with Windows, requirements, systemd service, and desktop entry |
| `decky/` | The Steam Deck plugin: its backend, its panel, and the script that builds it from the Linux agent's files |
| `assets/` | `gsa_icon.ico`, used by both agents |
| `catalog.json` | Ubisoft game names. Stays at the root: released exes download it from there |
