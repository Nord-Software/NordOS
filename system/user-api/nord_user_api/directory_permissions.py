"""Trusted enumeration of authorized User Space directories."""

import os
import stat

from contextlib import contextmanager
from pathlib import Path

from .resource_grants import ResourcePermissionError
from .virtual_user_space import VirtualUserSpace


@contextmanager
def selected_directory(home, directory):
    home = Path(home).resolve(strict=True)
    directory = Path(directory)

    if (
        not directory.is_absolute()
        or ".." in directory.parts
        or not directory.is_relative_to(home)
        or directory == home
    ):
        raise ResourcePermissionError(
            "Invalid User Space directory."
        )

    relative = directory.relative_to(home)

    if (relative.parts[0] not in VirtualUserSpace.PERSONAL_DIRECTORIES
            or any(part.startswith(".") for part in relative.parts)):
        raise ResourcePermissionError(
            "Directory is outside supported personal locations."
        )

    flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | os.O_CLOEXEC
    )

    descriptor = os.open(home, flags)

    try:
        for component in relative.parts:
            child = os.open(
                component,
                flags,
                dir_fd=descriptor,
            )

            os.close(descriptor)
            descriptor = child

        yield descriptor

    finally:
        os.close(descriptor)


def directory_files(home, directory):
    """Enumerate eligible regular files within the selected tree."""

    directory = Path(directory)

    def fail(error):
        raise error

    with selected_directory(home, directory) as descriptor:
        device = os.fstat(descriptor).st_dev
        for relative, folders, files, parent in os.fwalk(
            ".",
            topdown=True,
            onerror=fail,
            follow_symlinks=False,
            dir_fd=descriptor,
        ):
            folders[:] = sorted(
                name for name in folders
                if not name.startswith(".")
                and (info := os.stat(name, dir_fd=parent, follow_symlinks=False)).st_dev == device
                and stat.S_ISDIR(info.st_mode)
            )

            for name in sorted(files):
                if name.startswith("."):
                    continue
                info = os.stat(
                    name,
                    dir_fd=parent,
                    follow_symlinks=False,
                )

                if (
                    info.st_dev != device
                    or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_mode & (
                        0o111 | stat.S_ISUID | stat.S_ISGID
                    )
                ):
                    continue

                yield directory / relative / name
