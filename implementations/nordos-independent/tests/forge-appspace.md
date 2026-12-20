# Forge storage trials

The first migration is explicit. A desktop generation then consists of the
root qcow2, its own raw Btrfs volume, the kernel and build-info.txt. Keep them
together. Do not attach copies from the same lineage to one guest, as their
filesystem UUIDs match. The UUID check catches missing and unrelated volumes.
It cannot distinguish an older clone of the same filesystem. Use Forge to
switch whole directories. The root stays on ext4. User Space stays on
that disk until a migration is requested.

## User Space trial

Shut down the source desktop. Run this from the NordOS checkout with
`NORD_VM_ROOT` set to the source VM root, or unset for the daily desktop.

```bash
implementations/nordos-independent/tests/forge-appspace --user-space --headless
```

The trial creates a new directory under the selected root, copies the source,
runs `forge deploy --btrfs --user-space`, rolls back, restores and rebuilds.
It checks both volume UUIDs and takes a private copy through the managed
installation path. The headless option skips the interactive Gallery.
To open the trial later, set `NORD_VM_ROOT` to the printed trial directory
and run `./forge run --gallery`. Keep the whole directory together.

The User Space disk is a sparse 8 GiB development image named `user-space.raw`.
On the private migration boot the guest copies `/UserSpace`, compares
contents, ownership, modes, links, modification times and extended attributes,
then remounts and checks again before replacing the private root's old tree.
Unsupported file types or a failed comparison stop deployment. The original
generation remains available. Do not mix disk copies between generations.

The mount is required by UUID with `nosuid,nodev,noexec,compress=zstd:3`.
With the transfer archive attached, User Space follows Application Space
on vdd. Normal boots use vdc for User Space. The guest checks the mount
restrictions, ACLs and reflink isolation during preparation and again on
the exported desktop in a boot snapshot. See `userspace-migrate.log` in
the desktop build directory.

For a dedicated User Space volume, `desktop-boot.log` must also contain
`PASS: Private User Space session, confined edit and conflict recovery verified`.
The snapshot exercises the User API as the desktop account with a local test
adapter in place of the desktop document portal. A Bubblewrap process edits
the projected copy without seeing `/UserSpace`. A competing edit must survive
in the original, the app edit must reach private recovery and the session
must be removed. The test files disappear with the snapshot.

The same boot requires
`PASS: User Space reflinks verified for 100 GiB sparse snapshot, edit and save`.
The broker snapshots a 100 GiB sparse file with an allocated random prefix
on the 8 GiB test disk. It also opens, edits and commits a separate 256 KiB
sample. The guest checks distinct inodes and a shared first extent with
FIEMAP, compares contents before and after the save and verifies that the
read-only snapshot kept the original bytes. This exercises logical size and
copy-on-write isolation. It does not measure throughput for 100 GiB of
unique sample data.

A further test starts a private D-Bus session with the real document portal.
The native launcher projects a read-only sample library and a writable
project into the same virtual home. The confined app must see nested and
empty directories, receive read-only filesystem errors for writes to the
library and save the project by atomic replacement. The next launch must
exclude the revoked library. This test produces the required boot marker
`PASS: Confined read-only library, project save and revocation verified`.

## Application Space trial

From the NordOS repository, with the desktop stopped:

    implementations/nordos-independent/forge/build-appspace-kernel
    implementations/nordos-independent/tests/forge-appspace

The kernel helper accepts a clean Linux source path, defaulting to the
kernel-btrfs-source.path file in the NordOS build directory. Its separate
bzImage enables Btrfs ACLs without replacing the original kernels. The trial
uses a new NORD_VM_ROOT, copies the current VM, migrates it, switches back and
forth, rebuilds again, checks a managed disk copy and opens the Gallery.
The trial keeps its disk images for debugging. Reopen it from ~/Development:

    NORD_VM_ROOT="$(cat VMs/NordOS/appspace-forge.path)" ./forge run --gallery

Check Dashboard discovery, installed apps and authorization. The host-only
tests use mock block devices. The guest checks the mounted volume, an ACL
round trip, FICLONE, content isolation and discovery during staging. Test
actual signed package installation separately with the normal approval flow.

After checking the trial, to deploy from the then-current desktop:

    ./forge deploy --btrfs
    ./forge run --gallery

Run ./forge rollback with the desktop stopped to switch the entire VM to the
previous generation. Rollback includes user data on either storage layout. Later
deployments or approved installations replace the previous pointer. The
older directories remain on disk. Neither this migration nor rollback merges
changes between generations.

The transfer archive always takes vdb during staging and managed operations.
Application Space mounts by UUID from vdc on those boots and vdb on normal
boots. A dedicated migration boot uses vdb before transferring the desktop.
The host uses mkfs.btrfs, blkid, btrfs check and selective btrfs restore for
offline policy reads. Approved grants still require pinned hashes and guest
verification. The migrated guest does not require new userspace tools.
