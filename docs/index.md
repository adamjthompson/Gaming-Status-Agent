![Gaming Status Agent Logo](assets/logo.png)

# Gaming Status Agent

A Windows system-tray app that reports what you're playing to Home Assistant over MQTT, or from anywhere through a [Gaming Status Server](https://adamjthompson.github.io/Gaming-Status-Server/). It publishes a single sensor with the game name, the launcher, and when you started playing. Home Assistant discovers the sensor automatically. No YAML required.

[Gaming Status](https://adamjthompson.github.io/Gaming-Status/) uses the sensor to track each player's games, playtime, and achievements.

![The tray menu, with Connection Settings, Platforms, Gamertags, and more](images/tray-menu.png)

## What It Detects

On **Windows**:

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

On **Linux**, with a [separate version](getting-started/linux.md):

- Epic Games Launcher
- Heroic (Epic, GOG, and Amazon)
- Lutris
- PCSX2
- RetroArch
- RPCS3 (experimental)
- Steam (native and Proton)
- Azahar, Cemu, Dolphin, DuckStation, Flycast, melonDS, mGBA, PPSSPP, shadPS4, xemu, and Xenia (emulators)

On a **Steam Deck**, use the [Steam Deck plugin](steam-deck/index.md) instead.

## Start Here

1. Check the [requirements](getting-started/requirements.md).
2. Install the Agent on [Windows](getting-started/windows.md) or [Linux](getting-started/linux.md). For a Steam Deck, follow [its own steps](steam-deck/index.md) instead of the rest of these.
3. Go through the [setup wizard](getting-started/setup-wizard.md).
4. In Gaming Status, [add the sensor to a player](https://adamjthompson.github.io/Gaming-Status/configuration/manage-players/).

The screenshots on this site use made-up names and settings.
