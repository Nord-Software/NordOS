"""Exercise the protected Nord Software installer on a throwaway desktop."""
import io
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tarfile
import tempfile
import termios
import time

from software_guest import APP, require, validate

HERE = Path(__file__).resolve().parent
UNIT = b"""[Unit]
Description=Disposable Nord Software test
ConditionKernelCommandLine=nord.software
After=seatd.service dbus.service
SuccessAction=poweroff
FailureAction=poweroff
[Service]
Type=oneshot
TimeoutStartSec=infinity
StandardInput=tty-force
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS0
ExecStart=/bin/sh -ec 'mkdir -m 700 /run/nord-software-test && cd /run/nord-software-test && tar xf /dev/vdb && exec python3 -IB software_guest.py'
"""

BOOT = r"""
set -Eeuo pipefail
source "$1/desktop-qemu"
cmdline+=" systemd.mask=nord-development-desktop.service nord.software=$2"
if [[ "$2" == remove || "$2" == provision ]]; then
    cmdline+=" systemd.unit=rescue.target"
    display=(-display none)
else
    cmdline+=" systemd.wants=nord-software-test.service"
fi
volume=()
if [[ -f vm/application-space.raw ]]; then
    volume=(-drive if=virtio,format=raw,file=vm/application-space.raw)
    if [[ -f vm/user-space.raw ]]; then
        volume+=(-drive if=virtio,format=raw,file=vm/user-space.raw)
    fi
fi
exec "${qemu[@]}" "${display[@]}" -kernel vm/kernel -append "$cmdline" \
    -drive if=virtio,format=qcow2,file=vm/nordos.qcow2 \
    -drive if=virtio,format=raw,readonly=on,file=software.tar "${volume[@]}"
"""


def snapshot_inputs(work, thor, args, publisher):
    """Snapshot a fixed set of files, authenticate that snapshot, then transfer it."""
    for item in (args.sha256, args.publisher_key_sha256):
        require(re.fullmatch("[0-9a-f]{64}", item), "Expected a SHA-256 digest")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", publisher), "Invalid publisher")
    directory = Path(args.artifacts).resolve(strict=True)
    found = list(directory.glob("*.npkg"))
    require(len(found) == 1, "Select a directory with one .npkg")
    package = found[0]
    snapshot = work / "transfer"
    snapshot.mkdir(mode=0o700)
    for src, dest in ((package, "package.npkg"), (package.with_suffix(".npkg.sig"), "package.npkg.sig"),
                      (directory / "publisher.pem", "publisher.pem")):
        require(not src.is_symlink() and src.is_file(), f"Missing or invalid {src}")
        shutil.copyfile(src, snapshot / dest)
    public = subprocess.check_output(["/usr/bin/openssl", "pkey", "-pubin", "-pubout",
                                      "-in", snapshot / "publisher.pem"])
    require(public == (snapshot / "publisher.pem").read_bytes(), "Expected only a public key")
    env = dict(os.environ, PATH="/usr/bin:/bin")
    env.pop("PYTHONHOME", None)
    report = json.loads(subprocess.check_output([
        thor, "verify", snapshot / "package.npkg", "--signature", snapshot / "package.npkg.sig",
        "--public-key", snapshot / "publisher.pem", "--publisher", publisher, "--architecture", "x86_64",
    ], cwd=thor.parent, env=env))
    return snapshot, package.name, report


def transfer(work, thor, args):
    pins = dict(artifact=args.sha256, key=args.publisher_key_sha256, replace=args.replace_sha256)
    require(args.replace_sha256 is None or re.fullmatch("[0-9a-f]{64}", args.replace_sha256),
            "Expected a SHA-256 digest")
    snapshot, filename, report = snapshot_inputs(work, thor, args, APP)
    require(validate(report, pins["artifact"], pins["key"]) == filename,
            "Package filename and signed version disagree")
    (snapshot / "expected.json").write_text(json.dumps(pins))
    with tarfile.open(work / "software.tar", "w", format=tarfile.USTAR_FORMAT) as tar:
        for path in [snapshot / name for name in ("package.npkg", "package.npkg.sig",
                                                  "publisher.pem", "expected.json")] + [
                HERE / "software_guest.py", HERE / "lifecycle_guest.py"]:
            with path.open("rb") as data:
                info = tarfile.TarInfo(path.name)
                info.size = os.fstat(data.fileno()).st_size
                tar.addfile(info, data)
    print(f"PASS: Verified {filename} ({args.sha256})", flush=True)


def prepare(desktop, work, image, provision_admin=False):
    """Use the deployment builder without ever calling desktop.switch()."""
    env = os.environ.copy()
    record = desktop.read_record(image.parent / "build-info.txt")

    if "FoundationRoot" in record:
        runtime, _ = desktop.desktop_paths(record)
        desktop.foundation_environment(
            env, runtime, record["FoundationManifest"])
        env["NORD_MIGRATE_APPSPACE"] = "refresh-foundation"

    subprocess.run(
        [desktop.OS / "forge", "test"],
        env=env, check=True)

    stage = HERE.parent / "development/stage-authorization"
    env["NORD_BUILT_COMPOSITOR"] = str(
        Path(env["NORD_FORGE_ROOT"]) / "compositor/nord-wayland")
    result = subprocess.check_output([stage, work / "session"], env=env, text=True)
    update = work / "session.tar"
    shutil.copyfile(result.splitlines()[-1], update)
    # Only the throwaway image gets this unit. No boot enables it.
    with tarfile.open(update, "a") as tar:
        unit = tarfile.TarInfo("etc/systemd/system/nord-software-test.service")
        unit.size = len(UNIT)
        tar.addfile(unit, io.BytesIO(UNIT))
        if provision_admin:
            busybox = Path(env.get("NORD_RUNTIME_ROOT", str(Path(os.environ["NORD_BUILD_ROOT"]) / "runtime"))) / "target/usr/bin/busybox"
            require(busybox.is_file(), "Rebuild the NordOS runtime first")
            entry = tar.gettarinfo(str(busybox), "usr/bin/busybox")
            entry.uid = entry.gid = 0
            entry.uname = entry.gname = "root"
            entry.mode = 0o4755
            with busybox.open("rb") as binary:
                tar.addfile(entry, binary)
    env.update(NORD_VM_IMAGE=str(image), NORD_DESKTOP_DIR=str(work / "vm"),
               NORD_SESSION_UPDATE=str(update))
    subprocess.run([desktop.SCRIPTS / "stage-desktop", "--create-vm"], env=env, check=True)


class RemovalConsole:
    """Start the test at the rescue shell. Leave the decision to the operator."""

    def __init__(self, work, digest):
        self.key = json.loads((work / "transfer/expected.json").read_bytes())["key"]
        self.digest = digest
        self.step = "maintenance"
        self.buffer = b""

    def feed(self, data):
        self.buffer = (self.buffer + data.replace(b"\r", b""))[-65536:]
        if (self.step == "maintenance" and b"Press Enter for system maintenance" in self.buffer
                and b"Control-D to continue)" in self.buffer):
            self.step, self.buffer = "shell", b""
            return b"\r"
        if self.step == "shell" and re.search(rb"(?:~ |/ |\n)# ", self.buffer):
            self.step, self.buffer = "review", b""
            return (b"mkdir -m 700 /run/nord-software-test && cd /run/nord-software-test && "
                    b"tar xf /dev/vdb && python3 -IB software_guest.py; systemctl poweroff\r")
        prompt = re.search(rb"Type (\w+) to approve this transaction: ", self.buffer)
        if prompt:
            require(self.step == "review" and prompt[1] == b"remove", "Unexpected approval request")
            before = self.buffer[:prompt.start()].rstrip()
            item = json.loads(before[before.rfind(b"\n{\n") + 1:])
            require(isinstance(item, dict) and item.get("operation") == "remove"
                    and item.get("application") == item.get("package") == item.get("publisher") == APP
                    and item.get("architecture") == "x86_64" and item.get("preserveUserData") is True
                    and item.get("artifactSha256") == self.digest and item.get("publisherKeySha256") == self.key,
                    "Removal review differs from the selected Nord Software package")
            self.step, self.buffer = "waiting", b""

    def answer(self, line):
        require(self.step == "waiting", "No pending removal review")
        self.step = "approved" if line in ("remove\n", "remove\r\n", "remove\r") else "declined"
        return b"remove\r" if self.step == "approved" else b"no\r"


def normalize_console(data):
    """Remove terminal control sequences from serial output."""
    data = data.replace(b"\r", b"")
    data = re.sub(rb"\x1bP.*?\x1b\\", b"", data, flags=re.DOTALL)
    return re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", data)


def boot(scripts, work, phase, digest):
    """Relay the serial console. Only the operator can answer approval prompts."""
    cmd = ["bash", "-c", BOOT, "forge", scripts, phase]
    rescue = RemovalConsole(work, digest) if phase == "remove" else None
    deadline = time.monotonic() + 600 if phase in ("remove", "review") else None
    marker = f"\nNORD-SOFTWARE {phase} {digest}\n".encode()
    tail = b""
    passed = False
    started = False
    with subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE if rescue else None,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0) as vm:
        try:
            while True:
                readers = [vm.stdout]
                if rescue and rescue.step == "waiting":
                    readers.append(sys.stdin)
                remaining = max(0, deadline - time.monotonic()) if deadline else None
                ready, _, _ = select.select(readers, [], [], remaining)
                require(ready and remaining != 0, f"Timed out during {phase}")
                if vm.stdout not in ready:
                    vm.stdin.write(rescue.answer(sys.stdin.readline()))
                    continue
                block = os.read(vm.stdout.fileno(), 8192)
                if not block:
                    break
                sys.stdout.buffer.write(bytes(
                    byte for byte in block
                    if byte in (9, 10, 13) or 32 <= byte <= 126
                ))
                sys.stdout.buffer.flush()
                if rescue:
                    previous_step = rescue.step
                    reply = rescue.feed(block)
                    if reply:
                        vm.stdin.write(reply)
                    if previous_step != "waiting" and rescue.step == "waiting":
                        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
                        print(
                            "\n[Forge] Removal transaction verified. "
                            "Type remove to approve: ",
                            end="", flush=True
                        )
                tail += block.replace(b"\r", b"")
                clean = normalize_console(tail)
                passed |= marker in clean
                started |= b"===== ISOLATED SESSION STARTED =====" in clean
                tail = tail[-256:]
            require(vm.wait(timeout=10) == 0 and passed and (phase != "verify" or started)
                    and (not rescue or rescue.step == "approved"),
                    f"Nord Software {phase} did not complete. See guest output above.")
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"Guest did not stop after {phase}") from error
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait()


def provision(scripts, work):
    """Interactive administrator setup on the disposable rescue disk."""
    print(
        "Provisioning disposable VM administrator. "
        "Enter the rescue shell when prompted.",
        flush=True,
    )
    print(
        "At the guest root shell, run:\n"
        "mkdir -m 700 /run/nord-software-test && "
        "cd /run/nord-software-test && "
        "tar xf /dev/vdb && python3 -IB software_guest.py\n"
        "After successful provisioning, run: systemctl poweroff",
        flush=True,
    )
    subprocess.run(
        ["bash", "-c", BOOT, "forge", scripts, "provision"],
        cwd=work,
        check=True,
    )


def identity(file):
    info = file.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def run(desktop, args):
    # workspace.py holds the normal Forge desktop lock throughout.
    with tempfile.TemporaryDirectory(prefix="software-test-", dir=desktop.ROOT) as tmp:
        work = Path(tmp).resolve()
        transfer(work, desktop.PROJECTS / "NordThor/thor", args)
        if args.check_only:
            return
        active = desktop.selected()
        require(args.image or active, "Specify --image or prepare a Forge desktop")
        image = (Path(args.image) if args.image else active / "nordos.qcow2").resolve(strict=True)
        require(image.is_file() and sys.stdin.isatty(), "Expected a qcow2 and an interactive terminal")

        import appspace

        def originals():
            return (identity(image), appspace.identity(image.parent),
                    appspace.identity(active) if active else (),
                    desktop.CURRENT.resolve(), desktop.PREVIOUS.resolve(),
                    identity(active / "nordos.qcow2") if active else None)

        before = originals()
        print(f"Preparing a disposable copy of {image}", flush=True)
        try:
            if getattr(args, "provision_test_admin", False):
                prepare(desktop, work, image, provision_admin=True)
            else:
                prepare(desktop, work, image)
            vm = work / "vm"
            disk = vm / "nordos.qcow2"
            require(disk.resolve() == disk and not disk.samefile(image)
                    and (not active or not disk.samefile(active / "nordos.qcow2")),
                    "Expected a new, independent desktop disk")
            desktop.verify(vm)
            if getattr(args, "provision_test_admin", False):
                provision(desktop.SCRIPTS, work)
                desktop.verify(vm)
            if args.replace_sha256 is not None:
                print("Rescue boot. Review the removal in this terminal when prompted.", flush=True)
                boot(desktop.SCRIPTS, work, "remove", args.replace_sha256)
                desktop.verify(vm)
            print("Review Install and Publish in QEMU.", flush=True)
            boot(desktop.SCRIPTS, work, "review", args.sha256)
            desktop.verify(vm)
            print("Rebooting the copy. Check Nord Software, then click Close in the Dock.", flush=True)
            boot(desktop.SCRIPTS, work, "verify", args.sha256)
            desktop.verify(vm)
        finally:
            require(before == originals(), "A source disk or managed desktop pointer changed")
    print("PASS: Protected installation, publication and user discovery after reboot. Copy discarded.")
