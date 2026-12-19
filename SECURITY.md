# Security policy

## Reporting a problem

Please report security problems privately, through GitHub: open the
[Security tab](https://github.com/adamjthompson/Gaming-Status-Agent/security)
and choose **Report a vulnerability**. Don't open a public issue, pull request,
or discussion for it.

Include what you found, how to reproduce it, which version you used, and
whether it's the Windows agent or the Linux agent. Reports are handled on a
best-effort basis. Once a fix is released, the advisory is published, with
credit to you unless you'd rather not.

## Supported versions

Only the latest release gets fixes. Update before reporting, if you can.

## What's in scope

- How the agent stores the MQTT password and the Gaming Status Server key.
- Updating: checking for, downloading, verifying, and installing new versions.
- The agent's connections to your MQTT broker and to a Gaming Status Server,
  including pairing with an invite.
- Anything a message from the broker or a server can make the agent do.
- The Windows exe and the release files.

Not in scope: problems in Home Assistant, your MQTT broker, or the game
launchers the agent reads, and anything that needs someone to already control
your user account.
