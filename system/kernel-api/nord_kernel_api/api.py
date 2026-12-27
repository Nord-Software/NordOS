"""Kernel-independent system capability interface."""

import math
import sys

from pathlib import Path


API_VERSION = 1


class KernelAPIError(Exception):
    pass


class KernelAPI:
    """Internal interface for trusted system components.

    Executes with the caller's existing OS privileges.
    Does not grant additional privileges or authorize apps.
    """

    def __init__(self, adapter=None):
        if adapter is None:
            if sys.platform != "linux":
                raise KernelAPIError(
                    "No supported kernel adapter."
                )

            from .adapters.linux import LinuxKernelAdapter

            adapter = LinuxKernelAdapter()

        self._adapter = adapter

    def architecture(self):
        return self._adapter.architecture()

    def system_information(self):
        return self._adapter.system_information()

    def execute(self, executable, arguments=()):
        """Execute a resolved program without a shell."""

        executable = Path(executable)

        if not executable.is_absolute():
            raise KernelAPIError(
                "An absolute executable path is required."
            )

        if isinstance(arguments, (str, bytes)):
            raise KernelAPIError(
                "Arguments must be a sequence of strings."
            )

        arguments = tuple(arguments)

        if not all(isinstance(arg, str)
                   for arg in arguments):
            raise KernelAPIError(
                "Process arguments must be strings."
            )

        return self._adapter.execute(
            executable, arguments
        )

    def request_power(self, action):
        """Request a system power operation.

        True means the backend accepted the request.
        It does not imply the operation has completed.

        Authorization remains the platform's responsibility.
        """

        if not isinstance(action, str) or action not in (
            "poweroff", "reboot", "suspend"
        ):
            raise KernelAPIError(
                "Unsupported power operation."
            )

        return self._adapter.request_power(action)

    def storage_devices(self):
        """Return the physical and logical storage device tree.

        Device identifiers are opaque platform identifiers.
        This operation does not modify storage.
        """

        return self._adapter.storage_devices()

    def mounted_device_id(self, mountpoint):
        """Identify the device backing an exact mountpoint."""

        mountpoint = Path(mountpoint)

        if not mountpoint.is_absolute():
            raise KernelAPIError(
                "An absolute mountpoint is required."
            )

        return self._adapter.mounted_device_id(mountpoint)

    def bluetooth_state(self):
        """Return read-only local Bluetooth adapter status."""
        return self._adapter.bluetooth_state()

    def network_state(self):
        """Read local link availability without obtaining network controls."""
        return self._adapter.network_state()

    def network_service(self):
        """Return the platform network management service.

        Provides network discovery, status, wireless controls
        and connection management.

        The platform retains authority over privileged
        network operations.
        """

        return self._adapter.network_service()

    def uefi_booted(self):
        """Return whether the system booted using UEFI."""

        return self._adapter.uefi_booted()

    def boot_option(self, name):
        """Read a named boot configuration option."""

        if (
            not isinstance(name, str)
            or not name
            or "=" in name
            or any(char.isspace() for char in name)
        ):
            raise KernelAPIError(
                "Invalid boot option name."
            )

        return self._adapter.boot_option(name)

    def is_mountpoint(self, path):
        """Determine whether a filesystem is mounted here."""

        path = Path(path)

        if not path.is_absolute():
            raise KernelAPIError(
                "An absolute filesystem path is required."
            )

        return self._adapter.is_mountpoint(path)

    def battery_state(self):
        """Return read-only system battery information."""
        return self._adapter.battery_state()

    def audio_output_state(self):
        """Return default output volume and mute state."""

        return self._adapter.audio_output_state()

    def set_audio_output_volume(self, volume):
        """Set default output volume between 0.0 and 1.0."""

        if (
            isinstance(volume, bool)
            or not isinstance(volume, (int, float))
            or not 0.0 <= volume <= 1.0
            or not math.isfinite(volume)
        ):
            raise KernelAPIError(
                "Volume must be between 0.0 and 1.0."
            )

        return self._adapter.set_audio_output_volume(
            float(volume)
        )

    def set_audio_output_muted(self, muted):
        """Set the default output mute state."""

        if not isinstance(muted, bool):
            raise KernelAPIError(
                "Mute state must be a boolean."
            )

        return self._adapter.set_audio_output_muted(muted)


    def execute_linux_runtime(
        self, runtime, executable, data_root, arguments=(), **options
    ):
        """Execute using an independent Linux userspace."""
        executable = Path(executable)
        data_root = Path(data_root)

        if (
            not isinstance(runtime, str)
            or not executable.is_absolute()
            or ".." in executable.parts
            or not data_root.is_absolute()
        ):
            raise KernelAPIError("Invalid Linux runtime request.")

        if isinstance(arguments, (str, bytes)):
            raise KernelAPIError("Arguments must be a sequence.")

        arguments = tuple(arguments)

        if not all(isinstance(arg, str) for arg in arguments):
            raise KernelAPIError("Arguments must be strings.")

        cancellation = options.get("cancellation")

        if cancellation is not None:
            from .execution import ExecutionCancellation

            if not isinstance(
                cancellation, ExecutionCancellation
            ):
                raise KernelAPIError(
                    "Invalid execution cancellation token."
                )

            cancellation.checkpoint()

        return self._adapter.execute_linux_runtime(
            runtime, executable, data_root, arguments, **options
        )

    def execute_confined(
        self,
        application_root,
        executable,
        data_root,
        arguments=(),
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
        """Execute an application in an isolated runtime.

        The trusted runtime selects the application payload
        and private data directory.

        This capability never falls back to unrestricted
        execution.
        """

        application_root = Path(application_root)
        executable = Path(executable)
        data_root = Path(data_root)

        if (
            not application_root.is_absolute()
            or not data_root.is_absolute()
        ):
            raise KernelAPIError(
                "Runtime directories must be absolute."
            )

        if (
            executable.is_absolute()
            or executable == Path(".")
            or ".." in executable.parts
        ):
            raise KernelAPIError(
                "Executable must be relative to its payload."
            )

        if isinstance(arguments, (str, bytes)):
            raise KernelAPIError(
                "Arguments must be a sequence of strings."
            )

        arguments = tuple(arguments)

        if not all(isinstance(arg, str) for arg in arguments):
            raise KernelAPIError(
                "Process arguments must be strings."
            )

        if not isinstance(graphical, bool):
            raise KernelAPIError(
                "Graphical access must be a boolean."
            )

        if not isinstance(gpu, bool):
            raise KernelAPIError(
                "GPU access must be a boolean."
            )

        if (
            not isinstance(services, (tuple, list))
            or not all(
                isinstance(service, str)
                and service == "nordcloud"
                for service in services
            )
            or len(set(services)) != len(services)
        ):
            raise KernelAPIError(
                "Unsupported runtime service capability."
            )

        if not isinstance(outbound, bool):
            raise KernelAPIError(
                "Outbound network access must be a boolean."
            )

        options = {}

        if cancellation is not None:
            from .execution import ExecutionCancellation

            if not isinstance(
                cancellation, ExecutionCancellation
            ):
                raise KernelAPIError(
                    "Invalid execution cancellation token."
                )

            cancellation.checkpoint()
            options["cancellation"] = cancellation

        if outbound:
            options["outbound"] = True

        if services:
            options["services"] = tuple(services)

        if request_channel is not None:
            options["request_channel"] = request_channel

        if execution_wayland is not None:
            if not graphical:
                raise KernelAPIError(
                    "Execution display requires graphical access."
                )

            options["execution_wayland"] = execution_wayland

        if graphical:
            options["graphical"] = True

        if gpu:
            options["gpu"] = True

        return self._adapter.execute_confined(
            application_root,
            executable,
            data_root,
            arguments,
            **options,
            **({"resource_identities": resource_identities}
               if resource_identities is not None else {}),
            **({"virtual_home": virtual_home}
               if virtual_home is not None else {}),
            **({"virtual_home_mounts": virtual_home_mounts}
               if virtual_home_mounts is not None else {})
        )


    def install_preview_system(
        self, disk, username, hostname, password, progress
    ):
        """Install onto an authorized preview test target."""
        return self._adapter.install_preview_system(
            disk, username, hostname, password, progress
        )
