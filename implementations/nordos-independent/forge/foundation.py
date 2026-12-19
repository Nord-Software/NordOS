"""Build an independent NordOS runtime from locked native sources."""

import json
import os
from pathlib import Path
import subprocess
import tempfile

from sources import LOCK, OS, PROJECTS, checkout, git, pins

BASE = Path(__file__).resolve().parents[1]


def run(desktop, args):
    lock = pins(LOCK.read_text())
    revisions = {}

    for name in ("NordOS", "NordThor", "NordHeimdall"):
        repo = checkout(name)

        if git(repo, "status", "--porcelain"):
            raise ValueError(f"Uncommitted changes in {name}")

        head = git(repo, "rev-parse", "HEAD")

        if name != "NordOS" and head != lock[name]:
            raise ValueError(f"{name} does not match the source lock")

        revisions[name] = head

    source = (
        Path(args.buildroot).expanduser()
        if args.buildroot
        else desktop.BASE / "sources/buildroot-2026.11"
    ).resolve(strict=True)

    if not (source / "Makefile").is_file():
        raise ValueError("Invalid Buildroot source directory")

    if args.jobs < 1:
        raise ValueError("--jobs must be positive")

    linux = (
        Path(args.linux).expanduser()
        if args.linux
        else Path(
            (desktop.BASE / "kernel-btrfs-source.path")
            .read_text().strip()
        )
    ).resolve(strict=True)

    if not (linux / "Makefile").is_file():
        raise ValueError("Invalid Linux source directory")

    linux_version = subprocess.check_output(
        ["make", "-s", "-C", linux, "kernelversion"],
        text=True
    ).strip()

    print(f"Linux source: {linux}")
    print(f"Linux version: {linux_version}")

    external = BASE / "buildroot-external"
    config = BASE / "configuration/runtime.defconfig"

    desktop.BASE.mkdir(parents=True, exist_ok=True)

    output = Path(tempfile.mkdtemp(
        prefix="foundation-",
        dir=desktop.BASE
    ))

    print(f"Foundation directory: {output}", flush=True)

    make = [
        "make",
        "-C", str(source),
        f"O={output}",
        f"BR2_EXTERNAL={external}",
    ]

    subprocess.run(
        make + [f"BR2_DEFCONFIG={config}", "defconfig"],
        check=True
    )

    (output / "nord-projects").symlink_to(
        PROJECTS, target_is_directory=True
    )

    settings = set((output / ".config").read_text().splitlines())

    required = {
        "BR2_REPRODUCIBLE=y",
        "BR2_PACKAGE_BTRFS_PROGS=y",
        "BR2_PACKAGE_NORD_AUTHORIZATION=y",
        "BR2_INIT_SYSTEMD=y",
    }

    if missing := required - settings:
        raise ValueError(
            "Missing foundation settings: " + ", ".join(sorted(missing))
        )

    if args.check:
        print("PASS: Locked native sources verified")
        print("PASS: Buildroot configuration verified")
        print(f"Configured runtime: {output}")
        print("No compilation or VM changes performed")
        return

    log = output / "build.log"
    print(f"Build log: {log}", flush=True)

    with log.open("w") as stream:
        subprocess.run(
            make + [f"-j{args.jobs}"],
            stdout=stream,
            stderr=subprocess.STDOUT,
            check=True
        )

    image = output / "images/rootfs.ext4"

    if not image.is_file() or not image.stat().st_size:
        raise ValueError("Foundation root filesystem missing")

    subprocess.run(["e2fsck", "-fn", image], check=True)

    kernel_env = os.environ.copy()
    kernel_env.update({
        "NORD_RUNTIME_ROOT": str(output),
        "NORD_KERNEL_OUTPUT_ROOT": str(output),
        "NORD_KERNEL_JOBS": str(args.jobs),
    })

    subprocess.run(
        [BASE / "forge/build-appspace-kernel", linux],
        env=kernel_env,
        check=True
    )

    kernel = output / "images/nordos-appspace-kernel"

    if not kernel.is_file() or not kernel.stat().st_size:
        raise ValueError("Foundation kernel missing")

    for name, revision in revisions.items():
        repo = checkout(name)
        if (
            git(repo, "rev-parse", "HEAD") != revision
            or git(repo, "status", "--porcelain")
        ):
            raise ValueError(f"{name} changed during the build")

    record = {
        "formatVersion": 1,
        "buildrootSource": str(source),
        "sourceRevisions": revisions,
        "sourceLockSha256": desktop.digest(LOCK),
        "defconfigSha256": desktop.digest(config),
        "configurationSha256": desktop.digest(output / ".config"),
        "rootfsSha256": desktop.digest(image),
        "linuxSource": str(linux),
        "linuxVersion": linux_version,
        "kernelSha256": desktop.digest(kernel),
        "kernelConfigSha256": desktop.digest(
            BASE / "configuration/kernel.config"
        ),
    }

    (output / "foundation.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n"
    )

    print("PASS: Foundation runtime built and checked")
    print(f"Runtime: {output}")
    print(f"Root filesystem SHA-256: {record['rootfsSha256']}")
    print(f"SDK selection: NORD_RUNTIME_ROOT={output}")
