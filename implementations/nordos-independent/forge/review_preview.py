"""Compile an independent compositor and boot a single non-promotable preview."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import appspace
import managed
from software_guest import require

HERE = Path(__file__).resolve().parent
DEV = HERE.parent / "development"
BUILD = r"""
set -Eeuo pipefail
cmake -G Ninja -S "$1" -B "$2" -DCMAKE_TOOLCHAIN_FILE="$CMAKE_TOOLCHAIN_FILE" \
    -DNordToolkit_DIR="$NORD_TOOLKIT_PREFIX/lib/cmake/NordToolkit" -DCMAKE_SKIP_RPATH=ON \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr \
    -DBUILD_TESTING=OFF -DCUTEFISH_ENABLE_XWAYLAND=OFF \
    -DWAYLAND_SCANNER="$NORD_SDK_ROOT/bin/wayland-scanner" \
    -DWAYLAND_PROTOCOLS_DATADIR="$NORD_SDK_SYSROOT/usr/share/wayland-protocols"
cmake --build "$2" --parallel "${CMAKE_BUILD_PARALLEL_LEVEL:-4}" --target nord-wayland
"""


def build(desktop, work):
    output = work / "compositor"
    subprocess.run(["bash", DEV / "nord-dev", "bash", "-c", BUILD, "forge",
                    desktop.OS / "desktop/NordCompositor", output], check=True)
    binary = output / "nord-wayland"
    require(binary.is_file() and not binary.is_symlink(), "Missing newly built compositor")
    return binary


def run(desktop):
    require(os.geteuid() != 0 and desktop.CURRENT.is_symlink(), "Select a Btrfs trial as a normal user")
    source = desktop.CURRENT.resolve(strict=True)
    require(source.is_relative_to(desktop.ROOT.resolve()) and not (source / "nordos.qcow2").is_symlink(),
            "Unexpected desktop source")
    volume = appspace.identify(source)
    require(volume, "This test needs the paired Application Space trial")
    before = managed.original(desktop, source)
    with tempfile.TemporaryDirectory(dir=desktop.ROOT, prefix="review-test-") as tmp:
        work = Path(tmp)
        binary = build(desktop, work)
        wrapper = work / "managed_guest.py"
        shutil.copyfile(HERE / "review_preview_guest.py", wrapper)
        plan = {"volume": volume, "binary": hashlib.sha256(binary.read_bytes()).hexdigest()}
        managed.copy_disk(work, source)
        require(appspace.volume_id(work / appspace.DISK) == volume
                and not (work / appspace.DISK).samefile(source / appspace.DISK), "Expected private disks")
        managed.stage_service(work)
        print("PREVIEW ONLY. Never enter a real password.", flush=True)
        print("Install preview — choose Next through the last page, type 1234 and press Enter.", flush=True)
        print("Publish preview — press Escape to cancel.", flush=True)
        managed.boot(desktop.SCRIPTS, work, "dependency-review", plan,
                     [wrapper, binary, HERE / "appspace_guest.py", DEV / "nord-isolated-session.py"])
        appspace.verify_root(work, volume)
        require(appspace.volume_id(work / appspace.DISK) == volume, "Application Space UUID changed")
        appspace.check_disk(work / appspace.DISK)
        require(before == managed.original(desktop, source), "Source desktop changed")
    print("PASS  Library review preview verified. Private disks discarded.", flush=True)
