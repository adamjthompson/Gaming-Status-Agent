# Emulators

RetroArch, PCSX2 (PlayStation 2), and RPCS3 (PlayStation 3) can each report the game you're playing through a control interface built into the emulator: network commands for RetroArch, PINE for the other two. All three are off by default, because nothing works until it's turned on in the emulator too. The sensor's `Console` attribute names the system the game is for.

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

## Changed Ports

If you changed RetroArch's port, set `RETROARCH_CMD_PORT` in `gsa_config.json` to match. If you changed PCSX2's or RPCS3's slot or port, set `PCSX2_PINE_SLOT` or `RPCS3_IPC_SLOT` (Windows only; on Linux the socket is found automatically). A game launched from Playnite also reports under the emulator with its proper title, rather than as Playnite with the emulator's window title.
