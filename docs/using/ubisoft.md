# Ubisoft Achievements and Library

Ubisoft keeps achievement data only on your PC, so Gaming Status Agent reads it from Ubisoft Connect's local cache and sends it to Home Assistant, where Gaming Status shows it as a Ubisoft library, live achievements while you play, and unlock notifications with the real achievement icons. It's on whenever Ubisoft is tracked; deselect **Send Ubisoft achievements and library to Home Assistant** under **Platforms** to turn it off.

- **Read-only.** It reads the ownership, achievement, and unlock files in `%LOCALAPPDATA%\Ubisoft Game Launcher`, `%ProgramData%\Ubisoft\Ubisoft Game Launcher`, and the launcher's install folder. It never writes to, moves, or locks them.
- **What's sent**, retained, to your broker only (through the Gaming Status Server, if you paired with one): `gaming_status_agent/<device>/ubisoft/library` (every game with achievements: title, unlocked/total, and its 10 most recent unlocks) and `.../ubisoft/icon/<game>/<achievement>` (the icon of each of those recent unlocks, sent once).
- **When.** At startup, within a few seconds of an achievement unlocking (the launcher rewrites a game's unlock file at that moment), when a Ubisoft game closes, after reconnecting, and every 30 minutes.
- **Copies from other stores** (e.g. a game's Steam copy, which has its own ID and its own unlock file) are merged into one game, counting every achievement unlocked in any copy.
- **Only games played on this PC** have achievement files, so games played elsewhere don't show up until they're played here.

The icons already sent are listed in `gsa_ubi_icons.json`; delete it to send them all again (for example after clearing the broker).
