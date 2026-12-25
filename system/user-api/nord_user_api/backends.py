"""Application environment adapters."""

import os
import plistlib
import stat
from pathlib import Path

from nord_kernel_api import KernelAPI

from .trust import (
    TrustError,
    verify_protected_path,
)


_TRUSTED_UID = 0

ISOLATED_PROFILES = (
    "isolated-v1",
    "isolated-graphical-v1",
)


class BackendError(Exception):
    pass


class ApplicationBackend:
    """Common contract for application environments."""

    available = False

    def launch(self, app, document=None, appliance=False):
        raise BackendError(
            f"{app['environment']} runtime is not available."
        )

    def _verify_protected_path(self, path, directory=False):
        """Apply the centralized NordOS trust policy."""

        try:
            verify_protected_path(
                self.applications.parent.parent,
                path,
                directory,
                system_uid=_TRUSTED_UID
            )
        except TrustError as error:
            raise BackendError(str(error)) from error



class NordOSBackend(ApplicationBackend):

    available = True

    def __init__(self, application_space, kernel_api=None):
        self.kernel_api = (
            kernel_api
            if kernel_api is not None
            else KernelAPI()
        )

        self.applications = (
            Path(application_space) / "NordOS" / "Applications"
        )

    def verify_registration(self, app):
        """Verify a user-facing reference against its installed payload."""

        try:
            payload = Path(app["payload"])

            if (
                not payload.is_absolute()
                or payload.parent != self.applications
            ):
                raise BackendError(
                    "Invalid native application location."
                )

            manifest = payload / "Contents/Info.plist"
            launcher = payload / "Contents/MacOS/launch"

            self._verify_protected_path(manifest)
            self._verify_protected_path(launcher)

            if not os.access(launcher, os.X_OK):
                raise BackendError(
                    "Application executable unavailable."
                )

            with manifest.open("rb") as source:
                installed = plistlib.load(source)

            if (
                payload.name.startswith("published-")
                or "NordPublicationFormat" in installed
            ):
                from .publisher import verify_published
                from .publication import PublicationError

                try:
                    verify_published(
                        payload, owner=_TRUSTED_UID
                    )
                except (
                    PublicationError, OSError, ValueError,
                    TypeError, KeyError
                ) as error:
                    raise BackendError(
                        "Published application integrity "
                        "verification failed."
                    ) from error


            execution = installed["TypewriterExecution"]

            if (
                installed["TypewriterID"] != app["id"]
                or execution["environment"] != "nordos"
                or execution["architecture"] != app["architecture"]
                or installed["NordOSPayload"] != str(payload)
            ):
                raise BackendError(
                    "Application identity does not match installed payload."
                )

            profile = installed.get(
                "NordOSRuntimeProfile", "legacy"
            )

            if profile not in ("legacy", *ISOLATED_PROFILES):
                raise BackendError(
                    "Unsupported application runtime profile."
                )

            services = installed.get(
                "NordOSServiceCapabilities", []
            )

            if (
                not isinstance(services, list)
                or not all(
                    isinstance(service, str)
                    and service == "nordcloud"
                    for service in services
                )
                or len(set(services)) != len(services)
                or (
                    services
                    and profile not in ISOLATED_PROFILES
                )
            ):
                raise BackendError(
                    "Invalid application service capabilities."
                )

            outbound = installed.get(
                "NordOSOutboundNetwork", False
            )

            if (
                not isinstance(outbound, bool)
                or (
                    outbound
                    and profile not in ISOLATED_PROFILES
                )
            ):
                raise BackendError(
                    "Invalid outbound network capability."
                )

            return {
                **app,
                "runtime_profile": profile,
                "service_capabilities": tuple(services),
                "outbound_network": outbound,
                "name": installed["CFBundleDisplayName"],
                "version": installed.get(
                    "CFBundleShortVersionString", ""
                ),
            }

        except (OSError, ValueError, TypeError, KeyError) as error:
            raise BackendError(
                "Installed application identity could not be verified."
            ) from error

    def resolve(self, app):
        root = self.applications.resolve()
        payload = Path(app["payload"]).resolve()

        if payload.parent != root:
            raise BackendError("Invalid native application location.")

        launcher = (
            payload / "Contents/MacOS/launch"
        ).resolve()

        if not launcher.is_relative_to(payload):
            raise BackendError("Invalid native application launcher.")

        if not os.access(launcher, os.X_OK):
            raise BackendError("Application executable unavailable.")

        return launcher

    def launch(self, app, document=None, appliance=False):

        if (
            app["architecture"],
            self.kernel_api.architecture()
        ) != ("amd64", "amd64"):
            raise BackendError("Unsupported architecture.")

        command = [str(self.resolve(app))]

        if appliance:
            command.append("--appliance")

        if document is not None:
            command.append(str(document))

        exit_code = self.kernel_api.execute(
            Path(command[0]),
            command[1:]
        )

        return {
            "application": app["id"],
            "state": "exited",
            "exit_code": exit_code
        }


class LinuxBackend(ApplicationBackend):
    """Application adapter for independent Linux runtimes."""

    SUPPORTED_RUNTIMES = ("Arch", "Debian")

    def __init__(self, application_space, kernel_api=None):
        self.kernel_api = (
            kernel_api if kernel_api is not None else KernelAPI()
        )

        root = Path(application_space) / "Linux"
        self.applications = root / "Applications"
        self.runtimes = root / "System/Runtime"

    @property
    def available(self):
        for runtime in self.SUPPORTED_RUNTIMES:
            try:
                self._verify_protected_path(
                    self.runtimes / runtime,
                    directory=True
                )
                return True
            except (BackendError, OSError):
                continue

        return False

    def verify_registration(self, app):
        try:
            payload = Path(app["payload"])

            if (
                not payload.is_absolute()
                or payload.parent != self.applications
            ):
                raise BackendError(
                    "Invalid Linux application location."
                )

            manifest = payload / "Contents/Info.plist"

            self._verify_protected_path(manifest)

            with manifest.open("rb") as stream:
                installed = plistlib.load(stream)

            execution = installed["TypewriterExecution"]
            config = installed["NordLinuxRuntime"]

            if (
                installed["TypewriterID"] != app["id"]
                or installed["NordOSPayload"] != str(payload)
                or execution["environment"] != "linux"
                or execution["architecture"] != app["architecture"]
            ):
                raise BackendError(
                    "Linux application identity mismatch."
                )

            runtime = config["runtime"]
            executable = Path(config["executable"])
            arguments = config.get("arguments", [])

            if runtime not in self.SUPPORTED_RUNTIMES:
                raise BackendError(
                    "Unsupported Linux runtime."
                )

            if (
                not executable.is_absolute()
                or ".." in executable.parts
                or not isinstance(arguments, list)
                or not all(
                    isinstance(value, str) and "\\x00" not in value
                    for value in arguments
                )
            ):
                raise BackendError(
                    "Invalid Linux execution configuration."
                )

            for flag in (
                "graphical", "outbound", "nested_userns"
            ):
                if not isinstance(config.get(flag, False), bool):
                    raise BackendError(
                        "Invalid Linux runtime capability."
                    )

            root = self.runtimes / runtime

            self._verify_protected_path(
                root, directory=True
            )

            target = (
                root / executable.relative_to("/")
            ).resolve(strict=True)

            if not target.is_relative_to(root):
                raise BackendError(
                    "Executable escapes Linux runtime."
                )

            self._verify_protected_path(target)

            if not os.access(target, os.X_OK):
                raise BackendError(
                    "Linux executable unavailable."
                )

            return {
                **app,
                "name": installed["CFBundleDisplayName"],
                "version": installed.get(
                    "CFBundleShortVersionString", ""
                ),
                "runtime": runtime,
                "executable": str(executable),
                "arguments": tuple(arguments),
                "graphical": config.get("graphical", False),
                "outbound": config.get("outbound", False),
                "nested_userns": config.get(
                    "nested_userns", False
                ),
            }

        except (OSError, ValueError, TypeError, KeyError) as error:
            raise BackendError(
                "Linux application identity could not be verified."
            ) from error

    def launch(
        self, app, document=None,
        appliance=False, *, home=None, resource_access=False,
        permission_manager=None, user_api=None,
        cancellation=None
    ):
        from .runtime import application_data

        if cancellation is not None:
            cancellation.checkpoint()

        app = self.verify_registration(app)

        if (
            app["architecture"],
            self.kernel_api.architecture()
        ) != ("amd64", "amd64"):
            raise BackendError(
                "Unsupported application architecture."
            )

        if appliance:
            raise BackendError(
                "Linux appliance execution is unsupported."
            )

        data = application_data(
            Path(home) if home is not None else Path.home(),
            app["id"]
        )

        from contextlib import nullcontext, ExitStack
        from .resource_grants import ExecutionIdentity

        identity = ExecutionIdentity.create(app["id"])

        if resource_access:
            from .linux_resource_execution import (
                LinuxResourceExecution
            )

            scope = LinuxResourceExecution(
                app["id"],
                identity=identity,
                permission_manager=permission_manager,
            )
        else:
            scope = nullcontext()

        with scope as execution, ExitStack() as stack:
            launch_arguments = app["arguments"]

            if document is not None:
                if execution is None or permission_manager is None:
                    raise BackendError(
                        "Document access requires a resource execution."
                    )

                from .file_transfer import selected_file
                from .resource_grants import ResourcePermissionError

                try:
                    document_path = Path(document)
                    user_home = (
                        Path(home) if home is not None else Path.home()
                    )

                    with selected_file(document_path, user_home) as (
                        descriptor, parent_fd
                    ):
                        authorization = (
                            permission_manager.authorize_file_share(
                                identity, document_path
                            )
                        )

                        if authorization is None:
                            raise BackendError(
                                "Document access was not authorized."
                            )

                        document_target = (
                            permission_manager.grant_file_share(
                                execution,
                                user_home,
                                document_path,
                                descriptor,
                                parent_fd,
                                authorization,
                            )
                        )

                except (
                    OSError,
                    ValueError,
                    TypeError,
                    ResourcePermissionError,
                ) as error:
                    raise BackendError(
                        "Document could not be connected to Virtual User Space."
                    ) from error

                if document_target is None:
                    raise BackendError(
                        "Document could not be connected to Virtual User Space."
                    )

                launch_arguments = (
                    *launch_arguments,
                    str(document_target),
                )

            options = (
                execution.kernel_options()
                if execution is not None else {}
            )

            if cancellation is not None:
                cancellation.checkpoint()
                options["cancellation"] = cancellation

            if execution is not None and app["graphical"]:
                from .graphical_execution import graphical_execution

                options.update(stack.enter_context(
                    graphical_execution(
                        execution,
                        Path(home) if home is not None else Path.home()
                    )
                ))

            if user_api is None:
                broker_scope = nullcontext(None)
            else:
                from .confined_session import brokered_channel

                broker_scope = brokered_channel(
                    user_api,
                    app["id"],
                    identity,
                    execution=execution
                )

            with broker_scope as request_channel:
                if request_channel is not None:
                    options["request_channel"] = request_channel

                exit_code = self.kernel_api.execute_linux_runtime(
                    app["runtime"],
                    app["executable"],
                    data,
                    launch_arguments,
                    graphical=app["graphical"],
                    outbound=app["outbound"],
                    nested_userns=app["nested_userns"],
                    **options
                )

        return {
            "application": app["id"],
            "environment": "linux",
            "runtime": app["runtime"],
            "state": "exited",
            "exit_code": exit_code,
        }


class WindowsBackend(ApplicationBackend):
    pass


class MacOSBackend(ApplicationBackend):
    pass


def create_backends(application_space):
    return {
        "nordos": NordOSBackend(application_space),
        "linux": LinuxBackend(application_space),
        "windows": WindowsBackend(),
        "macos": MacOSBackend()
    }
