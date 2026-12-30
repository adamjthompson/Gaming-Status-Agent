# Set Up

Open the Quick Access Menu, then **Gaming Status**:

1. Under **Connection**, enter your MQTT broker's address and login, or pair with a Gaming Status Server (see [Connecting from Anywhere](connecting-from-anywhere.md)). The **Device name** starts as `Steam Deck` and becomes the Home Assistant sensor (`sensor.gsa_steam_deck`). For MQTT, switch on **TLS** if your broker uses it (usually port 8883). **CA certificate** then appears: the path on the Deck to your broker's CA certificate. Leave it blank to use the system's certificates. **Poll interval (seconds)** is how often the plugin checks what's running. The default is 5.
2. Under **Platforms**, switch on the ones you use.
3. Optionally, add **Gamertags**.
4. Select **Save Settings**. The status at the top shows whether it connected.

**Run Diagnostics** shows what the plugin sees right now and why. Start there when something looks wrong. **Force Offline** publishes Offline straight away.

If the Deck goes to sleep, the broker (or the Gaming Status Server) publishes Offline for it about a minute and a half later. Disabling or uninstalling the plugin publishes Offline immediately.

## The Panel

**Connection**, with an MQTT broker:

![The Connection section with an MQTT broker](../images/steam-deck/connection-mqtt.png){ width="330" }

**Gamertags:**

![The Gamertags section, with fields for Steam, Epic, and GOG](../images/steam-deck/gamertags.png){ width="330" }

## Don't Run Two Copies on One Deck

If you also installed the desktop Agent on this Deck (its tray icon or its systemd service), remove it or give it a different device name. Two copies with the same device name share one sensor, and the idle one keeps overwriting the other.

To count the Deck and your PC as one player, add both Agent sensors (for example `sensor.gsa_steam_deck` and `sensor.gsa_gaming_pc`) to that player under **Gaming Status Agent Sensors** in Gaming Status. Playtime, history, and achievements from both then go to the same place.
