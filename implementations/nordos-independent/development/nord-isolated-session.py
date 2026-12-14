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
import tempfile
import time
from pathlib import Path

COMPOSITOR = "/usr/bin/nord-wayland"

SHELL = (
    "/ApplicationSpace/NordOS/System/Services/"
    "NordShell/nord-shell"
)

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
parser.add_argument("--desktop-user", default="nordtest",
                    help="Account selected by the development session authority")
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
    "--broker-preview", action="store_true",
    help="Test Install and Publish decisions using dummy input only",
)
options = parser.parse_args()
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

desktop_groups = []
if options.review_installations:
    request_group = grp.getgrnam("nord-app-request").gr_gid
    groups = os.getgrouplist(desktop.pw_name, desktop.pw_gid)
    if request_group not in groups:
        raise SystemExit("This desktop cannot submit installation requests.")
    if grp.getgrnam("nord-admin").gr_gid not in groups:
        raise SystemExit("This desktop cannot authorize installations.")
    desktop_groups.append(request_group)

processes = []


def session_account(shell):
    # The launcher created this child and has not reaped it. Never select a
    # session by scanning arbitrary processes or trusting a requester.
    if shell.poll() is not None:
        raise RuntimeError("Desktop session exited")
    uid = Path(f"/proc/{shell.pid}").stat().st_uid
    account = pwd.getpwuid(uid)
    if uid != desktop.pw_uid or account.pw_name != desktop.pw_name:
        raise RuntimeError("Unexpected desktop identity")
    return account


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

    with tempfile.TemporaryFile(dir=base) as ready:
        server, client = socket.socketpair()

        try:
            arguments = []
            inherited = [ready.fileno(), server.fileno()]
            if options.broker_preview or options.review_installations:
                broker, endpoint = socket.socketpair(
                    socket.AF_UNIX, socket.SOCK_SEQPACKET
                )
                if options.broker_preview:
                    arguments = ["--authorization-preview", "--authorization-broker-fd"]
                else:
                    arguments = ["--protected-authorization-fd"]
                arguments.append(str(endpoint.fileno()))
                inherited.append(endpoint.fileno())

            compositor = launch(
                [
                    COMPOSITOR,
                    *arguments,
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

            subprocess.run(
                [SHELL, "--probe-untrusted"],
                user=desktop.pw_uid,
                group=desktop.pw_gid,
                extra_groups=[],
                env=desktop_env,
                cwd="/",
                check=True,
                timeout=20,
            )

            shell = launch(
                [SHELL, str(client.fileno())],
                desktop,
                desktop_env,
                desktop_groups,
                pass_fds=(client.fileno(),),
            )

        finally:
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
            f"UID={desktop.pw_uid}",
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

        if options.broker_preview:
            preview(broker, shell)
            broker.close()

        if options.review_installations:
            account = session_account(shell)
            reviewer = subprocess.Popen(
                [
                    "/usr/bin/heimdall", "review-session-installations",
                    str(account.pw_uid), str(broker.fileno()),
                ],
                pass_fds=(broker.fileno(),),
                cwd="/",
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"},
                stdin=subprocess.DEVNULL,
            )
            processes.append(reviewer)
            broker.close()
            # A replacement desktop must start a fresh private channel.
            while compositor.poll() is None:
                if shell.poll() is not None:
                    raise RuntimeError("Protected session ended")
                if reviewer is not None and reviewer.poll() is not None:
                    print("Installation review unavailable", flush=True)
                    reviewer = None
                time.sleep(0.2)

        if options.exit_with_shell:
            while compositor.poll() is None:
                result = shell.poll()
                if result is not None:
                    raise SystemExit(result)
                time.sleep(0.2)

        raise SystemExit(compositor.wait())

finally:
    for connection in (broker, endpoint):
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

    shutil.rmtree(base)
