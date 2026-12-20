"""Per-execution view of authorized User Space resources."""

from pathlib import Path

from .resource_grants import (
    ExecutionIdentity,
    ResourcePermissionError,
)


class VirtualUserSpace:
    """Unified filesystem projection of authorized resources."""

    ROOT = Path("/run/nord/user-space")
    SESSION = ROOT / "Session"
    CONNECTIONS = ROOT / "Connections"

    def __init__(self, identity):
        if not isinstance(identity, ExecutionIdentity):
            raise ResourcePermissionError(
                "Trusted execution identity required."
            )

        self.identity = identity

    @staticmethod
    def _component(value):
        if (
            not isinstance(value, str)
            or not value
            or value in (".", "..")
            or "/" in value
            or "\x00" in value
        ):
            raise ResourcePermissionError(
                "Invalid resource path component."
            )

        return value

    PERSONAL_DIRECTORIES = frozenset({
        "Documents",
        "Downloads",
        "Development",
        "Desktop",
        "Pictures",
        "Music",
        "Videos",
    })

    def home_projection(self, home, documents):
        """Map virtual home paths to authorized session copies."""

        home = Path(home).resolve(strict=True)
        projection = {}

        for original, target in documents.items():
            original = Path(original)
            target = Path(target)

            if (
                not original.is_absolute()
                or ".." in original.parts
                or not original.is_relative_to(home)
            ):
                raise ResourcePermissionError(
                    "Invalid User Space projection source."
                )

            relative = original.relative_to(home)

            if (
                len(relative.parts) < 2
                or relative.parts[0] not in self.PERSONAL_DIRECTORIES
            ):
                continue

            for component in relative.parts:
                self._component(component)

            if (
                target.parent.parent != self.SESSION
                or target != self.session_file(
                    target.parent.name, target.name
                )
                or target.name != relative.name
            ):
                raise ResourcePermissionError(
                    "Invalid Virtual User Space projection target."
                )

            if relative in projection:
                raise ResourcePermissionError(
                    "Conflicting virtual home document paths."
                )

            projection[relative] = target

        return projection

    def session_file(self, document_id, filename):
        return (
            self.SESSION
            / self._component(document_id)
            / self._component(filename)
        )
