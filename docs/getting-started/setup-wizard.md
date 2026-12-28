# Setup Wizard

On first run on Windows, a short setup wizard walks you through three pages.

## 1. Connection Settings

Your MQTT broker's address and login, or an invite to a Gaming Status Server (see [Connecting from Anywhere](../using/connecting-from-anywhere.md)). The device name starts as your Windows account name and becomes the Home Assistant sensor.

![Step 1 of 3, Connect to Home Assistant, with the device name and MQTT broker filled in](../images/setup-1.png)

## 2. Platforms

Launchers found on this PC are already switched on. Steam and Xbox are marked if found but stay off (see [Platforms](../using/platforms.md#steam-and-xbox-are-off-by-default)).

![Step 2 of 3, Platforms, with the launchers found on this PC selected](../images/setup-2.png)

## 3. Gamertags

Optional, one per selected platform, plus a **Start Gaming Status Agent at login** option that is selected by default.

![Step 3 of 3, Gamertags, with a gamertag for each selected platform](../images/setup-3.png)

**Finish** writes `gsa_config.json` and puts a controller icon in your system tray. **Cancel** still saves the detected platforms and anything already entered, so the wizard runs only once; every setting stays editable from the tray menu.
