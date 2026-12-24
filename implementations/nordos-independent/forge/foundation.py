"""Build an independent NordOS runtime from locked native sources."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from sources import LOCK, OS, PROJECTS, checkout, git, pins

BASE = Path(__file__).resolve().parents[1]


def verify_inputs(root, digest, expected=None):
    """Consume only the fixed layout written by run(), never paths from the JSON."""
    raw = (root / "foundation.json").read_bytes()
    manifest = hashlib.sha256(raw).hexdigest()
    if expected is not None and expected != manifest:
        raise ValueError("Foundation manifest changed since deployment")
    data = json.loads(raw)
    if (not isinstance(data, dict) or type(data.get("formatVersion")) is not int
            or data["formatVersion"] != 1):
        raise ValueError("Unsupported foundation manifest")
    revisions = data.get("sourceRevisions")
    lock = pins(LOCK.read_text())
    if (not isinstance(revisions, dict)
            or not re.fullmatch("[0-9a-f]{40}", str(revisions.get("NordOS")))
            or any(revisions.get(name) != lock[name] for name in ("NordThor", "NordHeimdall"))):
        raise ValueError("Invalid or incompatible foundation source revisions")
    revision = revisions["NordOS"]
    lock_path = LOCK.relative_to(OS).as_posix()

    historical_lock = subprocess.check_output([
        "git", "-C", str(OS), "show",
        f"{revision}:{lock_path}",
    ])

    if hashlib.sha256(historical_lock).hexdigest() != data.get("sourceLockSha256"):
        raise ValueError("Foundation source lock provenance mismatch")

    historical_pins = pins(historical_lock.decode())

    for name in ("NordThor", "NordHeimdall"):
        if historical_pins[name] != revisions[name]:
            raise ValueError(f"Foundation provenance mismatch: {name}")

    # Desktop-only changes do not invalidate an existing foundation.
    # Native runtime configuration and build inputs must remain compatible.
    foundation_paths = [
        BASE / "buildroot-external",
        BASE / "configuration",
        BASE / "forge/build-appspace-kernel",
    ]

    comparison = subprocess.run([
        "git", "-C", str(OS), "diff", "--quiet", revision, "--",
        *(str(path.relative_to(OS)) for path in foundation_paths),
    ])

    if comparison.returncode != 0:
        raise ValueError("Foundation build inputs changed; rebuild required")

    files = {
        "defconfigSha256": BASE / "configuration/runtime.defconfig",
        "kernelConfigSha256": BASE / "configuration/kernel.config",
        "configurationSha256": root / ".config",
        "kernelSha256": root / "images/nordos-appspace-kernel",
        "rootfsSha256": root / "images/rootfs.ext4",  # Buildroot links this to rootfs.ext2.
    }
    for key, path in files.items():
        if not path.is_file() or not path.stat().st_size or digest(path) != data.get(key):
            raise ValueError(f"Missing or mismatched foundation input: {path}")
    for name in ("gcc", "g++"):
        compiler = root / f"host/bin/x86_64-buildroot-linux-gnu-{name}"
        if not compiler.is_file() or not os.access(compiler, os.X_OK):
            raise ValueError(f"Missing foundation compiler: {compiler}")
    return manifest, data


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
