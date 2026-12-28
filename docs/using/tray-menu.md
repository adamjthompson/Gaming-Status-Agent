# The Tray Menu

Right-click the controller icon in your system tray.

![The tray menu](../images/tray-menu.png)

| Item | What it does |
|---|---|
| **Connection Settings** | The device name, how to reach Home Assistant (your MQTT broker's address, port, credentials, and TLS, or a Gaming Status Server pairing), and the poll rate |
| **Platforms** | Which stores to track — Steam and Xbox start switched off |
| **Gamertags** | Your gamertag per store — shown as the sensor's `Profile Name`. Lists only the platforms you're tracking. The Ubisoft one is also sent with the Ubisoft library (when **Send Ubisoft achievements and library to Home Assistant** is on), because Ubisoft Connect doesn't keep the account name on the PC |
| **Custom Games** | Match games Gaming Status Agent doesn't detect on its own, by executable or window title. Appears once **Custom** is switched on under Platforms |
| **Start Gaming Status Agent at Login** | Starts the agent when you sign in. On by default |
| **Updates** | Your version, update settings, and installing a new version. See [The Updates menu](updates.md#the-updates-menu) |
| **Run Diagnostics** | Shows exactly what Gaming Status Agent currently sees and why. Start here when something looks wrong |
| **Allow Remote Diagnostics** | Lets Gaming Status Server's web UI ask for the same report. On by default. See [Remote diagnostics](../troubleshooting.md#remote-diagnostics) |
| **Force Offline** | Immediately publish Offline, whatever detection thinks |
| **Quit** | Publishes Offline, then exits |

## Connection Settings

![Connection Settings, connected to an MQTT broker](../images/connection-mqtt.png)

To report through a Gaming Status Server instead, see [Connecting from Anywhere](connecting-from-anywhere.md).

## Gamertags

![The Gamertags window, with a field for each tracked platform](../images/gamertags.png)
