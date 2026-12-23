# Building the SoftGlass Live preview

The [release](https://github.com/Nord-Software/NordOS/releases/tag/softglass-live-2026.12) contains a bootable x86-64 ISO, a QEMU launcher, a recording and a separate source archive. For VM instructions see [README.md](README.md).

## Inputs

The original December 2026 preview used Buildroot 2026.11, Linux 6.18.67, the NordOS foundation at `65f39e7a47944361858da23e9b03c98ee4b2c082`, and a fresh Forge desktop at `a09935c99ec92d8f1d967cbabf56228718c964fd`. These are historical preview inputs, not the pins for a new build. For a new image, start from the desired clean NordOS checkout and use its current desktop lock. The [Forge lock](../../forge/desktop.lock.json) pins the external dependencies, including [Thor](https://github.com/Nord-Software/NordThor), [Heimdall](https://github.com/Nord-Software/NordHeimdall), Skia and Nord Toolkit.

Use an isolated Forge workspace. Follow the [foundation guide](../../../../docs/DEVELOPMENT.md#fresh-foundation-desktop) to build the foundation, then deploy a fresh desktop with both Btrfs spaces. Leave the VM unbooted after staging. Only package a clean disposable VM. Personal files and deleted data can remain in the disk extents of a used VM.

```bash
export NORD_VM_ROOT="$(mktemp -d)"
./forge deploy --foundation "$foundation" --user-space
```

Here `foundation` is the absolute path printed by `./forge foundation`. Keep the generated VM, its build record and the matching Forge SDK together.

## Live build

Run from the root of the clean release checkout. The NordToolkit Gallery is now integrated upstream; do not apply the historical Gallery patch or pin its old revision. Use the clean Toolkit checkout matching the desktop lock and the fresh VM's build record. By default the Toolkit checkout is a sibling of NordOS; set `TOOLKIT_SOURCE` to its absolute path if necessary.

```bash
set -euo pipefail
live="$PWD/implementations/nordos-independent/development/softglass-live"
work="$(mktemp -d)"
# Set vm to the absolute VM directory printed by Forge deployment.
: "${vm:?Set vm to the staged VM directory}"
"$live/build-live" --check "$vm" "$work/dist" "$work/build"
"$live/build-live" "$vm" "$work/dist" "$work/build"
(cd "$work/dist" && sha256sum -c *.sha256)
```

The preflight checks the recorded foundation manifest, clean source revisions, Toolkit lock and matching Forge SDK, without creating a build or ISO. The normal invocation packages the canonical Forge desktop, including its compositor, Shell, Gallery and shared SoftGlass artwork, without rebuilding desktop components. Use a new output directory and a private build directory. The SDK defaults to the foundation-specific Forge cache under `NORD_BUILD_ROOT`; for a custom cache set `NORD_FORGE_ROOT` explicitly.

The host needs the Forge prerequisites, CMake, Ninja, a C++20 compiler, Mesa EGL and GLES, ImageMagick, QEMU image tools, e2fsprogs, cpio, Zstandard, GRUB rescue tools and xorriso. The build scripts use the Fedora command names `magick` and `grub2-mkrescue`. Generated filesystem identifiers and timestamps can change the checksum across builds.

The live image uses standard NordOS session authentication. Packaging provisions the public guest account password in the disposable image and locks the root account. Never use the public guest password for persistent installations.
