# Steam Deck

**Gaming Status for Decky** is a [Decky Loader](https://decky.xyz) plugin that reports what you're playing on your Steam Deck to Home Assistant over MQTT, or from anywhere through a [Gaming Status Server](https://adamjthompson.github.io/Gaming-Status-Server/), for the [Gaming Status](https://adamjthompson.github.io/Gaming-Status/) integration.

It runs the same detection as the [Linux agent](../getting-started/linux.md), in Game Mode and Desktop Mode, and publishes the same sensor in the same format. Home Assistant discovers it automatically, and Gaming Status treats it like any other copy of the Agent. Settings live in the Quick Access Menu (the **...** button) instead of a tray icon.

![The Status section, showing the game being played and the connection](../images/steam-deck/status.png){ width="330" }

!!! note
    The pictures in this section are previews made from the plugin's own panel, with made-up settings. The text and settings are the same on a Steam Deck, but Steam's styling looks a little different.

## Start Here

1. [Install the plugin](install.md).
2. [Set it up](set-up.md) with your MQTT broker, or [connect through a Gaming Status Server](connecting-from-anywhere.md).
3. In Gaming Status, [add the sensor to a player](https://adamjthompson.github.io/Gaming-Status/configuration/manage-players/).
