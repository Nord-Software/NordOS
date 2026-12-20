"""Linux projection of an application's Virtual User Space."""

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from .linux_resources import validate_identities
from ..api import KernelAPIError


VIRTUAL_HOME = Path("/home/nord")
SESSION_ROOT = Path("/run/nord/user-space/Session")

PERSONAL_DIRECTORIES = frozenset({
    "Documents",
    "Downloads",
    "Development",
    "Desktop",
    "Pictures",
    "Music",
    "Videos",
})


@dataclass(frozen=True)
class ReadOnlyDirectory:
    """A broker snapshot which must never receive a writable bind."""
    source: Path


def _validate_mount(source, workspace, session):
    if (not source.is_absolute()
            or not workspace.name.startswith(f"nord-working-copy-{session}-")):
        raise KernelAPIError("Wrong virtual home execution.")
    try:
        if source.resolve(strict=True) != source:
            raise KernelAPIError("Indirect virtual home source.")
        device = workspace.lstat().st_dev
        for directory in {source, source.parent, workspace}:
            info = directory.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_dev != device
                    or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
                raise KernelAPIError("Untrusted session directory.")
    except (OSError, RuntimeError) as error:
        raise KernelAPIError("Virtual home source unavailable.") from error


def virtual_home_arguments(projection, mounts=None, *, resource_identities=None):
    """Create conventional paths to broker-owned session copies."""

    if not isinstance(projection, dict):
        raise KernelAPIError("Invalid virtual home projection.")

    files = {}
    directories = {
        VIRTUAL_HOME / name
        for name in PERSONAL_DIRECTORIES
    }

    for relative, source in projection.items():
        relative = Path(relative)
        source = Path(source)

        if (
            relative.is_absolute()
            or len(relative.parts) < 2
            or relative.parts[0] not in PERSONAL_DIRECTORIES
            or any(part.startswith(".") for part in relative.parts)
            or source.parent.parent != SESSION_ROOT
            or ".." in source.parts
            or source.name != relative.name
        ):
            raise KernelAPIError(
                "Invalid virtual home document mapping."
            )

        destination = VIRTUAL_HOME / relative

        if destination in files:
            raise KernelAPIError(
                "Duplicate virtual document path."
            )

        files[destination] = source

        for parent in destination.parents:
            if parent == VIRTUAL_HOME:
                break
            directories.add(parent)

    if mounts is None:
        mounts = {}
    if not isinstance(mounts, dict):
        raise KernelAPIError("Invalid virtual directory mounts.")

    if mounts:
        _, identity = validate_identities(resource_identities)
        session = identity.rsplit(".s", 1)[1]

    validated_mounts = {}
    libraries = set()
    parents = {path.parent for path in files}
    for relative, mount in mounts.items():
        relative = Path(relative)
        destination = VIRTUAL_HOME / relative
        if (not relative.parts or relative.parts[0] not in PERSONAL_DIRECTORIES
                or any(part.startswith(".") for part in relative.parts)
                or destination in validated_mounts):
            raise KernelAPIError("Invalid virtual home directory.")

        if isinstance(mount, ReadOnlyDirectory):
            source = Path(mount.source)
            if source.name != relative.name or not source.parent.name.startswith("library-"):
                raise KernelAPIError("Invalid read-only snapshot.")
            _validate_mount(source, source.parent.parent, session)
            validated_mounts[destination] = ("--ro-bind", source)
            libraries.add(destination)
            directories.add(destination)
            for parent in destination.parents:
                if parent == VIRTUAL_HOME:
                    break
                directories.add(parent)
        else:
            source = Path(mount)
            if destination not in parents or not source.name.startswith("projected-"):
                raise KernelAPIError("Invalid writable session directory.")
            _validate_mount(source, source.parent, session)
            validated_mounts[destination] = ("--bind", source)

    if set(files).intersection(directories):
        raise KernelAPIError("Conflicting virtual home paths.")
    # No mount or document may override a path inside a read-only tree.
    for path in (*files, *validated_mounts):
        if libraries.intersection(path.parents):
            raise KernelAPIError("Overlapping virtual home projections.")

    arguments = [
        "--dir", str(VIRTUAL_HOME),
        "--dir", str(VIRTUAL_HOME / ".local"),
        "--symlink", "/data/config",
        str(VIRTUAL_HOME / ".config"),
        "--symlink", "/data/cache",
        str(VIRTUAL_HOME / ".cache"),
        "--symlink", "/data/share",
        str(VIRTUAL_HOME / ".local/share"),
    ]

    for directory in sorted(
        directories,
        key=lambda path: (len(path.parts), str(path)),
    ):
        if directory in validated_mounts:
            mode, source = validated_mounts[directory]
            arguments.extend([mode, str(source), str(directory)])
        else:
            arguments.extend([
                "--dir", str(directory),
            ])

    for destination, source in sorted(files.items()):
        if destination.parent in validated_mounts:
            continue

        arguments.extend([
            "--symlink",
            str(source),
            str(destination),
        ])

    return arguments
