"""Broker storage on the dedicated NordOS User Space volume."""

import os
from pathlib import Path
import shutil
import stat
import tempfile
import uuid

from .resource_grants import ResourcePermissionError

MOUNT = Path("/UserSpace")
MARKER = Path("/etc/nord-userspace.uuid")


def _require(condition, message):
    if not condition:
        raise ResourcePermissionError(message)


def _volume():
    """Only a legacy desktop without a separate User Space may use temp storage."""
    try:
        marker = MARKER.lstat()
    except FileNotFoundError:
        _require(not MOUNT.is_mount(), "User Space volume record missing.")
        return None
    _require(stat.S_ISREG(marker.st_mode) and marker.st_uid == 0
             and not marker.st_mode & 0o022 and marker.st_size <= 64,
             "Invalid User Space volume record.")
    value = MARKER.read_text().strip()
    _require(str(uuid.UUID(value)) == value, "Invalid User Space UUID.")
    rows = [line.split() for line in Path("/proc/self/mounts").read_text().splitlines()
            if line.split()[1] == str(MOUNT)]
    _require(len(rows) == 1 and rows[0][2] == "btrfs"
             and {"rw", "nodev", "nosuid", "noexec"} <= set(rows[0][3].split(",")),
             "Protected User Space mount unavailable.")
    device = Path(rows[0][0])
    _require(device.parent == Path("/dev") and
             (Path("/sys/fs/btrfs") / value / "devices" / device.name).exists(),
             "Unexpected User Space volume.")
    return value


def _check(path, device, owner, mode):
    info = path.lstat()
    _require(stat.S_ISDIR(info.st_mode) and info.st_dev == device
             and info.st_uid == owner and stat.S_IMODE(info.st_mode) == mode,
             f"Unsafe Virtual User Space directory: {path}")
    return info


def _directory(path, device, owner, mode, create):
    # Every parent visited here is root-owned and denies unprivileged writes.
    # Never chown or repair a pre-existing directory.
    if create:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
        else:
            os.chmod(path, mode)
            if owner:
                os.chown(path, owner, -1)
    _check(path, device, owner, mode)


def _layout(uid, *, create=False):
    root = MOUNT.lstat()
    _require(stat.S_ISDIR(root.st_mode) and root.st_uid == 0 and not root.st_mode & 0o022,
             "Untrusted User Space root.")
    _require(type(uid) is int and uid > 0, "Expected an unprivileged broker.")
    system = MOUNT / "System"
    base = system / "VirtualUserSpace"
    for ancestor in (system, base):
        _directory(ancestor, root.st_dev, 0, 0o711, create)
    paths = []
    for name in ("Sessions", "Recovery"):
        parent = base / name
        private = parent / str(uid)
        _directory(parent, root.st_dev, 0, 0o711, create)
        _directory(private, root.st_dev, uid, 0o700, create)
        paths.append(private)
    return tuple(paths)


def provision(uid):
    """Called by Forge after validating the mount and creating the account."""
    _require(os.geteuid() == 0 and _volume(), "Expected privileged User Space provisioning.")
    _layout(uid, create=True)


class WorkingDirectory:
    """Explicit cleanup only. Failed recovery must survive broker destruction."""

    def __init__(self, parent, session):
        self.name = tempfile.mkdtemp(prefix=f"nord-working-copy-{session.hex}-", dir=parent)
        self._device = parent.stat().st_dev
        self._inode = Path(self.name).lstat().st_ino

    def validate(self):
        try:
            info = _check(Path(self.name), self._device, os.geteuid(), 0o700)
        except OSError as error:
            raise ResourcePermissionError("Session storage unavailable.") from error
        _require(info.st_ino == self._inode, "Session storage was replaced.")

    def cleanup(self):
        self.validate()
        shutil.rmtree(self.name)


class SessionStorage:
    """Pin the selected volume and account for this execution."""

    def __init__(self):
        self.uid = os.geteuid()
        try:
            self.volume = _volume()
        except (OSError, ValueError) as error:
            raise ResourcePermissionError("Cannot verify User Space storage.") from error

    def directories(self):
        try:
            _require(self.uid == os.geteuid() and self.volume == _volume(),
                     "User Space changed during execution.")
            return _layout(self.uid) if self.volume else None
        except (OSError, ValueError) as error:
            raise ResourcePermissionError("Broker storage unavailable.") from error
