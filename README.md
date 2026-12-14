# Nord Shell

Native desktop shell for NordOS.

## Run the development desktop

Run these commands from NordShell on the Fedora development host. Create a
persistent VM once, then launch it as often as needed.

```bash
./scripts/preview-dashboard --create-vm
./scripts/run-desktop
```

Use `./scripts/run-desktop --gallery` to open the Toolkit Gallery alongside
the Shell. Save your work and click **Close** at the bottom of the Dock to
shut down. Wait for QEMU to exit. The desktop runs as the development account
`nordtest` in an isolated session with no network.

The builder flattens a **copy** of the Thor installation VM and starts it once
to install the desktop and run the catalog and Dock tests. It exports the
standalone disk, kernel and a build record to `build/desktop`. The disk includes
the source image's accounts and data. Keep it private. The builder refuses to
overwrite an existing directory. Launching the VM leaves the installed version
in place. To try new changes without affecting saved documents, run a preview
or set `NORD_DESKTOP_DIR` to a different directory for both creation and launch.

### Disposable previews

```bash
./scripts/preview-dashboard
./scripts/preview-dashboard --gallery
./scripts/preview-dashboard --with-test-apps
```

Each preview rebuilds from the current checkouts. Closing the preview discards
all changes, including documents. The default desktop retires the two known
Thor installation fixtures through the package lifecycle API after verifying
their receipts and package digests. User files remain intact. Use
`--with-test-apps` to keep those packages active for installation tests.
The Gallery is an optional developer tool. Its examples stay in the Gallery.

### Build inputs

Use sibling NordOS, NordCompositor, NordToolkit, NordHeimdall and NordThor
checkouts with the independent SDK, QEMU with GTK, Ninja, CMake and debugfs.
The preview and VM builder both run the same Forge build as the independent
SDK. To check pinned sources or build without booting, run

```bash
forge=../NordOS/implementations/nordos-independent/forge/forge
"$forge" check
"$forge" build
```

Forge checks the shell protocol and stages the Toolkit used by both the
compositor and Shell under `NordOS/build/independent/sdk`. Use `NORD_FORGE_ROOT`
to change the build directory for both Forge and `nord-dev`.
Each build stages the session from these checkouts.
Set `NORD_SESSION_UPDATE` only to use a compatible session archive that supports
`--exit-with-shell`. The build uses pinned Skia sources under NordToolkit or
`~/Development/NordToolkit`. Set `SKIA_SOURCE_DIR` for a separate checkout.

The launcher reads the kernel and `thor-installation-vm.path` from the NordOS
build tree (default `~/Development/Builds/NordOS`). Override the tree with
`NORD_BUILD_ROOT` or choose a compatible unpartitioned Thor test image with
`NORD_VM_IMAGE`. KVM and VirGL are used when available. Software rendering can
be slow. This workflow updates the desktop on an existing foundation image.
A full Buildroot rebuild is separate.

To update an existing desktop, shut it down first. These commands preserve
the original disk and build a separate copy with the same accounts and files.

```bash
NORD_VM_IMAGE="$PWD/build/desktop/nordos.qcow2" \
NORD_DESKTOP_DIR="$PWD/build/desktop-next" ./scripts/preview-dashboard --create-vm
NORD_DESKTOP_DIR="$PWD/build/desktop-next" ./scripts/run-desktop
```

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
