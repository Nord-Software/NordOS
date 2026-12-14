# Nord Shell

Native desktop shell for NordOS.

## Nord Write in the Dock

Nord Write is pinned by default. Click the document icon on the left to
launch it, bring it forward, minimize the focused window or restore it.
The icon stays in place after the last window closes. It dims when the
account has no usable registration.

| Indicator | State |
| --- | --- |
| No mark | Closed |
| Filled dot | Starting or running in the background |
| Hollow dot | Minimized |
| Bar | Focused |

The Dock and Dashboard share the same User API catalog and launch requests.
The registration ID is `nord-write`. The compositor groups task windows by
the Wayland app ID `org.nordos.write` and reports changes over the private
shell connection. Window IDs never select an executable. Selecting Write in
the Dashboard brings an existing window forward even when minimized.

## Dashboard applications

Opening the Dashboard refreshes the current account's applications through
`/usr/bin/nord-user-api discover`. Choose a tile or search for a single
application and press Enter. Unavailable runtimes disable their tiles.
The Dock queries the User API again when NordOS publishes a catalog revision,
even while the Dashboard is closed.

The shell passes only the registered ID to `nord-user-api launch`. The User
API checks registration and owns the application session. The shell tracks
each request asynchronously and suppresses repeat launches of the same ID
until the request exits. Browser, Gallery and Spaces in the Dock and the
document and media sections in the Dashboard are still previews.

## Try it in the development VM

Run from this checkout on the Fedora development host.

```bash
./scripts/preview-dashboard
```

Add `--gallery` to start the Toolkit Gallery alongside the desktop. The
launcher builds with the independent SDK and `BUILD_TESTING=ON`, runs
`application-catalog-test` as `nordtest` in the guest, then starts the
isolated session. Look for `PASS: Dashboard application discovery and launch`
in the terminal. The guest has no network. Closing QEMU discards all changes,
including documents saved during the preview.

Use sibling NordOS, NordCompositor and NordToolkit checkouts with the
independent SDK, QEMU with GTK, Ninja, CMake and debugfs. The preview builds
the matching shell protocol (version 4), Toolkit and compositor into
`build/preview`. The first build can take several minutes. It looks for
pinned Skia sources in NordToolkit, then under `~/Development/NordToolkit`.
Set `SKIA_SOURCE_DIR` to use a separate checkout.

The launcher reads the kernel
and `thor-installation-vm.path` from the NordOS build tree (default
`~/Development/Builds/NordOS`). Override the tree with `NORD_BUILD_ROOT` or
choose a compatible unpartitioned Thor development image with `NORD_VM_IMAGE`.
KVM and VirGL are used when available. Software rendering can be slow.

By default the preview uses `../NordOS/build/session-authorization.tar`. If
absent, it calls NordOS's `stage-authorization` with the sibling NordCompositor,
NordHeimdall and NordThor checkouts. Set `NORD_SESSION_UPDATE` to select an
existing session archive.
