"""Independent Linux compatibility environment execution."""

import os
import socket
import stat
import subprocess
import sys

from contextlib import ExitStack
from pathlib import Path
from ..api import KernelAPIError
from .linux_execution import run_execution


RUNTIMES = Path("/ApplicationSpace/Linux/System/Runtime")
SUPPORTED = ("Arch", "Debian")


def execute_linux_runtime(
    runtime, executable, data_root, arguments,
    *, graphical=False, outbound=False, nested_userns=False,
    resource_identities=None, execution_wayland=None,
    request_channel=None, virtual_home=None, virtual_home_mounts=None,
    cancellation=None
):
    if os.geteuid() == 0:
        raise KernelAPIError("Applications must not execute as root.")

    if request_channel is not None:
        try:
            valid_channel = (
                isinstance(request_channel, socket.socket)
                and request_channel.family == socket.AF_UNIX
                and request_channel.getsockopt(
                    socket.SOL_SOCKET,
                    socket.SO_TYPE
                ) == socket.SOCK_SEQPACKET
                and request_channel.fileno() >= 0
            )
        except OSError:
            valid_channel = False

        if not valid_channel:
            raise KernelAPIError(
                "Invalid User API request channel."
            )

    if execution_wayland is not None and (
        not graphical or resource_identities is None
    ):
        raise KernelAPIError(
            "Execution endpoint requires resource-aware graphics."
        )

    if runtime not in SUPPORTED:
        raise KernelAPIError("Unsupported Linux runtime.")

    root = RUNTIMES / runtime

    for directory in (root, *root.parents):
        info = directory.lstat()

        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != 0
            or info.st_mode & 0o022
        ):
            raise KernelAPIError("Untrusted Linux runtime location.")

    data = Path(data_root).resolve(strict=True)
    info = data.stat()

    if (
        not data.is_dir()
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or data.is_relative_to(root)
    ):
        raise KernelAPIError("Application data must be private.")

    command = [
        "/usr/bin/bwrap",
        "--unshare-user",
        "--disable-userns",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--new-session",
        "--cap-drop", "ALL",

        "--clearenv",
        "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
        "--setenv", "HOME", "/home/nord" if virtual_home is not None else "/data",
        "--setenv", "LANG", "C.UTF-8",
        "--setenv", "XDG_CONFIG_HOME", "/data/config",
        "--setenv", "XDG_DATA_HOME", "/data/share",
        "--setenv", "XDG_CACHE_HOME", "/data/cache",

        "--ro-bind", str(root), "/",
        "--proc", "/proc",
        "--remount-ro", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--tmpfs", "/run",
        "--bind", str(data), "/data",

        "--chdir", "/data",
        "--",
        str(executable),
        *arguments,
    ]

    if nested_userns:
        command.remove("--disable-userns")

        position = command.index("--remount-ro")
        del command[position:position + 2]

    position = command.index("--chdir")

    command[position:position] = [
        "--tmpfs", "/dev/shm",
    ]

    if graphical:
        from .linux_graphics import graphical_arguments

        position = command.index("--chdir")

        command[position:position] = (
            graphical_arguments()
            if execution_wayland is None
            else graphical_arguments(execution_wayland)
        ) + [
            "--setenv", "LIBGL_ALWAYS_SOFTWARE", "1",
        ]

    if graphical and runtime == "Debian":
        position = command.index("--chdir")

        command[position:position] = [
            "--setenv", "BROWSER", "/usr/bin/firefox-esr",
            "--setenv", "MOZ_ENABLE_WAYLAND", "1",
        ]

    if resource_identities is not None:
        from .linux_resources import resource_arguments

        position = command.index("--chdir")

        command[position:position] = resource_arguments(
            resource_identities
        )

    if virtual_home_mounts is not None and virtual_home is None:
        raise KernelAPIError("Virtual home mounts require a projection.")

    if virtual_home is not None:
        from .linux_virtual_home import virtual_home_arguments

        if resource_identities is None:
            raise KernelAPIError("Virtual home requires a resource execution identity.")
        # The compatibility root is read-only. Create mount points on a private
        # tmpfs, then seal the home skeleton while retaining scoped submounts.
        position = command.index("--chdir")
        command[position:position] = [
            "--tmpfs", "/home",
            *virtual_home_arguments(virtual_home, virtual_home_mounts,
                                    resource_identities=resource_identities),
            "--remount-ro", "/home",
        ]

    if request_channel is not None:
        position = command.index("--chdir")

        command[position:position] = [
            "--setenv",
            "NORD_USER_API_CHANNEL",
            "stdin-seqpacket-v1",
            "--setenv",
            "NORD_USER_API_LARGE_REQUESTS",
            "sealed-memfd-v1",
        ]

    with ExitStack() as stack:
        if outbound:
            from .linux_outbound import outbound_network

            enter, resolver = stack.enter_context(
                outbound_network()
            )

            command.remove("--unshare-net")

            position = command.index("--unshare-user") + 1

            command[position:position] = [
                "--uid", str(os.getuid()),
                "--gid", str(os.getgid()),
            ]

            position = command.index("--chdir")

            command[position:position] = [
                "--ro-bind",
                str(resolver),
                "/etc/resolv.conf",
            ]

            command = enter + command

        return run_execution(
            command,
            cancellation=cancellation,
            stdin=(
                request_channel
                if request_channel is not None
                else subprocess.DEVNULL
            ),
            stdout=sys.stderr,
            close_fds=True,
            shell=False,
            check=False,
        ).returncode
