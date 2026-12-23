# Building the SoftGlass Live preview

The [release](https://github.com/serjykalstryke/NordOS/releases/tag/softglass-live-2026.12) contains a bootable x86-64 ISO, a QEMU launcher, a recording and a separate source archive. For VM instructions see [README.md](README.md).

## Inputs

The December 2026 build used Buildroot 2026.11, Linux 6.18.67, the NordOS foundation at `65f39e7a47944361858da23e9b03c98ee4b2c082`, and a fresh Forge desktop at `a09935c99ec92d8f1d967cbabf56228718c964fd`. The release tag carries the live session changes. The [Forge lock](../../forge/desktop.lock.json) pins the external dependencies, including [Thor](https://github.com/serjykalstryke/NordThor), [Heimdall](https://github.com/serjykalstryke/NordHeimdall), Skia and Nord Toolkit.

Use an isolated Forge workspace. Follow the [foundation guide](../../../../docs/DEVELOPMENT.md#fresh-foundation-desktop) to build the foundation, then deploy a fresh desktop with both Btrfs spaces. Leave the VM unbooted after staging. Only package a clean disposable VM. Personal files and deleted data can remain in the disk extents of a used VM.

```bash
export NORD_VM_ROOT="$(mktemp -d)"
./forge deploy --foundation "$foundation" --user-space
```

Here `foundation` is the absolute path printed by `./forge foundation`. Keep the generated VM, its build record and the matching Forge SDK together.

## Live build

Run the following from the root of the release checkout. The example assumes the pinned NordToolkit repository is a sibling of NordOS. It applies the Gallery patch to a temporary copy so the Forge checkout stays at the locked revision.

```bash
set -euo pipefail
live="$PWD/implementations/nordos-independent/development/softglass-live"
work="$(mktemp -d)"
mkdir "$work/gallery-source"
git -C ../NordToolkit archive 42846d68bfcb016de3aef309a497b2673bce506c |
    tar -x -C "$work/gallery-source"
(cd "$work/gallery-source" && git apply "$live/NordToolkit-Gallery.patch")
TOOLKIT_SOURCE="$work/gallery-source" "$live/build-live" \
    "$NORD_VM_ROOT/current" "$work/dist" "$work/build"
(cd "$work/dist" && sha256sum -c *.sha256)
```

The host needs the Forge prerequisites, CMake, Ninja, a C++20 compiler, Mesa EGL and GLES, ImageMagick, QEMU image tools, e2fsprogs, cpio, Zstandard, GRUB rescue tools and xorriso. The build scripts use the Fedora command names `magick` and `grub2-mkrescue`. Generated filesystem identifiers and timestamps can change the checksum across builds.

The live compositor uses `NORD_LIVE_DEMO`, the live boot flags and a private session channel. The published password only unlocks Nord Guest in this image. Keep these demo settings out of installed systems.
