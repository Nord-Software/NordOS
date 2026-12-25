"""Linux application runtime isolation."""

import os
import stat
import subprocess
import sys

from contextlib import ExitStack, nullcontext
from pathlib import Path
from ..api import KernelAPIError
from .linux_execution import run_execution


def execute_confined(
    application_root,
    executable,
    data_root,
    arguments,
    *,
    request_channel=None,
    graphical=False,
    gpu=False,
    services=(),
    outbound=False,
    resource_identities=None,
    virtual_home=None,
    virtual_home_mounts=None,
    execution_wayland=None,
    cancellation=None
):
    if os.geteuid() == 0:
        raise KernelAPIError(
            "Applications must not execute as root."
        )

    try:
        application_root = application_root.resolve(strict=True)
        data_root = data_root.resolve(strict=True)

        program = (
            application_root / executable
        ).resolve(strict=True)

        if (
            not application_root.is_dir()
            or not data_root.is_dir()
            or application_root == Path("/")
            or data_root == Path("/")
            or data_root.is_relative_to(application_root)
            or application_root.is_relative_to(data_root)
            or not program.is_relative_to(application_root)
            or not program.is_file()
            or not os.access(program, os.X_OK)
        ):
            raise KernelAPIError(
                "Invalid confined runtime layout."
            )

        data_info = data_root.stat()

        if (
            data_info.st_uid != os.geteuid()
            or stat.S_IMODE(data_info.st_mode) & 0o077
        ):
            raise KernelAPIError(
                "Application data directory must be private."
            )

    except OSError as error:
        raise KernelAPIError(
            "Runtime payload or data directory unavailable."
        ) from error

    relative_program = program.relative_to(application_root)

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
        "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "HOME",
        "/home/nord" if virtual_home is not None else "/data",
        "--setenv", "LANG", "C.UTF-8",
        "--setenv", "XDG_DATA_HOME", "/data/share",
        "--setenv", "XDG_CONFIG_HOME", "/data/config",
        "--setenv", "XDG_CACHE_HOME", "/data/cache",

        "--ro-bind", "/usr", "/usr",

        "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64",
        "--symlink", "usr/sbin", "/sbin",

        "--proc", "/proc",
        "--remount-ro", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",

        "--ro-bind", str(application_root), "/app",
        "--bind", str(data_root), "/data",

        "--remount-ro", "/",
        "--chdir", "/app",

        "--",
        str(Path("/app") / relative_program),
        *arguments,
    ]

    if gpu:
        from .linux_graphics import gpu_arguments

        position = command.index(
            "--remount-ro",
            command.index("--bind")
        )

        command[position:position] = gpu_arguments(
            discovery=graphical
        )

    if execution_wayland is not None and not graphical:
        raise KernelAPIError(
            "Execution display requires graphical access."
        )

    if graphical:
        from .linux_graphics import graphical_arguments

        position = command.index("--remount-ro", command.index("--bind"))

        command[position:position] = (
            graphical_arguments()
            if execution_wayland is None
            else graphical_arguments(execution_wayland)
        )

    if resource_identities is not None:
        from .linux_resources import resource_arguments

        position = command.index(
            "--remount-ro",
            command.index("--bind")
        )

        command[position:position] = resource_arguments(
            resource_identities
        )

    if virtual_home_mounts is not None and virtual_home is None:
        raise KernelAPIError("Virtual home mounts require a projection.")

    if virtual_home is not None:
        from .linux_virtual_home import virtual_home_arguments

        if resource_identities is None:
            raise KernelAPIError(
                "Virtual home requires a resource execution identity."
            )

        position = command.index(
            "--remount-ro",
            command.index("--bind")
        )

        command[position:position] = virtual_home_arguments(
            virtual_home,
            virtual_home_mounts,
            resource_identities=resource_identities,
        )

    if request_channel is not None:
        position = command.index("--clearenv") + 1

        command[position:position] = [
            "--setenv",
            "NORD_USER_API_CHANNEL",
            "stdin-seqpacket-v1",
            "--setenv",
            "NORD_USER_API_LARGE_REQUESTS",
            "sealed-memfd-v1",
        ]

    try:
        if services:
            from .linux_services import (
                service_arguments,
                service_sockets,
            )

            scope = service_sockets(services)
        else:
            scope = nullcontext({})

        with scope as endpoints, ExitStack() as stack:
            if endpoints:
                position = command.index(
                    "--remount-ro",
                    command.index("--bind")
                )

                command[position:position] = (
                    service_arguments(endpoints)
                )

            if outbound:
                from .linux_outbound import (
                    outbound_command,
                    outbound_network,
                )

                network = stack.enter_context(
                    outbound_network()
                )

                command = outbound_command(
                    command, network
                )

            result = run_execution(
                command,
                cancellation=cancellation,
                stdin=(
                    request_channel
                    if request_channel is not None
                    else subprocess.DEVNULL
                ),
                stdout=sys.stderr,
                close_fds=True,
                env={
                    "PATH": "/usr/bin:/bin",
                    "LC_ALL": "C",
                },
                check=False,
                shell=False,
            )

    except OSError as error:
        raise KernelAPIError(
            "Confined runtime could not be started."
        ) from error

    return result.returncode
