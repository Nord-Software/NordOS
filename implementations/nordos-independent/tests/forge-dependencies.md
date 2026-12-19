# Two-boot native dependency trial

Run the command on the Fedora host with the saved Btrfs trial shut down.
The primary desktop can stay open when the trial root is separate.

```bash
(
    set -Eeuo pipefail
    cd "$HOME/Development"
    trial="$(cat VMs/NordOS/appspace-forge.path)"
    test -n "$trial" && test -L "$trial/current" || exit 1
    NORD_VM_ROOT="$trial" ./forge test-dependencies
)
```

Forge locks the selected VM root. It reads the paired images, flattens the
qcow2 chain into a private raw disk and copies the Btrfs volume. QEMU boots
only the copies. No generation is promoted. Both copies are discarded on
exit. The command requires the existing x86_64 Buildroot toolchain, a Btrfs
desktop generation, QEMU, e2fsprogs, OpenSSL and btrfs-progs on the host.

## What the test proves

* Forge builds three command-line apps and two releases of one shared library
  with the same filename. A one-use Ed25519 key signs the packages on Fedora.
  The private key is deleted before the first boot.
* Inside NordOS, an unprivileged worker runs the current development code
  for Heimdall, Thor, the User API and the Kernel API. The store and bundles
  live on Btrfs under a fresh directory in Application Space. A temporary
  bind mount places the test home on the separate User Space filesystem.
* Editor installs version 1. Its library input and staging directory are removed
  before Viewer requests version 1 with no supplied library. Next installs
  version 2. The test checks the approved package digests and the three
  non-executable pointers.
* A confined session launches every app. Each must load its private library
  in /app, observe the expected return value and write a marker in /data.
  Linux FIEMAP must report a common shared extent at the same offset for
  the two version 1 libraries and the retained object, all with separate inodes.
* On reboot the transfer disk contains the harness and expected digests only.
  A different kernel boot ID and the same Btrfs UUID are required. The second
  boot verifies signed objects, app data, publications, loader behavior and
  sharing again. A final edit to the disposable editor's library must invalidate
  that publication while leaving the viewer and the stored bytes intact.
* Forge requires a fresh completion marker from both boots and a read-only
  Btrfs check. A missing confirmation, failed launch or failed extent check
  fails the trial.

## Scope

These are development installations in a private test catalog. The worker uses
the test account as the trusted owner for that process only, as in Heimdall's
development integration tests. The signing key only covers the fixture names.
No system publisher policy, administrator credential, real account home,
protected system installer, or regular dashboard is used to register the probes.
This trial does not measure total physical disk savings or test garbage collection.
