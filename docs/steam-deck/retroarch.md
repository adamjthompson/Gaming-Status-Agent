# RetroArch

1. Open RetroArch. From Game Mode, start it from your library, or launch any RetroArch game and open its menu.
2. Go to **Settings → Network**, switch on **Network Commands**, and leave **Network Command Port** at **55355**.
3. Go to **Main Menu → Configuration File → Save Current Configuration**, then quit RetroArch so it starts listening next time.
4. In the plugin, switch on **RetroArch** under **Platforms** and select **Save Settings**.

Each copy of RetroArch has its own settings, so do this in the one you launch games with: EmuDeck uses the Flatpak, and the Steam version is separate. If you change the port, set `RETROARCH_CMD_PORT` in `gsa_config.json` to match. **Run Diagnostics** shows RetroArch's answer.
