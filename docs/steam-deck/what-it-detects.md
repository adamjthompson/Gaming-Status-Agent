# What It Detects

| Platform | How |
|---|---|
| **Non-Steam shortcuts** | Anything you've added to Steam as a non-Steam game: emulators set up by EmuDeck or Steam ROM Manager, or other launchers. Reported under the shortcut's name, with the launcher `Non-Steam`. With an emulator from this list switched on, its games report their own titles instead. *On by default.* |
| **Steam** *(off by default)* | The running game's AppId, matched to your installed games. Off by default, as in the Agent, because Home Assistant's own Steam integration would be a second, competing source. Switch it on if you don't use that. |
| **Epic** | Games installed with the Epic Games Launcher for Linux, even when it or the game is started from a Steam shortcut. |
| **Epic, GOG, Amazon Games** via [Heroic](https://heroicgameslauncher.com) | Reported under the game's store, with that store's gamertag, even when the game is launched from a Steam shortcut. |
| **Lutris** | The game name Lutris gives the game's process. |
| **RetroArch** *(off by default)* | The loaded game, asked from RetroArch over its network commands and tidied from the file name: `Legend of Zelda, The - A Link to the Past (USA)` shows as `The Legend of Zelda - A Link to the Past`. Covers EmuDeck's RetroArch, the Flatpak, and the Steam version. Needs Network Commands switched on in RetroArch; see [RetroArch](retroarch.md). |
| **PCSX2**, **RPCS3** *(off by default)* | The disc's title, read from the running emulator. Needs PINE (PCSX2) or the IPC server (RPCS3) switched on in the emulator; see [Emulators](../using/emulators.md) in the Agent's documentation. |
| **Azahar**, **Cemu**, **Dolphin**, **DuckStation**, **Flycast**, **melonDS**, **mGBA**, **PPSSPP**, **shadPS4**, **xemu**, **Xenia** *(off by default)* | The game the emulator was started with, tidied from the file name. There's nothing to set up in the emulator. See [Other emulators](#other-emulators). |
| **Custom** | Rules in the config file (see [Settings](settings.md)). |

When more than one matches, the order is RetroArch, Steam, the Epic Games Launcher, Heroic, Lutris, PCSX2 and RPCS3, the other emulators, non-Steam shortcuts, then Custom. A Heroic game started from a Steam shortcut therefore still shows as Epic or GOG, and an emulator that's switched on shows the real game title instead of the shortcut's name. RetroArch comes first because it only answers while a game is loaded, so the Steam version of RetroArch shows the game rather than "RetroArch".

Emulated games also carry a `Console` attribute, such as `Super Nintendo` or `PlayStation 2`, when the console is known. For RetroArch it comes from the core, so a core that runs several systems reports its main one (Genesis Plus GX shows `Sega Genesis` for Game Gear games too).

## Other Emulators

Azahar, Cemu, Dolphin, DuckStation, Flycast, melonDS, mGBA, PPSSPP, shadPS4, xemu, and Xenia name the game from the file they were started with. That covers games launched from EmuDeck, Steam ROM Manager, and most other launchers. To use one, switch it on under **Platforms**.

- **Games opened from an emulator's own menus aren't seen.** If the emulator was opened by itself, it reports under its shortcut's name. If it was opened with a game, that game is reported until the emulator closes.
- **The launcher changes.** A game that used to report as `Non-Steam` under its shortcut's name reports under the emulator, such as `Dolphin`, with a name from its file. If the two names differ, Gaming Status counts them as separate games. To keep the shortcut's name, leave the emulator off.
- **Flycast's arcade games** and files named only with a serial number, such as `SLUS-00594.bin`, keep the shortcut's name.

The Agent's documentation has [more about each emulator](../using/emulators.md#other-emulators).

## Choosing Platforms

Switch platforms on or off under **Platforms**, then select **Save Settings**.

![The Platforms section, with a switch for each platform](../images/steam-deck/platforms.png){ width="330" }
