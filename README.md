![Gaming Status Agent Logo](docs/assets/logo.png)

# Gaming Status Agent

A Windows system-tray app that reports what you're playing to Home Assistant
over MQTT, or from anywhere through a
[Gaming Status Server](https://github.com/adamjthompson/Gaming-Status-Server). It detects games from the following launchers and publishes a single sensor with the game name, the launcher, and when you started playing:

- Amazon Games
- Battle.net
- EA
- Epic
- GOG
- HoYoverse
- Minecraft
- PCSX2 (PlayStation 2 emulator)
- Playnite (including emulated titles launched through Playnite)
- RetroArch
- Riot Games
- Roblox
- Rockstar Games
- RPCS3 (PlayStation 3 emulator, experimental)
- Steam
- Ubisoft
- Xbox
- Azahar, Cemu, Dolphin, DuckStation, Flycast, melonDS, mGBA, PPSSPP, shadPS4, Vita3K, xemu, and Xenia (emulators)

Home Assistant discovers the sensor automatically. No YAML required. 

A separate Linux version covers the following (see [Install on Linux](https://adamjthompson.github.io/Gaming-Status-Agent/getting-started/linux/)):
- Epic Games Launcher
- Heroic (Epic, GOG, and Amazon)
- Lutris
- PCSX2
- RetroArch
- RPCS3 (experimental)
- Steam (native and Proton)
- Azahar, Cemu, Dolphin, DuckStation, Flycast, melonDS, mGBA, PPSSPP, shadPS4, xemu, and Xenia (emulators)

On a Steam Deck, a [Decky Loader](https://decky.xyz) plugin runs the Linux
detection from the Quick Access Menu, and also reports non-Steam shortcuts (see
[Steam Deck](https://adamjthompson.github.io/Gaming-Status-Agent/steam-deck/)).

---

<img src="docs/images/tray-menu.png" alt="The tray menu, with Connection Settings, Platforms, Gamertags, and more">

<img src="docs/images/platforms.png" alt="The Platforms window, with a checkbox for each platform">

## Documentation

Setup, platforms, emulators, updates, the sensor, privacy, and troubleshooting
are covered at
**[adamjthompson.github.io/Gaming-Status-Agent](https://adamjthompson.github.io/Gaming-Status-Agent/)**.

## Install

You need a Home Assistant instance with the
[MQTT integration](https://www.home-assistant.io/integrations/mqtt/) and a
broker, or an invite to a
[Gaming Status Server](https://github.com/adamjthompson/Gaming-Status-Server).

- **Windows:** download `GamingStatusAgent.exe` from the
  [Releases page](https://github.com/adamjthompson/Gaming-Status-Agent/releases/latest), put it in its own folder, such as
  `%LOCALAPPDATA%\Programs\GamingStatusAgent`, and run it. A setup wizard opens.
  See [Install on Windows](https://adamjthompson.github.io/Gaming-Status-Agent/getting-started/windows/)
  for choosing a safe folder and checking the download.
- **Linux:** see [Install on Linux](https://adamjthompson.github.io/Gaming-Status-Agent/getting-started/linux/).
- **Steam Deck:** use the Decky Loader plugin, from the same Releases page. See [Steam Deck](https://adamjthompson.github.io/Gaming-Status-Agent/steam-deck/).

## Credits

- **[UbiSlot](https://github.com/BalTor02/UbiSlot)** by Balkrishna Toraskar
  (BalTor02), MIT License: the Ubisoft Connect ownership, achievement, and unlock
  file parsing behind [Ubisoft achievements and library](https://adamjthompson.github.io/Gaming-Status-Agent/using/ubisoft/)
  is ported from it. UbiSlot's license notice is included in
  `windows/gsa_ubisoft.py`.
- **PSerban93**, credited by UbiSlot for the original Ubisoft achievement-data
  extraction technique.

## Contributing

Ubisoft game ids are the most useful contribution: if you hit an
`Unknown Ubisoft Game (1234)`, the id and the real name are enough for a
catalog PR.

For a detection bug, attach the Run Diagnostics output taken **while the game is
running**. Note that switching to another window to run it minimizes the game,
so window sizes in the report won't reflect what Gaming Status Agent sees during play.

## Security

To report a security problem, see [SECURITY.md](SECURITY.md). Please don't open
a public issue for it.

## License

MIT; see [LICENSE.md](LICENSE.md). The Ubisoft parsing ported from UbiSlot keeps
its own MIT notice (see [Credits](#credits)). The Steam Deck plugin in `decky/`
is under the BSD 3-Clause license; see [decky/LICENSE](decky/LICENSE).

`GamingStatusAgent.exe` bundles [pystray](https://github.com/moses-palmer/pystray)
for its tray icon. pystray is licensed under the
[GNU Lesser General Public License v3.0](https://www.gnu.org/licenses/lgpl-3.0.html),
which builds on the [GNU General Public License v3.0](https://www.gnu.org/licenses/gpl-3.0.html);
it is not covered by this project's MIT license. pystray's source is available
from the link above, and you can swap in your own copy of it by building the exe
yourself (see [Building](https://adamjthompson.github.io/Gaming-Status-Agent/development/building/)).

The exe also bundles paho-mqtt, Pillow, psutil, six, watchdog, websockets, and the Python
runtime, each under its own permissive license. Every bundled component's
license text ships next to the exe in every release as
`GamingStatusAgent-third-party-licenses.txt` (kept in
[windows/](windows/GamingStatusAgent-third-party-licenses.txt)). The Linux agent
bundles none of them: pip and your distribution install them separately.
