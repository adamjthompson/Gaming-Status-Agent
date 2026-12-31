# The Sensor

Gaming Status Agent publishes one sensor, `sensor.gsa_<device name>`, whose state is the game title. Attributes:

| Attribute | Example |
|---|---|
| `Game Title` | `Borderlands 2` |
| `Launcher` | `Epic` |
| `Profile Name` | Your gamertag for that store, or the device name if unset |
| `Start Time` | `2026-09-21 14:09:40` |
| `End Time` | Set when a session ends |
| `Machine` | The computer's name, e.g. `GAMING-PC` |
| `OS` | `Windows` or `Linux` |
| `Epic Sandbox ID` | The running Epic game's catalog ID, e.g. `9773aa1aa54f4f7b80e44bef04986cea`, or `None` (always `None` for a game from Heroic). Gaming Status uses it to find the game's Epic achievements exactly |
| `GOG Game ID` | The running GOG game's product ID, e.g. `1207658995`, or `None`. Gaming Status uses it to find the game's GOG achievements exactly |
| `Console` | The system an emulator is running the game for, e.g. `Super Nintendo` for RetroArch or `PlayStation 2` for PCSX2, or `None` when there isn't one or it isn't known |
| `Ubisoft Game ID` | *(Windows)* The running Ubisoft game's ID, e.g. `1713`, or `None` |
| `Ubisoft Topic` | *(Windows)* Where the Ubisoft achievements and library are published (see [Ubisoft achievements](../using/ubisoft.md)), or `None` when that's switched off |
| `Agent` | Which agent sent it: `windows`, `linux`, or `decky` |
| `Agent Version` | That agent's version, e.g. `1.7.3` |
| `Agent Status` | `Running` while Gaming Status Agent is running, or `Stopped` once it has quit or lost its connection. The state is `Offline` in both cases, so this tells them apart. Gaming Status Server uses it to show which Agents in its MQTT Broker list are online |

If the PC loses power or drops off the network, the broker publishes `Offline` on Gaming Status Agent's behalf via its Last Will, with `Agent Status` set to `Stopped`, so the sensor never sticks on a game you stopped playing hours ago. Through a Gaming Status Server, the agent gives the server the same Last Will when it connects, and the server publishes it when the connection drops.
