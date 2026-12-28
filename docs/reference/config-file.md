# The Config File

Most settings live in the tray menu. `gsa_config.json` holds a few extra keys for less common situations. It's next to `GamingStatusAgent.exe` on Windows, and in `~/.config/gaming-status-agent/` on Linux.

## `ENABLE_*`

One key per platform, all editable from **Platforms** in the tray menu. Listed here because they're handy to set when deploying the same config to several PCs:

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
| `ENABLE_AZAHAR` | `false` |
| `ENABLE_CEMU` | `false` |
| `ENABLE_DOLPHIN` | `false` |
| `ENABLE_DUCKSTATION` | `false` |
| `ENABLE_FLYCAST` | `false` |
| `ENABLE_MELONDS` | `false` |
| `ENABLE_MGBA` | `false` |
| `ENABLE_PPSSPP` | `false` |
| `ENABLE_SHADPS4` | `false` |
| `ENABLE_VITA3K` | `false` — *(Windows)* |
| `ENABLE_XEMU` | `false` |
| `ENABLE_XENIA` | `false` |
| `PCSX2_PINE_SLOT` | `28011` — *(Windows)* PCSX2's PINE slot; see [Emulators](../using/emulators.md) |
| `RPCS3_IPC_SLOT` | `28012` — *(Windows)* RPCS3's IPC port |
| `RETROARCH_CMD_PORT` | `55355` — RetroArch's Network Command Port |
| `UBISOFT_ACHIEVEMENTS` | `true` — send [Ubisoft achievements and library](../using/ubisoft.md) to Home Assistant |

A switched-off platform is skipped completely — its registry and manifest scans never run at startup, and the poller doesn't check it each tick. Turning off everything you don't use makes the poll measurably cheaper.

Upgrading from a version without these keys keeps the same behavior: the `true` defaults above cover everything that used to be detected. `ENABLE_CUSTOM` is the one exception — it defaults to `false` for a fresh install, but a config that already has `CUSTOM_GAMES` rules switches it on automatically so those keep working.

## `CATALOG_URL`

Ubisoft's launcher log identifies games by numeric id, so Gaming Status Agent downloads a community-maintained id → name catalog. Point this at your own copy if you're running a fork, or if your network blocks `raw.githubusercontent.com`:

```json
"CATALOG_URL": "https://example.com/my-catalog.json"
```

Only `http://` and `https://` are accepted; anything else reverts to the default. The file is cached locally, so a fetch failure isn't fatal.

Catalog format — the top level groups games however you like:

```json
{
  "Assassin's Creed": { "720": "Assassin's Creed II" },
  "Far Cry":          { "370": "Far Cry 3" }
}
```

## `UBISOFT_OVERRIDES`

To fix or add a single Ubisoft game without touching the catalog:

```json
"UBISOFT_OVERRIDES": { "5678": "My Game Name" }
```

Overrides beat both the catalog and the registry.

## `POLL_INTERVAL`

How often the detector runs, in seconds. Default `5`. Lower reacts faster and costs more CPU.

## `CHECK_FOR_UPDATES`

`true` (default) checks GitHub once a day for a newer release; see [Updates](../using/updates.md). `false` turns the check off and removes the Home Assistant update entity. The tray's **Updates → Check for Updates Daily** item changes the same setting.

## `AUTO_INSTALL_UPDATES`

*(Windows exe)* `false` (default) waits for you to choose **Install Update**. `true` installs a new version as soon as it's found and no game is being tracked; see [Installing updates automatically](../using/updates.md#installing-updates-automatically). It needs `CHECK_FOR_UPDATES` on. The tray's **Updates → Automatically Install Updates** item changes the same setting.

## `ALLOW_DIAGNOSTICS`

`true` (default) lets Gaming Status Server's web UI ask for the Run Diagnostics report; see [Remote diagnostics](../troubleshooting.md#remote-diagnostics). `false` turns it off. The tray's **Allow Remote Diagnostics** item changes the same setting.

## `CUSTOM_GAMES`

The Custom Games rules. See [Custom Games](../using/custom-games.md#in-the-config-file).
