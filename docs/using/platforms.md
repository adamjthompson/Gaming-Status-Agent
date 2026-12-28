# Platforms

Right-click the tray icon and pick **Platforms** to switch any source on or off. Turning one off stops it being detected immediately on **Save & Apply** — no restart needed.

![The Platforms window, with a checkbox for each platform](../images/platforms.png)

## Steam and Xbox are off by default

Both have an official Home Assistant integration of their own ([Steam](https://www.home-assistant.io/integrations/steam_online/), [Xbox](https://www.home-assistant.io/integrations/xbox/)) that reads your status from the vendor's API. Those are authoritative, cover console and remote play, and keep working when this PC is switched off, so Gaming Status Agent does not switch itself on alongside them without being asked.

Turn them on in **Platforms** if you want one sensor covering all PC play, or if you'd rather not connect an API key and a public profile. If you run both, expect two entities reporting the same session.

While Steam is off, anything launched through Steam is ignored, Playnite-launched Steam games included. A **Custom Games** rule still overrides that, because it's deliberate configuration rather than automatic detection.

## Riot Games, HoYoverse, Minecraft, Roblox, and Rockstar Games are opt-in

These are matched by fixed executable names rather than a launcher's own records, so they stay off until you switch them on under **Platforms**. Once HoYoverse is on, a Custom Games rule for `genshinimpact.exe` is no longer needed.

## Emulators are opt-in

Each emulator has its own checkbox and is off until you select it. RetroArch, PCSX2, and RPCS3 also need a setting turned on in the emulator. See [Emulators](emulators.md).

## What Playnite does and doesn't cover

Playnite hands most store games off to their own client, so those report under that store. Playnite gets the credit only where it genuinely owns the process (emulated and manually added games) and those are named from the window title, which for emulators is often the emulator rather than the ROM. If the emulator is on the [Emulators](emulators.md) page, switch it on to get the game's name. Otherwise, use a [Custom Games](custom-games.md) rule.

If Playnite is set to close itself when a game starts, the process chain breaks and the game can't be attributed to it.
