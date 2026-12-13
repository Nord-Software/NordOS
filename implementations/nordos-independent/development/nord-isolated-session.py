#!/usr/bin/env python3

import os
import pwd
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

assert os.geteuid() == 0

desktop = pwd.getpwnam("nordtest")
authority = pwd.getpwnam("nord-compositor")

assert desktop.pw_uid != 0
assert authority.pw_uid != 0
assert authority.pw_uid != desktop.pw_uid
assert authority.pw_gid != desktop.pw_gid

processes = []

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

base = Path(tempfile.mkdtemp(
    prefix="nord-isolated-",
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
            compositor = launch(
                [
                    COMPOSITOR,
                    "--socket", "wayland-0",
                    "--drm-device", "/dev/dri/card0",
                    "--ready-fd", str(ready.fileno()),
                    "--shell-client-fd", str(server.fileno()),
                ],
                authority,
                compositor_env,
                compositor_groups,
                pass_fds=(
                    ready.fileno(),
                    server.fileno(),
                ),
            )

            server.close()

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
                pass_fds=(client.fileno(),),
            )

        finally:
            server.close()
            client.close()

        gallery = launch(
            [GALLERY],
            desktop,
            desktop_env,
        )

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

        print(
            f"Gallery PID={gallery.pid} "
            f"UID={desktop.pw_uid}",
            flush=True,
        )

        print(
            "===== ISOLATED SESSION STARTED =====",
            flush=True,
        )

        raise SystemExit(compositor.wait())

finally:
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
