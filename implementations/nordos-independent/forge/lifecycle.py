"""Exercise the console and optional protected installer on a private clone."""
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time

import lifecycle_guest as fixture

# Same machine, acceleration and serial console as stage-desktop. QEMU gets
# relative paths inside the temporary directory, never the active disk.
BOOT = r"""
set -Eeuo pipefail
source "$1/desktop-qemu"
cmdline+=" nord.lifecycle=write systemd.mask=nord-development-desktop.service"
if [[ "$3" == yes ]]; then cmdline+=" nord.lifecycle.gui=1"; fi
if [[ "$2" == review ]]; then
    cmdline+=" systemd.wants=nord-lifecycle-review.service"
else
    cmdline+=" systemd.unit=rescue.target"
    display=(-display none)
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
    -drive if=virtio,format=raw,readonly=on,file=test.tar "${volume[@]}"
"""


def validate_review(operation, review):
    """Respond only to the pinned single-package test transaction."""
    item = review
    if operation == "install":
        plan = review["plan"]
        if (review["publisherPolicyVerified"] is not True or review["transactionRevalidated"] is not True
                or plan["installCount"] != 1 or plan["reuseCount"] != 0):
            raise ValueError("Unverified installation plan")
        item, = plan["packages"]
        if (item["action"] != "install" or item["applications"] != [fixture.APP]
                or item["package"] != fixture.APP or item["dependencies"]
                or item["architecture"] != fixture.ARCH):
            raise ValueError("Unexpected installation plan")
    elif operation == "remove":
        if (review["operation"] != operation or review["application"] != fixture.APP
                or review["package"] != fixture.APP or review["preserveUserData"] is not True
                or review["publisherKeySha256"] != fixture.KEY or review["architecture"] != fixture.ARCH):
            raise ValueError("Unexpected removal review")
    elif operation != "publish" or review["application"] != fixture.APP:
        raise ValueError("Unexpected publication review")
    if (item["artifactSha256"] != fixture.ARTIFACT or item["publisher"] != fixture.PUBLISHER
            or item["version"] != fixture.VERSION):
        raise ValueError("Review does not match the signed Nord Write fixture")


class Console:
    def __init__(self, phase):
        self.phase = phase
        self.step = "guest" if phase == "review" else "maintenance"
        self.expected = {"remove": ["remove"], "install": ["install", "publish"]}.get(phase, [])
        self.buffer = b""
        self.digest = None

    def feed(self, data):
        self.buffer = (self.buffer + data.replace(b"\r", b""))[-65536:]
        if (self.step == "maintenance" and b"Press Enter for system maintenance" in self.buffer
                and b"Control-D to continue)" in self.buffer):
            self.step = "shell"
            self.buffer = b""
            return b"\r"
        if self.step == "shell" and re.search(rb"(?:~ |/ |\n)# ", self.buffer):
            self.step = "guest"
            self.buffer = b""
            return (b"mkdir -m 755 /run/nord-lifecycle && cd /run/nord-lifecycle && "
                    b"tar xf /dev/vdb && python3 -IB lifecycle_guest.py " + self.phase.encode()
                    + b"; systemctl poweroff\r")
        if self.step != "guest":
            return
        prompt = re.search(rb"Type (\w+) to approve this transaction: ", self.buffer)
        if prompt:
            operation = prompt[1].decode()
            if not self.expected or operation != self.expected[0]:
                raise ValueError("Unexpected approval prompt on test console")
            before = self.buffer[:prompt.start()].rstrip()
            start = before.rfind(b"\n{\n")
            try:
                validate_review(operation, json.loads(before[start + 1:]))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Refusing unexpected {operation} review: {exc}") from exc
            self.expected.pop(0)
            self.buffer = self.buffer[prompt.end():]
            return operation.encode() + b"\r"
        match = re.search(rb"(?:^|\n)NORD-LIFECYCLE (\w+) ([0-9a-f]{64})\n", self.buffer)
        if match:
            if self.expected or match[1].decode() != self.phase or self.digest is not None:
                raise ValueError("Incorrect guest test sequence")
            self.digest = match[2]
            self.buffer = self.buffer[match.end():]


def boot(scripts, directory, phase, graphical):
    print(f"Nord Write test: {phase}", flush=True)
    if phase == "review":
        print("Review Install and Publish inside QEMU. The test powers off automatically.", flush=True)
    args = ["bash", "-c", BOOT, "forge", scripts, phase, "yes" if graphical else "no"]
    console = Console(phase)
    deadline = time.monotonic() + (360 if phase == "review" else 180)
    with selectors.DefaultSelector() as selector, subprocess.Popen(
        args, cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, bufsize=0,
    ) as vm:
        try:
            selector.register(vm.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise ValueError(f"Timeout during {phase} ({console.step})")
                chunk = os.read(vm.stdout.fileno(), 8192)
                if not chunk:
                    break
                reply = console.feed(chunk)
                if reply:
                    vm.stdin.write(reply)
            if vm.wait(timeout=10) or not console.digest:
                raise ValueError(f"Guest failed during {phase} ({console.step})")
            return console.digest
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            lines = console.buffer.decode(errors="replace").splitlines()
            tail = "\n".join(lines[-12:])
            for n, line in enumerate(lines):
                if "Traceback (most recent call last)" in line:
                    tail = "\n".join(lines[n:n + 14])
            raise ValueError(f"{exc}\nGuest output:\n{tail[:2000]}") from exc
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait()


def run(desktop, graphical):
    # Called under Forge's existing exclusive desktop lock.
    source = desktop.selected()
    if source is None:
        raise ValueError("No installed Forge desktop")
    original = source.resolve(strict=True)
    before = desktop.verify(original)
    try:
        with tempfile.TemporaryDirectory(prefix="write-test-", dir=desktop.ROOT) as tmp:
            work = Path(tmp)
            vm = work / "vm"
            env = dict(os.environ, NORD_VM_IMAGE=str(original / "nordos.qcow2"), NORD_DESKTOP_DIR=str(vm))
            env.pop("NORD_SESSION_UPDATE", None)
            subprocess.run([desktop.OS / "forge", "preview", "--create-vm"], env=env, check=True)
            if desktop.verify(vm)[:2] == before[:2] or vm.resolve() != vm:
                raise ValueError("Expected an independent desktop copy")
            script = Path(fixture.__file__)
            subprocess.run(["tar", "--owner=0", "--group=0", "--mode=0644", "-cf", work / "test.tar",
                            "-C", script.parent, script.name], check=True)
            baseline = boot(desktop.SCRIPTS, work, "remove", graphical)
            for phase in ("review" if graphical else "install", "verify"):
                if boot(desktop.SCRIPTS, work, phase, graphical) != baseline:
                    raise ValueError(f"Nord Write drafts changed across the {phase} boot")
            desktop.verify(vm)
    finally:
        if source.resolve(strict=True) != original or desktop.verify(original) != before:
            raise ValueError("Active VM changed during lifecycle test")
    print("PASS: Nord Write removal, signed reinstall, user discovery and draft preservation after reboot")
