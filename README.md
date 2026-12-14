# Nord Shell

Native desktop shell for NordOS.

## Dashboard applications

Opening the Dashboard refreshes the current account's applications through
`/usr/bin/nord-user-api discover`. Choose a tile or search for a single
application and press Enter. Unavailable runtimes disable their tiles.
While open, the Dashboard queries the User API again when NordOS publishes
a catalog revision. Reopening also refreshes the list on older images.

The shell passes only the registered ID to `nord-user-api launch`. The User
API checks registration and owns the application session. The shell tracks
each request asynchronously and suppresses repeat launches of the same ID
until the request exits. The pinned dock indicators, documents, music and
videos are still previews.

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

The launcher expects a sibling NordOS checkout, its configured SDK with
NordToolkit, QEMU with GTK, Ninja, CMake and debugfs. It reads the kernel
and `thor-installation-vm.path` from the NordOS build tree (default
`~/Development/Builds/NordOS`). Override the tree with `NORD_BUILD_ROOT` or
choose a compatible unpartitioned Thor development image with `NORD_VM_IMAGE`.
KVM and VirGL are used when available. Software rendering can be slow.

By default the preview uses `../NordOS/build/session-authorization.tar`. If
absent, it calls NordOS's `stage-authorization` with the sibling NordCompositor,
NordHeimdall and NordThor checkouts. Set `NORD_SESSION_UPDATE` to select an
existing session archive.
