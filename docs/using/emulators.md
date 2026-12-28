# Emulators

Gaming Status Agent can report the game an emulator is running, rather than the emulator. Every emulator is off by default; switch on the ones you use under **Platforms**. The sensor's `Console` attribute names the system the game is for.

There are two kinds:

- **RetroArch, PCSX2, and RPCS3** answer when Gaming Status Agent asks what's running. Each needs a setting turned on in the emulator first.
- **[Azahar, Cemu, Dolphin, DuckStation, and others](#other-emulators)** need no setup in the emulator. The game comes from the emulator's window title or from the file it was started with.

## RetroArch

1. Turn on *Settings → Network → Network Commands*, and leave *Network Command Port* at the default **55355**. In `retroarch.cfg` that's `network_cmd_enable = "true"`.
2. Restart RetroArch once so it starts listening.
3. In Gaming Status Agent, switch on **RetroArch** under **Platforms**.

RetroArch reports the game's file name, so Gaming Status Agent tidies it into a title: region, revision, and dump tags go, and a trailing ", The" moves to the front. `Legend of Zelda, The - A Link to the Past (USA) [!]` is published as `The Legend of Zelda - A Link to the Past`, which finds cover art and keeps regional copies under one playtime. A game paused in RetroArch's menu still counts as playing.

`Console` comes from the core, not the game, so a core that runs several systems reports its main one. Genesis Plus GX shows `Sega Genesis` even for a Game Gear game, and Gambatte shows `Game Boy` for Game Boy Color games.

RetroArch listens on every network interface by default. To keep it to this computer, set `network_cmd_bind_address = "127.0.0.1"` in `retroarch.cfg`; Gaming Status Agent only ever asks on `127.0.0.1`. On Windows, the firewall may ask whether RetroArch can use the network the first time Network Commands are on; local requests work either way.

Because RetroArch is checked first, a RetroArch game started from Lutris or Playnite reports under RetroArch with the tidied title.

## PCSX2

1. Turn on PINE under *Settings → Advanced → PINE*, and leave the slot at the default **28011**.
2. Restart PCSX2 once so PINE starts listening.
3. In Gaming Status Agent, switch on **PCSX2** under **Platforms**.

## RPCS3

*(Experimental)*

1. Turn on the IPC server under *Configuration → Advanced* (the exact place can vary between RPCS3 versions), and leave the port at the default **28012**.
2. Restart RPCS3 once.
3. In Gaming Status Agent, switch on **RPCS3** under **Platforms**.

RPCS3 support hasn't been tested on many setups. If it doesn't pick up your game, please report it with your Run Diagnostics output.

## Other Emulators

Switch the emulator on under **Platforms**. There's nothing to change in the emulator.

| Emulator | `Console` | Windows | Linux |
|---|---|---|---|
| **Azahar** | Nintendo 3DS | Any game | Games it was started with |
| **Cemu** | Wii U | Any game | Games it was started with |
| **Dolphin** | GameCube or Wii | Any game | Games it was started with |
| **DuckStation** | PlayStation | Any game | Games it was started with |
| **Flycast** | Sega Dreamcast | Any game | Games it was started with, except arcade games |
| **melonDS** | Nintendo DS | Games it was started with | Games it was started with |
| **mGBA** | Game Boy, Game Boy Color, or Game Boy Advance | Any game | Games it was started with |
| **PPSSPP** | PSP | Any game | Games it was started with |
| **shadPS4** | PlayStation 4 | Any game | Games it was started with |
| **Vita3K** | PlayStation Vita | Any game | Not supported |
| **xemu** | Xbox | Games it was started with | Games it was started with |
| **Xenia** | Xbox 360 | Any game | Games it was started with |

**Any game** means the name comes from the emulator's window title, so it's right however you opened the game, and closing the game ends the session even if the emulator stays open.

**Games it was started with** means the name comes from the game file the emulator was opened with. That covers games started from EmuDeck, Steam ROM Manager, Playnite, a shortcut, or by opening the file. A game picked from the emulator's own menus isn't seen: if the emulator was opened by itself, nothing is reported, and if it was opened with a game, that first game is reported until the emulator closes.

Names from files are tidied the same way as [RetroArch's](#retroarch). Where a game is a folder rather than a single file, as with `eboot.bin`, `default.xex`, or `.rpx`, the name comes from the game's own details if it has them, or else from the folder. A file named only with a serial number, such as `SLUS-00594.bin`, isn't reported.

A few emulator settings affect the name on Windows:

- **Dolphin:** keep **Show Active Title in Window Title** on.
- **mGBA:** keep **Dynamically update window title** on. If names look cut short, such as "POKEMON EMER", turn on **Show filename instead of ROM name in title bar**.

`Console` is left as `None` when it can't be known for sure, such as for a zipped mGBA game.

If an emulator runs as administrator and Gaming Status Agent doesn't, Windows hides the file the emulator was started with. Only its window title can be read then.

## Changed Ports

If you changed RetroArch's port, set `RETROARCH_CMD_PORT` in `gsa_config.json` to match. If you changed PCSX2's or RPCS3's slot or port, set `PCSX2_PINE_SLOT` or `RPCS3_IPC_SLOT` (Windows only; on Linux the socket is found automatically). A game launched from Playnite also reports under the emulator with its proper title, rather than as Playnite with the emulator's window title.
