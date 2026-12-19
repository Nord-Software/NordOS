# Forge Application Space

The first migration is explicit. A desktop generation then consists of the
root qcow2, its own raw Btrfs volume, the kernel and build-info.txt. Keep them
together. Do not attach copies from the same lineage to one guest, as their
filesystem UUIDs match. The UUID check catches missing and unrelated volumes.
It cannot distinguish an older clone of the same filesystem. Use Forge to
switch whole directories. User Space and the base system remain on ext4.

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
previous generation. Rollback includes user data on the root disk. Later
deployments or approved installations replace the previous pointer. The
older directories remain on disk. Neither this migration nor rollback merges
changes between generations.

The transfer archive always takes vdb during staging and managed operations.
Application Space mounts by UUID from vdc on those boots and vdb on normal
boots. A dedicated migration boot uses vdb before transferring the desktop.
The host uses mkfs.btrfs, blkid, btrfs check and selective btrfs restore for
offline policy reads. Approved grants still require pinned hashes and guest
verification. The migrated guest does not require new userspace tools.
