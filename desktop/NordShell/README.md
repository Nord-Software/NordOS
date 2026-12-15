# Nord Shell

Native desktop shell for NordOS.

## Run the development desktop

From the NordOS checkout, use the [Forge workflow](../../docs/DEVELOPMENT.md).

```bash
./forge update
./forge run
./forge run --gallery
```

Use one run command at a time. Save work and click **Close** in the Dock to
shut down before updating. A preview uses a disposable guest. The optional
test fixtures are only available in a preview.

```bash
./forge preview --gallery
./forge preview --with-test-apps
```

The session uses the isolated `nordtest` account without network access.
The persistent disk includes the source image's accounts and private files.
The original scripts still work from this folder. For a separate one-off
image, set both `NORD_VM_IMAGE` and a fresh `NORD_DESKTOP_DIR` and use
`./scripts/preview-dashboard --create-vm`. Use the same directory with
`./scripts/run-desktop`.

## Dashboard applications

The Dashboard opens from the mountain button. It refreshes the account through
`nord-user-api discover`. Changes to the system catalog revision or registrations
in Applications and Games trigger another query even if the Dashboard stays open
or the Dock is collapsed. The Shell only uses file events to request a refresh.
The User API validates the pointers and resolves `nord-user-api launch ID`.
Unavailable runtimes disable their tiles. The Dock and Dashboard share one
in-flight launch per registration. Documents and media are still previews.

## Dock windows

Nord Write is pinned by default. Its pin dims when the current account has no
usable registration. The pin uses registration `nord-write` for launch. Its
Wayland grouping hint is `org.nordos.write`. Other applications appear as
their windows open and disappear when the last one closes.

| Indicator | State |
|---|---|
| No mark | Closed |
| Filled dot | Starting or running in the background |
| Hollow dot | Minimized |
| Bar | Focused |
| Extra dot | More than one window |

Click to focus, minimize the focused window or restore it. Shift-click to cycle
through a group's windows. The Dashboard brings an existing Write window forward.
Version 5 of the private shell protocol uses per-window tokens on the trusted
Dock connection. Anonymous windows stay separate and closed tokens are retired.
The Shell falls back to the Write pin on a version 4 compositor.
