#!/usr/bin/env python3

import argparse
import grp
import hashlib
import os
import pwd
import re
import secrets
import select
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

COMPOSITOR = "/usr/bin/nord-wayland"

SHELL = "/ApplicationSpace/System/Services/NordShell/nord-shell"

GALLERY = (
    "/ApplicationSpace/NordOS/Applications/"
    "NordToolkitGallery/nord-toolkit-gallery"
)

parser = argparse.ArgumentParser(description="NordOS isolated development session")
startup = parser.add_mutually_exclusive_group()
startup.add_argument("--no-gallery", action="store_true",
                     help="Launch the desktop without the Toolkit Gallery")
startup.add_argument("--launch-application", metavar="ID",
                     help="Start a registered application through the User API in place of the gallery")
parser.add_argument("--live-demo", action="store_true",
                    help="Enable the gallery and lock channels on the disposable live ISO")
parser.add_argument("--desktop-user", default="nordtest",
                    help="Account selected by the development session authority")
parser.add_argument("--installation-admin", help="Separate PAM account for one request")
mode = parser.add_mutually_exclusive_group()
mode.add_argument(
    "--exit-with-shell", action="store_true",
    help="End the development session when the Dock closes",
)
mode.add_argument(
    "--review-installations", action="store_true",
    help="Review pending Heimdall requests for this session using PAM",
)
mode.add_argument(
    "--catalog-package", action="append", nargs=3, metavar=("FILE", "PUBLISHER", "SHA256"),
    help="Offer a pinned local package to AppTorv for one protected review",
)
mode.add_argument("--review-request", help="Review one Heimdall request and end the session")
mode.add_argument(
    "--broker-preview", action="store_true",
    help="Test Install and Publish decisions using dummy input only",
)
mode.add_argument(
    "--dependency-preview", action="store_true",
    help="Test the protected library review with sample data and dummy digits only",
)
options = parser.parse_args()
if options.live_demo and not (
    options.no_gallery and options.exit_with_shell and options.desktop_user == "nordtest"
    and {"nord.live", "nord.softglass-demo"} <= set(Path("/proc/cmdline").read_text().split())
):
    parser.error("The demo requires the disposable live boot and desktop-only startup")
if options.dependency_preview and not options.no_gallery:
    parser.error("Use --no-gallery with the dependency preview")
previewing = options.broker_preview or options.dependency_preview
delegated = options.review_request is not None or options.catalog_package is not None
if delegated != (options.installation_admin is not None):
    parser.error("A single review or AppTorv session requires a separate --installation-admin")
if delegated and (
    (options.review_request is not None and not re.fullmatch("[0-9a-f]{32}", options.review_request))
    or not re.fullmatch("[A-Za-z_][A-Za-z0-9_.-]{0,63}", options.installation_admin)
    or not options.no_gallery
):
    parser.error("A single review requires --no-gallery and valid request and administrator identities")
reviewing = options.review_installations or delegated
if options.launch_application is not None and not re.fullmatch(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", options.launch_application
):
    parser.error("Expected a registered application ID.")

if os.geteuid() != 0:
    raise SystemExit("The isolated launcher requires system authority.")

desktop = pwd.getpwnam(options.desktop_user)
authority = pwd.getpwnam("nord-compositor")

if (
    0 in (desktop.pw_uid, desktop.pw_gid, authority.pw_uid, authority.pw_gid)
    or desktop.pw_dir != f"/UserSpace/Home/{desktop.pw_name}"
    or authority.pw_uid == desktop.pw_uid
    or authority.pw_gid == desktop.pw_gid
):
    raise SystemExit("Invalid isolated session accounts.")


def review_identities(admin_name):
    request_group = grp.getgrnam("nord-app-request").gr_gid
    admin_group = grp.getgrnam("nord-admin").gr_gid
    groups = os.getgrouplist(desktop.pw_name, desktop.pw_gid)
    if request_group <= 0 or admin_group <= 0 or request_group == admin_group or request_group not in groups:
        raise ValueError("This desktop cannot submit installation requests.")
    if admin_name is not None:
        administrator = pwd.getpwnam(admin_name)
        if (administrator.pw_uid in (0, desktop.pw_uid, authority.pw_uid)
                or administrator.pw_gid == 0 or admin_group in groups
                or administrator.pw_name != admin_name
                or admin_group not in os.getgrouplist(administrator.pw_name, administrator.pw_gid)):
            raise ValueError("Expected a separate installation administrator.")
        return [], ["--administrator-uid", str(administrator.pw_uid)]
    if admin_group not in groups:
        raise ValueError("This desktop cannot authorize installations.")
    return [request_group], []


def review_module():
    system = Path("/ApplicationSpace/NordOS/System")
    sys.path[:0] = [str(system / "Libraries" / name) for name in ("thor", "kernel-api", "user-api")]
    sys.path.insert(0, str(system / "Services/Heimdall"))
    from nord_user_api import software_review
    return software_review


desktop_groups = []
review_args = []
catalog = None
catalog_server = None
if reviewing:
    desktop_groups, review_args = review_identities(options.installation_admin)
    if options.review_request is not None:
        review_args.extend(["--request-id", options.review_request])
    if options.catalog_package:
        catalog = review_module().CatalogReview(options.catalog_package)
elif options.exit_with_shell and options.no_gallery and not options.live_demo:
    # The normal desktop can start even when the optional catalog cannot be trusted.
    index = Path("/ApplicationSpace/NordOS/System/Installation/Thor/apptorv-catalog.json")
    if os.path.lexists(index):
        try:
            module = review_module()
            saved = module.read_catalog(desktop)
            _, review_args = review_identities(saved["admin"])
            candidate = module.CatalogReview(saved["offers"], key=saved["key"])
            reviewing = candidate.has_available()
            catalog = candidate
            print(f"AppTorv: verified {len(catalog.candidates)} persistent offer(s).", flush=True)
        except Exception as error:
            print(f"AppTorv: ignoring invalid catalog ({type(error).__name__}).", flush=True)

processes = []
lock_thread = None


def session_account(shell):
    # The launcher created this child and has not reaped it. Never select a
    # session by scanning arbitrary processes or trusting a requester.
    # The namespace bootstrap drops root before exec. NordShell and the
    # requesting desktop account are distinct, supervisor-selected identities.
    deadline = time.monotonic() + 5
    while shell.poll() is None:
        status = Path(f"/proc/{shell.pid}/status").read_text()
        ids = next(line.split()[1:] for line in status.splitlines() if line.startswith("Uid:"))
        if ids == [str(shell_account.pw_uid)] * 4:
            if (pwd.getpwuid(shell_account.pw_uid) != shell_account
                    or pwd.getpwuid(desktop.pw_uid) != desktop):
                raise RuntimeError("Session account changed")
            return desktop
        if ids != ["0"] * 4 or time.monotonic() >= deadline:
            raise RuntimeError("Unexpected shell identity")
        time.sleep(0.02)
    raise RuntimeError("Desktop session exited")


def preview(channel, shell):
    channel.settimeout(100)
    for action, expected in (("Install", "approved"), ("Publish", "cancelled")):
        account = session_account(shell)
        nonce = secrets.token_hex(16)
        details = f"{account.pw_name}\n{action}\nNord Consent Demo"
        digest = hashlib.sha256(f"{nonce}\n{details}".encode("ascii")).hexdigest()
        packet = f"NORD-AUTH-PREVIEW-1\n{nonce}\n{digest}\n{details}".encode("ascii")
        print(f"Preview {action} as {account.pw_name} (expect {expected})", flush=True)
        if channel.send(packet) != len(packet):
            raise RuntimeError("Incomplete authorization preview")
        result = f"NORD-AUTH-RESULT-1\n{nonce}\n{digest}\n{expected}".encode("ascii")
        if channel.recv(len(result) + 1) != result:
            raise RuntimeError("Unexpected authorization preview response")
        print(f"PASS: {action} {expected}, nonce and digest matched", flush=True)


def dependency_preview(channel, shell):
    """Fixed data on the dedicated preview channel. No credential fd or PAM."""
    libraries = ("audio", "canvas", "color", "document", "font", "image", "layout", "text")
    channel.settimeout(100)
    for operation, expected in (("Install", "approved"), ("Publish", "cancelled")):
        account = session_account(shell)
        nonce = secrets.token_hex(32)
        installing = operation == "Install"
        rows = []
        for i, name in enumerate(libraries):
            kind = ("install" if i % 2 == 0 else "reuse") if installing else "private"
            rows.extend([kind, "sample-" + name, "1.0." + str(i),
                         hashlib.sha256(name.encode("ascii")).hexdigest()])
        fields = [account.pw_name, operation, "sample-editor", "forge-preview", "1.0",
                  "sample-editor", hashlib.sha256(b"sample-editor").hexdigest(),
                  "install" if installing else "private", hashlib.sha256(operation.encode()).hexdigest(),
                  str(len(libraries)), *rows]
        body = "\n".join(fields)
        digest = hashlib.sha256((nonce + "\n" + body).encode("ascii")).hexdigest()
        packet = f"NORD-AUTH-PREVIEW-3\n{nonce}\n{digest}\n{body}".encode("ascii")
        result = f"NORD-AUTH-PREVIEW-RESULT-3\n{nonce}\n{digest}\n{operation}\n{expected}".encode("ascii")
        if channel.send(packet) != len(packet):
            raise RuntimeError("Incomplete library preview")
        reply, _, flags, _ = channel.recvmsg(len(result) + 1)
        if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or not reply:
            raise RuntimeError(f"{operation} preview channel closed or response truncated")
        if reply != result:
            if reply == result.rsplit(b"\n", 1)[0] + b"\ncancelled":
                raise RuntimeError(f"{operation} preview cancelled, timed out, or could not display")
            raise RuntimeError(f"Unexpected {operation} preview response, expected {expected}")
        print(f"PASS  {operation} preview {expected}, nonce and digest matched", flush=True)


def launch(command, account, environment, groups=(), **options):
    process = subprocess.Popen(
        command,
        user=account.pw_uid,
        group=account.pw_gid,
        extra_groups=list(groups),
        env=environment,
        cwd="/",
        **options,
    )

    processes.append(process)
    return process


def audio_identity(shell_account):
    try:
        account = pwd.getpwnam("nord-audio")
        pipewire = pwd.getpwnam("pipewire")
        group = grp.getgrnam("pipewire")
    except KeyError:
        return None

    if not os.access("/usr/libexec/nord-kernel-audio", os.X_OK):
        return None

    if (
        account.pw_uid in (
            0, desktop.pw_uid, authority.pw_uid,
            shell_account.pw_uid, pipewire.pw_uid
        )
        or account.pw_gid <= 0
        or group.gr_gid <= 0
        or account.pw_gid == group.gr_gid
        or account.pw_dir != "/nonexistent"
        or Path(account.pw_shell).name != "nologin"
        or set(os.getgrouplist(account.pw_name, account.pw_gid))
            != {account.pw_gid}
        or group.gr_gid in os.getgrouplist(
            desktop.pw_name, desktop.pw_gid
        )
        or group.gr_gid in os.getgrouplist(
            shell_account.pw_name, shell_account.pw_gid
        )
    ):
        print("WARNING: Invalid system audio identity.", flush=True)
        return None

    return account, group.gr_gid


def authenticated_pair(stack):
    server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    stack.enter_context(server)
    stack.enter_context(client)
    # The Shell can send immediately, before the service starts.
    server.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    return server, client


def launch_controls(channel, shell_args, shell_pidfd, identity):
    """Keep read-only controls available without an audio service."""
    environment = {
        "PATH": "/usr/bin:/usr/sbin:/bin:/sbin",
        "HOME": "/nonexistent",
        "LANG": "C",
    }
    with ExitStack() as stack:
        fds = (channel.fileno(), shell_pidfd)
        audio_args = []
        if identity is not None:
            server, client = authenticated_pair(stack)
            audio_args = ["--audio-fd", str(client.fileno())]
            fds += (client.fileno(),)

        controls = launch(
            [
                "/usr/libexec/nord-system-user-api",
                "--controls",
                "--channel-fd", str(channel.fileno()),
                *audio_args,
                *shell_args,
            ],
            desktop,
            environment,
            pass_fds=fds,
            stdin=subprocess.DEVNULL,
        )
        if identity is None:
            return

        audio_account, pipewire_gid = identity
        launch(
            [
                "/usr/libexec/nord-kernel-audio",
                "--channel-fd", str(server.fileno()),
                "--shell-pidfd", str(shell_pidfd),
                "--peer-pid", str(controls.pid),
                "--peer-uid", str(desktop.pw_uid),
                "--peer-gid", str(desktop.pw_gid),
            ],
            audio_account,
            dict(environment, PIPEWIRE_RUNTIME_DIR="/run/pipewire"),
            (pipewire_gid,),
            pass_fds=(server.fileno(), shell_pidfd),
            stdin=subprocess.DEVNULL,
        )
        print("PASS: Private Kernel API audio service launched", flush=True)


def launch_shell(command, account, environment, groups=(), **options):
    """Establish a private mount namespace before dropping privileges."""
    bootstrap = """
import os
import sys
import ctypes
import json

uid = int(sys.argv[1])
gid = int(sys.argv[2])
groups = [int(value) for value in sys.argv[3].split(",") if value]
parent_namespace = int(sys.argv[4])
desktop_environment = json.loads(sys.argv[5])
command = sys.argv[6:]

if os.stat("/proc/self/ns/mnt").st_ino == parent_namespace:
    raise RuntimeError("Shell mount namespace is not isolated")

libc = ctypes.CDLL(None, use_errno=True)
libc.mount.argtypes = [
    ctypes.c_char_p, ctypes.c_char_p,
    ctypes.c_char_p, ctypes.c_ulong, ctypes.c_void_p,
]
libc.mount.restype = ctypes.c_int

# Expose only the protected Shell executable in this namespace.
import stat

source = command[0]
target = "/run/nord-shell-executable"

info = os.lstat(source)
if (
    not stat.S_ISREG(info.st_mode)
    or info.st_uid != 0
    or info.st_mode & 0o022
):
    raise RuntimeError("Unsafe protected Shell executable")

fd = os.open(
    target,
    os.O_CREAT | os.O_NOFOLLOW | os.O_RDONLY,
    0o000,
)
try:
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0
        or info.st_size != 0
    ):
        raise RuntimeError("Unsafe Shell mount target")
finally:
    os.close(fd)

def mount(source, target, flags):
    source = os.fsencode(source) if source else None
    if libc.mount(source, os.fsencode(target), None, flags, None) != 0:
        raise OSError(ctypes.get_errno(), "Shell executable mount")

MS_RDONLY = 1
MS_NOSUID = 2
MS_NODEV = 4
MS_REMOUNT = 32
MS_BIND = 4096

mount(source, target, MS_BIND)
mount(
    None, target,
    MS_BIND | MS_REMOUNT | MS_RDONLY | MS_NOSUID | MS_NODEV,
)

if not os.statvfs(target).f_flag & os.ST_RDONLY:
    raise RuntimeError("Shell executable mapping is writable")

print(
    "PASS: Protected NordShell executable mapped read-only",
    flush=True,
)

command[0] = target

# Prevent subsequent execution from acquiring additional privileges.
if libc.prctl(38, 1, 0, 0, 0) != 0:
    raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS")

os.setgroups(groups)
os.setgid(gid)
os.setuid(uid)

if os.getresuid() != (uid, uid, uid):
    raise RuntimeError("Shell UID verification failed")

if os.getresgid() != (gid, gid, gid):
    raise RuntimeError("Shell GID verification failed")

if sorted(os.getgroups()) != sorted(groups):
    raise RuntimeError("Shell supplementary groups mismatch")

status = {}
with open("/proc/self/status") as status_file:
    for line in status_file:
        key, separator, value = line.partition(":")
        if separator:
            status[key] = value.strip()

if status.get("NoNewPrivs") != "1":
    raise RuntimeError("Shell privilege escalation protection missing")

for capability in ("CapEff", "CapPrm", "CapAmb"):
    if int(status[capability], 16) != 0:
        raise RuntimeError("Unexpected Shell capabilities")

print(
    "PASS: NordShell private namespace and privilege restrictions verified",
    flush=True,
)

if os.access(source, os.R_OK) or os.access(source, os.X_OK):
    raise RuntimeError("Protected Shell source is directly accessible")

if not os.access(target, os.R_OK | os.X_OK):
    raise RuntimeError("Authorized Shell mapping is inaccessible")

if os.access(target, os.W_OK):
    raise RuntimeError("Authorized Shell mapping is writable")

print(
    "PASS: Protected Shell source inaccessible to desktop identity",
    flush=True,
)

os.execve(command[0], command, desktop_environment)
"""

    process = subprocess.Popen(
        [
            "/usr/bin/unshare",
            "--mount",
            "--propagation", "private",
            "/usr/bin/python3", "-IBc", bootstrap,
            str(account.pw_uid),
            str(account.pw_gid),
            ",".join(str(group) for group in groups),
            str(os.stat("/proc/self/ns/mnt").st_ino),
            __import__("json").dumps(environment),
            *command,
        ],
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"},
        cwd="/",
        **options,
    )

    processes.append(process)
    return process


def start_bus(account, environment, groups):
    process = launch(
        [
            "/usr/bin/dbus-daemon",
            "--session",
            "--nofork",
            "--print-address=1",
        ],
        account,
        environment,
        groups,
        stdout=subprocess.PIPE,
    )

    if not select.select(
        [process.stdout], [], [], 15
    )[0]:
        raise RuntimeError("Session bus startup timeout")

    address = process.stdout.readline().decode().strip()

    if not address.startswith("unix:"):
        raise RuntimeError("Session bus unavailable")

    environment["DBUS_SESSION_BUS_ADDRESS"] = address


def account_environment(account, home, runtime, config):
    return {
        "PATH": "/usr/bin:/usr/sbin:/bin:/sbin",
        "LANG": "C",
        "USER": account.pw_name,
        "LOGNAME": account.pw_name,
        "HOME": str(home),
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_CONFIG_HOME": str(config),
        "XDG_SESSION_TYPE": "wayland",
        "XDG_CURRENT_DESKTOP": "NordOS",
    }

# Validate the dedicated hardware authority.

if authority.pw_gid in os.getgrouplist(
    desktop.pw_name, desktop.pw_gid
):
    raise RuntimeError(
        "Desktop account belongs to compositor group"
    )

seat_socket = Path("/run/seatd.sock")
deadline = time.monotonic() + 20

while True:
    try:
        info = seat_socket.lstat()

        if (
            stat.S_ISSOCK(info.st_mode)
            and info.st_uid == 0
            and info.st_gid == authority.pw_gid
            and not (info.st_mode & 0o007)
            and (info.st_mode & 0o060) == 0o060
        ):
            break

    except FileNotFoundError:
        pass

    if time.monotonic() >= deadline:
        raise RuntimeError(
            "Protected Seatd socket unavailable"
        )

    time.sleep(0.2)

print("PASS: Protected seat authority ready", flush=True)

broker = endpoint = None
base = Path(tempfile.mkdtemp(
    prefix=f"nord-isolated-{desktop.pw_uid}-",
    dir="/run",
))

try:
    os.chmod(base, 0o711)

    runtime = base / "runtime"
    home = Path(authority.pw_dir)

    if home != Path("/var/lib/nord-compositor"):
        raise RuntimeError("Unexpected compositor home")

    info = home.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != authority.pw_uid
        or info.st_gid != authority.pw_gid
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise RuntimeError("Unprotected compositor home")

    for directory in (runtime,):
        directory.mkdir(mode=0o700)

        os.chown(
            directory,
            authority.pw_uid,
            authority.pw_gid,
        )

    desktop_runtime = Path(
        f"/run/user/{desktop.pw_uid}"
    )

    desktop_runtime.mkdir(
        mode=0o700,
        exist_ok=True,
    )

    os.chown(
        desktop_runtime,
        desktop.pw_uid,
        desktop.pw_gid,
    )

    os.chmod(desktop_runtime, 0o700)

    compositor_groups = set()

    for path in (
        Path("/run/seatd.sock"),
        *Path("/dev/dri").glob("card*"),
        *Path("/dev/dri").glob("renderD*"),
    ):
        if path.exists():
            gid = path.stat().st_gid

            if gid != 0:
                compositor_groups.add(gid)

    compositor_env = account_environment(
        authority,
        home,
        runtime,
        home / ".config",
    )

    compositor_env["LIBSEAT_BACKEND"] = "seatd"
    compositor_env["WAYLAND_DISPLAY"] = "wayland-0"

    desktop_env = account_environment(
        desktop,
        desktop.pw_dir,
        desktop_runtime,
        Path(desktop.pw_dir)
        / ".nord-wayland-test-config",
    )

    desktop_env["WAYLAND_DISPLAY"] = str(
        runtime / "wayland-0"
    )

    start_bus(
        authority,
        compositor_env,
        compositor_groups,
    )

    start_bus(desktop, desktop_env, ())

    # These endpoints carry only single, fixed requests. Never give the
    # Gallery a shell connection, an authorization endpoint or the seat.
    def request_channel():
        receiver, sender = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        receiver.shutdown(socket.SHUT_WR)
        sender.shutdown(socket.SHUT_RD)
        receiver.setblocking(False)
        sender.setblocking(False)
        return receiver, sender

    if options.live_demo:
        lock_rx, lock_tx = request_channel()
        gallery_rx, gallery_tx = request_channel()
        compositor_env["NORD_LIVE_LOCK_FD"] = str(lock_rx.fileno())
        gallery = None

    import struct
    import threading

    session_lock_rx = None
    session_lock_tx = None

    import re

    authentication_enabled = False

    try:
        with Path("/etc/shadow").open() as shadow:
            entries = [
                line.rstrip("\n").split(":")
                for line in shadow
                if line.startswith(desktop.pw_name + ":")
            ]

        if len(entries) == 1 and len(entries[0]) == 9:
            fields = entries[0]
            today = int(time.time() // 86400)

            changed = int(fields[2] or "-1")
            maximum = int(fields[4] or "-1")
            expires = int(fields[7] or "-1")

            authentication_enabled = (
                desktop.pw_uid > 0
                and not options.live_demo
                and bool(re.fullmatch(
                    r"\$[^:$]+\$(?:[^:$]+\$)+[^:$]+",
                    fields[1]
                ))
                and (expires < 0 or today < expires)
                and changed != 0
                and (
                    maximum < 0
                    or (changed > 0 and today < changed + maximum)
                )
            )

    except (OSError, ValueError):
        authentication_enabled = False

    if (
        not authentication_enabled
        and not options.live_demo
        and "nord.forge-smoke" not in Path("/proc/cmdline").read_text().split()
    ):
        raise SystemExit(
            "NordOS requires a valid account password before desktop startup."
        )

    print(
        "Session authentication: "
        + ("enabled" if authentication_enabled else "unavailable"),
        flush=True,
    )

    if authentication_enabled:
        session_lock_rx, session_lock_tx = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )
        compositor_env["NORD_SESSION_LOCK_FD"] = str(
            session_lock_rx.fileno()
        )

    auth_endpoint = None

    if authentication_enabled:
        # The root-owned launcher selects the authenticated account.
        # Only the compositor inherits the authentication endpoint.
        auth_broker, auth_endpoint = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        )

        try:
            authenticator = subprocess.Popen(
                [
                    "/usr/bin/python3", "-IB",
                    "/usr/libexec/nord-session-authentication.py",
                    str(desktop.pw_uid),
                    str(auth_broker.fileno()),
                ],
                pass_fds=(auth_broker.fileno(),),
                cwd="/",
                env={"PATH": "/usr/bin:/bin", "LANG": "C"},
                stdin=subprocess.DEVNULL,
            )
            processes.append(authenticator)
        except BaseException:
            if auth_endpoint is not None:
                auth_endpoint.close()
            raise
        finally:
            auth_broker.close()

        compositor_env["NORD_SESSION_AUTH_FD"] = str(
            auth_endpoint.fileno()
        )
        compositor_env["NORD_SESSION_ACCOUNT"] = desktop.pw_name

    with tempfile.TemporaryFile(dir=base) as ready:
        server, client = socket.socketpair()

        try:
            arguments = []
            inherited = [
                ready.fileno(),
                server.fileno(),
            ]
            if auth_endpoint is not None:
                inherited.append(auth_endpoint.fileno())

            if session_lock_rx is not None:
                inherited.append(session_lock_rx.fileno())

            if options.live_demo:
                inherited.append(lock_rx.fileno())
            if previewing or reviewing:
                broker, endpoint = socket.socketpair(
                    socket.AF_UNIX, socket.SOCK_SEQPACKET
                )
                if previewing:
                    arguments = ["--authorization-preview", "--authorization-broker-fd"]
                else:
                    arguments = ["--protected-authorization-fd"]
                arguments.append(str(endpoint.fileno()))
                inherited.append(endpoint.fileno())

            compositor = launch(
                [
                    COMPOSITOR,
                    *arguments,
                    "--execution-uid", str(desktop.pw_uid),
                    "--socket", "wayland-0",
                    "--drm-device", "/dev/dri/card0",
                    "--ready-fd", str(ready.fileno()),
                    "--shell-client-fd", str(server.fileno()),
                ],
                authority,
                compositor_env,
                compositor_groups,
                pass_fds=tuple(inherited),
            )

            if auth_endpoint is not None:
                auth_endpoint.close()

            if session_lock_rx is not None:
                session_lock_rx.close()

            if options.live_demo:
                lock_rx.close()
            server.close()
            if endpoint is not None:
                endpoint.close()

            deadline = time.monotonic() + 30

            while os.fstat(ready.fileno()).st_size == 0:
                if compositor.poll() is not None:
                    raise RuntimeError(
                        "Isolated compositor exited"
                    )

                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Compositor startup timeout"
                    )

                time.sleep(0.1)

            display_socket = runtime / "wayland-0"

            info = display_socket.lstat()

            if not stat.S_ISSOCK(info.st_mode):
                raise RuntimeError("Invalid display socket")

            if info.st_uid != authority.pw_uid:
                raise RuntimeError(
                    "Unexpected display socket owner"
                )

            # Allow the desktop account to connect,
            # but not modify the compositor runtime.

            os.chown(
                runtime,
                authority.pw_uid,
                desktop.pw_gid,
            )

            os.chmod(runtime, 0o710)

            os.chown(
                display_socket,
                authority.pw_uid,
                desktop.pw_gid,
            )

            os.chmod(display_socket, 0o660)

            execution_control = (
                runtime / "wayland-0-execution.control"
            )
            control_info = execution_control.lstat()

            if (
                not stat.S_ISSOCK(control_info.st_mode)
                or control_info.st_uid != authority.pw_uid
                or stat.S_IMODE(control_info.st_mode) != 0o600
            ):
                raise RuntimeError(
                    "Invalid execution registration socket"
                )

            os.chown(
                execution_control,
                authority.pw_uid,
                desktop.pw_gid,
            )
            os.chmod(execution_control, 0o660)

            probe = launch_shell(
                [SHELL, "--probe-untrusted"],
                desktop,
                desktop_env,
            )
            try:
                if probe.wait(timeout=20) != 0:
                    raise RuntimeError("Untrusted Shell probe failed")
            finally:
                if probe.poll() is None:
                    probe.kill()
                    probe.wait()

            if session_lock_tx is not None:
                lock_root = Path("/run/nord-session-lock")
                lock_directory = lock_root / str(desktop.pw_uid)

                for directory in (lock_root, lock_directory):
                    directory.mkdir(mode=0o755, exist_ok=True)
                    info = directory.lstat()

                    if (
                        not stat.S_ISDIR(info.st_mode)
                        or info.st_uid != 0
                        or info.st_mode & 0o022
                    ):
                        raise RuntimeError("Unsafe session lock directory")

                import fcntl

                lock_guard = os.open(
                    lock_directory / "service.lock",
                    os.O_CREAT | os.O_RDWR
                    | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600,
                )

                info = os.fstat(lock_guard)

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != 0
                    or info.st_mode & 0o077
                    or info.st_nlink != 1
                ):
                    os.close(lock_guard)
                    raise RuntimeError("Unsafe session lock guard")

                try:
                    fcntl.flock(
                        lock_guard,
                        fcntl.LOCK_EX | fcntl.LOCK_NB
                    )
                except OSError:
                    os.close(lock_guard)
                    raise

                lock_path = lock_directory / "request.sock"

                # Recover a stale endpoint without replacing a live service.
                if lock_path.exists() or lock_path.is_symlink():
                    info = lock_path.lstat()

                    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0:
                        raise RuntimeError("Unsafe session lock endpoint")

                    with socket.socket(
                        socket.AF_UNIX, socket.SOCK_SEQPACKET
                    ) as probe:
                        probe.settimeout(1.0)

                        try:
                            probe.connect(str(lock_path))
                        except ConnectionRefusedError:
                            lock_path.unlink()
                        else:
                            raise RuntimeError(
                                "Session lock service already running"
                            )

                lock_listener = socket.socket(
                    socket.AF_UNIX, socket.SOCK_SEQPACKET
                )
                lock_listener.bind(str(lock_path))
                os.chown(lock_path, 0, desktop.pw_gid)
                os.chmod(lock_path, 0o660)
                lock_listener.listen(4)
                lock_listener.settimeout(1.0)
                session_lock_tx.settimeout(2.0)

                def serve_session_lock():
                    try:
                        while compositor.poll() is None:
                            try:
                                connection, _ = lock_listener.accept()
                            except socket.timeout:
                                continue

                            with connection:
                                connection.settimeout(1.0)

                                try:
                                    credentials = connection.getsockopt(
                                        socket.SOL_SOCKET,
                                        socket.SO_PEERCRED,
                                        struct.calcsize("3i")
                                    )
                                    _, uid, _ = struct.unpack(
                                        "3i", credentials
                                    )

                                    if uid != desktop.pw_uid:
                                        continue

                                    message, _, flags, _ = (
                                        connection.recvmsg(16)
                                    )

                                    if (
                                        flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
                                        or message != b"LOCK"
                                    ):
                                        continue

                                except OSError:
                                    continue

                                try:
                                    session_lock_tx.sendall(b"LOCK")
                                    reply = session_lock_tx.recv(16)
                                except OSError:
                                    return

                                try:
                                    connection.sendall(
                                        b"OK" if reply == b"OK" else b"NO"
                                    )
                                except OSError:
                                    pass

                    finally:
                        lock_listener.close()
                        session_lock_tx.close()
                        try:
                            lock_path.unlink(missing_ok=True)
                        finally:
                            os.close(lock_guard)

                lock_thread = threading.Thread(
                    target=serve_session_lock,
                    name="nord-session-lock",
                    daemon=False
                )
                lock_thread.start()

            # NordShell is protected system infrastructure.
            # Applications execute through the session User API.
            shell_account = pwd.getpwnam("nord-shell")

            if shell_account.pw_uid in (
                0, desktop.pw_uid, authority.pw_uid
            ):
                raise RuntimeError("Invalid NordShell identity")

            # Private, ephemeral system component directories.
            shell_state = base / "shell"
            shell_state.mkdir(mode=0o700)

            for directory in (
                shell_state,
                shell_state / "cache",
                shell_state / "config",
                shell_state / "runtime",
            ):
                directory.mkdir(mode=0o700, exist_ok=True)
                os.chown(
                    directory,
                    shell_account.pw_uid,
                    shell_account.pw_gid,
                )

            shell_env = desktop_env.copy()
            shell_env["XDG_CACHE_HOME"] = str(shell_state / "cache")
            shell_env["XDG_CONFIG_HOME"] = str(shell_state / "config")
            shell_env["XDG_RUNTIME_DIR"] = str(shell_state / "runtime")
            shell_env["HOME"] = shell_account.pw_dir
            shell_env["USER"] = shell_account.pw_name
            shell_env["LOGNAME"] = shell_account.pw_name

            with ExitStack() as channels:
                api_server, api_client = authenticated_pair(channels)
                shell_fds = [client.fileno(), api_client.fileno()]
                command = [SHELL, str(client.fileno()), str(api_client.fileno())]

                try:
                    controls_server, controls_client = authenticated_pair(channels)
                except OSError as error:
                    print(f"WARNING: System controls unavailable: {error}", flush=True)
                    controls_server = None
                else:
                    shell_fds.append(controls_client.fileno())
                    command.append(str(controls_client.fileno()))

                if options.live_demo:
                    shell_env["NORD_LIVE_GALLERY_FD"] = str(
                        gallery_tx.fileno()
                    )
                    shell_fds.append(gallery_tx.fileno())

                shell = launch_shell(
                    command,
                    shell_account,
                    shell_env,
                    (desktop.pw_gid,),
                    pass_fds=tuple(shell_fds),
                )

                shell_pidfd = os.pidfd_open(shell.pid)
                channels.callback(os.close, shell_pidfd)
                shell_args = [
                    "--shell-pidfd", str(shell_pidfd),
                    "--shell-pid", str(shell.pid),
                    "--shell-uid", str(shell_account.pw_uid),
                    "--shell-gid", str(shell_account.pw_gid),
                ]
                api_fds = [api_server.fileno(), shell_pidfd]
                api_args = ["--channel-fd", str(api_server.fileno()), *shell_args]
                if catalog is not None:
                    # Only the User API worker holds this endpoint. Neither
                    # NordShell nor an application inherits the review socket.
                    catalog_server, catalog_client = socket.socketpair(
                        socket.AF_UNIX, socket.SOCK_SEQPACKET
                    )
                    channels.enter_context(catalog_client)
                    catalog_server.settimeout(5)
                    catalog_server.sendall(catalog.data)
                    api_args.extend(["--catalog-fd", str(catalog_client.fileno())])
                    api_fds.append(catalog_client.fileno())
                launch(
                    ["/usr/libexec/nord-system-user-api", *api_args],
                    desktop,
                    desktop_env,
                    desktop_groups,
                    pass_fds=tuple(api_fds),
                )
                print("PASS: Authenticated NordShell User API connected", flush=True)

                if controls_server is not None:
                    try:
                        launch_controls(
                            controls_server, shell_args, shell_pidfd,
                            audio_identity(shell_account),
                        )
                    except OSError as error:
                        print(f"WARNING: System controls unavailable: {error}", flush=True)

            if options.live_demo:
                gallery_tx.close()

        finally:
            if auth_endpoint is not None:
                auth_endpoint.close()
            server.close()
            client.close()

        if options.launch_application:
            # Only the User API resolves the pointer and chooses an executable.
            # The app receives neither the shell connection nor the review channel.
            application = launch(
                ["/usr/bin/nord-user-api", "launch", options.launch_application],
                desktop,
                desktop_env,
            )
        elif not options.no_gallery:
            gallery = launch([GALLERY], desktop, desktop_env)

        print(
            f"Compositor PID={compositor.pid} "
            f"UID={authority.pw_uid}",
            flush=True,
        )

        print(
            f"Shell PID={shell.pid} "
            f"UID={shell_account.pw_uid}",
            flush=True,
        )

        if options.launch_application:
            print(f"User API PID={application.pid} UID={desktop.pw_uid}", flush=True)
        elif not options.no_gallery:
            print(f"Gallery PID={gallery.pid} UID={desktop.pw_uid}", flush=True)

        print(
            "===== ISOLATED SESSION STARTED =====",
            flush=True,
        )

        if options.dependency_preview:
            dependency_preview(broker, shell)
            raise SystemExit(0)

        if options.broker_preview:
            preview(broker, shell)
            broker.close()

        if reviewing:
            def start_review():
                account = session_account(shell)
                if catalog is not None:
                    request = catalog.select(catalog_server, account)
                    review_args.extend(["--request-id", request])
                reviewer = subprocess.Popen(
                    [
                        "/usr/bin/heimdall", "review-session-installations",
                        str(account.pw_uid), str(broker.fileno()), *review_args,
                    ],
                    pass_fds=(broker.fileno(),),
                    cwd="/",
                    env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"},
                    stdin=subprocess.DEVNULL,
                )
                processes.append(reviewer)
                broker.close()
                return reviewer

            reviewer = None
            if catalog is None:
                reviewer = start_review()
            else:
                print("Open AppTorv from the Dashboard and select Install.", flush=True)

            # A replacement desktop must start a fresh private channel.
            while compositor.poll() is None:
                if shell.poll() is not None:
                    if options.exit_with_shell:
                        raise SystemExit(shell.returncode)
                    raise RuntimeError("Protected session ended")
                if catalog is not None and reviewer is None:
                    if not select.select([catalog_server], [], [], 0.2)[0]:
                        continue
                    try:
                        reviewer = start_review()
                    except Exception:
                        if not options.exit_with_shell:
                            raise
                        broker.close()
                        try:
                            catalog_server.sendall(b"failed")
                        except OSError:
                            pass
                        print("AppTorv: installation request refused.", flush=True)
                        break
                if reviewer is not None and reviewer.poll() is not None:
                    if options.review_request is not None:
                        raise SystemExit(reviewer.returncode)
                    if catalog is not None:
                        result = b"published" if reviewer.returncode == 0 else b"failed"
                        try:
                            catalog_server.sendall(result)
                        except OSError:
                            if not options.exit_with_shell:
                                raise
                        if options.exit_with_shell:
                            break
                        print("Review complete. Close the Dock to end the session.", flush=True)
                        while shell.poll() is None and compositor.poll() is None:
                            time.sleep(0.2)
                        raise SystemExit(reviewer.returncode)
                    print("Installation review unavailable", flush=True)
                    reviewer = None
                time.sleep(0.2)

            if options.review_request is not None:
                raise RuntimeError("Compositor exited during protected review")

        if options.exit_with_shell:
            while compositor.poll() is None:
                result = shell.poll()
                if result is not None:
                    raise SystemExit(result)
                if options.live_demo:
                    if gallery is not None and gallery.poll() is not None:
                        processes.remove(gallery)
                        gallery = None
                    if select.select([gallery_rx], [], [], 0.2)[0]:
                        request = gallery_rx.recv(2)
                        if not request:
                            raise SystemExit(shell.wait(timeout=5))
                        if request == b"G" and gallery is None:
                            gallery = launch(
                                [GALLERY], desktop,
                                dict(desktop_env, NORD_LIVE_LOCK_FD=str(lock_tx.fileno())),
                                pass_fds=(lock_tx.fileno(),),
                            )
                            print(f"Gallery PID={gallery.pid} UID={desktop.pw_uid}", flush=True)
                else:
                    time.sleep(0.2)

        raise SystemExit(compositor.wait())

finally:
    for connection in (broker, endpoint, catalog_server):
        if connection is not None:
            connection.close()

    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()

    for process in reversed(processes):
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    if lock_thread is not None:
        lock_thread.join()

    shutil.rmtree(base)
