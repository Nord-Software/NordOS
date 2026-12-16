"""Native User Space authorization provider."""

import json
import subprocess
from pathlib import Path


class NativeAuthorizer:

    def __init__(self, executable=None):
        self.executable = Path(executable) if executable else (
            Path(__file__).resolve().parent.parent
            / "bin"
            / "nord-user-permission"
        )

    def _run(self, permission):
        location = permission.location

        if permission.folder:
            location += "/" + permission.folder

        try:
            result = subprocess.run(
                [
                    str(self.executable),
                    permission.application,
                    permission.operation,
                    location,
                    permission.filename
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
                check=False
            )

            return result.returncode

        except (OSError, subprocess.TimeoutExpired):
            return 1

    def __call__(self, permission):
        return self._run(permission) == 0

    def authorize_application_discovery(self, permission):
        """Return the discovery authorization decision."""
        if permission.operation != "applications.discover":
            return 1
        return self._run(permission)

    def authorize_resource_share(self, permission):
        """Return the structured resource-sharing prompt decision."""
        return self._run(permission)


    def select_file(self, permission):
        return self._select_file(permission)

    def select_directory(self, permission):
        """Receive a selected directory from the trusted prompt."""
        return self._select_file(permission)

    def select_persistent_file(self, permission):
        return self._select_file(permission, persistent=True)

    def _select_file(self, permission, *, persistent=False):
        """Receive a structured selection from the trusted prompt."""

        location = permission.location

        if permission.folder:
            location += "/" + permission.folder

        try:
            result = subprocess.run(
                [
                    str(self.executable),
                    permission.application,
                    permission.operation,
                    location,
                    permission.filename,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

        if result.returncode != 0:
            return None

        try:
            response = json.loads(result.stdout)
        except (TypeError, ValueError):
            return None

        expected = {"version", "approved", "path"}
        if persistent:
            expected.add("duration")

        if (
            not isinstance(response, dict)
            or set(response) != expected
            or type(response["version"]) is not int
            or response["version"] != 1
            or response["approved"] is not True
        ):
            return None

        selected = response["path"]

        if (
            not isinstance(selected, str)
            or not selected
            or chr(0) in selected
        ):
            return None

        selected_path = Path(selected)

        if not selected_path.is_absolute():
            return None

        if persistent:
            duration = response.get("duration")
            if duration not in ("once", "persistent"):
                return None
            return selected_path, duration

        return selected_path
