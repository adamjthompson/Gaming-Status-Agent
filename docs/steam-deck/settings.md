# Settings and Diagnostics

Settings are kept in `gsa_config.json` in Decky's settings folder for the plugin, usually `~/homebrew/settings/gaming-status/` (the **Config** line of **Run Diagnostics** shows the exact path), in the same format as the Agent's. Only your user can read the file. The MQTT password and the Gaming Status Server pairing key are kept there, because Game Mode has no desktop keyring. The panel never shows the password or the key. To keep the saved MQTT password, leave **Password** blank. To delete it, select **Remove Saved Password**. If you change the broker address and leave **Password** blank, the saved password is removed rather than sent to the new broker, so enter the password again.

Custom-game rules aren't in the panel yet. To add some, edit `CUSTOM_GAMES` in that file as described in [the Agent's documentation](../using/custom-games.md#in-the-config-file), switch on **Custom**, and select **Save Settings** (or restart the plugin).

The log is `gsa_debug.log` in the matching logs folder, usually `~/homebrew/logs/gaming-status/`.

## Remote Diagnostics

With **Allow remote diagnostics** on (the default), Gaming Status Server 0.8.0 or later can ask for the same report as **Run Diagnostics**, from its web UI. The report shows the plugin's settings without the MQTT password or the Server pairing key, the launchers and games it found, and running launcher processes. It's sent to your broker, or the Server you paired with, and isn't kept there. To stop it being sent, deselect **Allow remote diagnostics** under **Updates & Diagnostics**, then select **Save Settings**.

![The Updates & Diagnostics section, with both settings on](../images/steam-deck/updates.png){ width="330" }
