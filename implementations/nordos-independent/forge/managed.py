"""Operate on an independent desktop copy while the caller holds desktop.exclusive."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import termios

import appspace
from managed_guest import UNIT, RESULT, USER, candidate_policy, valid_admin
from software import snapshot_inputs
from software_guest import require, standalone

HERE = Path(__file__).resolve().parent
UNIT_TEXT = b"""[Unit]
Description=Forge private desktop operation
ConditionKernelCommandLine=nord.forge
After=seatd.service dbus.service
SuccessAction=poweroff
FailureAction=poweroff
[Service]
Type=oneshot
TimeoutStartSec=600
StandardInput=tty-force
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS0
UMask=0077
ExecStart=/bin/sh -ec 'mkdir -m 700 /run/nord-forge && cd /run/nord-forge && tar xf /dev/vdb && exec python3 -IB managed_guest.py'
"""
BOOT = r"""
set -Eeuo pipefail
source "$1/desktop-qemu"
cmdline+=" systemd.mask=nord-development-desktop.service nord.forge=$3"
if [[ "$3" == dependency-reclamation || "$3" == replace-remove ]]; then
    cmdline+=" systemd.unit=rescue.target"
else
    cmdline+=" systemd.wants=$2"
fi
if [[ "$3" != install && "$3" != dependency-review && "$3" != dependency-pam ]]; then display=(-display none); fi
volume=()
if [[ -f application-space.raw ]]; then
    volume=(-drive if=virtio,format=raw,file=application-space.raw)
    if [[ -f user-space.raw ]]; then
        volume+=(-drive if=virtio,format=raw,file=user-space.raw)
    fi
fi
exec "${qemu[@]}" "${display[@]}" -kernel kernel -append "$cmdline" \
    -drive if=virtio,format=raw,file=guest.raw \
    -drive if=virtio,format=raw,readonly=on,file=transfer.tar "${volume[@]}"
"""


def package_inputs(thor, snapshot, name, report, args):
    """The package verifier has already checked the isolated application snapshot."""
    request = dict(admin=args.admin, artifact=args.sha256, key=args.publisher_key_sha256,
                   publisher=args.publisher, manifest=report["manifest"])
    replacement = getattr(args, "replace_sha256", None)
    if replacement:
        require(not report["manifest"]["dependencies"],
                "Dependent package replacement is not supported")
        request["replace"] = replacement

    files = [snapshot / item for item in ("package.npkg", "package.npkg.sig", "publisher.pem")]
    entries = getattr(args, "library", [])
    if args.command == "install" and report["manifest"]["dependencies"]:
        import managed_dependencies as transfer
        sys.path.insert(0, str(thor.parent))
        try:
            require(transfer.application_name(report, request) == name, "Application filename mismatch")
            files.extend(transfer.snapshot(snapshot, request, entries))
        finally:
            sys.path.pop(0)
        files.extend([HERE / "managed_dependencies.py", HERE / "appspace_guest.py"])
    else:
        require(not entries, "Only a dependent application can take --library")
        require(standalone(report, args.sha256, args.publisher_key_sha256, args.publisher) == name,
                "Package filename and manifest disagree")
    return request, files


def payload(work, thor, args):
    if args.admin is not None:
        require(valid_admin(args.admin), "Choose a separate administrator name, e.g. devadmin")
    request = dict(admin=args.admin)
    files = [HERE / "managed_guest.py", HERE / "software_guest.py"]
    if args.command == "configure-admin":
        phase = "configure"
    else:
        if args.command == "enroll-publisher":
            phase = "enroll"
        elif args.command == "catalog-add":
            phase = "catalog"
        else:
            require(args.command == "install", "Unknown application operation")
            phase = "check" if args.check_only else "install"
        snapshot, name, report = snapshot_inputs(work, thor, args, args.publisher)
        request, inputs = package_inputs(thor, snapshot, name, report, args)
        if phase == "catalog":
            require(args.admin and "nord-software" not in request["manifest"]["applications"],
                    "Provide a separate administrator and an application other than AppTorv")
            request["filename"] = name
        if getattr(args, "test_apptorv", False):
            require(phase == "install" and args.admin and
                    "nord-software" not in request["manifest"]["applications"],
                    "AppTorv needs a different target application and a separate administrator")
            if "replace" in request:
                require(request["replace"] == request["artifact"],
                        "A disposable reinstall requires the installed artifact")
            request["testAppTorv"] = True
        files.extend(inputs)
        print(f"Verified {name} ({args.sha256}) for {USER}", flush=True)
    return phase, request, files


def debug(work, command, *, write=False):
    return subprocess.check_output(
        ["debugfs", *(["-w"] if write else []), "-R", command, "guest.raw"], cwd=work)


def entries(work):
    # debugfs may exit zero even when the command failed. Check its actual output.
    listing = debug(work, f"ls -p {UNIT.parent}")
    names = {row.split(b"/")[5] for row in listing.splitlines()
             if row.startswith(b"/") and row.count(b"/") >= 6}
    require({b".", b"..", b"nord-development-desktop.service"} <= names,
            "Expected a managed NordOS desktop filesystem")
    return names


def clean_fs(work):
    subprocess.run(["e2fsck", "-fn", "guest.raw"], cwd=work, check=True)


def original(desktop, old):
    require(desktop.CURRENT.is_symlink() and desktop.CURRENT.resolve(strict=True) == old,
            "Active desktop selection changed")
    previous = os.readlink(desktop.PREVIOUS) if desktop.PREVIOUS.is_symlink() else None
    return (desktop.verify(old), previous, desktop.digest(old / "kernel"),
            desktop.digest(old / "build-info.txt"))


def copy_disk(work, old):
    for name in ("kernel", "build-info.txt"):
        shutil.copyfile(old / name, work / name)
    subprocess.run(["qemu-img", "convert", "-f", "qcow2", "-O", "raw",
                    old / "nordos.qcow2", "guest.raw"], cwd=work, check=True)
    raw = work / "guest.raw"
    require(not raw.is_symlink() and not raw.samefile(old / "nordos.qcow2"),
            "Expected an independent filesystem")
    rc = subprocess.run(["e2fsck", "-pf", "guest.raw"], cwd=work).returncode
    require(rc in (0, 1), "Failed to recover the desktop copy")
    appspace.clone(old, work)
    appspace.clone(old, work, user=True)


def stage_service(work):
    require(not entries(work).intersection({UNIT.name.encode(), RESULT.name.encode(),
            b"nord-software-test.service", b"nord-lifecycle-review.service", b"nord-preview.service"}),
            "Guest contains a previous operation or test service")
    (work / "unit").write_bytes(UNIT_TEXT)
    debug(work, f"write unit {UNIT}", write=True)
    require(debug(work, f"cat {UNIT}") == UNIT_TEXT, "Failed to stage the private service")
    clean_fs(work)


def boot(scripts, work, phase, request, files):
    maintenance = phase in ("dependency-reclamation", "replace-remove")
    if maintenance:
        require(
            sys.stdin.isatty() and sys.stdout.isatty(),
            "Maintenance operations require an interactive terminal",
        )
        require(
            (work / "application-space.raw").is_file()
            and not (work / "application-space.raw").is_symlink(),
            "Maintenance requires private Application Space",
        )
    nonce = secrets.token_hex(32)
    plan = work / "plan.json"
    plan.write_text(json.dumps(dict(request, phase=phase, nonce=nonce)))
    with tarfile.open(work / "transfer.tar", "w", format=tarfile.USTAR_FORMAT) as tar:
        for path in [plan, *files]:
            with path.open("rb") as data:
                entry = tarfile.TarInfo(path.name)
                entry.mode = 0o600
                entry.size = os.fstat(data.fileno()).st_size
                tar.addfile(entry, data)
    print(f"Starting {phase} on the private disk.", flush=True)

    if phase == "replace-remove":
        print(
            "Enter the rescue shell, then run:\n"
            "mkdir -m 700 /run/nord-forge && "
            "cd /run/nord-forge && tar xf /dev/vdb && "
            "python3 -IB managed_guest.py && systemctl poweroff",
            flush=True,
        )
    try:
        subprocess.run(["bash", "-c", BOOT, "forge", scripts, UNIT.name, phase],
                       cwd=work, check=True, timeout=660,
                       stdin=None if phase == "configure" or maintenance
                        else subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Guest timed out during {phase}") from exc
    clean_fs(work)
    # No serial output, shell exit or QEMU exit code constitutes an approval.
    require(debug(work, f"cat {RESULT}") == f"{phase} {nonce}\n".encode(),
            f"Guest did not confirm {phase}. See the guest output above.")
    debug(work, f"rm {RESULT}", write=True)
    require(RESULT.name.encode() not in entries(work), "Guest completion marker remains")


def promote(desktop, work, old, before):
    debug(work, f"rm {UNIT}", write=True)
    require(not entries(work).intersection({UNIT.name.encode(), RESULT.name.encode()}),
            "Refusing to retain a temporary service or result")
    clean_fs(work)
    generation = Path(tempfile.mkdtemp(prefix="desktop-", dir=desktop.ROOT))
    vm = generation / "vm"
    try:
        vm.mkdir(mode=0o700)
        for name in ("kernel", "build-info.txt"):
            shutil.copyfile(work / name, vm / name)
        disk = vm / "nordos.qcow2"
        subprocess.run(["qemu-img", "convert", "-f", "raw", "-O", "qcow2",
                        work / "guest.raw", disk], check=True)
        require(not disk.is_symlink() and not disk.samefile(old / disk.name), "Invalid new disk")
        value, user = appspace.volumes(old)
        appspace.export(work, vm, value)
        appspace.export(work, vm, user, user=True)
        desktop.verify(vm)
        require(appspace.volumes(vm) == (value, user), "Lost a Btrfs disk during promotion")
        require(original(desktop, old) == before,
                "Source desktop changed during the operation")
        desktop.switch(vm, old)
    finally:
        if vm.resolve() not in (desktop.CURRENT.resolve(), desktop.PREVIOUS.resolve()):
            shutil.rmtree(generation)


def read_trust(work, path):
    if os.path.lexists(work / appspace.DISK):
        return appspace.read_trust(work, path)
    return debug(work, f"cat {path}")


def review_grant(desktop, work, request, args):
    """Pin the entire policy transition before booting the development VM."""
    thor = desktop.PROJECTS / "NordThor"
    sys.path.insert(0, str(thor))
    try:
        from nord_thor.trust import SYSTEM_TRUST_PATH
        current = read_trust(work, SYSTEM_TRUST_PATH)
        request["policyBefore"] = args.policy_sha256
        proposed = candidate_policy(current, request)
    finally:
        sys.path.pop(0)
    digest = hashlib.sha256(proposed).hexdigest()
    manifest = request["manifest"]
    app, = manifest["applications"]
    print(f"Desktop policy SHA-256   {args.policy_sha256}")
    print(f"Proposed policy SHA-256  {digest}")
    print(f"Publisher                {request['publisher']}")
    print(f"Ed25519 key SHA-256      {request['key']}")
    print(f"Application package      {manifest['package']}")
    print(f"Application ID           {app}")
    print("This grant covers future versions. Existing grants stay separate.")
    print("No installation or account change is included.", flush=True)
    if args.approve_sha256 is None:
        return None
    require(args.approve_sha256 == digest, "Proposed policy does not match the reviewed digest")
    reader = "/ApplicationSpace/NordOS/System/Libraries/thor/nord_thor/trust.py"
    require(read_trust(work, reader) == (thor / "nord_thor/trust.py").read_bytes(),
            "Deploy the updated Thor reader first with ./forge deploy --rebuild")
    require(sys.stdin.isatty() and sys.stdout.isatty(), "Use an interactive terminal")
    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    confirmation = f"trust {app} {request['key'][:12]}"
    try:
        accepted = input(f"Type {confirmation} to approve this publisher grant: ")
    except EOFError:
        accepted = ""
    require(accepted == confirmation, "Publisher enrollment cancelled")
    request["policyAfter"] = digest
    return SYSTEM_TRUST_PATH


def run(desktop, args):
    require(desktop.CURRENT.is_symlink(), "Run forge deploy first")
    old = desktop.CURRENT.resolve(strict=True)
    before = original(desktop, old)
    with tempfile.TemporaryDirectory(dir=desktop.ROOT, prefix="operation-") as directory:
        work = Path(directory)
        phase, request, files = payload(work, desktop.PROJECTS / "NordThor/thor", args)
        if phase == "configure":
            require(sys.stdin.isatty() and sys.stdout.isatty(), "Use an interactive terminal")
            print(f"Create {args.admin} for PAM approvals. {USER} keeps its current privileges.")
        elif phase == "catalog":
            print("Adding a verified catalog offer. No installation or publisher grant is requested.")
        elif request.get("testAppTorv"):
            if request.get("replace"):
                print("First approve removal in the disposable copy. The active desktop stays unchanged.")
            print("Open AppTorv from the Dashboard, choose Catalog and click Install.")
            print(f"Approve Install and Publish as {args.admin}. Close the Dock when finished.")
        elif phase == "install":
            print(f"Review Install and Publish as {args.admin} for {USER} in QEMU.")
        if "libraries" in request:
            request["volume"] = appspace.identify(old)
            require(request["volume"], "Signed dependencies require paired Btrfs Application Space")
        copy_disk(work, old)
        if phase == "enroll":
            policy_path = review_grant(desktop, work, request, args)
            if policy_path is None:
                require(original(desktop, old) == before, "Desktop changed during preview")
                print("PASS: Preview only. No boot or persistent change.")
                return
        stage_service(work)
        if request.get("replace"):
            boot(desktop.SCRIPTS, work, "replace-remove", request, files)
        boot(desktop.SCRIPTS, work, phase, request, files)
        if phase == "check":
            print("PASS: Package and guest publisher policy verified. Copy discarded.")
            return
        if "libraries" in request or phase == "catalog":
            (work / "transfer.tar").unlink()
            files = [p for p in files if p.parent == HERE and p.suffix == ".py"]
        boot(desktop.SCRIPTS, work, "verify-" + phase, request, files)
        if phase == "catalog" and args.check_only:
            require(original(desktop, old) == before, "Catalog trial did not preserve its source")
            print("PASS: Catalog verified after reboot without transfer media. Copy discarded.")
            return
        if phase == "enroll":
            require(hashlib.sha256(read_trust(work, policy_path)).hexdigest() == request["policyAfter"],
                    "Guest policy changed after enrollment")
        if getattr(args, "test_apptorv", False):
            require(request.get("testAppTorv") and original(desktop, old) == before,
                    "AppTorv trial did not preserve its source")
            print("PASS: AppTorv installation verified after reboot. Copy discarded.")
            return
        promote(desktop, work, old, before)
    print("PASS: Verified after reboot. Use forge rollback to restore the previous desktop.")
