"""Build records and copy-on-update deployment of the developer's QEMU desktop."""
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

import appspace
from foundation import verify_inputs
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
    # The legacy symlink belongs to the default workspace, never to an isolated VM root.
    if ROOT == PROJECTS / "VMs/NordOS" and LEGACY.exists():
        return LEGACY
    return None


def desktop_paths(record):
    if "FoundationRoot" not in record and "FoundationManifest" not in record:
        return runtime_root(), BUILD
    manifest = record.get("FoundationManifest", "")
    runtime = Path(record.get("FoundationRoot", ""))
    if not runtime.is_absolute() or not re.fullmatch("[0-9a-f]{64}", manifest):
        raise ValueError("Incomplete foundation build record")
    return runtime, BUILD / "foundations" / manifest[:16]


def desktop_changes(directory, build=None):
    if directory is None or not (directory / "nordos.qcow2").is_file():
        return ["missing desktop disk"]
    record = read_record(directory / "build-info.txt")
    runtime, cache = desktop_paths(record)
    build = build or cache
    changes = []
    if "FoundationRoot" in record:
        manifest = runtime / "foundation.json"
        if not manifest.is_file() or digest(manifest) != record["FoundationManifest"]:
            changes.append("foundation manifest")
    for name in ("NordOS", *REQUIRED):
        repo = checkout(name)
        if (not (repo / ".git").exists() or revision(repo) != record.get(name)
                or git(repo, "status", "--porcelain")):
            changes.append(name)
    value, _ = appspace.volumes(directory)
    for name, path in FILES.items():
        if name == "kernel" and value:
            source = runtime if "FoundationRoot" in record else BASE
            path = source / "images/nordos-appspace-kernel"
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


def smoke(directory, log):
    """Start the exported VM with its normal disk order in throwaway overlays."""
    env = dict(os.environ, NORD_DESKTOP_DIR=str(directory), TMPDIR=str(directory.parent))
    markers = (b"PASS: Heimdall queued an unapproved desktop request",
               b"PASS: Protected seat authority ready",
               b"PASS: Ordinary client cannot acquire dock role",
               b"===== ISOLATED SESSION STARTED =====",
               b"PASS: Fixed-buffer animated Dock ready")
    user = appspace.identify(directory, user=True)
    if user:
        markers += (f"PASS: User Space mounted and reflink verified {user}".encode(),
                    b"PASS: Private User Space session, confined edit and conflict recovery verified",
                    b"PASS: User Space reflinks verified for 100 GiB sparse snapshot, edit and save",
                    b"PASS: Confined read-only library, project save and revocation verified")
    print(f"Checking graphical boot in a snapshot. Log: {log}", flush=True)
    markers = [
        *markers,
        b"PASS: NordShell private namespace and privilege restrictions verified",
        b"PASS: Authenticated NordShell User API connected",
        b"PASS: Protected NordShell executable mapped read-only",
        b"PASS: Protected Shell source inaccessible to desktop identity",
    ]
    with log.open("wb") as output, subprocess.Popen(
            [SCRIPTS / "run-desktop", "--smoke"], env=env, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT) as guest:
        try:
            deadline = time.monotonic() + 180
            while guest.poll() is None and time.monotonic() < deadline:
                serial = log.read_bytes()
                if all(marker in serial for marker in markers):
                    print("PASS: Heimdall request queue, isolated compositor and Dock verified")
                    return
                time.sleep(0.5)
            raise ValueError(f"Graphical boot failed or timed out. See {log}")
        finally:
            guest.terminate()
            try:
                guest.wait(timeout=5)
            except subprocess.TimeoutExpired:
                guest.kill()


def foundation_environment(env, runtime, expected=None):
    """Keep CMake caches and both staging boots on the selected Buildroot SDK."""
    if any(c in str(runtime) for c in "\r\n"):
        raise ValueError("Invalid foundation path")
    manifest, inputs = verify_inputs(runtime, digest, expected)
    record = {"FoundationRoot": str(runtime), "FoundationManifest": manifest,
              "FoundationRootfs": inputs["rootfsSha256"],
              "FoundationNordOS": inputs["sourceRevisions"]["NordOS"]}
    _, build = desktop_paths(record)
    env.update(NORD_RUNTIME_ROOT=str(runtime), NORD_FORGE_ROOT=str(build),
               NORD_FOUNDATION_KERNEL_SHA256=inputs["kernelSha256"],
               NORD_FOUNDATION_ROOTFS_SHA256=inputs["rootfsSha256"])
    print(f"Verified foundation: {runtime}\nDesktop build: {build}", flush=True)
    return record


def deploy(rebuild=False, *, btrfs=False, foundation=None, user_space=False, upgrade=False):
    original = selected()
    old = original.resolve(strict=True) if original else None
    before = verify(old) if old else None
    previous_uuid, previous_user = appspace.volumes(old) if old else (None, None)
    fresh = foundation is not None
    if upgrade and not (fresh and old and previous_uuid and previous_user):
        raise ValueError("Upgrade requires a foundation and both persistent volumes")
    # Keep Application Space first in the drive order on every boot.
    migrate = (btrfs or user_space) and not previous_uuid
    migrate_user = not upgrade and user_space and (fresh or not previous_user)
    env = os.environ.copy()
    env.pop("NORD_FOUNDATION_UPGRADE_SOURCE", None)
    if upgrade:
        env["NORD_FOUNDATION_UPGRADE_SOURCE"] = str(old)
    env["NORD_MIGRATE_USERSPACE"] = "migrate" if migrate_user else "keep"
    env["NORD_MIGRATE_APPSPACE"] = "migrate" if migrate else "keep"
    provenance = {}
    if fresh:
        # The active desktop is only a rollback target. Do not seed from it.
        env.pop("NORD_VM_IMAGE", None)
        env.pop("NORD_SESSION_UPDATE", None)
        env["NORD_MIGRATE_APPSPACE"] = "foundation"
        provenance = foundation_environment(env, Path(foundation).expanduser().resolve(strict=True))
    elif old:
        env["NORD_VM_IMAGE"] = str(old / "nordos.qcow2")
        record = read_record(old / "build-info.txt")
        runtime, _ = desktop_paths(record)
        if "FoundationRoot" in record:
            env["NORD_MIGRATE_APPSPACE"] = "refresh-foundation"
            provenance = foundation_environment(env, runtime, record["FoundationManifest"])

    subprocess.run([OS / "forge", "test"], env=env, check=True)
    if (old and not fresh and not rebuild and not migrate and not migrate_user
            and not desktop_changes(old)
            and not os.environ.get("NORD_SESSION_UPDATE")):
        print("Desktop matches the build record. Keeping the current disk.")
        return
    generation = Path(tempfile.mkdtemp(prefix="desktop-", dir=ROOT))
    new = generation / "vm"
    env["NORD_DESKTOP_DIR"] = str(new)
    try:
        subprocess.run([SCRIPTS / "stage-desktop", "--create-vm"], env=env, check=True)
        staged = verify(new)
        value, user = appspace.volumes(new)
        if migrate_user:
            if not user or user == previous_user:
                raise ValueError("Expected a new Btrfs User Space")
        elif (upgrade or not fresh) and old and previous_user != user:
            raise ValueError("Deployment did not preserve User Space")
        if upgrade:
            if value != previous_uuid or user != previous_user:
                raise ValueError("Foundation upgrade changed persistent volume identities")
        elif fresh:
            if not value or value == previous_uuid:
                raise ValueError("Expected a new Btrfs Application Space")
        elif (btrfs and not value) or (previous_uuid and previous_uuid != value):
            raise ValueError("Deployment did not preserve the requested Application Space")
        if provenance:
            if not value or digest(new / "kernel") != env["NORD_FOUNDATION_KERNEL_SHA256"]:
                raise ValueError("Deployment lost the foundation kernel or Application Space")
            with (new / "build-info.txt").open("a") as info:
                for key, item in provenance.items():
                    print(key, item, file=info)
        if provenance or user:
            smoke(new, Path(env["NORD_FORGE_ROOT"]) / "desktop-boot.log")
            if verify(new) != staged:
                raise ValueError("Graphical boot modified the staged disks")
        if selected() != original or (old and (
                before != verify(old) or original.resolve(strict=True) != old)):
            raise ValueError("Source VM changed during deployment. Keeping the original active.")
        switch(new, old)
    finally:
        if new.resolve() not in (CURRENT.resolve(), PREVIOUS.resolve()):
            shutil.rmtree(generation)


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
