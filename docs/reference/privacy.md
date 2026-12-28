# Privacy

Everything stays between this PC and your broker (or the Gaming Status Server you paired with). Gaming Status Agent makes only four kinds of outbound internet request, and sends no telemetry:

- the connection to the Gaming Status Server you paired with, if you use one
- fetching the Ubisoft name catalog (while Ubisoft is tracked)
- the daily [update check](../using/updates.md), which downloads `versions.json` from GitHub and sends nothing but the agent's version. Switch it off with **Updates → Check for Updates Daily** in the tray menu.
- downloading the new `GamingStatusAgent.exe` from GitHub when you [install an update](../using/updates.md#installing-an-update)

Your MQTT password is encrypted at rest with Windows DPAPI, scoped to your Windows account on this machine. A config file copied to another PC won't decrypt, and you'll be asked to re-enter it. A Gaming Status Server device key is encrypted the same way; on another PC you'd need a new invite. TLS is available in Connection Settings and is off by default, matching the usual home-LAN setup.

These files are written next to the app and contain personal data. They're excluded by `.gitignore`; don't commit them:

```
gsa_config.json      broker, username, encrypted password, server address,
                     encrypted device key, gamertags
gsa_debug.log        what you played and when
gsa_diagnostics.txt  broker address, window titles, process list
gsa_ubi_ids.json     cached game-name catalog
gsa_ubi_icons.json   Ubisoft achievement icons already sent to the broker
gsa_update.json      when the update check last ran, and the newest version seen
```

With **Allow Remote Diagnostics** on, the Run Diagnostics report is sent when Gaming Status Server asks for it; see [Remote diagnostics](../troubleshooting.md#remote-diagnostics).

With Ubisoft achievements on, your Ubisoft game list and achievement unlocks (names, descriptions, unlock times, and icons) are published to your broker, directly or through the Gaming Status Server you paired with. They go nowhere else.
