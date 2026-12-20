"""Run only on a private Forge staging VM. No dependency on guest btrfs-progs."""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid

ROOT = Path("/ApplicationSpace")
USER_ROOT = Path("/UserSpace")
USER_OPTIONS = "nosuid,nodev,noexec,compress=zstd:3"
FICLONE = 0x40049409  # Linux x86-64, _IOW(0x94, 9, int)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def attributes(path):
    return {k: os.getxattr(path, k, follow_symlinks=False)
            for k in os.listxattr(path, follow_symlinks=False)}


def inventory(root):
    result = {}
    links = {}
    device = root.stat().st_dev

    def visit(path):
        info = path.lstat()
        require(info.st_dev == device, f"Unexpected mount at {path}")
        key = str(path.relative_to(root))
        if stat.S_ISDIR(info.st_mode):
            data = None
            for child in sorted(path.iterdir()):
                visit(child)
        elif stat.S_ISLNK(info.st_mode):
            data = os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            h = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024**2), b""):
                    h.update(block)
            data = (h.digest(), links.setdefault(info.st_ino, key), info.st_nlink)
        else:
            raise ValueError(f"Unsupported file at {path}")
        result[key] = (info.st_mode, info.st_uid, info.st_gid, info.st_mtime_ns, attributes(path), data)

    visit(root)
    return result


def copy_tree(source, target):
    links = {}

    def copy(src, dst):
        info = src.lstat()
        if stat.S_ISDIR(info.st_mode):
            if dst != target:
                dst.mkdir(mode=0o700)
            for child in src.iterdir():
                copy(child, dst / child.name)
        elif stat.S_ISLNK(info.st_mode):
            dst.symlink_to(os.readlink(src))
        elif stat.S_ISREG(info.st_mode):
            if info.st_ino in links:
                os.link(links[info.st_ino], dst)
                return
            shutil.copyfile(src, dst)
            links[info.st_ino] = dst
        else:
            raise ValueError(f"Unsupported file at {src}")
        os.chown(dst, info.st_uid, info.st_gid, follow_symlinks=False)
        if not stat.S_ISLNK(info.st_mode):
            os.chmod(dst, stat.S_IMODE(info.st_mode))
        for name, value in attributes(src).items():
            os.setxattr(dst, name, value, follow_symlinks=False)
        os.utime(dst, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)

    copy(source, target)


def mounted(path, disk, value, *, user=False):
    rows = [line.split() for line in Path("/proc/mounts").read_text().splitlines()
            if line.split()[1] == str(path)]
    require(len(rows) == 1 and rows[0][2] == "btrfs" and "rw" in rows[0][3].split(",")
            and os.path.samefile(rows[0][0], "/dev/" + disk)
            and (Path("/sys/fs/btrfs") / value / "devices" / disk).exists(),
            f"Expected Btrfs {value} on {path} from {disk}")
    if user:
        require({"nosuid", "nodev", "noexec"} <= set(rows[0][3].split(",")),
                "User Space is missing required mount restrictions")
    print(f"{path} mount:", *rows[0], flush=True)


def probe(path):
    # Use a non-inline extent, then confirm an edit leaves the source intact.
    with tempfile.TemporaryDirectory(dir=path, prefix=".forge-cow-") as tmp:
        src, dst = Path(tmp) / "object", Path(tmp) / "private"
        payload = os.urandom(65536)
        src.write_bytes(payload)
        # Linux POSIX ACL xattr version 2. A named read grant, masked to zero.
        entries = [(1, 6, 0xffffffff), (2, 4, os.geteuid()), (4, 0, 0xffffffff),
                   (16, 0, 0xffffffff), (32, 0, 0xffffffff)]
        acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *row) for row in entries)
        os.setxattr(src, "system.posix_acl_access", acl)
        require(os.getxattr(src, "system.posix_acl_access") == acl, "POSIX ACL did not survive")
        print("PASS: Btrfs POSIX ACL round trip", flush=True)
        with src.open("rb") as original, dst.open("xb") as private:
            fcntl.ioctl(private.fileno(), FICLONE, original.fileno())
        require(dst.read_bytes() == payload, "Incorrect cloned bytes")
        with dst.open("r+b") as private:
            private.write(b"TEST")
        require(src.read_bytes() == payload and dst.read_bytes() == b"TEST" + payload[4:],
                "Isolated write failed")


def migrate(value, *, user=False):
    # Application Space is already mounted from vdb during User Space migration.
    root = USER_ROOT if user else ROOT
    disk = "vdc" if user else "vdb"
    options = USER_OPTIONS if user else "compress=zstd:3"
    cmdline = Path("/proc/cmdline").read_text().split()
    require("systemd.unit=nord-migrate.target" in cmdline and "nord.migrate=" + value in cmdline,
            "Migration boot only")
    require(root.is_dir() and not root.is_symlink() and not root.is_mount()
            and root.stat().st_dev == Path("/").stat().st_dev, "Unexpected source")
    fstab = Path("/etc/fstab")
    old = fstab.read_text()
    require(not fstab.is_symlink() and not any(str(root) in row.split("#")[0].split()
            for row in old.splitlines()), "Unexpected fstab")
    if user:
        require(ROOT.is_mount() and (root / "Home").is_dir() and not (root / "Home").is_symlink(),
                "Expected mounted Application Space and a real User Space home tree")
    target = Path("/mnt/nord-userspace" if user else "/mnt/nord-appspace")
    target.mkdir(mode=0o700)
    expected = inventory(root)
    for attempt in range(2):
        subprocess.run(["mount", "-t", "btrfs", "-o", options, "/dev/" + disk, target], check=True)
        try:
            mounted(target, disk, value, user=user)
            if attempt == 0:
                require(not any(target.iterdir()), "Refusing a nonempty volume")
                copy_tree(root, target)
            require(inventory(target) == expected, f"{root} copy differs")
        finally:
            subprocess.run(["umount", target], check=True)
    target.rmdir()
    require(inventory(root) == expected, "Source changed during migration")
    # This root image is a disposable conversion. The previous generation is untouched.
    shutil.rmtree(root)
    root.mkdir(mode=0o700 if user else 0o755)
    fstab.write_text(old.rstrip() + f"\nUUID={value} {root} btrfs {options} 0 0\n")
    os.sync()
    print(f"PASS: migrated {len(expected)} entries to {value}", flush=True)


if __name__ == "__main__":
    mode, value = sys.argv[1:]
    require(os.geteuid() == 0 and str(uuid.UUID(value)) == value, "Invalid staging request")
    if mode == "migrate":
        migrate(value)
    elif mode == "migrate-user":
        migrate(value, user=True)
    elif mode in ("check-user", "boot-user"):
        # The read-only transfer archive takes vdb only on preparation boots.
        mounted(USER_ROOT, "vdd" if mode == "check-user" else "vdc", value, user=True)
        require((USER_ROOT / "Home").is_dir(), "User Space home tree missing")
        probe(USER_ROOT)
        print(f"PASS: User Space mounted and reflink verified {value}", flush=True)
    elif mode == "check":
        mounted(ROOT, "vdc", value)
        probe(ROOT)
        print(f"PASS: Application Space mounted and reflink verified {value}", flush=True)
    else:
        sys.exit("Invalid staging action")
