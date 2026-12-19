"""Build records and copy-on-update deployment of the developer's QEMU desktop."""
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

import appspace
from sources import LOCK, OS, PROJECTS, REQUIRED, checkout, git, revision

BUILD = Path(os.environ["NORD_FORGE_ROOT"])
BASE = Path(os.environ["NORD_BUILD_ROOT"])
ROOT = Path(os.environ["NORD_VM_ROOT"])
SCRIPTS = OS / "desktop/NordShell/scripts"
CURRENT = ROOT / "current"
PREVIOUS = ROOT / "previous"
LEGACY = PROJECTS / "NordShell/build/desktop"
KERNEL = BASE / "images/nordos-fuse-kernel"
FILES = {
    "desktop.lock.json": LOCK,
    "kernel": KERNEL,
    "nord-shell": BUILD / "shell/nord-shell",
    "compositor/nord-wayland": BUILD / "compositor/nord-wayland",
    "toolkit/examples/nord-toolkit-gallery": BUILD / "toolkit/examples/nord-toolkit-gallery",
    "sdk/lib/libnord-toolkit.so.1.0": BUILD / "sdk/lib/libnord-toolkit.so.1.0",
    "sdk/lib/libnord-toolkit-base.so.1.0": BUILD / "sdk/lib/libnord-toolkit-base.so.1.0",
}


def runtime_root():
    return Path(os.environ.get(
        "NORD_RUNTIME_ROOT", str(BASE / "runtime")
    )).resolve()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_record(path):
    result = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            key, _, value = line.partition(" ")
            if len(key) == 64 and value.startswith(" "):
                result[value.strip()] = key
            else:
                result[key] = value
    return result


def selected():
    if os.path.lexists(CURRENT):
        return CURRENT
    if os.path.lexists(LEGACY):
        return LEGACY
    return None


def desktop_changes(directory, build=BUILD):
    if directory is None or not (directory / "nordos.qcow2").is_file():
        return ["missing desktop disk"]
    record = read_record(directory / "build-info.txt")
    changes = []
    for name in ("NordOS", *REQUIRED):
        repo = checkout(name)
        if (not (repo / ".git").exists() or revision(repo) != record.get(name)
                or git(repo, "status", "--porcelain")):
            changes.append(name)
    value = appspace.identify(directory)
    for name, path in FILES.items():
        if name == "kernel" and value:
            path = BASE / "images/nordos-appspace-kernel"
        if path.is_relative_to(BUILD):
            path = build / path.relative_to(BUILD)
        if not path.is_file() or digest(path) != record.get(name):
            changes.append(name)
    if not (directory / "kernel").is_file() or digest(directory / "kernel") != record.get("kernel"):
        changes.append("installed kernel")
    return changes


@contextmanager
def exclusive():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (ROOT / ".desktop.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Desktop in use. Shut it down or wait for the update to finish.") from None
        yield


def verify(directory):
    for name in ("nordos.qcow2", "kernel", "build-info.txt"):
        path = directory / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Incomplete desktop at {directory}. Missing {name}.")
    disk = directory / "nordos.qcow2"
    subprocess.run(["qemu-img", "check", "-q", "-f", "qcow2", disk], check=True)
    info = disk.stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) + appspace.identity(directory)


def switch(new, old):
    # Only update Forge pointers. Disk directories are never overwritten.
    for link in (CURRENT, PREVIOUS):
        if os.path.lexists(link) and not link.is_symlink():
            raise ValueError(f"Refusing to replace existing directory or file {link}")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        # Stage both links before moving either. Preserve the old rollback target
        # if the final rename fails (including on the first managed deployment).
        current = Path(tmp) / "current"
        current.symlink_to(os.path.relpath(new, ROOT))
        backup = Path(tmp) / "saved"
        if old:
            previous = Path(tmp) / "previous"
            previous.symlink_to(os.path.relpath(old, ROOT))
            if PREVIOUS.is_symlink():
                backup.symlink_to(os.readlink(PREVIOUS))
            previous.replace(PREVIOUS)
        try:
            current.replace(CURRENT)
        except OSError:
            if old:
                if backup.is_symlink():
                    backup.replace(PREVIOUS)
                else:
                    PREVIOUS.unlink()
            raise
    print(f"Active desktop: {new}")
    if old:
        print(f"Previous desktop: {old}")


def deploy(rebuild=False, *, btrfs=False):
    original = selected()
    old = original.resolve(strict=True) if original else None
    before = verify(old) if old else None
    subprocess.run([OS / "forge", "test"], check=True)
    previous_uuid = appspace.identify(old) if old else None
    migrate = btrfs and not previous_uuid
    if (old and not rebuild and not migrate and not desktop_changes(old)
            and not os.environ.get("NORD_SESSION_UPDATE")):
        print("Desktop matches the build record. Keeping the current disk.")
        return
    env = os.environ.copy()
    env["NORD_MIGRATE_APPSPACE"] = "migrate" if migrate else "keep"
    if old:
        env["NORD_VM_IMAGE"] = str(old / "nordos.qcow2")
    generation = Path(tempfile.mkdtemp(prefix="desktop-", dir=ROOT))
    new = generation / "vm"
    env["NORD_DESKTOP_DIR"] = str(new)
    try:
        subprocess.run([SCRIPTS / "stage-desktop", "--create-vm"], env=env, check=True)
        verify(new)
        value = appspace.identify(new)
        if (btrfs and not value) or (previous_uuid and previous_uuid != value):
            raise ValueError("Deployment did not preserve the requested Application Space")
        if old and (before != verify(old) or original.resolve(strict=True) != old):
            raise ValueError("Source VM changed during deployment. Keeping the original active.")
        switch(new, old)
    finally:
        if not new.exists() and not any(generation.iterdir()):
            generation.rmdir()


def rollback():
    if not CURRENT.is_symlink() or not PREVIOUS.is_symlink():
        raise ValueError("No previous managed desktop to restore.")
    new, old = PREVIOUS.resolve(strict=True), CURRENT.resolve(strict=True)
    verify(new)
    verify(old)
    switch(new, old)


def run(gallery=False):
    desktop = selected()
    if desktop is None:
        raise ValueError("No installed desktop. Run forge deploy first.")
    args = [SCRIPTS / "run-desktop"]
    if gallery:
        args.append("--gallery")
    subprocess.run(args, env=dict(os.environ, NORD_DESKTOP_DIR=str(desktop)), check=True)
