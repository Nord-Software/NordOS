"""Linux implementation of NordOS kernel capabilities."""

import json
import os
import re
from pathlib import Path
import subprocess
import sys

from ..api import KernelAPIError


class LinuxKernelAdapter:

    def architecture(self):
        machine = os.uname().machine.lower()

        return {
            "x86_64": "amd64",
            "aarch64": "arm64",
            "i686": "i386",
        }.get(machine, machine)

    def system_information(self):
        information = os.uname()

        return {
            "kernel": information.sysname,
            "kernel_release": information.release,
            "architecture": self.architecture(),
        }

    def execute(self, executable, arguments):
        result = subprocess.run(
            [str(executable), *arguments],
            stdout=sys.stderr,
            shell=False,
            check=False,
        )

        return result.returncode

    def request_power(self, action):
        methods = {
            "poweroff": "PowerOff",
            "reboot": "Reboot",
            "suspend": "Suspend",
        }

        method = methods[action]

        result = subprocess.run(
            [
                "/usr/bin/busctl",
                "--system",
                "call",
                "org.freedesktop.login1",
                "/org/freedesktop/login1",
                "org.freedesktop.login1.Manager",
                method,
                "b",
                "true",
            ],
            shell=False,
            check=False,
        )

        return result.returncode == 0

    @staticmethod
    def _storage_device(node):
        mountpoints = node["mountpoints"]

        if mountpoints is None:
            mountpoints = []

        if not isinstance(mountpoints, list):
            raise RuntimeError(
                "Invalid storage mountpoint information."
            )

        return {
            "id": node["maj:min"],
            "path": node["path"],
            "kind": node["type"],
            "size_bytes": node["size"],
            "model": node["model"],
            "serial": node["serial"],
            "read_only": bool(node["ro"]),
            "mount_points": mountpoints,
            "children": [
                LinuxKernelAdapter._storage_device(child)
                for child in node.get("children", [])
            ],
        }

    def storage_devices(self):
        result = subprocess.check_output(
            [
                "/usr/bin/lsblk",
                "--json",
                "--bytes",
                "--output",
                "NAME,PATH,TYPE,SIZE,MODEL,SERIAL,RO,MAJ:MIN,MOUNTPOINTS",
            ],
            text=True,
        )

        return [
            self._storage_device(device)
            for device in json.loads(result)["blockdevices"]
        ]

    def mounted_device_id(self, mountpoint):
        identifier = subprocess.check_output(
            [
                "/usr/bin/findmnt",
                "-nro",
                "MAJ:MIN",
                "--mountpoint",
                str(mountpoint),
            ],
            text=True,
        ).strip()

        if (
            not re.fullmatch(r"[0-9]+:[0-9]+", identifier)
            or not Path(
                "/sys/dev/block", identifier
            ).exists()
        ):
            raise RuntimeError(
                "Could not identify the mounted storage device."
            )

        return identifier

    def bluetooth_state(self):
        from .linux_bluetooth import bluetooth_state

        return bluetooth_state()

    def network_state(self):
        from .linux_network_state import network_state

        return network_state()

    def network_service(self):
        from .linux_network import NetworkService

        return NetworkService()

    def uefi_booted(self):
        return Path("/sys/firmware/efi").is_dir()

    def boot_option(self, name):
        for option in Path(
            "/proc/cmdline"
        ).read_text().split():

            key, _, value = option.partition("=")

            if key == name:
                return value

        return None

    def is_mountpoint(self, path):
        return path.is_mount()

    @staticmethod
    def _audio_control(*arguments):
        try:
            result = subprocess.run(
                ["/usr/bin/wpctl", *arguments],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
                env={**os.environ, "LC_ALL": "C"},
            )

        except (
            OSError,
            subprocess.SubprocessError
        ) as error:
            raise KernelAPIError(
                "Audio service unavailable or request failed."
            ) from error

        return result.stdout.strip()

    def battery_state(self):
        from .linux_battery import battery_state

        return battery_state()

    def audio_output_state(self):
        response = self._audio_control(
            "get-volume",
            "@DEFAULT_AUDIO_SINK@"
        )

        match = re.fullmatch(
            r"Volume: ([0-9]+(?:[.][0-9]+)?)( \[MUTED\])?",
            response
        )

        if match is None:
            raise KernelAPIError(
                "Invalid audio service response."
            )

        return {
            "volume": float(match.group(1)),
            "muted": match.group(2) is not None,
        }

    def set_audio_output_volume(self, volume):
        self._audio_control(
            "set-volume",
            "@DEFAULT_AUDIO_SINK@",
            str(volume)
        )

        return True

    def set_audio_output_muted(self, muted):
        self._audio_control(
            "set-mute",
            "@DEFAULT_AUDIO_SINK@",
            "1" if muted else "0"
        )

        return True


    def execute_linux_runtime(
        self, runtime, executable, data_root, arguments, **options
    ):
        from .linux_runtime import execute_linux_runtime

        return execute_linux_runtime(
            runtime, executable, data_root, arguments, **options
        )

    def execute_confined(
        self,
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
        from .linux_confinement import execute_confined

        return execute_confined(
            application_root,
            executable,
            data_root,
            arguments,
            request_channel=request_channel,
            graphical=graphical,
            gpu=gpu,
            services=services,
            outbound=outbound,
            **({"cancellation": cancellation}
               if cancellation is not None else {}),
            **({"execution_wayland": execution_wayland}
               if execution_wayland is not None else {}),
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
        from .linux_installation import install_preview_system

        return install_preview_system(
            disk, username, hostname, password, progress
        )
