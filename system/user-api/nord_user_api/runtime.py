"""Native application runtime policy."""

import hashlib
import os
import stat

from pathlib import Path

from .backends import BackendError, ISOLATED_PROFILES
from .confined_session import run_confined_session
from .permissions import PermissionRequest


def private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)

    information = path.lstat()

    if (
        not stat.S_ISDIR(information.st_mode)
        or information.st_uid != os.geteuid()
        or information.st_mode & 0o077
    ):
        raise BackendError(
            "Application data directory is not private."
        )

    return path


def application_data(home, application_id):
    """Allocate persistent storage for an application."""

    identifier = hashlib.sha256(
        application_id.encode("utf-8")
    ).hexdigest()

    root = private_directory(
        Path(home) / ".nord-runtime"
    )

    return private_directory(
        root / identifier
    )


def authorized_services(user_api, app):
    """Resolve optional service grants for this launch."""

    granted = []

    for service in app.get("service_capabilities", ()):
        if service != "nordcloud":
            raise BackendError(
                "Unsupported application service."
            )

        permission = PermissionRequest(
            application=app["id"],
            operation="network.service",
            location="NordCloud",
            folder="",
            filename=""
        )

        if user_api.permission_manager.authorize(permission):
            granted.append(service)

    return tuple(granted)


def authorized_outbound(user_api, app):
    """Resolve optional outbound network authorization."""

    if app.get("outbound_network") is not True:
        return False

    permission = PermissionRequest(
        application=app["id"],
        operation="network.outbound",
        location="Network",
        folder="",
        filename=""
    )

    return user_api.permission_manager.authorize(permission)


def launch_isolated(
    user_api,
    backend,
    app,
    document=None,
    appliance=False,
    *,
    cancellation=None
):
    if cancellation is not None:
        cancellation.checkpoint()

    profile = app.get("runtime_profile")

    if profile not in ISOLATED_PROFILES:
        raise BackendError(
            "Application has no supported isolation profile."
        )

    if (
        app["architecture"],
        backend.kernel_api.architecture()
    ) != ("amd64", "amd64"):
        raise BackendError(
            "Unsupported application architecture."
        )

    if document is not None:
        raise BackendError(
            "Direct document opening is unavailable "
            "for this isolated runtime profile."
        )

    launcher = backend.resolve(app)
    payload = Path(app["payload"]).resolve()

    data = application_data(
        user_api.home,
        app["id"]
    )

    arguments = (
        ("--appliance",)
        if appliance
        else ()
    )

    graphical = profile == "isolated-graphical-v1"
    services = authorized_services(user_api, app)
    outbound = authorized_outbound(user_api, app)

    from .software_catalog import catalog_for_launch
    from .resource_grants import ExecutionIdentity
    from .linux_resource_execution import LinuxResourceExecution

    if user_api.permission_manager is None:
        raise BackendError(
            "Resource permission manager unavailable."
        )

    identity = ExecutionIdentity.create(app["id"])

    with LinuxResourceExecution(
        app["id"],
        identity=identity,
        permission_manager=user_api.permission_manager,
    ) as execution:
        exit_code = run_confined_session(
            user_api,
            backend.kernel_api,
            app["id"],
            payload,
            launcher.relative_to(payload),
            data,
            arguments,
            graphical=graphical,
            gpu=graphical,
            services=services,
            outbound=outbound,
            execution_identity=identity,
            execution=execution,
            software_catalog=catalog_for_launch(user_api, app, payload),
            **({"cancellation": cancellation}
               if cancellation is not None else {}),
        )

    return {
        "application": app["id"],
        "state": "exited",
        "exit_code": exit_code,
        "runtime_profile": profile,
    }
