# Connecting from Anywhere

To report while the Deck is away from home, connect through a [Gaming Status Server](https://adamjthompson.github.io/Gaming-Status-Server/) instead of your MQTT broker. You don't need the broker's address or password.

1. Ask the server's owner for an invite.
2. Under **Connection**, switch on **Use a Gaming Status Server**.
3. Paste the invite link into **Invite link** and select **Pair**. On the on-screen keyboard it can be easier to type the server's address there and the code (such as `ABCD-1234`) under **Code**.

![The Connection section with Use a Gaming Status Server on, before pairing](../images/steam-deck/connection-server.png){ width="330" }

The plugin connects straight away. If the server's owner approves new devices, the plugin shows "Paired. The server's owner must approve this device before it can report." Until the owner approves the Deck, the plugin tries again every 60 seconds.

The plugin uses your MQTT broker or the server, never both, and keeps your MQTT settings for switching back. Switching keeps the same device name, so the sensor and its history carry over. While paired, the device name can't change.

## Once Paired

![The Connection section after pairing with a server](../images/steam-deck/connection-paired.png){ width="330" }

To go back to your MQTT broker, switch off **Use a Gaming Status Server** and select **Save Settings**. The pairing is kept, so you can switch back to the server later without a new invite. **Forget Pairing** removes the pairing and goes back to MQTT. You'll need a new invite to use the server again.

Once paired, the invite field is labeled **New invite link**. To pair again, for example with a different server, paste a new invite there and select **Pair**. The new pairing replaces the old one.

**Address at home (optional)** is the server's address on your home network. The plugin tries it first, so reporting keeps working at home when the internet is down. Enter it and select **Save Settings**. An address without `http://` or `https://` is treated as `http://`. With an `http://` address, the Deck's pairing key crosses your home network unencrypted.

If the panel shows **Can't use a server** with "the websockets package isn't installed" (or "websockets … is too old"), the plugin's files are incomplete. Download `gaming-status-decky-<version>.zip` from the [Releases page](https://github.com/adamjthompson/Gaming-Status-Agent/releases/latest) and install it again. Your settings are kept.
