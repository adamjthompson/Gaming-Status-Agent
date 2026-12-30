# Releasing

Each app's version lives in **one place**: `GSA_VERSION` in `windows/gsa_tracker.py` and `linux/gsa_linux.py`, and `version` in `decky/package.json` for the Steam Deck plugin.

```python
GSA_VERSION = "1.1.0"
```

`build.bat` regenerates `version_info.txt` from it on every build, so the number Windows shows in Task Manager can't drift from the one the app reports in its diagnostics and log. Don't edit `version_info.txt` by hand (it says so at the top). To regenerate without building: `python make_version_info.py`.

Use three numbers, `MAJOR.MINOR.PATCH`:

| Bump | When |
|---|---|
| **PATCH** — `1.0.0` → `1.0.1` | Detection fixes, a launcher's executable name changed, log-string corrections |
| **MINOR** — `1.0.0` → `1.1.0` | A new launcher, a new tray option, a new config key |
| **MAJOR** — `1.0.0` → `2.0.0` | Existing configs or Home Assistant sensors need changing to keep working |

Windows requires four numeric fields, so `1.1.0` is written into the exe as `1.1.0.0`. Suffixes like `1.1.0-beta` are rejected by the generator rather than silently producing a broken resource.

Releases are numbered by date, separately from the app versions: `2026.10.1` is the first release of October 2026, `2026.10.2` the second. Bump `GSA_VERSION` in `windows/gsa_tracker.py` and `linux/gsa_linux.py` for whichever agents changed; the release notes list every version.

The Steam Deck plugin ships the Linux agent's files, so **a change to the Linux agent needs a new plugin version too**. Deck users are only told about an update when that version goes up. Check it before tagging:

```
python scripts/check_decky_version.py
```

The release workflow runs the same check, and publishes nothing if it fails. It doesn't look at the panel's npm packages: after updating one that changes the panel, raise the version by hand.

A release then looks like:

1. Bump the versions that changed, and commit.
2. Tag and push: `git tag 2026.10.2 && git push origin 2026.10.2`. Creating the release from the GitHub Releases page with a new tag works too.

The **Release** workflow (`.github/workflows/release.yml`) then builds the exe on a Windows runner and attaches it to the release, along with a `gaming-status-agent-linux-<version>.zip` of the Linux agent, named with the Linux agent's own version, and the Steam Deck plugin as `gaming-status-decky-<version>.zip`. Watch it under the repository's **Actions** tab; it takes a few minutes. A release created from the Releases page keeps the notes you wrote; one created by pushing a tag gets generated notes headed with all three app versions. To rebuild an existing release, run the workflow by hand from the Actions tab and give it the tag. For 2026.12.11 or earlier, which didn't include the Steam Deck plugin, also choose that tag under **Use workflow from**.

The workflow also attaches `versions.json`, which records the tag, all three app versions, and the Windows exe's size and SHA-256. The agents' [daily update check](../using/updates.md) reads it from the latest release, so a release without it is invisible to them, and the Windows agent installs an update only if the exe matches it. It's written from the exe the same run builds, so a rebuild replaces both together. Every release made by the workflow includes it; don't remove it from a release by hand. Agents compare their own platform's version, so a release that only bumps the Linux agent and the plugin doesn't prompt Windows users to update.

It also attaches `GamingStatusAgent-third-party-licenses.txt`, the license notices for everything bundled inside the exe (see [License](https://github.com/adamjthompson/Gaming-Status-Agent#license)).

A tag with a letter at the end, such as `2026.12.11a`, makes a pre-release. The update check skips those, so nobody gets one automatically.

Last, the workflow signs a record that it built the exe, the Linux archive, and the Steam Deck plugin. Anyone can check a download with the GitHub CLI:

```
gh attestation verify GamingStatusAgent.exe --repo adamjthompson/Gaming-Status-Agent
```

Exes are never committed to the repository (`*.exe` is gitignored). Use `build.bat` for local testing; releases come from the workflow.

Anyone sending a bug report will be quoting that version back to you: the diagnostics report is headed `Gaming Status Agent 1.1.0 diagnostics`, and `gsa_debug.log` opens each run with `=== GAMING STATUS AGENT 1.1.0 LAUNCHED ===`.
