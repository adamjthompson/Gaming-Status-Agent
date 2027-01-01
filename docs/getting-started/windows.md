# Install on Windows

Gaming Status Agent needs Windows 10 or later.

## From a Release

Download `GamingStatusAgent.exe` from the [Releases page](https://github.com/adamjthompson/Gaming-Status-Agent/releases/latest), put it in its own folder, and run it. It creates its config file next to itself. `%LOCALAPPDATA%\Programs\GamingStatusAgent` is a good choice: only your Windows account can change files there. Avoid a folder made at the top of `C:\` (or any folder other accounts can write to), since anyone who could edit the config there could point the agent at their own MQTT broker and collect your password. To check a download, compare its SHA-256 (`Get-FileHash GamingStatusAgent.exe` in PowerShell; capitalization doesn't matter) with the `sha256:` value GitHub shows next to the file on the release page.

## From Source

```
pip install -r windows/requirements.txt
python windows/gsa_tracker.py
```

The [setup wizard](setup-wizard.md) opens on the first run.
