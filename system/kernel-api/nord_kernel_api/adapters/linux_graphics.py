"""Linux graphical session capability."""

import os
import pwd
import re
import stat

from pathlib import Path
from ..api import KernelAPIError


def _isolated_display(runtime, display):
    """Accept only the public socket created by the isolated session launcher."""
    uid = os.geteuid()
    gid = os.getegid()
    if (
        uid == 0 or gid == 0
        or runtime != Path("/run/user") / str(uid)
        or not re.fullmatch(
            rf"/run/nord-isolated-{uid}-[A-Za-z0-9_-]+/runtime/wayland-0",
            display
        )
    ):
        raise KernelAPIError("Invalid isolated session display.")

    try:
        authority = pwd.getpwnam("nord-compositor").pw_uid
    except KeyError as error:
        raise KernelAPIError("Compositor identity unavailable.") from error

    endpoint = Path(display)
    # Check parents before traversing them. The launcher binds the desktop UID
    # in a root-owned directory name and grants its group search access only.
    root = endpoint.parent.parent.lstat()
    if (
        authority in (0, uid)
        or not stat.S_ISDIR(root.st_mode) or root.st_uid != 0
        or stat.S_IMODE(root.st_mode) != 0o711
    ):
        raise KernelAPIError("Invalid isolated session authority.")

    directory = endpoint.parent.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != authority or directory.st_gid != gid
        or stat.S_IMODE(directory.st_mode) != 0o710
    ):
        raise KernelAPIError("Invalid compositor runtime directory.")

    info = endpoint.lstat()
    if (
        not stat.S_ISSOCK(info.st_mode)
        or info.st_uid != authority or info.st_gid != gid
        or stat.S_IMODE(info.st_mode) != 0o660
    ):
        raise KernelAPIError("Invalid isolated display socket.")

    return endpoint


def wayland_endpoint():
    runtime = os.environ.get("XDG_RUNTIME_DIR")

    display = os.environ.get(
        "WAYLAND_DISPLAY", "wayland-0"
    )

    if (
        not runtime
        or not Path(runtime).is_absolute()
        or not display
        or display in (".", "..")
        or any(ord(c) < 32 for c in display)
    ):
        raise KernelAPIError(
            "Invalid graphical session environment."
        )

    runtime = Path(runtime)

    try:
        information = runtime.lstat()

        if (
            not stat.S_ISDIR(information.st_mode)
            or information.st_uid != os.geteuid()
            or information.st_mode & 0o077
        ):
            raise KernelAPIError(
                "Graphical session directory is not private."
            )

        if "/" in display:
            return _isolated_display(runtime, display)

        endpoint = runtime / display
        information = endpoint.lstat()

        if (
            not stat.S_ISSOCK(information.st_mode)
            or information.st_uid != os.geteuid()
        ):
            raise KernelAPIError(
                "Invalid graphical session socket."
            )

        return endpoint

    except OSError as error:
        raise KernelAPIError(
            "Graphical session unavailable."
        ) from error


def validate_execution_endpoint(endpoint):
    endpoint = Path(endpoint)
    runtime = Path("/run/user") / str(os.getuid())

    if (
        endpoint.parent.parent != runtime
        or not endpoint.parent.name.startswith("nord-exec-")
        or endpoint.name != "wayland"
    ):
        raise KernelAPIError(
            "Invalid execution Wayland endpoint."
        )

    directory = endpoint.parent.lstat()
    information = endpoint.lstat()

    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.getuid()
        or directory.st_mode & 0o077
        or not stat.S_ISSOCK(information.st_mode)
        or information.st_uid != os.getuid()
        or information.st_mode & 0o077
    ):
        raise KernelAPIError(
            "Untrusted execution Wayland endpoint."
        )

    return endpoint


def _graphical_arguments(execution_endpoint=None):
    endpoint = (
        wayland_endpoint()
        if execution_endpoint is None
        else validate_execution_endpoint(execution_endpoint)
    )

    return [
        "--dir", "/run",
        "--perms", "0700",
        "--tmpfs", "/run/nord-wayland",

        "--ro-bind",
        str(endpoint),
        "/run/nord-wayland/wayland-0",

        "--setenv",
        "XDG_RUNTIME_DIR",
        "/run/nord-wayland",

        "--setenv",
        "WAYLAND_DISPLAY",
        "wayland-0",

        "--setenv",
        "XDG_SESSION_TYPE",
        "wayland",
    ]



def validate_render_node(path):
    path = Path(path)

    if (
        path.parent != Path("/dev/dri")
        or not re.fullmatch(
            r"renderD[0-9]+", path.name
        )
    ):
        raise KernelAPIError(
            "Invalid GPU render device."
        )

    try:
        information = path.lstat()

        if not stat.S_ISCHR(information.st_mode):
            raise KernelAPIError(
                "GPU render device is not a character device."
            )

        major = os.major(information.st_rdev)
        minor = os.minor(information.st_rdev)

        if (
            major != 226
            or not 128 <= minor <= 255
            or path.name != f"renderD{minor}"
        ):
            raise KernelAPIError(
                "Device is not a DRM render node."
            )

        if not os.access(
            path, os.R_OK | os.W_OK
        ):
            raise KernelAPIError(
                "GPU render device access denied."
            )

        return path

    except OSError as error:
        raise KernelAPIError(
            "GPU render device unavailable."
        ) from error


def select_render_node():
    """Select an accessible GPU render device."""

    requested = os.environ.get("NORD_RENDER_NODE")

    if requested is not None:
        return validate_render_node(requested)

    for candidate in sorted(
        Path("/dev/dri").glob("renderD*")
    ):
        try:
            return validate_render_node(candidate)
        except KernelAPIError:
            continue

    raise KernelAPIError(
        "No accessible DRM render device."
    )


def gpu_arguments(*, discovery=False):
    device = select_render_node()

    arguments = [
        "--dir", "/dev/dri",

        "--dev-bind",
        str(device),
        str(device),

        "--setenv",
        "NORD_GPU_RENDER_NODE",
        str(device),
    ]

    if discovery:
        arguments += gpu_discovery_arguments(device)

        if Path("/etc/fonts").is_dir():
            arguments += [
                "--ro-bind",
                "/etc/fonts",
                "/etc/fonts",
            ]

    return arguments



def gpu_discovery_arguments(render):
    """Expose device identity, not display control."""

    try:
        render_node = (
            Path("/sys/class/drm") / render.name
        ).resolve(strict=True)

        gpu = (
            render_node / "device"
        ).resolve(strict=True)

        if not gpu.is_relative_to("/sys/devices"):
            raise KernelAPIError(
                "Invalid GPU metadata location."
            )

        if (
            (gpu / "subsystem").resolve(strict=True)
            != Path("/sys/bus/pci")
        ):
            raise KernelAPIError(
                "Unsupported GPU discovery bus."
            )

        primary_nodes = [
            path
            for path in (gpu / "drm").iterdir()
            if re.fullmatch(r"card[0-9]+", path.name)
        ]

        if len(primary_nodes) != 1:
            raise KernelAPIError(
                "Cannot identify primary GPU node."
            )

        primary_node = primary_nodes[0]

        primary = (
            Path("/dev/dri") / primary_node.name
        )

        information = primary.lstat()

        if (
            not stat.S_ISCHR(information.st_mode)
            or os.major(information.st_rdev) != 226
            or not 0 <= os.minor(
                information.st_rdev
            ) < 64
            or primary.name !=
                f"card{os.minor(information.st_rdev)}"
        ):
            raise KernelAPIError(
                "Invalid primary GPU identity."
            )

        if (
            (primary_node / "device").resolve(strict=True)
            != gpu
        ):
            raise KernelAPIError(
                "GPU identity mismatch."
            )

        arguments = [
            # Read-only and nodev: identity only.
            "--ro-bind",
            str(primary),
            str(primary),
        ]

        directories = {
            gpu,
            primary_node,
            render_node,
            Path("/sys/class/drm"),
            Path("/sys/dev/char"),
            Path("/sys/bus/pci"),
            Path("/sys/bus/pci/devices"),
        }

        files = set()
        links = {}

        for attribute in (
            "uevent",
            "vendor",
            "device",
            "subsystem_vendor",
            "subsystem_device",
            "revision",
            "class",
        ):
            path = gpu / attribute

            if path.is_file():
                files.add(path)

        for name in ("driver", "subsystem"):
            target = (
                gpu / name
            ).resolve(strict=True)

            if not target.is_relative_to("/sys"):
                raise KernelAPIError(
                    "Invalid GPU metadata link."
                )

            directories.add(target)
            links[gpu / name] = target

        for node, device in (
            (primary_node, primary),
            (render_node, render),
        ):
            for name in ("dev", "uevent"):
                path = node / name

                if path.is_file():
                    files.add(path)

            number = device.stat().st_rdev

            identity = (
                f"{os.major(number)}:"
                f"{os.minor(number)}"
            )

            links[node / "device"] = gpu

            links[node / "subsystem"] = Path(
                "/sys/class/drm"
            )

            links[
                Path("/sys/dev/char") / identity
            ] = node

            links[
                Path("/sys/class/drm") / node.name
            ] = node

        links[
            Path("/sys/bus/pci/devices") / gpu.name
        ] = gpu

        for directory in sorted(
            directories,
            key=lambda p: (len(p.parts), str(p))
        ):
            arguments += [
                "--dir",
                str(directory),
            ]

        for path in sorted(files):
            arguments += [
                "--ro-bind",
                str(path),
                str(path),
            ]

        for link, target in sorted(links.items()):
            arguments += [
                "--symlink",
                str(target),
                str(link),
            ]

        return arguments

    except OSError as error:
        raise KernelAPIError(
            "GPU discovery metadata unavailable."
        ) from error


def graphical_arguments(execution_endpoint=None):
    arguments = _graphical_arguments(execution_endpoint)

    if execution_endpoint is not None:
        directory = Path(execution_endpoint).parent / "drops"
        information = directory.lstat()

        if (
            not stat.S_ISDIR(information.st_mode)
            or information.st_uid != os.getuid()
            or information.st_mode & 0o077
        ):
            raise KernelAPIError(
                "Invalid execution drop directory."
            )

        arguments.extend([
            "--ro-bind",
            str(directory),
            "/run/nord-wayland/drops"
        ])

    return arguments
