# Updates

Decky Loader doesn't update plugins installed from a zip. To update, download the new `gaming-status-decky-<version>.zip` from the [Releases page](https://github.com/adamjthompson/Gaming-Status-Agent/releases/latest) and install it the same way. Your settings are kept.

From 0.3.4, the plugin checks GitHub once a day for a newer version. The plugin is released together with the Windows and Linux agents but has its own version, so a release that doesn't change it isn't announced. It downloads only that release's small `versions.json`, and sends nothing but the plugin's version. When there's a new version:

- a notification shows on the Steam Deck, once for each version
- the panel says **Update x.y.z available**
- Home Assistant shows it in **Settings → Updates**, with a link to the release and no Install button. Through a Gaming Status Server, that needs Server 0.8.0 or later.

To turn the check off, deselect **Check for updates daily** under **Updates & Diagnostics**, then select **Save Settings**. That also removes the update entity from Home Assistant. Updating from 0.3.3 or earlier switches the check on once.

## Updating from 0.4.0 or Earlier

Up to 0.4.0, the plugin was a separate project called Gaming Status for Decky, released from its own repository, [Gaming-Status-Decky](https://github.com/adamjthompson/Gaming-Status-Decky). Version 0.5.0 is the same in both places. Once it's installed, the plugin looks for updates here. Your settings, Gaming Status Server pairing, and sensor carry over.

![The Updates & Diagnostics section, with both settings on](../images/steam-deck/updates.png){ width="330" }
