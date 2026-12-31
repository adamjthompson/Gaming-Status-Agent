# How Detection Works

Gaming Status Agent uses whichever source knows the game's real name, in this order:

1. **RetroArch** *(off by default)* — asks RetroArch for the loaded game over its network commands. It only answers while a game is loaded, so it can go first: that way the Steam copy of RetroArch reports the game rather than a Steam game called "RetroArch". See [Emulators](../using/emulators.md).
2. **Epic** — works with both Epic Games Launchers. For the new one (late 2026), reads its list of installed games and matches any process running from inside a game's folder. For the original, reads the launcher log for game starts and the local manifests for real titles; exits are detected by watching the game's process, because the log does not reliably announce them.
3. **Steam** *(off by default)* — reads the appid Steam itself reports as running from its client registry key, and names it from the `appmanifest_*.acf` files across every Steam library on the machine.
4. **GOG** — reads GOG Galaxy's registry entries. Matches on the game's executable, so it works even when a DRM-free game is started straight from a shortcut with Galaxy closed.
5. **Battle.net** — reads Blizzard's uninstall entries for install locations, then matches any process running from inside one.
6. **Xbox / Microsoft Store** *(off by default)* — reads installed Store packages from the app registry, keeps the ones carrying a game manifest, and matches any process running from inside a package folder.
7. **Riot Games, HoYoverse, Minecraft, Roblox, and Rockstar Games** *(off by default)* — matched by the game's own executable, so lobbies and launchers never count as playing. League of Legends and Teamfight Tactics share one executable; the game's local Live Client Data API tells them apart once a match has loaded. Minecraft Java is recognized by a `javaw.exe` window titled "Minecraft", which covers the official launcher, CurseForge, Prism, and MultiMC alike. Roblox is the player client, however it was started (Bloxstrap included); it reports as "Roblox" rather than the experience being played. Rockstar Games covers titles bought from Rockstar directly; Steam and Epic copies still report under those stores.
8. **PCSX2 and RPCS3** *(off by default)* — ask the running emulator for the game's title over PINE, its control port. See [Emulators](../using/emulators.md).
9. **Other emulators** *(off by default)* — on Windows, the emulator's window title, matched against the exact format that emulator uses. If the title doesn't name the game, or the emulator never does, the game file on the emulator's command line. A title in any other format is ignored rather than guessed at. See [Emulators](../using/emulators.md#other-emulators).
10. **Window ancestry** — for everything else, finds a visible window whose process descends from a known launcher and uses its title.

Sources that know a game's real name outrank raw window titles, so a Playnite-launched Epic game reports as **Epic** with its proper name rather than as Playnite with whatever the window happens to be called.

Every source above is local. Nothing needs an API key, an internet connection, or a public profile, and a private account is detected just as well as a public one.
