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

Home Assistant discovers the sensor automatically. No YAML required. 

A separate Linux version covers the following (see [Linux](#linux)):
- Heroic (Epic, GOG, and Amazon)
- Lutris
- PCSX2
- RetroArch
- RPCS3 (experimental)
- Steam (native and Proton)

---

## Requirements

- Windows, or Linux for `linux/gsa_linux.py` (see [Linux](#linux))
- A Home Assistant instance with the [MQTT integration](https://www.home-assistant.io/integrations/mqtt/)
  set up and a broker it can reach (Mosquitto is the usual choice)
- Python 3.9+ if running from source
 
## Install

**From a release:** download `GamingStatusAgent.exe` from the
[Releases page](../../releases/latest), put it in its own folder, and run it.
It creates its config file next to itself. `%LOCALAPPDATA%\Programs\GamingStatusAgent`
is a good choice: only your Windows account can change files there. Avoid a
folder made at the top of `C:\` (or any folder other accounts can write to),
since anyone who could edit the config there could point the agent at their
own MQTT broker and collect your password. To check a download, compare its
SHA-256 (`Get-FileHash GamingStatusAgent.exe` in PowerShell; capitalization
doesn't matter) with the `sha256:` value GitHub shows next to the file on the
release page.

**From source:**

```
pip install -r windows/requirements.txt
python windows/gsa_tracker.py
```

### Repository layout

| Folder | Contents |
|---|---|
| `windows/` | The Windows agent (`gsa_tracker.py`), its build script, requirements, and the third-party license texts released with the exe |
| `linux/` | The Linux agent (`gsa_linux.py`), requirements, systemd service, and desktop entry |
| `assets/` | `gsa_icon.ico`, used by both agents |
| `catalog.json` | Ubisoft game names. Stays at the root: released exes download it from there |

On first run a short setup wizard walks you through three pages:

1. **Connection Settings** — your MQTT broker's address and login, or an invite
   to a Gaming Status Server (see
   [Connecting from anywhere](#connecting-from-anywhere)). The device name starts
   as your Windows account name and becomes the Home Assistant sensor.
2. **Platforms** — launchers found on this PC are already switched on. Steam and
   Xbox are marked if found but stay off (see below).
3. **Gamertags** — optional, one per selected platform, plus a **Start Gaming
   Status Agent at login** option that is selected by default.

**Finish** writes `gsa_config.json` and puts a controller icon in your system
tray. **Cancel** still saves the detected platforms and anything already
entered, so the wizard runs only once; every setting stays editable from the
tray menu.

## The tray menu

| Item | What it does |
|---|---|
| **Connection Settings** | The device name, how to reach Home Assistant (your MQTT broker's address, port, credentials, and TLS, or a Gaming Status Server pairing), and the poll rate |
| **Platforms** | Which stores to track — Steam and Xbox start switched off |
| **Gamertags** | Your gamertag per store — shown as the sensor's `Profile Name`. Lists only the platforms you're tracking. The Ubisoft one is also sent with the Ubisoft library (when **Send Ubisoft achievements and library to Home Assistant** is on), because Ubisoft Connect doesn't keep the account name on the PC |
| **Custom Games** | Match games Gaming Status Agent doesn't detect on its own, by executable or window title. Appears once **Custom** is switched on under Platforms |
| **Start Gaming Status Agent at Login** | Starts the agent when you sign in. On by default |
| **Updates** | Your version, update settings, and installing a new version. See [The Updates menu](#the-updates-menu) |
| **Run Diagnostics** | Shows exactly what Gaming Status Agent currently sees and why. Start here when something looks wrong |
| **Allow Remote Diagnostics** | Lets Gaming Status Server's web UI ask for the same report. On by default. See [Remote diagnostics](#remote-diagnostics) |
| **Force Offline** | Immediately publish Offline, whatever detection thinks |
| **Quit** | Publishes Offline, then exits |

## Connecting from anywhere

At home, the agent talks straight to your MQTT broker. A computer that leaves
the house, such as a laptop, can report through a
[Gaming Status Server](https://github.com/adamjthompson/Gaming-Status-Server)
instead. The server is a Home Assistant app that devices reach over HTTPS,
usually through a Cloudflare Tunnel, so it works even when your internet
connection has no public address (CGNAT). You don't need the broker's address or
password.

1. Ask the server's owner for an invite. They create it in the server's web UI.
2. In **Connection Settings**, select **Connect through a Gaming Status Server
   (works anywhere)**, then choose **Pair with Invite...**.
3. Paste the invite link, or enter the server's address and the code, and
   choose **Pair**. An invite works once.
4. Choose **Save & Apply**. The agent connects, and the sensor appears in Home
   Assistant just as it does over MQTT.

The server's owner may need to approve a new device before it can report.
Pairing tells you when that's the case. Until the owner approves it, the agent
tries again every 60 seconds, and **Run Diagnostics** shows "Waiting for the
Server's owner to approve this device."

The Linux agent has the same **Connection Settings** window. Without a tray, pair
from the command line instead (see [Linux](#connecting-through-a-gaming-status-server)).
On a Steam Deck, the [Gaming Status plugin](https://github.com/adamjthompson/Gaming-Status-Decky)
pairs from its panel.

**One connection at a time.** The agent uses your MQTT broker or the server,
never both. Switching keeps the same device name, so the sensor, its player in
Gaming Status, and its history carry over. Your MQTT settings are kept, so
switching back is a matter of selecting the other option. The agent doesn't
switch between the two on its own.

**Address at Home (optional).** If the server is on your home network, enter
its local address too, for example `http://192.168.1.24:8765`. The agent tries
it first and uses the public address when it can't reach it, so it keeps
reporting through an internet outage at home. While away, it checks every few
minutes whether it's home again. A local `http://` address isn't encrypted, so
the agent's device key crosses your home network in the clear, as an MQTT
password does without TLS.

**Forget Pairing** removes the device key from this computer. The server's
owner can also revoke the device at any time. Either way, you'll need a new
invite to connect through the server again.

Don't pair two computers under the same device name, and don't use a device
name that another computer already reports under over MQTT. They would share
one sensor and overwrite each other.

## The sensor

Gaming Status Agent publishes one sensor, `sensor.gsa_<device name>`, whose state is the game
title. Attributes:

| Attribute | Example |
|---|---|
| `Game Title` | `Borderlands 2` |
| `Launcher` | `Epic` |
| `Profile Name` | Your gamertag for that store, or the device name if unset |
| `Start Time` | `2026-09-21 14:09:40` |
| `End Time` | Set when a session ends |
| `Machine` | The computer's name, e.g. `GAMING-PC` |
| `OS` | `Windows` or `Linux` |
| `Epic Sandbox ID` | *(Windows)* The running Epic game's catalog ID, e.g. `9773aa1aa54f4f7b80e44bef04986cea`, or `None`. Gaming Status uses it to find the game's Epic achievements exactly |
| `GOG Game ID` | The running GOG game's product ID, e.g. `1207658995`, or `None`. Gaming Status uses it to find the game's GOG achievements exactly |
| `Console` | The system an emulator is running the game for, e.g. `Super Nintendo` for RetroArch or `PlayStation 2` for PCSX2, or `None` |
| `Ubisoft Game ID` | *(Windows)* The running Ubisoft game's ID, e.g. `1713`, or `None` |
| `Ubisoft Topic` | *(Windows)* Where the Ubisoft achievements and library are published (see [Ubisoft achievements](#ubisoft-achievements-and-library)), or `None` when that's switched off |
| `Agent` | Which agent sent it: `windows`, `linux`, or `decky` |
| `Agent Version` | That agent's version, e.g. `1.7.3` |
| `Agent Status` | `Running` while Gaming Status Agent is running, or `Stopped` once it has quit or lost its connection. The state is `Offline` in both cases, so this tells them apart. Gaming Status Server uses it to show which Agents in its MQTT Broker list are online |

If the PC loses power or drops off the network, the broker publishes `Offline`
on Gaming Status Agent's behalf via its Last Will, with `Agent Status` set to `Stopped`, so the sensor never sticks on a game you
stopped playing hours ago. Through a Gaming Status Server, the agent gives the
server the same Last Will when it connects, and the server publishes it when the
connection drops.

## Updates

Once a day, Gaming Status Agent checks GitHub for a newer release. When it finds
one, it lets you know three ways:

- a desktop notification, once per new version
- an item in the tray's [Updates menu](#the-updates-menu): **Install Update
  x.y.z** on the Windows exe, or otherwise **Download Update x.y.z**
- an update entity in Home Assistant, `update.gsa_<device name>`, on the same
  device as the sensor. Home Assistant lists it under **Settings → Updates**
  with a link to the release, and, for the Windows exe, an **Install** button
  (see below).

Nothing is installed until you ask, unless you turn on [automatic
installs](#installing-updates-automatically). The check itself fetches one small file,
`versions.json`, from the latest release. It sends nothing about you; the
only thing it identifies is the agent's own version, in the User-Agent header.
Pre-releases are never offered.

To turn it off, deselect **Updates → Check for Updates Daily** in the tray menu,
or set [`CHECK_FOR_UPDATES`](#check_for_updates) to `false`. Turning it off also
removes the update entity from Home Assistant. The time of the last check is
kept in `gsa_update.json`, so restarting the agent doesn't trigger an extra
check, and a version you've already been told about isn't announced again.

### The Updates menu

| Item | What it does |
|---|---|
| **Version x.y.z** | Grayed out. Your version, and whether a newer one is available or it's up to date |
| **Install Update x.y.z** | *(Windows exe)* Installs the newer version. See [Installing an update](#installing-an-update) |
| **Download Update x.y.z** | Opens the release page, where installing from the app isn't available (Linux, running from source, or a folder the agent can't write to) |
| **Check Now** | Checks straight away, even with daily checks off, and tells you what it found |
| **Check for Updates Daily** | The once-a-day check (on by default). Turning it off also removes the update entity from Home Assistant |
| **Automatically Install Updates** | *(Windows exe)* Installs new versions without asking (off by default). Needs **Check for Updates Daily** on. See [below](#installing-updates-automatically) |

Only one of **Install Update** and **Download Update** appears, and only while
a newer version is known.

### Installing an update

The Windows exe can update itself, with no installer. Choose **Updates → Install
Update x.y.z** in the tray menu, or select **Install** on the update entity in
Home Assistant. Gaming Status Agent then:

1. downloads the new `GamingStatusAgent.exe` from the release into its own
   folder, as `GamingStatusAgent.exe.new`
2. checks that it matches the size and SHA-256 recorded in the release's
   `versions.json`, and discards it if not
3. publishes Offline, renames itself to `GamingStatusAgent.exe.old`, puts the
   new exe in its place, and starts it

The path doesn't change, so your settings (`gsa_config.json`, next to the exe)
and **Start Gaming Status Agent at Login** carry on as before. The new version
deletes `GamingStatusAgent.exe.old` a minute after it starts. If anything goes
wrong before that, the old exe is put back and the agent keeps running, and
you're offered the release page instead. If the new version won't start at all,
delete `GamingStatusAgent.exe` and rename `GamingStatusAgent.exe.old` back to
it.

From the tray, it asks first. A game you're playing at that moment shows up as
a new session after the restart. From Home Assistant there's nobody to ask, so
it waits until no game is being tracked. Meanwhile the update's details in Home
Assistant say that it installs when the current game ends, and it shows as in
progress only once the download starts. To install without waiting, choose
**Updates → Install Update x.y.z** in the tray menu.

If the PC is turned off or the agent is closed while it waits, the request is
dropped. Select **Install** again once the agent is running.

### Installing updates automatically

Select **Updates → Automatically Install Updates** (or set
[`AUTO_INSTALL_UPDATES`](#auto_install_updates) to `true`), and a new version is
installed as soon as the daily check finds it, the same way as an install from
Home Assistant: it waits until no game is being tracked, then updates and
restarts. A notification says so once the new version is running. Turning it
on with an update already waiting installs that one.

If an automatic install fails, a notification says why, and it isn't tried
again until the agent restarts; **Install Update** still works in the meantime.
It's off by default, and only offered where the exe can update itself.

Installing needs a folder your Windows account can write to, such as the
recommended `%LOCALAPPDATA%\Programs\GamingStatusAgent`. In a folder it can't
write to (Program Files, say), the Install options don't appear; **Run
Diagnostics** says why under Updates. Running from source, update with git
instead.

The SHA-256 check guards against a corrupted or swapped download. It can't
protect against someone who has taken over the GitHub repository, since they
could change both the exe and `versions.json`; the exe isn't code-signed. The
Home Assistant **Install** button can be triggered by anything that can publish
to your MQTT broker, but it can only ever install the latest official release,
after the same checks.

---

## How detection works

Gaming Status Agent uses whichever source knows the game's real name, in this order:

1. **RetroArch** *(off by default)* — asks RetroArch for the loaded game over
   its network commands. It only answers while a game is loaded, so it can
   go first: that way the Steam copy of RetroArch reports the game rather
   than a Steam game called "RetroArch". See
   [Emulators](#emulators) below.
2. **Epic** — reads the launcher log for game starts and the local manifests for
   real titles. Exits are detected by watching the game's process, because
   Epic's log does not reliably announce them.
3. **Steam** *(off by default)* — reads the appid Steam itself reports as
   running from its client registry key, and names it from the
   `appmanifest_*.acf` files across every Steam library on the machine.
4. **GOG** — reads GOG Galaxy's registry entries. Matches on the game's
   executable, so it works even when a DRM-free game is started straight from a
   shortcut with Galaxy closed.
5. **Battle.net** — reads Blizzard's uninstall entries for install locations,
   then matches any process running from inside one.
6. **Xbox / Microsoft Store** *(off by default)* — reads installed Store
   packages from the app registry, keeps the ones carrying a game manifest, and
   matches any process running from inside a package folder.
7. **Riot Games, HoYoverse, Minecraft, Roblox, and Rockstar Games** *(off by default)* — matched by the
   game's own executable, so lobbies and launchers never count as playing.
   League of Legends and Teamfight Tactics share one executable; the game's
   local Live Client Data API tells them apart once a match has loaded.
   Minecraft Java is recognized by a `javaw.exe` window titled "Minecraft",
   which covers the official launcher, CurseForge, Prism, and MultiMC alike.
   Roblox is the player client, however it was started (Bloxstrap included);
   it reports as "Roblox" rather than the experience being played.
   Rockstar Games covers titles bought from Rockstar directly; Steam and Epic
   copies still report under those stores.
8. **PCSX2 and RPCS3** *(off by default)* — ask the running emulator for the
   game's title over PINE, its control port. See
   [Emulators](#emulators) below.
9. **Window ancestry** — for everything else, finds a visible window whose
   process descends from a known launcher and uses its title.

Sources that know a game's real name outrank raw window titles, so a
Playnite-launched Epic game reports as **Epic** with its proper name rather than
as Playnite with whatever the window happens to be called.

Every source above is local. Nothing needs an API key, an internet connection, or
a public profile, and a private account is detected just as well as a public one.

### Choosing platforms

Right-click the tray icon and pick **Platforms** to switch any source on or off.
Turning one off stops it being detected immediately on **Save & Apply** — no
restart needed.

### Steam and Xbox are off by default

Both have an official Home Assistant integration of their own
([Steam](https://www.home-assistant.io/integrations/steam_online/),
[Xbox](https://www.home-assistant.io/integrations/xbox/)) that reads your status
from the vendor's API. Those are authoritative, cover console and remote play,
and keep working when this PC is switched off, so Gaming Status Agent does not
switch itself on alongside them without being asked.

Turn them on in **Platforms** if you want one sensor covering all PC play, or if
you'd rather not connect an API key and a public profile. If you run both, expect
two entities reporting the same session.

While Steam is off, anything launched through Steam is ignored, Playnite-launched
Steam games included. A **Custom Games** rule still overrides that, because it's
deliberate configuration rather than automatic detection.

### Riot Games, HoYoverse, Minecraft, Roblox, and Rockstar Games are opt-in

These are matched by fixed executable names rather than a launcher's own
records, so they stay off until you switch them on under **Platforms**. Once
HoYoverse is on, a Custom Games rule for `genshinimpact.exe` is no longer needed.

### Emulators

RetroArch, PCSX2 (PlayStation 2), and RPCS3 (PlayStation 3) can each report the
game you're playing through a control interface built into the emulator: network
commands for RetroArch, PINE for the other two. All three are off by default,
because nothing works until it's turned on in the emulator too. The sensor's
`Console` attribute names the system the game is for.

**RetroArch**
1. Turn on *Settings → Network → Network Commands*, and leave *Network Command
   Port* at the default **55355**. In `retroarch.cfg` that's
   `network_cmd_enable = "true"`.
2. Restart RetroArch once so it starts listening.
3. In Gaming Status Agent, switch on **RetroArch** under **Platforms**.

RetroArch reports the game's file name, so Gaming Status Agent tidies it into a
title: region, revision, and dump tags go, and a trailing ", The" moves to the
front. `Legend of Zelda, The - A Link to the Past (USA) [!]` is published as
`The Legend of Zelda - A Link to the Past`, which finds cover art and keeps
regional copies under one playtime. A game paused in RetroArch's menu still
counts as playing.

`Console` comes from the core, not the game, so a core that runs several
systems reports its main one. Genesis Plus GX shows `Sega Genesis` even for a
Game Gear game, and Gambatte shows `Game Boy` for Game Boy Color games.

RetroArch listens on every network interface by default. To keep it to this
computer, set `network_cmd_bind_address = "127.0.0.1"` in `retroarch.cfg`;
Gaming Status Agent only ever asks on `127.0.0.1`. On Windows, the firewall may
ask whether RetroArch can use the network the first time Network Commands are
on; local requests work either way.

Because RetroArch is checked first, a RetroArch game started from Lutris or
Playnite reports under RetroArch with the tidied title.

**PCSX2**
1. Turn on PINE under *Settings → Advanced → PINE*, and leave the slot at the
   default **28011**.
2. Restart PCSX2 once so PINE starts listening.
3. In Gaming Status Agent, switch on **PCSX2** under **Platforms**.

**RPCS3** *(experimental)*
1. Turn on the IPC server under *Configuration → Advanced* (the exact place can
   vary between RPCS3 versions), and leave the port at the default **28012**.
2. Restart RPCS3 once.
3. In Gaming Status Agent, switch on **RPCS3** under **Platforms**.

RPCS3 support hasn't been tested on many setups. If it doesn't pick
up your game, please report it with your Run Diagnostics output.

If you changed RetroArch's port, set `RETROARCH_CMD_PORT` in `gsa_config.json`
to match. If you changed PCSX2's or RPCS3's slot or port, set
`PCSX2_PINE_SLOT` or `RPCS3_IPC_SLOT` (Windows only; on Linux the socket is
found automatically). A game launched from Playnite also reports under the emulator
with its proper title, rather than as Playnite with the emulator's window
title.

### What Playnite does and doesn't cover

Playnite hands most store games off to their own client, so those report under
that store. Playnite gets the credit only where it genuinely owns the process (emulated and manually added games) and those are named from the window title,
which for emulators is often the emulator rather than the ROM. Use a **Custom
Games** rule to give those a proper name.

If Playnite is set to close itself when a game starts, the process chain breaks
and the game can't be attributed to it.

---

## Ubisoft achievements and library

Ubisoft keeps achievement data only on your PC, so Gaming Status Agent reads it
from Ubisoft Connect's local cache and sends it to Home Assistant, where Gaming
Status shows it as a Ubisoft library, live achievements while you play, and
unlock notifications with the real achievement icons. It's on whenever Ubisoft is
tracked; deselect **Send Ubisoft achievements and library to Home Assistant** under
**Platforms** to turn it off.

- **Read-only.** It reads the ownership, achievement, and unlock files in
  `%LOCALAPPDATA%\Ubisoft Game Launcher`, `%ProgramData%\Ubisoft\Ubisoft Game Launcher`,
  and the launcher's install folder. It never writes to, moves, or locks them.
- **What's sent**, retained, to your broker only (through the Gaming Status
  Server, if you paired with one):
  `gaming_status_agent/<device>/ubisoft/library` (every game with achievements:
  title, unlocked/total, and its 10 most recent unlocks) and
  `.../ubisoft/icon/<game>/<achievement>` (the icon of each of those recent
  unlocks, sent once).
- **When.** At startup, within a few seconds of an achievement unlocking (the
  launcher rewrites a game's unlock file at that moment), when a Ubisoft game
  closes, after reconnecting, and every 30 minutes.
- **Copies from other stores** (e.g. a game's Steam copy, which has its own ID
  and its own unlock file) are merged into one game, counting every achievement
  unlocked in any copy.
- **Only games played on this PC** have achievement files, so games played
  elsewhere don't show up until they're played here.

The icons already sent are listed in `gsa_ubi_icons.json`; delete it to send them
all again (for example after clearing the broker).

## Configuration

Most settings live in the tray menu. `gsa_config.json` holds a few extra keys
for less common situations.

### `ENABLE_*`

One key per platform, all editable from **Platforms** in the tray menu. Listed
here because they're handy to set when deploying the same config to several PCs:

| Key | Default |
| --- | --- |
| `ENABLE_EPIC` | `true` |
| `ENABLE_UBISOFT` | `true` |
| `ENABLE_GOG` | `true` |
| `ENABLE_BATTLENET` | `true` |
| `ENABLE_EA` | `true` |
| `ENABLE_AMAZON` | `true` |
| `ENABLE_PLAYNITE` | `true` |
| `ENABLE_CUSTOM` | `false` |
| `ENABLE_STEAM` | `false` |
| `ENABLE_XBOX` | `false` |
| `ENABLE_RIOT` | `false` |
| `ENABLE_HOYOVERSE` | `false` |
| `ENABLE_MINECRAFT` | `false` |
| `ENABLE_ROBLOX` | `false` |
| `ENABLE_ROCKSTAR` | `false` |
| `ENABLE_PCSX2` | `false` |
| `ENABLE_RPCS3` | `false` |
| `ENABLE_RETROARCH` | `false` |
| `PCSX2_PINE_SLOT` | `28011` — *(Windows)* PCSX2's PINE slot; see [Emulators](#emulators) |
| `RPCS3_IPC_SLOT` | `28012` — *(Windows)* RPCS3's IPC port |
| `RETROARCH_CMD_PORT` | `55355` — RetroArch's Network Command Port |
| `UBISOFT_ACHIEVEMENTS` | `true` — send [Ubisoft achievements and library](#ubisoft-achievements-and-library) to Home Assistant |

A switched-off platform is skipped completely — its registry and manifest scans
never run at startup, and the poller doesn't check it each tick. Turning off
everything you don't use makes the poll measurably cheaper.

Upgrading from a version without these keys keeps the same behavior: the `true`
defaults above cover everything that used to be detected. `ENABLE_CUSTOM` is the
one exception — it defaults to `false` for a fresh install, but a config that
already has `CUSTOM_GAMES` rules switches it on automatically so those keep
working.

### `CATALOG_URL`

Ubisoft's launcher log identifies games by numeric id, so Gaming Status Agent downloads a
community-maintained id → name catalog. Point this at your own copy if you're
running a fork, or if your network blocks `raw.githubusercontent.com`:

```json
"CATALOG_URL": "[https://example.com/my-catalog.json](https://example.com/my-catalog.json)"
```

Only `http://` and `https://` are accepted; anything else reverts to the
default. The file is cached locally, so a fetch failure isn't fatal.

Catalog format — the top level groups games however you like:

```json
{
  "Assassin's Creed": { "720": "Assassin's Creed II" },
  "Far Cry":          { "370": "Far Cry 3" }
}
```

### `UBISOFT_OVERRIDES`

To fix or add a single Ubisoft game without touching the catalog:

```json
"UBISOFT_OVERRIDES": { "5678": "My Game Name" }
```

Overrides beat both the catalog and the registry.

### `POLL_INTERVAL`

How often the detector runs, in seconds. Default `5`. Lower reacts faster and
costs more CPU.

### `CHECK_FOR_UPDATES`

`true` (default) checks GitHub once a day for a newer release; see
[Updates](#updates). `false` turns the check off and removes the Home Assistant
update entity. The tray's **Updates → Check for Updates Daily** item changes
the same setting.

### `AUTO_INSTALL_UPDATES`

*(Windows exe)* `false` (default) waits for you to choose **Install Update**.
`true` installs a new version as soon as it's found and no game is being
tracked; see [Installing updates automatically](#installing-updates-automatically).
It needs `CHECK_FOR_UPDATES` on. The tray's **Updates → Automatically Install
Updates** item changes the same setting.

### `ALLOW_DIAGNOSTICS`

`true` (default) lets Gaming Status Server's web UI ask for the Run Diagnostics
report; see [Remote diagnostics](#remote-diagnostics). `false` turns it off. The
tray's **Allow Remote Diagnostics** item changes the same setting.

---

## Troubleshooting

**Start with Run Diagnostics.** It lists every visible window, the process chain
behind it, and whether Gaming Status Agent detected it *and why not* if it didn't, then shows
which source won and what would be published. Copy to Clipboard puts the whole
report on your clipboard for a bug report. It contains no passwords. Titles of
windows that are known not to be games (browsers, chat, launchers) are hidden,
and paths inside your user folder start with `%USERPROFILE%` instead of your
user name.

`gsa_debug.log` sits next to the app and rotates at 1 MB.

| Symptom | Likely cause |
|---|---|
| No sensor in Home Assistant | Broker address or credentials. Diagnostics shows whether the agent is connected, and why not if it isn't |
| "Waiting for the Server's owner to approve this device" | The server's owner hasn't approved this device yet. The agent tries again every 60 seconds and starts reporting once they do |
| "This device was revoked on the server" | The server's owner revoked it. Ask for a new invite and choose **Pair with Invite...** again |
| Sensor stuck on an old game | Use Force Offline. If it recurs, send the diagnostics report |
| A Steam or Xbox game isn't detected | Both start switched off. Turn them on under **Platforms**, or use HA's own Steam/Xbox integration |
| An Xbox game reports an odd name | Its Store display name couldn't be resolved, so the package id was used. Add a Custom Games rule to override it |
| Wrong name for an emulated game | For RetroArch, PCSX2, or RPCS3, switch the emulator on under **Platforms** and in the emulator (see [Emulators](#emulators)). Otherwise add a Custom Games rule matching the window title |
| RetroArch is running but its game isn't detected | Network Commands aren't on, RetroArch wasn't restarted after turning them on, or its port doesn't match `RETROARCH_CMD_PORT`. Diagnostics shows RetroArch's answer |
| A game isn't detected at all | Diagnostics will show its window and process chain. If its launcher shows as `UNRECOGNIZED`, open an issue with that line |
| Ubisoft games named `Unknown Ubisoft Game (1234)` | The catalog didn't have that id. Add a `UBISOFT_OVERRIDES` entry, and consider opening a PR against the catalog |

Newly installed games are picked up on restart. **Save & Apply** in Settings
refreshes without closing Gaming Status Agent.

---

### Remote diagnostics

Gaming Status Server 0.8.0 or later can ask a running agent for its Run
Diagnostics report: select **Diagnostics** next to the computer in the Server's
web UI. It works over MQTT and through the Server alike. The agent logs each
request, sends at most one report every 30 seconds, and shortens a report over
256 KiB.

The report is the same text **Run Diagnostics** shows: your settings without the
MQTT password or the Server pairing, the launchers and games found, every
visible window title, and the launcher processes. It goes to your broker, or the
Server you paired with, and isn't kept there. To stop it being sent, deselect
**Allow Remote Diagnostics** in the tray menu. The Server is then told it's
turned off.

## Privacy

Everything stays between this PC and your broker (or the Gaming Status Server
you paired with). Gaming Status Agent makes only
four kinds of outbound internet request, and sends no telemetry:

- the connection to the Gaming Status Server you paired with, if you use one
- fetching the Ubisoft name catalog (while Ubisoft is tracked)
- the daily [update check](#updates), which downloads `versions.json` from
  GitHub and sends nothing but the agent's version. Switch it off with
  **Updates → Check for Updates Daily** in the tray menu.
- downloading the new `GamingStatusAgent.exe` from GitHub when you
  [install an update](#installing-an-update)

Your MQTT password is encrypted at rest with Windows DPAPI, scoped to your
Windows account on this machine. A config file copied to another PC won't
decrypt, and you'll be asked to re-enter it. A Gaming Status Server device key
is encrypted the same way; on another PC you'd need a new invite. TLS is
available in Connection Settings and is off by default, matching the usual
home-LAN setup.

These files are written next to the app and contain personal data. They're
excluded by `.gitignore`; don't commit them:

```
gsa_config.json      broker, username, encrypted password, server address,
                     encrypted device key, gamertags
gsa_debug.log        what you played and when
gsa_diagnostics.txt  broker address, window titles, process list
gsa_ubi_ids.json     cached game-name catalog
gsa_ubi_icons.json   Ubisoft achievement icons already sent to the broker
gsa_update.json      when the update check last ran, and the newest version seen
```

With **Allow Remote Diagnostics** on, the Run Diagnostics report is sent when
Gaming Status Server asks for it; see [Remote diagnostics](#remote-diagnostics).

With Ubisoft achievements on, your Ubisoft game list and achievement unlocks
(names, descriptions, unlock times, and icons) are published to your broker,
directly or through the Gaming Status Server you paired with. They go nowhere
else.

## Linux

`linux/gsa_linux.py` is a separate agent for Linux. It publishes the same sensor in
the same format, so Home Assistant and the Gaming Status integration treat it
exactly like the Windows agent.

### What it detects

| Platform | How |
|---|---|
| **Steam**, native and Proton *(off by default, as on Windows)* | Steam starts every game through its `reaper` wrapper with `AppId=<id>`, Proton games included. The title comes from the `appmanifest_*.acf` files in every Steam library. Native, Flatpak, and Snap installs of Steam are all found. |
| **Epic, GOG, and Amazon Games** via [Heroic](https://heroicgameslauncher.com) | There are no official Linux clients for these stores, so Heroic is the launcher used. Heroic's installed-games lists give each game's folder; a running process inside that folder is that game, reported under its store (Epic, GOG, or Amazon Games) with that store's gamertag. Native and Flatpak installs of Heroic are both found, and games installed or moved while the agent is running are picked up automatically. |
| **Lutris** | Reads the game name Lutris gives the game's process. A Steam game started from Lutris still reports as Steam. |
| **PCSX2** | Asks the running emulator for the game's title over PINE, PCSX2's control socket. Native, AppImage, and Flatpak builds all work. *Off by default.* See [Emulators](#emulators) for setup. |
| **RPCS3** *(experimental)* | The same as PCSX2, over RPCS3's IPC server (`rpcs3.sock`). *Off by default.* See [Emulators](#emulators) for setup. |
| **RetroArch** | Asks RetroArch for the loaded game over its network commands (UDP port 55355), and tidies the file name into a title. Native, AppImage, Flatpak, and Steam builds all work, EmuDeck's included. Checked before Steam, so the Steam build reports the game. *Off by default.* See [Emulators](#emulators) for setup. |
| **Custom** | Rules by process name (use `game.exe` for a Wine or Proton game) or by window title. Window-title rules need an X11 session and `wmctrl`. Wayland doesn't allow listing other apps' windows, so use process-name rules there. Window titles are checked every 10 seconds, so a title rule can take a few seconds longer to notice a game than a process-name rule. |

### Install

```
sudo apt install python3-tk gir1.2-ayatanaappindicator3-0.1   # Debian/Ubuntu; tray icon support
pip install -r linux/requirements-linux.txt
python3 linux/gsa_linux.py
```

Use a clone of this repository, or the `gaming-status-agent-linux` zip from the
[Releases page](../../releases/latest). Keep the `linux` and `assets` folders
side by side.

On first run the agent writes a default config, turns on **Start Gaming Status
Agent at Login**, and
opens the **Connection Settings** and **Platforms** windows. Everything is
editable later from the tray menu, which has the same items as the Windows agent.

Files live in `~/.config/gaming-status-agent/` (`gsa_config.json`,
`gsa_debug.log`, and `gsa_update.json`). If the `keyring` package and a desktop keyring are available,
the MQTT password is stored there rather than in the config file. Otherwise it
is kept in the config file, which only your user can read.

At login the agent can start before KWallet or GNOME Keyring is ready. When
that happens it keeps running and detecting games, checks the keyring again
every 10 seconds, and connects to MQTT once it can read the password. Home
Assistant shows the current game as soon as it connects.

### Connecting through a Gaming Status Server

The Linux agent can report through a Gaming Status Server too (see
[Connecting from anywhere](#connecting-from-anywhere)). It needs the
`websockets` package, version 14 or later, which `requirements-linux.txt`
installs. If you're updating from an older version, install it once:

```
python3 -m pip install --user "websockets>=14"
```

Without it, MQTT keeps working, and **Connection Settings** and **Run
Diagnostics** say what's missing.

With the tray, pair in **Connection Settings**. Without one, pair from the
command line with the invite link, then restart the agent:

```
python3 linux/gsa_linux.py --pair https://gaming.example.com/pair/ABCD-1234
systemctl --user restart gaming-status-agent
```

Or give the server's address and the code separately:
`--pair https://gaming.example.com --code ABCD-1234`. Pairing uses the device
name in the config file, and switches `CONNECTION` to `server`. To go back to
MQTT, set `CONNECTION` to `mqtt`. To use an address at home as well, set
`SERVER_HOME_URL`.

The device key is kept in the config file, which only your user can read, not
in the keyring. That way a keyring that isn't ready at login can't hold up the
connection. The server's owner can revoke the key at any time.

### Running without a tray icon

On a desktop without a system tray, or to run as a service:

```
python3 linux/gsa_linux.py --headless
```

To start it at login with systemd, put the repository (or the release zip's
folder) at `~/gaming-status-agent/`, then:

```
cp linux/gaming-status-agent.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gaming-status-agent
```

In headless mode, edit `~/.config/gaming-status-agent/gsa_config.json` by hand
and restart the service to apply the changes. With no tray to notify in, a newer
version shows up in the log and as the Home Assistant
[update entity](#updates). `CHECK_FOR_UPDATES` turns that off.

### Diagnostics

`python3 linux/gsa_linux.py --diagnose` prints what the agent finds (Steam libraries,
Heroic installs, emulator PINE sockets, RetroArch's answer, and running launchers) and what it would publish right now. The
tray's **Run Diagnostics** shows the same report.
Gaming Status Server can ask for it too ([Remote diagnostics](#remote-diagnostics)).
Without a tray, turn that off by setting `ALLOW_DIAGNOSTICS` to `false` in the config file.

### More than one computer

Give each computer its own device name. Each one then gets its own sensor
(`sensor.gsa_<device name>`), and the `Machine` and `OS` attributes show which
computer a game is running on. Don't give two computers the same device name:
they would share one sensor, and the idle computer would keep overwriting the
one you're playing on.

In Gaming Status, add every computer's sensor to the same player under
**Gaming Status Agent Sensors**. The player's Gaming Status Agent sensor then
follows whichever computer is in a game, so playtime, history, and achievements
stay together.

## Building

Double-click **`windows\build.bat`**, or run it from a Command Prompt. It finds a Python
interpreter, installs PyInstaller if needed, builds, and pauses so you can read
the result.

To do it by hand instead, from a **Command Prompt** in the `windows` folder:

```
pip install pyinstaller
python -m PyInstaller --onefile --windowed --name GamingStatusAgent --icon=..\assets\gsa_icon.ico --add-data "..\assets\gsa_icon.ico;." --version-file=version_info.txt gsa_tracker.py
```

The result is `windows\dist\GamingStatusAgent.exe`. Copy it somewhere of its own — it writes
`gsa_config.json` and `gsa_debug.log` next to itself.

`python -m PyInstaller` rather than a bare `pyinstaller` on purpose: pip puts
`pyinstaller.exe` in Python's `Scripts` folder, which is frequently not on PATH,
giving *"pyinstaller is not recognized as an internal or external command"*.
Running it as a module uses the interpreter already on PATH instead. If `python`
itself is not recognized, use `py -m PyInstaller ...` — the Windows Python
Launcher lives in `System32` and is almost always available.

**In PowerShell**, quote the `--add-data` value with single quotes. The `;` is
PyInstaller's source/destination separator, and PowerShell will otherwise treat
it as a command separator:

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

Both icon flags are needed: `--icon` brands the executable, `--add-data` makes
the file readable at runtime through `resource_path()`. Omit the second and the
exe looks right in Explorer but falls back to the drawn placeholder once running.

`assets\gsa_icon.ico` is the tray and window icon. Replace it with your own and
rebuild - nothing in the code needs changing, and if the file is missing Gaming Status Agent
falls back to a drawn placeholder rather than showing Tk's default feather.

`version_info.txt` supplies the exe's Windows metadata. Its `FileDescription`
is what Task Manager, Startup Apps, and Properties → Details display; drop the
flag and they all fall back to the filename. Keep its version numbers in step
with `GSA_VERSION` in `windows/gsa_tracker.py`, which the diagnostics report prints.

`build\`, `dist\`, and `GamingStatusAgent.spec` are build artifacts and are gitignored.

`windows/gsa_diagnose.py` is a command-line front end for the same diagnostics report
(`python gsa_diagnose.py > report.txt`). It's a development convenience and is
not part of the build — the tray menu covers the same ground.

## Releasing

The version lives in **one place**: `GSA_VERSION` in `windows/gsa_tracker.py`.

```python
GSA_VERSION = "1.1.0"
```

`build.bat` regenerates `version_info.txt` from it on every build, so the number
Windows shows in Task Manager can't drift from the one the app reports in its
diagnostics and log. Don't edit `version_info.txt` by hand (it says so at the
top). To regenerate without building: `python make_version_info.py`.

Use three numbers, `MAJOR.MINOR.PATCH`:

| Bump | When |
|---|---|
| **PATCH** — `1.0.0` → `1.0.1` | Detection fixes, a launcher's executable name changed, log-string corrections |
| **MINOR** — `1.0.0` → `1.1.0` | A new launcher, a new tray option, a new config key |
| **MAJOR** — `1.0.0` → `2.0.0` | Existing configs or Home Assistant sensors need changing to keep working |

Windows requires four numeric fields, so `1.1.0` is written into the exe as
`1.1.0.0`. Suffixes like `1.1.0-beta` are rejected by the generator rather than
silently producing a broken resource.

Releases are numbered by date, separately from the app versions:
`2026.10.1` is the first release of October 2026, `2026.10.2` the second. Bump
`GSA_VERSION` in `windows/gsa_tracker.py` and `linux/gsa_linux.py` for whichever
agents changed; the release notes list both.

A release then looks like:

1. Bump the `GSA_VERSION`s that changed, and commit.
2. Tag and push: `git tag 2026.10.2 && git push origin 2026.10.2`. Creating
   the release from the GitHub Releases page with a new tag works too.

The **Release** workflow (`.github/workflows/release.yml`) then builds the exe on
a Windows runner and attaches it to the release, along with a
`gaming-status-agent-linux-<version>.zip` of the Linux agent, named with the Linux agent's own version. Watch it under the
repository's **Actions** tab; it takes a few minutes. A release created from
the Releases page keeps the notes you wrote; one created by pushing a tag gets
generated notes headed with both app versions. To rebuild an existing
release, run the workflow by hand from the Actions tab and give it the tag.

The workflow also attaches `versions.json`, which records the tag, both app
versions, and the Windows exe's size and SHA-256. The agents' [daily update check](#updates) reads it from the latest
release, so a release without it is invisible to them, and the Windows agent
installs an update only if the exe matches it. It's written from the exe the
same run builds, so a rebuild replaces both together. Every release made by
the workflow includes it; don't remove it from a release by hand. Agents
compare their own platform's version, so a release that only bumps the Linux
agent doesn't prompt Windows users to update.

It also attaches `GamingStatusAgent-third-party-licenses.txt`, the license
notices for everything bundled inside the exe (see [License](#license)).

Exes are never committed to the repository (`*.exe` is gitignored). Use
`build.bat` for local testing; releases come from the workflow.

Anyone sending a bug report will be quoting that version back to you: the
diagnostics report is headed `Gaming Status Agent 1.1.0 diagnostics`, and `gsa_debug.log`
opens each run with `=== GAMING STATUS AGENT 1.1.0 LAUNCHED ===`.

## Credits

- **[UbiSlot](https://github.com/BalTor02/UbiSlot)** by Balkrishna Toraskar
  (BalTor02), MIT License: the Ubisoft Connect ownership, achievement, and unlock
  file parsing behind [Ubisoft achievements and library](#ubisoft-achievements-and-library)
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
its own MIT notice (see [Credits](#credits)).

`GamingStatusAgent.exe` bundles [pystray](https://github.com/moses-palmer/pystray)
for its tray icon. pystray is licensed under the
[GNU Lesser General Public License v3.0](https://www.gnu.org/licenses/lgpl-3.0.html),
which builds on the [GNU General Public License v3.0](https://www.gnu.org/licenses/gpl-3.0.html);
it is not covered by this project's MIT license. pystray's source is available
from the link above, and you can swap in your own copy of it by building the exe
yourself (see [Building](#building)).

The exe also bundles paho-mqtt, Pillow, psutil, six, watchdog, websockets, and the Python
runtime, each under its own permissive license. Every bundled component's
license text ships next to the exe in every release as
`GamingStatusAgent-third-party-licenses.txt` (kept in
[windows/](windows/GamingStatusAgent-third-party-licenses.txt)). The Linux agent
bundles none of them: pip and your distribution install them separately.
