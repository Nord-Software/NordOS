"""Provision the desktop broker, or exercise it in Forge's throwaway boot."""
import fcntl
import os
from pathlib import Path
import pwd
import stat
import struct
import subprocess
import sys
import tempfile

LIB = "/ApplicationSpace/NordOS/System/Libraries"
sys.path[:0] = [LIB + "/user-api", LIB + "/kernel-api"]

from nord_user_api.document_portal import ExportedResource
from nord_user_api.document_writeback import DocumentTarget
from nord_user_api.resource_grants import ExecutionIdentity, ResourcePermissionError
from nord_user_api.resource_session import ResourceSession
from nord_user_api.session_storage import SessionStorage, provision
from nord_kernel_api.adapters.linux_virtual_home import virtual_home_arguments


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class ProbeAdapter:
    """Keep the grant local to this test. No desktop portal required at boot."""

    def export(self, descriptor, grant):
        self.path = Path(os.readlink(f"/proc/self/fd/{descriptor}"))
        self.active = True
        return ExportedResource(grant, "abcd")

    def list_connections(self, grant):
        return ["abcd"] if self.active else []

    def revoke_connection(self, grant, identifier):
        self.active = False


def first_shared_extent(path):
    """Read the first extent with Linux FS_IOC_FIEMAP and FIEMAP_FLAG_SYNC."""
    header = struct.Struct("=QQIIII")
    extent = struct.Struct("=QQQQQIIII")
    buf = bytearray(header.size + extent.size)
    header.pack_into(buf, 0, 0, (1 << 64) - 1, 1, 0, 1, 0)
    with path.open("rb") as stream:
        fcntl.ioctl(stream.fileno(), 0xC020660B, buf, True)
    logical, address, length, _, _, flags, *_ = extent.unpack_from(buf, header.size)
    require(header.unpack_from(buf)[3] == 1 and logical == 0 and address and length
            and flags & 0x2000 and not flags & (2 | 4 | 0x200 | 0x800),
            "Expected a shared, allocated first extent")
    return address


def check_shared(source, copy):
    a, b = source.stat(), copy.stat()
    require(a.st_dev == b.st_dev and a.st_ino != b.st_ino and a.st_nlink == b.st_nlink == 1
            and a.st_size == b.st_size and first_shared_extent(source) == first_shared_extent(copy),
            "Expected independent files sharing Btrfs data")


def exercise_reflinks():
    # Test the large logical size on the small development disk. The nonzero
    # prefix exercises real extents as well as the sparse tail.
    with tempfile.TemporaryDirectory(dir=Path.home() / "Documents") as folder:
        sample = Path(folder) / "sample.wav"
        data = os.urandom(256 * 1024)
        sample.write_bytes(data)
        sample.chmod(0o640)
        library = Path(folder) / "library.wav"
        with library.open("xb") as stream:
            stream.write(data)
            stream.truncate(100 * 1024 ** 3)
        snapshot = ResourceSession(ExecutionIdentity.create("forge-library"), ProbeAdapter())
        editor = ResourceSession(ExecutionIdentity.create("forge-editor"), ProbeAdapter())
        parent = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
        try:
            snapshot.create_directory_snapshot(parent, "Samples")
            with sample.open("rb") as source:
                target = DocumentTarget.capture(Path.home(), sample, source.fileno(), parent)
                editor.create_working_copy(source.fileno(), sample.name, target=target)
        finally:
            os.close(parent)
        tree = snapshot.adapter.path
        work = editor.adapter.path
        check_shared(library, tree / library.name)
        check_shared(sample, work)
        with work.open("r+b") as stream:
            stream.write(b"mix")
        require(sample.read_bytes() == data, "Unsaved edit reached original")
        editor.commit_document("abcd")
        check_shared(work, sample)
        require(sample.read_bytes() == b"mix" + data[3:] and (tree / sample.name).read_bytes() == data
                and stat.S_IMODE(sample.stat().st_mode) == 0o640, "Save changed snapshot or metadata")
        editor.close()
        snapshot.close()
        require(not work.exists() and not tree.exists(), "Reflink session cleanup failed")
    print("PASS: User Space reflinks verified for 100 GiB sparse snapshot, edit and save", flush=True)


def exercise():
    sessions, recovery = SessionStorage().directories()
    identity = ExecutionIdentity.create("forge-probe")
    adapter = ProbeAdapter()
    broker = ResourceSession(identity, adapter)
    with tempfile.TemporaryDirectory(dir=Path.home() / "Documents") as folder:
        original = Path(folder) / "sample.txt"
        original.write_bytes(b"original")
        parent = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
        try:
            with original.open("rb") as source:
                target = DocumentTarget.capture(Path.home(), original, source.fileno(), parent)
                broker.create_working_copy(source.fileno(), original.name, target=target,
                                           sync_on_close=True, projection_parent="Documents")
        finally:
            os.close(parent)
        work = adapter.path.parent.parent
        require(work.parent == sessions and work.stat().st_dev == original.stat().st_dev,
                "Expected private same-volume storage")
        relative = Path("Documents/sample.txt")
        view = {relative: Path("/run/nord/user-space/Session/abcd/sample.txt")}
        args = virtual_home_arguments(
            view, broker.virtual_home_mounts(view),
            resource_identities=(broker.grant.isolation_identity.rsplit(".s", 1)[0],
                                 broker.grant.isolation_identity),
        )
        # Exercise the production virtual home mapping in a private mount namespace.
        subprocess.run([
            "/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-net",
            "--die-with-parent", "--cap-drop", "ALL", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
            "--dev", "/dev", "--proc", "/proc", *args, "--remount-ro", "/",
            "--chdir", "/home/nord", "--", "/bin/sh", "-ec",
            'test ! -e /UserSpace && test "$(cat Documents/sample.txt)" = original && '
            'printf edited > Documents/sample.txt'
        ], check=True)
        require(original.read_bytes() == b"original" and adapter.path.read_bytes() == b"edited",
                "Write crossed the broker boundary")
        original.write_bytes(b"outside edit")
        try:
            broker.close()
        except ResourcePermissionError as error:
            require("recovery copy preserved" in str(error), str(error))
        else:
            raise ValueError("Expected a save conflict")
        result, = recovery.glob(f"sample.txt.conflict-{identity.session.hex}-*.recovery")
        require(result.read_bytes() == b"edited" and stat.S_IMODE(result.stat().st_mode) == 0o600
                and original.read_bytes() == b"outside edit" and not work.exists() and not adapter.active,
                "Recovery, revocation or cleanup failed")
        result.unlink()
    print("PASS: Private User Space session, confined edit and conflict recovery verified", flush=True)


def exercise_projection():
    """Use the real portal and native launcher under the desktop account."""
    from nord_kernel_api import KernelAPI
    from nord_user_api.connections import ConnectionRegistry
    from nord_user_api.linux_resource_execution import LinuxResourceExecution
    from nord_user_api.permission_manager import PermissionManager
    from nord_user_api.permission_registry import PermissionRegistry

    name = "forge-music"
    with tempfile.TemporaryDirectory(dir=Path.home() / "Documents") as personal, \
            tempfile.TemporaryDirectory() as lab:
        root = Path(personal)
        library = root / "Samples"
        (library / "Kit" / "Empty").mkdir(parents=True)
        sound = library / "Kit" / "Kick.wav"
        sound.write_bytes(os.urandom(256 * 1024))
        (library / ".private").write_text("hidden")
        (root / "Unshared").write_text("private")
        project = root / "Project"
        project.write_text("initial")
        registry = PermissionRegistry(Path(lab) / "permissions" / "test.db")
        manager = PermissionManager(lambda request: False, registry)
        identifier = manager.grant_directory_permission(name, library, read_only=True)
        manager.grant_document_permission(name, project)
        app, data = Path(lab) / "app", Path(lab) / "data"
        app.mkdir(mode=0o700)
        data.mkdir(mode=0o700)
        launcher = app / "launch"
        launcher.write_text("""#!/usr/bin/python3
import errno
import os
from pathlib import Path
import sys
root = Path.home() / "Documents" / sys.argv[1]
assert Path.home() == Path("/home/nord")
assert all(not Path(p).exists() for p in ("/UserSpace", "/ApplicationSpace", "/KernelSpace"))
assert not (root / "Unshared").exists()
library = root / "Samples"
assert not (library / ".private").exists()
assert (library / "Kit/Empty").is_dir()
sound = library / "Kit/Kick.wav"
assert len(sound.read_bytes()) == 256 * 1024
for path in (sound, library / "new.wav"):
    try:
        path.write_bytes(b"denied")
    except OSError as error:
        assert error.errno == errno.EROFS
    else:
        raise RuntimeError("Writable library")
assert (root / "Project").read_text() == "initial"
(root / "scratch").write_text("mix")
os.replace(root / "scratch", root / "Project")
""")
        launcher.chmod(0o700)
        def execution():
            return LinuxResourceExecution(name, permission_manager=manager,
                                          registry=ConnectionRegistry(Path(lab) / "connections"))

        with execution() as running:
            options = running.kernel_options()
            snapshot = options["virtual_home_mounts"][library.relative_to(Path.home())].source
            check_shared(sound, snapshot / "Kit" / sound.name)
            status = KernelAPI().execute_confined(app, "launch", data, [root.name], **options)
            require(status == 0, "Confined virtual home probe failed")
        require(project.read_text() == "mix" and not snapshot.exists()
                and not (library / "new.wav").exists(), "Incorrect writeback or cleanup")
        require(manager.revoke_directory_permission(name, identifier), "Could not revoke library")
        with execution() as running:
            mounts = running.kernel_options().get("virtual_home_mounts", {})
            require(library.relative_to(Path.home()) not in mounts, "Revoked library reappeared")
    print("PASS: Confined read-only library, project save and revocation verified", flush=True)


if __name__ == "__main__":
    account = pwd.getpwnam("nordtest")
    if sys.argv[1:] == ["provision"]:
        require(os.geteuid() == 0 and account.pw_dir == "/UserSpace/Home/nordtest",
                "Expected the development desktop")
        provision(account.pw_uid)
    elif sys.argv[1:] == ["check"]:
        require(os.geteuid() == account.pw_uid != 0 and Path.home() == Path(account.pw_dir)
                and "nord.forge-smoke" in Path("/proc/cmdline").read_text().split(),
                "Expected a snapshot boot as nordtest")
        exercise()
        exercise_reflinks()
        exercise_projection()
    else:
        sys.exit("Invalid session storage action")
