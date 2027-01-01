# Custom Games

Match games Gaming Status Agent doesn't detect on its own, by executable or window title. A rule can also give a proper name to a game that's detected under the wrong one, such as an emulated game named after its emulator.

1. Switch on **Custom** under [Platforms](platforms.md). **Custom Games** then appears in the tray menu.
2. Open **Custom Games** and select **Add Game**.
3. Enter the game's title and what to match, then select **Save Game**.

![The Custom Games window, listing two rules](../images/custom-games.png)

![Add Custom Game, with a title, match method, target value, and match rule](../images/add-custom-game.png)

| Field | What to enter |
|---|---|
| **Game Title** | The name to report |
| **Match Method** | **Executable (.exe)** to match a running program, or **Window Title** to match a visible window. On Linux, **Process Name** takes the place of **Executable (.exe)** |
| **Target Value** | The program's file name, such as `game.exe`, or the window's title. Capitalization doesn't matter |
| **Window Match Rule** | For **Window Title** only: **Starts With**, **Exact Match**, or **Contains** |

To change a rule, select it and then **Edit Selected**, or double-click it. To delete one, select it and then **Remove Selected**.

Window-title rules skip web browser and Discord windows, so a page about a game doesn't count as playing it.

On Linux, window-title rules need an X11 session. See [What It Detects](../getting-started/linux.md#what-it-detects).

## In the Config File

The rules are kept as `CUSTOM_GAMES` in [the config file](../reference/config-file.md), with `ENABLE_CUSTOM` to switch them on. Edit them there on a Steam Deck, or on Linux without a tray icon:

```json
"CUSTOM_GAMES": [
  {"title": "Celeste", "type": "Process Name", "target": "Celeste.exe"},
  {"title": "Stardew Valley", "type": "Window Title", "target": "Stardew Valley", "match": "Starts With"}
]
```

On Windows, the first rule's `type` is `Executable (.exe)`. The Linux and Steam Deck versions accept either.
