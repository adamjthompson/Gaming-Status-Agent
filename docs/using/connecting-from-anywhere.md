# Connecting from Anywhere

At home, the agent talks straight to your MQTT broker. A computer that leaves the house, such as a laptop, can report through a [Gaming Status Server](https://adamjthompson.github.io/Gaming-Status-Server/) instead. The server is a Home Assistant app that devices reach over HTTPS, usually through a Cloudflare Tunnel, so it works even when your internet connection has no public address (CGNAT). You don't need the broker's address or password.

1. Ask the server's owner for an invite. They create it in the server's web UI.
2. In **Connection Settings**, select **Connect through a Gaming Status Server (works anywhere)**, then choose **Pair with Invite...**.
3. Paste the invite link, or enter the server's address and the code, and choose **Pair**. An invite works once.
4. Choose **Save & Apply**. The agent connects, and the sensor appears in Home Assistant just as it does over MQTT.

![The Pair with a Gaming Status Server window, with an invite link pasted in](../images/pair.png)

The server's owner may need to approve a new device before it can report. Pairing tells you when that's the case. Until the owner approves it, the agent tries again every 60 seconds, and **Run Diagnostics** shows "Waiting for the Server's owner to approve this device."

The Linux agent has the same **Connection Settings** window. Without a tray, pair from the command line instead (see [Linux](../getting-started/linux.md#connecting-through-a-gaming-status-server)). On a Steam Deck, the [Gaming Status plugin](https://adamjthompson.github.io/Gaming-Status-Decky/connecting-from-anywhere/) pairs from its panel.

## One Connection at a Time

The agent uses your MQTT broker or the server, never both. Switching keeps the same device name, so the sensor, its player in Gaming Status, and its history carry over. Your MQTT settings are kept, so switching back is a matter of selecting the other option. The agent doesn't switch between the two on its own.

![Connection Settings, paired with a Gaming Status Server](../images/connection-server.png)

## Address at Home

*(Optional)* If the server is on your home network, enter its local address too, for example `http://192.168.1.24:8765`. The agent tries it first and uses the public address when it can't reach it, so it keeps reporting through an internet outage at home. While away, it checks every few minutes whether it's home again. A local `http://` address isn't encrypted, so the agent's device key crosses your home network in the clear, as an MQTT password does without TLS.

!!! warning "Computers that travel"
    The agent also tries this address on other networks. If it starts with `http://`, a device on that network that uses the same address could receive the agent's device key, and then report games as this computer. For a laptop or a handheld that you take with you, use an `https://` address or leave **Address at Home** empty. If you think a key was exposed, revoke the device in the Server's web UI and pair it again.

## Forget Pairing

**Forget Pairing** removes the device key from this computer. The server's owner can also revoke the device at any time. Either way, you'll need a new invite to connect through the server again.

## Device Names

Don't pair two computers under the same device name, and don't use a device name that another computer already reports under over MQTT. They would share one sensor and overwrite each other.
