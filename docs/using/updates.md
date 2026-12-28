# Updates

Once a day, Gaming Status Agent checks GitHub for a newer release. When it finds one, it lets you know three ways:

- a desktop notification, once per new version
- an item in the tray's [Updates menu](#the-updates-menu): **Install Update x.y.z** on the Windows exe, or otherwise **Download Update x.y.z**
- an update entity in Home Assistant, `update.gsa_<device name>`, on the same device as the sensor. Home Assistant lists it under **Settings → Updates** with a link to the release, and, for the Windows exe, an **Install** button (see below).

Nothing is installed until you ask, unless you turn on [automatic installs](#installing-updates-automatically). The check itself fetches one small file, `versions.json`, from the latest release. It sends nothing about you; the only thing it identifies is the agent's own version, in the User-Agent header. Pre-releases are never offered.

To turn it off, deselect **Updates → Check for Updates Daily** in the tray menu, or set [`CHECK_FOR_UPDATES`](../reference/config-file.md#check_for_updates) to `false`. Turning it off also removes the update entity from Home Assistant. The time of the last check is kept in `gsa_update.json`, so restarting the agent doesn't trigger an extra check, and a version you've already been told about isn't announced again.

## The Updates menu

![The Updates menu, with Check Now, Check for Updates Daily, and Automatically Install Updates](../images/tray-updates.png)

| Item | What it does |
|---|---|
| **Version x.y.z** | Grayed out. Your version, and whether a newer one is available or it's up to date |
| **Install Update x.y.z** | *(Windows exe)* Installs the newer version. See [Installing an update](#installing-an-update) |
| **Download Update x.y.z** | Opens the release page, where installing from the app isn't available (Linux, running from source, or a folder the agent can't write to) |
| **Check Now** | Checks straight away, even with daily checks off, and tells you what it found |
| **Check for Updates Daily** | The once-a-day check (on by default). Turning it off also removes the update entity from Home Assistant |
| **Automatically Install Updates** | *(Windows exe)* Installs new versions without asking (off by default). Needs **Check for Updates Daily** on. See [below](#installing-updates-automatically) |

Only one of **Install Update** and **Download Update** appears, and only while a newer version is known.

## Installing an update

The Windows exe can update itself, with no installer. Choose **Updates → Install Update x.y.z** in the tray menu, or select **Install** on the update entity in Home Assistant. Gaming Status Agent then:

1. downloads the new `GamingStatusAgent.exe` from the release into its own folder, as `GamingStatusAgent.exe.new`
2. checks that it matches the size and SHA-256 recorded in the release's `versions.json`, and discards it if not
3. publishes Offline, renames itself to `GamingStatusAgent.exe.old`, puts the new exe in its place, and starts it

The path doesn't change, so your settings (`gsa_config.json`, next to the exe) and **Start Gaming Status Agent at Login** carry on as before. The new version deletes `GamingStatusAgent.exe.old` a minute after it starts. If anything goes wrong before that, the old exe is put back and the agent keeps running, and you're offered the release page instead. If the new version won't start at all, delete `GamingStatusAgent.exe` and rename `GamingStatusAgent.exe.old` back to it.

From the tray, it asks first. A game you're playing at that moment shows up as a new session after the restart. From Home Assistant there's nobody to ask, so it waits until no game is being tracked. Meanwhile the update's details in Home Assistant say that it installs when the current game ends, and it shows as in progress only once the download starts. To install without waiting, choose **Updates → Install Update x.y.z** in the tray menu.

If the PC is turned off or the agent is closed while it waits, the request is dropped. Select **Install** again once the agent is running.

## Installing updates automatically

Select **Updates → Automatically Install Updates** (or set [`AUTO_INSTALL_UPDATES`](../reference/config-file.md#auto_install_updates) to `true`), and a new version is installed as soon as the daily check finds it, the same way as an install from Home Assistant: it waits until no game is being tracked, then updates and restarts. A notification says so once the new version is running. Turning it on with an update already waiting installs that one.

If an automatic install fails, a notification says why, and it isn't tried again until the agent restarts; **Install Update** still works in the meantime. It's off by default, and only offered where the exe can update itself.

Installing needs a folder your Windows account can write to, such as the recommended `%LOCALAPPDATA%\Programs\GamingStatusAgent`. In a folder it can't write to (Program Files, say), the Install options don't appear; **Run Diagnostics** says why under Updates. Running from source, update with git instead.

The SHA-256 check guards against a corrupted or swapped download. It can't protect against someone who has taken over the GitHub repository, since they could change both the exe and `versions.json`; the exe isn't code-signed. The Home Assistant **Install** button can be triggered by anything that can publish to your MQTT broker, but it can only ever install the latest official release, after the same checks.
