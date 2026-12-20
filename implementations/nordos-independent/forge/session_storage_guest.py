"""Provision the desktop broker, or exercise it in Forge's throwaway boot."""
import os
from pathlib import Path
import pwd
import stat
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
        args = virtual_home_arguments(view, broker.virtual_home_mounts(view))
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
    else:
        sys.exit("Invalid session storage action")
