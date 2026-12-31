"""NordOS User API, version 1 prototype."""

import os
import json
import re
import stat
import plistlib
from pathlib import Path

from .backends import (
    BackendError,
    ISOLATED_PROFILES,
    create_backends,
)
from .catalog import installed_applications
from .documents import Documents

from .trust import (
    TrustError,
    assert_application_caller,
)
from .permissions import PermissionRequest, PermissionDenied, deny
from .permission_manager import PermissionManager


API_VERSION = 1


class APIError(Exception):
    pass


class UserAPI:

    def __init__(self, home=None,
                 application_space="/ApplicationSpace",
                 authorizer=None, *, software_catalog=None):

        self.software_catalog = software_catalog
        self.home = Path(home) if home else Path.home()
        self.backends = create_backends(application_space)
        self.documents = Documents(self.home)
        self.authorizer = authorizer if authorizer is not None else deny
        self.permission_manager = PermissionManager(self.authorizer, home=self.home)

    def lock_session(self):
        """Request a lock through the restricted NordOS session service."""
        import socket
        import struct

        try:
            endpoint = Path(
                "/run/nord-session-lock"
            ) / str(os.getuid()) / "request.sock"

            for directory in (endpoint.parent.parent, endpoint.parent):
                info = directory.lstat()

                if (
                    not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != 0
                    or info.st_mode & 0o022
                ):
                    return False

            info = endpoint.lstat()

            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0:
                return False

            with socket.socket(
                socket.AF_UNIX, socket.SOCK_SEQPACKET
            ) as channel:
                channel.settimeout(5.0)
                channel.connect(str(endpoint))

                credentials = channel.getsockopt(
                    socket.SOL_SOCKET,
                    socket.SO_PEERCRED,
                    struct.calcsize("3i")
                )

                _, uid, _ = struct.unpack("3i", credentials)

                if uid != 0:
                    return False

                channel.sendall(b"LOCK")
                return channel.recv(16) == b"OK"

        except (OSError, ValueError):
            return False

    def installed_applications(self):
        return installed_applications(self.backends)

    def _resolve_pointer(self, pointer, category, catalog=None):
        """Resolve a non-executable User Space application pointer."""

        try:
            fd = os.open(
                pointer,
                os.O_RDONLY
                | os.O_NOFOLLOW
                | os.O_NONBLOCK
                | os.O_CLOEXEC
            )

            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(
                    os.fstat(stream.fileno()).st_mode
                ):
                    return None

                raw = stream.read(4097)

            if len(raw) > 4096:
                return None

            data = json.loads(raw)

            if (
                not isinstance(data, dict)
                or set(data) != {"format", "application"}
                or type(data["format"]) is not int
                or data["format"] != 1
            ):
                return None

            identifier = data["application"]

            if (
                not isinstance(identifier, str)
                or not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}",
                    identifier
                )
            ):
                return None

        except (OSError, ValueError, TypeError):
            return None

        if catalog is None:
            catalog = self.installed_applications()

        record = catalog.get(identifier)

        if record is None:
            return None

        return {
            **record,
            "category": category,
            "reference": str(pointer)
        }

    def applications(self):
        registered = {}
        catalog = self.installed_applications()

        for category in ("Applications", "Games"):
            directory = self.home / category

            for pointer in sorted(directory.glob("*.nord")):
                app = self._resolve_pointer(pointer, category, catalog)

                if app is None:
                    continue

                if app["id"] in registered:

                    continue

                registered[app["id"]] = app

            # Legacy TypewriterOS reference compatibility.
            for bundle in sorted(directory.glob("*.app")):
                manifest = bundle / "Contents/Info.plist"

                if not manifest.is_file():
                    continue

                with manifest.open("rb") as source:
                    data = plistlib.load(source)

                execution = data["TypewriterExecution"]
                environment = execution["environment"].lower()

                app = {
                    "id": data["TypewriterID"],
                    "name": data["CFBundleDisplayName"],
                    "version": data.get(
                        "CFBundleShortVersionString", ""
                    ),
                    "environment": environment,
                    "architecture": execution["architecture"],
                    "category": category,
                    "reference": str(bundle),
                    "payload": data.get("NordOSPayload", "")
                }

                backend = self.backends.get(environment)

                if environment in ("nordos", "linux"):
                    try:
                        app = backend.verify_registration(app)
                    except BackendError:
                        # Invalid references cannot register native apps.
                        continue

                app["runtime_available"] = bool(
                    backend and backend.available
                )

                if app["id"] in registered:

                    continue

                registered[app["id"]] = app

        return registered

    def discover_applications(self):
        """Return presentation metadata for registered applications.

        Discovery does not grant execution authority or expose
        internal launch configuration.
        """

        def text(record, key, default=""):
            value = record.get(key, default)
            return value if isinstance(value, str) else default

        discovered = []

        for identifier, record in self.applications().items():
            discovered.append({
                "id": identifier,
                "name": text(record, "name", identifier),
                "version": text(record, "version"),
                "environment": text(record, "environment"),
                "architecture": text(record, "architecture"),
                "category": text(record, "category", "Applications"),
                "icon": text(
                    record, "icon", "application-x-executable"
                ),
                "desktop_id": text(
                    record, "desktop_id", identifier
                ),
                "startup_wm_class": text(
                    record, "startup_wm_class"
                ),
                "runtime_available": bool(
                    record.get("runtime_available", False)
                ),
                "status": "installed",
            })

        return sorted(
            discovered,
            key=lambda app: (
                app["name"].casefold(),
                app["id"]
            )
        )

    def information(self, application_id):
        app = self.applications().get(application_id)

        if app is None:
            raise APIError(
                f"Application not registered: {application_id}"
            )

        return app

    def launch(self, application_id, document=None,
               appliance=False, *, cancellation=None):

        try:
            assert_application_caller()
        except TrustError as error:
            raise APIError(str(error)) from error

        options = {}

        if cancellation is not None:
            from nord_kernel_api.execution import ExecutionCancellation

            if not isinstance(cancellation, ExecutionCancellation):
                raise APIError("Invalid execution cancellation token.")

            cancellation.checkpoint()
            options["cancellation"] = cancellation

        app = self.information(application_id)
        backend = self.backends.get(app["environment"])

        if backend is None or not backend.available:
            raise APIError(
                f"Runtime unavailable: {app['environment']}"
            )

        if app["environment"] == "linux":
            return backend.launch(
                app,
                document=document,
                appliance=appliance,
                home=self.home,
                resource_access=True,
                permission_manager=self.permission_manager,
                user_api=self,
                **options,
            )

        if app.get("runtime_profile") in ISOLATED_PROFILES:
            from .runtime import launch_isolated

            return launch_isolated(
                self,
                backend,
                app,
                document=document,
                appliance=appliance,
                **options,
            )

        if cancellation is not None:
            raise APIError(
                "Cancellable execution requires an isolated runtime."
            )

        if document is not None:
            document = Path(document).resolve(strict=True)

            if not document.is_file():
                raise APIError("Document is not a regular file.")

            if not os.access(document, os.R_OK):
                raise APIError("Document is not readable.")

        return backend.launch(
            app,
            document=document,
            appliance=appliance
        )

    def request(self, request):

        if request.get("version") != API_VERSION:
            raise APIError("Unsupported User API version.")

        operation = request.get("operation")

        if operation in (
            "documents.folders",
            "documents.files",
            "documents.import_text",
            "documents.export_text",
            "documents.delete"
        ):
            permission = PermissionRequest.from_request(request)

            if operation == "documents.delete":
                result = self.documents.delete_file(
                    permission.folder,
                    permission.filename,
                    lambda: self.permission_manager.authorize(permission),
                    before_unlink=lambda: (
                        self.permission_manager
                        .revoke_deleted_document_permissions(
                            permission.folder,
                            permission.filename,
                        )
                    ),
                )

                if result is None:
                    raise PermissionDenied(
                        "Document deletion was not authorized."
                    )

                return result

            if not self.permission_manager.authorize(permission):
                raise PermissionDenied(
                    "User Space access was not authorized."
                )

            if operation == "documents.folders":
                return self.documents.folders(
                    permission.folder
                )

            if operation == "documents.files":
                return self.documents.files(
                    permission.folder
                )

            if operation == "documents.import_text":
                return self.documents.import_text(
                    permission.folder,
                    permission.filename
                )

            return self.documents.export_text(
                permission.folder,
                permission.filename,
                request["text"]
            )

        if operation == "applications.provision":
            from .catalog import valid_identifier
            from .discovery import provision

            try:
                assert_application_caller()
            except TrustError as error:
                raise APIError(str(error)) from error

            if (
                set(request) != {
                    "version", "operation", "application"
                }
                or not valid_identifier(
                    request.get("application")
                )
            ):
                raise APIError(
                    "Invalid application provisioning request."
                )

            try:
                return provision(
                    self,
                    request["application"],
                    report=lambda message: None
                )
            except (RuntimeError, ValueError, BackendError, OSError) as error:
                raise APIError(str(error)) from error

        if operation == "applications.unprovision":
            from .catalog import valid_identifier
            from .discovery import unprovision

            try:
                assert_application_caller()

                if (
                    set(request) != {
                        "version", "operation", "application"
                    }
                    or not valid_identifier(
                        request.get("application")
                    )
                ):
                    raise APIError(
                        "Invalid application deprovisioning request."
                    )

                return unprovision(
                    self,
                    request["application"],
                )

            except (
                TrustError, RuntimeError,
                ValueError, BackendError, OSError
            ) as error:
                raise APIError(str(error)) from error

        if operation == "applications.discover":
            return self.discover_applications()

        if operation == "applications.list":
            return list(self.applications().values())

        if operation == "applications.info":
            return self.information(request["application"])

        if operation in (
            "applications.launch",
            "applications.open"
        ):
            document = request.get("document")

            if operation == "applications.open" and not document:
                raise APIError("A document is required.")

            return self.launch(
                request["application"],
                document=document,
                appliance=request.get("appliance", False)
            )

        if operation == "environments.list":
            return {
                name: {"available": backend.available}
                for name, backend in self.backends.items()
            }

        raise APIError(f"Unsupported operation: {operation}")
