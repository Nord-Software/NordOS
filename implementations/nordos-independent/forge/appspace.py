"""Forge's optional raw Btrfs disk. All host operations are offline and unprivileged."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import uuid

DISK = "application-space.raw"
KEY = "ApplicationSpaceUUID"
POLICY = "/ApplicationSpace/NordOS/System/Resources/Thor/publisher-trust.json"
READER = "/ApplicationSpace/NordOS/System/Libraries/thor/nord_thor/trust.py"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def volume_id(disk):
    st = disk.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size,
            f"Expected a private application disk at {disk}")
    props = subprocess.check_output(["blkid", "-p", "-o", "export", disk], text=True)
    fields = dict(line.split("=", 1) for line in props.splitlines() if "=" in line)
    require(fields.get("TYPE") == "btrfs" and fields.get("UUID"), "Invalid Application Space volume")
    return str(uuid.UUID(fields["UUID"]))


def identify(directory):
    record = directory / "build-info.txt"
    disk = directory / DISK
    ids = [line.split() for line in (record.read_text().splitlines() if record.is_file() else [])
           if line.split()[:1] == [KEY]]
    if not ids and not os.path.lexists(disk):
        return None
    require(len(ids) == 1 and len(ids[0]) == 2 and disk.is_file(),
            f"Missing or ambiguous Application Space disk or record in {directory}")
    value = volume_id(disk)
    require(ids == [[KEY, value]], "Application Space UUID differs from this VM's build record")
    return value


def identity(directory):
    if not identify(directory):
        return ()
    st = (directory / DISK).stat()
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def check_disk(disk):
    subprocess.run(["btrfs", "check", "--readonly", disk], check=True)


def debug(work, command, write=False):
    return subprocess.check_output(["debugfs", *(["-w"] if write else []), "-R", command,
                                    "guest.raw"], cwd=work, stderr=subprocess.PIPE)


def verify_root(work, value):
    data = debug(work, "cat /etc/fstab").decode()
    require(data.strip(), "Could not read the private root filesystem's fstab")
    rows = [row for line in data.splitlines() if len(row := line.split("#")[0].split()) >= 2
            and row[1] == "/ApplicationSpace"]
    if value is None:
        require(not rows, "Missing companion for the root disk's /ApplicationSpace mount")
    else:
        require(len(rows) == 1 and rows[0][:3] == [f"UUID={value}", "/ApplicationSpace", "btrfs"]
                and len(rows[0]) >= 4 and not {"noauto", "nofail", "ro"}.intersection(rows[0][3].split(",")),
                "Root mount and Application Space disk disagree")


def clone(source, work):
    """Only a newly created private disk may be attached to a staging VM."""
    value = identify(source)
    verify_root(work, value)
    if value:
        src, dst = source / DISK, work / DISK
        require(not os.path.lexists(dst), "Application Space destination already exists")
        subprocess.run(["cp", "--reflink=auto", "--sparse=always", "--", src, dst], check=True)
        require(not src.samefile(dst) and volume_id(dst) == value, "Application Space copy failed")
    return value


def export(work, destination, value):
    if not value:
        return
    src, dst = work / DISK, destination / DISK
    verify_root(work, value)
    require(volume_id(src) == value and not os.path.lexists(dst), "Wrong Application Space export")
    check_disk(src)
    # Host temporary storage and the VM directory may use different filesystems.
    if src.stat().st_dev == destination.stat().st_dev:
        src.rename(dst)
    else:
        subprocess.run(["cp", "--sparse=always", "--", src, dst], check=True)
        require(volume_id(dst) == value, "Application Space export mismatch")
        check_disk(dst)


def read_trust(work, path):
    """Retrieve only pinned policy/reader bytes. Do not restore links, metadata or owners."""
    path = str(path)
    require(path in (POLICY, READER), "Unexpected Thor trust path")
    disk = work / DISK
    require(disk.is_file(), 'Application Space image missing')
    relative = Path(path).relative_to("/ApplicationSpace")
    components = [part.replace(".", "[.]") for part in relative.parts]
    pattern = "^/(|" + "(|/".join(components) + ")" * len(components) + "$"
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        subprocess.run(["btrfs", "restore", "--path-regex", pattern, disk, tmp], check=True)
        file = Path(tmp) / relative
        require(file.resolve(strict=True) == file.absolute() and file.is_file()
                and file.stat().st_size <= 1024 * 1024, "Invalid Thor trust input")
        return file.read_bytes()


def install_migration(work):
    """Only invoked with a recovered raw clone and an empty work directory for this volume."""
    disk = work / DISK
    with disk.open("xb") as stream:
        stream.truncate(8 * 1024**3)
    subprocess.run(["mkfs.btrfs", "-L", "NordAppSpace", "-d", "single", "-m", "dup", disk],
                   stdout=sys.stderr, check=True)
    value = volume_id(disk)
    unit = "/etc/systemd/system/nord-migrate."
    script = "/usr/libexec/nord-appspace-migrate.py"
    files = {
        script: Path(__file__).with_name("appspace_guest.py").read_bytes(),
        unit + "target": b"[Unit]\nRequires=nord-migrate.service\nAfter=nord-migrate.service\n",
        unit + "service": (
            "[Unit]\nAfter=local-fs.target\nConditionKernelCommandLine=nord.migrate=" + value +
            "\nSuccessAction=poweroff\nFailureAction=poweroff\n"
            "[Service]\nType=oneshot\nTimeoutStartSec=240\nStandardOutput=tty\n"
            "StandardError=tty\nTTYPath=/dev/ttyS0\n"
            f"ExecStart=/usr/bin/python3 -IB {script} migrate {value}\n").encode(),
    }
    for target, data in files.items():
        require(b"Inode:" not in debug(work, f"stat {target}"), f"Unexpected guest file {target}")
        (work / "migration-input").write_bytes(data)
        debug(work, f"write migration-input {target}", True)
        require(debug(work, f"cat {target}") == data, f"Failed to stage {target}")
    return value


def finish_migration(work, value):
    verify_root(work, value)
    require(volume_id(work / DISK) == value, "Migrated volume UUID changed")
    for path in ("/usr/libexec/nord-appspace-migrate.py", "/etc/systemd/system/nord-migrate.service",
                 "/etc/systemd/system/nord-migrate.target"):
        debug(work, f"rm {path}", True)
        require(b"Inode:" not in debug(work, f"stat {path}"), "Migration helper was not removed")


def main(action, *args):
    work = Path.cwd()
    if action == "prepare":
        image, mode = args
        if mode == "foundation":
            # A Buildroot images directory is never a source for a companion disk.
            verify_root(work, None)
            print("new", install_migration(work))
            return
        src = Path(image).resolve(strict=True)
        value = clone(src.parent, work)
        if value:
            require(src.name == "nordos.qcow2", "Select the paired nordos.qcow2")
            print("existing", value)
        elif mode == "migrate":
            print("new", install_migration(work))
        else:
            print("legacy")
    elif action == "finish":
        finish_migration(work, *args)
    elif action == "export":
        export(work, Path(args[0]), args[1])
    elif action == "identify":
        print(identify(work) or "")
    else:
        raise ValueError("Invalid Application Space action")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Forge Application Space: {error}")
